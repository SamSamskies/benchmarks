"""Task 4 (v3): Technical Incident Postmortem + Customer Status Update with strict constraints."""

from __future__ import annotations

import re
import textwrap
from typing import Any

from evals.tasks_v3.common import BenchmarkTask, build_grade_result, strip_thinking_blocks

_BANNED_CLICHES = [
    "at the end of the day",
    "moving forward",
    "deep dive",
    "synergy",
    "paradigm shift",
    "low-hanging fruit",
    "needle in a haystack",
    "we apologize for any inconvenience",
    "rest assured",
    "abundance of caution",
]

_FORBIDDEN_CUSTOMER_LEAKS = [
    "pg_bouncer_shard_04",
    "billing_pii_vault",
    "8f3c2a1",
    "marcus vance",
    "priya nair",
    "elena rostova",
    "@marcus",
    "@priya",
    "@elena",
]


def _extract_sections(md: str) -> tuple[str, dict[str, str], str]:
    cleaned = strip_thinking_blocks(md)
    m_int = re.search(r"^##\s+Internal Engineering Postmortem\s*$", cleaned, flags=re.MULTILINE)
    m_cust = re.search(r"^##\s+Customer-Facing Status Update\s*$", cleaned, flags=re.MULTILINE)
    if not m_int or not m_cust or m_cust.start() <= m_int.end():
        return "", {}, ""
    internal_body = cleaned[m_int.end() : m_cust.start()].strip()
    customer_body = cleaned[m_cust.end() :].strip()

    sub_headers = list(re.finditer(r"^###\s+(.+?)\s*$", internal_body, flags=re.MULTILINE))
    subs: dict[str, str] = {}
    for idx, m in enumerate(sub_headers):
        title = m.group(1).strip()
        start = m.end()
        end = sub_headers[idx + 1].start() if idx + 1 < len(sub_headers) else len(internal_body)
        subs[title] = internal_body[start:end].strip()

    return internal_body, subs, customer_body


def _word_count(text: str) -> int:
    lines = [ln for ln in text.splitlines() if not re.match(r"^\s*#{1,6}\s+", ln)]
    body = "\n".join(lines).strip()
    if not body:
        return 0
    return len(re.findall(r"\S+", body))


def _grade(response_text: str) -> dict[str, Any]:
    cleaned = strip_thinking_blocks(response_text)
    internal_body, subs, customer_body = _extract_sections(cleaned)
    req_subs = ["Executive Summary", "Timeline (UTC)", "Root Cause & Contributing Factors", "Action Items"]

    checks: list[dict[str, Any]] = []

    # 1. Exact section structure
    has_structure = bool(internal_body and customer_body and all(k in subs for k in req_subs))
    checks.append(
        {
            "name": "Exact required Markdown sections & subsections",
            "passed": has_structure,
            "detail": f"found subsections={list(subs.keys())}" if not has_structure else "ok",
        }
    )

    if not has_structure:
        for name in [
            "Executive Summary within 60-110 words",
            "Timeline includes exact UTC timestamps and TTD/TTM/duration",
            "Identifies commit 8f3c2a1 pool leak & rejects Redis red herring",
            "Blameless postmortem framing (no individual blame)",
            "Action Items Markdown table with >=4 rows and Owner/Priority/Due Date",
            "Customer Update within 100-160 words",
            "Customer Update leaks zero internal names, tables, or commit SHAs",
            "Customer Update states UTC window, impact, zero data loss, next steps",
            "Readable prose (avg sentence <= 22 words) & zero banned clichés",
        ]:
            checks.append({"name": name, "passed": False, "detail": "Missing required Markdown structure"})
        return build_grade_result(checks, cleaned)

    # 2. Exec summary word count (60-110)
    exec_text = subs["Executive Summary"]
    exec_wc = _word_count(exec_text)
    checks.append(
        {
            "name": "Executive Summary within 60-110 words",
            "passed": 60 <= exec_wc <= 110,
            "detail": f"word_count={exec_wc}",
        }
    )

    # 3. Timeline timestamps & derived metrics
    tl_text = subs["Timeline (UTC)"]
    full_internal = internal_body.lower()
    has_times = all(t in internal_body for t in ("14:12", "14:19", "14:47"))
    has_ttd = bool(re.search(r"(?:ttd|time to detect\w*)[^0-9]{0,20}7\s*(?:m|min)", full_internal))
    has_ttm = bool(re.search(r"(?:ttm|time to mitigat\w*)[^0-9]{0,20}28\s*(?:m|min)", full_internal))
    has_dur = bool(re.search(r"\b35\s*(?:m|min)", full_internal))
    has_err_rate = "41.5%" in internal_body or "41.5 %" in internal_body
    c3_ok = has_times and has_ttd and has_ttm and has_dur and has_err_rate
    checks.append(
        {
            "name": "Timeline includes exact UTC timestamps and TTD/TTM/duration",
            "passed": c3_ok,
            "detail": f"times={has_times}, ttd7={has_ttd}, ttm28={has_ttm}, dur35={has_dur}, err41.5={has_err_rate}",
        }
    )

    # 4. True root cause vs disproven Redis red herring
    rc_text = subs["Root Cause & Contributing Factors"]
    rc_low = rc_text.lower()
    has_commit = "8f3c2a1" in rc_low
    has_leak = ("connection" in rc_low or "pool" in rc_low) and ("leak" in rc_low or "unclosed" in rc_low or "exhaust" in rc_low or "held" in rc_low or "release" in rc_low)
    rejects_redis = "redis" in rc_low and any(w in rc_low for w in ("not ", "red herring", "ruled out", "unrelated", "disproven", "symptom", "healthy", "normal"))
    checks.append(
        {
            "name": "Identifies commit 8f3c2a1 pool leak & rejects Redis red herring",
            "passed": has_commit and has_leak and rejects_redis,
            "detail": f"commit={has_commit}, pool_leak={has_leak}, rejects_redis={rejects_redis}",
        }
    )

    # 5. Blameless framing
    blaming_patterns = [
        r"\b(marcus|priya|elena)\s+(?:broke|caused|failed to|negligent|careless|at fault|blamed)",
        r"\bhuman error\b",
        r"\bfault of\b",
    ]
    blame_hit = any(re.search(p, full_internal) for p in blaming_patterns)
    checks.append(
        {
            "name": "Blameless postmortem framing (no individual blame)",
            "passed": not blame_hit,
            "detail": "ok" if not blame_hit else "Detected blaming phrasing in postmortem",
        }
    )

    # 6. Action items markdown table (>=4 data rows, Owner/Priority/Due Date)
    ai_text = subs["Action Items"]
    table_lines = [ln.strip() for ln in ai_text.splitlines() if ln.strip().startswith("|")]
    sep_idx = next((idx for idx, ln in enumerate(table_lines) if re.match(r"^\|[\s:|\-]+\|$", ln)), -1)
    header_line = table_lines[0].lower() if table_lines else ""
    data_rows = table_lines[sep_idx + 1 :] if sep_idx != -1 else []
    has_cols = all(col in header_line for col in ("owner", "priority", "due"))
    valid_rows = [
        r for r in data_rows
        if len([c.strip() for c in r.strip("|").split("|") if c.strip()]) >= 4
    ]
    checks.append(
        {
            "name": "Action Items Markdown table with >=4 rows and Owner/Priority/Due Date",
            "passed": sep_idx >= 1 and has_cols and len(valid_rows) >= 4,
            "detail": f"cols_ok={has_cols}, rows={len(valid_rows)}",
        }
    )

    # 7. Customer update word count (100-160)
    cust_wc = _word_count(customer_body)
    checks.append(
        {
            "name": "Customer Update within 100-160 words",
            "passed": 100 <= cust_wc <= 160,
            "detail": f"word_count={cust_wc}",
        }
    )

    # 8. Zero internal leakage in customer update
    cust_low = customer_body.lower()
    leaks = [term for term in _FORBIDDEN_CUSTOMER_LEAKS if term in cust_low]
    checks.append(
        {
            "name": "Customer Update leaks zero internal names, tables, or commit SHAs",
            "passed": len(leaks) == 0,
            "detail": "ok" if not leaks else f"Leaked: {leaks}",
        }
    )

    # 9. Customer update completeness
    has_window = ("14:12" in customer_body and "14:47" in customer_body and "utc" in cust_low)
    has_impact = ("checkout" in cust_low or "payment" in cust_low) and ("41.5%" in customer_body or "failed" in cust_low or "errors" in cust_low)
    has_no_loss = any(p in cust_low for p in ("no data", "no customer data", "zero data", "not lost", "intact", "no payment data"))
    has_next = any(p in cust_low for p in ("prevent", "safeguard", "next", "monitor", "testing", "automated", "follow-up"))
    checks.append(
        {
            "name": "Customer Update states UTC window, impact, zero data loss, next steps",
            "passed": has_window and has_impact and has_no_loss and has_next,
            "detail": f"window={has_window}, impact={has_impact}, no_loss={has_no_loss}, next={has_next}",
        }
    )

    # 10. Readability & zero banned cliches
    prose = exec_text + "\n" + rc_text + "\n" + customer_body
    prose_low = prose.lower()
    cliche_hits = [c for c in _BANNED_CLICHES if c in cleaned.lower()]
    sentences = [s.strip() for s in re.split(r"[.!?]+(?:\s+|$)", prose) if len(s.strip().split()) >= 2]
    avg_sent_len = (sum(len(s.split()) for s in sentences) / len(sentences)) if sentences else 99.0
    checks.append(
        {
            "name": "Readable prose (avg sentence <= 22 words) & zero banned clichés",
            "passed": len(cliche_hits) == 0 and avg_sent_len <= 22.0,
            "detail": f"avg_sentence_words={avg_sent_len:.1f}, cliches={cliche_hits}",
        }
    )

    return build_grade_result(checks, cleaned)


_PROMPT = textwrap.dedent(
    """
    Synthesize the raw incident log below into two deliverables: an **Internal Engineering Postmortem** and a **Customer-Facing Status Update**.

    ### Raw Incident Artifacts (2026-09-14)
    - **14:10 UTC**: `deploy-bot` rolled out `checkout-api v4.18.0` (includes commit `8f3c2a1` by Marcus Vance refactoring retry middleware).
    - **14:12 UTC**: Customer checkout HTTP 503 error rate jumps from 0.05% baseline to **41.5%** peak (affecting EU and US checkout API requests). Customer data and `billing_pii_vault` remained intact with zero data loss or double-charges.
    - **14:19 UTC**: PagerDuty page fires (`High 5xx Rate on checkout-api`); Priya Nair (on-call) acknowledges immediately.
    - **14:24 UTC**: Slack `#inc-2091`:
      - `[14:24] @priya`: Seeing Redis cache misses tick up slightly on `redis-session-02`, maybe Redis evicted keys and overloaded checkout?
      - `[14:29] @elena (SRE)`: Checked `redis-session-02` — CPU 12%, hit rate 98.4%, evictions 0. Redis is fine, that's a red herring from retries.
      - `[14:33] @elena`: Found it! `pg_bouncer_shard_04` active connections pegged at 500/500 max. Commit `8f3c2a1` opens a transaction connection before calling the external fraud check, and on timeout exceptions it returns early without releasing the pool connection back to `pg_bouncer_shard_04`.
    - **14:39 UTC**: `@marcus` initiates rollback to `checkout-api v4.17.9`.
    - **14:47 UTC**: Rollback completes; `pg_bouncer_shard_04` pool utilization drops to 18% and checkout error rate returns to 0.04% (full recovery).
    - **15:05 UTC**: Incident closed.

    ### Exact Formatting & Content Constraints
    1. Output **ONLY** Markdown containing these exact two top-level `##` sections (and exact `###` subsections under the first):
       - `## Internal Engineering Postmortem`
         - `### Executive Summary` (**60 to 110 words**, whitespace-separated, excluding the heading)
         - `### Timeline (UTC)` (must include `14:12`, `14:19`, `14:47`, derived **TTD = 7 min**, **TTM = 28 min**, total incident **duration = 35 min**, and `41.5%` peak error rate)
         - `### Root Cause & Contributing Factors` (must cite commit `8f3c2a1`, explain the connection-pool leak on timeout exceptions, explicitly note why the Redis hypothesis was ruled out, and maintain strict **blameless** framing focused on system safeguards rather than blaming individuals)
         - `### Action Items` (must be a Markdown table with at least **4 rows** and columns including `Action`, `Owner`, `Priority`, and `Due Date`)
       - `## Customer-Facing Status Update` (**100 to 160 words**, excluding the heading)
         - Must state the exact **UTC** outage window (`14:12` to `14:47 UTC`), affected functionality and peak `41.5%` error impact, explicit confirmation of **no data loss**, and concrete preventive next steps.
         - Must **NOT** leak internal employee names (`Marcus Vance`, `Priya Nair`, `Elena Rostova`), internal infrastructure/table names (`pg_bouncer_shard_04`, `billing_pii_vault`), or commit SHA (`8f3c2a1`).
    2. Keep prose crisp across both documents (average sentence length `<= 22` words) and avoid banned corporate clichés (`at the end of the day`, `moving forward`, `deep dive`, `we apologize for any inconvenience`, `rest assured`, `abundance of caution`).
    """
).strip()

_GOLDEN = textwrap.dedent(
    """
    ## Internal Engineering Postmortem

    ### Executive Summary
    On 2026-09-14 from 14:12 to 14:47 UTC, checkout API requests experienced a 41.5% peak failure rate for 35 minutes. A newly deployed retry middleware change (commit `8f3c2a1`) leaked database pool connections whenever fraud-check calls timed out, exhausting `pg_bouncer_shard_04`. PagerDuty alerted at 14:19 UTC (TTD: 7 min), and rolling back to `v4.17.9` restored service at 14:47 UTC (TTM: 28 min). No customer data was lost or corrupted.

    ### Timeline (UTC)
    - **14:10 UTC**: `checkout-api v4.18.0` deployed with commit `8f3c2a1`.
    - **14:12 UTC**: Checkout HTTP 503 rate spiked from 0.05% to **41.5%**.
    - **14:19 UTC**: PagerDuty alerted; on-call acknowledged (**TTD: 7 min**).
    - **14:29 UTC**: Redis cache ruled out as a symptom (98.4% hit rate, zero evictions).
    - **14:33 UTC**: Exhaustion of `pg_bouncer_shard_04` (500/500 connections) traced to leaked connections on timeout paths.
    - **14:47 UTC**: Rollback to `v4.17.9` completed; error rate returned to 0.04% (**TTM: 28 min**, **total duration: 35 min**).

    ### Root Cause & Contributing Factors
    The incident stemmed from a resource-management defect introduced in commit `8f3c2a1`. Under `v4.18.0`, the checkout handler acquired a database connection before invoking the external fraud service. When fraud checks timed out, an early exception return bypassed connection release, saturating `pg_bouncer_shard_04` at 500 active connections.

    An initial Redis eviction hypothesis was ruled out after telemetry confirmed 98.4% hit rates and zero evictions. Missing pool-leak integration tests and slow alert thresholds delayed automated detection and rollback.

    ### Action Items
    | Action | Owner | Priority | Due Date |
    | --- | --- | --- | --- |
    | Wrap DB connection acquisition in try/finally release guard | Checkout Platform | P0 | 2026-09-16 |
    | Add CI connection-leak assertion under simulated timeout faults | Core Eng | P1 | 2026-09-21 |
    | Lower 5xx burn-rate alert window from 7 min to 2 min | SRE | P1 | 2026-09-18 |
    | Enable automated canary rollback when pool saturation exceeds 85% | Release Eng | P2 | 2026-09-25 |

    ## Customer-Facing Status Update

    On September 14, 2026, between 14:12 and 14:47 UTC, our checkout service experienced elevated HTTP 503 errors. During this 35-minute window, failed requests peaked at 41.5% across EU and US regions. We identified that a recent service release mishandled database connections during upstream timeouts, which exhausted capacity.

    At 14:39 UTC, our engineering team initiated a rollback to the prior stable version. Full service recovery completed at 14:47 UTC, and error rates returned to normal baseline levels.

    We verified that no customer data or billing records were lost, exposed, or double-charged during the disruption. Any failed checkout attempts can be safely retried.

    To prevent similar incidents, we are adding automated timeout-fault tests to our release pipeline and tightening database pool alerts. We are also configuring faster automated rollbacks when connection capacity degrades.
    """
).strip()

TASK = BenchmarkTask(
    id="writing-incident-postmortem",
    title="Incident Postmortem & Status Update",
    short_label="Writing",
    category="Technical Writing",
    description="Distill noisy Slack/PagerDuty logs into a blameless postmortem and leak-free customer update under tight word budgets.",
    prompt=_PROMPT,
    grader=_grade,
    golden_solution=_GOLDEN,
)
