"""Registry of benchmark suites (v2.0.0 frozen classic, v3.0.0 daily driver)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import sys
from typing import Any

from evals import tasks as tasks_v2
from evals import tasks_v3

ROOT_DIR = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class SuiteSpec:
    version: str
    short_name: str
    label: str
    subtitle: str
    results_dir: Path
    default_num_ctx: int
    default_num_predict: int
    default_timeout: int
    common_system_prompt: str
    tasks: list[Any]
    task_by_id: dict[str, Any]
    module: Any


SUITES: dict[str, SuiteSpec] = {
    tasks_v3.SUITE_VERSION: SuiteSpec(
        version=tasks_v3.SUITE_VERSION,
        short_name="v3",
        label="v3.0.0 (Daily Driver)",
        subtitle="Agentic tool calls, frontend, TS debugging, writing, long-context Q&A, SQL, patching & security",
        results_dir=ROOT_DIR / "eval_results" / "v3",
        default_num_ctx=tasks_v3.DEFAULT_NUM_CTX,
        default_num_predict=tasks_v3.DEFAULT_NUM_PREDICT,
        default_timeout=tasks_v3.DEFAULT_TIMEOUT,
        common_system_prompt=tasks_v3.COMMON_SYSTEM_PROMPT,
        tasks=tasks_v3.TASKS,
        task_by_id=tasks_v3.TASK_BY_ID,
        module=tasks_v3,
    ),
    tasks_v2.SUITE_VERSION: SuiteSpec(
        version=tasks_v2.SUITE_VERSION,
        short_name="v2",
        label="v2.0.0 (Classic)",
        subtitle="Deterministic 6-task suite · Intelligence Index vs. Inference Time per Task",
        results_dir=ROOT_DIR / "eval_results",
        default_num_ctx=24576,
        default_num_predict=16384,
        default_timeout=480,
        common_system_prompt=tasks_v2.COMMON_SYSTEM_PROMPT,
        tasks=tasks_v2.TASKS,
        task_by_id=tasks_v2.TASK_BY_ID,
        module=tasks_v2,
    ),
}

_ALIASES: dict[str, str] = {
    "v3": tasks_v3.SUITE_VERSION,
    "3": tasks_v3.SUITE_VERSION,
    "3.0": tasks_v3.SUITE_VERSION,
    tasks_v3.SUITE_VERSION: tasks_v3.SUITE_VERSION,
    "v2": tasks_v2.SUITE_VERSION,
    "2": tasks_v2.SUITE_VERSION,
    "2.0": tasks_v2.SUITE_VERSION,
    tasks_v2.SUITE_VERSION: tasks_v2.SUITE_VERSION,
}

DEFAULT_SUITE_VERSION = tasks_v3.SUITE_VERSION


def resolve_suite(name: str | None) -> SuiteSpec:
    if not name:
        return SUITES[DEFAULT_SUITE_VERSION]
    key = _ALIASES.get(name.strip().lower())
    if not key:
        raise ValueError(f"Unknown suite '{name}'. Valid options: v3, v2, 3.0.0, 2.0.0")
    return SUITES[key]


def run_all_self_tests() -> int:
    rc = 0
    for version in (tasks_v2.SUITE_VERSION, tasks_v3.SUITE_VERSION):
        spec = SUITES[version]
        print(f"=== Self-testing Suite {spec.label} ===")
        code = spec.module.run_self_test()
        if code != 0:
            rc = code
    return rc


if __name__ == "__main__":
    if "--self-test" in sys.argv:
        raise SystemExit(run_all_self_tests())
    for spec in SUITES.values():
        print(f"{spec.label}: {len(spec.tasks)} tasks -> {spec.results_dir}")
