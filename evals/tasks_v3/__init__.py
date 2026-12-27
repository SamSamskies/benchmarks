"""Real-world daily-driver benchmark task suite (v3.0.0)."""

from __future__ import annotations

import sys
from typing import Union

from evals.tasks_v3 import (
    agentic,
    frontend,
    longctx,
    patching,
    security,
    sql_ledger,
    ts_debug,
    writing,
)
from evals.tasks_v3.common import AgenticBenchmarkTask, BenchmarkTask

SUITE_VERSION = "3.0.0"
DEFAULT_NUM_CTX = 40960
DEFAULT_NUM_PREDICT = 32768
DEFAULT_TIMEOUT = 600

COMMON_SYSTEM_PROMPT = (
    "You are being evaluated on a real-world software engineering task. "
    "Follow all specifications, schemas, edge cases, tool protocols, and output format requirements precisely."
)

TaskType = Union[BenchmarkTask, AgenticBenchmarkTask]

TASKS: list[TaskType] = [
    agentic.TASK,
    frontend.TASK,
    ts_debug.TASK,
    writing.TASK,
    longctx.TASK,
    sql_ledger.TASK,
    patching.TASK,
    security.TASK,
]

TASK_BY_ID: dict[str, TaskType] = {t.id: t for t in TASKS}


def run_self_test() -> int:
    """Verify every v3 golden solution scores 100.0 and broken input scores < 50.0."""
    dossier_kb = len(longctx.DOSSIER_TEXT.encode("utf-8")) / 1024.0
    print(f"Suite v{SUITE_VERSION} | Long-context dossier size: {dossier_kb:.1f} KB")
    all_ok = True
    for task in TASKS:
        if isinstance(task, AgenticBenchmarkTask):
            good = task.golden_runner()
            empty_sess = task.create_session()
            bad = empty_sess.grade("sorry, I cannot complete this task.")
        else:
            good = task.grade(task.golden_solution)
            bad = task.grade("sorry, I cannot complete this task.")

        status = "PASS" if (good["score"] == 100.0 and bad["score"] < 50.0) else "FAIL"
        print(
            f"[{status}] {task.id:<28} golden={good['score']:5.1f}% ({good['passed_checks']}/{good['total_checks']}) "
            f"broken={bad['score']:5.1f}%"
        )
        if status != "PASS":
            all_ok = False
            for chk in good["checks"]:
                if not chk["passed"]:
                    print(f"   FAILED CHECK: {chk['name']} -> {chk['detail']}")
    return 0 if all_ok else 1


if __name__ == "__main__":
    if "--self-test" in sys.argv:
        raise SystemExit(run_self_test())
    print(f"Benchmark Suite v{SUITE_VERSION}: {len(TASKS)} tasks")
    for task in TASKS:
        print(f" - {task.id}: {task.title} [{task.category}]")
