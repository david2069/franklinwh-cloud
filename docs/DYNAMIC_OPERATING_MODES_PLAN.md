# Implementation Plan: operating modes come from the gateway, not a fixed list

> Ledger entry for `FEAT-DYNAMIC-MODES`. It also fixes `DEF-STATS-MODE-7-UNNAMED`.
> It changes CLI output and adds library methods, so it needs owner sign-off
> before code. Two PRs, one phase each (AP-1).

## Relation to `FEAT-MODE-DYNAMIC-LIST` (on hold)

An earlier, unapproved attempt was reverted (`DEF-DYNAMIC-MODE-REVERT`):
`get_operating_mode_name()` fetched the gateway list on every `get_stats()`
poll and returned dealer names such as `"peak"`, which broke clients comparing
against canonical names. This plan avoids that:

- Canonical names stay static and network-free. 1–3 are unchanged; 7 is added.
- The gateway's own names appear only in the new `get_available_modes()`,
  next to a `canonicalName` field, and only for display.
- No polling path (`get_stats()`) calls the new methods.
- `set_mode()` matching is unchanged.

So the hold's open questions don't need answering for this change. Using the
gateway's names *as the library's names* stays on hold.

## Problem

The library and CLI hard-code three modes (1 Time-of-Use, 2 Self-Consumption,
3 Emergency Backup). An enrolled gateway has a fourth, Smart Energy Dispatch
(workMode 7). `set_mode()` and `mode --soc --for` handle it (PRs #50, #55),
but everything that *lists or names* modes misses it or shows "Mode 7":

| Where | Today |
|---|---|
| `support` → Operating Modes | Fixed 3-row `KNOWN_MODES` table (`cli_commands/support.py:675`); mode 7 never shown |
| `get_stats()` / `get_operating_mode_name()` | "Mode 7" (`mixins/modes.py:573`, `DEF-STATS-MODE-7-UNNAMED`) |
| `mode --set sed` messages | "Setting mode to sed…" (uses `OPERATING_MODES`, no 7) |
| `mode` "Available modes" hint | Static text |
| `tou` Work Mode, `discover`, `diag`, `get_tou_dispatch_detail` labels | Local `{1,2,3}` dicts |

## Evidence: how to tell a gateway is enrolled

All from the 2026-12-03 captures (app 2.26.1, one enrolled AU gateway):

| Signal | Samples | Tier |
|---|---|---|
| `getGatewayTouListV2` has a `workMode: 7` entry with `sdCanEnable`, `sdDisableReason`, `sdLearningDay`, `sdActiveTimeUtc` | 33/33 (one capture session) | CONFIRMED present when enrolled |
| …and has no such entry when not enrolled | 0 | ASSUMED; needs a non-enrolled capture |
| `getEntranceInfo` | 53, 22 keys, all constant | CONFIRMED: no Smart Energy Dispatch field (`sdcpFlag` is a US programme, `DEF-SDCP-MEANING-UNSOURCED`) |
| `checkAiDispatchInvitation` = `false` | 18/18 | INFERRED "no pending invitation"; can't tell accepted from never-invited |
| `getAiOfflineDisableFlag` = `0` | 18/18 | meaning unknown |

**The mode list is the enrolment signal.** It's also already the source of
each mode's name, reserve, limits and edit flag. The invitation and offline
flags are not used to decide anything.

## Phase 1: library (PR A)

1. **`const/modes.py`**: add `CANONICAL_MODE_NAMES` = `OPERATING_MODES` 1–3 exactly
   ("Time-Of-Use", …) plus `7: "Smart Energy Dispatch"`. Static: it never
   holds a gateway or dealer name.
   `MODE_MAP` and `OPERATING_MODES` stay unchanged, because callers iterate them.
2. **`get_operating_mode_name()`**: fall back to `CANONICAL_MODE_NAMES`. That
   fixes `DEF-STATS-MODE-7-UNNAMED`, so `get_stats()` says "Smart Energy
   Dispatch".
3. **New `get_available_modes()`**: one `getGatewayTouListV2` call, returning
   one dict per mode *in the gateway's list*: `workMode`, `name` (the
   gateway's own, stripped), `soc`, `minSoc`, `maxSoc`, `editSocFlag`,
   `active`, and for workMode 7, `sdCanEnable`, `sdDisableReason` and
   `sdLearningDay` as received. It doesn't invent modes the list lacks.
4. **New `get_smart_energy_dispatch_status()`** returns
   `{"enrolled": bool, "can_enable": bool|None, "disable_reason", "learning_day", "active": bool}`.
   `enrolled` is "a workMode 7 entry exists", and the docstring labels that
   ASSUMED for the negative case, as above.
5. Replace the local `{1,2,3}` label dicts in `mixins/tou.py:2271` and
   `mixins/discover.py:425` with `CANONICAL_MODE_NAMES`, preferring the
   gateway's entry name where one is in hand.

Tests: mode-7 present/absent fixtures shaped like the capture; `get_stats()`
naming 7; no change for gateways without 7.

## Phase 2: CLI (PR B)

> **Status (2026-12-04):** implemented on `feat/dynamic-modes-cli`. Two
> differences from the text below, both deliberate:
> - `--set` messages use `CANONICAL_MODE_NAMES` ("Smart Energy Dispatch"),
>   not the gateway entry's name. The entry name would need an extra read
>   before every write, and a dealer name such as "peak" says less.
> - An unknown mode now exits 1 (it returned 0 after printing the warning).
>
> The `support` rows are built by `summarise_operating_modes()`, a pure
> function, so they're tested without a client.

1. **`support` → Operating Modes**: iterate the gateway's list instead of
   `KNOWN_MODES`. Keep the existing prerequisites for 1 and 2. For 7,
   "available" is `sdCanEnable`, and `sdDisableReason` is shown when it's
   false. Also show `Smart Energy Dispatch: enrolled / not enrolled`.
   On your gateway it would read:
   ```
   ⚙️ Operating Modes
       ✅ Smart Energy Dispatch: Available  SoC: 13.0%
       ✅ Time-of-Use : Available  SoC: 20.0%
       ✅ Self-Consumption: Available  SoC: 5.0%   ← active
       ✅ Emergency Backup: Available  SoC: 100.0%
   ```
2. **`mode`** (text view): add an "Available modes" list with name, reserve,
   and which is active. The "Unknown mode" hint lists the gateway's modes.
   `--set` messages use the entry name ("Setting mode to Smart Energy
   Dispatch…").
3. **`tou`, `discover`, `diag`**: names via `CANONICAL_MODE_NAMES` or the
   gateway entry.
4. JSON output gains fields only; none removed or renamed.

## Not in scope

- `--resume-mode 7` for Emergency Backup: no capture shows 7 as a resume mode.
- Using `checkAiDispatchInvitation` / `getAiOfflineDisableFlag` for decisions.
- Mode-name localisation (the gateway's `name` is used as received).

## Would settle the open assumption

One `getGatewayTouListV2` response (or a `franklinwh-cli mode --json`) from a
gateway that has **not** accepted the invitation. If it has no workMode 7
entry, `enrolled` moves from ASSUMED to CONFIRMED.
