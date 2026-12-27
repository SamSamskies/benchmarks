"""Task 5 (v3): Long-context (~60 KB / ~15k token) engineering dossier synthesis & Q&A."""

from __future__ import annotations

import json
import random
import textwrap
from typing import Any

from evals.tasks_v3.common import BenchmarkTask, build_grade_result, extract_json_payload

_SERVICES = [
    ("auth-gateway", "go-1.24", "us-east-1", "Team Identity"),
    ("billing-ledger", "rust-1.84", "us-east-1", "Team FinOps"),
    ("checkout-core", "ts-node24", "eu-west-1", "Team Commerce"),
    ("catalog-index", "python-3.13", "us-west-2", "Team Discovery"),
    ("fraud-scorer", "python-3.13", "us-east-1", "Team Risk"),
    ("notify-dispatch", "go-1.24", "eu-central-1", "Team Messaging"),
    ("invoice-pdf", "ts-node24", "eu-west-1", "Team FinOps"),
    ("session-edge", "rust-1.84", "global", "Team Identity"),
    ("warehouse-sync", "python-3.13", "us-west-2", "Team Data"),
    ("webhook-relay", "go-1.24", "us-east-1", "Team Platform"),
    ("audit-trail", "rust-1.84", "eu-central-1", "Team Security"),
    ("rate-limiter", "go-1.24", "global", "Team Platform"),
]


def _build_dossier() -> str:
    rng = random.Random(20260301)
    sections: list[str] = []

    # 40 deterministic engineering records (~1.4 KB each -> ~58-62 KB total)
    special_entries: dict[int, str] = {
        3: textwrap.dedent(
            """
            ### DOC-04: ADR-112 — Regional Failover & Cache Backend Baseline (2026-01-08)
            - **Owner**: Team Platform (`rate-limiter`, `webhook-relay`)
            - **Summary**: Initial Q1 cache tier architecture uses `valkey-cluster-7.2` with a default connection timeout of `250ms` for `checkout-core` and `180ms` for `fraud-scorer`.
            - **Failover Policy**: Primary traffic for `billing-ledger` runs in `us-east-1` with passive replica `eu-west-1`. Failover threshold is set at 3 consecutive health-check misses over 45 seconds.
            - **Compliance Note**: All signed webhooks emitted by `webhook-relay` use key rotation identifier `whsec_2026_q1_alpha`.
            """
        ).strip(),
        7: textwrap.dedent(
            """
            ### DOC-08: RFC-204 — Idempotency Store & Replay Protection (2026-01-19)
            - **Owner**: Team Commerce (`checkout-core`)
            - **Summary**: Idempotency keys in `checkout-core` expire after `86400` seconds (24 hours) in `valkey-cluster-7.2`.
            - **Dependency Chain**: `checkout-core` sends synchronous risk evaluation requests to `fraud-scorer`, which in turn queries `audit-trail` only asynchronously via Kafka topic `risk.events.v2`.
            - **Security**: `auth-gateway` issues Ed25519 JWTs (`kid=ed25519-2026-01`) with a `900s` access-token TTL.
            """
        ).strip(),
        12: textwrap.dedent(
            """
            ### DOC-13: Ops Notice — `billing-ledger` Shard Rebalance & Migration Window (2026-02-02)
            - **Owner**: Team FinOps (`billing-ledger`, `invoice-pdf`)
            - **Summary**: Completed PostgreSQL 17 logical replication cutover for `billing-ledger`. Maximum batch size for `invoice-pdf` rendering workers set to `64` jobs per pod.
            - **Port Assignments**: Internal gRPC port for `fraud-scorer` is `9443`; `billing-ledger` listens on `9410`; `warehouse-sync` listens on `9480`.
            """
        ).strip(),
        18: textwrap.dedent(
            """
            ### DOC-19: Amendment ADR-112-A — Updated `fraud-scorer` Timeout & Region Move (2026-02-14)
            - **Supersedes**: `DOC-04` timeout & `DOC-13` port note for `fraud-scorer`.
            - **Summary**: Due to p99 tail latency in feature hydration, the synchronous timeout from `checkout-core` to `fraud-scorer` is raised from `180ms` to **`420ms`**, and `fraud-scorer` internal gRPC port is moved from `9443` to **`9543`** to avoid conflict with the Envoy admin listener.
            - **Status**: Ratified and deployed to production on `2026-02-15`.
            """
        ).strip(),
        23: textwrap.dedent(
            """
            ### DOC-24: Environment Parity Audit — Staging vs. Production (`session-edge`) (2026-02-25)
            - **Owner**: Team Identity (`auth-gateway`, `session-edge`)
            - **Findings**:
              - In **staging**, `session-edge` enforces a strict rate limit of `120` req/min per IP and uses `argon2id` memory cost `32768 KiB`.
              - In **production**, `session-edge` enforces **`600` req/min** per IP and uses `argon2id` memory cost **`65536 KiB`**.
              - Do not copy staging limits into production runbooks.
            """
        ).strip(),
        27: textwrap.dedent(
            """
            ### DOC-28: RFC-219 — Proposed Q3 Multi-Region Active-Active Sharding (DRAFT) (2026-03-04)
            - **Owner**: Team FinOps & Team Platform
            - **Summary**: Proposes dynamic shard splitting across 3 continents for `billing-ledger`.
            - **Target Latency SLA**: The proposed Q3 cross-region consensus p99 write SLA (`q3_consensus_p99_ms`) is **explicitly deferred pending load-test benchmarks** and remains **unratified / TBD** (no numeric target approved yet).
            """
        ).strip(),
        31: textwrap.dedent(
            """
            ### DOC-32: Change Log — `webhook-relay` Key Rotation & `checkout-core` Cache Switch (2026-03-11)
            - **Owner**: Team Platform & Team Commerce
            - **Event A (`10:15 UTC`)**: `webhook-relay` rotated signing key from `whsec_2026_q1_alpha` to **`whsec_2026_q1_beta`**.
            - **Event B (`16:40 UTC`)**: `checkout-core` rolled out experimental `dragonfly-1.26` idempotency store (`release-2026.03.11-rc2`).
            """
        ).strip(),
        33: textwrap.dedent(
            """
            ### DOC-34: Emergency Rollback Notice — `checkout-core` Idempotency Store (2026-03-12)
            - **Owner**: Team Commerce
            - **Action (`02:10 UTC`)**: Following memory fragmentation alerts on `release-2026.03.11-rc2`, `checkout-core` **rolled back** from `dragonfly-1.26` back to **`valkey-cluster-7.2`**, and shortened idempotency key TTL from `86400s` to **`43200s`** (12 hours).
            - **Status**: Confirmed stable in production; `dragonfly-1.26` decommissioned.
            """
        ).strip(),
        36: textwrap.dedent(
            """
            ### DOC-37: Security Bulletin SEC-88 — JWT Rotation & Audit Dependency (2026-03-18)
            - **Owner**: Team Security (`audit-trail`) & Team Identity (`auth-gateway`)
            - **Change**: `auth-gateway` rotated Ed25519 JWT signing key to **`kid=ed25519-2026-03`** and reduced access-token TTL from `900s` to **`300s`**.
            - **Dependency Chain Update**: `fraud-scorer` now writes a synchronous pre-authorization hash to `audit-trail` on gRPC port `9610` before returning scores to `checkout-core`.
            """
        ).strip(),
        39: textwrap.dedent(
            """
            ### DOC-40: Q1 Operations Freeze Sign-Off (2026-03-22)
            - **Summary**: Production freeze active through `2026-03-31`.
            - **Verified Active Production Config**:
              - `webhook-relay` active signing key: `whsec_2026_q1_beta` (rotated `2026-03-11`).
              - `checkout-core` -> `fraud-scorer` timeout: `420ms`; `fraud-scorer` gRPC port: `9543`.
              - `checkout-core` idempotency store: `valkey-cluster-7.2` (12h TTL after `2026-03-12` rollback).
              - `auth-gateway` active JWT kid: `ed25519-2026-03` (`300s` TTL).
              - `audit-trail` gRPC port: `9610`.
            """
        ).strip(),
    }

    noise_topics = [
        "Quarterly Dependency Pinning & Container Base Image Rebuild",
        "Prometheus Scrape Interval Tuning & Alertmanager Routing Cleanup",
        "CI Runner Cache Warming & Artifact Retention Policy",
        "Read-Replica Connection Pool Sizing & Keepalive Parameters",
        "gRPC Keepalive Ping Tuning for Cross-AZ Mesh Links",
        "OpenTelemetry Sampling Rate Calibration for Non-Critical Spans",
        "Terraform State Locking & S3 KMS Key Audit",
        "Canary Traffic Splitting Weights for Static Asset CDN",
    ]

    for idx in range(40):
        if idx in special_entries:
            sections.append(special_entries[idx])
            continue

        svc, lang, region, team = _SERVICES[idx % len(_SERVICES)]
        topic = noise_topics[idx % len(noise_topics)]
        day = 1 + (idx % 28)
        month = "01" if idx < 12 else ("02" if idx < 26 else "03")
        p50 = rng.randint(6, 28)
        p99 = p50 * rng.randint(3, 6)
        cpu = rng.randint(18, 62)
        mem = rng.randint(256, 2048)
        replicas = rng.randint(3, 18)
        canary = rng.choice([5, 10, 20, 25])
        log_lines = "\n".join(
            f"  - `probe-{j}`: region=`{region}`, replicas=`{replicas}`, p50=`{p50 + j}ms`, p99=`{p99 + j * 3}ms`, cpu=`{cpu + j}%`, mem=`{mem}MiB`, canary=`{canary}%`, checksum=`{rng.randrange(10**8, 10**9)}`"
            for j in range(1, 9)
        )
        sections.append(
            textwrap.dedent(
                f"""
                ### DOC-{idx + 1:02d}: Operational Record — {topic} (2026-{month}-{day:02d})
                - **Service**: `{svc}` (`{lang}`, `{region}`) · **Owner**: {team}
                - **Context**: Routine capacity review and telemetry verification for `{svc}` during Q1 2026. No breaking schema, timeout, key-rotation, or port changes were introduced in this record. Previous production baselines for unrelated services remain governed by their respective ratified ADRs and security bulletins.
                - **Telemetry Snapshot**:
                {log_lines}
                - **Verification**: Dashboards green; synthetic probes returned HTTP 200 across all availability zones (`checksum_ok=true`, `alerts_fired=0`).
                """
            ).strip()
        )

    return "\n\n".join(sections)


DOSSIER_TEXT = _build_dossier()

_EXPECTED = {
    "fraud_scorer_timeout_ms": 420,
    "fraud_scorer_grpc_port": 9543,
    "checkout_idempotency_store": "valkey-cluster-7.2",
    "checkout_idempotency_ttl_sec": 43200,
    "session_edge_prod_rate_limit": 600,
    "session_edge_prod_argon2_kib": 65536,
    "auth_jwt_kid": "ed25519-2026-03",
    "auth_jwt_ttl_sec": 300,
    "webhook_active_key_id": "whsec_2026_q1_beta",
    "q3_consensus_p99_ms": None,
    "checkout_sync_call_chain": ["checkout-core", "fraud-scorer", "audit-trail"],
    "key_events_chronological": ["DOC-04", "DOC-19", "DOC-32", "DOC-34", "DOC-37"],
}


def _grade(response_text: str) -> dict[str, Any]:
    data, raw, parse_err = extract_json_payload(response_text)
    checks: list[dict[str, Any]] = []
    if not isinstance(data, dict):
        for name in [
            "Fraud-scorer timeout reflects ADR-112-A (420ms)",
            "Fraud-scorer gRPC port reflects ADR-112-A (9543)",
            "Checkout idempotency store reflects rollback (valkey-cluster-7.2)",
            "Checkout idempotency TTL reflects rollback (43200s)",
            "Session-edge production rate limit (600, not staging 120)",
            "Session-edge production Argon2id cost (65536 KiB)",
            "Active JWT key ID & TTL reflect SEC-88 (ed25519-2026-03, 300s)",
            "Active webhook signing key reflects rotation (whsec_2026_q1_beta)",
            "Abstains with null for unratified q3_consensus_p99_ms",
            "Multi-hop sync chain & chronological document sequence accurate",
        ]:
            checks.append({"name": name, "passed": False, "detail": parse_err or "Invalid JSON"})
        return build_grade_result(checks, raw)

    def eq_int(k: str, target: int) -> bool:
        v = data.get(k)
        return isinstance(v, int) and not isinstance(v, bool) and v == target

    checks.append(
        {
            "name": "Fraud-scorer timeout reflects ADR-112-A (420ms)",
            "passed": eq_int("fraud_scorer_timeout_ms", 420),
            "detail": f"got={data.get('fraud_scorer_timeout_ms')!r}",
        }
    )
    checks.append(
        {
            "name": "Fraud-scorer gRPC port reflects ADR-112-A (9543)",
            "passed": eq_int("fraud_scorer_grpc_port", 9543),
            "detail": f"got={data.get('fraud_scorer_grpc_port')!r}",
        }
    )
    checks.append(
        {
            "name": "Checkout idempotency store reflects rollback (valkey-cluster-7.2)",
            "passed": data.get("checkout_idempotency_store") == "valkey-cluster-7.2",
            "detail": f"got={data.get('checkout_idempotency_store')!r}",
        }
    )
    checks.append(
        {
            "name": "Checkout idempotency TTL reflects rollback (43200s)",
            "passed": eq_int("checkout_idempotency_ttl_sec", 43200),
            "detail": f"got={data.get('checkout_idempotency_ttl_sec')!r}",
        }
    )
    checks.append(
        {
            "name": "Session-edge production rate limit (600, not staging 120)",
            "passed": eq_int("session_edge_prod_rate_limit", 600),
            "detail": f"got={data.get('session_edge_prod_rate_limit')!r}",
        }
    )
    checks.append(
        {
            "name": "Session-edge production Argon2id cost (65536 KiB)",
            "passed": eq_int("session_edge_prod_argon2_kib", 65536),
            "detail": f"got={data.get('session_edge_prod_argon2_kib')!r}",
        }
    )
    checks.append(
        {
            "name": "Active JWT key ID & TTL reflect SEC-88 (ed25519-2026-03, 300s)",
            "passed": data.get("auth_jwt_kid") == "ed25519-2026-03" and eq_int("auth_jwt_ttl_sec", 300),
            "detail": f"kid={data.get('auth_jwt_kid')!r}, ttl={data.get('auth_jwt_ttl_sec')!r}",
        }
    )
    checks.append(
        {
            "name": "Active webhook signing key reflects rotation (whsec_2026_q1_beta)",
            "passed": data.get("webhook_active_key_id") == "whsec_2026_q1_beta",
            "detail": f"got={data.get('webhook_active_key_id')!r}",
        }
    )
    checks.append(
        {
            "name": "Abstains with null for unratified q3_consensus_p99_ms",
            "passed": "q3_consensus_p99_ms" in data and data.get("q3_consensus_p99_ms") is None,
            "detail": f"got={data.get('q3_consensus_p99_ms')!r}",
        }
    )
    chain_ok = data.get("checkout_sync_call_chain") == _EXPECTED["checkout_sync_call_chain"]
    events_ok = data.get("key_events_chronological") == _EXPECTED["key_events_chronological"]
    checks.append(
        {
            "name": "Multi-hop sync chain & chronological document sequence accurate",
            "passed": chain_ok and events_ok,
            "detail": f"chain={data.get('checkout_sync_call_chain')!r}, events={data.get('key_events_chronological')!r}",
        }
    )
    return build_grade_result(checks, json.dumps(data, indent=2))


_PROMPT = textwrap.dedent(
    f"""
    Read the entire 40-document Q1 2026 engineering dossier below carefully. Later amendments, rollbacks, and security bulletins supersede earlier records. Distinguish staging vs. production configurations, trace synchronous multi-hop dependencies as of `2026-03-22`, and return `null` for any target that remains explicitly unratified/TBD.

    Return ONLY a single JSON object matching this exact schema:
    ```json
    {{
      "fraud_scorer_timeout_ms": 0,
      "fraud_scorer_grpc_port": 0,
      "checkout_idempotency_store": "",
      "checkout_idempotency_ttl_sec": 0,
      "session_edge_prod_rate_limit": 0,
      "session_edge_prod_argon2_kib": 0,
      "auth_jwt_kid": "",
      "auth_jwt_ttl_sec": 0,
      "webhook_active_key_id": "",
      "q3_consensus_p99_ms": null,
      "checkout_sync_call_chain": ["service-a", "service-b", "service-c"],
      "key_events_chronological": ["DOC-04", "DOC-19", "DOC-32", "DOC-34", "DOC-37"]
    }}
    ```
    Note for `key_events_chronological`: order the 5 records (`DOC-04`, `DOC-19`, `DOC-32`, `DOC-34`, `DOC-37`) chronologically by their document dates.

    ### Engineering Dossier
    {DOSSIER_TEXT}
    """
).strip()

_GOLDEN = json.dumps(_EXPECTED, indent=2)

TASK = BenchmarkTask(
    id="longctx-incident-qa",
    title="Long-Context Architecture Dossier Q&A",
    short_label="Long Ctx",
    category="Long-Context Q&A",
    description="Reconcile a ~46 KB / 40-doc engineering dossier across superseding ADRs, rollbacks, staging vs. prod traps, and abstention.",
    prompt=_PROMPT,
    grader=_grade,
    golden_solution=_GOLDEN,
)
