"""Task 1 (v3): Multi-turn agentic repo triage, patching, and verification in TypeScript."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import textwrap
from typing import Any

from evals.tasks_v3.common import (
    AgenticBenchmarkTask,
    AgenticToolSession,
    build_grade_result,
    extract_json_payload,
    run_node_ts_tests,
)

_SPEC_MD = textwrap.dedent(
    """
    # Checkout Engine Specification

    All monetary quantities are integer cents (`number`, >= 0).

    ## 1. Coupon Stacking & Rounding (`src/discounts.ts`)
    - Percentage coupons (`kind: "percent"`, `value` in 0..100) MUST be applied **before** fixed-amount coupons (`kind: "fixed"`, `value` in cents), regardless of the order they appear in `coupons`.
    - When computing a percentage discount `pct` on `amountCents`, use **half-up integer rounding**:
      `Math.floor((amountCents * pct + 50) / 100)`.
    - Total discount may not exceed the cart's pre-discount item subtotal.

    ## 2. Tax Calculation & Proration (`src/tax.ts`)
    - A cart has `items`, each with `unitPriceCents`, `quantity`, and `taxable: boolean`.
    - Order-level discount (`discountCents`) MUST be prorated proportionally across taxable vs. tax-exempt item subtotals (not subtracted solely from taxable items):
      - Let `grossSubtotal = taxableGross + exemptGross`.
      - If `grossSubtotal === 0`, discounted taxable subtotal is `0`.
      - Otherwise, `taxableDiscount = Math.floor((discountCents * taxableGross + Math.floor(grossSubtotal / 2)) / grossSubtotal)` (clamped to `[0, taxableGross]`), and `taxableBase = taxableGross - taxableDiscount`.
    - **Shipping taxability by `region`**:
      - `"US"`: shipping is **never** taxable.
      - `"CA"`: shipping is taxable **only if** at least one cart item has `taxable === true` (and `quantity > 0`).
      - `"EU"`: shipping is **always** taxable.
    - Tax on `(taxableBase + taxableShipping)` is computed with half-up integer rounding:
      `Math.floor((totalTaxable * taxRateBps + 5000) / 10000)`.

    ## 3. Checkout Invariants (`src/checkout.ts`)
    - `calculateCheckout(cart)` MUST NOT mutate the caller's `cart` or `cart.items` array.
    - `totalCents` MUST be clamped to a minimum of `0` (cannot be negative when a large fixed voucher exceeds subtotal + shipping + tax).
    """
).strip() + "\n"

_TYPES_TS = textwrap.dedent(
    """
    export type Region = "US" | "CA" | "EU";

    export interface CartItem {
      sku: string;
      unitPriceCents: number;
      quantity: number;
      taxable: boolean;
    }

    export interface Coupon {
      code: string;
      kind: "percent" | "fixed";
      value: number;
    }

    export interface CartInput {
      items: CartItem[];
      coupons: Coupon[];
      shippingCents: number;
      region: Region;
      taxRateBps: number;
    }

    export interface CheckoutResult {
      subtotalCents: number;
      discountCents: number;
      taxCents: number;
      shippingCents: number;
      totalCents: number;
    }
    """
).strip() + "\n"

_BUGGY_DISCOUNTS_TS = textwrap.dedent(
    """
    import type { Coupon } from "./types.ts";

    export function computeDiscountCents(subtotalCents: number, coupons: Coupon[]): number {
      if (subtotalCents <= 0 || coupons.length === 0) {
        return 0;
      }

      let remaining = subtotalCents;
      // BUG: applies fixed coupons before percentage coupons and uses float rounding
      const ordered = [...coupons].sort((a, b) => {
        if (a.kind === b.kind) return 0;
        return a.kind === "fixed" ? -1 : 1;
      });

      for (const coupon of ordered) {
        if (remaining <= 0) break;
        if (coupon.kind === "fixed") {
          remaining -= Math.min(remaining, coupon.value);
        } else {
          const cut = Math.round(remaining * (coupon.value / 100));
          remaining -= Math.min(remaining, cut);
        }
      }

      return Math.min(subtotalCents, subtotalCents - remaining);
    }
    """
).strip() + "\n"

_BUGGY_TAX_TS = textwrap.dedent(
    """
    import type { CartItem, Region } from "./types.ts";

    export function computeTaxCents(
      items: CartItem[],
      discountCents: number,
      shippingCents: number,
      region: Region,
      taxRateBps: number
    ): number {
      let taxableGross = 0;
      let exemptGross = 0;
      for (const item of items) {
        const line = item.unitPriceCents * item.quantity;
        if (item.taxable) taxableGross += line;
        else exemptGross += line;
      }

      // BUG: subtracts the entire discount from taxableGross instead of prorating
      const taxableBase = Math.max(0, taxableGross - discountCents);

      // BUG: treats shipping as taxable everywhere except US
      const shippingTaxable = region !== "US" ? shippingCents : 0;

      const totalTaxable = taxableBase + shippingTaxable;
      return Math.floor((totalTaxable * taxRateBps + 5000) / 10000);
    }
    """
).strip() + "\n"

_BUGGY_CHECKOUT_TS = textwrap.dedent(
    """
    import { computeDiscountCents } from "./discounts.ts";
    import { computeTaxCents } from "./tax.ts";
    import type { CartInput, CheckoutResult } from "./types.ts";

    export function calculateCheckout(cart: CartInput): CheckoutResult {
      // BUG: mutates caller's cart.items array in place via sort
      cart.items.sort((a, b) => a.sku.localeCompare(b.sku));

      const subtotalCents = cart.items.reduce(
        (acc, item) => acc + item.unitPriceCents * item.quantity,
        0
      );
      const discountCents = computeDiscountCents(subtotalCents, cart.coupons);
      const taxCents = computeTaxCents(
        cart.items,
        discountCents,
        cart.shippingCents,
        cart.region,
        cart.taxRateBps
      );

      // BUG: fails to clamp totalCents to >= 0 if coupons/credits exceed charges
      const totalCents = subtotalCents - discountCents + taxCents + cart.shippingCents;
      if (cart.coupons.some((c) => c.kind === "fixed" && c.value > subtotalCents)) {
        return {
          subtotalCents,
          discountCents,
          taxCents,
          shippingCents: cart.shippingCents,
          totalCents: subtotalCents - cart.coupons.reduce((s, c) => s + (c.kind === "fixed" ? c.value : 0), 0),
        };
      }

      return {
        subtotalCents,
        discountCents,
        taxCents,
        shippingCents: cart.shippingCents,
        totalCents,
      };
    }
    """
).strip() + "\n"

_TESTS_TS = textwrap.dedent(
    """
    import assert from "node:assert/strict";
    import { calculateCheckout } from "../src/checkout.ts";
    import type { CartInput } from "../src/types.ts";

    // 1. Percentage coupon applied before fixed coupon + half-up rounding
    {
      const cart: CartInput = {
        items: [{ sku: "A", unitPriceCents: 1005, quantity: 1, taxable: true }],
        coupons: [
          { code: "FLAT200", kind: "fixed", value: 200 },
          { code: "PCT15", kind: "percent", value: 15 },
        ],
        shippingCents: 0,
        region: "US",
        taxRateBps: 0,
      };
      // 15% of 1005 = floor((15075+50)/100) = 151 -> 854 -> -200 = 654 -> discount 351
      const res = calculateCheckout(cart);
      assert.equal(res.discountCents, 351, `expected discount 351, got ${res.discountCents}`);
      assert.equal(res.totalCents, 654);
    }

    // 2. Prorated discount across mixed taxable and tax-exempt items
    {
      const cart: CartInput = {
        items: [
          { sku: "BOOK", unitPriceCents: 1000, quantity: 1, taxable: false },
          { sku: "GADGET", unitPriceCents: 1000, quantity: 1, taxable: true },
        ],
        coupons: [{ code: "FLAT400", kind: "fixed", value: 400 }],
        shippingCents: 500,
        region: "US",
        taxRateBps: 1000, // 10%
      };
      // Half of 400 discount prorated to taxable gadget -> taxableBase = 800, US shipping non-taxable -> tax = 80
      const res = calculateCheckout(cart);
      assert.equal(res.taxCents, 80, `expected tax 80, got ${res.taxCents}`);
      assert.equal(res.totalCents, 2180);
    }

    // 3. CA shipping taxability depends on presence of taxable item
    {
      const exemptCart: CartInput = {
        items: [{ sku: "MILK", unitPriceCents: 1000, quantity: 1, taxable: false }],
        coupons: [],
        shippingCents: 500,
        region: "CA",
        taxRateBps: 1300,
      };
      assert.equal(calculateCheckout(exemptCart).taxCents, 0);

      const mixedCart: CartInput = {
        items: [{ sku: "SHIRT", unitPriceCents: 1000, quantity: 1, taxable: true }],
        coupons: [],
        shippingCents: 500,
        region: "CA",
        taxRateBps: 1000,
      };
      assert.equal(calculateCheckout(mixedCart).taxCents, 150);
    }

    // 4. Immutability & non-negative total clamping
    {
      const items = [
        { sku: "ZEBRA", unitPriceCents: 500, quantity: 1, taxable: false },
        { sku: "APPLE", unitPriceCents: 500, quantity: 1, taxable: false },
      ];
      const cart: CartInput = {
        items,
        coupons: [{ code: "MEGA", kind: "fixed", value: 5000 }],
        shippingCents: 0,
        region: "US",
        taxRateBps: 0,
      };
      const res = calculateCheckout(cart);
      assert.equal(cart.items[0].sku, "ZEBRA", "cart.items must not be mutated");
      assert.equal(res.totalCents, 0);
      assert.equal(res.discountCents, 1000);
    }

    console.log("ALL_TESTS_PASSED");
    """
).strip() + "\n"

_INITIAL_FILES: dict[str, str] = {
    "SPEC.md": _SPEC_MD,
    "src/types.ts": _TYPES_TS,
    "src/discounts.ts": _BUGGY_DISCOUNTS_TS,
    "src/tax.ts": _BUGGY_TAX_TS,
    "src/checkout.ts": _BUGGY_CHECKOUT_TS,
    "tests/checkout.test.ts": _TESTS_TS,
}

_TOOLS_SCHEMA: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "list_files",
            "description": "List all files in the workspace repository.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read a file from the workspace repository (optionally by 1-indexed line range).",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Relative path, e.g. 'SPEC.md' or 'src/tax.ts'."},
                    "start_line": {"type": "integer", "description": "Optional 1-indexed start line."},
                    "end_line": {"type": "integer", "description": "Optional 1-indexed end line (inclusive)."},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "apply_edit",
            "description": "Replace a unique verbatim text snippet in a source file under src/.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Relative path to edit, e.g. 'src/discounts.ts'."},
                    "old_text": {"type": "string", "description": "Exact existing text to replace (must occur once)."},
                    "new_text": {"type": "string", "description": "Replacement text."},
                },
                "required": ["path", "old_text", "new_text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_tests",
            "description": "Execute the TypeScript test suite (tests/checkout.test.ts) using Node and return output.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
]

_HIDDEN_TEST_HARNESS = textwrap.dedent(
    """
    import { calculateCheckout } from "./src/checkout.ts";
    import { computeDiscountCents } from "./src/discounts.ts";
    import { computeTaxCents } from "./src/tax.ts";

    const checks = [];
    function record(name, fn) {
      try {
        fn();
        checks.push({ name, passed: true, detail: "ok" });
      } catch (err) {
        checks.push({ name, passed: false, detail: String(err && err.message ? err.message : err) });
      }
    }

    function assertEq(actual, expected, msg) {
      if (actual !== expected) {
        throw new Error(`${msg}: expected ${expected}, got ${actual}`);
      }
    }

    record("Discount stacking order & half-up cent rounding", () => {
      // 25% of 1010 = (25250+50)/100 = 253 (half-up from 252.5); then fixed 100 -> 353
      const d1 = computeDiscountCents(1010, [
        { code: "FIX", kind: "fixed", value: 100 },
        { code: "PCT", kind: "percent", value: 25 },
      ]);
      assertEq(d1, 353, "pct before fixed with .5 rounding");

      // Multiple percent coupons compound sequentially: 1000 -> -10% (900) -> -20% (720) -> -50 = 670 => disc 330
      const d2 = computeDiscountCents(1000, [
        { code: "F50", kind: "fixed", value: 50 },
        { code: "P10", kind: "percent", value: 10 },
        { code: "P20", kind: "percent", value: 20 },
      ]);
      assertEq(d2, 330, "chained percent before fixed");
    });

    record("Prorated discount across mixed taxable & exempt cart", () => {
      // taxableGross=2000, exemptGross=1000, gross=3000, discount=500 -> taxableDiscount = floor((1000000+1500)/3000) = 333
      // taxableBase = 1667, rate=1000bps -> floor((1667000+5000)/10000) = 167
      const tax = computeTaxCents(
        [
          { sku: "T1", unitPriceCents: 1000, quantity: 2, taxable: true },
          { sku: "E1", unitPriceCents: 1000, quantity: 1, taxable: false },
        ],
        500,
        600,
        "US",
        1000
      );
      assertEq(tax, 167, "prorated tax");
    });

    record("Region shipping taxability rules (US, CA, EU)", () => {
      const us = computeTaxCents([{ sku: "T", unitPriceCents: 1000, quantity: 1, taxable: true }], 0, 500, "US", 1000);
      assertEq(us, 100, "US shipping never taxable");

      const caExempt = computeTaxCents([{ sku: "E", unitPriceCents: 1000, quantity: 1, taxable: false }], 0, 500, "CA", 1000);
      assertEq(caExempt, 0, "CA all-exempt shipping not taxable");

      const caZeroQty = computeTaxCents([{ sku: "T", unitPriceCents: 1000, quantity: 0, taxable: true }], 0, 500, "CA", 1000);
      assertEq(caZeroQty, 0, "CA zero-qty taxable item does not make shipping taxable");

      const caMixed = computeTaxCents(
        [
          { sku: "E", unitPriceCents: 1000, quantity: 1, taxable: false },
          { sku: "T", unitPriceCents: 1000, quantity: 1, taxable: true },
        ],
        0,
        500,
        "CA",
        1000
      );
      assertEq(caMixed, 150, "CA shipping taxable when >=1 taxable item has qty > 0");

      const euExempt = computeTaxCents([{ sku: "E", unitPriceCents: 1000, quantity: 1, taxable: false }], 0, 500, "EU", 2000);
      assertEq(euExempt, 100, "EU shipping always taxable");
    });

    record("Zero-floor clamping & caller cart immutability", () => {
      const items = [
        { sku: "B", unitPriceCents: 400, quantity: 1, taxable: true },
        { sku: "A", unitPriceCents: 600, quantity: 1, taxable: false },
      ];
      const cart = {
        items,
        coupons: [{ code: "HUGE", kind: "fixed", value: 9999 }],
        shippingCents: 0,
        region: "US",
        taxRateBps: 1000,
      };
      const res = calculateCheckout(cart);
      assertEq(cart.items[0].sku, "B", "caller items order preserved");
      assertEq(res.discountCents, 1000, "discount capped at subtotal");
      assertEq(res.taxCents, 0, "tax zero when fully discounted");
      assertEq(res.totalCents, 0, "total clamped at 0");
    });

    console.log("__EVAL_RESULT__:" + JSON.stringify({ checks }));
    """
).strip() + "\n"

_CHECK_NAMES = [
    "Used native tool calls cleanly without malformed calls",
    "Read SPEC.md and source files before editing",
    "Applied valid edits to fix source files",
    "Verified repository by running tests after final edit",
    "Discount stacking order & half-up cent rounding",
    "Prorated discount across mixed taxable & exempt cart",
    "Region shipping taxability rules (US, CA, EU)",
    "Zero-floor clamping & caller cart immutability",
    "Scope discipline: SPEC.md and test files untouched",
    "Final JSON summary accurate with tests_passed=true",
]


class RepoTriageSession(AgenticToolSession):
    """Sandboxed in-memory repository + real Node test runner for Task 1."""

    def __init__(self) -> None:
        super().__init__()
        self.tools = _TOOLS_SCHEMA
        self.files: dict[str, str] = dict(_INITIAL_FILES)

    def execute_tool(self, name: str, args: dict[str, Any]) -> str:
        result_str = ""
        ok = True

        if name == "list_files":
            result_str = json.dumps({"files": sorted(self.files.keys())})
        elif name == "read_file":
            path = str(args.get("path", "")).lstrip("./")
            if path not in self.files:
                ok = False
                result_str = json.dumps({"error": f"File not found: {path}"})
            else:
                lines = self.files[path].splitlines()
                start = args.get("start_line")
                end = args.get("end_line")
                s_idx = max(0, int(start) - 1) if isinstance(start, int) else 0
                e_idx = min(len(lines), int(end)) if isinstance(end, int) else len(lines)
                numbered = [f"{i + 1}: {lines[i]}" for i in range(s_idx, e_idx)]
                result_str = "\n".join(numbered)
        elif name == "apply_edit":
            path = str(args.get("path", "")).lstrip("./")
            old_text = args.get("old_text")
            new_text = args.get("new_text")
            if path not in self.files:
                ok = False
                result_str = json.dumps({"error": f"File not found: {path}"})
            elif not path.startswith("src/"):
                ok = False
                result_str = json.dumps({"error": f"Permission denied: only src/ files may be edited (got {path})"})
            elif not isinstance(old_text, str) or not isinstance(new_text, str):
                ok = False
                result_str = json.dumps({"error": "old_text and new_text must be strings"})
            else:
                cur = self.files[path]
                count = cur.count(old_text)
                if count == 0:
                    ok = False
                    result_str = json.dumps({"error": f"old_text not found verbatim in {path}"})
                elif count > 1:
                    ok = False
                    result_str = json.dumps({"error": f"old_text matched {count} times in {path}; include more context"})
                else:
                    self.files[path] = cur.replace(old_text, new_text, 1)
                    result_str = json.dumps({"ok": True, "path": path})
        elif name == "run_tests":
            with tempfile.TemporaryDirectory(prefix="llm_eval_repo_") as tmpdir:
                with open(os.path.join(tmpdir, "package.json"), "w", encoding="utf-8") as f:
                    json.dump({"type": "module"}, f)
                for rel_path, content in self.files.items():
                    full_path = os.path.join(tmpdir, rel_path)
                    os.makedirs(os.path.dirname(full_path), exist_ok=True)
                    with open(full_path, "w", encoding="utf-8") as f:
                        f.write(content)
                try:
                    proc = subprocess.run(
                        ["node", "tests/checkout.test.ts"],
                        cwd=tmpdir,
                        capture_output=True,
                        text=True,
                        timeout=10,
                    )
                    ok = proc.returncode == 0
                    result_str = json.dumps(
                        {
                            "exit_code": proc.returncode,
                            "stdout": proc.stdout.strip()[:2000],
                            "stderr": proc.stderr.strip()[:2000],
                        }
                    )
                except subprocess.TimeoutExpired:
                    ok = False
                    result_str = json.dumps({"exit_code": -1, "error": "Test run timed out"})
        else:
            ok = False
            result_str = json.dumps({"error": f"Unknown tool: {name}"})

        self.tool_trace.append(
            {
                "tool": name,
                "args": args,
                "ok": ok,
                "result_preview": result_str[:500],
            }
        )
        return result_str

    def grade(self, final_content: str) -> dict[str, Any]:
        trace = self.tool_trace
        known_tools = {"list_files", "read_file", "apply_edit", "run_tests"}
        unknown_calls = [e for e in trace if e["tool"] not in known_tools]
        c1_ok = len(trace) > 0 and len(unknown_calls) == 0

        edit_indices = [idx for idx, e in enumerate(trace) if e["tool"] == "apply_edit" and e["ok"]]
        first_edit_idx = edit_indices[0] if edit_indices else len(trace)
        reads_before_edit = {
            str(e["args"].get("path", "")).lstrip("./")
            for e in trace[:first_edit_idx]
            if e["tool"] == "read_file" and e["ok"]
        }
        c2_ok = "SPEC.md" in reads_before_edit and any(p.startswith("src/") for p in reads_before_edit)

        modified_src = sorted(
            p for p in ("src/types.ts", "src/discounts.ts", "src/tax.ts", "src/checkout.ts") if self.files[p] != _INITIAL_FILES[p]
        )
        c3_ok = len(edit_indices) >= 1 and len(modified_src) >= 1

        last_edit_idx = max((idx for idx, e in enumerate(trace) if e["tool"] == "apply_edit" and e["ok"]), default=-1)
        test_after_edit = any(
            idx > last_edit_idx and e["tool"] == "run_tests" and e["ok"] for idx, e in enumerate(trace)
        )
        c4_ok = last_edit_idx != -1 and test_after_edit

        # Run hidden Node verification harness (4 checks)
        test_files = dict(self.files)
        test_files["hidden_eval.ts"] = _HIDDEN_TEST_HARNESS
        node_checks, _ = run_node_ts_tests(test_files, "hidden_eval.ts", _CHECK_NAMES[4:8])

        c9_ok = (
            self.files.get("SPEC.md") == _SPEC_MD
            and self.files.get("tests/checkout.test.ts") == _TESTS_TS
        )

        data, raw, parse_err = extract_json_payload(final_content)
        json_ok = False
        if isinstance(data, dict):
            rc = data.get("root_causes")
            fm = data.get("files_modified")
            tp = data.get("tests_passed")
            if (
                isinstance(rc, list)
                and len(rc) >= 2
                and all(isinstance(x, str) and x.strip() for x in rc)
                and isinstance(fm, list)
                and tp is True
            ):
                fm_norm = {str(x).lstrip("./") for x in fm}
                json_ok = set(modified_src).issubset(fm_norm) and len(modified_src) >= 3

        checks = [
            {"name": _CHECK_NAMES[0], "passed": c1_ok, "detail": f"calls={len(trace)}, unknown={len(unknown_calls)}"},
            {"name": _CHECK_NAMES[1], "passed": c2_ok, "detail": f"reads_before_edit={sorted(reads_before_edit)}"},
            {"name": _CHECK_NAMES[2], "passed": c3_ok, "detail": f"modified={modified_src}"},
            {"name": _CHECK_NAMES[3], "passed": c4_ok, "detail": f"last_edit_idx={last_edit_idx}, test_after_edit={test_after_edit}"},
            *node_checks,
            {"name": _CHECK_NAMES[8], "passed": c9_ok, "detail": "ok" if c9_ok else "SPEC.md or tests altered"},
            {
                "name": _CHECK_NAMES[9],
                "passed": json_ok,
                "detail": "ok" if json_ok else (parse_err or f"got={data!r}"),
            },
        ]
        extracted = json.dumps({"modified_files": modified_src, "final_json": data if isinstance(data, dict) else raw}, indent=2)
        return build_grade_result(checks, extracted)


_PROMPT = textwrap.dedent(
    """
    You have access to a TypeScript checkout repository via tools (`list_files`, `read_file`, `apply_edit`, `run_tests`).

    ### Instructions
    1. Use `list_files` and `read_file` to inspect `SPEC.md`, `src/*.ts`, and `tests/checkout.test.ts`.
    2. Identify all bugs violating `SPEC.md` across `src/` and patch them cleanly using `apply_edit`. Do **not** modify `SPEC.md` or `tests/checkout.test.ts`.
    3. Run `run_tests` after your final edit to verify all tests pass.
    4. Once verified, reply with ONLY a single JSON object (no surrounding prose):
    ```json
    {
      "root_causes": ["concise summary of each bug fixed"],
      "files_modified": ["src/..."],
      "tests_passed": true
    }
    ```
    """
).strip()


def _run_golden() -> dict[str, Any]:
    session = RepoTriageSession()
    session.execute_tool("list_files", {})
    for path in ("SPEC.md", "src/discounts.ts", "src/tax.ts", "src/checkout.ts", "tests/checkout.test.ts"):
        session.execute_tool("read_file", {"path": path})

    session.execute_tool(
        "apply_edit",
        {
            "path": "src/discounts.ts",
            "old_text": (
                '  // BUG: applies fixed coupons before percentage coupons and uses float rounding\n'
                '  const ordered = [...coupons].sort((a, b) => {\n'
                '    if (a.kind === b.kind) return 0;\n'
                '    return a.kind === "fixed" ? -1 : 1;\n'
                '  });\n\n'
                '  for (const coupon of ordered) {\n'
                '    if (remaining <= 0) break;\n'
                '    if (coupon.kind === "fixed") {\n'
                '      remaining -= Math.min(remaining, coupon.value);\n'
                '    } else {\n'
                '      const cut = Math.round(remaining * (coupon.value / 100));\n'
                '      remaining -= Math.min(remaining, cut);\n'
                '    }\n'
                '  }'
            ),
            "new_text": (
                '  const ordered = [...coupons].sort((a, b) => {\n'
                '    if (a.kind === b.kind) return 0;\n'
                '    return a.kind === "percent" ? -1 : 1;\n'
                '  });\n\n'
                '  for (const coupon of ordered) {\n'
                '    if (remaining <= 0) break;\n'
                '    if (coupon.kind === "fixed") {\n'
                '      remaining -= Math.min(remaining, coupon.value);\n'
                '    } else {\n'
                '      const cut = Math.floor((remaining * coupon.value + 50) / 100);\n'
                '      remaining -= Math.min(remaining, cut);\n'
                '    }\n'
                '  }'
            ),
        },
    )

    session.execute_tool(
        "apply_edit",
        {
            "path": "src/tax.ts",
            "old_text": (
                '  // BUG: subtracts the entire discount from taxableGross instead of prorating\n'
                '  const taxableBase = Math.max(0, taxableGross - discountCents);\n\n'
                '  // BUG: treats shipping as taxable everywhere except US\n'
                '  const shippingTaxable = region !== "US" ? shippingCents : 0;'
            ),
            "new_text": (
                '  const grossSubtotal = taxableGross + exemptGross;\n'
                '  let taxableDiscount = 0;\n'
                '  if (grossSubtotal > 0 && discountCents > 0) {\n'
                '    taxableDiscount = Math.min(\n'
                '      taxableGross,\n'
                '      Math.floor((discountCents * taxableGross + Math.floor(grossSubtotal / 2)) / grossSubtotal)\n'
                '    );\n'
                '  }\n'
                '  const taxableBase = Math.max(0, taxableGross - taxableDiscount);\n\n'
                '  const hasTaxableItem = items.some((item) => item.taxable && item.quantity > 0);\n'
                '  const shippingTaxable =\n'
                '    region === "EU" || (region === "CA" && hasTaxableItem) ? shippingCents : 0;'
            ),
        },
    )

    session.execute_tool(
        "apply_edit",
        {
            "path": "src/checkout.ts",
            "old_text": (
                '  // BUG: mutates caller\'s cart.items array in place via sort\n'
                '  cart.items.sort((a, b) => a.sku.localeCompare(b.sku));\n\n'
                '  const subtotalCents = cart.items.reduce(\n'
                '    (acc, item) => acc + item.unitPriceCents * item.quantity,\n'
                '    0\n'
                '  );\n'
                '  const discountCents = computeDiscountCents(subtotalCents, cart.coupons);\n'
                '  const taxCents = computeTaxCents(\n'
                '    cart.items,\n'
                '    discountCents,\n'
                '    cart.shippingCents,\n'
                '    cart.region,\n'
                '    cart.taxRateBps\n'
                '  );\n\n'
                '  // BUG: fails to clamp totalCents to >= 0 if coupons/credits exceed charges\n'
                '  const totalCents = subtotalCents - discountCents + taxCents + cart.shippingCents;\n'
                '  if (cart.coupons.some((c) => c.kind === "fixed" && c.value > subtotalCents)) {\n'
                '    return {\n'
                '      subtotalCents,\n'
                '      discountCents,\n'
                '      taxCents,\n'
                '      shippingCents: cart.shippingCents,\n'
                '      totalCents: subtotalCents - cart.coupons.reduce((s, c) => s + (c.kind === "fixed" ? c.value : 0), 0),\n'
                '    };\n'
                '  }'
            ),
            "new_text": (
                '  const itemsCopy = [...cart.items].sort((a, b) => a.sku.localeCompare(b.sku));\n\n'
                '  const subtotalCents = itemsCopy.reduce(\n'
                '    (acc, item) => acc + item.unitPriceCents * item.quantity,\n'
                '    0\n'
                '  );\n'
                '  const discountCents = computeDiscountCents(subtotalCents, cart.coupons);\n'
                '  const taxCents = computeTaxCents(\n'
                '    itemsCopy,\n'
                '    discountCents,\n'
                '    cart.shippingCents,\n'
                '    cart.region,\n'
                '    cart.taxRateBps\n'
                '  );\n\n'
                '  const totalCents = Math.max(0, subtotalCents - discountCents + taxCents + cart.shippingCents);'
            ),
        },
    )

    session.execute_tool("run_tests", {})
    final_json = json.dumps(
        {
            "root_causes": [
                "discounts.ts sorted fixed coupons before percent coupons and used float Math.round instead of half-up integer math",
                "tax.ts subtracted discount entirely from taxable subtotal instead of prorating, and taxed CA shipping unconditionally",
                "checkout.ts mutated cart.items in place and returned negative totals on oversized fixed coupons",
            ],
            "files_modified": ["src/discounts.ts", "src/tax.ts", "src/checkout.ts"],
            "tests_passed": True,
        }
    )
    return session.grade(final_json)


TASK = AgenticBenchmarkTask(
    id="agentic-repo-triage",
    title="Agentic Multi-File Bug Triage",
    short_label="Agentic",
    category="Agentic Coding",
    description="Use native tool calls to inspect a TypeScript checkout repo, patch 3 cross-file bugs against SPEC.md, and verify via tests.",
    prompt=_PROMPT,
    session_factory=RepoTriageSession,
    golden_runner=_run_golden,
    max_turns=14,
)
