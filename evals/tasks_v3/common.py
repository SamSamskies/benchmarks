"""Shared helpers and abstractions for Benchmark Suite v3.0.0."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
import re
import subprocess
import tempfile
from typing import Any, Callable

from evals.tasks import (
    BenchmarkTask,
    _build_grade_result,
    _run_python_tests,
    extract_code_block,
    extract_json_payload,
    strip_thinking_blocks,
)

__all__ = [
    "AgenticBenchmarkTask",
    "AgenticToolSession",
    "BenchmarkTask",
    "apply_unified_diff",
    "build_grade_result",
    "extract_code_block",
    "extract_diff_block",
    "extract_json_payload",
    "run_node_ts_tests",
    "run_python_tests",
    "strip_thinking_blocks",
]

build_grade_result = _build_grade_result
run_python_tests = _run_python_tests


class AgenticToolSession:
    """Base session interface for multi-turn tool-using benchmark tasks."""

    tools: list[dict[str, Any]]

    def __init__(self) -> None:
        self.tool_trace: list[dict[str, Any]] = []

    def execute_tool(self, name: str, args: dict[str, Any]) -> str:
        raise NotImplementedError

    def grade(self, final_content: str) -> dict[str, Any]:
        raise NotImplementedError


@dataclass(frozen=True)
class AgenticBenchmarkTask:
    """Multi-turn tool-calling benchmark task compatible with BenchmarkTask metadata."""

    id: str
    title: str
    short_label: str
    category: str
    description: str
    prompt: str
    session_factory: Callable[[], AgenticToolSession]
    golden_runner: Callable[[], dict[str, Any]]
    mode: str = field(default="agentic", init=False)
    max_turns: int = 12

    def create_session(self) -> AgenticToolSession:
        return self.session_factory()


def run_node_ts_tests(
    files: dict[str, str],
    entry_file: str,
    check_names: list[str],
    timeout_s: int = 15,
) -> tuple[list[dict[str, Any]], str]:
    """Write ESM TypeScript files to an isolated temp directory and execute with Node."""
    non_entry_empty = all(not v.strip() for k, v in files.items() if k != entry_file)
    if non_entry_empty:
        return [
            {"name": name, "passed": False, "detail": "No TypeScript/JavaScript code produced"}
            for name in check_names
        ], "Empty code"

    with tempfile.TemporaryDirectory(prefix="llm_eval_node_") as tmpdir:
        pkg_path = os.path.join(tmpdir, "package.json")
        with open(pkg_path, "w", encoding="utf-8") as f:
            json.dump({"type": "module"}, f)

        for rel_path, content in files.items():
            full_path = os.path.join(tmpdir, rel_path)
            os.makedirs(os.path.dirname(full_path), exist_ok=True)
            with open(full_path, "w", encoding="utf-8") as f:
                f.write(content if content.endswith("\n") else content + "\n")

        try:
            proc = subprocess.run(
                ["node", entry_file],
                cwd=tmpdir,
                capture_output=True,
                text=True,
                timeout=timeout_s,
            )
        except subprocess.TimeoutExpired:
            return [
                {"name": name, "passed": False, "detail": f"Node execution timed out ({timeout_s}s)"}
                for name in check_names
            ], f"Timed out after {timeout_s}s"
        except FileNotFoundError:
            return [
                {"name": name, "passed": False, "detail": "Node binary not found on PATH"}
                for name in check_names
            ], "Node not found"

        stdout = proc.stdout.strip()
        stderr = proc.stderr.strip()
        marker = "__EVAL_RESULT__:"
        for line in reversed(stdout.splitlines()):
            if line.startswith(marker):
                payload = json.loads(line[len(marker) :])
                return payload["checks"], ""

        err_msg = stderr or stdout or f"Node exited with code {proc.returncode}"
        err_short = " | ".join(err_msg.splitlines()[-4:])[:280]
        return [
            {"name": name, "passed": False, "detail": f"Runtime/syntax error: {err_short}"}
            for name in check_names
        ], err_msg


def extract_diff_block(text: str) -> str:
    """Extract a unified diff from fenced ```diff/patch blocks or raw diff text."""
    cleaned = strip_thinking_blocks(text)
    pattern = re.compile(r"```([a-zA-Z0-9_+-]*)\s*\n(.*?)```", flags=re.DOTALL)
    matches = pattern.findall(cleaned)
    for lang, body in reversed(matches):
        if lang.lower() in {"diff", "patch"}:
            return body.strip()
    if matches:
        for _, body in reversed(matches):
            if "@@" in body and ("--- " in body or "+++ " in body):
                return body.strip()

    lines = cleaned.splitlines()
    for idx, line in enumerate(lines):
        if line.startswith(("diff --git ", "--- ")):
            return "\n".join(lines[idx:]).strip()
    return cleaned.strip()


_HUNK_RE = re.compile(r"^@@\s+-(\d+)(?:,(\d+))?\s+\+(\d+)(?:,(\d+))?\s+@@")


def apply_unified_diff(
    original_text: str, diff_text: str
) -> tuple[str | None, dict[str, Any], str | None]:
    """Strictly apply a unified diff against original_text without external patch binaries."""
    if not diff_text.strip():
        return None, {"hunks": 0, "added": 0, "removed": 0}, "Empty diff"

    orig_lines = original_text.splitlines()
    diff_lines = diff_text.splitlines()

    # Parse hunks
    hunks: list[tuple[int, list[str]]] = []
    i = 0
    while i < len(diff_lines):
        line = diff_lines[i]
        m = _HUNK_RE.match(line)
        if m:
            old_start = int(m.group(1))
            i += 1
            body: list[str] = []
            while i < len(diff_lines):
                cur = diff_lines[i]
                if _HUNK_RE.match(cur) or cur.startswith("diff --git "):
                    break
                if cur.startswith(("--- ", "+++ ")):
                    # Only treat as next file header if not inside hunk context/diff
                    break
                if cur.startswith("\\ No newline at end of file"):
                    i += 1
                    continue
                if cur == "":
                    # Tolerate blank line inside hunk as empty context line
                    body.append(" ")
                elif cur[0] in (" ", "-", "+"):
                    body.append(cur)
                else:
                    return None, {"hunks": len(hunks), "added": 0, "removed": 0}, f"Malformed hunk line: {cur[:80]}"
                i += 1
            hunks.append((old_start, body))
            continue
        i += 1

    if not hunks:
        return None, {"hunks": 0, "added": 0, "removed": 0}, "No valid @@ hunks found in diff"

    result = list(orig_lines)
    cumulative_offset = 0
    total_added = 0
    total_removed = 0

    for hunk_idx, (old_start, body) in enumerate(hunks, start=1):
        expected_old = [ln[1:] for ln in body if ln[0] in (" ", "-")]
        replacement = [ln[1:] for ln in body if ln[0] in (" ", "+")]
        total_added += sum(1 for ln in body if ln[0] == "+")
        total_removed += sum(1 for ln in body if ln[0] == "-")

        # 1-indexed old_start; if 0 (adding to empty/top), clamp to 0
        nominal_idx = max(0, old_start - 1 + cumulative_offset)
        n_old = len(expected_old)

        match_idx: int | None = None
        if n_old == 0:
            match_idx = min(nominal_idx, len(result))
        else:
            # Try exact position first, then +/- 5 line drift window
            candidates = [nominal_idx]
            for delta in range(1, 6):
                candidates.append(nominal_idx + delta)
                candidates.append(nominal_idx - delta)
            for cand in candidates:
                if 0 <= cand and cand + n_old <= len(result):
                    if result[cand : cand + n_old] == expected_old:
                        match_idx = cand
                        break

        if match_idx is None:
            preview = expected_old[0][:60] if expected_old else ""
            return (
                None,
                {"hunks": hunk_idx - 1, "added": total_added, "removed": total_removed},
                f"Hunk #{hunk_idx} context mismatch near line {old_start} (expected: {preview!r})",
            )

        result[match_idx : match_idx + n_old] = replacement
        cumulative_offset += len(replacement) - n_old

    patched = "\n".join(result)
    if original_text.endswith("\n"):
        patched += "\n"
    return patched, {"hunks": len(hunks), "added": total_added, "removed": total_removed}, None
