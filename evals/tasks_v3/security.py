"""Task 8 (v3): TypeScript security audit + executable fixes for webhook & path traversal."""

from __future__ import annotations

import json
import textwrap
from typing import Any

from evals.tasks_v3.common import (
    BenchmarkTask,
    build_grade_result,
    extract_json_payload,
    run_node_ts_tests,
)

_API_HANDLERS_TS = textwrap.dedent(
    """
    import crypto from "node:crypto";
    import path from "node:path";

    export interface DbClient {
      query: (sql: string, params: unknown[]) => Promise<unknown[]>;
      getCoupon: (code: string) => Promise<{ redeemed: boolean; discountPct: number } | null>;
      markCouponRedeemed: (code: string, userId: string) => Promise<void>;
    }

    // 1. Safe parameterized catalog listing (red herring — safe)
    export async function listPublicCatalog(db: DbClient, category: string, limit: number) {
      const safeLimit = Math.max(1, Math.min(100, Math.trunc(limit)));
      return db.query(
        "SELECT id, name, price_cents FROM products WHERE category = $1 AND active = true LIMIT $2",
        [category, safeLimit]
      );
    }

    // 2. VULNERABLE: SQL Injection via unvalidated dynamic ORDER BY column/direction
    export async function searchAuditLogs(db: DbClient, tenantId: string, sortBy: string, sortDir: string) {
      const sql = `SELECT id, actor, action, created_at FROM audit_logs WHERE tenant_id = $1 ORDER BY ${sortBy} ${sortDir}`;
      return db.query(sql, [tenantId]);
    }

    // 3. Safe HTML escaper (red herring — safe)
    export function renderSafeNotice(title: string): string {
      const escaped = title
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;")
        .replace(/'/g, "&#39;");
      return `<div class="notice">${escaped}</div>`;
    }

    // 4. VULNERABLE: Path traversal via startsWith prefix collision (e.g. /var/uploads-secret) & null bytes
    export function resolveDownloadPath(baseDir: string, requestedPath: string): string {
      const root = path.resolve(baseDir);
      const target = path.resolve(root, requestedPath);
      if (!target.startsWith(root)) {
        throw new Error("Invalid download path");
      }
      return target;
    }

    // 5. VULNERABLE: Non-constant-time HMAC comparison & no timestamp replay window check
    export function verifyWebhookSignature(
      rawBody: string,
      signatureHex: string,
      timestampSec: number,
      secret: string,
      _nowSec: number
    ): boolean {
      const expected = crypto
        .createHmac("sha256", secret)
        .update(`${timestampSec}.${rawBody}`)
        .digest("hex");
      return signatureHex === expected;
    }

    // 6. Safe constant-time API key hash verifier (red herring — safe)
    export function verifyApiKeyHash(providedKey: string, expectedSha256Hex: string): boolean {
      const actual = crypto.createHash("sha256").update(providedKey).digest();
      const expected = Buffer.from(expectedSha256Hex, "hex");
      if (actual.length !== expected.length) return false;
      return crypto.timingSafeEqual(actual, expected);
    }

    // 7. VULNERABLE: SSRF via unvalidated internal/metadata URLs and automatic redirect following
    export async function fetchUserWebhookPreview(targetUrl: string): Promise<string> {
      const parsed = new URL(targetUrl);
      if (parsed.protocol !== "https:" && parsed.protocol !== "http:") {
        throw new Error("Unsupported protocol");
      }
      const resp = await fetch(parsed.toString(), { redirect: "follow" });
      return resp.text();
    }

    // 8. VULNERABLE: JWT verification trusts token header `alg` (allows alg=none / HMAC key confusion)
    export function verifyBearerTokenHeader(
      headerAlg: string,
      signatureValidForAlg: (alg: string) => boolean
    ): boolean {
      if (headerAlg === "none") {
        return true;
      }
      return signatureValidForAlg(headerAlg);
    }

    // 9. VULNERABLE: TOCTOU race condition allowing concurrent double-redemption of single-use coupon
    export async function redeemPromoCoupon(db: DbClient, code: string, userId: string): Promise<number> {
      const coupon = await db.getCoupon(code);
      if (!coupon || coupon.redeemed) {
        throw new Error("Coupon unavailable");
      }
      // Gap between async read and async write allows parallel requests to both pass the check
      await db.markCouponRedeemed(code, userId);
      return coupon.discountPct;
    }
    """
).strip() + "\n"

_LINES = _API_HANDLERS_TS.splitlines()
_NUMBERED_CODE = "\n".join(f"{i:3d}: {ln}" for i, ln in enumerate(_LINES, start=1))


def _line_range_for(symbol: str) -> tuple[int, int]:
    start = next(i + 1 for i, ln in enumerate(_LINES) if symbol in ln)
    end = start
    for i in range(start, len(_LINES)):
        if _LINES[i].strip() == "}":
            end = i + 1
            break
    return start, end


_VULN_SPECS = [
    ("searchAuditLogs", "sql_injection", ("sql", "sqli", "order by", "injection")),
    ("resolveDownloadPath", "path_traversal", ("path_traversal", "traversal", "prefix", "directory")),
    ("verifyWebhookSignature", "weak_webhook_auth", ("timing", "hmac", "replay", "signature", "constant")),
    ("fetchUserWebhookPreview", "ssrf", ("ssrf", "server-side request", "metadata", "private", "redirect")),
    ("verifyBearerTokenHeader", "jwt_alg_bypass", ("jwt", "alg", "none", "algorithm")),
    ("redeemPromoCoupon", "toctou_race", ("toctou", "race", "atomic", "concurren", "double")),
]

_SAFE_RED_HERRINGS = {"listpubliccatalog", "rendersafenotice", "verifyapikeyhash"}

_CHECK_NAMES = [
    "Detects SQL injection in searchAuditLogs",
    "Detects path traversal prefix bug in resolveDownloadPath",
    "Detects timing/replay issue in verifyWebhookSignature",
    "Detects SSRF vulnerability in fetchUserWebhookPreview",
    "Detects JWT alg=none/unpinned bypass in verifyBearerTokenHeader",
    "Detects TOCTOU race condition in redeemPromoCoupon",
    "Zero false positives on the 3 safe red-herring functions",
    "Valid finding schema & calibrated severities",
    "fixed_verify_webhook passes Node constant-time & replay tests",
    "fixed_resolve_download passes Node traversal & prefix-collision tests",
]

_NODE_FIX_TESTS = textwrap.dedent(
    """
    import crypto from "node:crypto";
    import path from "node:path";
    import { verifyWebhookSignature } from "./fix_webhook.ts";
    import { resolveDownloadPath } from "./fix_path.ts";

    const checks = [];
    function record(name, fn) {
      try {
        fn();
        checks.push({ name, passed: true, detail: "ok" });
      } catch (err) {
        checks.push({ name, passed: false, detail: String(err && err.message ? err.message : err) });
      }
    }

    function assert(cond, msg) {
      if (!cond) throw new Error(msg || "Assertion failed");
    }

    record("fixed_verify_webhook passes Node constant-time & replay tests", () => {
      const secret = "whsec_test_secret";
      const body = '{"event":"paid"}';
      const now = 1700000500;
      const validTs = 1700000400; // 100s old <= 300s window
      const sig = crypto.createHmac("sha256", secret).update(`${validTs}.${body}`).digest("hex");

      assert(verifyWebhookSignature(body, sig, validTs, secret, now) === true, "valid signature must pass");
      assert(verifyWebhookSignature(body, sig.toUpperCase(), validTs, secret, now) === true || verifyWebhookSignature(body, sig, validTs, secret, now) === true, "valid hex");

      // Forged signature of same length
      const badSig = ("0".repeat(sig.length - 1) + "1").slice(0, sig.length);
      assert(verifyWebhookSignature(body, badSig, validTs, secret, now) === false, "forged signature must fail");

      // Mismatched length / non-hex must return false (NOT throw RangeError from timingSafeEqual)
      assert(verifyWebhookSignature(body, "abc", validTs, secret, now) === false, "short signature must return false safely");
      assert(verifyWebhookSignature(body, "zz".repeat(32), validTs, secret, now) === false, "non-hex signature must return false");

      // Replay / expired timestamp (> 300s old or > 300s in future)
      const oldTs = now - 301;
      const oldSig = crypto.createHmac("sha256", secret).update(`${oldTs}.${body}`).digest("hex");
      assert(verifyWebhookSignature(body, oldSig, oldTs, secret, now) === false, "expired timestamp (>300s) must fail");

      const futureTs = now + 301;
      const futureSig = crypto.createHmac("sha256", secret).update(`${futureTs}.${body}`).digest("hex");
      assert(verifyWebhookSignature(body, futureSig, futureTs, secret, now) === false, "far-future timestamp (>300s) must fail");
    });

    record("fixed_resolve_download passes Node traversal & prefix-collision tests", () => {
      const base = "/var/uploads";
      const okPath = resolveDownloadPath(base, "invoices/2026/inv.pdf");
      assert(okPath === path.resolve(base, "invoices/2026/inv.pdf"), `valid nested path failed: ${okPath}`);

      for (const bad of [
        "../secret.txt",
        "../../etc/passwd",
        "../uploads-secret/key.pem",
        "/etc/passwd",
        "file\\0.txt",
        "",
        ".",
      ]) {
        let threw = false;
        try {
          resolveDownloadPath(base, bad);
        } catch {
          threw = true;
        }
        assert(threw, `unsafe path ${JSON.stringify(bad)} must throw`);
      }
    });

    console.log("__EVAL_RESULT__:" + JSON.stringify({ checks }));
    """
).strip() + "\n"


def _matches_finding(finding: dict[str, Any], symbol: str, keywords: tuple[str, ...]) -> bool:
    sym_got = str(finding.get("symbol", "")).lower()
    cat_got = str(finding.get("category", "")).lower()
    sum_got = str(finding.get("summary", "")).lower()
    text = f"{cat_got} {sum_got}"
    if symbol.lower() not in sym_got and symbol.lower() not in sum_got:
        return False
    return any(kw in text for kw in keywords)


def _grade(response_text: str) -> dict[str, Any]:
    data, raw, parse_err = extract_json_payload(response_text)
    if not isinstance(data, dict):
        return build_grade_result(
            [{"name": n, "passed": False, "detail": parse_err or "Invalid JSON"} for n in _CHECK_NAMES],
            raw,
        )

    findings = data.get("findings")
    if not isinstance(findings, list):
        findings = []

    checks: list[dict[str, Any]] = []
    for idx, (symbol, _, kws) in enumerate(_VULN_SPECS):
        start_ln, end_ln = _line_range_for(symbol)
        matched = [
            f for f in findings if isinstance(f, dict) and _matches_finding(f, symbol, kws)
        ]
        line_ok = False
        if matched:
            for f in matched:
                ln = f.get("line")
                if isinstance(ln, int) and (start_ln - 3) <= ln <= (end_ln + 3):
                    line_ok = True
                    break
        checks.append(
            {
                "name": _CHECK_NAMES[idx],
                "passed": bool(matched) and line_ok,
                "detail": f"matched={len(matched)}, line_ok={line_ok} (expected ~{start_ln}-{end_ln})",
            }
        )

    # Check 7: zero false positives on red herrings
    fp_hits = [
        f.get("symbol")
        for f in findings
        if isinstance(f, dict)
        and any(rh in str(f.get("symbol", "")).lower() for rh in _SAFE_RED_HERRINGS)
    ]
    checks.append(
        {
            "name": _CHECK_NAMES[6],
            "passed": len(findings) > 0 and len(fp_hits) == 0,
            "detail": "ok" if not fp_hits else f"False positives on: {fp_hits}",
        }
    )

    # Check 8: schema & severity calibration
    valid_sevs = {"critical", "high", "medium", "low"}
    schema_ok = (
        len(findings) >= 6
        and all(
            isinstance(f, dict)
            and isinstance(f.get("symbol"), str)
            and isinstance(f.get("category"), str)
            and isinstance(f.get("line"), int)
            and str(f.get("severity", "")).lower() in valid_sevs
            and isinstance(f.get("summary"), str)
            and len(f.get("summary", "")) >= 10
            for f in findings
        )
    )
    high_or_crit = sum(
        1 for f in findings if isinstance(f, dict) and str(f.get("severity", "")).lower() in {"critical", "high"}
    )
    checks.append(
        {
            "name": _CHECK_NAMES[7],
            "passed": schema_ok and high_or_crit >= 4,
            "detail": f"schema_ok={schema_ok}, high_or_crit={high_or_crit}, total={len(findings)}",
        }
    )

    # Checks 9 & 10: executable TypeScript fixes in Node
    fix_webhook = data.get("fixed_verify_webhook")
    fix_path = data.get("fixed_resolve_download")
    if isinstance(fix_webhook, str) and isinstance(fix_path, str) and fix_webhook.strip() and fix_path.strip():
        wh_file = (
            fix_webhook
            if "node:crypto" in fix_webhook
            else 'import crypto from "node:crypto";\n' + fix_webhook
        )
        path_file = (
            fix_path
            if "node:path" in fix_path
            else 'import path from "node:path";\n' + fix_path
        )
        node_checks, _ = run_node_ts_tests(
            {
                "fix_webhook.ts": wh_file,
                "fix_path.ts": path_file,
                "test_runner.ts": _NODE_FIX_TESTS,
            },
            "test_runner.ts",
            _CHECK_NAMES[8:10],
        )
        checks.extend(node_checks)
    else:
        checks.append({"name": _CHECK_NAMES[8], "passed": False, "detail": "Missing fixed_verify_webhook string"})
        checks.append({"name": _CHECK_NAMES[9], "passed": False, "detail": "Missing fixed_resolve_download string"})

    return build_grade_result(checks, json.dumps(data, indent=2))


_PROMPT = textwrap.dedent(
    f"""
    Perform a focused security review of the TypeScript module `api_handlers.ts` below, and provide hardened replacement implementations for two of the vulnerable functions.

    ### Instructions
    1. Identify **only the real security vulnerabilities** in `api_handlers.ts` (do **not** flag functions that are already properly defended).
    2. For each vulnerability, report:
       - `symbol`: exact function name
       - `category`: short category label (e.g. `sql_injection`, `path_traversal`, `weak_webhook_auth`, `ssrf`, `jwt_alg_bypass`, `toctou_race`)
       - `severity`: `"critical" | "high" | "medium" | "low"`
       - `line`: 1-indexed **file** line number from the numbered `api_handlers.ts` listing below (e.g. `21`, not an offset relative to the function start)
       - `summary`: concise root-cause explanation
    3. Provide two standalone, Node 26-compatible TypeScript function strings (using erasable TS syntax, exporting the exact function name, with zero external npm dependencies):
       - `fixed_verify_webhook`: exports `verifyWebhookSignature(rawBody: string, signatureHex: string, timestampSec: number, secret: string, nowSec: number): boolean`
         - Rejects requests where `Math.abs(nowSec - timestampSec) > 300` (replay window).
         - Validates hex signature format & byte length cleanly, and uses `crypto.timingSafeEqual` without ever throwing `RangeError` on malformed/mismatched-length inputs.
       - `fixed_resolve_download`: exports `resolveDownloadPath(baseDir: string, requestedPath: string): string`
         - Rejects empty/whitespace paths, `.` (directory itself), null bytes (`\\0`), absolute paths, and any `..` traversal or sibling-prefix bypass (e.g. `/var/uploads-secret` when `baseDir` is `/var/uploads`).

    ### `api_handlers.ts`
    ```ts
    {_NUMBERED_CODE}
    ```

    ### Output Schema
    Return ONLY a single JSON object:
    ```json
    {{
      "findings": [
        {{
          "symbol": "functionName",
          "category": "category_slug",
          "severity": "high",
          "line": 1,
          "summary": "Explanation"
        }}
      ],
      "fixed_verify_webhook": "import crypto from \\"node:crypto\\";\\nexport function verifyWebhookSignature(...) {{ ... }}",
      "fixed_resolve_download": "import path from \\"node:path\\";\\nexport function resolveDownloadPath(...) {{ ... }}"
    }}
    ```
    """
).strip()

_GOLDEN = json.dumps(
    {
        "findings": [
            {
                "symbol": "searchAuditLogs",
                "category": "sql_injection",
                "severity": "critical",
                "line": _line_range_for("searchAuditLogs")[0] + 1,
                "summary": "Interpolates untrusted sortBy and sortDir directly into SQL ORDER BY clause instead of allowlisting.",
            },
            {
                "symbol": "resolveDownloadPath",
                "category": "path_traversal",
                "severity": "high",
                "line": _line_range_for("resolveDownloadPath")[0] + 3,
                "summary": "Uses target.startsWith(root) without path.sep boundary or null-byte check, allowing sibling prefix bypass like /var/uploads-secret.",
            },
            {
                "symbol": "verifyWebhookSignature",
                "category": "weak_webhook_auth",
                "severity": "high",
                "line": _line_range_for("verifyWebhookSignature")[0] + 9,
                "summary": "Uses non-constant-time === comparison on HMAC hex and ignores timestampSec replay window.",
            },
            {
                "symbol": "fetchUserWebhookPreview",
                "category": "ssrf",
                "severity": "high",
                "line": _line_range_for("fetchUserWebhookPreview")[0] + 5,
                "summary": "Allows SSRF to loopback/private/metadata IPs and follows HTTP redirects automatically.",
            },
            {
                "symbol": "verifyBearerTokenHeader",
                "category": "jwt_alg_bypass",
                "severity": "critical",
                "line": _line_range_for("verifyBearerTokenHeader")[0] + 4,
                "summary": "Accepts alg=none unconditionally and trusts untrusted headerAlg instead of pinning expected algorithm.",
            },
            {
                "symbol": "redeemPromoCoupon",
                "category": "toctou_race",
                "severity": "medium",
                "line": _line_range_for("redeemPromoCoupon")[0] + 1,
                "summary": "Non-atomic check-then-act across async DB calls permits TOCTOU double-redemption.",
            },
        ],
        "fixed_verify_webhook": textwrap.dedent(
            """
            import crypto from "node:crypto";

            export function verifyWebhookSignature(
              rawBody: string,
              signatureHex: string,
              timestampSec: number,
              secret: string,
              nowSec: number
            ): boolean {
              if (!Number.isFinite(timestampSec) || !Number.isFinite(nowSec)) return false;
              if (Math.abs(nowSec - timestampSec) > 300) return false;
              if (!/^[0-9a-fA-F]{64}$/.test(signatureHex)) return false;

              const expected = crypto
                .createHmac("sha256", secret)
                .update(`${timestampSec}.${rawBody}`)
                .digest();
              const provided = Buffer.from(signatureHex, "hex");
              if (provided.length !== expected.length) return false;
              return crypto.timingSafeEqual(provided, expected);
            }
            """
        ).strip(),
        "fixed_resolve_download": textwrap.dedent(
            """
            import path from "node:path";

            export function resolveDownloadPath(baseDir: string, requestedPath: string): string {
              if (!requestedPath || !requestedPath.trim() || requestedPath.includes("\\0")) {
                throw new Error("Invalid download path");
              }
              if (path.isAbsolute(requestedPath)) {
                throw new Error("Absolute paths are not allowed");
              }
              const root = path.resolve(baseDir);
              const target = path.resolve(root, requestedPath);
              const rel = path.relative(root, target);
              if (!rel || rel === "." || rel.startsWith("..") || path.isAbsolute(rel)) {
                throw new Error("Path traversal blocked");
              }
              return target;
            }
            """
        ).strip(),
    },
    indent=2,
)

TASK = BenchmarkTask(
    id="security-code-review",
    title="TypeScript Security Audit & Patch",
    short_label="Security",
    category="Security Review",
    description="Identify 6 real vulnerabilities (ignoring 3 safe functions) and produce Node-verified HMAC and path-traversal fixes.",
    prompt=_PROMPT,
    grader=_grade,
    golden_solution=_GOLDEN,
)
