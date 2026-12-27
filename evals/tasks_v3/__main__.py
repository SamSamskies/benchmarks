"""Allow `python3 -m evals.tasks_v3 [--self-test]`."""

from __future__ import annotations

import sys

from evals.tasks_v3 import SUITE_VERSION, TASKS, run_self_test

if __name__ == "__main__":
    if "--self-test" in sys.argv:
        raise SystemExit(run_self_test())
    print(f"Benchmark Suite v{SUITE_VERSION}: {len(TASKS)} tasks")
    for task in TASKS:
        print(f" - {task.id}: {task.title} [{task.category}]")
