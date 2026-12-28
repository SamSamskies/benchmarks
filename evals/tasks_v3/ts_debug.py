"""Task 3 (v3): Async TypeScript EventBatcher debugging (6 interacting production bugs)."""

from __future__ import annotations

import textwrap
from typing import Any

from evals.tasks_v3.common import (
    BenchmarkTask,
    build_grade_result,
    extract_code_block,
    run_node_ts_tests,
)

_CHECK_NAMES = [
    "Flush respects maxBatchCount & enforces maxConcurrency immediately",
    "maxBatchBytes measures UTF-8 byte length accurately for multibyte text",
    "Oversized single event throws/rejects cleanly without stalling queue",
    "Retries only 429/5xx/network errors and honors retryAfterMs",
    "Non-retryable 400/401 errors reject immediately without retry",
    "Max retries exhaustion rejects with final error cleanly",
    "AbortSignal cancels backoff sleep immediately and cleans listeners",
    "flush() clears pending debounce timer so no duplicate flush fires",
    "shutdown() rejects new enqueue() and awaits all in-flight batches",
    "FIFO ordering & zero event loss under concurrent enqueue + retry",
]

_TEST_HARNESS = textwrap.dedent(
    """
    import { EventBatcher } from "./solution.ts";

    const checks = [];
    function record(name, fn) {
      let tid = null;
      return Promise.race([
        Promise.resolve().then(fn),
        new Promise((_, reject) => {
          tid = setTimeout(() => reject(new Error("Test timed out (2.5s)")), 2500);
        }),
      ])
        .then(() => {
          if (tid !== null) clearTimeout(tid);
          checks.push({ name, passed: true, detail: "ok" });
        })
        .catch((err) => {
          if (tid !== null) clearTimeout(tid);
          checks.push({ name, passed: false, detail: String(err && err.message ? err.message : err) });
        });
    }

    function assert(cond, msg) {
      if (!cond) throw new Error(msg || "Assertion failed");
    }

    const delay = (ms) => new Promise((r) => setTimeout(r, ms));

    await record("Flush respects maxBatchCount & enforces maxConcurrency immediately", async () => {
      let active = 0;
      let maxActive = 0;
      const seen = [];
      const batcher = new EventBatcher(
        async (items) => {
          active++;
          if (active > maxActive) maxActive = active;
          await delay(25);
          seen.push(items.length);
          active--;
        },
        { maxBatchCount: 2, maxBatchBytes: 10000, flushIntervalMs: 500, maxConcurrency: 2, maxRetries: 0, baseBackoffMs: 5 }
      );
      await Promise.all([
        batcher.enqueue({ id: 1 }), batcher.enqueue({ id: 2 }),
        batcher.enqueue({ id: 3 }), batcher.enqueue({ id: 4 }),
        batcher.enqueue({ id: 5 }), batcher.enqueue({ id: 6 }),
        batcher.enqueue({ id: 7 }), batcher.enqueue({ id: 8 }),
      ]);
      await batcher.flush();
      assert(maxActive <= 2, `maxActive=${maxActive} exceeded limit 2`);
      assert(seen.reduce((a, b) => a + b, 0) === 8, `seen sum=${seen}`);
      await batcher.shutdown();
    });

    await record("maxBatchBytes measures UTF-8 byte length accurately for multibyte text", async () => {
      const batches = [];
      const batcher = new EventBatcher(
        async (items) => { batches.push(items); },
        { maxBatchCount: 10, maxBatchBytes: 40, flushIntervalMs: 500, maxConcurrency: 1, maxRetries: 0, baseBackoffMs: 5 }
      );
      // Each emoji item JSON is ~18 UTF-8 bytes (`{"t":"🚀🚀"}` = 18 bytes vs length 12)
      await batcher.enqueue({ t: "🚀🚀" });
      await batcher.enqueue({ t: "🚀🚀" });
      await batcher.enqueue({ t: "🚀🚀" });
      await batcher.flush();
      assert(batches.length >= 2, `expected byte-split into >=2 batches, got ${batches.length}`);
      assert(batches.every((b) => Buffer.byteLength(JSON.stringify(b), "utf8") <= 42), "batch exceeded maxBatchBytes");
      await batcher.shutdown();
    });

    await record("Oversized single event throws/rejects cleanly without stalling queue", async () => {
      const batches = [];
      const batcher = new EventBatcher(
        async (items) => { batches.push(items); },
        { maxBatchCount: 5, maxBatchBytes: 30, flushIntervalMs: 500, maxConcurrency: 1, maxRetries: 0, baseBackoffMs: 5 }
      );
      let threw = false;
      try {
        await batcher.enqueue({ big: "x".repeat(100) });
      } catch {
        threw = true;
      }
      assert(threw, "oversized event must reject/throw");
      await batcher.enqueue({ ok: 1 });
      await batcher.flush();
      assert(batches.length === 1 && batches[0][0].ok === 1, "queue stalled after oversized item");
      await batcher.shutdown();
    });

    await record("Retries only 429/5xx/network errors and honors retryAfterMs", async () => {
      let attempts = 0;
      const times = [];
      const batcher = new EventBatcher(
        async () => {
          times.push(Date.now());
          attempts++;
          if (attempts === 1) {
            const err = new Error("rate limited");
            err.status = 429;
            err.retryAfterMs = 45;
            throw err;
          }
        },
        { maxBatchCount: 1, maxBatchBytes: 1000, flushIntervalMs: 500, maxConcurrency: 1, maxRetries: 2, baseBackoffMs: 5 }
      );
      await batcher.enqueue({ a: 1 });
      await batcher.flush();
      assert(attempts === 2, `expected 2 attempts, got ${attempts}`);
      assert(times[1] - times[0] >= 35, `retryAfterMs not honored: dt=${times[1] - times[0]}ms`);
      await batcher.shutdown();
    });

    await record("Non-retryable 400/401 errors reject immediately without retry", async () => {
      let attempts = 0;
      const batcher = new EventBatcher(
        async () => {
          attempts++;
          const err = new Error("bad request");
          err.status = 400;
          throw err;
        },
        { maxBatchCount: 10, maxBatchBytes: 1000, flushIntervalMs: 500, maxConcurrency: 1, maxRetries: 3, baseBackoffMs: 10 }
      );
      await batcher.enqueue({ a: 1 });
      let failed = false;
      try {
        await batcher.flush();
      } catch (e) {
        failed = true;
      }
      assert(failed, "400 must reject flush()");
      assert(attempts === 1, `400 should not retry, attempts=${attempts}`);
      await batcher.shutdown();
    });

    await record("Max retries exhaustion rejects with final error cleanly", async () => {
      let attempts = 0;
      const batcher = new EventBatcher(
        async () => {
          attempts++;
          const err = new Error("server down");
          err.status = 503;
          throw err;
        },
        { maxBatchCount: 10, maxBatchBytes: 1000, flushIntervalMs: 500, maxConcurrency: 1, maxRetries: 2, baseBackoffMs: 5 }
      );
      await batcher.enqueue({ a: 1 });
      let caught = null;
      try {
        await batcher.flush();
      } catch (e) {
        caught = e;
      }
      assert(caught && caught.status === 503, `expected final 503 error, got ${caught}`);
      assert(attempts === 3, `1 initial + 2 retries = 3 attempts, got ${attempts}`);
      await batcher.shutdown();
    });

    await record("AbortSignal cancels backoff sleep immediately and cleans listeners", async () => {
      const ac = new AbortController();
      let attempts = 0;
      const batcher = new EventBatcher(
        async () => {
          attempts++;
          const err = new Error("temp fail");
          err.status = 502;
          throw err;
        },
        { maxBatchCount: 10, maxBatchBytes: 1000, flushIntervalMs: 500, maxConcurrency: 1, maxRetries: 3, baseBackoffMs: 5000 }
      );
      await batcher.enqueue({ a: 1 });
      const t0 = Date.now();
      setTimeout(() => ac.abort(new Error("cancelled")), 25);
      let failed = false;
      try {
        await batcher.flush(ac.signal);
      } catch {
        failed = true;
      }
      const elapsed = Date.now() - t0;
      assert(failed, "aborted flush must reject");
      assert(elapsed < 400, `AbortSignal did not cancel backoff sleep: elapsed=${elapsed}ms`);
      assert(attempts === 1, `should not retry after abort, attempts=${attempts}`);
      await batcher.shutdown();
    });

    await record("flush() clears pending debounce timer so no duplicate flush fires", async () => {
      let calls = 0;
      const batcher = new EventBatcher(
        async () => { calls++; },
        { maxBatchCount: 10, maxBatchBytes: 1000, flushIntervalMs: 30, maxConcurrency: 1, maxRetries: 0, baseBackoffMs: 5 }
      );
      await batcher.enqueue({ a: 1 });
      await batcher.flush();
      await delay(60);
      assert(calls === 1, `expected 1 transport call, got ${calls}`);
      await batcher.shutdown();
    });

    await record("shutdown() rejects new enqueue() and awaits all in-flight batches", async () => {
      let finished = false;
      const batcher = new EventBatcher(
        async () => {
          await delay(45);
          finished = true;
        },
        { maxBatchCount: 1, maxBatchBytes: 1000, flushIntervalMs: 500, maxConcurrency: 1, maxRetries: 0, baseBackoffMs: 5 }
      );
      await batcher.enqueue({ a: 1 });
      const shutPromise = batcher.shutdown();
      let postReject = false;
      try {
        await batcher.enqueue({ a: 2 });
      } catch {
        postReject = true;
      }
      await shutPromise;
      assert(finished === true, "shutdown() resolved before in-flight batch finished");
      assert(postReject === true, "enqueue() after shutdown must reject");
    });

    await record("FIFO ordering & zero event loss under concurrent enqueue + retry", async () => {
      const delivered = [];
      let failOnce = true;
      const batcher = new EventBatcher(
        async (items) => {
          if (failOnce && items.some((i) => i.seq === 2)) {
            failOnce = false;
            const err = new Error("transient");
            err.status = 500;
            throw err;
          }
          delivered.push(...items.map((i) => i.seq));
        },
        { maxBatchCount: 2, maxBatchBytes: 10000, flushIntervalMs: 500, maxConcurrency: 1, maxRetries: 2, baseBackoffMs: 5 }
      );
      for (let i = 0; i < 6; i++) {
        await batcher.enqueue({ seq: i });
      }
      await batcher.flush();
      assert(delivered.join(",") === "0,1,2,3,4,5", `FIFO mismatch: ${delivered.join(",")}`);
      await batcher.shutdown();
    });

    console.log("__EVAL_RESULT__:" + JSON.stringify({ checks }));
    process.exit(0);
    """
).strip() + "\n"


def _grade(response_text: str) -> dict[str, Any]:
    code = extract_code_block(response_text, ("ts", "typescript", "js", "javascript"))
    checks, _ = run_node_ts_tests(
        {"solution.ts": code, "test_runner.ts": _TEST_HARNESS},
        "test_runner.ts",
        _CHECK_NAMES,
    )
    return build_grade_result(checks, code)


_PROMPT = textwrap.dedent(
    """
    The TypeScript `EventBatcher<T>` class below batches telemetry events and sends them via `transport(batch)`, but it has several subtle async, concurrency, UTF-8 sizing, retry, `AbortSignal`, and lifecycle bugs.

    Identify and fix **all** bugs while keeping the exact public class name, constructor signature, and method signatures (`enqueue`, `flush`, `shutdown`), compatible with Node 26 native TypeScript execution (erasable TS syntax, zero external imports).

    ### Behavioral Contract
    - **Byte & Count Limits**:
      - `maxBatchBytes` applies to the **UTF-8 byte length** of `JSON.stringify(batch)` (e.g. `Buffer.byteLength(..., "utf8")` or `TextEncoder`).
      - If a single event itself exceeds `maxBatchBytes` (i.e. `JSON.stringify([event])` > `maxBatchBytes`), `enqueue(event)` must reject/throw an `Error` immediately without adding it to the queue or stalling subsequent events.
      - When adding `event` would exceed `maxBatchCount` or `maxBatchBytes`, flush the current buffer first, then enqueue the new event (preserving FIFO order).
    - **Concurrency**:
      - Never run more than `maxConcurrency` concurrent `transport` calls (reserve slots synchronously before any `await`).
    - **Retries & `AbortSignal`**:
      - Retry ONLY on transient errors: `status === 429`, `500 <= status < 600`, or network errors with no numeric `status`. Never retry `4xx` errors other than `429` (such as `400`, `401`, `403`, `404`).
      - Respect `err.retryAfterMs` when present and positive; otherwise use exponential backoff `baseBackoffMs * 2 ** attempt`.
      - If `AbortSignal` is passed to `flush(signal)` and aborts before or during a backoff wait or batch loop, abort immediately (do not wait out the timer) and clean up event listeners.
      - If retries are exhausted or a non-retryable error occurs, `flush()` must reject with that error (do not silently drop the error or stall future batches).
    - **Timers & Shutdown**:
      - `flush()` clears any pending debounce timer so no duplicate flush triggers later.
      - `shutdown()` marks the batcher closed so any subsequent `enqueue()` rejects immediately, flushes remaining queued events, and awaits **all** in-flight batches before resolving.

    ### Buggy Code
    ```ts
    export interface BatcherOptions {
      maxBatchCount: number;
      maxBatchBytes: number;
      flushIntervalMs: number;
      maxConcurrency: number;
      maxRetries: number;
      baseBackoffMs: number;
    }

    export interface TransportError extends Error {
      status?: number;
      retryAfterMs?: number;
    }

    export class EventBatcher<T> {
      private transport: (batch: T[]) => Promise<void>;
      private opts: BatcherOptions;
      private queue: T[] = [];
      private timer: ReturnType<typeof setTimeout> | null = null;
      private inFlight = 0;
      private inFlightPromises: Set<Promise<void>> = new Set();
      private isShuttingDown = false;

      constructor(transport: (batch: T[]) => Promise<void>, opts: BatcherOptions) {
        this.transport = transport;
        this.opts = opts;
      }

      async enqueue(event: T): Promise<void> {
        const currentBytes = JSON.stringify([...this.queue, event]).length;
        if (this.queue.length >= this.opts.maxBatchCount || currentBytes > this.opts.maxBatchBytes) {
          await this.flush();
        }
        this.queue.push(event);
        if (this.queue.length >= this.opts.maxBatchCount) {
          await this.flush();
        } else if (!this.timer) {
          this.timer = setTimeout(() => {
            void this.flush();
          }, this.opts.flushIntervalMs);
        }
      }

      async flush(signal?: AbortSignal): Promise<void> {
        if (this.queue.length === 0) return;

        while (this.queue.length > 0) {
          if (this.inFlight >= this.opts.maxConcurrency) {
            await Promise.race(this.inFlightPromises);
            continue;
          }
          const batch = this.takeNextBatch();
          const job = (async () => {
            await Promise.resolve();
            this.inFlight++;
            try {
              await this.sendWithRetry(batch, signal);
            } finally {
              this.inFlight--;
            }
          })();
          this.inFlightPromises.add(job);
          job.finally(() => this.inFlightPromises.delete(job));
          await job;
        }
      }

      private takeNextBatch(): T[] {
        const batch: T[] = [];
        while (this.queue.length > 0 && batch.length < this.opts.maxBatchCount) {
          const next = this.queue[0];
          const candidateBytes = JSON.stringify([...batch, next]).length;
          if (batch.length > 0 && candidateBytes > this.opts.maxBatchBytes) break;
          batch.push(this.queue.shift() as T);
        }
        return batch;
      }

      private async sendWithRetry(batch: T[], signal?: AbortSignal): Promise<void> {
        for (let attempt = 0; attempt <= this.opts.maxRetries; attempt++) {
          try {
            await this.transport(batch);
            return;
          } catch (err) {
            if (attempt === this.opts.maxRetries) {
              return;
            }
            const delayMs = this.opts.baseBackoffMs * Math.pow(2, attempt);
            await new Promise((resolve) => setTimeout(resolve, delayMs));
          }
        }
      }

      async shutdown(): Promise<void> {
        this.isShuttingDown = true;
        if (this.timer) {
          clearTimeout(this.timer);
          this.timer = null;
        }
        await this.flush();
      }
    }
    ```

    Return ONLY a single TypeScript code block containing the complete fixed module.
    """
).strip()

_GOLDEN = textwrap.dedent(
    """
    export interface BatcherOptions {
      maxBatchCount: number;
      maxBatchBytes: number;
      flushIntervalMs: number;
      maxConcurrency: number;
      maxRetries: number;
      baseBackoffMs: number;
    }

    export interface TransportError extends Error {
      status?: number;
      retryAfterMs?: number;
    }

    const encoder = new TextEncoder();

    function jsonByteLength(val: unknown): number {
      return encoder.encode(JSON.stringify(val)).byteLength;
    }

    function isRetryable(err: unknown): boolean {
      const e = err as TransportError | null | undefined;
      const status = e && typeof e.status === "number" ? e.status : undefined;
      if (status === undefined) return true;
      return status === 429 || (status >= 500 && status < 600);
    }

    function sleepWithSignal(ms: number, signal?: AbortSignal): Promise<void> {
      if (signal?.aborted) {
        return Promise.reject(signal.reason ?? new Error("Aborted"));
      }
      return new Promise((resolve, reject) => {
        const onAbort = () => {
          clearTimeout(tid);
          reject(signal?.reason ?? new Error("Aborted"));
        };
        const tid = setTimeout(() => {
          signal?.removeEventListener("abort", onAbort);
          resolve();
        }, ms);
        signal?.addEventListener("abort", onAbort, { once: true });
      });
    }

    export class EventBatcher<T> {
      private transport: (batch: T[]) => Promise<void>;
      private opts: BatcherOptions;
      private queue: T[] = [];
      private timer: ReturnType<typeof setTimeout> | null = null;
      private inFlight = 0;
      private inFlightPromises: Set<Promise<void>> = new Set();
      private isShuttingDown = false;

      constructor(transport: (batch: T[]) => Promise<void>, opts: BatcherOptions) {
        this.transport = transport;
        this.opts = opts;
      }

      async enqueue(event: T): Promise<void> {
        if (this.isShuttingDown) {
          throw new Error("EventBatcher is shut down");
        }
        if (jsonByteLength([event]) > this.opts.maxBatchBytes) {
          throw new Error("Single event exceeds maxBatchBytes");
        }

        if (
          this.queue.length > 0 &&
          (this.queue.length >= this.opts.maxBatchCount ||
            jsonByteLength([...this.queue, event]) > this.opts.maxBatchBytes)
        ) {
          await this.flush();
          if (this.isShuttingDown) {
            throw new Error("EventBatcher is shut down");
          }
        }

        this.queue.push(event);
        if (this.queue.length >= this.opts.maxBatchCount) {
          await this.flush();
        } else if (!this.timer) {
          this.timer = setTimeout(() => {
            this.timer = null;
            void this.flush().catch(() => {});
          }, this.opts.flushIntervalMs);
        }
      }

      async flush(signal?: AbortSignal): Promise<void> {
        if (this.timer) {
          clearTimeout(this.timer);
          this.timer = null;
        }
        if (signal?.aborted) {
          throw signal.reason ?? new Error("Aborted");
        }

        const jobs: Promise<void>[] = [];
        while (this.queue.length > 0) {
          if (signal?.aborted) {
            throw signal.reason ?? new Error("Aborted");
          }
          if (this.inFlight >= this.opts.maxConcurrency) {
            await Promise.race(this.inFlightPromises);
            continue;
          }
          const batch = this.takeNextBatch();
          if (batch.length === 0) break;

          // Reserve concurrency slot synchronously before awaiting
          this.inFlight++;
          const job = this.sendWithRetry(batch, signal).finally(() => {
            this.inFlight--;
          });
          this.inFlightPromises.add(job);
          job.then(
            () => this.inFlightPromises.delete(job),
            () => this.inFlightPromises.delete(job)
          );
          jobs.push(job);
          if (this.opts.maxConcurrency === 1) {
            await job;
          }
        }

        if (jobs.length > 0) {
          await Promise.all(jobs);
        } else if (this.inFlightPromises.size > 0) {
          await Promise.allSettled([...this.inFlightPromises]);
        }
      }

      private takeNextBatch(): T[] {
        const batch: T[] = [];
        while (this.queue.length > 0 && batch.length < this.opts.maxBatchCount) {
          const next = this.queue[0];
          const candidateBytes = jsonByteLength([...batch, next]);
          if (batch.length > 0 && candidateBytes > this.opts.maxBatchBytes) break;
          batch.push(this.queue.shift() as T);
        }
        return batch;
      }

      private async sendWithRetry(batch: T[], signal?: AbortSignal): Promise<void> {
        for (let attempt = 0; attempt <= this.opts.maxRetries; attempt++) {
          if (signal?.aborted) {
            throw signal.reason ?? new Error("Aborted");
          }
          try {
            await this.transport(batch);
            return;
          } catch (err) {
            if (!isRetryable(err) || attempt === this.opts.maxRetries) {
              throw err;
            }
            const tErr = err as TransportError | null | undefined;
            const retryAfter =
              tErr && typeof tErr.retryAfterMs === "number" && tErr.retryAfterMs > 0
                ? tErr.retryAfterMs
                : this.opts.baseBackoffMs * Math.pow(2, attempt);
            await sleepWithSignal(retryAfter, signal);
          }
        }
      }

      async shutdown(): Promise<void> {
        this.isShuttingDown = true;
        if (this.timer) {
          clearTimeout(this.timer);
          this.timer = null;
        }
        await this.flush();
        if (this.inFlightPromises.size > 0) {
          await Promise.allSettled([...this.inFlightPromises]);
        }
      }
    }
    """
).strip()

TASK = BenchmarkTask(
    id="ts-async-debugging",
    title="Async TypeScript EventBatcher Fix",
    short_label="TS Debug",
    category="JS/TS Debugging",
    description="Diagnose and fix 6 interacting async, UTF-8 byte-limit, retry, AbortSignal, timer, and shutdown bugs in a TypeScript EventBatcher.",
    prompt=_PROMPT,
    grader=_grade,
    golden_solution=_GOLDEN,
)
