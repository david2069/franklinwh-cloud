# Code Review Plan: reliability, resilience, traceability

> Prepared 2026-12-06. Area 1 run 2026-12-10 (fixed in 0.7.1); areas 2–4 run 2026-12-11, 27 verified findings logged in `defect_list.md` ("Review 2026-12-11"). Originally: Deferred until the owner's weekly usage
> resets (2026-12-08). Run it from a fresh session.

## Goal

Find defects that make the library or CLI unreliable (wrong result, false
success), fragile (crash or hang on a bad response, an outage or an offline
gateway), or hard to trace afterwards (what was sent, what came back, why it
failed). Not style, naming or refactoring.

## Scope: focused, not broad

The library is ~25,500 lines. The goals concentrate in four areas; display
code (`cli_commands/support.py`, `schema.py`, most of `tou.py` CLI) is out.

| # | Area | Files | Questions |
|---|---|---|---|
| 1 | Request layer | `client.py` | Timeouts, retries, token refresh (401/10009), rate limiting (429), non-JSON and HTTP-error bodies, `sendMqtt` read retry, session lifetime, concurrency |
| 2 | Write paths | `mixins/modes.py`, `mixins/tou.py`, writes in `mixins/devices.py` and `mixins/network.py` | Can a timed-out write be re-sent? Any success reported without a read-back? Input validated before sending? Partial failure handled? |
| 3 | Resilience under failure | `heartbeat.py`, `metrics.py`, `cache.py`, `mixins/stats.py` (`get_stats()`) | Gateway offline, cloud 504s, missing or null fields, changed response shape. Errors swallowed silently? Unbounded loops or waits? |
| 4 | Traceability | `log_redaction.py`, `exceptions.py`, logging calls, CLI exit codes (`cli.py`, `cli_output.py`) | Can a failure be reconstructed from logs without leaking PII? Exceptions typed, cause chained? Exit codes consistent across commands? |

**Open questions for the owner before running:**
1. Add an area? Candidates: TOU schedule writes in depth (largest file), the
   WiFi/network recovery flow.
2. CLI beyond exit codes and error messages: in or out? (Proposed: out.)

## Already fixed (do not re-report)

- `set_mode` sends the app's parameters; mode 3 flag/duration validated (#70).
- `mode --set` confirms by read-back, reports refused/queued/not confirmed,
  skips when already in the mode (#72, #75, #76).
- `notify_ai_cache` wait capped at 15 s (#74).
- `sendMqtt` reads retried once on 502/503/504/timeout; writes never
  (`docs/SENDMQTT_READ_RETRY_PLAN.md`).
- A timed-out write exits 5, "outcome unknown" (`docs/CLI_WRITE_TIMEOUT_PLAN.md`).
- `_get` keeps a URL's own query (`tests/test_get_url_query_kept.py`).
- Request-body shapes, optdevice hostname, `smart_assistant` (#66, #68, #69).
- Open items already logged in `defect_list.md` (S4 rows): read it first.

## How to run

- One reviewer per area, in parallel (or area 1 alone first, to spread the
  cost). Model: Fable. Report only; no code changes.
- Each reviewer gets: this file, its area's files, `AGENT.md`,
  `.agents/policies/evidence_standard.md` and `defect_list.md`.
- Each finding must give: file:line, a concrete failure scenario (input or
  state → wrong output, crash or lost information), severity (S1–S4), and an
  evidence tier (AP-14). No finding without a scenario.
- Rules: no live calls, no real-API tests (AP-13); never quote credentials,
  serials or the `v2/banner` response.

## Verify, then log

1. The main session checks each finding against the code and drops what
   doesn't hold (reviewers produce confident false positives).
2. Surviving findings go into `defect_list.md`, ranked, with the reviewer's
   scenario.
3. The owner picks what to fix; one PR per fix, as usual.
