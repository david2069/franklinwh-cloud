# Implementation Plan: `set_mode()` sends the parameters the app sends

> Ledger entry for `DEF-SET-MODE-APP-PARAMS`. It changes the `set_mode()`
> request and CLI behaviour, so it needs owner sign-off before code.
> Found by the 2026-12-05 app-vs-library request audit.
>
> **Status (2026-12-05):** approved by the owner with both proposed
> decisions (default flag 1; CLI flag by duration). Implemented on
> `fix/set-mode-app-params`. Not yet run live.

## Evidence

All counts are unique `updateTouModeV2` requests in `hars/` (de-duplicated
on start time; several HARs are merges of others).

**Modes 1, 2 and 7.** The app sends `gatewayId, currendId, soc, oldIndex,
workMode, stromEn, electricityType` and never `backupForeverFlag`.
OBSERVED: 52 unique samples, 14 files, app 2.2–2.26.1. `oldIndex` is 3, 2
and 3 for modes 1, 2 and 7; the library already sends the same.

**Mode 3 (Emergency Backup).** 13 unique samples, app 2.4.1–2.11 (Dart),
2025-08-04 to 2026-01-19:

| `backupForeverFlag` | `nextWorkMode` | `durationMinute` | Result | Samples |
|---|---|---|---|---|
| 0 | 2 | 20 | **400** "Backup timing requires a minimum of 30 minutes." | 1 |
| 0 | 2 | 30, 45, 60 | 200 | 5 |
| 1 | 2 | none | 200 | 2 |
| 2 | 2 | 1440, 4320 | 200 | 3 |
| none | none | none (sent `soc` + `stromEn` instead) | 200 | 2 |

- 11 of 13 send the flag and `nextWorkMode`, and no `soc` or `stromEn`. All
  succeeded except the 20-minute one, which the server refused. So the
  server accepts mode 3 **without** `soc` and `stromEn` (CONFIRMED, 10
  samples). That contradicts the code comment at `modes.py:286`, which says
  Spring Boot rejects requests without them.
- The 2 older-shape samples (2025-08-05/06) show the server also accepts
  `soc` + `stromEn` and no flag.
- `nextWorkMode` was 2 in every sample, so 1 (TOU) is unobserved.
- **Flag meanings, INFERRED from the table:** 1 = until changed; 0 = timed,
  used for 30–60 minutes; 2 = timed, used for whole days (1440, 4320). No
  sample shows flag 2 with under a day or flag 0 with a day or more, so
  whether the server cares is unknown.

## What the library sends today

| Mode | Differences from the app |
|---|---|
| 1, 2, 7 | Adds `backupForeverFlag`, copied from the mode list's current value (`modes.py:234`, `:272`) |
| 3 | Adds `stromEn` (`modes.py:291`, costs a `get_storm_settings()` call) and `soc=20` (`modes.py:298` guard) |
| 3 | Sends `nextWorkMode` only when the flag is the **int** 2 (`modes.py:277`). The app sent it with every flag. If the caller passes no flag, the flag comes from the mode list as a **string**, so `nextWorkMode` is never sent |
| 3 | Duration range check never runs: it compares the flag, already converted to int, with the string `"2"` (`modes.py:146`). Today the server's 400 is the only check |
| 3 | Flag 0: int `0` passes unvalidated (falsy) and is sent; string `"0"` is rejected. The docstring and `const/modes.py` describe only 1 and 2, and disagree on the maximum (4320 vs 1440) |
| CLI | `mode --set backup --duration N` always sends flag 2, for any N; `--duration 0` sends flag 1 |

The audit row said `set_mode` rejects flag 0. That is true only for the
string `"0"`; the int is sent.

## Change

1. **Modes 1, 2, 7: stop sending `backupForeverFlag`.** Matches 52/52 app
   samples. Nothing else in the request changes.
2. **Mode 3: send what 11/13 app samples send:** `gatewayId, currendId,
   electricityType, oldIndex=1, workMode=3, backupForeverFlag,
   nextWorkMode`, plus `durationMinute` for a timed flag. No `soc`, no
   `stromEn`, so no `get_storm_settings()` call for mode 3.
3. **`nextWorkMode` always sent for mode 3.** The caller's value if given
   (1 or 2), else 2 (Self-Consumption, today's default and the only value
   seen).
4. **Flags 0, 1 and 2 all accepted** (int or string). Flag 0 or 2 requires
   `reqdurationMinutes`; flag 1 forbids it. Duration must be 30–4320
   (the server's minimum is CONFIRMED by its 400 message; the 4320 maximum
   is the app's largest sample, so ASSUMED as the ceiling). Out of range
   raises `InvalidOperatingModeOption` before any request. This also fixes
   the dead range check.
5. **Default flag when the caller gives none:** 1 (until changed). Today
   it copies whatever the mode list holds, which describes the *last*
   backup, not this one.
6. **CLI `--duration N`:** flag 0 when N < 1440, flag 2 when N ≥ 1440,
   matching which flag the app used for each range. `--duration 0` keeps
   meaning "until changed" (flag 1).
7. Docstring and `const/modes.py` comment updated to the table above, with
   evidence tiers.

## Not in scope

- `lang=en_US` in the query and parameter order (logged separately as
  `DEF-EXTRA-QUERY-PARAMS`; order is cosmetic).
- Modes 1/2/7 `soc` and `stromEn` handling, which already match the app.
- The composite-info and mode-list reads before the switch.

## Tests (offline, `_post` mocked)

- Exact query per mode, compared with the app's key set: mode 1, 2, 7 have
  no `backupForeverFlag`; mode 3 has no `soc` or `stromEn`, and
  `get_storm_settings` isn't called.
- Mode 3 with each flag: 0 + 30 → `nextWorkMode=2&durationMinute=30`;
  1 → no `durationMinute`; 2 + 1440 → `durationMinute=1440`.
- `reqnextWorkMode=1` is sent as 1.
- Duration 20, 4321, missing for flag 0/2, or given with flag 1 → raises,
  nothing posted.
- No flag given → flag 1, whatever the mode list holds.
- CLI: `--duration 45` → flag 0; `--duration 1440` → flag 2; `--duration 0`
  → flag 1.

## Live check (owner-run, changes the aGate)

1. `mode --set backup --duration 30`, then `mode` shows Emergency Backup.
2. `mode --set backup --duration 1440`, then `mode`.
3. `mode --set backup` (until changed), then `mode`.
4. `mode --set self`, then `mode --set tou`. Check both read back.
5. If enrolled: `mode --set sed`, then back.

## Decisions for the owner

- **Default flag when none is given:** 1 (until changed), as proposed, or keep
  copying the mode list's value?
- **CLI flag choice by duration (step 6):** keep, or always send flag 0 for a
  timed backup? The app's backup screen would settle what 0 and 2 mean:
  which options does it offer?

## Would change the plan

- A capture of flag 2 with under a day, or flag 0 with a day or more.
- Any 400 for mode 3 without `soc`/`stromEn` (none in 10 samples).
