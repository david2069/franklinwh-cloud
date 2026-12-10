# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Fixed
- **`Retry-After` is capped at 5 minutes (`DEF-RETRY-AFTER-UNCAPPED`)** — with `rate_limiter=True`, a `Retry-After: 86400` made the next GET sleep a day, and a negative value was accepted. The header is now clamped to 0–300 s (`metrics.RETRY_AFTER_MAX_S`) wherever it is read: the `retry_after` in a 429 result, the rate limiter's backoff, and `RateLimitedError.retry_after` from login. An out-of-range value is logged. Non-numeric values still mean 30 s. 300 s is ASSUMED: no 429 with a `Retry-After` has been captured. Unchanged: POSTs (writes) still don't wait on the backoff. Tests: `tests/test_retry_after_capped.py` (+12).
- **The canary dump no longer contains response values (`DEF-CANARY-DUMPS-RAW-PAYLOAD`)** — when a response carried an unrecognised `APP…` software version, the client wrote the whole response, unredacted, to `franklinwh_cloud_survey_dump_<ts>.json` in the current directory; a dump with account name fields was once committed. The file now holds only the response's shape (every key, each value replaced by its type name, lists as length plus first item; keys with 6+ digits masked as `<id>`), and the URL is redacted. Still written once per `Client`, same name and place. Tests: `tests/test_canary_dump_shape_only.py` (+3).
- **HTTP error statuses are no longer read as success (`DEF-EMPTY-BODY-ANY-STATUS-IS-SUCCESS`, `DEF-HTTP-STATUS-IGNORED-JSON-ERROR`, `DEF-NON-DICT-JSON-ATTRIBUTEERROR`)** — an empty body meant success at any HTTP status, so an empty 500 made a `sendMqtt` write look accepted; a 500 carrying the cloud's own error body (`{"status":500,"message":""}`, no `code`) came back as a normal result and failed later with `KeyError`; a JSON body that wasn't an object raised a bare `AttributeError`. All three now raise `InvalidResponseError` (a `FranklinWHError`) with the HTTP status and a redacted URL. An HTTP 401 with no body `code` is treated as an expired token and refreshed. Unchanged: an empty 2xx is still success, and a JSON body with its own `code` is returned as before whatever the status. Both error shapes are in the HARs (44 JSON 500s; empty 500s on two endpoints); an HTTP 401 has never been captured, so that case is ASSUMED. Tests: `tests/test_http_status_decoding.py` (+28).
- **One login at a time, and none after a refused login (`DEF-REFRESH-NO-SINGLE-FLIGHT`)** — every request that got 401/10009 did its own full password login: 6 concurrent calls made 6 logins, and with a wrong password two poll passes made 12 failed logins, enough to risk the server's account lockout ("you still have N chances"). `refresh_token()` is now single-flight (an `asyncio.Lock`); a request whose token was already replaced by another call's login retries with the new token instead of logging in again. After `InvalidCredentialsException` or `AccountLockedException`, automatic logins stop: each call re-raises that error until `client.clear_login_block()` is called. An explicit `refresh_token()` with no argument still always logs in (unless blocked). Tests: `tests/test_refresh_single_flight.py` (+7).
- **The gateway serial is redacted in non-JSON error messages (`DEF-SERIAL-IN-NONJSON-ERROR`)** — when the cloud returned an HTML error page (e.g. a CloudFront 504), the ERROR log line and the `InvalidResponseError` text carried the full URL, including `gatewayId=<serial>`. Both now use the redacted URL, and the logged body excerpt has that serial masked. Test: `tests/test_nonjson_error_redacted.py`.
- **Network failures are typed errors (`DEF-HTTPX-ERRORS-ESCAPE-RAW`)** — a connection refused, DNS failure, connection reset or HTTP/2 protocol error used to leave the library as a raw httpx exception, which `except FranklinWHError` didn't catch. `_get`, `_post` and login now raise the new `FranklinWHConnectionError` (a `FranklinWHError`, httpx error chained as `__cause__`, URL redacted). Its `may_have_reached_server` is False only for a connection never made. A read-only `sendMqtt` is retried once on it, like a timeout; a write never is. **`FranklinWHTimeoutError` now subclasses `FranklinWHError`** (was `Exception`); the one library catch site this changes is the scan in `switch_to_wifi()`, where a scan timeout now skips the signal gate instead of aborting. Login HTTP errors (≥400, not 429) raise `LoginError(code=status)` instead of `httpx.HTTPStatusError`. The CLI treats a write whose connection dropped after sending like a timeout (exit 5, "check first"). `FranklinWHTimeoutError`, `FranklinWHConnectionError` and `InvalidResponseError` are now exported from the package. Tests: `tests/test_httpx_errors_typed.py` (+15).
- **`led_light_settings("2", None)` is refused before sending (`DEF-LED-MISSING-RAISE`)** — it built `BadRequestParsingError` without raising it, so a set with no payload went out with `dataArea=None`. It now raises before any request. The method also printed its mode and payload to stdout on every call; that is now a DEBUG log of the mode only. Docstring corrected: `"1"` gets, `"2"` sets (it said 0/1). Tests: `tests/test_led_light_settings.py` (+4).

## [0.7.0] - 2026-12-09

> **Behaviour changes to read before upgrading:** `set_mode(3)` (Emergency Backup) now defaults to "until changed" (flag 1) when no flag is given, validates the duration (30–4320 min; flag 1 refuses one) and raises `InvalidOperatingModeOption` before any request on a bad combination. Modes 1/2/7 no longer send `backupForeverFlag`. New: `set_mode(7)` (Smart Energy Dispatch). The library's own errors now all derive from `Exception`. `mode --set` now confirms by read-back and exits 1 when not confirmed.

### Added
- **CLI lists operating modes from the gateway (`FEAT-DYNAMIC-MODES` phase 2)** — `support` → Operating Modes now follows the gateway's own mode list instead of a fixed three-row table, so Smart Energy Dispatch (workMode 7) shows on enrolled gateways with its reserve, `sdCanEnable` decides whether it's available, and `sdDisableReason` is shown when it isn't. A new line says *Smart Energy Dispatch: Enrolled / Not enrolled* (enrolled = a workMode 7 entry exists; ASSUMED absent when not enrolled), and `← active` marks the current mode. JSON adds `operating_modes.smart_energy_dispatch` and per-row `active` (plus the `sd*` fields on the mode-7 row); no key removed or renamed. `mode --set sed` now says "Setting mode to Smart Energy Dispatch…" rather than "sed"; an unknown mode lists the modes on this gateway (read-only, falls back to the static list) and exits 1 instead of 0; the text view's reserve section is titled *Available Modes*. `tou` Work Mode, `discover` and `diag` name mode 7 via `CANONICAL_MODE_NAMES` (`tou` now spells mode 2 "Self-Consumption", matching the rest). Plan: `docs/DYNAMIC_OPERATING_MODES_PLAN.md`. Tests: `tests/test_dynamic_modes_cli.py` (+13).
- **`schema`: Programme & Feature Flags section (`DEF-SCHEMA-ENTRANCE-FLAGS-MISSING`)** — `franklinwh-cli schema` now lists the `getEntranceInfo` flags it was missing: `sgipEntrance`, `ja12Entrance` and `sdcpFlag` under Programmes; `bbEntrance` and `bonusEnable` under Battery Bonus (HI); and `pcsEntrance`, `tariffSettingFlag`, `slSettingFlag`, `needCtTest`, `chargingPowerLimited`, `ahubAddressingFlag` and `backupSolution` under Controls & Setup. The section says an `*Entrance` flag means the programme is available, not that the gateway joined, and notes that `sgipFlag` and `sgipEntrance` are different fields. `--live` reuses the existing `get_entrance_info()` read (no extra call); JSON adds an `"entrance"` object. This also fixes the JA12 gate: it unwrapped `get_entrance_info()`'s already-unwrapped result a second time, got `{}`, and so never queried JA12 compliance capacity on any gateway. `--filter entrance` shows the section. Plan: `docs/SCHEMA_ENTRANCE_FLAGS_PLAN.md`. Tests: `tests/test_schema_entrance_flags.py` (+12).
- **`get_available_modes()` and `get_smart_energy_dispatch_status()` (`FEAT-DYNAMIC-MODES` phase 1)** — `get_available_modes()` lists the modes the gateway's own `getGatewayTouListV2` list offers, so Smart Energy Dispatch (workMode 7) appears only where it exists. Each entry has `canonicalName` (static; compare against this) and `name` (the gateway's display name, possibly dealer-customised). The mode-7 entry also carries `sdCanEnable`, `sdDisableReason` and `sdLearningDay`. `get_smart_energy_dispatch_status()` returns `enrolled`, `can_enable`, `disable_reason`, `learning_day`, `active` and `reserve_soc`. `enrolled` means a workMode 7 entry exists: CONFIRMED on an enrolled gateway (33 responses in one capture session), ASSUMED absent otherwise. `getEntranceInfo` has no field for this. Neither method is called by `get_stats()` or any polling path (`DEF-DYNAMIC-MODE-REVERT`). New constant `CANONICAL_MODE_NAMES`: `OPERATING_MODES` 1–3 unchanged, plus 7. Plan: `docs/DYNAMIC_OPERATING_MODES_PLAN.md`. Tests: `tests/test_dynamic_modes_library.py` (+11).
- **`get_ai_dispatch_explanation(date=None)`** — reads the Smart Energy Dispatch plan explanation the app shows under "Today's Plan": headline, the day's dispatch actions (time range, strategy, phase, SoC from/to, summary) and the estimated saving. It posts to `api-smart/ai/assistant/dispatch/explanation`, a separate service from `hes-gateway` with a `{code, msg, data}` envelope, and returns `data` raw. Seen once, from app 2.26.1 (2026-12-03). The app also sends `envId`, its own installation ID; this library omits it, and a live call (2026-12-04) confirmed the server returns a full plan without it. `userType` is sent as 1, as captured. `estimatedSaving` can be absent (it was when Self-Consumption was active). Tests: `tests/test_new_endpoints.py` (+3).
- **`franklinwh-cli mode --soc N --for MODE`** — changes one mode's reserve SoC without switching modes, e.g. `mode --soc 15 --for sed` for Smart Energy Dispatch. It sends the request the app sent to set the mode-7 reserve (`tou/updateSocV2 …&workMode=7&electricityType=1&soc=13`, 1 capture, app 2.26.1) through the existing `update_soc()`, then reads the mode list back and reports success only if the new value shows. It refuses, sending nothing, when the mode isn't on the gateway, its reserve isn't editable (`editSocFlag` false) or the value is outside the entry's `minSoc`–`maxSoc`. `--soc` without `--set` or `--for` was silently ignored; it now says what's needed and exits 1. Not yet run live. Tests: `tests/test_cli_mode_reserve_only.py` (+16).
- **`set_mode()` Smart Energy Dispatch (workMode 7, `FEAT-SET-MODE-7`)** — `set_mode(7)` (also `"sed"`, `"smart_energy_dispatch"`, `"energy_optimiser"`) switches an enrolled aGate into Smart Energy Dispatch, which the AU app calls "Energy Optimiser". It sends the same `updateTouModeV2` request the app does, preceded by a best-effort `notify_ai_cache()`, as in 1 app capture (2.26.1, 2026-12-03). If the gateway's mode list has no workMode 7 entry (not enrolled), or that entry has `sdCanEnable: false`, it raises `InvalidOperatingModeOption` without writing. `franklinwh-cli mode --set sed` uses it. New constants `SMART_ENERGY_DISPATCH = 7` and `MODE_SMART_ENERGY_DISPATCH`. `MODE_MAP` is unchanged, so code listing modes from it doesn't offer mode 7 to gateways that lack it. Plan: `docs/SET_MODE_SMART_ENERGY_DISPATCH_PLAN.md`. Tests: `tests/test_set_mode_smart_energy_dispatch.py` (+19).
- **`get_ai_dispatch_summary()`** — reads `aiDispatch/getAiDispatchSummary`, the Smart Energy Dispatch ("Energy Optimiser" in the app) summary: savings, battery SoC and reserve, the day's 5-minute solar/load/battery/SoC/grid series with the cloud's forecast for the rest of the day, and the buy/sell rates. The response is returned raw. Seen once, from app 2.26.1 (2026-12-03), so the docstring marks the series layout INFERRED. Test: `tests/test_new_endpoints.py::test_get_ai_dispatch_summary`.

### Changed
- **Library errors are ordinary exceptions (`DEF-EXCEPTIONS-BASEEXCEPTION`)** — `InvalidOperatingMode`, `InvalidOperatingModeOption`, `UauthorizedRequest`, `BadRequestParsingError` and `InvalidTOUScheduleOption` now derive from `Exception`, not `BaseException`. Before, `except Exception:` didn't catch them, so a refused `set_mode()` (e.g. Smart Energy Dispatch not enrolled) could end a caller's asyncio task. Catching them by name works as before. The CLI now reports them as "Command failed: …" (exit 1) instead of a traceback. Tests: `tests/test_exceptions_are_exceptions.py` (+22).
- **`mode --set` sends nothing when already in that mode** — if the gateway already reports the requested mode, the CLI prints "✓ Already in <mode>, nothing sent" and exits 0, instead of sending the switch and confirming it. It uses the mode `mode --set` already reads for its "from → to" line, so no call is added; that run takes about 1 s instead of ~5 s. Emergency Backup is always sent (a new `--duration` replaces the running timer), and so is a switch with `--soc`. New `--force` sends anyway. `--json` adds `already_in_mode: true` (with `accepted: null`, `confirmed: true`, `checks: 0`). CLI only: `set_mode()` is unchanged. Tests: `tests/test_cli_mode_set_skip_same.py` (+10).
- **`mode --set` wording (`DEF-CLI-MODE-SET-WORDING`)** — the progress lines no longer name the cloud: "Accepted by the cloud" → "Request accepted", "Refused by the cloud: …" → "Request refused: …", "Queued (gateway offline)" → "Request queued (gateway offline)", "Confirmed by the gateway" → "Confirmed". Text only; `--json` keys and exit codes unchanged. Tests: `tests/test_cli_mode_set_confirm.py` (assertions updated).
- **`set_mode(7)` waits at most 15 s for `notify_ai_cache()`** — it waited the full 30 s request timeout when that best-effort call got no answer, so a switch to Smart Energy Dispatch could take over 30 s (seen live 2026-12-05: 31.8 s). Of 172 app calls in `hars/`, 152 of 163 successes took 15 s or less, and the 9 failures each took about 30 s. The switch has succeeded both times the call failed (2 samples). New constant `franklinwh_cloud.mixins.modes.NOTIFY_AI_CACHE_WAIT_S`. Tests: `tests/test_set_mode_smart_energy_dispatch.py` (+2).
- **A timed-out write is reported as "outcome unknown" (`DEF-CLI-WRITE-TIMEOUT-SAYS-RETRY`)** — when a command that changes the aGate (`mode --set`, TOU writes, Smart Circuits, `gen --schedule`, `network set-wifi`, `fetch POST`, `raw`) gets no answer within 30 s, the CLI no longer says "try again". It says the change may already have been applied, names the read to check with, and exits **5** (new). Read-only commands keep the old message and exit 1. An unclassified command counts as a write. `switch_to_wifi()` now treats a write timeout as `write_ack.state == "unknown"` and goes on to verify instead of raising, and never retries the write. Its verify loop counts a timed-out poll as unreachable rather than crashing. Evidence: a WiFi write that timed out at 30 s was applied (`docs/troubleshooting/2026-12-03_sendmqtt_504.md`). Plan: `docs/CLI_WRITE_TIMEOUT_PLAN.md`. Tests: `tests/test_write_timeout_outcome_unknown.py` (+26).
- **WiFi band caveat states the vendor conflict (`DEF-WIFI-BAND-UNFILTERABLE`)** — the `network scan` warning, the `set-wifi` verify-timeout hint and the `scan_wifi_networks_ranked()` docstring no longer assert that the aGate joins 2.4 GHz only. FranklinWH's AU support page lists 2.4 and 5 GHz, while the Installation Guide p.59 says 2.4 GHz only; the text now says the documents conflict and suggests a 2.4 GHz network if joining fails. No logic change. Sources added to `docs/VENDOR_DOCUMENTS.md`. Test: `tests/test_network_state.py::TestScanBandCaveat::test_band_caveat_states_the_conflict_not_a_fact`.

### Fixed
- **MPPT and PV-port flags read from the right place** — `get_stats()` read `mpptEnFlag`, `mpptExportEn`, `installPv1Port` and `installPv2Port` from `runtimeData`, but `getDeviceCompositeInfo` sends them in `result.solarHaveVo` (generated schema and `tests/results/LIVE_MODE_TRACE.txt`), so `Current.mppt_en_flag`, `mppt_export_en`, `install_pv1_port` and `install_pv2_port` were always False/0. They now come from `solarHaveVo`, with `runtimeData` as a fallback. `mppt_en_flag` and `mppt_export_en` are now `None` when the cloud sends null or nothing, so "not reported" can be told apart from "disabled". The `schema` command shows the new path. Reported by the DC bridge from the owner's live capture, 2026-12-05.
- **`mode --set` confirms the switch from the gateway, and no longer says ✓ after a refusal (`DEF-CLI-MODE-SET-FALSE-SUCCESS`)** — it printed "✓ Mode set" whatever `set_mode()` returned, including `False` for a refused switch. It now prints `Switching mode: <current> → <requested>` (with the backup duration and next mode for Emergency Backup), how long the cloud took to accept, then reads the gateway's mode list back up to 3 times, about 5 s apart, and prints ✓ only when the new mode shows as active. A refusal shows the cloud's message and exits 1; not confirmed after 3 checks exits 1; a write timeout still exits 5. The switch is sent once; only the read-back repeats. `--json` returns `from`, `to`, `accepted`, `confirmed`, `elapsed_s`, `checks` (plus `refused`, `queued_offline`, `backup` when they apply) instead of a bare `true`. `set_mode()` now keeps its raw reply in `client.last_set_mode_response`, and its `tariffSettingFlag`, `touSendStatus`, `notify_ai_cache` and refusal log lines moved from WARNING/ERROR to INFO (shown with `-v`). Tests: `tests/test_cli_mode_set_confirm.py` (+10).
- **`set_mode()` sends the parameters the app sends (`DEF-SET-MODE-APP-PARAMS`)** — modes 1, 2 and 7 no longer send `backupForeverFlag` (the app never does, 52/52). Emergency Backup now sends `electricityType, oldIndex, workMode, backupForeverFlag, nextWorkMode` and, if timed, `durationMinute`, with no `soc` or `stromEn` (the app's shape in 11/13 captures), so it no longer calls `get_storm_settings()`. `nextWorkMode` is always sent (default 2, Self-Consumption); before, it was sent only for an int flag 2. Flags 0, 1 and 2 are accepted; with no flag it is 1 (until changed) rather than whatever the mode list held. Flags 0 and 2 need a duration of 30–4320 minutes and flag 1 refuses one, checked before any request (the old range check never ran). `mode --set backup --duration N` sends flag 0 under 1440 minutes and flag 2 from 1440, as the app did. Not yet run live. Plan: `docs/SET_MODE_APP_PARAMS_PLAN.md`. Tests: `tests/test_set_mode_app_params.py` (+23).
- **`smart_assistant()` no longer crashes with an int `requestType` (`DEF-SMART-ASSISTANT-UNBOUND`)** — it matched only the strings `"1"`/`"2"`, so its own default `1` raised `UnboundLocalError` before any request. `1` and `"1"` now mean the same; anything other than 1 or 2 raises `ValueError` without a request. The endpoint itself (`hes-gateway/terminal/smartAssistant`) is in no capture, so whether the server answers is unverified. Tests: `tests/test_smart_assistant_request_type.py` (+6).
- **Requests no longer send the host machine's name (`DEF-OPTDEVICE-HOSTNAME`)** — the default `optdevice` header was `platform.node()`, so every request told the vendor the computer's name, which often contains the owner's name. It is now the fixed string `franklinwh-cloud`. Callers passing their own `client_headers=` dict are unaffected. Found by the 2026-12-05 request audit. Tests: `tests/test_optdevice_no_hostname.py` (+2).
- **`getPcsHintInfo` and `saveTouDispatch` request bodies match the app (`DEF-PCS-HINT-BODY-KEY`, `DEF-COVER-CONTENT-FLAG-STRING`)** — `get_pcs_hintinfo()` now sends `dispatchIdLst` (the app's spelling) as a flat list of ints; it sent `dispatchIdList` wrapped in a second list, so the server may never have seen the IDs (INFERRED). A single int is sent as a one-item list. `set_tou_schedule()` now sends `coverContentFlag` as the JSON bool `false`; it sent the string `"false"`. `set_tou_schedule_multi()` already sent a bool. Evidence: 29/29 and 35/35 app captures (app 2.4.1–2.26.1, 2026-12-05 request audit). Not yet run live. Tests: `tests/test_request_body_shapes.py` (+4).
- **`get_geography_list(countryId)` never sent `countryId` (`DEF-GET-URL-QUERY-DROPPED`)** — httpx 0.28 replaces a URL's own query string whenever `params=` is passed (even `{}`), and `_get` always passes it, so a query written into the URL was silently dropped. `obtainGeographyList?countryId=N` reached the server without `countryId`. `_get` now merges the URL's query into the params; explicit and default params win on a clash, so every request that worked before is sent unchanged. Logs still show the URL as given. The dead `&lang=EN_US` in `get_device_info()` and `get_power_control_settings()` URLs is removed: it was always overridden by `lang=en_US`, which is still sent. Found by the 2026-12-05 app-vs-library request audit (the app sends `countryId` in 14/28 samples). `_post` already moved multi-parameter URL queries into params and is unchanged. Tests: `tests/test_get_url_query_kept.py` (+6).
- **`sendMqtt` reads are sent once more when the cloud gives no answer (`DEF-SENDMQTT-504-NO-RETRY`)** — a CloudFront 502/503/504 or the 30 s timeout used to fail the call outright; the official app hits the same failures (6 of 85 `sendMqtt` calls in one capture). Now the 13 read-only call sites (`get_stats()` internals, `get_bms_info`, `get_power_info`, `get_network_info`, `get_wifi_config`, `get_connection_status`, `get_network_switches`, `get_smart_circuits_info`, `get_agate_network_info`, `get_accessories_power_info`) send it again once, after 3 s, with a fresh sequence number. Writes are never retried: a write with no answer may still have applied (observed once). Codes 102/136, 429 and HTTP 500 are answers and aren't retried. New `Client(mqtt_read_retries=1)`; 0 switches it off. Each retry logs a WARNING naming the failure (nothing from the payload, which can carry credentials) and is counted in `get_metrics()["mqtt_read_retries"]`. Plan: `docs/SENDMQTT_READ_RETRY_PLAN.md`. Tests: `tests/test_sendmqtt_read_retry.py` (+17), including a source scan that fails if any `set_*` method opts in.
- **Smart Energy Dispatch docs: unsourced `oldIndex` claim removed, evidence count corrected** — `OPERATING_MODES_GUIDE.md` called mode 7's `oldIndex` (3) "the Modbus mode code" and drew a Modbus conclusion from it. That conclusion was unsourced, and Modbus behaviour is out of scope for this library, so it's gone; the guide now says only that `oldIndex` doesn't identify mode 7 and to use `workMode`. The guide also records how the cloud reports mode 7 while active: `currentWorkMode` 7, `runtimeData.mode` 1088, `runtimeData.name` "Smart Energy Dispatch" (1 sample). The evidence for the mode-7 entry was cited as "4 captures"; it is 33 of 33 mode-list responses, all in one capture session. Corrected in the guide, the plan, `CLI_SUPPORT_INFO.md`, and the `modes.py` / `support.py` docstrings and comments. Documentation only.
- **`check_ai_dispatch_invitation()` / `get_ai_offline_disable_flag()` docs said they return a dict** — they return the response's `result` as received: a bare `bool` (`false`, 18/18 captures) and a bare `int` (`0`, 18/18). Docstrings and `docs/API_REFERENCE.md` now say so, and that the invitation flag was `false` on an enrolled gateway, so it doesn't indicate enrolment. Documentation only; no code change.
- **`get_all_mode_soc()` mode names carry the gateway's trailing space** — the gateway's own name for Time-of-Use ends in a space, so `franklinwh-cli mode` printed "Time-of-Use :" (seen live 2026-12-05). Names are now stripped, and a missing or blank name falls back to `CANONICAL_MODE_NAMES`, as `get_available_modes()` already did. Display only; no caller compares these names. Tests: `tests/test_mode_soc.py` (+2).
- **`DEF-STATS-MODE-7-UNNAMED`** — `get_operating_mode_name()`, and so `get_stats()`'s `work_mode_desc`, named Smart Energy Dispatch "Mode 7". It now returns "Smart Energy Dispatch" from the static `CANONICAL_MODE_NAMES`, still with no API call. `discover`'s `operating_mode_name` uses the same table. Names for 1–3 are unchanged.
- **Login follows `url_base` (#39)** — `PasswordAuth` always logged in at `energy.franklinwh.com`, so `Client(..., url_base=...)` pointed at another server (such as the cloud emulator) still sent the account and password hash to the real cloud, and so did the re-login after a 401/10009. `PasswordAuth` (and `login`/`_login`) now take `url_base`, and a `Client` with a non-default `url_base` passes it to its fetcher before logging in. A default `Client` leaves a fetcher's own `url_base` alone.
- **`get_accessories(option=1)`** — now sends `gatewayId` and `lang` with `common/getAccessoryList`, as the official app does (217 calls in the owner's HTTP Toolkit captures). Before, it sent no gateway, so on an account with more than one aGate the list might not be the client's gateway (INFERRED; not seen on a multi-gateway account).
- **`get_tou_health()` mode name** — an account in FranklinWH's newer Smart Energy Dispatch mode (workMode 7) got `active_mode = "Mode 7"`, because only modes 1–3 had labels. Other modes now take their name from the `getGatewayTouListV2` mode list. Modes 1–3 keep their labels. Reported by the DC bridge from the owner's site, 2026-12-03.

### Removed
- **`emulator/` stub** — the 4-route FastAPI stub never ran (its login path didn't match `auth.py`). The FranklinWH Cloud emulator is now a module in franklinwh-gateway-emulator (`--cloud-port`); point `url_base` at it.
- **Telemetry (PostHog)** — the unfinished opt-in analytics hook is removed: `franklinwh_cloud/telemetry.py`, the CLI's `[telemetry]` ini handling, its tests and `docs/POSTHOG_POC.md`. It was never connected to a live project. The chaos test harness (`scripts/run_chaos_harness.sh`) no longer posts results to PostHog. The library now sends no usage data at all. Usage is measured from GitHub traffic and Home Assistant analytics instead (`docs/TELEMETRY.md`). If your `franklinwh.ini` has a `[telemetry]` section, it's now ignored.

## [0.6.5] - 2026-11-03

### Added
- **Home Assistant device identity** — `docs/HA_DEVICE_IDENTITY.md`: one Home Assistant device per integration per aGate (`FranklinWH Cloud <short8>`, `<prefix>_cloud_<FULL_SERIAL>`), for integrations built on this library. The source of truth is franklinwh-modbus-bridge `docs/ha-device-identity.md`.

### Fixed
- **`DEF-PACKAGE-DEVICE-CATALOG`** — `discover()` raised `FileNotFoundError` on every normal install (v0.4.9–v0.6.4): `const/device_catalog.json` was never put in the wheel, because `pyproject.toml` declared no package data. It only worked from a source checkout. Now declared under `[tool.setuptools.package-data]`, and `get_catalog()` works on a pip install. `tests/test_packaging.py` fails if any tracked data file is left undeclared. Reported by the fwhai integration.

## [0.6.4] - 2026-10-23

### Security
- **`DEF-LOG-SERIAL-MESSAGES`** — some messages outside the DEBUG hooks still carried the full gateway serial: the rate-limit WARNING (`GET <url> rate limited ...`, URL with `gatewayId=`), two DEBUG lines in `get_mode` and `set_tou_schedule_multi`, and the text of `FranklinWHTimeoutError`, `ForceSessionActiveError` and `GatewaySelectionError`. They now show the last 4. `GatewaySelectionError.serials` still holds the full serials for code. Seen live in the rate-limit WARNING, 2026-10-23. Tests: `tests/test_log_redaction.py` (+2, both fail without the fix).

### Notes
- The `DEF-429-BODY-CODE` case is now observed live: `getDeviceCompositeInfo` returned HTTP 200 with body `code: 429` (2026-10-23 04:40:14Z, one sample), answering the INFERRED note in 0.6.0.

## [0.6.3] - 2026-10-23

### Security
- **`DEF-DEBUG-LOG-PII` (#29)** — DEBUG request/response logs masked credentials and serials but still wrote personal data from bodies. E-mail, names, phone numbers, addresses, postcode, coordinates, site, gateway and smart-circuit names, Wi-Fi SSIDs, MAC and IP fields are now logged as `***`, and any e-mail address left in free text as `***@***`. Field names are taken from the OpenAPI field list. Plain `name` is masked too, so mode/programme names show as `***` in raw DEBUG bodies. Reported by the fwhai integration. Tests: `tests/test_log_redaction.py` (+2; the SSID in an existing test is now masked).

## [0.6.2] - 2026-10-23

### Security
- **`DEF-DEBUG-LOG-GATEWAY-LIST` (#27)** — the DEBUG response log of `getHomeGatewayList` still showed every gateway serial, under `id`: `list_gateway_serials()`/`resolve_gateway()` use a placeholder client serial, so the #25 scrub had nothing to match. The debug hooks now collect the serials from gateway-list responses and mask them (last 4) in that line and every later one. README: keep `httpx`, `httpcore` and `hpack` loggers at WARNING when the root logger is at DEBUG — they log `gatewayId=` URLs and the `loginToken` header themselves. Reported by the Direct Connect bridge. Test: `tests/test_log_redaction.py` (+1).

## [0.6.1] - 2026-10-21

### Security
- **`DEF-DEBUG-LOG-SECRETS` (#25)** — with the `franklinwh_cloud` logger at DEBUG, the request/response hooks logged every header in full, including `loginToken`, and URLs, parameters and bodies with the gateway serial. Credential headers (`loginToken`, `Authorization`, `Cookie`, ...) and secret fields (`password`, `token`, ...) are now logged as `***`; serials (`gatewayId`, `equipNo`, `sn`, ..., plus the client's own serial anywhere in a hook line) show only the last 4 (`***0042`). The `params=`/URL debug lines in `_get`/`_post` and the serial in mixin log messages are masked the same way. Helpers live in the new `franklinwh_cloud/log_redaction.py`. Reported by the Direct Connect bridge (HAOS test VM log; no public exposure).

### Fixed
- In DEBUG mode the client replaced its HTTP session to add the debug hooks, dropping the CloudFront edge-tracker hook and the default client headers. The hooks are now added to the existing session. Tests: `tests/test_log_redaction.py` (+4).

## [0.6.0] - 2026-10-21

### Added
- **`Client.aclose()` and `async with Client(...)` (`FEAT-CLIENT-ACLOSE`)** — `Client` opens an `httpx.AsyncClient` bound to the event loop that first uses it, and had no way to close it, so a poller building a `Client` per `asyncio.run()` pass leaked one session per pass. `aclose()` closes it (idempotent); the auth object and its token are untouched, so one `PasswordAuth` can be reused across Clients. Requested by the Direct Connect bridge.
- **`resolve_gateway(auth, serial=None)` and `list_gateway_serials(auth)` (`FEAT-RESOLVE-GATEWAY`)** — choose the aGate without guessing: one gateway on the account → it; a given serial → checked against the account (case-insensitive, returned in the account's spelling); none, several, or an unknown serial → `GatewaySelectionError` with `.serials`. `FranklinWHCloud.select_gateway()` keeps binding the first gateway when no serial is given (backward compatible) but now logs a warning when the account has several, and closes its temporary client. Requested by the Direct Connect bridge.

### Fixed
- **`DEF-429-BODY-CODE`** — the HTTP-429 handling above checked only the HTTP status. The cloud also reports rate limiting in the JSON body (`{"code": 429, "message": "Too Many Requests"}` — FWHAI logged it from `getDeviceCompositeInfo`, 2026-10-16), and `_post()` had no 429 handling at all. `_get()` and `_post()` now treat either form the same way: the explicit `{"code": 429, "message", "result": None, "retry_after"}` shape, counted in metrics, with rate-limiter backoff. A 429 is no longer stored in the stale-data cache as if it were good data. Whether the body form arrives with HTTP 200 is not captured (INFERRED). Tests: `tests/test_rate_limit_body_code.py` (5; 4 fail without the fix).
- **`DEF-AUTH-LOGIN-NULL-RESULT`** — `PasswordAuth` login raised a raw `TypeError` for any response code other than 401/400 that came with `result: null` (seen live 2026-10-21 by the Direct Connect bridge, with a mistyped email), and lost the server's code and message. It now raises the new `LoginError` carrying `.code` and `.message`; a non-JSON login body does too. `InvalidCredentialsException` (401) and `AccountLockedException` (400) are now subclasses of `LoginError` (and of `FranklinWHError`) and carry `.code`/`.message`, so existing `except` clauses are unchanged. `AccountLockedException.attempts_left` gives the `N` from "you still have N chances" — code 400 is also a **pre-lockout warning** (one live sample, 2026-10-17); the parse is INFERRED from that English sample and is `None` when the message has no count. A 429 at login (HTTP status or body code) raises the new `RateLimitedError` with `.retry_after`, deliberately **not** a `LoginError`, so lockout counters don't count it. Tests: `tests/test_auth_login_errors.py` (11).
- **`DEF-STATS-FIRST-POLL-ZERO`** — when the cloud returned no data on the first `get_stats()` call of a client (an empty payload or an HTTP 429), the zeros it returned were not flagged, so a 0% charge reading looked real. They're now marked `is_stale=True`, and a new `Stats.stale_reason` says why (`"empty_payload"` or `"rate_limited"`). The fallback to the last good reading carries the reason too. HTTP 429 responses from `_get()` now come back as an explicit `{"code": 429, ...}` (recorded in metrics and the rate limiter's backoff) instead of raising on an HTML body or looking like an empty payload. Tests: `tests/test_stats_stale_first_poll.py`. Reported by the fwhai integration.

## [0.5.0] - 2026-10-09

### Added
- **Energy field dictionary (`FEAT-ENERGY-FIELD-DICT`)** — `franklinwh_cloud.const.energy_fields` gives every energy-history array a readable column name, description, unit and evidence level (CONFIRMED / CORROBORATED / INFERRED). `franklinwh-cli energy` now uses it. `--all-fields` columns get readable names (e.g. `kwhSolarLoadArray` → `home_from_solar_kwh`); keys not in the dictionary keep their raw name. JSON output gains a `fields` block. New `--describe` prints the dictionary with no login. 5-minute output adds `run_status`, `run_status_label` and `battery_stored_kwh` by default (11 → 14 columns). Evidence: the energy flows balance across 12 months, 5-minute power integrates to the daily kWh within 3%, and `kwhTotalArray` = SoC × 13.6 kWh per aPower in 55,479/55,479 samples (`tests/results/2026-10-08_FEAT-ENERGY-FIELD-DICT_evidence.txt`). The `docs/cli-energy.md` tables are generated from the module, and a test catches drift. Traceable to `docs/ENERGY_FIELD_DICTIONARY_PLAN.md`.
- **`franklinwh-cli energy` (`FEAT-CLI-ENERGY`)** — Exports energy history for `--period day|week|month|year|ytd|lifetime` as a table, JSON or CSV (`--format`, `--output`). `--date` takes any day in the period and is snapped to its start (week → Monday). `--interval 5min` gives one day's 288 five-minute power samples. `--all-fields` adds every other array the API returns. Nulls stay empty or `null`, never `0`. Column meanings are INFERRED from field names. See `docs/cli-energy.md`; traceable to `docs/ENERGY_CLI_IMPLEMENTATION_PLAN.md`.
- **aGate WiFi switching (`FEAT-NETWORK-PHASE2`)** — Added `NetworkMixin` with `set_wifi_credentials()` and `switch_to_wifi()`, putting the gateway back onto a chosen WiFi SSID from the cloud without the vendor app. Closes the field failure where the aGate falls back to 4G on lost connectivity and does not reliably return. Uses cmdType 337 `opt:1`, the shape validated on live hardware (U2, 2026-08-09). Every write passes a preflight requiring a surviving fallback transport, and is confirmed by a debounced verify loop that correlates `currentNetType`, a real DHCP lease and the SSID actually in use. Traceable to `docs/NETWORK_PHASE2_IMPLEMENTATION_PLAN.md`.
- **`fwh network` CLI (`FEAT-NETWORK-PHASE2`)** — Added `network` (alias `net`) with `status`, `scan` and `set-wifi` subcommands. Exit codes 0/2/3/4 for success, preflight refusal, verify timeout and gateway offline. `--use-stored` re-asserts a known network without needing its password.
- **System Settings Mappings (`FEAT-HAR-API-EXTENSIONS`)** — Added `get_system_settings()` and `update_system_settings()` to `DevicesMixin` mapping to `/hes-gateway/terminal/system/getSystemSetting` and `/system/updateSystemSetting`.
- **AI Dispatch & VPP Eligibility (`FEAT-HAR-API-EXTENSIONS`)** — Added `check_ai_dispatch_invitation()`, `get_ai_offline_disable_flag()`, `check_vpp_eligibility()`, and `notify_ai_cache()` to `TouMixin`.
- **JA12 Compliance (`FEAT-HAR-API-EXTENSIONS`)** — Added `query_compliance_capacity()` to `TouMixin` to retrieve compliance cycling capacity constraints.
- **Account & Session Management (`FEAT-HAR-API-EXTENSIONS`)** — Added `query_terminal_user_info()`, `logout()`, and `update_fcm_token()` to `AccountMixin`.
- **Message Queries & Logging (`FEAT-HAR-API-EXTENSIONS`)** — Added `get_messages_by_type()` (filtered notification message log) and `get_run_log_list()` (country-level rules) to `AccountMixin`.
- **Help tooltips helper (`FEAT-HAR-API-EXTENSIONS`)** — Added `get_page_by_type_list()` to `DevicesMixin`.

### Fixed
- **Password fields masked in the debug log** — `_post()` logged full request payloads at DEBUG, so a WiFi password sent by `set_wifi_credentials()` would have appeared in clear text with debug logging on. Password, token and secret fields are now masked, including inside the gateway command's JSON body. Tests: `tests/test_log_redaction.py`.
- **`DEF-NULL-VALUE-GET-SWEEP`** — 283 call sites across the package rewritten from `x.get(key, {})` to `(x.get(key) or {})`. `dict.get(key, default)` returns the default only when the key is absent, so a key present with a null value yielded `None` and the following attribute access raised. This had already taken out `diag`'s Gateway section on live hardware and silently blanked the operating mode, run status and SoC in the same report. Guard tests now fail if the pattern reappears.
- **Cloud-contact heartbeat (`FEAT-CLOUD-UPTIME-HEARTBEAT`)** — `Client.get_gateway_heartbeat()` reports when the gateway last completed a cloud round trip, plus `offline_for_s` and a consecutive-failure count. Recorded at `_mqtt_send`, the single gateway round-trip chokepoint, and persisted to `~/.franklinwh/heartbeat/` so an outage's onset survives a process restart. `fwh network status` shows the last confirmed contact and escalates to an error during a sustained outage. New `Client` keyword arguments `heartbeat` (default True) and `heartbeat_dir`; nothing is written until an MQTT call is actually made. Alert thresholds are deliberately left to the consumer.
- **`DEF-SUPPORT-RSSI-DBM`** — `franklinwh-cli support` labelled two different non-dBm scales as dBm. `operatorRSSI` is a 0-52 vendor scale and now renders as such; the 4G signal line read the deprecated `mobile_signal_dbm` alias, whose value is a 0-100 percentage, and now reads `mobile_signal_pct` and prints `%`. The `mobile_signal_dbm` output key is retained for backward compatibility.
- **Generator charge schedule can be set** — `Client.set_generator_charge_schedule()` and `franklinwh-cli gen --schedule START-END` write up to three daily windows. The payload mirrors the write captured from the official app. **Times are gateway-local wall clock and are not converted.** Overlapping windows and windows spanning midnight are rejected: the app does not permit the former, and the latter has never been observed.
- **`franklinwh-cli gen` renders the generator charge schedule** — `selectIotGenerator` returns three windows (`charge1En`/`charge1StartTime`/`charge1EndTime`, and the same for 2 and 3). These were never surfaced. Read-only; a setter is not yet implemented.
- **Capture requests and vendor-document register** — `docs/CAPTURE_REQUESTS.md` states what evidence the project still needs and how to produce it safely; `docs/VENDOR_DOCUMENTS.md` records each cited vendor document with the version and date printed in it.
- **cmdType 387/389 recorded as an unconfirmed Smart Circuits path** — documented in `docs/MQTT_CMD_CATALOG.md` and `docs/CAPABILITY_RESOLUTION_SPEC.md`. Not implemented: neither command appears in the capture corpus.
- **`DEF-SPAN-FLAG-IS-CONFIG-NOT-DETECTION`** — `spanFlag` was documented as "SPAN panel detected" and rendered by `diag` as "Active"/"Inactive". It is neither: the flag records that an installer *configured* the integration in the app, and `0` does not mean no panel is present. Now documented as configuration and rendered "Configured"/"Not configured". `get_connectivity_overview()` gains `span_configured`; the existing `span_connected` key is unchanged.
- **SPAN integration documented** — `docs/SPAN_INTEGRATION.md` records how the aGate talks to a SPAN panel, from SPAN's own app note: SunSpec Modbus over TCP 502 with the **aGate as client**, the panel's Aux Comms/ETH-1 cabled to the aGate's Ethernet port, and **SPAN supplying the aGate's internet over that link**. Also notes that our `modbus_tcp_502_open` probe tests the aGate, not the SPAN panel — different services, same port number.
- **`switch_to_wifi()` notes an open question about SPAN sites** — a SPAN panel talks to the aGate over its local Ethernet port. Whether moving the gateway's internet transport to WiFi affects that link hasn't been verified; it's assumed not to (`DEF-WIFI-SWITCH-BREAKS-SPAN`).
- **`set_generator_charge_schedule()` verifies by reading back** ⚠️ — the gateway **accepts schedules it does not store**, so the acknowledgement alone proves nothing. The method now re-reads the schedule and compares field by field, returning `{ack, verified, mismatches, note}`. `verified` is the field that matters; `None` means the check could not run, which is not the same as passing. Other setters still report the ack as success — tracked as `DEF-WRITES-NOT-VERIFIED`.
- **`DEF-SC-FREQ-UNMODELLED` resolved** — `SwNFreq` is the schedule's **Cycle interval, in days**. Confirmed against live hardware: a circuit set to a 60-day cycle in the app reads back `SwNFreq = 60`, an unscheduled circuit reads `0`. Now documented in `schema`.
- **`DEF-SC-TIMESET-UNDECIPHERED` resolved** — the app's Timing Supply screen refuses a third entry with "Only two time slots can be scheduled" and renders each as a start–end range, establishing that the four `SwNTime` entries are **two ranges**. Circuit schedules now report `role` (start/end), `range` and a confirmed `pairing`.
- **`DEF-SC-DATE-DISCARDED`** — the date half of `SwNTime` was being stripped as a placeholder. It is the **execution date**: the corpus carries real dates alongside the `2000-01-01` unset sentinel, and the app shows an "Execution time" for a *Once only* schedule. It is now retained, with the sentinel normalised to `null`.
- **SOC Auto Cut-off documented as off-grid only** — the FranklinWH support documentation states it "automatically disconnects circuits in sequence based on battery SOC **during a grid outage**". A configured threshold does nothing while grid-tied, which `franklinwh-cli sc` now says when rendering it.
- **Generator settings and schedules in `discover` and `schema`** — the snapshot's `accessories.smart_circuits` gains `schedules` (per-circuit slots with their enabled state, taken from the cmdType 311 payload `discover()` already fetched, so no extra call), and `accessories.generator` carries the generator's settings and three charge windows at **tier 3**, fetched only when a generator was detected. `schema` gains `GENERATOR_SCHEMA` and `SMART_CIRCUIT_SCHEDULE_SCHEMA`, documenting the SoC thresholds as `genStartElec`/`genCloseElec`, keeping `mode` and `manuSw` distinct, and marking the charge windows as gateway-local wall clock.
- **`discover(probe_local=True)` checks LAN reachability** — the snapshot gains a `local` block reporting whether the gateway answers on its own network: TCP **9000** (the local "Direct Connection" API), falling back to **22**, plus an informational Modbus **502** check. Opt-in, because every other field in `discover()` comes from the cloud and works from anywhere, whereas a port probe only means something on the gateway's LAN. `local_host` skips the address lookup; otherwise the address is taken from the active transport at the cost of one extra cmdType 317 read. `reachable` is `None` — not `False` — when there was no address to probe.
- **`local.*` fields documented in `schema`** — `franklinwh-cli schema --filter network` now lists `local.probed`, `local.reachable`, `local.port` and `local.host`, marked as a TCP probe from the caller rather than a field the gateway sent. These were already produced by `get_network_state(probe_local=True)` but had never appeared in the field inventory.
- **Unified Smart Circuit and Generator views** — `Client.get_smart_circuit_detail()` and `Client.get_generator_detail()` compose per-circuit configuration and schedule (cmdType 311) with live metrics (cmdType 353/354) in one call. Exposed as `franklinwh-cli sc --detail [--circuit N]` and a new `franklinwh-cli gen`. Read-only. Metric values are returned raw except the generator frequency, the only field with an established scale.
- **`set_generator_mode()` is misnamed — it does not set the operating mode.** ⚠️ **Integrators should read this.** The method posts `manuSw`, which the capture corpus shows is a **manual start/stop command acting on generator state** (a `manuSw: 2` write moved `genStat` Running → Cooldown and left `manuSw` itself unchanged). The separate `mode` field is the actual mode setter — four writes each moved only it. **Behaviour is unchanged in this release**; correcting it alters what a public method does and needs sign-off. The docstring now carries the evidence. Tracked as `DEF-GEN-MODE-WRITES-MANUSW`.
- **`DEF-GEN-SOC-FIELD-NAMES`** — `franklinwh-cli gen` labelled the generator SoC thresholds `genStartSoc`/`genStopSoc`; the fields the gateway returns are `genStartElec`/`genCloseElec`. Also labels `genRatedPower`, `genModel`, `startDelTime` and `generatorAlarmFlag` rather than leaving them unnamed.
- **aHub recorded as a Smart Circuits controller** — the device catalog described it only as an aPower companion. The vendor manual (V1.0, 2026-01-22, p.10) documents up to 4×240 V or 8×120 V circuits with programmable scheduling. Note cmdType 311 has three hardcoded slots and cannot represent them.
- **`DEF-ACCESSORY-POWER-OPTION-TYPE`** — `get_accessories_power_info()` accepted an `int` default that matched none of its string comparisons, so the default call returned the raw payload instead of the Smart Circuits view. Both types now work, and circuits are discovered from the returned keys rather than hardcoded to two.
- **`DEF-AC-TOPOLOGY-INCONSISTENT`** — the API reports L1/L2 for every installation, including single-phase AU/NZ sites where no second conductor exists. `franklinwh-cli bms`, `support` and `schema` presented those as independent readings; `discover` already did not. Topology is now resolved once in the new `franklinwh_cloud.ac_topology` module and applied consistently. `support` gains an additive `ac_legs_are_real` field; existing keys are unchanged.
- **`DEF-SC-SCHEDULE-NOT-RENDERED`** — `franklinwh-cli sc` displayed no schedule on current firmware. It rendered only the legacy V1 open/close integers, which this firmware does not send; the V2 `SwNTime` arrays it does send were parsed and emitted by `--json` but never shown. Slots are now listed with their enable state, positionally rather than as start/end windows, since the pairing is not established.
- **Time and time-zone guide** — added `docs/TIME_AND_TIMEZONES.md`, covering gateway-local vs client-local vs absolute time, the fact that every timestamp the gateway returns is naive, and how to coordinate several gateways across zones. `franklinwh-cli diag` now renders the gateway's own clock beside its zone; it was fetched and discarded before.
- **`DEF-TOU-SAVE-NO-LONGER-SWITCHES-MODE`** — the library documented that `saveTouDispatch` saves a schedule *and* switches the system to TOU mode. Current firmware no longer does: the schedule is saved and the mode is left alone, with the official app offering the switch as a separate step. Callers that want the schedule to take effect must now call `set_mode("Time of Use")` themselves. Documentation corrected with the evidence window (the old behaviour is confirmed through app 2.11.0 / 2026-03), and `franklinwh-cli tou` no longer reports a non-TOU mode after saving as unexpected.
- **JA12 compliance capacity in `schema --live`** — `franklinwh-cli schema --live` now shows California Title 24 JA12 compliance cycling capacity, requested only when the gateway reports `ja12Entrance`. The endpoint has no captured response in the corpus, so values are rendered raw with no declared schema or units, and passed through verbatim under `--json`.
- **Evidence standard (AP-14)** — added `.agents/policies/evidence_standard.md`, referenced from `AGENT.md` and `CLAUDE.md`. The API is reverse-engineered, so every field meaning is an inference: claims about wire semantics now carry an evidence tier (CONFIRMED / OBSERVED / INFERRED / ASSUMED) and a citation, and nothing may be asserted as deprecated, unreleased or defective, since those are indistinguishable from outside.
- **`franklinwh-cli support` scheme flags** — no longer printed as "✅ Enrolled" beneath a comment describing them as eligibility flags; they now read "✅ Flag set". `bb` is labelled Hawaiian Electric Battery Bonus rather than "Backup Battery scheme", and the unsourced SDCP expansion has been withdrawn.
- **`DEF-PROGRAMME-ENTRANCE-OVERCLAIM`** — `franklinwh-cli discover` reported SGIP, Battery Bonus and JA12 as "Enrolled" whenever the corresponding `*Entrance` field was set. Nothing establishes that those fields mean enrolment rather than eligibility, so the set case now reads "Available or enrolled"; the unset case still reads "Not enrolled", which holds either way.
- **`DEF-ISJOINJA12-NEVER-READ`** — `isJoinJA12` is now read into the new `flags.ja12_joined`, which `discover` prefers for JA12 when the gateway reports it. It stays `None` when absent, since most firmware does not send it.
- **`DEF-BB-GROUP-MISLABEL`** — `schema` grouped `bbDischargePower` under "Backup Battery". `bb` is Battery Bonus, the Hawaiian Electric programme, as `discovery.py` has always documented for the sibling enrolment flag. Relabelled "Battery Bonus (HI)".
- **NEM scheme no longer claimed outside the US** — `discover()` mapped `nemType: 0` to "NEM 2.0" via the catalog, labelling Australian systems with a Californian tariff scheme. No NEM label is now asserted unless the gateway's country is the US; the wire value is preserved in the new `flags.nem_type_raw`. Whether `0` is a real value or an unset sentinel remains open (`DEF-NEM-TYPE-ZERO-UNRESOLVED`).
- **`DEF-SCHEMA-TOTALS-POWER-FILTER`** — `franklinwh-cli schema --filter power` printed the `stats.totals` section header with no rows beneath it. No totals group name contains "power", so substring matching excluded all of them. `power` and `energy` now match every totals group, in both the terminal and JSON output paths.
- **`DEF-TOU-NEXT-WAVE-OVERFLOW`** — `franklinwh-cli tou --next` rendered `Super Off-Peak10h 00m`, the 14-character wave label overflowing a 12-wide column into DURATION. Widened to 15 to match the full schedule table.
- **`DEF-DISCOVER-TOU-WRONG-ENDPOINT`** — `discover()` read five TOU-derived fields from `get_gateway_tou_list()`, which does not carry them. `pto_date`, `electric_company`, `tariff_name` and `der_schedule` could never populate, and `nem_type` silently reported "NEM 2.0" for every system because the absent `nemType` defaulted to 0. Those fields now come from `get_tou_dispatch_detail()`, while the VPP enrolment and SoC fields continue to come from the list endpoint — the two responses carry disjoint field sets, so neither call can serve both.
- **Vendor port naming documented as unreliable** — the Commissioning Guide shows that "Eth1" is the household port on one aGate revision and the *debug* port on another, and that aGate X 1.3/1.3.1 exposes a single physical `ETH` port while the API still reports both `eth0` and `eth1`. Recorded in the design document; `NETWORK_TYPES` labels remain keyed to the API field name and deliberately assert no mapping to vendor port numbers.
- **Vendor-documented constraints (`DEF-WIFI-BAND-UNFILTERABLE`, Ethernet port labelling)** — the FranklinWH System Installation Guide p.59 states the aGate joins 2.4 GHz Wi-Fi only, while the scan discovers both bands and reports no band field. `scan_wifi_networks_ranked()` now carries that caveat on every scan and the `switch_to_wifi()` verify timeout names a 5 GHz target as a likely cause. Ethernet labels changed from `Ethernet 1`/`Ethernet 2` to `Ethernet (eth0)`/`Ethernet (eth1)`: the guide reserves the household cable for the port it calls `Eth1`, and the old labels implied a mapping to vendor port numbers that is not established.
- **`DEF-CONNTYPE-ENCODING-WRONG`** — corrected a long-standing and unsourced claim that `runtimeData.connType` used a different encoding (`0=4G, 1=WiFi, 2=Ethernet`) from `currentNetType`. Across 20,471 samples in the capture corpus `connType` is only ever `{2, 3, 4}`, matching `NETWORK_TYPES`; 0 and 1 never occur. `models.py`, `const/devices.py` and the design document are corrected. An earlier change in this release, made on the strength of that comment, briefly rendered `franklinwh-cli status` as `Unknown (3)` on a healthy gateway and has been reverted — `status.py` was correct as written.
- **`DEF-SUPPORT-NETTYPE-ENUM`** — `franklinwh-cli support` carried its own bitmask-style network table indexed with `currentNetType`, labelling `Ethernet 1` as `WiFi`. Now shares `const.devices.NETWORK_TYPES`. The cellular check `in (4, 5, 6, 13)` became `== 4`, since the other values cannot occur under this encoding.
- **`DEF-PII-MAC-BLINDSPOT`** — `scripts/check_pii.py` now detects MAC addresses. Obvious placeholder prefixes pass.
- **Local reachability discriminator** — `get_network_state(probe_local=True)` and `fwh network status --probe-local` check whether the aGate answers on its LAN address (TCP 9000, the local broker / "Direct Connection" port, falling back to 22). Combined with cloud round-trip success this separates "gateway alive but the cloud path is broken" from "gateway down" from "you are not on its LAN". Opt-in, never gates a write, and reports `reachable: null` when there is no address to probe rather than reporting a failure.
- **`DEF-AWS-STATUS-SOURCE`** — `get_network_state()['cloud']` gains `gateway_reachable`, the only evidenced claim in that block: the payload reached the caller through the cloud, so the cloud path works. The gateway's own `awsStatus` flags are exposed as `aws_status_317_raw` and `aws_status_339_raw` (the two disagree on live hardware) and are no longer presented as the verdict — `fwh network status` labels them "Gateway self-report" and the `schema` health check reports the disagreement. `aws_connected` and `internet` keep their existing meaning and value.
- **`DEF-PREFLIGHT-UNVERIFIED-ETHERNET`** — the network write-safety preflight counted any Ethernet port holding an address as a surviving fallback. One aGate Ethernet port is reserved for FranklinWH-internal use and can hold an address with no route to the cloud, so a write could have proceeded on a fallback unable to catch it. Ethernet now counts only when it is the active transport; `trust_ethernet=True` / `--trust-ethernet` opts back in. WiFi and 4G behaviour is unchanged.
- **`DEF-ETH-LINK-SHARED-FLAG`** — `get_network_state()` now tags eth0/eth1 with `link_shared: True`, and both renderers say so. The firmware reports a single Ethernet link status for the pair, which was previously presented as two independent per-port readings.
- **Network reporting presentation (`DEF-DIAG-PRIMARY-LINK-WORDING`, `DEF-SCHEMA-DHCP-NOT-RENDERED`, `DEF-NET-STATUS-CLOUD-CAVEAT`)** — `diag` now labels the active transport `Active Link` rather than `Primary Link`, since the gateway selects it autonomously (the `primary` JSON key is unchanged). `schema`'s network table gains the `addr src` column for the `interfaces[].dhcp` field it already advertised. `fwh network status` now warns that the cmdType 339 cloud flags are known to contradict observable reality, instead of printing bare crosses that read as "gateway offline".
- **`DEF-DIAG-NETTYPE-ENUM`** — `franklinwh-cli diag` reported `Active Network: WiFi+Ethernet` on a gateway connected over WiFi only. A local bitmask-style lookup table was being indexed with `currentNetType`, which is positional (`1=Ethernet 1, 2=Ethernet 2, 3=WiFi, 4=4G Mobile`). Replaced with the shared `const.devices.NETWORK_TYPES`; unrecognised ids now render `Unknown (n)` rather than a wrong label.
- **`DEF-DIAG-SIGNAL-SOURCE` / `DEF-DIAG-RSSI-DBM`** — `diag` reported `WiFi Signal: 0.0%` and `4G/Mobile Signal: 0.0%` on a gateway reporting 72% WiFi via cmdType 339 and `operatorRSSI` 22 via 317; both were sourced from 203/runtimeData, unpopulated on this firmware. WiFi now prefers the 339-extended `WifiSignalStrength` (same 0-100 unit). 4G exposes `signals.mobile_signal_raw` on its documented 0-52 vendor scale rather than overwriting the `mobile_signal` percentage — the two are different units. `diag` no longer labels `operatorRSSI` as dBm. Both `signals` keys are preserved; the new ones are additive.
- **`DEF-DIAG-GATEWAY-NONE-GUARD`** — `franklinwh-cli diag` Gateway section crashed with `'NoneType' object has no attribute 'get'`. `.get(key, default)` returns the default only when the key is absent, but the API returns `result`, `solarHaveVo` and `runtimeData` present with a null value. The abort also blanked the operating mode, run status and SoC in the same report. Guarded with `or {}` at each site.
- **`DEF-DIAG-BACKUP-FALSE-NEGATIVE`** — `franklinwh-cli diag` reported `Backup Links: None viable` on a gateway with a working 4G lifeline. Fallback viability was derived from `signals.mobile_signal` (203/runtimeData), which reads `0.0` on hardware where 317 `operatorRSSI` reports 22/52 with the SIM active. Now sourced from `get_network_state()['available_transports']`, which encodes the per-transport availability rule corrected by live data. The legacy derivation is retained as a fallback when network state is unavailable.
- **`DEF-NETWORK-CACHE-STALE`** — Network reads (`get_network_info` 120s, `get_wifi_config` 300s, `get_connectivity_overview` 120s) are now invalidated on the write path and before every verification poll. Previously a post-write check read state from before the write. Defects 6 and 7 of `docs/NETWORK_CONNECTIVITY_DESIGN.md`.
- **`DEF-NOTIFICATION-SETTINGS-TYPO`** — Fixed critical URL typo in `get_notification_settings()` in `AccountMixin`, correcting it from `/hes-gateway/terminal/selectTerPusselectEventClassification` to `/hes-gateway/terminal/selectEventClassification`.
- **`DEF-USER-RESOURCES-DRIFT`** — Fixed endpoint drift in `get_user_resources()`, correcting path to `/hes-gateway/newApi/api-user/app/resource/getUserResources/v2` and adding a robust fallback to parse both legacy `"result"` and new `"data"` JSON structures.

## [0.4.10] - 2026-10-08

### Fixed
- **`DEF-ENERGY-PERIOD-PARAM`** — `get_power_details()` and `get_electric_data()` returned empty arrays for week, month and year. `getFhpElectricData` reads the date from `dayTime` for type 1 (day) only; types 2–5 read `startDate` and silently ignore `dayTime`. Both methods now send the key that matches the type; signatures are unchanged. A week must be requested by its **Monday** — any other day returns empty arrays — which `docs/API_REFERENCE.md` had as "end of week"; month and year accept any day inside them. Confirmed by a live read-only probe (`tests/results/2026-10-08_DEF-ENERGY-PERIOD-PARAM_live_probe.txt`) and the `hars/` corpus (type 1 `dayTime` ×3011; types 2–5 `startDate` ×56, never `dayTime`). Fix-only release cut from v0.4.9. Tests: 405 passed, 39 skipped (opt-in live) — `tests/results/2026-10-08_v0.4.10_release_pass.txt`.

## [0.4.9] - 2026-05-31

### Fixed
- **`DEF-TOU-STRATEGY-REJECT`** — Resolved severe Spring Boot backend validation rejections (`"strategy table is wrong"`) by dynamically preserving season `id` and `templateId` values (in `set_tou_schedule` and `set_tou_schedule_multi`) instead of overwriting them with `null`.
- **`DEF-TOU-DAY-TYPE-METADATA`** — Retained database `id`, `ccociateType`, and `ladderRate` fields when constructing or updating day type entries inside `dayTypeVoList`.
- **`DEF-TOU-BLOCK-ENRICHMENT`** — Automatically enriched newly constructed custom time blocks in `detailVoList` with correct hardware-matching default fields (`solarPriority`, `loadPriority`, `briefDescribe`, `solarCutoff`, `useModeFlag`) look-up resolved from the active gateway's `touDispatchList` configuration templates.
- **`DEF-TOU-GAP-DUPLICATION`** — Patched a severe gap-filling algorithm defect in `set_tou_schedule` where `priorEndTime` was compared against the current block's `endTime` instead of the previous block's `endHourTime` when `dict_count > 1`, eliminating the duplicate/overlapping time block issue that historically corrupted active gateway configurations.

## [0.4.8] - 2026-05-04

### Added
- **MAC-1 / AD Module Discovery (`FEAT-MAC1-DISCOVERY`)** — Expanded `DeviceSnapshot` and `discover`/`support` CLI commands to catalog the Meter Adaptor Collar (MAC-1) via `msaModel` and `msaSn`, as well as `adModuleHdVer` and `adModuleAppVer` from `get_agate_info`. Added redaction for `msaSn` in the `support` snapshot.
- **Emulator Foundation (`FEAT-TEST-API-PROXY`)** — Created top-level `emulator/` directory with a fully decoupled FastAPI proxy server (`emulator/main.py`) that intercepts `franklinwh-cloud` library requests and returns synthetic responses. Includes request-logging middleware simulating `@NotNull` Java Spring Boot constraints. Documented in `emulator/README.md` with instructions for routing `franklinwh-cli` against `localhost:8080` for offline structural failure experiments.
- **`emulator` dependency group** — Added `fastapi[standard]>=0.110.0` and `uvicorn` as an isolated optional dependency group in `pyproject.toml` (`pip install -e ".[emulator]"`), keeping emulator deps fully decoupled from the core library and test suite.
- **Live JSON schema validation (`FEAT-TEST-INTEGRATION`)** — Added `_assert_live_schema(path, method, payload)` helper to `tests/test_live.py`. Dynamically loads `docs/franklinwh_openapi.json` and validates live API payloads against the formal spec using `jsonschema`, providing automatic detection of undocumented upstream API mutations.

### Changed
- **`OPT-MODE-COMPOSITE-HINT`** — `get_mode()` and `set_mode()` now accept an optional keyword-only `composite_hint: dict | None = None` parameter. When supplied (as the full response dict from a recent `get_device_composite_info()` call), both methods skip their internal `getDeviceCompositeInfo` REST GET entirely. Eliminates a redundant API round-trip on callers that already hold fresh composite data (e.g. FHAI gateway service calling `get_mode()` in the same poll tick as `get_stats()`). Fully backward-compatible — default `None` preserves original behaviour. See `docs/API_COOKBOOK.md §Transport Architecture`.

### Documentation
- **`docs/API_COOKBOOK.md`** — New "🚦 Transport Architecture: REST GET vs MQTT Relay" section explaining the two transport paths (REST GET vs `sendMqtt` hardware relay), the `203/`, `211/`, `311/` schema source prefix notation, the `get_stats()` conditional call tree, the `composite_hint` optimisation pattern, and why developers should not bypass the library's transport layer.
- **`docs/MQTT_CMD_CATALOG.md`** — Added disambiguation note to the `cmdType 203` row clarifying that `_status()` is a legacy private path not called by `get_stats()`, which uses `getDeviceCompositeInfo` REST GET instead.
- **`docs/CLI_SCHEMA_COMMAND.md`** — Updated Source column description and source codes table: corrected misleading "MQTT command" label to accurate "API transport" framing; added `[!IMPORTANT]` callout clarifying `203/` is a REST GET; expanded table with Transport, Cost, and "When it fires" columns for each source prefix.

### Fixed
- **`DEF-GRID-PROFILE-DYNAMIC-ID`** — `get_grid_profile_info(requestType=2)` was hardcoding `systemId=0`, returning empty `{}` payloads from the API. The method now auto-fetches the active profile `currentId` from `requestType=1` when `systemId` is not supplied. Also fixed `UnboundLocalError` caused by the CLI passing `requestType` as a string — now cast to `int` before branching logic.
- **`DEF-TOU-LOG-NOISE`** — `get_tou_info()` was emitting two `logger.info()` calls on every poll cycle (`option = {option}` and `returning current=..., next=...`). Both downgraded to `logger.debug()` to eliminate INFO-level spam in Home Assistant system logs.
- **`DEF-DYNAMIC-MODE-REVERT`** — Reverted unauthorised `FEAT-MODE-DYNAMIC-LIST` partial implementation. `get_operating_mode_name()` was silently calling `get_gateway_tou_list()` on every `get_stats()` poll and returning dealer-customised strings (e.g. `"peak"`) which broke downstream clients comparing against canonical mode names like `"Time of Use"`. Reverted to stable `OPERATING_MODES` dict lookup. `FEAT-MODE-DYNAMIC-LIST` remains ON HOLD pending approved design — see `defect_list.md`.
- **`DEF-RELAY-INV`** — Relay states in `diag` and `discover` were inverted: the firmware encodes `1=OPEN, 0=CLOSED` but `fmt_relay` displayed `1` as `● CLOSED`. Fixed in `diag.py` (corrected comment + swapped display strings), `mixins/discover.py` (primary relay `main_sw` index comment corrected to `[Grid, Gen, Solar]`; storage changed from `bool(val)` to `not bool(val)` for both primary and extended relays; `stats.grid_relay2` attr path corrected to `stats.current.grid_relay2`), and `cli_commands/discover.py` (relay display changed from `ON/OFF` to `● CLOSED / ○ OPEN`). Verified live against `main_sw=[1,0,1]` (Grid=OPEN, Gen=CLOSED, Solar=OPEN) and cmdType 211 extended relay fields.
- **`DEF-BMS-STATE-SWAP`** — `BMS_STATE` in `states.py` had `6` mapped to `"Discharging"` and `7` to `"Charging"`, inverting the firmware ground truth (`V10R01B04D00`, captured 2026-02-23). Fixed to `6="Charging"`, `7="Discharging"` per the invariant `bms_work = run_status + 5`. Added `BMS_WORK_OFFSET = 5` constant and `DCDC_STATE` map (mirrors `bms_work`, standby at `4`) to prevent consumers using `RUN_STATUS` as a wrong-dict lookup for `bms_work` values. Both exported from `franklinwh_cloud.const`.
- **`DEF-ELECTRICAL-METRICS-LAYER`** — `get_stats()` now accepts `include_electrical: bool = False`. When `True`, calls `get_power_info()` (cmdType 211) internally and populates `grid_voltage1/2`, `grid_current1/2`, `grid_frequency`, `grid_set_frequency`, `grid_line_voltage` (correctly ÷10 scaled from raw integer), `generator_voltage`, and extended relays (`grid_relay2`, `black_start_relay`, `pv_relay2`, `bfpv_apbox_relay`) on `Current`. Scaling logic lives in the library — consumers call `get_stats(include_electrical=True)` on their slow cadence and read pre-scaled fields.
- **`DEF-GRID-STATUS-SEMANTIC`** *(superseded by DEF-GRID-STATE-ENUM below)* — `Current.grid_status: GridStatus` replaced with `grid_outage: bool`. `GridStatus.NORMAL` was semantically wrong for permanently-islanded systems (`offgridreason=0` means "no outage detected", not "grid is present"). `grid_outage=True` only when firmware reports an active grid loss (`offGridFlag` or `offgridreason > 0`). `GridStatus` enum retained for `set_grid_status()` command path only. All CLI consumers updated: `Connected` / `Outage` labels replace `NORMAL` / `DOWN` / `OFF`.
- **`DEF-GRID-STATE-ENUM`** — `grid_outage: bool` removed and replaced with `grid_connection_state: GridConnectionState` (four-state enum). The bool model conflated `Not-Grid-Tied` and `Simulated-Off-Grid` into `False`, making it impossible to distinguish deliberately-islanded systems from grid-tied ones. The enum provides unambiguous state for all topologies:

  | State | `.value` | Condition |
  |-------|----------|-----------|
  | `CONNECTED` | `"Connected"` | `main_sw[0]==1` (relay CLOSED) |
  | `OUTAGE` | `"Outage"` | `offGridFlag==1` (firmware-authoritative) |
  | `SIMULATED_OFF_GRID` | `"SimulatedOffGrid"` | `main_sw[0]==0` AND `offgridState==1` |
  | `NOT_GRID_TIED` | `"NotGridTied"` | `gridFlag==False` from `get_entrance_info()` |

  **Detection strategy:** `NOT_GRID_TIED` cached once at startup via `get_entrance_info()` (never re-polled). `get_grid_status()` called only when `main_sw[0]==0` OR `offgridreason!=null` — zero overhead on connected systems. Dual-gate handles firmware API reporting lag (~5–10s) where `offgridreason` is set before `main_sw` updates (mechanical relay settling — expected vendor behaviour).

  **Live-verified** (2026-04-10): Full `CONNECTED → SIMULATED_OFF_GRID → CONNECTED` cycle via `TestLiveGridConnectionState`. `offgridState=1`, `main_sw[0]=0`, and `GridConnectionState.SIMULATED_OFF_GRID` all confirmed.

  **Breaking change:** `Current.grid_outage: bool` removed. Consumers migrate to `stats.current.grid_connection_state` (enum) or `.value` (str). See `docs/API_COOKBOOK.md §Grid Connection State` for full annotated examples.

  **Files changed:** `models.py`, `mixins/stats.py`, `client.py`, `cli_commands/status.py`, `cli_commands/monitor.py`, `cli_commands/diag.py`, `cli_commands/support.py`, `__init__.py`, `tests/test_live.py`.




## [0.4.7] - 2026-04-05

> **⚠️ Post-Hoc Audit Notice (2026-04-27):** This release was pushed to PyPI by an FHAI agent without an approved implementation plan or `"explicit declaration of break change"` authorization (AP-1 violation, ticket `FHAI-ROGUE-SC-SWITCH-STATE`). The implementation was reviewed post-hoc and accepted as functionally correct. v0.4.7 is retained on PyPI. CI guardrails (`CI-TAG-BRANCH-GUARD`, `CI-VERSION-CONSISTENCY`) have been queued to prevent recurrence.

### Added
- **`set_smart_switch_state(circuit, state)`** — New method on `DevicesMixin` to configure a Smart Circuit's operating mode. Accepts `circuit` (1, 2, or 3) and `state` as `bool` (`True`/`False`), `str` (`"ON"`, `"OFF"`, `"SCHEDULE"`), or `int` (`0`, `1`, `2`). Builds MQTT cmdType 310 payload (`{f"Sw{N}Mode": val}`) consistent with existing Smart Circuit methods. `FHAI-ROGUE-SC-SWITCH-STATE`
- **Client-configurable per-method TTL cache (`FEAT-TTL-CACHE`)** — New `cache.py` module providing a decorator-based TTL cache applied per API method. Configurable per-client instance. Reduces redundant API calls on fast poll cycles.
- **WiFi and mobile signal in connectivity overview** — `get_stats()` and `discover` now surface structured connectivity payload including WiFi SSID/RSSI and 4G signal strength.
- **Token refresh timestamp tracking** — `ClientMetrics` now records `last_token_refresh` timestamp, enabling downstream pollers (e.g. FHAI gateway service) to observe authentication renewal events without reimplementing session logic.

### Fixed
- **`get_stats()` relay source normalisation** — Evicted `get_power_info()` (cmdType 211) from the `get_stats()` hot path for relay data. Relay source consolidated to `main_sw[]` from composite info to prevent double-transport overhead and eliminate the intermittent `None` relay state seen on fast poll cycles.
- **`get_stats()` relay fallback** — Added `main_sw` fallback for relay state when `include_electrical=False` (power_info skipped). Extended relays now remain populated on both slow and fast cadence.
- **`diag` 4G backup link logic** — Fixed an over-aggressive filter that dropped the 4G interface from backup links when signal was partially present. Now only drops 4G on confirmed zero signal (all RSSI fields zero).
- **`diag` extended relay parsing** — Relay state now parsed directly from `stats.current` in the diagnostic check, eliminating a stale reference to the powerInfo sub-path.
- **Relay mapping order** — Corrected index order to align with `[Solar, Gen, Grid]` hardware mapping after live verification.
- **`fix(telemetry)` GeoIP suppression** — Hardcoded anonymous `$ip: "127.0.0.1"` in PostHog payloads to block GeoIP sniffing.

### Documentation
- **API polling anti-patterns** — `docs/API_COOKBOOK.md` new section on over-polling and relay data sourcing.
- **Connectivity API** — Documented structured connectivity payload fields and cross-referenced legacy relay aliases.
- **Token refresh tracker recipe** — Code recipe added to `API_COOKBOOK.md` for downstream polling observability.
- **Session persistence** — Documented infinite session auto-renewal vs official app behaviour.
- **Accessory latency bounds** — Formalised library vs integrator roles regarding accessory detection timing.

## [0.4.6] - 2026-03-31

### Fixed
- **Facade Envelope Unwrap Defect** — Fixed a `KeyError: 0` in `FranklinWHCloud.select_gateway()`. The facade's internal `get_home_gateway_list()` auto-discovery proxy was failing to unwrap the `dict` API envelope before attempting to extract the `["result"]` gateway array list.

## [0.4.5] - 2026-03-31

### Added
- **Urgent Testing Policy (AP-13)** — Adopted the AP-13 `live_test_protocol.md` policy. The strict ban on Negative Authentication Testing against live APIs now natively permits failure traces *only if* strictly routed through explicitly declared `DUMMY_EMAIL` payloads to preserve real user connectivity while allowing rigorous 401/403 header integration tests.

### Fixed
- **Facade Auto-Discovery Defect** — Fixed a fatal `ValueError` in `FranklinWHCloud.select_gateway()` where the wrapper hallucinated that the login `info` payload natively bundled a `gatewayList`. The facade now cleanly instantiates a temporary API proxy to explicitly call `get_home_gateway_list()` to establish its binding. Associated test mocked fixtures were also scrubbed of hallucinated gateway lists to restore parity with reality.

## [0.4.4] - 2026-03-30

### Added
- **AI Onboarding Workflow** — Created `onboard.md` slash-command to establish a formal Zero-Trust initialization sequence for all AI Agents, enforcing the reading of policies and inflight defects before code execution.
- **Incident Reporting** — Authored `INCIDENT_001_AUTH_BREAKAGE.md` systematically documenting the downstream fragmentation caused by undocumented AI refactoring, and enforcing the `"explicit declaration of break change"` authorization policy in `CONTRIBUTING.md` and `AGENT.md`.
- **Legacy Authentication Facade** — Introduced `FranklinWHCloud(email, password)` wrapper backwards-compatibility layer orchestrating `TokenFetcher` and `Client` bindings natively, preventing the need to rewrite basic automation scripts.
- **Dual Architecture Documentation** — Formalised `README.md` and `docs/getting-started.md` structurally designating the Legacy Facade as the "preferred" quick-start method, while reserving the decoupled Token architecture for Future-Proof OAuth integrations.

## [0.4.3] - 2026-03-28

### Added
- **Telemetry Opt-In Engine** — Formalized tracking privacy policy in `TELEMETRY.md` and injected robust Scarf Edge PoP integration in `README.md`. Shipped an optional asynchronous HTTP PostHog dispatcher in `telemetry.py` running gracefully on a background daemon to capture zero-friction client executions.
- **Strict Headers Customization** — Officially documented HTTP identity injection rules inside `API_COOKBOOK.md` to safely permit Home Assistant API integrations.
- **Unified Accessory Translations** — Refactored deeply-nested proprietary hardware binary schemas natively into english output maps. Arrays mapping directly resolved in `discover -v`: Generator (`genStat`), V2L (`v2lRunState`), Power Control Systems (`pe_stat`), BMS (`bms_work`), Smart Circuits (`Sw1Mode`), and Remote Sensors (`doStatus` / `di`).
- **API Mapping Documentation** — Generated `API_ENDPOINTS_MAPPING.md` via AST to fully document mapping of library methods to Cloud Endpoints. Added to MkDocs Wiki explicitly.
- **Hardware Diagnostics** — Added `get_power_cap_config_list` (nameplate capacity/models) and `get_device_run_log_list` (alarm/error logs) natively to the codebase pipeline.
- **CLI TOU Filtering** — `franklinwh-cli tou --current` strictly filters output table string representations to actively display only the currently active season blocks.
- **Hardware Detection** — `franklinwh-cli accessories` dynamically queries `peHwVersion` per-serial from the cloud hardware dictionary to correctly print precise aPower model names (e.g. 'aPower X') implicitly.
- **`FEAT-SUPPORT-PAYLOAD`** — Unified the `franklinwh-cli support --json` payload exporter to natively append the raw integer strings for `v2lRunState`, `genStat`, and Smart Circuit parameters (`SwMerge`, `CarSwConsSupEnable`, `Sw1Name`), along with a full mapping of `hardware_registry_dump` capturing auxiliary devices like `aHub`.
- **Payload Architecture Documentation** — Authored `docs/DISCOVER_VS_SUPPORT.md` mapping out the rigid use-case boundaries between human-readable bindings (`discover`) versus raw firmware troubleshooting dumps (`support`), preventing UI integration anti-patterns.

### Fixed
- **`DEF-CLI-TOU-SCOPE`** — Patched execution crash preventing the run of `tou --current` by successfully passing the unpacked `show_current` parameter downstream into the `tou.py` scope mapping.
- **`DEF-TEST-FIXTURE`** — Fixed `test_live_mode.py` violently crashing PyTest by defining the missing `live_credentials` fixture in `conftest.py`. Unauthenticated suites correctly SKIP the integration testing suite safely now.
- **`DEF-CLI-TOU-PRICE`** — `franklinwh-cli tou --price` now renders the active pricing tier by default, explicit $0.00 for empty rates, and supports `--all` flag.
- **`DEF-STATS-DOUBLE-SLASH`** — fixed double-slash URL 404 error when calling `get_power_details` and `get_power_by_day`

## [0.4.2] — 2026-03-27

### Added
- **`TEST-BACKWARD-COMPAT`** — Formalized and restored the original `richo/franklinwh` Python type mappings inside API setters. Methods like `set_mode` and `set_tou_schedule` now universally accept un-typed semantic string aliases (e.g. `'time_of_use'`) and raw integer casts, preventing downstream 400 errors across existing Integrations. See `docs/BACKWARD_COMPATIBILITY.md` for the executive impact analysis.

### Fixed
- **`DEF-SET-MODE-NULLID`** — Intercepted a secondary Java `@NotNull` crash where an un-customized aGate natively returns `touId: null`. The query string parser now explicitly injects a default `0` (`currendId=0`) rather than completely dropping the parameter key to satisfy upstream Spring Boot validators.

## [0.4.1] — 2026-03-27

### Added
- **`TEST-TRACEABILITY`** — Created `tests/test_live_mode.py` and `tests/test_cli_mode.py` pushing the `mode` subsystem branch coverage above 96%, strictly enforced by `run_and_record.sh` local gates prior to upstream deployment. Results permanently archived in `tests/results/`.

### Fixed
- **`DEF-SET-MODE-NULL`** — Fixed critical `400 Bad Request` server-side HTTP rejection caused by Python injecting literal string `"None"` values into the `/hes-gateway/terminal/tou/updateTouModeV2` query string (e.g. `stromEn=None`). Optional backend parameters are now gracefully stripped before dispatch.
- **`DEF-CLI-MODE-STRING`** — Fixed `franklinwh-cli mode --set` crashing with an `TypeError` when dictionary integer keys (`1`, `2`, `3`) were passed into a native string list `.join()`.
- **`FEAT-HOTFIX-401`** — Downstream `AssertionError` collision natively trapped: HTTP API wrappers `_post` and `_get` now accurately intercept unresolvable `{ "code": 401 }` and `{ "code": 10009 }` authentication limits out of `instrumented_retry()`. Instead of crashing downstream loops, the core dynamically raises a trappable `TokenExpiredException`.

## [0.4.0] — 2026-03-26

### Added
- **Published to PyPI** — `pip install franklinwh-cloud` ([pypi.org/project/franklinwh-cloud](https://pypi.org/project/franklinwh-cloud))
- **Automated publish pipeline** — GitHub Actions Trusted Publisher (OIDC) workflow triggers on version tags
- **GitHub issue templates** — structured bug report and feature request forms with FranklinWH-specific fields (region, aGate model, component, redacted log sections)
- **Troubleshooting Guide** (`docs/TROUBLESHOOTING.md`) — 7 sections: login/auth, network connectivity, device config, inaccurate metrics, CLI inspection, collecting diagnostics, masking vs redacting PII
- **About & Disclaimer** — added to `docs/index.md` and `README.md` explaining unofficial nature, intended API users, educational-only purpose, and AS-IS no-fitness-warranty
- **`calculate_expected_earnings`** registered in raw CLI (`franklinwh-cli raw calculate_expected_earnings`)
- **`FEAT-AUTH-CLI-OPTION`** — `franklinwh-cli --installer` flag sets `LOGIN_TYPE_INSTALLER` for certified installer accounts; default remains homeowner (`LOGIN_TYPE_USER`)
- **`FEAT-REGION-QUIRKS`** — `device_catalog.json` v1.1.0: `region_quirks` (AU/US grid standard, V2L, NEM, max export, known API null fields) + `accessory_quirks` (aHub, aPBox, MAC-1, Split-CT, Generator, Smart Circuits: API exposes vs opaque, detection, known firmware). `franklinwh-cli discover -v` now shows ⚠ API opaque hints per accessory. `docs/REGION_QUIRKS.md` living document added.
- **`FEAT-TOU-MULTISEASON`** — `set_tou_schedule_multi(strategy_list)` — accepts per-season/per-day-type schedules matching the HAR fixture format, validates all 12 months covered. CLI: `franklinwh-cli tou --multi-season seasons.json` (accepts `{strategyList: [...]}` or bare array).
- **`FEAT-TOU-CURRENT-PRICE`** — `get_current_tou_price()` — matches current month → season, weekday/weekend → day type, HH:MM → active block; returns `buy_rate`, `sell_rate`. Supports `option=1` for isolated dictionary output. CLI: `franklinwh-cli tou --price` w/ `--active-only` JSON flag.
- **`FEAT-CLIENT-TIMEOUT`** — Catch global `httpx.TimeoutException` instances and cast as predictable `FranklinWHTimeoutError` to elegantly prevent CLI stack-trace vomit during poor connectivity events / outage failovers.
- **`FEAT-AUTH-ABSTRACT`** — Auth strategy pattern extracting rigidly coupled TokenFetcher loops into polymorphic `BaseAuth`, `PasswordAuth`, and `TokenAuth` (raw JWT injection) schemas. (Retains `TokenFetcher` alias for downstream backwards compatibility).
- **`FEAT-SMART-CIRCUITS`** — Deep Hardware Integration bridging physical `SwTimeEn` arrays (V2 firmwares) against string explicit minute mappings (V1 firmwares) natively inside the `SmartCircuitDetail` Python dataclass. Includes `set_smart_circuit_load_limit` API setter, gracefully intercepting blank properties without polluting standard `franklinwh-cli sc` execution loops.
- **Environment Bootstrapping** — Added `docs/HOWTO_PYTHON.md` exhaustively documenting `deadsnakes`, OSX `Homebrew` strategies, and OS-agnostic Pip environments matching `franklinwh-modbus` architectures.

### Fixed
- **`tWaveTypeId` → `waveType`** in API Cookbook — corrected 3 instances to match the actual field name used by `set_tou_schedule`
- **`DEF-SITE-DETAIL`** — `get_site_detail()` passed `siteId=''` because `fetcher.info` does not contain `siteId`; now resolves via `get_home_gateway_list()` matched on gateway serial number

## [0.3.0] — 2026-03-23

### Added
- **Enhanced `franklinwh-cli discover` with 3 verbosity tiers** `FEAT-CLI-DISCOVER-VERBOSE`
  - `discover` (Tier 1): site identity, aGate model/firmware, battery summary, 20 feature flags (✅/❌), operating state, diagnostics (~6 API calls)
  - `discover -v` (Tier 2): + per-aPower firmware (FPGA/DCDC/INV/BMS/bootloader/thermal), SC config (version/count/names/V2L), warranty (expiry/throughput/installer), grid profile, programmes, relays (~12 calls)
  - `discover -vv` (Tier 3): + full aGate firmware (IBG/SL/AWS/App/Meter), NEM type, PTO date, site detail (~20 calls)
  - `discover --json`: full JSON output for scripting and diffing (always Tier 3)
- **Two-layer architecture**: `client.discover(tier=N) → DeviceSnapshot` — Python API + CLI renderer `FEAT-CLI-DISCOVER-VERBOSE`
- **`DeviceSnapshot` dataclass** with 10 categories: site, agate, batteries, flags, accessories, grid, warranty, electrical, programmes `FEAT-CLI-DISCOVER-VERBOSE`
- **`const/device_catalog.json`** — Hybrid A+B JSON hardware catalog with model registry, compatibility matrix, V2L rules, programme definitions `FEAT-CLI-DISCOVER-VERBOSE`
- **V2L eligibility logic**: V1 SC + Gen = eligible; V2 SC = built-in; AU = no V2L `FEAT-CLI-DISCOVER-VERBOSE`
- **55 new API fields surfaced** from 13 static APIs (see `docs/API_FIELD_REGISTRY.md`) `FEAT-CLI-DISCOVER-VERBOSE`
- `docs/DISCOVER_IMPLEMENTATION_PLAN.md` — implementation plan
- `docs/DEVICE_CATALOG_DESIGN.md` — Hybrid A+B design decision
- `docs/API_FIELD_REGISTRY.md` — complete field registry (120 fields, 13 APIs)
- `franklinwh-cli mode` — now shows reserve SoC for active mode and SoC summary for all modes
- `franklinwh-cli status` — reserve SoC displayed in Operating Mode section
- `get_all_mode_soc()` — new API method returning reserve SoC, min/max, and active flag for all modes
- `get_mode()` — now includes `soc`, `minSoc`, `maxSoc` in return dict
- `MODBUS_TIME_OF_USE`, `MODBUS_SELF_CONSUMPTION`, `MODBUS_EMERGENCY_BACKUP` — Modbus TCP work mode constants (oldIndex mapping) `FEAT-CONST-MODBUS-MODES`
- `modbusWorkMode` enum and `CLOUD_TO_MODBUS_MODE`/`MODBUS_TO_CLOUD_MODE` bidirectional conversion dicts `FEAT-CONST-MODBUS-MODES`
- `franklinwh-cli bms` — Battery Management System inspection (cell voltages, temperatures, SoC/SoH)
- `franklinwh-cli diag` — System diagnostics report
- `franklinwh-cli tou` — Full dispatch schedule with seasons, day types, pricing tiers
- `franklinwh-cli tou --set` — Set TOU dispatch: single window, full-day, or custom JSON file
- `franklinwh-cli tou --next` — Show current/next dispatch with remaining time (HH:MM:SS)
- `franklinwh-cli metrics` — now does a probe call so it shows real data including CloudFront edge
- `docs/TOU_SCHEDULE_GUIDE.md` — TOU API reference with mermaid diagrams and code examples
- GitHub Issues for public issue tracking (#1–#6)
- AP-12 Change Management Policy and enhanced Release Policy with traceability rules
- `LOGIN_TYPE_USER` (0) and `LOGIN_TYPE_INSTALLER` (1) constants for `appUserOrInstallerLogin` endpoint `FEAT-AUTH-INSTALLER`
- `login_type` parameter on `TokenFetcher`, `login()`, and `_login()` — supports both homeowner and installer accounts `FEAT-AUTH-INSTALLER`
- `franklinwh-cli support` — point-in-time system snapshot for troubleshooting with save, redact, analyze, compare, and scoped diff `FEAT-SUPPORT-SNAPSHOT`
- `franklinwh-cli support --analyze` — connectivity and WiFi health analysis engine detecting DHCP failures, 4G fallback, disabled interfaces `FEAT-SUPPORT-ANALYZE`
- `franklinwh-cli support --compare FILE --scope` — diff previous snapshot (scopes: all, network, software, power) `FEAT-SUPPORT-COMPARE`
- `get_apower_info` added to `franklinwh-cli raw` method list `FEAT-RAW-APOWER`
- **20 new API endpoints from HAR capture** — tariff management, billing/savings, device/site `FEAT-HAR-ENDPOINTS`
  - TOU: `get_utility_companies`, `get_tariff_list`, `get_tariff_detail`, `get_tou_detail_by_id`, `get_custom_dispatch_list`, `get_bonus_info`, `get_vpp_tip`, `get_recommend_dispatch_list`, `calculate_expected_earnings`, `apply_tariff_template`
  - Billing: `get_electric_data`, `get_charge_history`, fixed `get_benefit_info` URL and params
  - Device: `get_site_detail`, `get_device_detail`, `get_device_overall_info`, `get_personal_info`
- `franklinwh-cli raw` — stdin JSON pipe for methods needing structured payloads `FEAT-RAW-STDIN`
- **MkDocs Material docs site** — auto-deployed to GitHub Pages on push `FEAT-DOCS-SITE`
- `docs/SCHEDULING.md` — platform-specific scheduling HOWTO (launchd, cron, systemd, Docker)
- `docs/LOGGING.md` — logging strategy (verbosity flags, tracing, rotation, level guidelines)
- `docs/TOU_SCHEDULE_GUIDE.md` — TOU entrance flags prerequisite section
- **System Readiness panel** in `discover` — at-a-glance ✅/⚠ status for aGate, aPower, PCS, TOU, Grid, Solar `FEAT-CLI-DISCOVER-VERBOSE`
- **3-state off-grid detection** — simulated (`get_grid_status` offgridSet), permanent (`offGirdFlag`), detected outage (`offgridreason`) `FEAT-CLI-DISCOVER-VERBOSE`
- **Extended relays** in Tier 2 — Grid 2, Black Start, Solar PV 2, aPBox (from `get_stats` powerInfo) `FEAT-CLI-DISCOVER-VERBOSE`
- **TOU dispatch status** in Tier 2 — `tou_status` and `tou_dispatch_count` for backend health monitoring `FEAT-CLI-DISCOVER-VERBOSE`
- **Region-filtered flags** — MAC-1/MSA, NEM, SGIP, BB, JA12 only shown for US systems `FEAT-CLI-DISCOVER-VERBOSE`
- **Accessory model/SKU** from catalog lookup in accessories section `FEAT-CLI-DISCOVER-VERBOSE`
- **TOU Setup Workflows** — two mermaid diagrams in `docs/TOU_SCHEDULE_GUIDE.md`: template-based (7-step app wizard) and direct dispatch (5-step CLI) `FEAT-TOU-WORKFLOWS`
- **10 TOU tariff management endpoints** added to `API_REFERENCE.md` with HTTP methods and WRITE warnings `FEAT-TOU-WORKFLOWS`
- **Architecture diagrams** — two distinct transport paths: Cloud API (sendMqtt format) and Modbus TCP (`franklinwh_modbus`, SunSpec/Raw, LAN port 502) `FEAT-DOCS`
- **Thank You page** — `docs/thank-you.md` acknowledging Richo's `franklinwh-python` and `homeassistant-franklinwh` with contributor links `FEAT-DOCS`
- **Device Discovery** section in mkdocs nav — implementation plan, catalog design, field registry `FEAT-DOCS`
- **API method count** updated to 70 (from 59) across all documentation `FEAT-DOCS`

### Fixed
- **AU Smart Circuits reported 3 circuits** — now uses catalog hardware truth (AU model 302 = 2 circuits) `DEF-DISCOVER-AU-SC`
- **Relay labels inconsistent** — standardised to Grid Relay 1, Generator Relay, Solar PV Relay 1 `DEF-DISCOVER-RELAYS`
- **AU single-phase aGates showed split-phase L2** — suppressed L2 voltage/current for AU/NZ, labelled L1 as just "Voltage"/"Current" `DEF-DISCOVER-AU-PHASE`
- **MAC-1 detection too late** — now detected in Tier 1 from `get_device_info` `msaInstallStartDetectTime` field `DEF-DISCOVER-MAC1`
- **Login type was wrong** — hardcoded `type: 1` (installer) instead of `type: 0` (user); now defaults to `LOGIN_TYPE_USER` (0) `DEF-AUTH-LOGIN-TYPE`
- **`url_base` inconsistency** — 34 methods used hardcoded `DEFAULT_URL_BASE` instead of configurable `self.url_base`; now all methods respect the `url_base` parameter passed to `Client()` `DEF-CLIENT-URL-BASE`
- `franklinwh-cli mode` — resilient to `get_mode()` API failures; falls back to `get_all_mode_soc()` for SoC summary `DEF-MODE-CRASH`
- `franklinwh-cli mode` — displays proper mode name (`Self-Consumption`) instead of snake_case (`self_consumption`) `DEF-MODE-NAME`
- `suppress_params`/`suppress_gateway` — standardised kwarg spelling across `_get()`, `_post()`, and all callers; `get_unread_count()` and `set_mode()` were silently ignoring the flag due to typo mismatch `DEF-MODE-SUPPRESS`
- `currentAlarmVOList` in `get_mode()` — was stringified then iterated over characters; now operates on the original list `DEF-MODE-ALARMS`
- `get_mode()` refactored — was fragile (3 chained API calls, `res` reuse, scope leaks, set-not-dict error return); now uses separate variables per API call, try/except, optional unread count, proper error dicts `DEF-MODE-GETMODE`
- **All CLI commands display wrong power units** — API returns kW but monitor/status/discover/diag displayed as W (#7)
- Monitor power bar and direction thresholds used watt-scale values (±50) instead of kW-scale (±0.05)
- Monitor CDN line now shows distribution count instead of overwhelming hash list
- Monitor crash when edge tracker `cache_hit_rate` returns string instead of float (#2)
- Status command now warns when runtimeData is empty instead of silently showing zeros
- **Broken logger in `get_stats()`** — missing f-prefix meant offGridFlag/offGridReason variables were never interpolated `DEF-STATS-LOGGER`

### Removed
- Dead methods `_post2()`, `_get2()`, `_post_form()` — zero callers
- `UnknownMethodsClient` class — never imported or used
- Unused `import pprint` in `client.py`
- HA-specific `configuration.yaml` comment and stale inline comments
- Commented-out code lines and dead docstring example block
- 28 consecutive blank lines in `client.py`
- Built-in scheduler (`--schedule`) — removed ~390 lines; see `docs/SCHEDULING.md` for platform-native alternatives

### Changed
- 12 debug-noise `logger.info()` calls → `logger.debug()` in `client.py`, `stats.py`, `storm.py`
- HA-specific import comments → generic descriptions in `client.py`, `__init__.py`
- `--log-file` now uses `RotatingFileHandler` (5MB max, 3 backups) instead of unbounded `FileHandler`
- 7 internal log calls downgraded from `INFO` → `DEBUG` in `power.py` and `account.py`

---

## [0.2.0] - 2026-03-17

### Added
- Independent repository — migrated from `franklinwh-python` fork
- CloudFront edge PoP tracking with cache hit rate and transition detection
- `franklinwh-cli monitor` — real-time battery dashboard (full, compact, JSON modes)
- `franklinwh-cli metrics` — API call stats, response times, edge tracker data
- `franklinwh-cli discover` — device discovery with SIM/connectivity info
- `franklinwh-cli status` — power flow, battery, grid, and mode info
- `franklinwh-cli mode` — get/set operating mode
- `franklinwh-cli raw` — raw API method calls for debugging
- `ClientMetrics` — API call counting, response time tracking, error rate monitoring
- 7-module mixin architecture (`modes`, `tou`, `power`, `stats`, `devices`, `account`, `storm`)
- 60+ API methods covering TOU scheduling, power control, PCS settings, smart circuits, storm hedge
- `cli_output.py` — shared terminal rendering with colour, alignment, and JSON output
- Test infrastructure with 106+ tests
- Public repo with MIT license, CONTRIBUTING.md, issue templates

### Changed
- Repository name: `franklinwh-python` → `franklinwh-cloud`
- Removed `franklinwh/` directory (original upstream code)
- Removed `upstream` git remote

---

## [0.1.0] - 2026-02-01

### Added
- Initial fork from [richo/franklinwh-python](https://github.com/richo/franklinwh-python)
- Session authentication with cookie persistence
- TOU schedule management (`set_tou_schedule`, `get_tou_info`)
- Power control basics (`set_mode`, `get_mode`)
- Basic `asyncio`/`httpx` HTTP transport

[Unreleased]: https://github.com/david2069/franklinwh-cloud/compare/v0.4.9...HEAD
[0.4.9]: https://github.com/david2069/franklinwh-cloud/compare/v0.4.8...v0.4.9
[0.4.8]: https://github.com/david2069/franklinwh-cloud/compare/v0.4.7...v0.4.8
[0.4.7]: https://github.com/david2069/franklinwh-cloud/compare/v0.4.6...v0.4.7
[0.4.6]: https://github.com/david2069/franklinwh-cloud/compare/v0.4.5...v0.4.6
[0.4.5]: https://github.com/david2069/franklinwh-cloud/compare/v0.4.4...v0.4.5
[0.4.4]: https://github.com/david2069/franklinwh-cloud/compare/v0.4.3...v0.4.4
[0.4.3]: https://github.com/david2069/franklinwh-cloud/compare/v0.4.0...v0.4.3
[0.4.0]: https://github.com/david2069/franklinwh-cloud/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/david2069/franklinwh-cloud/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/david2069/franklinwh-cloud/releases/tag/v0.2.0
[0.1.0]: https://github.com/david2069/franklinwh-cloud/releases/tag/v0.1.0

