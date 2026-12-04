"""Diagnostic command — comprehensive system check for support and troubleshooting.

Runs a series of checks against the Cloud API and reports:
  - Library/Python version info
  - Connection + authentication test with timing
  - CloudFront edge details
  - Device info (model, firmware, phase config, solar, aPower units)
  - Operating mode + runtime state
  - Live power snapshot
  - Battery health
  - API metrics summary
  - Recent errors (if any)

Usage:
    franklinwh-cli diag               # rich text output
    franklinwh-cli diag --json        # machine-readable for support tickets
"""

import platform
import sys
import time

from franklinwh_cloud.cli_output import (
    print_header, print_section, print_kv, print_json_output,
    print_warning, print_success, print_error, c,
)


def _fallback_summary(net_state, conn_overview):
    """Render the "Backup Links" value — which transports could take over.

    DEF-DIAG-BACKUP-FALSE-NEGATIVE. Prefers ``get_network_state()``, whose
    ``available_transports`` answers the question that actually matters: would
    this transport carry traffic if the one in use stopped? The two families
    are judged differently, because they fail differently — 4G needs an active
    SIM plus reception and holds no IP while idle, whereas WiFi and Ethernet
    must hold an address. See NETWORK_CONNECTIVITY_DESIGN.md section 3.

    The legacy derivation below keyed 4G viability on
    ``signals.mobile_signal``, which comes from 203/runtimeData and reads 0.0
    on hardware where 317 ``operatorRSSI`` reports 22/52 with the SIM active.
    That reported "None viable" on a gateway holding a working cellular
    lifeline — understating fallback availability, which is the same class of
    error the 2026-08-08 preflight correction fixed.

    Falls back to the legacy logic only when network state is unavailable, so
    a failed extra call cannot make this row worse than it was.
    """
    if net_state is not None:
        active_key = (net_state.get("active") or {}).get("key")
        labels = {i.get("key"): i.get("label")
                  for i in net_state.get("interfaces") or []}
        fallbacks = [k for k in net_state.get("available_transports") or []
                     if k != active_key]
        if fallbacks:
            return ", ".join(labels.get(k) or k for k in fallbacks)
        return c("dim", "None viable")

    # ── legacy derivation (network state unavailable) ────────────────
    backups = (conn_overview.get("backups") or [])
    viable = [
        b for b in backups
        if b.get("ip") not in (None, "", "0.0.0.0")
        or b.get("id") == 4  # 4G: viability checked separately via signal
    ]
    mobile_pct = (conn_overview.get("signals") or {}).get("mobile_signal", 0)
    viable = [b for b in viable if not (b.get("id") == 4 and not mobile_pct)]
    if viable:
        return ", ".join(b.get("name") for b in viable)
    return c("dim", "None viable")


async def run(client, *, json_output: bool = False):
    """Execute the diagnostic command."""
    import franklinwh_cloud

    results = {}
    checks_passed = 0
    checks_failed = 0
    checks_warned = 0

    # ── 1. System Info ───────────────────────────────────────────────

    lib_version = getattr(franklinwh_cloud, "__version__", "unknown")
    sys_info = {
        "library": f"franklinwh-cloud-client {lib_version}",
        "python": f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
        "platform": platform.platform(),
        "machine": platform.machine(),
    }
    results["system"] = sys_info

    if not json_output:
        print_header("FranklinWH Diagnostics")
        print_section("🖥️", "System")
        print_kv("Library", sys_info["library"])
        print_kv("Python", sys_info["python"])
        print_kv("Platform", sys_info["platform"])
        print_kv("Architecture", sys_info["machine"])

    # ── 2. Connection + Auth Test ────────────────────────────────────

    conn_info = {"authenticated": False, "gateway": client.gateway, "response_time_s": None}

    t0 = time.monotonic()
    try:
        gw_res = await client.get_home_gateway_list()
        elapsed = time.monotonic() - t0
        conn_info["authenticated"] = True
        conn_info["response_time_s"] = round(elapsed, 3)

        # `.get(k, default)` returns the default only when the key is ABSENT.
        # A key present with a null value yields None — DEF-DIAG-GATEWAY-NONE-GUARD.
        gateways = gw_res.get("result") or []
        conn_info["gateways_found"] = len(gateways)
        conn_info["gateway_sns"] = [g.get("id", "?") for g in gateways]
        checks_passed += 1
    except Exception as e:
        elapsed = time.monotonic() - t0
        conn_info["response_time_s"] = round(elapsed, 3)
        conn_info["error"] = str(e)
        checks_failed += 1

    results["connection"] = conn_info

    if not json_output:
        print_section("🔐", "Connection & Auth")
        if conn_info["authenticated"]:
            print_kv("Status", c("green", "✓ Authenticated"))
            print_kv("Response Time", f'{conn_info["response_time_s"]:.3f}s')
            print_kv("Gateway", conn_info["gateway"])
            print_kv("Gateways Found", conn_info["gateways_found"])
        else:
            print_kv("Status", c("red", f'✘ Failed: {conn_info.get("error", "unknown")}'))
            print_kv("Response Time", f'{conn_info["response_time_s"]:.3f}s')

    if not conn_info["authenticated"]:
        results["checks"] = {"passed": checks_passed, "failed": checks_failed, "warnings": checks_warned}
        if json_output:
            print_json_output(results)
        else:
            print()
            print_error("Cannot continue diagnostics without authentication.")
        return

    # ── 3. CloudFront Edge ───────────────────────────────────────────

    edge_info = {"available": False}
    if hasattr(client, 'edge_tracker') and client.edge_tracker and client.edge_tracker.total_requests > 0:
        et = client.edge_tracker.snapshot()
        edge_info = {
            "available": True,
            "current_pop": et.get("current_pop"),
            "total_requests": et.get("total_cf_requests", 0),
            "cache_hit_rate": et.get("cache_hit_rate", "—"),
            "distribution_ids": (et.get("distribution_ids") or []),
            "edge_transitions": et.get("edge_transitions", 0),
        }
        checks_passed += 1
    else:
        edge_info["note"] = "No CloudFront data yet (too few API calls)"
        checks_warned += 1

    results["cloudfront"] = edge_info

    if not json_output:
        print_section("☁️", "CloudFront Edge")
        if edge_info["available"]:
            print_kv("Edge PoP", edge_info["current_pop"] or "—")
            print_kv("Requests", edge_info["total_requests"])
            print_kv("Cache Rate", edge_info["cache_hit_rate"])
            if edge_info["distribution_ids"]:
                print_kv("Distribution", ", ".join(edge_info["distribution_ids"]))
            if edge_info["edge_transitions"] > 0:
                print_kv("⚠ Transitions", edge_info["edge_transitions"])
        else:
            print_kv("Status", c("dim", edge_info.get("note", "Not available")))

    # ── 4. Device Info ───────────────────────────────────────────────

    device_info = {}
    try:
        res = await client.get_device_info()
        result = (res.get("result") or {})

        apower_list = (result.get("apowerList") or [])
        batteries = []
        for ap in apower_list:
            batteries.append({
                "serial": ap.get("id", "?"),
                "rated_power_w": ap.get("ratedPwr", 0),
                "capacity_wh": ap.get("rateBatCap", 0),
            })

        device_info = {
            "device_time": result.get("deviceTime"),
            "solar_flag": result.get("solarFlag", 0),
            "off_grid": result.get("offGirdFlag", 0),
            "v2l_enabled": result.get("v2lModeEnable", 0),
            "mppt_enabled": result.get("mpptEnFlag", 0),
            "total_capacity_kwh": result.get("totalCap", 0),
            "battery_count": len(apower_list),
            "batteries": batteries,
        }
        checks_passed += 1
    except Exception as e:
        device_info["error"] = str(e)
        checks_failed += 1

    results["device"] = device_info

    if not json_output:
        print_section("📟", "Device")
        if "error" in device_info:
            print_kv("Status", c("red", f'✘ {device_info["error"]}'))
        else:
            print_kv("Batteries", f'{device_info["battery_count"]} × aPower ({device_info["total_capacity_kwh"]} kWh total)')
            flags = []
            if device_info.get("solar_flag"):
                flags.append("Solar")
            if device_info.get("mppt_enabled"):
                flags.append("MPPT")
            if device_info.get("v2l_enabled"):
                flags.append("V2L")
            if device_info.get("off_grid"):
                flags.append("Off-Grid")
            print_kv("Features", ", ".join(flags) if flags else "None detected")

            for bat in (device_info.get("batteries") or []):
                sn = bat["serial"]
                sn_short = sn[-6:] if len(str(sn)) > 6 else sn
                print_kv(f"aPower {sn_short}", f'{bat["rated_power_w"]}W / {bat["capacity_wh"]}Wh')

    # ── 5. Phase Config + Gateway Detail ─────────────────────────────

    gateway_info = {}
    try:
        res = await client.get_device_composite_info()
        # Every nested lookup here uses `or {}` rather than a .get() default:
        # the API returns these keys PRESENT WITH A NULL VALUE on some
        # gateways, and .get(k, {}) hands back None in that case, not {}.
        # That crashed this whole section with "'NoneType' object has no
        # attribute 'get'" — DEF-DIAG-GATEWAY-NONE-GUARD.
        data = res.get("result") or {}
        solar_vo = data.get("solarHaveVo") or {}

        is_three_phase = solar_vo.get("isThreePhaseInstall", False)
        if is_three_phase:
            phase = "Three Phase (L1/L2/L3)"
        else:
            phase = "Single Phase (L1)"

        gw_detail = {}
        for g in gateways:
            if g.get("id") == client.gateway:
                from franklinwh_cloud.const import FRANKLINWH_MODELS, COUNTRY_ID
                hw_ver = int(g.get("sysHdVersion") or 0)
                model_info = FRANKLINWH_MODELS.get(hw_ver) or {}
                gw_detail = {
                    "name": g.get("name", "?"),
                    "model": model_info.get("model", f"HW v{hw_ver}"),
                    "sku": model_info.get("sku", "?"),
                    "firmware": g.get("version", "?"),
                    "protocol": g.get("protocolVer", "?"),
                    "country": COUNTRY_ID.get(g.get("countryId", 0), "Unknown"),
                    "timezone": g.get("zoneInfo", "?"),
                    "address": g.get("address", "?"),
                }
                break

        gateway_info = {
            "phase": phase,
            "three_phase_flag": is_three_phase,
            **gw_detail,
        }

        from franklinwh_cloud.const import CANONICAL_MODE_NAMES, RUN_STATUS
        rt = data.get("runtimeData") or {}
        work_mode = data.get("currentWorkMode") or 0
        run_status_code = rt.get("run_status") or 0

        gateway_info["operating_mode"] = CANONICAL_MODE_NAMES.get(work_mode, f"Unknown ({work_mode})")
        gateway_info["run_status"] = RUN_STATUS.get(int(run_status_code), f"Unknown ({run_status_code})")
        gateway_info["soc"] = rt.get("soc") or 0

        checks_passed += 1
    except Exception as e:
        gateway_info["error"] = str(e)
        checks_failed += 1

    results["gateway"] = gateway_info

    if not json_output:
        print_section("🏠", "Gateway")
        if "error" in gateway_info:
            print_kv("Status", c("red", f'✘ {gateway_info["error"]}'))
        else:
            if gateway_info.get("name"):
                print_kv("Name", gateway_info["name"])
            if gateway_info.get("model"):
                print_kv("Model", f'{gateway_info["model"]} ({gateway_info.get("sku", "?")})')
            if gateway_info.get("firmware"):
                print_kv("Firmware", gateway_info["firmware"])
            if gateway_info.get("country"):
                print_kv("Country", gateway_info["country"])
            if gateway_info.get("timezone"):
                print_kv("Timezone", gateway_info["timezone"])
            # device_time was collected at the Device step but never rendered.
            # Shown next to the zone it belongs with: the pair is what makes a
            # gateway's clock interpretable from another time zone.
            # See docs/TIME_AND_TIMEZONES.md.
            if device_info.get("device_time"):
                print_kv("Gateway Time", f'{device_info["device_time"]}'
                                         f'  ({gateway_info.get("timezone") or "zone unknown"})')

            phase_color = "cyan" if gateway_info.get("three_phase_flag") else "dim"
            print_kv("Phase Config", c(phase_color, gateway_info.get("phase", "Unknown")))

    # ── 5a. Software Versions ────────────────────────────────────────
    # Pull app/API version from siteinfo and software version from gateway

    version_info = {}
    try:
        site = await client.siteinfo()
        version_info["api_version"] = site.get("version")
    except Exception:
        pass

    # Software version from gateway list (already fetched in section 2)
    for g in gateways:
        if g.get("id") == client.gateway:
            version_info["software_version"] = g.get("softwareVersion", g.get("swVersion"))
            version_info["protocol_version"] = g.get("protocolVer")
            break

    results["versions"] = version_info

    if not json_output and version_info:
        print_section("📱", "Software Versions")
        if version_info.get("api_version"):
            print_kv("App/API Version", c("cyan", str(version_info["api_version"])))
        if version_info.get("software_version"):
            print_kv("aGate Software", version_info["software_version"])
        if gateway_info.get("firmware"):
            print_kv("aGate Firmware", gateway_info["firmware"])
        if version_info.get("protocol_version"):
            print_kv("Protocol", version_info["protocol_version"])

    # ── 5c. Solar Port Configuration ─────────────────────────────────

    if not json_output and "error" not in gateway_info:
        try:
            solar_vo = (data.get("solarHaveVo") or {})
            if solar_vo:
                solar_ports = []
                if solar_vo.get("installProximalsolar"):
                    solar_ports.append("Proximal Solar (AC-coupled)")
                if solar_vo.get("installPv1Port"):
                    solar_ports.append("PV1 Port (DC)")
                if solar_vo.get("installPv2Port"):
                    solar_ports.append("PV2 Port (DC)")
                if solar_vo.get("installApboxSolar"):
                    solar_ports.append("aPower Solar")
                if solar_vo.get("remoteSolarEn"):
                    solar_ports.append("Remote Solar")
                if solar_vo.get("mpptEnFlag"):
                    solar_ports.append("MPPT Enabled")

                print_section("☀️", "Solar Configuration")
                if solar_ports:
                    for port in solar_ports:
                        print_kv("Port", c("yellow", port))
                else:
                    print_kv("Ports", c("dim", "No solar ports detected"))

                # Additional solar details
                pv_cap = solar_vo.get("pvCapacity")
                if pv_cap:
                    print_kv("PV Capacity", f"{pv_cap} kW")
                off_grid = solar_vo.get("offGridFlag", 0)
                if off_grid:
                    reason = solar_vo.get("offGridReason", "Unknown")
                    print_kv("Off-Grid", c("red", f"YES (reason: {reason})"))
        except Exception:
            pass  # solar display is best-effort

    # ── 5d. Network Configuration (via MQTT) ─────────────────────────

    net_info = {}
    try:
        net_info = await client.get_network_info()
        checks_passed += 1
    except Exception as e:
        net_info["error"] = str(e)
        checks_warned += 1

    results["network"] = net_info

    # DEF-DIAG-NETTYPE-ENUM. This previously used a local bitmask-style table
    # (0=None, 1=WiFi, 2=Ethernet, 3=WiFi+Ethernet, ...) indexed with
    # currentNetType, which is POSITIONAL (1=Eth0, 2=Eth1, 3=WiFi, 4=4G). So a
    # gateway on WiFi (currentNetType 3) rendered as "WiFi+Ethernet". Wrong for
    # ids 1 and 3, coincidentally near-right for 2 and 4, which is how it
    # survived. Gotcha G2 in NETWORK_CONNECTIVITY_DESIGN.md: never mix the two
    # network enums. The bitmask table matched no field this code reads.
    #
    # Note the near-identical table in cli_commands/support.py is indexed with
    # runtimeData.connType, a THIRD encoding (0=4G, 1=WiFi, 2=Ethernet) — see
    # DEF-SUPPORT-CONNTYPE-ENUM. Do not unify them without checking the field.
    from franklinwh_cloud.const.devices import NETWORK_TYPES

    if not json_output:
        print_section("📶", "Network Configuration")
        if "error" in net_info:
            print_kv("Status", c("yellow", f'⚠ {net_info["error"]}'))
        else:
            net_type = net_info.get("currentNetType")
            print_kv("Active Network",
                     c("cyan", NETWORK_TYPES.get(net_type, f"Unknown ({net_type})")))

            aws = net_info.get("awsStatus", 0)
            aws_text = c("green", "● Connected") if aws else c("red", "○ Disconnected")
            print_kv("AWS/Cloud", aws_text)

            for iface, label in [("wifi", "WiFi"), ("eth0", "Ethernet 0"), ("eth1", "Ethernet 1")]:
                idata = (net_info.get(iface) or {})
                mac = idata.get("mac")
                if mac:
                    dhcp = c("green", "DHCP") if idata.get("dhcp") else c("dim", "Static")
                    ip = idata.get("ip", "—")
                    gw = idata.get("gateway", "—")
                    dns = idata.get("dns", "—")
                    print_kv(f"{label}", f'{mac}  {dhcp}  IP: {ip}  GW: {gw}  DNS: {dns}')

            op = (net_info.get("operator") or {})
            if op.get("mac"):
                rssi = op.get("rssi", "?")
                dns = op.get("dns", "—")
                # operatorRSSI is a 0-52 vendor scale, NOT dBm — gotcha G3.
                # DEF-DIAG-RSSI-DBM.
                print_kv("Cellular", f'{op["mac"]}  RSSI: {rssi}/52 (vendor scale)  DNS: {dns}')

    # ── 5e. Connectivity Overview (Deep Scan) ────────────────────────

    conn_overview = {}
    try:
        conn_overview = await client.get_connectivity_overview(deep_scan=True)
        checks_passed += 1
    except Exception as e:
        conn_overview["error"] = str(e)
        checks_warned += 1

    results["connectivity_overview"] = conn_overview

    # DEF-DIAG-BACKUP-FALSE-NEGATIVE — fallback viability is taken from
    # get_network_state(), which encodes the per-transport availability rule
    # that live data corrected twice (see NETWORK_CONNECTIVITY_DESIGN.md §3).
    # The previous derivation keyed on runtimeData signal, which reads 0.0 on
    # hardware where cellular is demonstrably available, and reported
    # "None viable" on a gateway holding a working 4G lifeline.
    net_state = None
    try:
        net_state = await client.get_network_state()
    except Exception as e:
        # Never make diag worse than it was: fall back to the legacy
        # derivation below rather than dropping the row entirely.
        results["network_state_error"] = str(e)
    if net_state is not None:
        results["network_state"] = net_state

    if not json_output:
        print_section("🌐", "Connectivity Overview")
        if "error" in conn_overview:
            print_kv("Status", c("yellow", f'⚠ {conn_overview["error"]}'))
        else:
            primary = (conn_overview.get("primary") or {})
            # "Active", never "Primary": the aGate selects its own transport and
            # 17 of 19 observed changes followed no command at all (gotcha G9).
            # Calling it "primary" implies a setting the user chose. There is
            # none. DEF-DIAG-PRIMARY-LINK-WORDING.
            print_kv("Active Link", primary.get("name"))
            print_kv("Device IP", primary.get("ip") or "—")
            print_kv("Network Gateway", primary.get("gateway") or "—")

            print_kv("Backup Links", _fallback_summary(net_state, conn_overview))

            sig = (conn_overview.get("signals") or {})
            if "wifi_signal" in sig:
                src = sig.get("wifi_signal_source")
                suffix = "" if src == "339" else c("dim", f"  (via {src})")
                print_kv("WiFi Signal", f"{sig.get('wifi_signal')}%{suffix}")
            # 4G is reported on a 0-52 vendor scale, not as a percentage
            # (DEF-DIAG-SIGNAL-SOURCE). Prefer the raw reading and only fall
            # back to the runtimeData percentage, which reads 0.0 on hardware
            # where the SIM is demonstrably active.
            raw = sig.get("mobile_signal_raw")
            if raw is not None:
                print_kv("4G/Mobile Signal", f"{raw}/52 (vendor scale)")
            elif "mobile_signal" in sig:
                print_kv("4G/Mobile Signal", f"{sig.get('mobile_signal')}%")

            # "Configured", not "connected" — the flag is an installer setting,
            # and a panel can be cabled while it reads 0.
            span = conn_overview.get("span_configured",
                                     conn_overview.get("span_connected", False))
            # "Active"/"Inactive" overclaimed: the flag says an installer
            # configured the integration, not that the panel is answering.
            span_text = (c("green", "● Configured") if span
                         else c("dim", "○ Not configured"))
            print_kv("SPAN Panel", span_text)

            modbus = conn_overview.get("modbus_tcp_502_open", False)
            modbus_text = c("green", "● Open") if modbus else c("red", "○ Closed/Blocked")
            print_kv("Local Modbus (502)", modbus_text)

    # ── 6. Power Snapshot ────────────────────────────────────────────

    power_info = {}
    t1 = time.monotonic()
    try:
        stats = await client.get_stats()
        api_time = round(time.monotonic() - t1, 3)
        cur = stats.current

        power_info = {
            "api_response_s": api_time,
            "solar_kw": cur.solar_production,
            "battery_kw": cur.battery_use,
            "battery_soc": cur.battery_soc,
            "grid_kw": cur.grid_use,
            "grid_status": cur.grid_connection_state.value,
            "home_load_kw": cur.home_load,
            "operating_mode": cur.work_mode_desc,
            "run_status": cur.run_status_desc,
        }
        checks_passed += 1
    except Exception as e:
        api_time = round(time.monotonic() - t1, 3)
        power_info["error"] = str(e)
        power_info["api_response_s"] = api_time
        checks_failed += 1

    results["power"] = power_info

    if not json_output:
        print_section("⚡", "Live Power")
        if "error" in power_info:
            print_kv("Status", c("red", f'✘ {power_info["error"]}'))
        else:
            print_kv("API Response", f'{power_info["api_response_s"]:.3f}s')
            print_kv("Solar", f'{power_info["solar_kw"]:.1f} kW')
            print_kv("Battery", f'{power_info["battery_kw"]:.1f} kW  (SoC: {power_info["battery_soc"]:.0f}%)')
            grid_color = "red" if power_info["grid_status"] == "Outage" else "green"
            print_kv("Grid", f'{power_info["grid_kw"]:.1f} kW  ({c(grid_color, power_info["grid_status"])})')
            print_kv("Home", f'{power_info["home_load_kw"]:.1f} kW')
            print_kv("Mode", power_info["operating_mode"])
            print_kv("Run Status", power_info["run_status"])
            
            print_section("🔧", "System Relays")

            # Firmware relay encoding: 1 = OPEN, 0 = CLOSED
            def fmt_relay(val):
                return c("dim", "○ OPEN") if val else c("green", "● CLOSED")

            # Primary relays — sourced from runtimeData.main_sw[] via get_stats()
            # main_sw order: [0]=Grid, [1]=Generator, [2]=Solar
            print_kv("Grid Relay", fmt_relay(cur.grid_relay1))
            print_kv("Generator Relay", fmt_relay(cur.generator_relay))
            print_kv("Solar PV Relay", fmt_relay(cur.solar_relay1))

            # Extended relays — require an explicit get_power_info() (cmdType 211) call.
            # Fetched here once since diag is a one-shot command, not a polling loop.
            try:
                pwr = await client.get_power_info()
                ext_relay_defs = [
                    ("Grid Relay 2",      pwr.get("gridRelay2")),
                    ("Black Start Relay", pwr.get("blackStartRelay")),
                    ("PV Relay 2",        pwr.get("pvRelay2")),
                    ("BFPV/aPBox Relay",  pwr.get("BFPVApboxRelay")),
                ]
                for label, val in ext_relay_defs:
                    if val is not None:
                        print_kv(label, fmt_relay(val))
            except Exception:
                pass  # Extended relay data is best-effort in diag

    # ── 7. API Health ────────────────────────────────────────────────

    metrics = client.get_metrics()
    api_health = {
        "total_calls": metrics["total_api_calls"],
        "avg_response_s": metrics["avg_response_time_s"],
        "min_response_s": metrics["min_response_time_s"],
        "max_response_s": metrics["max_response_time_s"],
        "total_errors": metrics["total_errors"],
        "total_rate_limits": metrics["total_rate_limits"],
        "retry_count": metrics["retry_count"],
        "uptime_s": metrics["uptime_s"],
        "endpoints_hit": len(metrics["calls_by_endpoint"]),
    }

    if client.rate_limiter:
        rl = client.rate_limiter.snapshot()
        api_health["rate_limiter"] = {
            "calls_last_minute": rl["calls_last_minute"],
            "limit_per_minute": rl["limit_per_minute"],
            "calls_today": rl["calls_today"],
            "remaining_daily": rl["remaining_daily"],
            "is_throttled": rl["is_throttled"],
        }

    if metrics["total_errors"] > 0:
        checks_warned += 1
    else:
        checks_passed += 1

    results["api_health"] = api_health

    if not json_output:
        print_section("📈", "API Health")
        print_kv("Total Calls", api_health["total_calls"])
        print_kv("Avg / Min / Max",
                 f'{api_health["avg_response_s"]:.3f}s / '
                 f'{api_health["min_response_s"]:.3f}s / '
                 f'{api_health["max_response_s"]:.3f}s')
        print_kv("Endpoints Hit", api_health["endpoints_hit"])

        err_color = "green" if api_health["total_errors"] == 0 else "yellow"
        print_kv("Errors", c(err_color, str(api_health["total_errors"])))

        if api_health["total_rate_limits"] > 0:
            print_kv("⚠ Rate Limits", api_health["total_rate_limits"])
        if api_health["retry_count"] > 0:
            print_kv("Retries", api_health["retry_count"])

        if "rate_limiter" in api_health:
            rl = api_health["rate_limiter"]
            throttle = c("red", "⚠ THROTTLED") if rl["is_throttled"] else c("green", "OK")
            print_kv("Rate Limit", f'{rl["calls_last_minute"]}/{rl["limit_per_minute"]} per min  {throttle}')

    # ── 8. Summary ───────────────────────────────────────────────────

    results["checks"] = {
        "passed": checks_passed,
        "failed": checks_failed,
        "warnings": checks_warned,
    }

    if json_output:
        print_json_output(results)
    else:
        print_section("📋", "Summary")
        total = checks_passed + checks_failed + checks_warned
        print_kv("Checks", f"{total} total")
        print_kv("Passed", c("green", str(checks_passed)))
        if checks_failed > 0:
            print_kv("Failed", c("red", str(checks_failed)))
        if checks_warned > 0:
            print_kv("Warnings", c("yellow", str(checks_warned)))

        if checks_failed == 0:
            print()
            print_success("All diagnostic checks passed.")
        else:
            print()
            print_error(f"{checks_failed} check(s) failed — see details above.")
        print()
