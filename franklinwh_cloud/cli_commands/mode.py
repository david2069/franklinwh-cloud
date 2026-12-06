"""Mode command — get/set operating mode."""

from franklinwh_cloud.cli_output import (
    print_header, print_section, print_kv, print_json_output, print_warning,
    c,
)
from franklinwh_cloud.const import CANONICAL_MODE_NAMES, MODE_MAP


_MODE_ALIASES = {
    1: ("1", "time_of_use", "timeofuse", "tou"),
    2: ("2", "self_consumption", "selfconsumption", "self"),
    3: ("3", "emergency_backup", "emergencybackup", "emergency", "backup"),
    7: ("7", "smart_energy_dispatch", "smartenergydispatch", "smart_dispatch", "sed",
        "energy_optimiser", "energy_optimizer"),
}


_STATIC_HINT = "tou (1), self_consumption (2), emergency_backup (3), sed (7, if enrolled)"


def _alias(work_mode) -> str:
    """The short alias to type for a workMode (e.g. 'sed' for 7)."""
    names = {1: "tou", 2: "self_consumption", 3: "emergency_backup", 7: "sed"}
    return names.get(work_mode, str(work_mode))


async def _modes_hint(client) -> str:
    """The modes this gateway offers, for an "Unknown mode" message.

    Reads the gateway's own list (read-only). Falls back to the static text
    if that read fails, so a typo never turns into a second error.
    """
    try:
        modes = await client.get_available_modes()
    except Exception:
        modes = None
    if not modes:
        return _STATIC_HINT
    return ", ".join(f"{_alias(m.get('workMode'))} ({m.get('workMode')}: {m.get('name')})"
                     for m in modes)


def _parse_mode(text: str) -> int | None:
    """Map a mode name or number to its cloud workMode, or None."""
    key = text.lower().replace('-', '_').replace(' ', '_')
    for work_mode, aliases in _MODE_ALIASES.items():
        if key in aliases:
            return work_mode
    return None


async def _set_reserve(client, soc: int, mode_text: str, json_output: bool):
    """Change one mode's reserve SoC without switching modes.

    Sends the request the app sent to set the Smart Energy Dispatch reserve
    (``tou/updateSocV2 …&workMode=7&electricityType=1&soc=13``, 1 capture,
    app 2.26.1, 2026-12-03), then reads the mode list back. Per AP-14 the
    ack is not the confirmation; the read-back is.
    """
    from franklinwh_cloud.cli_output import print_error, print_success

    work_mode = _parse_mode(mode_text)
    if work_mode is None:
        print_warning(f"Unknown mode: {mode_text}")
        print(f"  Modes on this gateway: {await _modes_hint(client)}")
        return 1
    if not 0 <= soc <= 100:
        print_error(f"--soc must be 0-100, got {soc}")
        return 1

    entries = await client.get_mode_info(work_mode)
    if not entries:
        hint = " It appears only after the in-app invitation is accepted." if work_mode == 7 else ""
        print_error(f"This gateway has no workMode {work_mode} entry.{hint} Nothing was sent.")
        return 1
    entry = entries[0]
    name = (entry.get("name") or str(work_mode)).strip()
    if entry.get("editSocFlag") is False:
        print_error(f"The {name} reserve is not editable (editSocFlag false). Nothing was sent.")
        return 1
    lo, hi = entry.get("minSoc"), entry.get("maxSoc")
    if lo is not None and hi is not None and not lo <= soc <= hi:
        print_error(f"{name} reserve must be {lo:g}-{hi:g}%, got {soc}. Nothing was sent.")
        return 1

    print(f"Setting {name} reserve to {soc}% (mode is not switched)...")
    ack = await client.update_soc(
        requestedSOC=soc, workMode=work_mode,
        electricityType=entry.get("electricityType") or 1,
    )
    after = (await client.get_mode_info(work_mode) or [{}])[0].get("soc")
    confirmed = after is not None and float(after) == float(soc)

    if json_output:
        print_json_output({"workMode": work_mode, "name": name, "requested": soc,
                           "before": entry.get("soc"), "after": after,
                           "confirmed": confirmed, "ack": ack})
    elif confirmed:
        print_success(f"{name} reserve is now {after:g}% (read back)")
    else:
        print_warning(f"Accepted, but the read-back shows {after}%, not {soc}%. "
                      "Check again shortly with: franklinwh-cli mode --json")
    return 0 if confirmed else 1


# ── mode --set: say from → to, then confirm from the gateway's own list ──
# The switch is sent once and never re-sent (a timed-out write may already
# have applied; DEF-CLI-WRITE-TIMEOUT-SAYS-RETRY). Only the read-back repeats.
_CHECKS = 3
_CHECK_DELAY_S = 5.0
_DOTS = 28


def _line(label: str, value: str) -> str:
    return f"  {label} {'.' * max(2, _DOTS - len(label))} {value}"


def _mode_name(work_mode) -> str:
    if work_mode is None:
        return "unknown mode"
    return CANONICAL_MODE_NAMES.get(int(work_mode), f"Mode {work_mode}")


def _duration_text(minutes: int) -> str:
    if minutes < 60:
        return f"{minutes} min"
    h, m = divmod(minutes, 60)
    return f"{h} h" if not m else f"{h} h {m} min"


def _backup_text(kwargs: dict) -> str:
    """'(30 min, then Self-Consumption)' or '(until changed)' for mode 3."""
    if kwargs.get("requestedOperatingMode") != 3:
        return ""
    minutes = kwargs.get("reqdurationMinutes")
    if not minutes:
        return " (until changed)"
    nxt = _mode_name(kwargs.get("reqnextWorkMode") or 2)
    return f" ({_duration_text(int(minutes))}, then {nxt})"


async def _active_work_mode(client):
    """(workMode, tou-list result) from getGatewayTouListV2's currendId entry."""
    res = await client.get_gateway_tou_list()
    r = res["result"]
    cid = r.get("currendId")
    entry = next((m for m in r.get("list") or [] if str(m.get("id")) == str(cid)), None)
    return (entry.get("workMode") if entry else None), r


async def _switch_and_confirm(client, mode_val, kwargs, json_output, force=False):
    import asyncio
    import time

    from franklinwh_cloud.cli_output import print_error, print_success

    try:
        before, _ = await _active_work_mode(client)
    except Exception:
        before = None
    target = _mode_name(mode_val)
    out = {"from": _mode_name(before) if before is not None else None, "to": target,
           "accepted": False, "confirmed": False, "elapsed_s": None, "checks": 0}
    # Already there: nothing to send. The mode was read anyway for the
    # "from" line, so this costs no extra call. Emergency Backup is always
    # sent (it may set a new timer), and so is a switch carrying --soc.
    if (not force and before is not None and int(before) == int(mode_val)
            and int(mode_val) != 3 and kwargs.get("requestedSOC") is None):
        out.update(accepted=None, confirmed=True, already_in_mode=True,
                   gateway_reports=target, elapsed_s=0.0)
        if json_output:
            print_json_output(out)
        else:
            print_success(f"Already in {target}, nothing sent")
        return 0

    if not json_output:
        print(f"Switching mode: {_mode_name(before)} → {target}{_backup_text(kwargs)}")

    t0 = time.monotonic()
    accepted = await client.set_mode(**kwargs)
    t_acc = time.monotonic() - t0
    resp = getattr(client, "last_set_mode_response", None)
    resp = resp if isinstance(resp, dict) else {}
    out["elapsed_s"] = round(t_acc, 1)

    if not accepted:
        msg = resp.get("message") or "no reason given"
        out["refused"] = {"code": resp.get("code"), "message": msg}
        if json_output:
            print_json_output(out)
        else:
            print_error(f"Request refused: {msg}")
        return 1

    out["accepted"] = True
    if resp.get("code") == 176:
        out["queued_offline"] = True
    if not json_output:
        label = "Request queued (gateway offline)" if out.get("queued_offline") else "Request accepted"
        print(_line(label, f"{t_acc:.1f} s"))

    seen, tou = None, None
    for i in range(1, _CHECKS + 1):
        if i > 1:
            await asyncio.sleep(_CHECK_DELAY_S)
        out["checks"] = i
        try:
            seen, tou = await _active_work_mode(client)
        except Exception:
            seen = None
            continue
        if seen is not None and int(seen) == int(mode_val):
            out["confirmed"] = True
            break
    elapsed = time.monotonic() - t0
    out["elapsed_s"] = round(elapsed, 1)
    out["gateway_reports"] = _mode_name(seen) if seen is not None else None

    backup_note = ""
    if out["confirmed"] and int(mode_val) == 3 and tou is not None:
        flag = tou.get("backupForeverFlag")
        state = "until changed" if str(flag) == "1" else "timed"
        out["backup"] = state
        backup_note = f", {state}"

    if json_output:
        print_json_output(out)
    elif out["confirmed"]:
        print(_line("Confirmed",
                    f"{elapsed:.1f} s  (check {out['checks']} of {_CHECKS}{backup_note})"))
        print_success(f"Now in {target}")
    else:
        still = f"gateway still reports {_mode_name(seen)}" if seen is not None \
            else "could not read the gateway's mode"
        print(_line("Not confirmed", f"{elapsed:.1f} s  ({_CHECKS} checks; {still})"))
        print_warning("Check with: franklinwh-cli mode")
    return 0 if out["confirmed"] else 1


async def run(client, *, json_output: bool = False, set_mode: str | None = None,
              soc: int | None = None, duration: int | None = None, resume_mode: str | None = None,
              reserve_for: str | None = None, force: bool = False):
    """Execute the mode command."""

    if reserve_for and not set_mode:
        if soc is None:
            print_warning("--for needs --soc PCT (the reserve to set).")
            return 1
        return await _set_reserve(client, soc, reserve_for, json_output)
    if reserve_for and set_mode:
        print_warning("Use --for without --set: --set switches mode, --for only changes a reserve.")
        return 1
    if soc is not None and not set_mode:
        print_warning("--soc needs --set MODE (switch and set the reserve) or "
                      "--for MODE (set the reserve only). Nothing was sent.")
        return 1

    if set_mode:
        # Setting a mode
        mode_val = None
        # Try by name (v is the string description, k is the integer mode ID)
        mode_str = set_mode.lower().replace('-', '_').replace(' ', '_')
        if mode_str in ["1", "time_of_use", "timeofuse", "tou"]:
            mode_val = 1
        elif mode_str in ["2", "self_consumption", "selfconsumption", "self"]:
            mode_val = 2
        elif mode_str in ["3", "emergency_backup", "emergencybackup", "emergency", "backup"]:
            mode_val = 3
        elif mode_str in ["7", "smart_energy_dispatch", "smartenergydispatch", "smart_dispatch", "sed",
                          "energy_optimiser", "energy_optimizer"]:
            mode_val = 7
        else:
            for mode_num, mode_name in MODE_MAP.items():
                if isinstance(mode_name, str) and mode_str in mode_name.lower():
                    mode_val = mode_num
                    break
                    
        # Try by number
        if mode_val is None:
            try:
                mode_val = int(set_mode)
            except ValueError:
                print_warning(f"Unknown mode: {set_mode}")
                print(f"  Modes on this gateway: {await _modes_hint(client)}")
                return 1

        kwargs = {"requestedOperatingMode": mode_val}
        if soc is not None:
            kwargs["requestedSOC"] = soc
            
        if duration is not None:
            if duration == 0:
                kwargs["reqbackupForeverFlag"] = 1
                kwargs["reqdurationMinutes"] = None
            else:
                # The app used flag 0 for 30-60 minutes and flag 2 for whole
                # days (13 captures); docs/SET_MODE_APP_PARAMS_PLAN.md.
                kwargs["reqbackupForeverFlag"] = 0 if duration < 1440 else 2
                kwargs["reqdurationMinutes"] = duration
        else:
            kwargs["reqbackupForeverFlag"] = None
            kwargs["reqdurationMinutes"] = None
            
        if resume_mode is not None:
            resume_val = None
            r_str = resume_mode.lower().replace('-', '_').replace(' ', '_')
            if r_str in ["1", "time_of_use", "timeofuse", "tou"]:
                resume_val = 1
            elif r_str in ["2", "self_consumption", "selfconsumption", "self"]:
                resume_val = 2
            elif r_str in ["3", "emergency_backup", "emergencybackup", "emergency", "backup"]:
                resume_val = 3
            else:
                for m_num, m_name in MODE_MAP.items():
                    if isinstance(m_name, str) and r_str in m_name.lower():
                        resume_val = m_num
                        break
            if resume_val is None:
                try:
                    resume_val = int(resume_mode)
                except ValueError:
                    print_warning(f"Unknown resume mode: {resume_mode}")
                    return
            kwargs["reqnextWorkMode"] = resume_val
        else:
            kwargs["reqnextWorkMode"] = None


        return await _switch_and_confirm(client, mode_val, kwargs, json_output, force=force)

    # Getting current mode — get_mode() chains several API calls and can be
    # fragile, so we catch failures and fall back to the lighter-weight
    # get_all_mode_soc() which only calls getGatewayTouListV2.
    mode = None
    try:
        mode = await client.get_mode()
    except Exception as e:
        print_warning(f"get_mode() failed: {e}")

    if json_output:
        # Include SoC summary in JSON output
        try:
            soc_summary = await client.get_all_mode_soc()
        except Exception:
            soc_summary = None
        output = mode if isinstance(mode, dict) else {"mode": str(mode) if mode else None}
        if soc_summary:
            output["soc_summary"] = soc_summary
        print_json_output(output)
        return

    print_header("Operating Mode")

    if isinstance(mode, dict):
        # Display key fields in a structured, readable format
        print_section("⚡", "Current Mode")
        print_kv("Mode", c("bold", str(mode.get("name", mode.get("modeName", "?")))))
        print_kv("Run Status", mode.get("run_desc", "?"))

        # Reserve SoC for the active mode
        active_soc = mode.get("soc")
        min_soc = mode.get("minSoc")
        max_soc = mode.get("maxSoc")
        if active_soc is not None:
            soc_range = f"  (range: {min_soc}–{max_soc}%)" if min_soc is not None else ""
            print_kv("Reserve SoC", f"{active_soc}%{soc_range}")

        # Device & system health
        print_section("📡", "System")
        device_status = mode.get("deviceStatus")
        if device_status is not None:
            status_text = c("green", "Normal") if str(device_status) == "1" else c("yellow", f"Status {device_status}")
            print_kv("Device Status", status_text)
        if mode.get("alarmsCount"):
            print_kv("Active Alarms", c("red", str(mode["alarmsCount"])))
        else:
            print_kv("Active Alarms", c("green", "0"))
        if mode.get("unreadMsgCount"):
            print_kv("Unread Messages", mode["unreadMsgCount"])
        offgrid = mode.get("offgridState", 0)
        if offgrid:
            print_kv("Off-Grid State", c("yellow", str(offgrid)))

        # TOU-specific info
        if mode.get("touScheduleList"):
            print_section("📅", "Active TOU Schedule")
            sched = mode["touScheduleList"]
            if isinstance(sched, dict):
                current = sched.get("current")
                if current:
                    print_kv("Current Block", f"{current.get('startHourTime', '?')}–{current.get('endHourTime', '?')}  {current.get('dispatchName', '')}")
                next_block = sched.get("next")
                if next_block:
                    remaining = sched.get("remaining", "")
                    print_kv("Next Block", f"{next_block.get('startHourTime', '?')}–{next_block.get('endHourTime', '?')}  {next_block.get('dispatchName', '')}  ({remaining})")

        # Emergency backup info
        if mode.get("backupForeverFlag"):
            print_section("🛡️", "Emergency Backup")
            flag = mode["backupForeverFlag"]
            print_kv("Duration", "Indefinite" if str(flag) == "1" else "Fixed timer")
            if mode.get("nextWorkMode"):
                next_name = CANONICAL_MODE_NAMES.get(int(mode["nextWorkMode"]), f"Mode {mode['nextWorkMode']}")
                print_kv("Next Mode", next_name)
    elif mode is not None:
        print_kv("Mode", str(mode))

    # SoC summary for ALL modes — this uses get_all_mode_soc() which
    # only calls getGatewayTouListV2 and is much more reliable
    print_section("🔋", "Available Modes — Reserve SoC (from the gateway's list)")
    try:
        all_soc = await client.get_all_mode_soc()
        for entry in all_soc:
            name = entry["name"]
            soc_val = entry["soc"]
            min_s = entry.get("minSoc", "?")
            max_s = entry.get("maxSoc", "?")
            active = entry.get("active", False)
            marker = c("green", " ← active") if active else ""
            editable = "" if entry.get("editSocFlag") else c("dim", " (fixed)")
            print_kv(name, f"{soc_val}%  (range: {min_s}–{max_s}%){editable}{marker}")
    except Exception as e:
        print_warning(f"Could not retrieve SoC summary: {e}")

    print()
