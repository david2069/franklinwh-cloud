# Implementation Plan: retry a `sendMqtt` read once when the cloud gives no answer

> Ledger entry for `DEF-SENDMQTT-504-NO-RETRY`. It changes client behaviour
> and adds a constructor option, so it needs owner sign-off before code.
> Evidence: `docs/troubleshooting/2026-12-03_sendmqtt_504.md`.

## Problem

A `sendMqtt` call that gets no answer fails at once. "No answer" takes two
forms that look the same from outside: CloudFront's HTML 504 page
(`InvalidResponseError`, `status_code` 504) and the library's own 30 s
timeout (`FranklinWHTimeoutError`). Both come at 30.0–30.2 s.

| Evidence | Tier |
|---|---|
| The official app hits the same failures: 6 of 85 `sendMqtt` calls (cmdTypes 327, 317, 211), all at 30.0–30.2 s; successes took at most 10.2 s, median 3.4 s | OBSERVED (1 capture, app 2.26.1, 2026-12-03) |
| The app sent a failed read (211) again after 48 s; no write was re-sent | OBSERVED, 1 sample |
| A write that timed out applied anyway (`set-wifi`, on the new WiFi at +4 min) | OBSERVED, 1 sample |
| The failures are intermittent, so a second try usually succeeds | INFERRED: the run that logged two 504s still finished with live values |
| 4G makes it worse | INFERRED, mixed samples (4/4 library, 2/6 app) |

So reads can be retried safely, and writes must not be (a timed-out write
may already have applied; `DEF-CLI-WRITE-TIMEOUT-SAYS-RETRY`).

## Change

1. **`_mqtt_send(payload, *, read_only=False)`** in `client.py`. A call
   retries only if its call site says `read_only=True`. The default is no
   retry, so a write, or any call site added later, can never be retried
   by accident. The decision is per call site, not per cmdType, because
   one cmdType carries both reads and writes: 311 (Smart Circuit info vs
   config), 337 (WiFi config read vs `set_wifi_credentials`), 327 (LED
   get vs set).

2. **What gets retried:** `InvalidResponseError` with `status_code` 502, 503
   or 504, and `FranklinWHTimeoutError`. Nothing else:
   - Not 429: rate limiting has its own path, and retrying would make it worse.
   - Not code 102 (`DeviceTimeoutException`) or 136
     (`GatewayOfflineException`). Those are answers: the cloud says the
     gateway didn't reply or is offline.
   - Not 401/10009: `instrumented_retry` already handles those.

3. **How many and how long:** **one** retry after **3 s**. Worst case, a read
   takes ~63 s instead of ~30 s before it fails. One retry is the most the
   evidence supports: the app's single re-send. More would hold up a
   `get_stats()` poll for minutes during a real outage.

4. **New `Client(..., mqtt_read_retries=1)`**. Set it to 0 to switch off
   (e.g. Home Assistant, which polls on its own schedule and may prefer a
   fast failure). Values above 1 are allowed but not recommended. The delay
   is fixed, not configurable.

5. **Read sites marked `read_only=True`** (13 sites):

   | Method | cmdType |
   |---|---|
   | `get_stats()` internals (`stats.py`) | 203, 311, 353 |
   | `get_bms_info()` | 211 ×2 |
   | `get_smart_circuits_info()` | 311 (`opt 0`) |
   | `get_agate_network_info()` | 317 |
   | `get_power_info()` | 211 |
   | `get_accessories_power_info()` | 353 |
   | `get_network_info()` | 317 |
   | `get_wifi_config()` | 337 (read) |
   | `get_connection_status()` | 339 |
   | `get_network_switches()` | 341 |

   **Not marked**, so never retried: `set_wifi_credentials` (337 write),
   `_update_smart_circuit_config` (311 write), `led_light_settings` (327, get
   *or* set through one method), `scan_wifi_networks` (335). A scan starts
   work on the gateway, and `scan_wifi_networks_poll` already loops.

6. **Logging and cost:** each retry logs a WARNING naming the failure
   (`HTTP 504` or `timeout`). Nothing from the payload is logged, not even
   the cmdType: some payloads carry credentials (CodeQL flagged the first
   version). It's counted in
   `get_metrics()` as a new `mqtt_read_retries` total. Each retry costs one
   more call against the daily `sendMqtt` budget (`cache.py`); at 1 retry
   and about 7% failures (6/85), that's roughly 7% more calls.

7. **Heartbeat:** a failed first try still records a failure; a successful
   retry then records success, so `consecutive_failures` resets as it
   does today.

## Not in scope

- Writes. They keep failing fast, and the CLI's exit code 5 ("outcome
  unknown, check first") covers them.
- Retrying REST (non-`sendMqtt`) calls such as `notify/ai/cache`, which
  also 504'd in the app capture.
- Changing the 30 s timeout. Successes took at most 10.2 s, so 30 s doesn't
  cut off slow successes. Shortening it would make failures quicker but
  needs more samples.
- The CLI. It benefits without change; `support`/`schema --live` just fail
  less.

## Tests (offline)

- A read site: 504, then success → returns the data, 2 calls, WARNING logged,
  `mqtt_read_retries` = 1.
- A read site: timeout, then success → same.
- A read site: 504 twice → raises the second `InvalidResponseError`, 2 calls.
- `mqtt_read_retries=0` → 1 call, raises.
- A write site (`set_wifi_credentials`, a Smart Circuit write) with 504 →
  1 call, raises. This is the guard that matters.
- 429, 102, 136, HTTP 500 → no retry.
- Retry sleep is patched out (no real 3 s waits).
- Each of the 13 sites passes `read_only=True`, and no `set_*` method
  does (a source scan test, so a future write can't opt in silently).

## Would change the plan

- A capture where a read's second try also fails nearly every time. That
  would mean retries cost budget for nothing.
- Evidence that a 504'd read changes state on the gateway. None seen.
