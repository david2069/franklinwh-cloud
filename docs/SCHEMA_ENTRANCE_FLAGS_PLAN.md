# Implementation Plan: `schema` shows `getEntranceInfo` programme and feature flags

> Ledger entry for `DEF-SCHEMA-ENTRANCE-FLAGS-MISSING`. It changes CLI output,
> so it needs owner sign-off before code.

## Problem

`franklinwh-cli schema` has no rows for `get_entrance_info()`, though every key
is documented in `docs/API_FIELD_REGISTRY.md`. `schema --live` already calls
`get_entrance_info()`, but only to decide whether to query JA12 compliance
capacity, and then it throws the result away. Missing today:

`sgipEntrance`, `bbEntrance`, `ja12Entrance`, `sdcpFlag`, `pcsEntrance`,
`tariffSettingFlag`, `slSettingFlag`, `needCtTest`, `bonusEnable`,
`ahubAddressingFlag`, `chargingPowerLimited`, `backupSolution`.

The **Programmes** group under Grid Power Control Limits shows `sgipFlag` = 1
on an AU gateway (owner's `schema --live`, 2026-12-04). That's a different
field from `sgipEntrance`, which was 0 in all 53 captures. With only one of the
two shown, the reader can't see the difference.

## Change

1. **New `ENTRANCE_SCHEMA`** in `cli_commands/schema.py`, source
   `get_entrance_info`, in three groups:

   | Group | Keys |
   |---|---|
   | Programmes (available, not enrolled) | `sgipEntrance`, `ja12Entrance`, `sdcpFlag` |
   | Battery Bonus (HI) | `bbEntrance`, `bonusEnable` |
   | Controls & Setup | `pcsEntrance`, `tariffSettingFlag`, `slSettingFlag`, `needCtTest`, `chargingPowerLimited`, `ahubAddressingFlag`, `backupSolution` |

   Keys that `get_power_control_settings` also returns (`gridFlag`,
   `solarFlag`, the grid/feed limits, `bbDischargePower`) stay where they are.
   Listing them twice would invite comparing two sources that already agree.

2. **New section** *Programme & Feature Flags (get_entrance_info)*:
   - A header note: *"`*Entrance` = the programme is available to this
     gateway, not that it joined"*. This is the same rule `discover` follows
     since `DEF-PROGRAMME-ENTRANCE-OVERCLAIM`.
   - A note under Programmes: *"`sgipFlag` (Grid Limits → Programmes) is a
     different field from `sgipEntrance`"*.
   - `slSettingFlag` is labelled "meaning unknown", as the registry has it.

3. **`--live`:** keep the `get_entrance_info()` result that is already
   fetched, and use it for the Live Value column. This adds no extra API call.
   The JA12 gate keeps using the same result.

4. **`--json`:** a new top-level `"entrance"` object in the same per-field
   shape as `"grid_limits"`. It only adds; nothing changes.

5. **`--filter`:** the group names match as they do for other sections, and
   `--filter entrance` shows the whole section.

## Not in scope

- Interpreting what each programme means beyond the registry's wording.
- Smart Energy Dispatch rows. They belong to the dynamic-modes CLI phase
  (`FEAT-DYNAMIC-MODES` phase 2), since enrolment comes from the mode list,
  not entrance.
- Removing `sgipFlag` from Grid Limits.

## Tests (offline)

- Each of the 12 keys appears in text and JSON output.
- `--live` fills values from a mocked `get_entrance_info()`, and
  `get_entrance_info` is awaited once (shared with the JA12 gate).
- The JA12 gate still calls `query_compliance_capacity()` only when
  `ja12Entrance` is truthy.
- `--filter "battery bonus"` shows `bbEntrance` and `bonusEnable`.
- JSON keys that existed before are unchanged.
- `docs/CLI_SCHEMA_COMMAND.md` gains the section, and
  `CLI_COMMAND_REFERENCE.md` is regenerated if help text changes.
