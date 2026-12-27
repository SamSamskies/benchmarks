"""Run real-world benchmark tasks against local Ollama models and update the dashboard."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import platform
import re
import socket
import subprocess
import sys
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from evals import build_dashboard
from evals.suites import DEFAULT_SUITE_VERSION, SuiteSpec, resolve_suite
from evals.tasks_v3.common import AgenticBenchmarkTask


def _normalize_url(raw_url: str) -> str:
    url = raw_url.strip().rstrip("/")
    if not url.startswith(("http://", "https://")):
        url = "http://" + url
    return url


def _http_json(url: str, payload: dict[str, Any] | None = None, timeout: int = 120) -> dict[str, Any]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if payload is not None else {}
    req = Request(url, data=data, headers=headers, method="POST" if payload is not None else "GET")
    with urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _parse_think_option(raw: str | None) -> bool | str | None:
    if raw is None or raw == "":
        return None
    low = raw.strip().lower()
    if low == "true":
        return True
    if low == "false":
        return False
    return raw.strip()


def _sysctl(key: str) -> str:
    try:
        out = subprocess.check_output(["sysctl", "-n", key], stderr=subprocess.DEVNULL, text=True)
        return out.strip()
    except Exception:
        return ""


def _collect_hardware() -> dict[str, Any]:
    mem_raw = _sysctl("hw.memsize")
    mem_gb = round(int(mem_raw) / (1024**3)) if mem_raw.isdigit() else None
    cpu = _sysctl("machdep.cpu.brand_string") or platform.processor() or platform.machine()
    cores = _sysctl("hw.ncpu")
    return {
        "os": f"{platform.system()} {platform.release()}",
        "arch": platform.machine(),
        "cpu": cpu,
        "cores": int(cores) if cores.isdigit() else os.cpu_count(),
        "memory_gb": mem_gb,
    }


def _slugify_model(model_name: str) -> str:
    return re.sub(r"[^a-zA-Z0-9._-]+", "__", model_name)


def _extract_inline_think(content: str, existing_thinking: str) -> tuple[str, str]:
    if existing_thinking:
        return content, existing_thinking
    matches = re.findall(r"<think>(.*?)</think>", content, flags=re.DOTALL | re.IGNORECASE)
    if not matches:
        return content, ""
    cleaned = re.sub(r"<think>.*?</think>", "", content, flags=re.DOTALL | re.IGNORECASE).strip()
    return cleaned, "\n\n".join(m.strip() for m in matches if m.strip())


def _get_model_metadata(base_url: str, tag_entry: dict[str, Any], model_name: str) -> dict[str, Any]:
    details = tag_entry.get("details", {}) if isinstance(tag_entry, dict) else {}
    show_data: dict[str, Any] = {}
    try:
        show_data = _http_json(f"{base_url}/api/show", {"model": model_name}, timeout=15)
    except Exception:
        pass

    model_info = show_data.get("model_info", {}) if isinstance(show_data, dict) else {}
    architecture = model_info.get("general.architecture") or details.get("family") or ""
    context_length = None
    for k, v in model_info.items():
        if k.endswith(".context_length") and isinstance(v, int):
            context_length = v
            break

    thinking_cfg = show_data.get("thinking") if isinstance(show_data, dict) else None
    thinking_default = thinking_cfg.get("default") if isinstance(thinking_cfg, dict) else None
    thinking_values = thinking_cfg.get("values", []) if isinstance(thinking_cfg, dict) else []

    size_bytes = tag_entry.get("size") if isinstance(tag_entry, dict) else None
    return {
        "digest": tag_entry.get("digest", "") if isinstance(tag_entry, dict) else "",
        "size_gb": round(size_bytes / 1e9, 1) if isinstance(size_bytes, int) and size_bytes > 0 else None,
        "parameter_size": details.get("parameter_size", ""),
        "quantization_level": details.get("quantization_level", ""),
        "architecture": architecture,
        "context_length": context_length,
        "capabilities": show_data.get("capabilities", []) if isinstance(show_data, dict) else [],
        "thinking_default": thinking_default,
        "thinking_values": thinking_values,
    }


def _resolve_planned_think(think_option: bool | str | None, model_info: dict[str, Any]) -> tuple[str, str]:
    """Return (short_label, display_label) before tasks execute so UI/logs show thinking level live."""
    if think_option is True:
        return "thinking", "thinking"
    if think_option is False:
        return "off", "off"
    if isinstance(think_option, str) and think_option.strip():
        val = think_option.strip().lower()
        return val, val

    default_val = model_info.get("thinking_default")
    if default_val is True:
        return "thinking", "thinking (default)"
    if default_val is False:
        return "off", "off (default)"
    if isinstance(default_val, str) and default_val.strip():
        val = default_val.strip().lower()
        return val, f"{val} (default)"

    caps = model_info.get("capabilities") or []
    if "thinking" in caps:
        return "thinking", "thinking (default)"
    return "off", "off (default)"


def _resolve_think_label(
    think_option: bool | str | None,
    model_info: dict[str, Any],
    task_results: list[dict[str, Any]],
) -> str:
    if think_option is True:
        return "thinking"
    if think_option is False:
        return "off"
    if isinstance(think_option, str) and think_option.strip():
        return think_option.strip().lower()

    default_val = model_info.get("thinking_default")
    if default_val is True:
        return "thinking"
    if default_val is False:
        return "off"
    if isinstance(default_val, str) and default_val.strip():
        return default_val.strip().lower()

    caps = model_info.get("capabilities") or []
    if "thinking" in caps and any(t.get("thinking") for t in task_results):
        return "thinking"
    return ""


def _run_warmup(
    base_url: str,
    model_name: str,
    num_ctx: int,
    think_option: bool | str | None,
    timeout: int,
) -> float:
    t0 = time.monotonic()
    payload: dict[str, Any] = {
        "model": model_name,
        "messages": [{"role": "user", "content": "Reply with OK."}],
        "stream": False,
        "options": {"seed": 42, "num_predict": 16, "num_ctx": num_ctx},
    }
    if think_option is not None:
        payload["think"] = think_option
    _http_json(
        f"{base_url}/api/chat",
        payload,
        timeout=min(180, timeout),
    )
    return round(time.monotonic() - t0, 2)


def _stream_chat_turn(
    base_url: str,
    payload: dict[str, Any],
    deadline_monotonic: float,
    socket_timeout: int,
) -> dict[str, Any]:
    req = Request(
        f"{base_url}/api/chat",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    content_parts: list[str] = []
    thinking_parts: list[str] = []
    tool_calls: list[dict[str, Any]] = []
    final_meta: dict[str, Any] = {}
    timed_out = False
    chunk_count = 0

    try:
        with urlopen(req, timeout=socket_timeout) as resp:
            for raw_line in resp:
                if time.monotonic() > deadline_monotonic:
                    timed_out = True
                    break
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                obj = json.loads(line)
                msg = obj.get("message") or {}
                if msg.get("thinking"):
                    thinking_parts.append(msg["thinking"])
                if msg.get("content"):
                    content_parts.append(msg["content"])
                if isinstance(msg.get("tool_calls"), list) and msg["tool_calls"]:
                    tool_calls.extend(msg["tool_calls"])
                chunk_count += 1
                if obj.get("done"):
                    final_meta = obj
                    break
    except (TimeoutError, socket.timeout):
        timed_out = True

    return {
        "raw_content": "".join(content_parts),
        "raw_thinking": "".join(thinking_parts),
        "tool_calls": tool_calls,
        "final_meta": final_meta,
        "timed_out": timed_out,
        "chunk_count": chunk_count,
    }


def _run_task(
    base_url: str,
    model_name: str,
    system_prompt: str,
    task: Any,
    num_predict: int,
    num_ctx: int,
    temperature: float | None,
    think_option: bool | str | None,
    timeout: int,
) -> dict[str, Any]:
    options: dict[str, Any] = {
        "seed": 42,
        "num_predict": num_predict,
        "num_ctx": num_ctx,
    }
    if temperature is not None:
        options["temperature"] = temperature

    payload: dict[str, Any] = {
        "model": model_name,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": task.prompt},
        ],
        "stream": True,
        "options": options,
    }
    if think_option is not None:
        payload["think"] = think_option

    t0 = time.monotonic()
    turn = _stream_chat_turn(
        base_url=base_url,
        payload=payload,
        deadline_monotonic=t0 + timeout,
        socket_timeout=timeout,
    )
    wall_s = time.monotonic() - t0
    raw_content = turn["raw_content"]
    raw_thinking = turn["raw_thinking"]
    final_meta = turn["final_meta"]
    timed_out = turn["timed_out"]
    chunk_count = turn["chunk_count"]

    content, thinking = _extract_inline_think(raw_content, raw_thinking)

    total_ns = int(final_meta.get("total_duration") or 0)
    load_ns = int(final_meta.get("load_duration") or 0)
    eval_ns = int(final_meta.get("eval_duration") or 0)
    prompt_eval_ns = int(final_meta.get("prompt_eval_duration") or 0)
    eval_count = int(final_meta.get("eval_count") or chunk_count)
    prompt_eval_count = int(final_meta.get("prompt_eval_count") or 0)

    if total_ns > 0:
        inference_time_s = round(max(0, total_ns - load_ns) / 1e9, 2)
    else:
        inference_time_s = round(wall_s, 2)

    if eval_ns > 0 and eval_count > 0:
        tokens_per_sec = round(eval_count / (eval_ns / 1e9), 1)
    elif wall_s > 0 and eval_count > 0:
        tokens_per_sec = round(eval_count / wall_s, 1)
    else:
        tokens_per_sec = 0.0

    done_reason = "timeout" if timed_out else (final_meta.get("done_reason") or "")
    grade = task.grade(raw_content)

    return {
        "id": task.id,
        "title": task.title,
        "short_label": task.short_label,
        "category": task.category,
        "inference_time_s": inference_time_s,
        "wall_time_s": round(wall_s, 2),
        "load_time_s": round(load_ns / 1e9, 2),
        "prompt_eval_time_s": round(prompt_eval_ns / 1e9, 2),
        "eval_time_s": round(eval_ns / 1e9, 2),
        "prompt_eval_count": prompt_eval_count,
        "eval_count": eval_count,
        "tokens_per_sec": tokens_per_sec,
        "done_reason": done_reason,
        "thinking": thinking,
        "content": content,
        "grade": grade,
    }


def _normalize_tool_args(raw_args: Any) -> dict[str, Any]:
    if isinstance(raw_args, dict):
        return raw_args
    if isinstance(raw_args, str):
        try:
            parsed = json.loads(raw_args)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass
    return {}


def _run_agentic_task(
    base_url: str,
    model_name: str,
    system_prompt: str,
    task: AgenticBenchmarkTask,
    num_predict: int,
    num_ctx: int,
    temperature: float | None,
    think_option: bool | str | None,
    timeout: int,
) -> dict[str, Any]:
    session = task.create_session()
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": task.prompt},
    ]
    options: dict[str, Any] = {
        "seed": 42,
        "num_predict": num_predict,
        "num_ctx": num_ctx,
    }
    if temperature is not None:
        options["temperature"] = temperature

    t0 = time.monotonic()
    deadline = t0 + timeout

    total_ns = 0
    load_ns = 0
    eval_ns = 0
    prompt_eval_ns = 0
    eval_count = 0
    prompt_eval_count = 0
    turns_thinking: list[str] = []
    final_raw_content = ""
    done_reason = ""
    turns_taken = 0

    for turn_idx in range(1, task.max_turns + 1):
        remaining_s = deadline - time.monotonic()
        if remaining_s <= 0:
            done_reason = "timeout"
            break

        turns_taken = turn_idx
        payload: dict[str, Any] = {
            "model": model_name,
            "messages": messages,
            "tools": session.tools,
            "stream": True,
            "options": options,
        }
        if think_option is not None:
            payload["think"] = think_option

        try:
            turn = _stream_chat_turn(
                base_url=base_url,
                payload=payload,
                deadline_monotonic=deadline,
                socket_timeout=max(5, int(remaining_s + 1)),
            )
        except HTTPError as exc:
            if exc.code == 400:
                err_body = ""
                try:
                    err_body = exc.read().decode("utf-8", errors="replace").lower()
                except Exception:
                    pass
                if "tool" in err_body or "support" in err_body or not err_body:
                    done_reason = "unsupported_tools"
                    break
            raise

        meta = turn["final_meta"]
        total_ns += int(meta.get("total_duration") or 0)
        load_ns += int(meta.get("load_duration") or 0)
        eval_ns += int(meta.get("eval_duration") or 0)
        prompt_eval_ns += int(meta.get("prompt_eval_duration") or 0)
        eval_count += int(meta.get("eval_count") or turn["chunk_count"])
        prompt_eval_count += int(meta.get("prompt_eval_count") or 0)

        turn_content, turn_think = _extract_inline_think(turn["raw_content"], turn["raw_thinking"])
        if turn_think:
            turns_thinking.append(f"[Turn {turn_idx}]\n{turn_think}")

        if turn["timed_out"]:
            final_raw_content = turn["raw_content"]
            done_reason = "timeout"
            break

        tool_calls = turn["tool_calls"]
        if not tool_calls:
            final_raw_content = turn["raw_content"]
            done_reason = meta.get("done_reason") or "stop"
            break

        assistant_msg: dict[str, Any] = {
            "role": "assistant",
            "content": turn_content,
            "tool_calls": tool_calls,
        }
        messages.append(assistant_msg)

        for tc in tool_calls:
            fn = tc.get("function") or {}
            t_name = str(fn.get("name") or "")
            t_args = _normalize_tool_args(fn.get("arguments"))
            t_out = session.execute_tool(t_name, t_args)
            tool_msg: dict[str, Any] = {
                "role": "tool",
                "tool_name": t_name,
                "content": t_out,
            }
            if tc.get("id"):
                tool_msg["tool_call_id"] = tc["id"]
            messages.append(tool_msg)
    else:
        done_reason = done_reason or "max_turns"

    wall_s = time.monotonic() - t0
    if total_ns > 0:
        inference_time_s = round(max(0, total_ns - load_ns) / 1e9, 2)
    else:
        inference_time_s = round(wall_s, 2)

    if eval_ns > 0 and eval_count > 0:
        tokens_per_sec = round(eval_count / (eval_ns / 1e9), 1)
    elif wall_s > 0 and eval_count > 0:
        tokens_per_sec = round(eval_count / wall_s, 1)
    else:
        tokens_per_sec = 0.0

    clean_content, _ = _extract_inline_think(final_raw_content, "")
    grade = session.grade(final_raw_content)

    return {
        "id": task.id,
        "title": task.title,
        "short_label": task.short_label,
        "category": task.category,
        "inference_time_s": inference_time_s,
        "wall_time_s": round(wall_s, 2),
        "load_time_s": round(load_ns / 1e9, 2),
        "prompt_eval_time_s": round(prompt_eval_ns / 1e9, 2),
        "eval_time_s": round(eval_ns / 1e9, 2),
        "prompt_eval_count": prompt_eval_count,
        "eval_count": eval_count,
        "tokens_per_sec": tokens_per_sec,
        "done_reason": done_reason,
        "turns": turns_taken,
        "tool_calls_count": len(session.tool_trace),
        "tool_trace": session.tool_trace,
        "thinking": "\n\n".join(turns_thinking),
        "content": clean_content,
        "grade": grade,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run the real-world benchmark suite on local Ollama models and update the dashboard."
    )
    parser.add_argument("models", nargs="+", help="Ollama model names (e.g. qwen3.8:27b-mlx)")
    parser.add_argument(
        "--suite",
        default=DEFAULT_SUITE_VERSION,
        help="Benchmark suite version to run: v3 (3.0.0, default) or v2 (2.0.0)",
    )
    parser.add_argument(
        "--url",
        default=os.environ.get("OLLAMA_HOST") or "http://127.0.0.1:11434",
        help="Ollama base URL (default: $OLLAMA_HOST or http://127.0.0.1:11434)",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=None,
        help="Per-task wall-clock timeout in seconds (default: 600 for v3, 480 for v2)",
    )
    parser.add_argument("--tasks", default="", help="Optional comma-separated subset of task IDs to run")
    parser.add_argument(
        "--num-predict",
        type=int,
        default=None,
        help="Max generation tokens per task (default: 32768 for v3, 16384 for v2)",
    )
    parser.add_argument(
        "--num-ctx",
        type=int,
        default=None,
        help="Context length option (default: 40960 for v3, 24576 for v2)",
    )
    parser.add_argument(
        "--temperature",
        type=float,
        default=None,
        help="Optional sampling temperature override. Omit to use model default.",
    )
    parser.add_argument(
        "--think",
        default=None,
        help="Optional Ollama think parameter (e.g. minimal, low, medium, high, xhigh, true, false). Omit to use model default.",
    )
    parser.add_argument("--no-rebuild", action="store_true", help="Skip rebuilding dashboard/data.{json,js}")
    args = parser.parse_args(argv)

    try:
        suite: SuiteSpec = resolve_suite(args.suite)
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    num_ctx = args.num_ctx if args.num_ctx is not None else suite.default_num_ctx
    num_predict = args.num_predict if args.num_predict is not None else suite.default_num_predict
    timeout = args.timeout if args.timeout is not None else suite.default_timeout
    base_url = _normalize_url(args.url)
    think_option = _parse_think_option(args.think)

    if args.tasks.strip():
        ids = [t.strip() for t in args.tasks.split(",") if t.strip()]
        missing_tasks = [tid for tid in ids if tid not in suite.task_by_id]
        if missing_tasks:
            print(f"Error: unknown task ID(s) for suite v{suite.version}: {', '.join(missing_tasks)}", file=sys.stderr)
            print(f"Available tasks: {', '.join(t.id for t in suite.tasks)}", file=sys.stderr)
            return 1
        selected_tasks = [suite.task_by_id[tid] for tid in ids]
    else:
        selected_tasks = list(suite.tasks)

    try:
        version_resp = _http_json(f"{base_url}/api/version", timeout=10)
        tags_resp = _http_json(f"{base_url}/api/tags", timeout=10)
    except (URLError, HTTPError, TimeoutError, OSError) as exc:
        print(f"Error: could not connect to Ollama at {base_url}: {exc}", file=sys.stderr)
        return 1

    ollama_version = version_resp.get("version", "unknown")
    installed_map = {m["name"]: m for m in tags_resp.get("models", []) if "name" in m}

    missing_models = [m for m in args.models if m not in installed_map]
    if missing_models:
        print(f"Error: model(s) not installed on {base_url}: {', '.join(missing_models)}", file=sys.stderr)
        print("Run `ollama list` to view available model tags.", file=sys.stderr)
        return 1

    hardware = _collect_hardware()
    suite.results_dir.mkdir(parents=True, exist_ok=True)
    is_tty = sys.stdout.isatty()
    print(f"Ollama v{ollama_version} @ {base_url} | Suite v{suite.version} ({len(selected_tasks)} tasks)", flush=True)

    for model_name in args.models:
        model_info = _get_model_metadata(base_url, installed_map[model_name], model_name)
        think_short, think_display = _resolve_planned_think(think_option, model_info)
        print(f"\n=== Evaluating {model_name} | think={think_display} | suite=v{suite.version} ===", flush=True)

        try:
            warmup_s = _run_warmup(
                base_url,
                model_name,
                num_ctx=num_ctx,
                think_option=think_option,
                timeout=timeout,
            )
            print(
                f"  Warmup ready in {warmup_s:.2f}s (num_ctx={num_ctx}, num_predict={num_predict}, think={think_display})",
                flush=True,
            )
        except Exception as exc:
            print(f"  Error during warmup for {model_name}: {exc}", file=sys.stderr)
            return 1

        task_results: list[dict[str, Any]] = []
        for idx, task in enumerate(selected_tasks, start=1):
            pending_msg = f"  [{idx}/{len(selected_tasks)}] {task.id:<28} [think={think_short}] running..."
            if is_tty:
                print(pending_msg, end="", flush=True)
            else:
                print(pending_msg, flush=True)

            try:
                if isinstance(task, AgenticBenchmarkTask):
                    res = _run_agentic_task(
                        base_url=base_url,
                        model_name=model_name,
                        system_prompt=suite.common_system_prompt,
                        task=task,
                        num_predict=num_predict,
                        num_ctx=num_ctx,
                        temperature=args.temperature,
                        think_option=think_option,
                        timeout=timeout,
                    )
                else:
                    res = _run_task(
                        base_url=base_url,
                        model_name=model_name,
                        system_prompt=suite.common_system_prompt,
                        task=task,
                        num_predict=num_predict,
                        num_ctx=num_ctx,
                        temperature=args.temperature,
                        think_option=think_option,
                        timeout=timeout,
                    )
            except Exception as exc:
                if is_tty:
                    print()
                print(f"  [{idx}/{len(selected_tasks)}] {task.id:<28} [think={think_short}] ERROR: {exc}", file=sys.stderr)
                return 1

            g = res["grade"]
            flag = ""
            if res["done_reason"] == "length":
                flag = " [TRUNCATED]"
            elif res["done_reason"] == "timeout":
                flag = " [TIMEOUT]"
            elif res["done_reason"] == "unsupported_tools":
                flag = " [NO-TOOLS]"

            extra = ""
            if "turns" in res:
                extra = f", {res['turns']} turns, {res.get('tool_calls_count', 0)} tools"

            line = (
                f"  [{idx}/{len(selected_tasks)}] {task.id:<28} [think={think_short}] "
                f"{g['score']:5.1f}/100 ({g['passed_checks']:2d}/{g['total_checks']})  "
                f"{res['inference_time_s']:6.2f}s  {res['tokens_per_sec']:5.1f} tok/s  "
                f"({res['eval_count']} tok{extra}){flag}"
            )
            if is_tty:
                print(f"\r{line:<115}", flush=True)
            else:
                print(line, flush=True)
            task_results.append(res)

        think_label = _resolve_think_label(think_option, model_info, task_results)
        file_stem = _slugify_model(model_name)
        if think_label:
            file_stem = f"{file_stem}__{_slugify_model(think_label)}"
        out_path = suite.results_dir / f"{file_stem}.json"
        if args.tasks.strip() and out_path.exists():
            with out_path.open("r", encoding="utf-8") as f:
                existing = json.load(f)
            existing_map = {t["id"]: t for t in existing.get("tasks", [])}
            for item in task_results:
                existing_map[item["id"]] = item
            task_results = [existing_map[t.id] for t in suite.tasks if t.id in existing_map]

        scores = [t["grade"]["score"] for t in task_results]
        times = [t["inference_time_s"] for t in task_results]
        intelligence = round(sum(scores) / len(scores), 1) if scores else 0.0
        mean_time = round(sum(times) / len(times), 2) if times else 0.0

        options_record: dict[str, Any] = {
            "seed": 42,
            "temperature": args.temperature if args.temperature is not None else "default",
            "num_predict": num_predict,
            "num_ctx": num_ctx,
        }
        if think_option is not None:
            options_record["think"] = think_option

        record = {
            "model": model_name,
            "think_level": think_label,
            "evaluated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "suite_version": suite.version,
            "ollama_url": base_url,
            "ollama_version": ollama_version,
            "hardware": hardware,
            "options": options_record,
            "warmup_s": warmup_s,
            "model_info": model_info,
            "summary": {
                "intelligence_index": intelligence,
                "mean_time_per_task_s": mean_time,
                "total_time_s": round(sum(times), 2),
                "tasks_completed": len(task_results),
            },
            "tasks": task_results,
        }

        with out_path.open("w", encoding="utf-8") as f:
            json.dump(record, f, indent=2)
            f.write("\n")

        rel_saved = out_path.relative_to(ROOT_DIR)
        print(
            f"  => Intelligence: {intelligence:.1f}/100 | Mean Time/Task: {mean_time:.2f}s | think={think_label or think_short} | Saved: {rel_saved}",
            flush=True,
        )

    if not args.no_rebuild:
        payload = build_dashboard.build()
        counts = ", ".join(f"v{v}: {len(s['models'])}" for v, s in payload.get("suites", {}).items())
        print(f"\nDashboard data updated ({counts} in dashboard/data.json).", flush=True)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
