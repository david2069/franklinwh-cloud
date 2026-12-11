# Review 2026-12-11 — reproduction scripts (areas 2–4)

The scripts that reproduced the 27 findings logged under "Review 2026-12-11" in
`defect_list.md`. They are **not tests**: pytest doesn't collect them (no
`test_` prefix), and they print results instead of asserting. When a defect is
fixed, its repro becomes a real regression test in `tests/`.

All are offline (AP-13): mocked clients, `httpx.MockTransport`/`respx`, or reads of
the local `hars/` folder (not in git). Fake serials, tokens and emails only. The
`har*` scripts print key names and counts, never values.

Run from the repo root with the project venv:

```zsh
venv/bin/python tests/review_repros/2026-12-11/area2/m1.py
venv/bin/python tests/review_repros/2026-12-11/area4/harkeys.py hars
venv/bin/python tests/review_repros/2026-12-11/area4/logleak.py 2
venv/bin/python tests/review_repros/2026-12-11/area4/exitcodes.py 1
```

| Script | Shows | Defects |
|---|---|---|
| `area2/m1.py` | `set_tou_schedule`: failed read → full overwrite (A, A2); rates from the wrong season (B); overlapping blocks accepted (C); gap-fill names (D); unvalidated day schedules and rates (E–I) | DEF-TOU-FAILED-READ-OVERWRITES, DEF-TOU-RATES-FROM-FIRST-SEASON, DEF-TOU-BLOCK-VALIDATION, DEF-TOU-BLOCK-NAME-TABLE, DEF-TOU-DISPATCH-TUNING-KEPT, DEF-WRITE-INPUT-UNVALIDATED |
| `area2/m2.py` | `reset_tou_mode` ok on refusal (1); `set_mode`/`update_soc` input (2–4); smart-circuit setters (5); `set_generator_mode` (6); `switch_to_wifi` outcome and blank password (7) | DEF-RESET-TOU-OK-ON-REFUSAL, DEF-WRITE-INPUT-UNVALIDATED, DEF-SC-SETTER-VALIDATION, DEF-WIFI-SWITCH-UNKNOWN-ONLY-TIMEOUT, DEF-WIFI-SWITCH-BLANK-PW |
| `area2/h1.py`, `area2/h2.py` | What the app sends in TOU saves (template fields as JSON null; where the string `"null"` appears) | DEF-TOU-NULL-STRING |
| `area3/t_stats.py` | `get_stats()` with `valid:false`, grid-check failure, smart-circuit read failure, stale cache, aliased last-known reading, shape changes | DEF-STATS-INVALID-READING-AS-ZEROS, DEF-STATS-GRID-CHECK-FAIL-IS-OUTAGE, DEF-STATS-SC-READ-FAILS-POLL, DEF-STATS-STALE-CACHE-UNMARKED, DEF-STATS-LAST-KNOWN-ALIASED, DEF-STATS-SHAPE-CHANGES |
| `area3/t_hb.py` | Heartbeat counting (H1, H2); cache growth (C1–C3); rate limiter (R1) | DEF-HEARTBEAT-NON-GATEWAY-FAILURES, DEF-STALE-CACHE-UNBOUNDED (fixed in 0.7.2, #96) |
| `area3/harscan.py`, `area3/harscan2.py` | `getDeviceCompositeInfo` counts in the HARs: `valid:false` with `runtimeData:null` (98 of 20,594) | DEF-STATS-INVALID-READING-AS-ZEROS |
| `area4/exitcodes.py N` | CLI exit code for case N (failed/timed-out writes) | DEF-CLI-WRITE-FAIL-EXIT-0, DEF-CLI-TIMEOUT-PRINTS-SERIAL |
| `area4/logleak.py V` | What reaches the log at verbosity V (0–3) | DEF-LOG-LOGIN-INFO-DEBUG, DEF-VERBOSE-THIRD-PARTY-LOGS |
| `area4/trace_hpack.py` | `--trace` enables the wrong logger names; `-vvv` turns on h2/hpack DEBUG | DEF-TRACE-WRONG-LOGGER, DEF-VERBOSE-THIRD-PARTY-LOGS |
| `area4/mqtt_exc.py` | `sendMqtt` errors carry no `cmdType` | DEF-MQTT-ERR-NO-CMDTYPE, DEF-TRACEABILITY-MINOR |
| `area4/harkeys.py DIR` | Key names in the HARs that `_redact_secrets` leaves unmasked | DEF-REDACTION-KEY-GAPS |

The area 1 scripts (the 10 findings fixed in 0.7.1) weren't kept; each of those
fixes has its own test in `tests/`.

The original copies used absolute paths. They now find the repo from their own
location (`REPO`); otherwise unchanged. Checked 2026-12-11: all 13 run against main
at 0.7.2.
