# Operating Modes & Dynamic Discovery Guide

The FranklinWH Cloud API dictates that the list of available **Operating Modes** is not static. Downstream client integrations (such as Home Assistant or custom UIs) **must not** blindly hardcode all operating mode switches, as the FranklinWH aGate dynamically disables certain modes based on its physical wiring and installer setup.

To correctly present available operating modes to a user, clients must dynamically parse the Gateway Entrance topology.

---

## The Entrance API & Hardware Constraints

The availability of specific operating modes is constrained by the system's baseline capabilities, which are exposed via the Entrance response (often encapsulated in the initial login/site fetching process):

### 1. Grid-Tied Status
If the aGate is **permanently off-grid** (or not physically grid-tied):
- The system naturally cannot exchange power with a utility company. 
- You **cannot** set Grid-related Power Control System (PCS) settings like "Charge from Grid" or "Export to Grid".
- Time of Use (TOU) dispatch logic heavily dependent on rate offsets may not accurately dispatch if the system is mathematically isolated from utility bills.

### 2. Presence of Solar PV
If the aGate was **not** registered with an active Solar PV string / inverter:
- **Self-Consumption Mode** is structurally invalid and usually hidden or errored out.
- Installers can manually flag "Has Solar PV" within the provisioning portal if CTs are placed on third-party microinverters, which re-enables this mode capability. 

### 3. Time of Use (TOU) Context
If the system is grid-tied, the aGate will support rich TOU parameterization.
- TOU natively supports complex grid profiles (Flat Rate, Tiered Rate, True TOU).
- TOU mode acts as a master scheduling / dispatch engine. Customers can heavily customize these bands, meaning integrations must be aware when sending dynamic changes that TOU overrides PCS states temporally.

---

> [!IMPORTANT]  
> **The Emergency Fallback**  
> If an aGate is neither Grid-Tied (**False**) nor equipped with Solar PV (**False**), the firmware strictly restricts the system. The Cloud API will **only** validate and support the `Emergency Backup` mode. Any attempts by an API client to push an abstract `Self-Consumption` or `Load Shifting` Mode command to a mechanically isolated aGate will silently fail or reject.

## Smart Energy Dispatch (workMode 7)

Smart Energy Dispatch is FranklinWH's cloud-planned mode. The AU app calls it
"Energy Optimiser". It is **opt-in**: it exists only on a gateway whose owner
accepted the in-app invitation. So no fixed list can say whether to offer it.

**How to tell whether a gateway has it.** Read the gateway's own mode list.
`getEntranceInfo` has no field for it (22 keys, 53 captures), and
`check_ai_dispatch_invitation()` returned `false` on an enrolled gateway, so
neither one decides it.

| Evidence | Tier |
|---|---|
| An enrolled gateway's `getGatewayTouListV2` list has a `workMode: 7` entry with `sdCanEnable`, `sdDisableReason`, `sdLearningDay`, `sdActiveTimeUtc` | CONFIRMED (33 of 33 mode-list responses in one capture session, app 2.26.1, 2026-12-03; plus live library reads, 2026-12-04) |
| A gateway that hasn't accepted the invitation has no such entry | ASSUMED: no capture from a non-enrolled gateway yet |
| `sdCanEnable: false` means it can't be switched on now; `sdDisableReason` says why | ASSUMED: only `true` seen |

```python
st = await client.get_smart_energy_dispatch_status()
# {"enrolled": True, "can_enable": True, "disable_reason": None,
#  "learning_day": None, "active": False, "reserve_soc": 13.0}

for m in await client.get_available_modes():
    # canonicalName is static: compare against it.
    # name is the gateway's own display name and may be dealer-customised.
    print(m["workMode"], m["canonicalName"], m["name"], m["soc"], m["active"])
```

**Switching to it and setting its reserve.** Both are CONFIRMED live
(2026-12-03/04):

```python
await client.set_mode(7)                           # or "sed", "smart_energy_dispatch"
await client.update_soc(requestedSOC=15, workMode=7)   # reserve only, no switch
```

```bash
franklinwh-cli mode --set sed
franklinwh-cli mode --soc 15 --for sed
```

`set_mode(7)` refuses without writing if the gateway has no mode-7 entry, or
if `sdCanEnable` is false. Mode 7 has its **own reserve**, separate from the
other modes, as each mode does. Read the result back with `get_mode()`: an
accepted write is not a confirmation.

**Things to know:**

- It isn't in `MODE_MAP`, deliberately. Code that iterates `MODE_MAP` to
  build a menu won't offer it to gateways that lack it. Use
  `get_available_modes()` instead. `CANONICAL_MODE_NAMES[7]` is
  `"Smart Energy Dispatch"`.
- Its `oldIndex` in the cloud list is **3**, the same as Time-of-Use
  (CONFIRMED, 33/33 responses, one capture session, 2026-12-03). This guide
  used to call `oldIndex` "the Modbus mode code" and inferred that Modbus
  would report mode 7 like TOU. **Withdrawn:** no vendor document links
  `oldIndex` to Modbus, and the franklinwh-modbus project reports
  extension register 15507 reading **2 (Self-Consumption)** while mode 7
  ran, once each in mode 7 and Self-Consumption, a few minutes apart,
  firmware V12R02B65D00, 2026-12-03 (its #164 and
  `docs/FRANKLINWH_SUNSPEC_QUIRKS.md`; relayed, not re-checked here). The
  reserve register 16001 differed: 13 in mode 7, 5 in Self-Consumption.
  So over Modbus, read the reserve, not 15507, to tell the two apart.
- **How the cloud reports it while active** (1 sample each, app capture
  2026-12-03): `currentWorkMode` **7**, `runtimeData.mode` **1088**,
  `runtimeData.name` "Smart Energy Dispatch". For comparison, Self-Consumption
  showed `2` / `85232` / "Self-Consumption" and Time-of-Use `1` / `29287` /
  the tariff name. INFERRED: `runtimeData.mode` is the active mode-list
  entry's id. The Direct Connect project reads the same ids locally
  (1088, 85232), as an entry of its own (relayed, 2026-12-04).
- The plan the cloud makes is readable with `get_ai_dispatch_summary()`
  (5-minute series) and `get_ai_dispatch_explanation()` (the "Today's Plan"
  text). The explanation's indices cover 288 five-minute slots of the local
  day (CONFIRMED live); the summary's series use the same layout (INFERRED).

## Client Responsibility
When building a custom dashboard (like the `franklinwh-ha-integrator`), perform the following on startup:
1. Call `get_available_modes()` to get the modes this gateway actually offers, including Smart Energy Dispatch when enrolled. Show `name`; compare and store `workMode` or `canonicalName`.
2. Hit the gateway/entrance discovery endpoints to retrieve the boolean definitions for `is_grid_tied` and `has_solar`, and use them to explain why a mode is unavailable.
3. Fallback to *Emergency Backup Only* to prevent frustrating the end-user with broken/ignored commands.
4. Don't call `get_available_modes()` on every poll. The list changes only when the owner changes settings or enrols, and `DEF-DYNAMIC-MODE-REVERT` shows the cost of fetching it in a polling path.
