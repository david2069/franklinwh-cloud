# Implementation Plan: a timed-out write is "outcome unknown", not "try again"

> Ledger entry for `DEF-CLI-WRITE-TIMEOUT-SAYS-RETRY`. Changes CLI behaviour and
> `switch_to_wifi()` semantics: needs owner sign-off before code.
> Evidence: `docs/troubleshooting/2026-12-03_sendmqtt_504.md`.

## Problem

On 2026-12-04 at 00:41, `franklinwh-cli network set-wifi --use-stored --timeout 360`
timed out on its `sendMqtt` write after 30 s. The CLI printed *"API timeout
after 30s — check your network connection and try again."* and exited. The
write **had** been applied: the aGate was on WiFi at 00:45 (OBSERVED, 1 sample).

There are three faults:

1. **`cli.py:638`** catches `FranklinWHTimeoutError` for every command and tells
   the user to try again. For a write, that could re-send a change that
   already applied.
2. **`switch_to_wifi()`** (`mixins/network.py`) lets the timeout escape from
   `set_wifi_credentials()`. So the verify loop, which exists to watch the
   cut-over and was given `--timeout 360`, never runs.
3. **`FranklinWHTimeoutError` subclasses `Exception`, not `FranklinWHError`**
   (`exceptions.py:161`). The verify loop catches `DeviceTimeoutException`,
   `GatewayOfflineException` and `FranklinWHError` as "unreachable, expected
   during cut-over". A 30 s timeout on a poll escapes and crashes the loop.

## Changes

### 1. `switch_to_wifi()`: a write timeout falls through to verify

- Wrap `set_wifi_credentials()` in `try/except FranklinWHTimeoutError`. On a
  timeout, set
  `write_ack = {"state": "unknown", "reason": "no answer within 30 s; the write may have been applied"}`
  and log at WARNING.
- If `verify=True`, run `_verify_wifi_switch()` as normal. Its result becomes
  the outcome: `confirmed` means it worked, and `timeout` keeps the existing
  recovery hint.
- If `verify=False`, return with `verification.state = "skipped"` and the
  unknown ack. Don't raise.
- **It never retries the write.**

### 2. The verify loop survives a timed-out poll

Add `FranklinWHTimeoutError` to the three `except (...)` tuples in
`_verify_wifi_switch()`, so a timeout counts as an unreachable poll.

I considered making `FranklinWHTimeoutError` subclass `FranklinWHError`
instead and rejected it. Every `except FranklinWHError` in the library would
then start swallowing timeouts, and the callers haven't been audited for that.

> **Superseded in 0.7.1 (`DEF-HTTPX-ERRORS-ESCAPE-RAW`):** the audit was done.
> The library has three `except (..., FranklinWHError, ...)` sites, all in
> `mixins/network.py`. Two already list `FranklinWHTimeoutError`. The third,
> the scan in `switch_to_wifi()`, now treats a scan timeout like any other
> scan failure (signal gate skipped, as its comment intends). So
> `FranklinWHTimeoutError` now subclasses `FranklinWHError`.

### 3. `cli.py`: the timeout message depends on whether the command writes

Add `_write_readback(args) -> str | None`. It returns a read-back hint when
the invocation may write, and `None` when it is read-only. Anything not
listed as read-only counts as a possible write, so the default is the safe
side.

| Invocation | Treated as | Read-back named |
|---|---|---|
| `mode --set …` | write | `franklinwh-cli mode --json` |
| `tou` with `--set`, `--file`, `--multi-season`, `--restore`, `--rates-file` | write | `franklinwh-cli tou` |
| `sc` with `--on`, `--off`, `--set-schedule`, `--cutoff`, `--disable-cutoff`, `--load-limit` | write | `franklinwh-cli sc` |
| `gen --schedule` | write | `franklinwh-cli gen` |
| `network set-wifi` | write | `franklinwh-cli network` in 3–5 min |
| `fetch POST`, `raw` (any method) | possible write | the matching read, if known |
| `status`, `discover`, `energy`, `metrics`, `monitor`, `accessories`, `diag`, `bms`, `support`, `schema`, `fetch GET`, `network status/scan`, and `mode`/`tou`/`sc`/`gen` without write flags | read | — |

For a write, the message becomes:

```
⚠ No answer within 30s. This command changes the aGate, and the change may
  already have been applied. Don't re-run it yet.
  Check first: franklinwh-cli mode --json
```

The exit code is **5** (new: *outcome unknown*; `network` already uses 2–4), not 1, so scripts can tell the
two apart. For reads, the message and exit code 1 stay as they are.

The exit code is a CLI interface change. If you'd rather keep 1, the message
change still stands on its own.

## Not in scope

- Retrying reads on 502/503/504 (`DEF-SENDMQTT-504-NO-RETRY`). That needs its
  own plan, including the `sendMqtt` budget.
- Library methods other than `switch_to_wifi()` (`set_mode()`, Smart Circuits,
  TOU). They still raise `FranklinWHTimeoutError`. That's correct for a
  library, because the caller decides. Only the CLI's wording changes for them.
- Telling a CloudFront 504 apart from the client's own timeout. Both happen at
  30 s, and both mean *no answer*.

## Tests (offline)

- `switch_to_wifi()` with `set_wifi_credentials` raising `FranklinWHTimeoutError`:
  - returns rather than raising
  - sets `write_ack.state == "unknown"`
  - runs verify, which reports `confirmed` when the mocked state shows the new link
  - calls `set_wifi_credentials` exactly once (no retry)
- The same with `verify=False`: returns `skipped`, does not raise.
- The verify loop with a poll raising `FranklinWHTimeoutError`: counted as
  unreachable, and the loop continues.
- CLI: a write invocation that times out prints "may already have been
  applied" plus the read-back, exits 5, and doesn't say "try again". A read
  invocation still says "try again" and exits 1. Parametrised over the table
  above.
- `docs/CLI_COMMAND_REFERENCE.md` is regenerated if any help text changes.

## Live verification (owner-run)

There's no way to force a timeout safely. Watch for the next natural one while
the aGate is on 4G. `network set-wifi` should then keep verifying through the
timeout instead of exiting.
