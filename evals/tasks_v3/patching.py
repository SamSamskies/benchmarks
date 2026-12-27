"""Task 7 (v3): Surgical unified-diff code patching & feature extension on FlagEngine."""

from __future__ import annotations

import textwrap
from typing import Any

from evals.tasks_v3.common import (
    BenchmarkTask,
    apply_unified_diff,
    build_grade_result,
    extract_diff_block,
    run_python_tests,
)

_ORIGINAL_MODULE = textwrap.dedent(
    """
    from __future__ import annotations

    from dataclasses import dataclass, field
    import hashlib
    from typing import Any


    ENGINE_VERSION = "1.4.0"


    def normalize_key(flag_key: str) -> str:
        \"\"\"Normalize flag keys consistently across audit logs.\"\"\"
        return flag_key.strip().lower()


    def format_audit_tag(flag_key: str, reason: str) -> str:
        \"\"\"Unrelated audit helper that must remain intact.\"\"\"
        return f"[{ENGINE_VERSION}] {normalize_key(flag_key)}::{reason}"


    @dataclass
    class EvaluationContext:
        user_id: str
        attributes: dict[str, Any] = field(default_factory=dict)
        now_ts: int = 0


    def _eval_leaf_rule(rule: dict[str, Any], ctx: EvaluationContext) -> bool:
        attr_name = rule.get("attr", "")
        op = rule.get("op", "eq")
        expected = rule.get("value")
        if attr_name not in ctx.attributes:
            return False
        actual = ctx.attributes[attr_name]

        if op == "eq":
            return actual == expected
        if op == "neq":
            return actual != expected
        if op == "in":
            return isinstance(expected, (list, tuple, set)) and actual in expected
        if op == "gt":
            return isinstance(actual, (int, float)) and isinstance(expected, (int, float)) and actual > expected
        if op == "lt":
            return isinstance(actual, (int, float)) and isinstance(expected, (int, float)) and actual < expected
        return False


    def _eval_rule_node(node: dict[str, Any], ctx: EvaluationContext) -> bool:
        return _eval_leaf_rule(node, ctx)


    class FlagEngine:
        def __init__(self, flags: dict[str, dict[str, Any]]) -> None:
            self._flags = flags

        def list_flags(self) -> list[str]:
            return sorted(self._flags.keys())

        def evaluate(self, flag_key: str, ctx: EvaluationContext) -> bool:
            cfg = self._flags.get(flag_key)
            if not cfg:
                return False
            default_val = bool(cfg.get("default", False))
            if not cfg.get("enabled", True):
                return default_val

            rules = cfg.get("rules", [])
            if rules:
                matched = all(_eval_rule_node(rule, ctx) for rule in rules)
                if not matched:
                    return default_val
                return bool(cfg.get("serve", True))

            return bool(cfg.get("serve", True))
    """
).strip() + "\n"

_NUMBERED_SOURCE = "\n".join(
    f"{idx:3d}: {line}" for idx, line in enumerate(_ORIGINAL_MODULE.splitlines(), start=1)
)

_CHECK_NAMES = [
    "Unified diff parses and applies cleanly",
    "Surgical patch preserves unrelated helpers & <= 70% churn",
    "Backward-compatible basic eq/neq/in/gt/lt rules & defaults",
    "Disabled or missing flags return configured default",
    "Deterministic SHA-256 rollout percentage matches spec",
    "Nested boolean rule groups (all, any, not) evaluate accurately",
    "Semver comparisons (semver_gte, semver_lt) handle 2.10.0 > 2.9.0",
    "Flag expiration (expires_at) falls back to default when expired",
    "Prerequisite dependencies (requires) block flag when unmet",
    "Prerequisite cycle detection handles cycles without RecursionError",
]

_TEST_RUNNER = textwrap.dedent(
    """
    import hashlib
    import json
    import sys

    sys.path.insert(0, ".")
    checks = []

    def record(name, fn):
        try:
            fn()
            checks.append({"name": name, "passed": True, "detail": "ok"})
        except Exception as exc:
            checks.append({"name": name, "passed": False, "detail": f"{type(exc).__name__}: {exc}"})

    import solution
    FlagEngine = solution.FlagEngine
    EvaluationContext = solution.EvaluationContext

    def t3():
        eng = FlagEngine({
            "beta": {
                "enabled": True,
                "default": False,
                "serve": True,
                "rules": [
                    {"attr": "plan", "op": "in", "value": ["pro", "ent"]},
                    {"attr": "seats", "op": "gt", "value": 5},
                ],
            }
        })
        assert eng.evaluate("beta", EvaluationContext("u1", {"plan": "pro", "seats": 10})) is True
        assert eng.evaluate("beta", EvaluationContext("u1", {"plan": "pro", "seats": 5})) is False
        assert eng.evaluate("beta", EvaluationContext("u1", {"plan": "free", "seats": 10})) is False

    def t4():
        eng = FlagEngine({
            "off_flag": {"enabled": False, "default": True, "serve": False},
        })
        assert eng.evaluate("missing", EvaluationContext("u1")) is False
        assert eng.evaluate("off_flag", EvaluationContext("u1")) is True
        assert solution.format_audit_tag("  MyFlag ", "ok") == "[1.4.0] myflag::ok"

    def t5():
        eng = FlagEngine({
            "roll": {"enabled": True, "default": False, "serve": True, "rollout_pct": 25},
            "zero": {"enabled": True, "default": False, "serve": True, "rollout_pct": 0},
            "full": {"enabled": True, "default": False, "serve": True, "rollout_pct": 100},
        })
        for uid in ("user-1", "user-2", "user-42", "user-99", "alice", "bob"):
            digest = hashlib.sha256(f"roll:{uid}".encode("utf-8")).digest()
            bucket = int.from_bytes(digest[:4], "big") % 100
            expected = bucket < 25
            ctx = EvaluationContext(uid)
            assert eng.evaluate("roll", ctx) is expected, f"bucket mismatch for {uid}"
            assert eng.evaluate("roll", ctx) is expected
            assert eng.evaluate("zero", ctx) is False
            assert eng.evaluate("full", ctx) is True

    def t6():
        eng = FlagEngine({
            "complex": {
                "enabled": True,
                "default": False,
                "serve": True,
                "rules": [
                    {
                        "any": [
                            {"all": [{"attr": "country", "op": "eq", "value": "US"}, {"attr": "age", "op": "gt", "value": 17}]},
                            {"attr": "staff", "op": "eq", "value": True},
                        ]
                    },
                    {"not": {"attr": "banned", "op": "eq", "value": True}},
                ],
            }
        })
        assert eng.evaluate("complex", EvaluationContext("u1", {"country": "US", "age": 20, "banned": False})) is True
        assert eng.evaluate("complex", EvaluationContext("u2", {"country": "US", "age": 20, "banned": True})) is False
        assert eng.evaluate("complex", EvaluationContext("u3", {"country": "CA", "age": 12, "staff": True})) is True
        assert eng.evaluate("complex", EvaluationContext("u4", {"country": "CA", "age": 30, "staff": False})) is False

    def t7():
        eng = FlagEngine({
            "sv": {
                "enabled": True,
                "default": False,
                "serve": True,
                "rules": [
                    {"attr": "app_version", "op": "semver_gte", "value": "2.9.0"},
                    {"attr": "app_version", "op": "semver_lt", "value": "3.0.0"},
                ],
            }
        })
        assert eng.evaluate("sv", EvaluationContext("u1", {"app_version": "2.10.0"})) is True
        assert eng.evaluate("sv", EvaluationContext("u1", {"app_version": "v2.9.0"})) is True
        assert eng.evaluate("sv", EvaluationContext("u1", {"app_version": "2.8.9"})) is False
        assert eng.evaluate("sv", EvaluationContext("u1", {"app_version": "3.0.0"})) is False

    def t8():
        eng = FlagEngine({
            "promo": {"enabled": True, "default": False, "serve": True, "expires_at": 1000},
        })
        assert eng.evaluate("promo", EvaluationContext("u1", now_ts=999)) is True
        assert eng.evaluate("promo", EvaluationContext("u1", now_ts=1000)) is False
        assert eng.evaluate("promo", EvaluationContext("u1", now_ts=1500)) is False

    def t9():
        eng = FlagEngine({
            "parent": {
                "enabled": True,
                "default": False,
                "serve": True,
                "rules": [{"attr": "tier", "op": "eq", "value": "pro"}],
            },
            "child": {
                "enabled": True,
                "default": False,
                "serve": True,
                "requires": ["parent"],
            },
        })
        assert eng.evaluate("child", EvaluationContext("u1", {"tier": "pro"})) is True
        assert eng.evaluate("child", EvaluationContext("u1", {"tier": "free"})) is False

    def t10():
        eng = FlagEngine({
            "a": {"enabled": True, "default": False, "serve": True, "requires": ["b"]},
            "b": {"enabled": True, "default": False, "serve": True, "requires": ["a"]},
            "self": {"enabled": True, "default": True, "serve": False, "requires": ["self"]},
        })
        assert eng.evaluate("a", EvaluationContext("u1")) is False
        assert eng.evaluate("self", EvaluationContext("u1")) is True

    for name, fn in [
        ("Backward-compatible basic eq/neq/in/gt/lt rules & defaults", t3),
        ("Disabled or missing flags return configured default", t4),
        ("Deterministic SHA-256 rollout percentage matches spec", t5),
        ("Nested boolean rule groups (all, any, not) evaluate accurately", t6),
        ("Semver comparisons (semver_gte, semver_lt) handle 2.10.0 > 2.9.0", t7),
        ("Flag expiration (expires_at) falls back to default when expired", t8),
        ("Prerequisite dependencies (requires) block flag when unmet", t9),
        ("Prerequisite cycle detection handles cycles without RecursionError", t10),
    ]:
        record(name, fn)

    print("__EVAL_RESULT__:" + json.dumps({"checks": checks}))
    """
).strip() + "\n"


def _grade(response_text: str) -> dict[str, Any]:
    diff_text = extract_diff_block(response_text)
    patched, stats, err = apply_unified_diff(_ORIGINAL_MODULE, diff_text)

    if patched is None:
        checks = [{"name": _CHECK_NAMES[0], "passed": False, "detail": err or "Patch failed"}]
        for name in _CHECK_NAMES[1:]:
            checks.append({"name": name, "passed": False, "detail": "Diff did not apply"})
        return build_grade_result(checks, diff_text)

    orig_line_count = len(_ORIGINAL_MODULE.splitlines())
    churn_ok = (
        stats["removed"] <= int(orig_line_count * 0.7)
        and 'ENGINE_VERSION = "1.4.0"' in patched
        and "def format_audit_tag(" in patched
        and "def list_flags(" in patched
    )

    py_checks, _ = run_python_tests(patched, _TEST_RUNNER, _CHECK_NAMES[2:])
    checks = [
        {
            "name": _CHECK_NAMES[0],
            "passed": True,
            "detail": f"hunks={stats['hunks']}, +{stats['added']}/-{stats['removed']}",
        },
        {
            "name": _CHECK_NAMES[1],
            "passed": churn_ok,
            "detail": f"removed={stats['removed']}/{orig_line_count} lines",
        },
        *py_checks,
    ]
    return build_grade_result(checks, patched)


_PROMPT = textwrap.dedent(
    f"""
    Generate a **unified diff** (`--- a/flag_engine.py` / `+++ b/flag_engine.py`) patching the Python module below to add 5 new evaluation features while keeping existing APIs (`ENGINE_VERSION`, `normalize_key`, `format_audit_tag`, `EvaluationContext`, `FlagEngine.list_flags`, `FlagEngine.evaluate`) and non-target behavior intact.

    ### Feature Requirements
    1. **Nested Boolean Rules (`_eval_rule_node`)**:
       - Support recursive rule nodes:
         - `{{"all": [node, ...]}}` -> `True` iff all sub-nodes match
         - `{{"any": [node, ...]}}` -> `True` iff any sub-node matches
         - `{{"not": node}}` -> `True` iff `not _eval_rule_node(node, ctx)`
         - Leaf rule dict `{{attr, op, value}}` otherwise.
    2. **Semantic Version Operators (`_eval_leaf_rule`)**:
       - Support `op == "semver_gte"` and `op == "semver_lt"`.
       - Parse version strings like `"2.10.0"` or `"v2.9.1"` into integer tuple `(major, minor, patch)` (missing patch/minor default to `0`; return `False` if invalid). Compare numerically (`2.10.0 > 2.9.0`).
    3. **Flag Expiration (`expires_at`)**:
       - If `cfg.get("expires_at")` is an int/float (or not `None`) and `ctx.now_ts >= expires_at`, return `default_val` immediately.
    4. **Deterministic Percentage Rollout (`rollout_pct`)**:
       - If `"rollout_pct"` is present in `cfg` (integer `0..100`), after rules match:
         - Compute `digest = hashlib.sha256(f"{{flag_key}}:{{ctx.user_id}}".encode("utf-8")).digest()`
         - `bucket = int.from_bytes(digest[:4], "big") % 100`
         - If `bucket >= int(cfg["rollout_pct"])`, return `default_val`.
    5. **Prerequisite Flags (`requires`) with Cycle Detection**:
       - `cfg.get("requires")` may be a `list[str]` of prerequisite flag keys.
       - Every prerequisite `req` must evaluate to `True` under `ctx` (if any prerequisite evaluates to `False`, return `default_val`).
       - Detect dependency cycles (e.g. `a -> b -> a` or `self -> self`) using a visited/active-stack set so cycles return `default_val` cleanly without `RecursionError`.

    ### Existing `flag_engine.py` (with 1-indexed line numbers for your `@@` hunks; do not include line numbers in diff lines)
    ```python
    {_NUMBERED_SOURCE}
    ```

    Return ONLY a single ```diff fenced code block containing a valid unified diff that applies cleanly to `flag_engine.py`. Do not rewrite unrelated helper functions.
    """
).strip()

_GOLDEN = textwrap.dedent(
    """
    ```diff
    --- a/flag_engine.py
    +++ b/flag_engine.py
    @@ -27,6 +27,19 @@
         now_ts: int = 0
     
     
    +class _CycleError(Exception):
    +    pass
    +
    +
    +def _parse_semver(raw: Any) -> tuple[int, int, int] | None:
    +    if not isinstance(raw, str):
    +        return None
    +    cleaned = raw.strip().lstrip("vV")
    +    parts = cleaned.split(".")
    +    if not parts or len(parts) > 3:
    +        return None
    +    try:
    +        nums = [int(p) for p in parts]
    +    except ValueError:
    +        return None
    +    while len(nums) < 3:
    +        nums.append(0)
    +    return (nums[0], nums[1], nums[2])
    +
    +
     def _eval_leaf_rule(rule: dict[str, Any], ctx: EvaluationContext) -> bool:
         attr_name = rule.get("attr", "")
         op = rule.get("op", "eq")
    @@ -44,11 +57,26 @@
             return isinstance(actual, (int, float)) and isinstance(expected, (int, float)) and actual > expected
         if op == "lt":
             return isinstance(actual, (int, float)) and isinstance(expected, (int, float)) and actual < expected
    +    if op in ("semver_gte", "semver_lt"):
    +        va = _parse_semver(actual)
    +        vb = _parse_semver(expected)
    +        if va is None or vb is None:
    +            return False
    +        return va >= vb if op == "semver_gte" else va < vb
         return False
     
     
     def _eval_rule_node(node: dict[str, Any], ctx: EvaluationContext) -> bool:
    +    if "all" in node:
    +        return all(_eval_rule_node(sub, ctx) for sub in node["all"])
    +    if "any" in node:
    +        return any(_eval_rule_node(sub, ctx) for sub in node["any"])
    +    if "not" in node:
    +        return not _eval_rule_node(node["not"], ctx)
         return _eval_leaf_rule(node, ctx)
     
     
     class FlagEngine:
    @@ -59,17 +87,32 @@
         def list_flags(self) -> list[str]:
             return sorted(self._flags.keys())
     
    -    def evaluate(self, flag_key: str, ctx: EvaluationContext) -> bool:
    +    def evaluate(self, flag_key: str, ctx: EvaluationContext) -> bool:
    +        try:
    +            return self._evaluate_inner(flag_key, ctx, set())
    +        except _CycleError:
    +            cfg = self._flags.get(flag_key) or {}
    +            return bool(cfg.get("default", False))
    +
    +    def _evaluate_inner(self, flag_key: str, ctx: EvaluationContext, stack: set[str]) -> bool:
             cfg = self._flags.get(flag_key)
             if not cfg:
                 return False
             default_val = bool(cfg.get("default", False))
    -        if not cfg.get("enabled", True):
    +        if flag_key in stack:
    +            raise _CycleError(flag_key)
    +        if not cfg.get("enabled", True):
                 return default_val
    +        expires_at = cfg.get("expires_at")
    +        if expires_at is not None and ctx.now_ts >= expires_at:
    +            return default_val
    +
    +        requires = cfg.get("requires") or []
    +        if requires:
    +            next_stack = stack | {flag_key}
    +            for req in requires:
    +                if not self._evaluate_inner(req, ctx, next_stack):
    +                    return default_val
     
             rules = cfg.get("rules", [])
             if rules:
                 matched = all(_eval_rule_node(rule, ctx) for rule in rules)
                 if not matched:
                     return default_val
    -            return bool(cfg.get("serve", True))
    +
    +        if "rollout_pct" in cfg:
    +            digest = hashlib.sha256(f"{flag_key}:{ctx.user_id}".encode("utf-8")).digest()
    +            bucket = int.from_bytes(digest[:4], "big") % 100
    +            if bucket >= int(cfg["rollout_pct"]):
    +                return default_val
     
             return bool(cfg.get("serve", True))
    ```
    """
).strip()

TASK = BenchmarkTask(
    id="diff-patch-refactor",
    title="Surgical Unified Diff Feature Patch",
    short_label="Patching",
    category="Code Patching",
    description="Emit a clean unified diff adding nested rules, semver ops, expiration, SHA-256 rollout, and cycle-safe prerequisites.",
    prompt=_PROMPT,
    grader=_grade,
    golden_solution=_GOLDEN,
)
