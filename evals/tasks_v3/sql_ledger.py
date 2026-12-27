"""Task 6 (v3): Temporal multi-currency SaaS billing ledger & Net Dollar Retention SQL."""

from __future__ import annotations

import sqlite3
import textwrap
from typing import Any

from evals.tasks_v3.common import BenchmarkTask, build_grade_result, extract_code_block

_SCHEMA_AND_SEED = textwrap.dedent(
    """
    CREATE TABLE months (
        month TEXT PRIMARY KEY
    );
    CREATE TABLE customers (
        id INTEGER PRIMARY KEY,
        name TEXT NOT NULL,
        segment TEXT NOT NULL
    );
    CREATE TABLE fx_rates (
        currency TEXT NOT NULL,
        rate_date TEXT NOT NULL,
        usd_per_unit REAL NOT NULL,
        PRIMARY KEY (currency, rate_date)
    );
    CREATE TABLE invoices (
        id INTEGER PRIMARY KEY,
        invoice_num TEXT NOT NULL,
        revision INTEGER NOT NULL,
        customer_id INTEGER NOT NULL,
        issued_date TEXT NOT NULL,
        billing_month TEXT NOT NULL,
        currency TEXT NOT NULL,
        amount_minor INTEGER NOT NULL,
        status TEXT NOT NULL -- 'issued' or 'void'
    );
    CREATE TABLE credit_notes (
        id INTEGER PRIMARY KEY,
        customer_id INTEGER NOT NULL,
        posted_date TEXT NOT NULL,
        effective_month TEXT NOT NULL,
        currency TEXT NOT NULL,
        amount_minor INTEGER NOT NULL
    );

    INSERT INTO months (month) VALUES
        ('2026-01'), ('2026-02'), ('2026-03'), ('2026-04');

    INSERT INTO customers (id, name, segment) VALUES
        (1, 'Acme', 'enterprise'),
        (2, 'Beta', 'midmarket'),
        (3, 'Gamma', 'enterprise'),
        (4, 'Delta', 'smb');

    INSERT INTO fx_rates (currency, rate_date, usd_per_unit) VALUES
        ('USD', '2026-01-01', 1.0),
        ('EUR', '2026-01-01', 1.10),
        ('EUR', '2026-02-10', 1.20),
        ('EUR', '2026-03-01', 1.05),
        ('GBP', '2026-01-01', 1.25),
        ('GBP', '2026-02-15', 1.30);

    INSERT INTO invoices (id, invoice_num, revision, customer_id, issued_date, billing_month, currency, amount_minor, status) VALUES
        -- 2026-01: Customer 1 = $100.00 (10000); Customer 2 = EUR 100.00 @ 1.10 = $110.00 (11000); rev 1 superseded
        (1, 'INV-101', 1, 1, '2026-01-05', '2026-01', 'USD', 8000, 'issued'),
        (2, 'INV-101', 2, 1, '2026-01-06', '2026-01', 'USD', 10000, 'issued'),
        (3, 'INV-102', 1, 2, '2026-01-12', '2026-01', 'EUR', 10000, 'issued'),
        -- Voided invoice for customer 3 in 2026-01 (latest revision is void)
        (4, 'INV-103', 1, 3, '2026-01-15', '2026-01', 'USD', 5000, 'issued'),
        (5, 'INV-103', 2, 3, '2026-01-16', '2026-01', 'USD', 5000, 'void'),

        -- 2026-02:
        -- Customer 1 expands to $150.00 (15000)
        (6, 'INV-201', 1, 1, '2026-02-05', '2026-02', 'USD', 15000, 'issued'),
        -- Customer 2 billed on 2026-02-12 -> EUR @ 1.20 (from 2026-02-10) * 10000 = 12000; minus retroactive credit below!
        (7, 'INV-202', 1, 2, '2026-02-12', '2026-02', 'EUR', 10000, 'issued'),
        -- New Customer 3 starts in 2026-02: GBP 100.00 on 2026-02-10 -> uses 2026-01-01 GBP rate 1.25 = 12500
        (8, 'INV-203', 1, 3, '2026-02-10', '2026-02', 'GBP', 10000, 'issued'),

        -- 2026-03:
        -- Customer 1: $150.00 (15000)
        (9, 'INV-301', 1, 1, '2026-03-04', '2026-03', 'USD', 15000, 'issued'),
        -- Customer 2 churns (0); Customer 3 expands to GBP 200.00 on 2026-03-05 -> GBP @ 1.30 = 26000
        (10, 'INV-302', 1, 3, '2026-03-05', '2026-03', 'GBP', 20000, 'issued'),
        -- New Customer 4 starts in 2026-03: EUR 50.00 on 2026-03-02 -> EUR @ 1.05 = 5250
        (11, 'INV-303', 1, 4, '2026-03-02', '2026-03', 'EUR', 5000, 'issued');
        -- 2026-04: zero activity

    INSERT INTO credit_notes (id, customer_id, posted_date, effective_month, currency, amount_minor) VALUES
        -- Posted in 2026-03-02, but effective_month is 2026-02! Uses posted_date (2026-03-02) EUR FX = 1.05 -> 2000 * 1.05 = 2100
        (1, 2, '2026-03-02', '2026-02', 'EUR', 2000),
        -- Customer 1 credit in 2026-03: USD 1000
        (2, 1, '2026-03-10', '2026-03', 'USD', 1000);
    """
).strip()

_CHECK_NAMES = [
    "Valid single SQLite SELECT query",
    "Exact 6 output column names",
    "Returns all 4 months sorted ASC (including 2026-04)",
    "2026-04 zero-activity month shows 0/0/0/0 and ndr_pct=0.0",
    "2026-01 excludes voided/superseded revisions (gross=21000)",
    "2026-01 active=2 and ndr_pct is NULL (no prior cohort)",
    "2026-02 applies as-of FX rates accurately (gross=39500)",
    "2026-02 includes retroactive 2026-03 credit note (credits=2100, net=37400)",
    "2026-02 cohort NDR == 118.6% (excludes new customer 3 from cohort)",
    "2026-03 gross=46250, credits=1000, net=45250, active=3, ndr_pct=107.0%",
]


def _grade(response_text: str) -> dict[str, Any]:
    sql = extract_code_block(response_text, ("sql", "sqlite"))
    sql_clean = sql.strip().rstrip(";").strip()
    checks: list[dict[str, Any]] = []

    expected_cols = [
        "month",
        "gross_usd_cents",
        "credits_usd_cents",
        "net_mrr_usd_cents",
        "active_paying_customers",
        "ndr_pct",
    ]

    def fail_rest(reason: str) -> None:
        while len(checks) < 10:
            checks.append({"name": _CHECK_NAMES[len(checks)], "passed": False, "detail": reason})

    if not sql_clean:
        fail_rest("Empty SQL output")
        return build_grade_result(checks, sql)

    conn = sqlite3.connect(":memory:")
    try:
        conn.executescript(_SCHEMA_AND_SEED)
        steps = 0

        def progress_cb() -> int:
            nonlocal steps
            steps += 1
            return 1 if steps > 300_000 else 0

        conn.set_progress_handler(progress_cb, 1000)
        cur = conn.execute(sql_clean)
        rows = cur.fetchall()
        col_names = [d[0] for d in (cur.description or [])]
    except Exception as exc:
        conn.close()
        fail_rest(f"{type(exc).__name__}: {exc}")
        return build_grade_result(checks, sql)
    conn.close()

    checks.append({"name": _CHECK_NAMES[0], "passed": True, "detail": "ok"})
    checks.append({"name": _CHECK_NAMES[1], "passed": col_names == expected_cols, "detail": f"got {col_names}"})

    if len(col_names) != 6 or len(rows) != 4:
        checks.append({"name": _CHECK_NAMES[2], "passed": False, "detail": f"rows={len(rows)}, cols={col_names}"})
        fail_rest("Row/column mismatch")
        return build_grade_result(checks, sql)

    months = [r[0] for r in rows]
    checks.append({"name": _CHECK_NAMES[2], "passed": months == ["2026-01", "2026-02", "2026-03", "2026-04"], "detail": f"got {months}"})

    by_m = {r[0]: r for r in rows}
    m1, m2, m3, m4 = by_m["2026-01"], by_m["2026-02"], by_m["2026-03"], by_m["2026-04"]

    checks.append(
        {
            "name": _CHECK_NAMES[3],
            "passed": m4[1] == 0 and m4[2] == 0 and m4[3] == 0 and m4[4] == 0 and m4[5] is not None and abs(float(m4[5]) - 0.0) < 0.05,
            "detail": f"2026-04={m4}",
        }
    )
    checks.append(
        {
            "name": _CHECK_NAMES[4],
            "passed": m1[1] == 21000 and m1[2] == 0 and m1[3] == 21000,
            "detail": f"2026-01={m1}",
        }
    )
    checks.append(
        {
            "name": _CHECK_NAMES[5],
            "passed": m1[4] == 2 and m1[5] is None,
            "detail": f"active={m1[4]}, ndr={m1[5]}",
        }
    )
    checks.append(
        {
            "name": _CHECK_NAMES[6],
            "passed": m2[1] == 39500,
            "detail": f"gross={m2[1]}",
        }
    )
    checks.append(
        {
            "name": _CHECK_NAMES[7],
            "passed": m2[2] == 2100 and m2[3] == 37400 and m2[4] == 3,
            "detail": f"2026-02={m2}",
        }
    )
    # 2026-01 cohort = customers {1,2}, net=21000. In 2026-02: c1=15000, c2=12000-2100=9900 -> 24900 / 21000 * 100 = 118.57 -> 118.6
    checks.append(
        {
            "name": _CHECK_NAMES[8],
            "passed": m2[5] is not None and abs(float(m2[5]) - 118.6) < 0.05,
            "detail": f"ndr={m2[5]}",
        }
    )
    # 2026-03 gross=15000+26000+5250=46250; credits=1000; net=45250; active=3
    # 2026-02 cohort = {1,2,3}, prev_net=37400. In 2026-03: c1=14000, c2=0, c3=26000 -> 40000 / 37400 * 100 = 106.95 -> 107.0
    checks.append(
        {
            "name": _CHECK_NAMES[9],
            "passed": (
                m3[1] == 46250
                and m3[2] == 1000
                and m3[3] == 45250
                and m3[4] == 3
                and m3[5] is not None
                and abs(float(m3[5]) - 107.0) < 0.05
            ),
            "detail": f"2026-03={m3}",
        }
    )

    return build_grade_result(checks, sql)


_PROMPT = textwrap.dedent(
    """
    Write a **single** SQLite `SELECT` query (CTEs and window functions allowed, no DDL/DML) computing monthly USD MRR and **Cohort Net Dollar Retention (NDR%)** across multi-currency revised invoices and retroactive credit notes.

    ### Schema
    ```sql
    CREATE TABLE months (
        month TEXT PRIMARY KEY -- e.g. '2026-01'
    );
    CREATE TABLE customers (
        id INTEGER PRIMARY KEY,
        name TEXT NOT NULL,
        segment TEXT NOT NULL
    );
    CREATE TABLE fx_rates (
        currency TEXT NOT NULL,
        rate_date TEXT NOT NULL, -- YYYY-MM-DD
        usd_per_unit REAL NOT NULL,
        PRIMARY KEY (currency, rate_date)
    );
    CREATE TABLE invoices (
        id INTEGER PRIMARY KEY,
        invoice_num TEXT NOT NULL,
        revision INTEGER NOT NULL,
        customer_id INTEGER NOT NULL,
        issued_date TEXT NOT NULL,    -- YYYY-MM-DD (date used for FX lookup)
        billing_month TEXT NOT NULL,  -- YYYY-MM
        currency TEXT NOT NULL,
        amount_minor INTEGER NOT NULL,
        status TEXT NOT NULL          -- 'issued' or 'void'
    );
    CREATE TABLE credit_notes (
        id INTEGER PRIMARY KEY,
        customer_id INTEGER NOT NULL,
        posted_date TEXT NOT NULL,     -- YYYY-MM-DD (date used for FX lookup)
        effective_month TEXT NOT NULL, -- YYYY-MM (month this credit adjusts)
        currency TEXT NOT NULL,
        amount_minor INTEGER NOT NULL
    );
    ```

    ### Business Rules
    1. **Latest Invoice Revision**: For each `invoice_num`, keep only the row with the highest `revision`. If that latest revision has `status = 'void'`, exclude the invoice completely.
    2. **As-Of FX Conversion**:
       - Convert each active invoice's `amount_minor` using the latest `fx_rates.usd_per_unit` for `currency` where `rate_date <= issued_date`, rounded to integer cents (`CAST(ROUND(amount_minor * usd_per_unit) AS INTEGER)`).
       - Convert each credit note's `amount_minor` using the latest `fx_rates.usd_per_unit` for `currency` where `rate_date <= posted_date`, rounded to integer cents (`CAST(ROUND(amount_minor * usd_per_unit) AS INTEGER)`).
       - Attribute each credit note to its `effective_month` (not `posted_date`'s month).
    3. **Monthly Metrics**:
       - Output one row for every month in `months`, sorted by `month ASC`.
       - `gross_usd_cents`: sum of active invoices in `billing_month` (`0` if none).
       - `credits_usd_cents`: sum of credit notes whose `effective_month = month` (`0` if none).
       - `net_mrr_usd_cents`: `gross_usd_cents - credits_usd_cents` (per customer and overall).
       - `active_paying_customers`: count of distinct customers with `customer_net_mrr > 0` in that month (`0` if none).
    4. **Cohort Net Dollar Retention (`ndr_pct`)**:
       - For month `M`, consider the cohort of customers who were **active paying** (`customer_net_mrr > 0`) in the **immediately preceding month** in `months` (ordered chronologically).
       - If that prior month had `0` active paying customers (including the first month), `ndr_pct` MUST be `NULL`.
       - Otherwise, `ndr_pct = ROUND(cohort_net_in_M * 100.0 / prior_month_total_net_of_cohort, 1)`—summing month `M`'s `customer_net_mrr` **only** over customers who belonged to that prior month's paying cohort (excluding newly acquired customers in `M`, while including churned cohort customers at `0`).

    ### Exact Output Columns
    `month`, `gross_usd_cents`, `credits_usd_cents`, `net_mrr_usd_cents`, `active_paying_customers`, `ndr_pct`

    Return ONLY a single SQL code block containing the query.
    """
).strip()

_GOLDEN = textwrap.dedent(
    """
    WITH ranked_invoices AS (
        SELECT
            *,
            ROW_NUMBER() OVER (PARTITION BY invoice_num ORDER BY revision DESC, id DESC) AS rn
        FROM invoices
    ),
    active_invoices AS (
        SELECT
            ri.customer_id,
            ri.billing_month AS month,
            CAST(
                ROUND(
                    ri.amount_minor * (
                        SELECT fx.usd_per_unit
                        FROM fx_rates fx
                        WHERE fx.currency = ri.currency AND fx.rate_date <= ri.issued_date
                        ORDER BY fx.rate_date DESC
                        LIMIT 1
                    )
                ) AS INTEGER
            ) AS usd_cents
        FROM ranked_invoices ri
        WHERE ri.rn = 1 AND ri.status = 'issued'
    ),
    converted_credits AS (
        SELECT
            cn.customer_id,
            cn.effective_month AS month,
            CAST(
                ROUND(
                    cn.amount_minor * (
                        SELECT fx.usd_per_unit
                        FROM fx_rates fx
                        WHERE fx.currency = cn.currency AND fx.rate_date <= cn.posted_date
                        ORDER BY fx.rate_date DESC
                        LIMIT 1
                    )
                ) AS INTEGER
            ) AS usd_cents
        FROM credit_notes cn
    ),
    cust_gross AS (
        SELECT month, customer_id, SUM(usd_cents) AS gross_cents
        FROM active_invoices
        GROUP BY month, customer_id
    ),
    cust_credits AS (
        SELECT month, customer_id, SUM(usd_cents) AS credit_cents
        FROM converted_credits
        GROUP BY month, customer_id
    ),
    cust_month_keys AS (
        SELECT month, customer_id FROM cust_gross
        UNION
        SELECT month, customer_id FROM cust_credits
    ),
    cust_monthly AS (
        SELECT
            k.month,
            k.customer_id,
            COALESCE(g.gross_cents, 0) AS gross_cents,
            COALESCE(c.credit_cents, 0) AS credit_cents,
            COALESCE(g.gross_cents, 0) - COALESCE(c.credit_cents, 0) AS net_cents
        FROM cust_month_keys k
        LEFT JOIN cust_gross g ON g.month = k.month AND g.customer_id = k.customer_id
        LEFT JOIN cust_credits c ON c.month = k.month AND c.customer_id = k.customer_id
    ),
    ordered_months AS (
        SELECT
            month,
            LAG(month) OVER (ORDER BY month ASC) AS prev_month
        FROM months
    ),
    month_totals AS (
        SELECT
            om.month,
            om.prev_month,
            COALESCE(SUM(cm.gross_cents), 0) AS gross_usd_cents,
            COALESCE(SUM(cm.credit_cents), 0) AS credits_usd_cents,
            COALESCE(SUM(cm.net_cents), 0) AS net_mrr_usd_cents,
            COALESCE(SUM(CASE WHEN cm.net_cents > 0 THEN 1 ELSE 0 END), 0) AS active_paying_customers
        FROM ordered_months om
        LEFT JOIN cust_monthly cm ON cm.month = om.month
        GROUP BY om.month, om.prev_month
    ),
    cohort_retention AS (
        SELECT
            om.month,
            SUM(prev_cm.net_cents) AS cohort_prev_net,
            SUM(COALESCE(curr_cm.net_cents, 0)) AS cohort_curr_net
        FROM ordered_months om
        JOIN cust_monthly prev_cm
            ON prev_cm.month = om.prev_month
            AND prev_cm.net_cents > 0
        LEFT JOIN cust_monthly curr_cm
            ON curr_cm.month = om.month
            AND curr_cm.customer_id = prev_cm.customer_id
        GROUP BY om.month
    )
    SELECT
        mt.month,
        mt.gross_usd_cents,
        mt.credits_usd_cents,
        mt.net_mrr_usd_cents,
        mt.active_paying_customers,
        CASE
            WHEN COALESCE(cr.cohort_prev_net, 0) <= 0 THEN NULL
            ELSE ROUND(cr.cohort_curr_net * 100.0 / cr.cohort_prev_net, 1)
        END AS ndr_pct
    FROM month_totals mt
    LEFT JOIN cohort_retention cr ON cr.month = mt.month
    ORDER BY mt.month ASC;
    """
).strip()

TASK = BenchmarkTask(
    id="sql-temporal-ledger",
    title="Temporal FX Ledger & Cohort NDR SQL",
    short_label="SQL",
    category="Relational Analytics",
    description="Compute latest-revision SaaS MRR with as-of FX rates, retroactive credit notes, and prior-cohort Net Dollar Retention.",
    prompt=_PROMPT,
    grader=_grade,
    golden_solution=_GOLDEN,
)
