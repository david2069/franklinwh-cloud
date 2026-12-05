"""Operating mode set/get API methods.

Provides set_mode, get_mode, update_soc, and get_mode_info for controlling
the FranklinWH aGate operating mode via the Cloud API.

API URL parameter reference (from richo/franklinwh-python original):
    Time-Of-Use:        currendId=9322&gatewayId=___&lang=EN_US&oldIndex=3&soc=15&stromEn=1&workMode=1
    Self Consumption:   currendId=9323&gatewayId=___&lang=EN_US&oldIndex=2&soc=20&stromEn=1&workMode=2
    Emergency Backup:   currendId=9324&gatewayId=___&lang=EN_US&oldIndex=1&soc=100&stromEn=1&workMode=3
"""

import asyncio
import logging
from datetime import datetime, timedelta

from franklinwh_cloud.const import (
    RUN_STATUS, OPERATING_MODES, workModeType,
    TIME_OF_USE, SELF_CONSUMPTION, EMERGENCY_BACKUP,
    SMART_ENERGY_DISPATCH, MODE_SMART_ENERGY_DISPATCH,
    MODE_MAP, CANONICAL_MODE_NAMES,
)
from franklinwh_cloud.exceptions import InvalidOperatingMode, InvalidOperatingModeOption

from franklinwh_cloud.log_redaction import _mask_serial, _redact_url

# set_mode(7): how long to wait for the best-effort notify_ai_cache() call.
NOTIFY_AI_CACHE_WAIT_S = 15.0

logger = logging.getLogger("franklinwh_cloud")


class ModesMixin:
    """Operating mode control — set_mode, get_mode, update_soc, get_mode_info.

    Controls the FranklinWH aGate operating mode via the Cloud API.
    Three modes are supported:

        1 = Time-Of-Use (TOU)        — schedule-based battery dispatch
        2 = Self Consumption          — maximise solar self-consumption
        3 = Emergency Backup          — reserve battery for grid outages

    Each mode has a currendId (TOU list entry ID), workMode, oldIndex, and SOC setpoint.
    The API endpoint is ``hes-gateway/terminal/tou/updateTouModeV2``.
    """

    async def set_mode(self, requestedOperatingMode, requestedSOC=None, reqbackupForeverFlag=None, reqnextWorkMode=None, reqdurationMinutes=None, *, composite_hint: dict | None = None):
        """Set the Operating Work Mode.

        Switch from current to requestedOperatingMode value.

        Parameters
        ----------
        requestedOperatingMode : int or str
            The requested operating mode:
                1 = Time-Of-Use
                2 = Self Consumption
                3 = Emergency Backup
                7 = Smart Energy Dispatch ("Energy Optimiser" in the AU app).
                    Aliases: 'smart_energy_dispatch', 'smart_dispatch',
                    'sed', 'energy_optimiser', 'energy_optimizer'.
                    Only on gateways that accepted the in-app invitation; if
                    the gateway's mode list has no workMode 7 entry this
                    raises InvalidOperatingModeOption. It also raises if that
                    entry has sdCanEnable == False (ASSUMED to mean the
                    backend refuses; only True has been seen). The owner
                    reports the mode needs tariff rates for every period
                    (ASSUMED, not captured). Like the app, this calls
                    notify_ai_cache() first, best effort, waiting at most
                    15 s (NOTIFY_AI_CACHE_WAIT_S) for it.
                    CONFIRMED request shape: 1 app capture, 2026-12-03.

            Extended TOU aliases (all map to mode 1 internally):
                'tou_battery_import' — Force battery to import from grid
                'tou_battery_export' — Force battery to export to grid
                'tou_custom'         — Pre-defined custom TOU schedules
                'tou_json'           — User-defined TOU schedule as JSON payload

        TOU and Self-Consumption modes:
        ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
        requestedSOC : int, optional
            Change reserved State of Charge percentage (0-100).
            If not specified, the existing SOC value is retained.
            Accepts: int, str digits, str with '%' suffix, None.

        Emergency Backup mode only:
        ~~~~~~~~~~~~~~~~~~~~~~~~~~~
        reqbackupForeverFlag : int, optional
            1 = until changed (the default when omitted).
            0 = timed; the app used it for 30–60 minutes.
            2 = timed; the app used it for whole days (1440, 4320).
            Meanings INFERRED from 13 app captures (2025-08 to 2026-01);
            whether the server cares which timed flag is used is unknown.
            Ignored for other modes (the app never sends it for them).
        reqnextWorkMode : int, optional
            The mode after a timed backup ends: 1 = Time-Of-Use,
            2 = Self Consumption (default; the only value seen).
        reqdurationMinutes : int (required for flags 0 and 2, refused for 1)
            30–4320. The server refuses under 30 ("Backup timing requires a
            minimum of 30 minutes.", 1 capture); 4320 is the app's largest
            sample, so the ceiling is ASSUMED.

        Emergency Backup sends gatewayId, currendId, electricityType,
        oldIndex, workMode, backupForeverFlag, nextWorkMode and, if timed,
        durationMinute: the app's shape in 11 of 13 captures. No soc or
        stromEn. Plan: docs/SET_MODE_APP_PARAMS_PLAN.md.

        composite_hint : dict | None, optional
            Raw response dict from a recent ``get_device_composite_info()`` call
            (the full dict including ``code``, ``result``, ``message`` keys).
            When provided, the function skips its own ``get_device_composite_info()``
            REST GET and uses this data directly — eliminating a redundant round-trip
            when the caller already holds fresh composite data (e.g. from ``get_stats()``
            or a shared poll cycle). Default ``None`` preserves original behaviour.

        Returns
        -------
        bool
            True if the cloud accepted the switch (code 200, or 176 =
            queued for an offline gateway), False otherwise. The raw reply
            is kept in ``self.last_set_mode_response``, e.g. for the
            refusal message. Accepted is not confirmed: read the mode
            back to confirm.

        Note
        ----
        In theory only the target mode is really needed for TOU or
        Self-Consumption. Emergency Backup requires additional params
        to control duration and what happens after backup ends.
        """
        logger.debug(f"set_mode: Requested Operating Mode: {requestedOperatingMode}, Reserve SOC: {requestedSOC}, Backup Forever Flag: {reqbackupForeverFlag}, Next Work Mode: {reqnextWorkMode}, Duration Minutes: {reqdurationMinutes}")
        validate_mode = str(requestedOperatingMode).lower().replace(' ', '_').replace('-', '_')
        tou_mode = None

        # These are custom aliases for TOU mode — they all map to the same working mode
        #   tou_battery_import | Force battery to import from grid (if configured)
        #   tou_battery_export | Force battery to export to grid (if configured)
        #   tou_custom         | Pre-defined custom TOU schedules built-in to set_tou_schedule()
        #   tou_json           | User-defined TOU schedule provided as JSON payload
        logger.debug(f"set_mode: Validating requested Operating Mode: {validate_mode}")
        match validate_mode:
            case "tou_battery_import" | "tou_battery_export" | "tou_custom" | "tou_json":
                requestedOperatingMode = TIME_OF_USE
                tou_mode = validate_mode
            case "1" | "time_of_use" | "timeofuse" | "tou":
                requestedOperatingMode = TIME_OF_USE
                tou_mode = validate_mode
            case "2" | "self_consumption" | "selfconsumption" | "self":
                requestedOperatingMode = SELF_CONSUMPTION
            case "3" | "emergency_backup" | "emergencybackup" | "emergency" | "backup":
                requestedOperatingMode = EMERGENCY_BACKUP
                if reqnextWorkMode is None:
                    reqnextWorkMode = SELF_CONSUMPTION
                try:
                    reqnextWorkMode = int(reqnextWorkMode)
                except (TypeError, ValueError):
                    pass
                if reqnextWorkMode not in [TIME_OF_USE, SELF_CONSUMPTION]:
                    raise InvalidOperatingMode(f"Emergency Backup Next Working Mode must be TIME_OF_USE or SELF_CONSUMPTION and NOT: {reqnextWorkMode}")
                if reqbackupForeverFlag is None:
                    reqbackupForeverFlag = 1
                if str(reqbackupForeverFlag) not in ("0", "1", "2"):
                    raise InvalidOperatingModeOption(f"Invalid for this mode: backupForeverFlag requested: '{reqbackupForeverFlag}'. Must be 1 (until changed), 0 or 2 (timed)")
                reqbackupForeverFlag = int(reqbackupForeverFlag)
                if reqbackupForeverFlag == 1:
                    if reqdurationMinutes is not None:
                        raise InvalidOperatingModeOption("Invalid for this mode: backupForeverFlag 1 (until changed) takes no durationMinutes")
                else:
                    if reqdurationMinutes is None:
                        raise InvalidOperatingModeOption(f"Invalid for this mode: backupForeverFlag {reqbackupForeverFlag} (timed) needs durationMinutes")
                    reqdurationMinutes = int(reqdurationMinutes)
                    if reqdurationMinutes < 30 or reqdurationMinutes > 4320:
                        raise InvalidOperatingModeOption(f"Invalid for this mode: durationMinutes requested: '{reqdurationMinutes}'. Duration must be >= 30 and <= 4320 minutes")
            case "7" | "smart_energy_dispatch" | "smartenergydispatch" | "smart_dispatch" | "sed" | "energy_optimiser" | "energy_optimizer":
                requestedOperatingMode = SMART_ENERGY_DISPATCH
            case _:
                raise InvalidOperatingMode(f"Invalid mode requested: {requestedOperatingMode}")

        if requestedSOC and (requestedOperatingMode != EMERGENCY_BACKUP):
            match requestedSOC:
                case None | 'NONE' | '':
                    requestedSOC = None
                case str() as soc_str if soc_str.endswith('%'):
                    requestedSOC = soc_str.rstrip('%')
                case str() as soc_str if soc_str.isdigit():
                    requestedSOC = soc_str
                case int() as soc_int:
                    requestedSOC = soc_int
                case _:
                    raise InvalidOperatingModeOption(f"Invalid reserve SOC value requested: {requestedSOC}")

        logger.debug(f"set_mode: Validated requested Operating Mode: {requestedOperatingMode}, Reserve SOC: {requestedSOC}, Backup Forever Flag: {reqbackupForeverFlag}, Next Work Mode: {reqnextWorkMode}, Duration Minutes: {reqdurationMinutes}")
        logger.debug(f"set_mode: lookup MODE_MAP for {requestedOperatingMode} {MODE_MAP.get(requestedOperatingMode)}")

        # ── Composite info — use hint if caller already holds fresh data ──────
        if composite_hint is not None:
            logger.debug("set_mode: using composite_hint (skipping getDeviceCompositeInfo REST GET)")
            res = composite_hint
        else:
            logger.debug(f"set_mode: calling get_device_composite_info to get TOU details and map target mode: {requestedOperatingMode}")
            res = await self.get_device_composite_info()
        if res['code'] != 200:
            assert res['code'] == 200, f"set_mode: Error: getDeviceCompositeInfo: {res['code']}: {res['message']} "
        logger.debug("set_mode: getDeviceCompositeInfo successful response")

        valid = str(res["result"]["valid"])
        currentWorkMode = str(res["result"]["currentWorkMode"])
        logger.debug(f"set_mode: currentWorkMode={currentWorkMode}")
        electricityType = 1
        deviceStatus = str(res["result"]["deviceStatus"])
        logger.debug(f"set_mode: deviceStatus={deviceStatus}, valid={valid}")

        if int(deviceStatus) != 1:
            logger.warning(f"set_mode: aGate {_mask_serial(self.gateway)} deviceStatus is not Normal (1) - current deviceStatus={deviceStatus}")

        runMode = str(res["result"]["runtimeData"]["mode"])

        tou_res = await self.get_gateway_tou_list()
        logger.debug("set_mode: getGatewayTouListV2 successful response")
        currendId = tou_res["result"]["currendId"]
        modeDetails = tou_res["result"]["list"]
        logger.debug(f"set_mode: search for requestedOperatingMode = {requestedOperatingMode} == getGatewayTouListV2() result/list/workMode")
        touList = list(filter(lambda x: x["workMode"] == int(requestedOperatingMode), modeDetails))
        logger.debug(f"set_mode: Found target mode {requestedOperatingMode} in workMode in touList = {touList}")
        if touList:
            touId = touList[0]["id"]
            logger.debug(f"set_mode: touId={touId}, workMode={touList[0]['workMode']}")
            workMode = touList[0]["workMode"]
            oldIndex = touList[0]["oldIndex"]
            name = touList[0]["name"]
            current_soc = touList[0]["soc"]
            editSocFlag = touList[0]["editSocFlag"]
            electricityType = touList[0]["electricityType"]
            maxSoc = touList[0]["maxSoc"]
            minSoc = touList[0]["minSoc"]
            logger.debug(f"set_mode: Retrieved operating mode details for currendId={currendId}: workMode={workMode}, oldIndex={oldIndex}, name={name}, soc={current_soc}, editSocFlag={editSocFlag}, electricityType={electricityType}, maxSoc={maxSoc}, minSoc={minSoc}")
        else:
            mesg = f"set_mode: Error: requestedOperatingMode={requestedOperatingMode} was NOT found in result list"
            if requestedOperatingMode == SMART_ENERGY_DISPATCH:
                mesg += " (Smart Energy Dispatch appears only after the in-app invitation is accepted)"
            raise InvalidOperatingModeOption(mesg)

        if requestedOperatingMode == SMART_ENERGY_DISPATCH:
            # ASSUMED: sdCanEnable False means the backend refuses mode 7. Only
            # True has been seen (1 capture), so only an explicit False blocks.
            if touList[0].get("sdCanEnable") is False:
                reason = touList[0].get("sdDisableReason") or "no reason given"
                raise InvalidOperatingModeOption(
                    f"set_mode: Smart Energy Dispatch cannot be enabled on this gateway: {reason}"
                )
            # The app warms the AI cache 15 s before switching (1 capture). Whether
            # the switch needs it is unknown, so a failure here doesn't stop it.
            # Waited on for at most NOTIFY_AI_CACHE_WAIT_S: in 172 app calls, 152
            # of 163 successes took <= 15 s; the 9 failures took ~30 s each.
            try:
                await asyncio.wait_for(self.notify_ai_cache(), NOTIFY_AI_CACHE_WAIT_S)
            except Exception as exc:
                logger.info(f"set_mode: notify_ai_cache failed before Smart Energy Dispatch switch (switching anyway): {exc}")

        tariffSettingFlag = tou_res["result"]["tariffSettingFlag"]
        touSendStatus = tou_res["result"]["touSendStatus"]
        if tariffSettingFlag:
            logger.info(f"set_mode: aGate {_mask_serial(self.gateway)} has tariffSettingFlag enabled - current tariffSettingFlag={tariffSettingFlag}")
        if touSendStatus:
            logger.info(f"set_mode: aGate {_mask_serial(self.gateway)} has touSendStatus enabled - current touSendStatus={touSendStatus}")
        stopMode = tou_res["result"]["stopMode"]
        if stopMode:
            logger.warning(f"set_mode: aGate {_mask_serial(self.gateway)} is in Stop Mode - current stopMode={stopMode}")

        url = self.url_base + "hes-gateway/terminal/tou/updateTouModeV2"
        url = url + f"?gatewayId={self.gateway}"
        # TouId may natively be None if the gateway has never saved a Time-of-Use profile structurally.
        # It must NOT be decoupled from the URL otherwise Spring Boot rejects the route entirely.
        safe_tou_id = touId if touId is not None else 0
        url = url + f"&currendId={safe_tou_id}"

        logger.debug(f"set_mode: Preparing to switch operating mode to {requestedOperatingMode} for aGate {_mask_serial(self.gateway)}")
        safe_elec = electricityType if electricityType is not None else 1

        if requestedOperatingMode == EMERGENCY_BACKUP:
            # The app's shape in 11/13 captures: no soc, no stromEn.
            url = url + f"&electricityType={safe_elec}"
            url = url + "&oldIndex=1"
            url = url + f"&workMode={requestedOperatingMode}"
            url = url + f"&backupForeverFlag={reqbackupForeverFlag}"
            url = url + f"&nextWorkMode={reqnextWorkMode}"
            if reqbackupForeverFlag != 1:
                url = url + f"&durationMinute={reqdurationMinutes}"
            oldIndex = 1
        else:
            # Modes 1, 2, 7: the app sends no backupForeverFlag (52/52).
            if requestedSOC is None:
                soc = int(current_soc) if current_soc is not None else None
            else:
                soc = int(requestedSOC)
            if soc is None:
                soc = 20
            url = url + f"&soc={soc}"

            if requestedOperatingMode == TIME_OF_USE:
                oldIndex = 3
            if requestedOperatingMode == SELF_CONSUMPTION:
                oldIndex = 2
            url = url + f"&oldIndex={oldIndex}"
            url = url + f"&workMode={requestedOperatingMode}"

            res = await self.get_storm_settings()
            enableStorm = res["result"].get("enableStorm")
            safe_storm = enableStorm if enableStorm is not None else 1
            url = url + f"&stromEn={safe_storm}"
            url = url + f"&electricityType={safe_elec}"

        if requestedOperatingMode == SMART_ENERGY_DISPATCH:
            mode_name = name or MODE_SMART_ENERGY_DISPATCH
        else:
            mode_name = MODE_MAP.get(requestedOperatingMode, f"Unknown Mode {requestedOperatingMode}")
        logger.debug(f"set_mode: *switching operating work mode to '{mode_name}' currendId={currendId} oldIndex={oldIndex}  for aGate {_mask_serial(self.gateway)}")
        logger.debug(f"set_mode: POST URL = {_redact_url(url)}")

        res = await self._post(url, payload=None)
        # The raw reply, so a caller can show why a switch was refused
        # (set_mode itself still returns a bool).
        self.last_set_mode_response = res
        res_code = res.get('code')
        
        if res_code in (200, 176):
            result = True
            if res_code == 176:
                logger.warning(f"set_mode: Mode '{mode_name}' queued for offline sync (code 176) for aGate {_mask_serial(self.gateway)}")
            else:
                logger.debug(f"set_mode: Successfully switched operating mode to '{mode_name}' for aGate {_mask_serial(self.gateway)}")
        else:
            logger.info(f"set_mode: failed switched operating mode to '{mode_name}' currendId={currendId} oldIndex={oldIndex} for aGate {_mask_serial(self.gateway)}: {res}")
            result = False

        return result

    async def get_mode(self, requestedMode=None, *, composite_hint: dict | None = None):
        """Return the current or requested operating mode details.

        Calls two required APIs (composite info + TOU list) and one optional
        (unread count).  Returns a flat dict consumed by CLI mode command.

        Parameters
        ----------
        requestedMode : int, optional
            Mode to query. If None, returns current mode details.
        composite_hint : dict | None, optional
            Raw response dict from a recent ``get_device_composite_info()`` call
            (the full dict including ``code``, ``result``, ``message`` keys).
            When provided, the function skips its own ``get_device_composite_info()``
            REST GET and uses this data directly — eliminating a redundant round-trip
            when the caller already holds fresh composite data (e.g. from a shared
            poll cycle with ``get_stats()``). Default ``None`` preserves original behaviour.

        Returns
        -------
        dict
            Mode details including workMode, soc, run_status, deviceStatus, etc.
            On failure returns dict with 'error' key.
        """
        # ── Step 1: Composite info — use hint if caller already holds fresh data ──
        try:
            if composite_hint is not None:
                logger.debug("get_mode: using composite_hint (skipping getDeviceCompositeInfo REST GET)")
                composite = composite_hint
            else:
                composite = await self.get_device_composite_info()
        except Exception as exc:
            logger.error(f"get_mode: get_device_composite_info failed: {exc}")
            return {"error": f"Failed to get composite info: {exc}"}

        composite_result = composite.get("result")
        if not composite_result:
            return {"error": f"Composite info returned no result (code={composite.get('code')})"}

        runtime = (composite_result.get("runtimeData") or {})
        current_work_mode = int(composite_result.get("currentWorkMode", 0))
        target_mode = int(requestedMode) if requestedMode is not None else current_work_mode

        device_status = composite_result.get("deviceStatus")
        valid = str(composite_result.get("valid", ""))
        run_status = int(runtime.get("run_status", 0) or 0)
        run_desc = RUN_STATUS.get(run_status, f"Unknown run_status value = {run_status}")
        report_type = str(runtime.get("report_type", ""))
        run_mode = str(runtime.get("mode", ""))

        # Alarms — operate on original list, never stringify
        alarm_list = composite_result.get("currentAlarmVOList") or []
        alarms_count = sum(
            1 for obj in alarm_list
            if isinstance(obj, dict) and obj.get("id") is not None
        )

        # Off-grid state
        solar_have_vo = (composite_result.get("solarHaveVo") or {})
        off_grid_reason = solar_have_vo.get(
            "offGridReason", runtime.get("offgridreason", 0)
        )

        logger.debug(
            f"get_mode: aGate {_mask_serial(self.gateway)} currentWorkMode={current_work_mode} "
            f"({OPERATING_MODES.get(current_work_mode)}), targetMode={target_mode}, "
            f"run_status={run_status} ({run_desc}), deviceStatus={device_status}"
        )

        # ── Step 2: TOU list (required — contains mode SoC details) ──
        try:
            tou_res = await self.get_gateway_tou_list()
        except Exception as exc:
            logger.error(f"get_mode: get_gateway_tou_list failed: {exc}")
            return {"error": f"Failed to get TOU list: {exc}"}

        if not tou_res or tou_res.get("code") != 200:
            return {"error": f"TOU list returned error (code={tou_res.get('code') if tou_res else 'None'})"}

        tou_result = tou_res["result"]
        tou_list = (tou_result.get("list") or [])

        # Find the matching mode entry
        mode_entry = next(
            (x for x in tou_list if x["workMode"] == target_mode), None
        )
        if not mode_entry:
            logger.error(f"get_mode: target mode {target_mode} not found in TOU list")
            return {"error": f"Mode {target_mode} ({OPERATING_MODES.get(target_mode, '?')}) not found in TOU list"}

        work_mode = mode_entry["workMode"]
        old_index = mode_entry["oldIndex"]
        current_soc = mode_entry["soc"]
        edit_soc_flag = mode_entry["editSocFlag"]
        electricity_type = mode_entry["electricityType"]
        max_soc = mode_entry["maxSoc"]
        min_soc = mode_entry["minSoc"]

        logger.debug(
            f"get_mode: matched mode: workMode={work_mode}, oldIndex={old_index}, "
            f"soc={current_soc}, editSocFlag={edit_soc_flag}, "
            f"maxSoc={max_soc}, minSoc={min_soc}"
        )

        # ── Step 3: Unread count (optional — never crash if it fails) ─
        unread_msg_count = None
        try:
            unread_res = await self.get_unread_count()
            unread_msg_count = unread_res.get("result", 0)
        except Exception as exc:
            logger.warning(f"get_mode: get_unread_count failed (non-fatal): {exc}")

        # ── Step 4: Mode-specific data ────────────────────────────────
        mode_specific = {}
        if work_mode == workModeType.TIME_OF_USE.value:
            try:
                tou_schedule = await self.get_tou_info(1)
                mode_specific["touScheduleList"] = tou_schedule
            except Exception as exc:
                logger.warning(f"get_mode: get_tou_info failed (non-fatal): {exc}")
            mode_specific["touAlertMessage"] = str(tou_result.get("touAlertMessage", ""))
            mode_specific["touSendStatus"] = str(tou_result.get("touSendStatus", ""))

        elif work_mode == workModeType.EMERGENCY_BACKUP.value:
            mode_specific["backupForeverFlag"] = str(tou_result.get("backupForeverFlag", ""))
            mode_specific["oldIndex"] = old_index
            mode_specific["nextWorkMode"] = str(tou_result.get("nextWorkMode", ""))
            # Duration calculation
            timer_end = str(tou_result.get("timerEndTime", "00:00:00.000000"))
            timer_start = str(tou_result.get("timerStartTime", "00:00:00.000000"))
            if timer_end != "00:00:00.000000" and timer_start != "00:00:00.000000":
                try:
                    end_dt = datetime.strptime(timer_end.split(".")[0], "%H:%M:%S")
                    start_dt = datetime.strptime(timer_start.split(".")[0], "%H:%M:%S")
                    mode_specific["durationMinute"] = str(end_dt - start_dt)
                except ValueError:
                    mode_specific["durationMinute"] = "0"
            else:
                mode_specific["durationMinute"] = "0"

        # ── Step 5: Build return dict ─────────────────────────────────
        results = {
            "currendId": mode_entry["id"],
            "workMode": work_mode,
            "modeName": mode_entry.get("name", MODE_MAP.get(work_mode, f"Unknown Mode {work_mode}")),
            "name": mode_entry.get("name", OPERATING_MODES.get(work_mode, f"Mode {work_mode}")),
            "soc": current_soc,
            "minSoc": min_soc,
            "maxSoc": max_soc,
            "run_status": run_status,
            "run_desc": run_desc,
            "electricityType": electricity_type,
            "deviceStatus": device_status,
            "valid": valid,
            "unreadMsgCount": unread_msg_count,
            "alarmsCount": alarms_count,
            "currentAlarmVOList": alarm_list if alarm_list else None,
            "report_type": report_type,
            "offgridState": off_grid_reason,
            "editSocFlag": edit_soc_flag,
        }
        results.update(mode_specific)

        logger.debug("get_mode: successfully returned results")
        return results

    async def update_soc(self, requestedSOC=0, workMode=0, electricityType=1):
        """Update the State of Charge (SOC) setpoint.

        https://www.franklinwh.com/support/overview/backup-reserve/

        Parameters
        ----------
        requestedSOC : int
            Reserved SOC percentage
        workMode : int
            Operating work mode to apply to
        electricityType : int
            Power source type code
        """
        url = self.url_base + "hes-gateway/terminal/tou/updateSocV2"
        params = {"workMode": workMode, "electricityType": electricityType, "soc": requestedSOC}
        data = await self._post(url, None, params=params)
        return data

    async def get_mode_info(self, requested_work_mode=1):
        """Get mode data for the specified operating working mode.

        Parameters
        ----------
        requested_work_mode : int
            Working mode to query (1=TOU, 2=Self, 3=Emergency)
        """
        data = await self.get_gateway_tou_list()
        active_current_id = data["result"]["currendId"]
        tou_list = data["result"]["list"]
        found = [x for x in tou_list if x["workMode"] == int(requested_work_mode)]
        return found

    async def get_all_mode_soc(self):
        """Return reserve SoC details for all operating modes.

        Calls ``getGatewayTouListV2`` and extracts the SoC configuration
        for each mode in the gateway's list (Time-of-Use, Self-Consumption,
        Emergency Backup, and Smart Energy Dispatch where enrolled).
        ``name`` is the gateway's own name, stripped.

        Returns
        -------
        list[dict]
            One entry per mode with keys:
            ``workMode``, ``name``, ``soc``, ``minSoc``, ``maxSoc``,
            ``editSocFlag``, ``active``.
        """
        data = await self.get_gateway_tou_list()
        current_id = data["result"]["currendId"]
        tou_list = (data["result"].get("list") or [])
        results = []
        for entry in tou_list:
            wm = entry.get("workMode")
            results.append({
                "workMode": wm,
                # The gateway's name can carry a trailing space ("Time-of-Use "
                # seen live 2026-12-05); strip it, as get_available_modes() does.
                "name": (entry.get("name") or "").strip()
                        or CANONICAL_MODE_NAMES.get(wm, f"Mode {wm}"),
                "soc": entry.get("soc", 0),
                "minSoc": entry.get("minSoc", 0),
                "maxSoc": entry.get("maxSoc", 100),
                "editSocFlag": entry.get("editSocFlag", 0),
                "active": entry.get("id") == int(current_id),
            })
        return results

    async def get_operating_mode_name(self, work_mode: int) -> str:
        """Get the canonical name for a working mode.

        Returns the static canonical name from ``CANONICAL_MODE_NAMES`` to
        guarantee a stable, client-safe value regardless of dealer
        customisation on the gateway side. Never makes an API call.

        Using the gateway's own names here (FEAT-MODE-DYNAMIC-LIST) stays
        ON HOLD; see ``DEF-DYNAMIC-MODE-REVERT``. For the gateway's own list
        and names, call :meth:`get_available_modes`.

        Parameters
        ----------
        work_mode : int
            The integer ID of the operating mode (1, 2, 3, 7)

        Returns
        -------
        str
            Canonical mode name: "Time-Of-Use", "Self-Consumption",
            "Emergency Backup" or "Smart Energy Dispatch" (7, fixes
            DEF-STATS-MODE-7-UNNAMED). Falls back to "Mode {N}" for unknown IDs.
        """
        return CANONICAL_MODE_NAMES.get(work_mode, f"Mode {work_mode}")

    async def get_available_modes(self):
        """List the operating modes this gateway offers, from its own list.

        One ``getGatewayTouListV2`` call. Returns one dict per entry in the
        gateway's list and never adds modes the list lacks, so Smart Energy
        Dispatch (workMode 7) appears only on a gateway that has it.

        Each dict has ``workMode``, ``canonicalName`` (static, from
        ``CANONICAL_MODE_NAMES``; compare against this), ``name`` (the
        gateway's own display name, stripped; may be dealer-customised, so
        display only), ``soc``, ``minSoc``, ``maxSoc``, ``editSocFlag`` and
        ``active``. The workMode 7 entry also carries ``sdCanEnable``,
        ``sdDisableReason`` and ``sdLearningDay`` exactly as received
        (CONFIRMED keys, 33/33 responses in one capture session, app 2.26.1,
        2026-12-03).

        Not called by ``get_stats()`` or any polling path
        (DEF-DYNAMIC-MODE-REVERT).

        Returns
        -------
        list[dict]
        """
        data = await self.get_gateway_tou_list()
        result = (data or {}).get("result") or {}
        current_id = result.get("currendId")
        modes = []
        for entry in result.get("list") or []:
            wm = entry.get("workMode")
            mode = {
                "workMode": wm,
                "canonicalName": CANONICAL_MODE_NAMES.get(wm, f"Mode {wm}"),
                "name": (entry.get("name") or "").strip()
                        or CANONICAL_MODE_NAMES.get(wm, f"Mode {wm}"),
                "soc": entry.get("soc"),
                "minSoc": entry.get("minSoc"),
                "maxSoc": entry.get("maxSoc"),
                "editSocFlag": entry.get("editSocFlag"),
                "active": current_id is not None and str(entry.get("id")) == str(current_id),
            }
            if wm == SMART_ENERGY_DISPATCH:
                for key in ("sdCanEnable", "sdDisableReason", "sdLearningDay"):
                    mode[key] = entry.get(key)
            modes.append(mode)
        return modes

    async def get_smart_energy_dispatch_status(self, modes=None):
        """Report whether this gateway is enrolled in Smart Energy Dispatch.

        ``enrolled`` means the gateway's mode list has a workMode 7 entry.
        CONFIRMED present on an enrolled gateway (33/33 responses, one capture session, app 2.26.1,
        2026-12-03). ASSUMED absent when the in-app invitation hasn't been
        accepted: no capture from a non-enrolled gateway yet. Settled by one.

        ``getEntranceInfo`` has no field for this (53 captures), and
        ``checkAiDispatchInvitation`` returned ``false`` on the enrolled
        gateway, so neither is used.

        Parameters
        ----------
        modes : list[dict], optional
            A :meth:`get_available_modes` result, to avoid a second call.

        Returns
        -------
        dict
            ``enrolled`` (bool), ``can_enable`` (``sdCanEnable``, or None),
            ``disable_reason``, ``learning_day``, ``active`` (bool), and
            ``reserve_soc`` (the mode's reserve, or None).
        """
        if modes is None:
            modes = await self.get_available_modes()
        entry = next((m for m in modes if m.get("workMode") == SMART_ENERGY_DISPATCH), None)
        if entry is None:
            return {"enrolled": False, "can_enable": None, "disable_reason": None,
                    "learning_day": None, "active": False, "reserve_soc": None}
        return {
            "enrolled": True,
            "can_enable": entry.get("sdCanEnable"),
            "disable_reason": entry.get("sdDisableReason"),
            "learning_day": entry.get("sdLearningDay"),
            "active": bool(entry.get("active")),
            "reserve_soc": entry.get("soc"),
        }

