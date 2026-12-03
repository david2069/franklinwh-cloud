# Implementation Plan: `set_mode()` — Smart Energy Dispatch (workMode 7)

> Ledger entry for `FEAT-SET-MODE-7`. API-affecting (`set_mode`): needs owner sign-off before commit.

## Goal

Let `set_mode()` switch an enrolled aGate into Smart Energy Dispatch (the app's
"Energy Optimiser"), the way the app does it. Today `set_mode()` accepts only
workModes 1–3 and raises `InvalidOperatingMode` for 7.

## Evidence

One capture of the official app, 2.26.1, AU gateway, 2026-12-03 (`hars/HTTPToolkit_2026-12-03_17-47_energy.har`):

| Time | Request | Note |
|---|---|---|
| 17:23:32 | `POST tou/notify/ai/cache` `{"gatewayId": …}` | 200. An earlier call at 17:18:19 returned a CloudFront 504 after about 30 s |
| 17:23:47 | `POST tou/updateTouModeV2?gatewayId=…&currendId=<mode7_id>&soc=20&oldIndex=3&workMode=7&stromEn=0&electricityType=1` | 200, `{"tariffSettingFlag": true}`. `aiDispatchEffectiveTime` is 17:23:48 |
| 17:25:24 | `POST tou/updateSocV2?…&workMode=7&electricityType=1&soc=13` | Sets the reserve for mode 7 only |

CONFIRMED from the same capture (4 distinct `getGatewayTouListV2` responses): the
mode list carries a `workMode: 7` entry on this enrolled gateway, with `id` =
`<mode7_id>` (the `currendId` sent above), `oldIndex: 3`, `electricityType: null`,
`editSocFlag: true`, and four entries not seen on modes 1–3: `sdCanEnable: true`,
`sdDisableReason: null`, `sdLearningDay: null`, `sdActiveTimeUtc`.

So the existing `set_mode()` flow builds the app's request unchanged. It looks
the mode up in that list, takes `id`, `oldIndex` and `soc` from the entry, and
falls back to `electricityType=1` when the entry has `null`. Only the input
validation blocks it.

ASSUMED, with what would settle each:

- `sdCanEnable: false` means the backend refuses mode 7, and `sdDisableReason`
  says why. Only `true` has been seen. Settled by a capture from a gateway that
  can't enable it.
- A gateway that hasn't accepted the invitation has no `workMode: 7` entry.
  Settled by a capture from a non-enrolled gateway.
- The `notify/ai/cache` call before the switch is needed. The app makes it, but
  whether the switch fails without it is unknown.

## Changes

1. **`const/modes.py`**: add `SMART_ENERGY_DISPATCH = 7` and
   `MODE_SMART_ENERGY_DISPATCH = "smart_energy_dispatch"`, exported from
   `const/__init__.py`. **`MODE_MAP` is deliberately not changed.** The CLI and
   downstream integrations iterate it to list available modes, and mode 7
   exists only on enrolled gateways. `OPERATING_MODES` is not changed either:
   the name is regional ("Energy Optimiser" in the AU app), and the gateway's
   own mode list already supplies it.
2. **`mixins/modes.py` `set_mode()`**:
   - Accept `7`, `"smart_energy_dispatch"`, `"smart_dispatch"`, `"sed"`,
     `"energy_optimiser"`, `"energy_optimizer"`.
   - Fix the debug line that indexes `MODE_MAP[requestedOperatingMode]`. It
     would raise `KeyError` for 7. Use `.get()`.
   - If the mode-7 entry has `sdCanEnable` explicitly `False`, raise
     `InvalidOperatingModeOption` naming `sdDisableReason`. A missing key does
     not block.
   - A gateway without a mode-7 entry already raises
     `InvalidOperatingModeOption("… was NOT found in result list")`. Keep that,
     and add a hint that the mode needs the in-app invitation.
   - Before the switch, call `notify_ai_cache()` as the app does. It's best
     effort: a failure is logged at WARNING and the switch proceeds.
   - Name the mode in log lines from the list entry's `name`.
   - Docstring: document mode 7 and its preconditions (invitation accepted;
     tariff rates for every period, per the owner's report, ASSUMED).
3. **`cli_commands/mode.py`**: `mode --set` accepts `7`, `sed` and
   `smart_energy_dispatch`; update the "Available modes" hint. No argument is
   added, removed or renamed. **`cli.py`**: `--set` help text lists mode 7.
4. **Unchanged:** Emergency Backup's `reqnextWorkMode` stays limited to 1–2.
   Whether 7 is a valid resume mode isn't in any capture.

## Not in scope

- `get_stats()` naming mode 7 (`DEF-STATS-MODE-7-UNNAMED`).
- The reserve-only write (`updateSocV2` for mode 7) through `update_soc()`.
- Read-back after the switch. `set_mode()` returns the ack, as it does for every
  mode. AP-14 *An ack is not a confirmation* applies: callers should confirm
  with `get_mode()`.

## Tests (offline)

`tests/test_set_mode_smart_energy_dispatch.py`, with a mocked client whose mode
list includes a `workMode: 7` entry shaped like the capture:

- Every alias reaches `updateTouModeV2` with `workMode=7`, the entry's
  `currendId`, `oldIndex=3`, `electricityType=1` and the entry's `soc`.
- `requestedSOC` overrides the entry's `soc`.
- `notify_ai_cache()` is called before `_post`, and the switch still happens if it raises.
- `sdCanEnable: False` raises `InvalidOperatingModeOption` naming the reason, with no write.
- No mode-7 entry raises `InvalidOperatingModeOption`, with no write.
- `MODE_MAP` still has exactly 1–3.
- CLI: `mode --set sed` reaches `set_mode(requestedOperatingMode=7)`.

## Live verification (owner-run only, not automated)

This is a write that changes the aGate's operating mode. Per
`live_test_protocol.md` the owner runs it:

```bash
franklinwh-cli mode --set self      # from mode 7, if needed
franklinwh-cli mode --set sed
franklinwh-cli mode --json           # read back: workMode 7
```

### Result (owner-run, 2026-12-03, AU gateway)

PASSED. `mode --set sed` acked, and `mode --json` read back `workMode: 7`,
`name: "Smart Energy Dispatch"`, `soc: 13` (the mode-7 reserve set in the app).
Mode 7 held until the owner switched away. `mode --set self` read back
`workMode: 2`, so both directions work.

During that run `notify_ai_cache()` timed out after 30 s and the switch still
succeeded. That is 1 sample: it supports keeping the call best effort, and does
not show the call is unnecessary. `deviceStatus` was 0 at write time and 1 on
every later read.
