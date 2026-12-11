"""Time-of-Use (TOU) schedule API methods.

Provides get/set TOU schedule, dispatch management, and schedule backup
for the FranklinWH aGate operating mode via the Cloud API.

MANDATORY USER SETUP: Default Time of Use Tariff setup. May not work
if user has defined 'Flat' or 'Tiered' rate plans.

Supports:
- Multiple seasons with month assignments
- Weekday/weekend/everyday day types
- Pricing rates (buy/sell per tariff tier)
- Full overwrite (operation=0) — the only mode the Cloud API supports

CAUTION: saveTouDispatch is destructive — it is a full overwrite and there
is no 'update data only' path.

Whether it ALSO switches the system to TOU mode is version-dependent:

* CONFIRMED through app 2.11.0 / 2026-03: it did. Across 38 distinct
  saveTouDispatch calls in the HAR corpus, spanning app 2.3.1 to 2.11.0,
  the app never followed a save with updateTouModeV2 — the backend made
  the switch itself.
* OBSERVED ~2026-06 onward (user report, current firmware): it no longer
  does. The app reports the schedule saved and OFFERS to switch, calling
  the ordinary mode endpoint (updateTouModeV2, i.e. set_mode) only if the
  user accepts.

The corpus ends 2026-03-20, so it cannot date the change; it establishes
only that the old behaviour held to that point. See
DEF-TOU-SAVE-NO-LONGER-SWITCHES-MODE.

Callers must therefore NOT assume a save activates the schedule. Set the
mode explicitly when that is the intent::

    await client.set_tou_schedule(...)
    await client.set_mode("Time of Use")   # no longer implied by the save
"""

import json
import logging
from datetime import datetime, timedelta

from jsonschema import validate, ValidationError

from franklinwh_cloud.const import (
    dispatchCodeType, DISPATCH_CODES, WaveType, WAVE_TYPES,
    valid_tou_modes, tou_json_schema,
)
from franklinwh_cloud.const.test_fixtures import (
    gap_schedule, export_to_grid_always, export_to_grid_peak2,
    export_to_grid_peakonly, charge_from_grid, standby_schedule,
    power_home_only, charge_from_solar, self_schedule, custom_schedule,
)
from franklinwh_cloud.exceptions import (
    FranklinWHError,
    InvalidTOUScheduleOption,
    FranklinWHTimeoutError,
)

from franklinwh_cloud.log_redaction import _mask_serial, _redact_secrets

logger = logging.getLogger("franklinwh_cloud")


class TouMixin:
    """TOU schedule management — get/set schedules, dispatch, backup.

    Key methods:
        set_tou_schedule() — Set a custom or predefined TOU schedule
        get_tou_info()     — Retrieve current/next TOU schedule items
        save_tou_dispatch() — Submit a TOU dispatch template to the aGate
        backup_tou_schedule() — Write TOU schedule to a backup file
    """

    # ── Backup / Restore ─────────────────────────────────────────────────────

    _BACKUP_DIR = None   # resolved lazily; can be patched in tests

    @classmethod
    def _get_backup_dir(cls):
        """Return (and create) the backup directory path."""
        import os
        from pathlib import Path
        d = cls._BACKUP_DIR or Path(os.path.expanduser("~/.franklinwh/backups"))
        d = Path(d)
        d.mkdir(parents=True, exist_ok=True)
        return d

    async def tou_backup_save(self, strategy_list, cli_args=""):
        """Serialise and save a TOU strategyList backup to disk.

        Writes a JSON file to ~/.franklinwh/backups/ with the full
        strategyList and a SHA-256 checksum for post-restore verification.

        Parameters
        ----------
        strategy_list : list
            The strategyList to back up (from get_tou_dispatch_detail result).
        cli_args : str, optional
            Human-readable description of the command being run (logged in
            the backup metadata for forensic purposes).

        Returns
        -------
        pathlib.Path
            Path to the written backup file.
        """
        import hashlib, json as _json
        from pathlib import Path
        from datetime import datetime, timezone

        payload_str = _json.dumps(strategy_list, sort_keys=True)
        checksum = hashlib.sha256(payload_str.encode()).hexdigest()
        ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        filename = f"{self.gateway}_{ts}_{checksum[:8]}.json"
        backup_path = self._get_backup_dir() / filename

        meta = {
            "gateway":       self.gateway,
            "timestamp":     datetime.now(timezone.utc).isoformat(),
            "checksum":      checksum,
            "seasons":       len(strategy_list),
            "cli_args":      cli_args,
            "pid":           __import__("os").getpid(),
        }
        data = {"meta": meta, "strategyList": strategy_list}
        backup_path.write_text(_json.dumps(data, indent=2))
        logger.debug(f"tou_backup_save: wrote {backup_path} (seasons={meta['seasons']}, checksum={checksum[:8]})")
        return backup_path

    async def tou_backup_restore(self, backup_path):
        """Restore a TOU strategyList from a backup file.

        Reads the backup, calls set_tou_schedule_multi with the original
        strategyList, and verifies the checksum of what was submitted.

        Parameters
        ----------
        backup_path : str or pathlib.Path
            Path to the backup JSON file.

        Returns
        -------
        dict
            The restored strategyList.

        Raises
        ------
        FileNotFoundError
            If backup_path does not exist.
        ValueError
            If checksum verification fails.
        """
        import hashlib, json as _json
        from pathlib import Path

        backup_path = Path(backup_path)
        if not backup_path.exists():
            raise FileNotFoundError(f"tou_backup_restore: backup not found: {backup_path}")

        data = _json.loads(backup_path.read_text())
        strategy_list = data["strategyList"]
        stored_checksum = data["meta"]["checksum"]

        # Verify checksum of what we're about to restore
        actual_checksum = hashlib.sha256(
            _json.dumps(strategy_list, sort_keys=True).encode()
        ).hexdigest()
        if actual_checksum != stored_checksum:
            raise ValueError(
                f"tou_backup_restore: checksum mismatch — "
                f"stored={stored_checksum[:8]} actual={actual_checksum[:8]}. "
                f"Backup may be corrupted."
            )

        logger.debug(f"tou_backup_restore: restoring from {backup_path} (checksum OK)")
        await self.set_tou_schedule_multi(strategy_list)
        logger.debug(f"tou_backup_restore: restore complete")
        return strategy_list

    async def tou_backup_list(self, gateway=None):
        """List available TOU backups on disk.

        Parameters
        ----------
        gateway : str, optional
            Filter to a specific gateway ID. Defaults to self.gateway.

        Returns
        -------
        list[dict]
            Sorted list of backup metadata dicts (newest first), each with:
            path, gateway, timestamp, checksum, seasons, age_days, cli_args
        """
        import json as _json
        from datetime import datetime, timezone
        from pathlib import Path

        gw = gateway or getattr(self, "gateway", None)
        backup_dir = self._get_backup_dir()
        results = []

        for f in sorted(backup_dir.glob("*.json"), reverse=True):
            try:
                data = _json.loads(f.read_text())
                meta = (data.get("meta") or {})
                ts = datetime.fromisoformat(meta.get("timestamp", "1970-01-01T00:00:00+00:00"))
                age_days = (datetime.now(timezone.utc) - ts).days
                entry = {
                    "path":      f,
                    "gateway":   meta.get("gateway", ""),
                    "timestamp": meta.get("timestamp", ""),
                    "checksum":  meta.get("checksum", ""),
                    "seasons":   meta.get("seasons", 0),
                    "cli_args":  meta.get("cli_args", ""),
                    "pid":       meta.get("pid"),
                    "age_days":  age_days,
                }
                if gw is None or entry["gateway"] == gw:
                    results.append(entry)
            except Exception as e:
                logger.warning(f"tou_backup_list: could not parse {f}: {e}")

        return results

    async def tou_backup_delete(self, backup_path):
        """Delete a TOU backup file.

        Parameters
        ----------
        backup_path : str or pathlib.Path
            Path to the backup file to delete.
        """
        from pathlib import Path
        p = Path(backup_path)
        if p.exists():
            p.unlink()
            logger.debug(f"tou_backup_delete: deleted {p}")
        else:
            logger.warning(f"tou_backup_delete: file not found (already deleted?): {p}")

    async def get_gateway_tou_list(self):
        """Get TOU Schedule to extract current operating mode and details.

        Returns
        -------
        dict
            Full TOU configuration: currendId, mode list, timers, flags,
            stopMode, stromEn, gridChargeEn, touSendStatus
        """
        url = self.url_base + f"hes-gateway/terminal/tou/getGatewayTouListV2?gatewayId={self.gateway}"
        params = {"showType": "1", "lang": "en_US"}
        data = await self._post(url, {}, params=params)
        if data["code"] != 200:
            # Code and message only: the response can carry account data.
            logger.warning(f"get_gateway_tou_list: code {data.get('code')} - {data.get('message')}")

        # Overwrite the name of the operating mode if oldIndex == 3 and workMode == 1
        if isinstance(data, dict) and "result" in data and isinstance(data["result"], dict) and "list" in data["result"]:
            for item in data["result"]["list"]:
                if isinstance(item, dict) and item.get("oldIndex") == 3 and item.get("workMode") == 1:
                    item["name"] = "Time-of-Use "

        return data

    async def get_charge_power_details(self):
        """Get charge power details.

        Returns
        -------
        dict
            Charge power configuration and current charge rates
        """
        url = self.url_base + "hes-gateway/terminal/chargePowerDetails"
        params = {"showType": "1", "lang": "en_US"}
        data = await self._get(url, params=params)
        return data

    async def save_tou_dispatch(self, payload):
        """Save the TOU Dispatch Template and send it to the aGate.

        Parameters
        ----------
        payload : dict
            JSON payload containing the TOU Dispatch Template to be saved.
            Must include detailVoList with schedule blocks.

        Returns
        -------
        dict
            API response with result containing the saved touId
        """
        url = self.url_base + "hes-gateway/terminal/tou/saveTouDispatch"
        data = await self._post(url, payload, params=None, suppress_params=True)
        return data

    async def get_tou_dispatch_detail(self):
        """Get the TOU Dispatch Template details from the aGate.

        Returns
        -------
        dict
            TOU dispatch template including detailVoList (schedule blocks),
            detailDefaultVo (default mode), and strategyList (tariff config)
        """
        url = self.url_base + "hes-gateway/terminal/tou/getTouDispatchDetail"
        params = {"gatewayId": self.gateway, "lang": "EN_US"}
        data = await self._get(url, params=params)
        return data

    async def _read_tou_detail_for_save(self):
        """Read the current TOU detail for ``set_tou_schedule``, or raise.

        The save rebuilds the whole tariff from this read, so a failed read
        must stop it before anything is sent (DEF-TOU-FAILED-READ-OVERWRITES).
        Timeouts and network errors propagate as raised. A reply whose
        ``code`` isn't 200, or whose ``result`` isn't an object, raises
        :class:`FranklinWHError`. All 678 captured replies were code 200 with
        an object result. A code-200 reply with no template or seasons is
        still accepted (ASSUMED: a gateway with no tariff set up yet).
        """
        res = await self.get_tou_dispatch_detail()
        code = res.get("code") if isinstance(res, dict) else None
        result = res.get("result") if isinstance(res, dict) else None
        if code != 200 or not isinstance(result, dict):
            message = res.get("message") if isinstance(res, dict) else None
            raise FranklinWHError(
                f"set_tou_schedule: could not read the current TOU schedule "
                f"(code {code}: {message}); nothing was saved",
                code=code,
            )
        return res

    async def backup_tou_schedule(self, filename=None, payload=None):
        """Write the TOU Schedule to a backup file.

        Parameters
        ----------
        filename : str, optional
            Output filename
        payload : dict, optional
            TOU schedule payload (fetched if None)
        """
        import tempfile
        import os
        default_tmpdir = tempfile.gettempdir()
        logger.debug(f"default_tmpdir = {default_tmpdir}")

        if payload is None:
            payload = await self.get_tou_dispatch_detail()
        if filename is None:
            now = datetime.now()
            formatted_dt = now.strftime("%Y-%m-%d_%H:%M")
            formatted_dt.replace(":", "")
            filename = f"tou_schedule_{self.gateway}_{formatted_dt}.json"

        logger.debug(f"backup_tou_schedule: Writing TOU schedule backup to filename: {filename}")

        if isinstance(payload, str):
            template = payload["result"]["template"]
            strategyList = payload["result"]["strategyList"]
            detailDefaultVo = payload["result"]["detailDefaultVo"]
            if filename is not None and not os.path.isabs(filename):
                filename = os.path.join(default_tmpdir, filename)
            logger.debug(f"backup_tou_schedule: Using default temp directory for filename: {filename}")
            with open(filename, "w", encoding="utf-8") as f:
                f.write(f"# Backup of TOU schedule details {formatted_dt} to filename: {filename}\n")
                json.dump(template, f)
                f.write("\n")
                json.dump(strategyList, f)
                f.write("\n")
                json.dump(detailDefaultVo, f)
                f.write("\n")
                f.write(f"# End of file: {filename}")
                f.close()
                result = True
        else:
            result = False
        return result

    async def get_tou_info(self, option):
        """Get TOU Schedule information from the aGate.

        Parameters
        ----------
        option : int
            0 = Raw payload from get_tou_dispatch_detail
            1 = Current and next scheduled items only (active + upcoming TOU entry)
            2 = Full schedule (past, current and future) in detailVoList format (raw)

        Returns
        -------
        dict or list
            option=0: full result dict from get_tou_dispatch_detail
            option=1: dict with current + next block details (active/next keys)
            option=2: list of detailVoList entries

        Note
        ----
        Intended to return full or only current/future TOU schedule for use in HA.
        This is NOT necessary for switching modes — it is used to learn how the
        API constructs/processes the TOU schedule and to display TOU status in
        dashboards and automations.
        """
        logger.debug(f"get_tou_info: option = {option}")
        res = await self.get_tou_dispatch_detail()
        if option == 0:
            return res["result"]

        touDispatchList = res["result"]["detailDefaultVo"]["touDispatchList"]
        strategyList = res["result"]["strategyList"]

        if option == 2:
            # Return full detailVoList from first season, first day type
            day_types = (strategyList[0].get("dayTypeVoList") or [])
            if day_types:
                return (day_types[0].get("detailVoList") or [])
            return []

        # ── option=1: Find current and next dispatch blocks ─────────
        now = datetime.now()
        current_month = str(now.month)
        current_weekday = now.weekday()  # 0=Mon ... 6=Sun

        for season in strategyList:
            month_str = season.get("month", "")
            if current_month not in month_str.split(","):
                continue

            logger.debug(f"get_tou_info: matched season '{season.get('seasonName')}' "
                         f"for month {current_month}")

            # ── Find the correct day type ───────────────────────────
            day_type_list = (season.get("dayTypeVoList") or [])
            matched_day_type = self._match_day_type(day_type_list, current_weekday)
            if matched_day_type is None:
                logger.warning("get_tou_info: no matching day type found")
                continue

            detail_vo_list = (matched_day_type.get("detailVoList") or [])
            if not detail_vo_list:
                logger.warning("get_tou_info: detailVoList is empty")
                continue

            # ── Sort blocks and find current/next ───────────────────
            sorted_blocks = sorted(
                detail_vo_list,
                key=lambda b: self._time_to_minutes(b.get("startHourTime", "00:00"))
            )

            current_minutes = now.hour * 60 + now.minute
            current_block = None
            next_block = None
            current_idx = None

            for i, block in enumerate(sorted_blocks):
                start_mins = self._time_to_minutes(block.get("startHourTime", "00:00"))
                end_mins = self._time_to_minutes(block.get("endHourTime", "24:00"))
                if start_mins <= current_minutes < end_mins:
                    current_block = block
                    current_idx = i
                    break

            if current_idx is not None:
                if current_idx + 1 < len(sorted_blocks):
                    next_block = sorted_blocks[current_idx + 1]
                elif len(sorted_blocks) > 1:
                    next_block = sorted_blocks[0]  # wraps to first block

            # ── Build result dict ───────────────────────────────────
            results = {}
            if current_block:
                results.update(self._build_block_info(
                    current_block, touDispatchList, now, prefix="active"
                ))
            if next_block:
                results.update(self._build_block_info(
                    next_block, touDispatchList, now, prefix="next"
                ))

            logger.debug(f"get_tou_info: returning current={current_block is not None}, "
                         f"next={next_block is not None}")
            return results

        logger.warning("get_tou_info: no matching season found for current month")
        return {}

    @staticmethod
    def _time_to_minutes(time_str: str) -> int:
        """Convert HH:MM to minutes since midnight."""
        if time_str == "24:00":
            return 1440
        parts = time_str.split(":")
        return int(parts[0]) * 60 + int(parts[1])

    @staticmethod
    def _match_day_type(day_type_list: list, current_weekday: int) -> dict | None:
        """Find the correct day type entry for the current weekday.

        Parameters
        ----------
        day_type_list : list
            List of dayTypeVo entries from the API
        current_weekday : int
            Python weekday (0=Mon ... 6=Sun)

        Returns
        -------
        dict or None
            The matched day type entry, or None if no match
        """
        is_weekend = current_weekday >= 5  # Sat=5, Sun=6

        # Priority: exact match first, then everyday, then first available
        for dt in day_type_list:
            dt_code = dt.get("dayType", 0)
            if dt_code == 3:  # everyDay — always matches
                return dt
            if dt_code == 1 and not is_weekend:  # weekday
                return dt
            if dt_code == 2 and is_weekend:  # weekend
                return dt

        # Fallback: return first entry if no match (e.g. custom day type)
        return day_type_list[0] if day_type_list else None

    @staticmethod
    def _build_block_info(block: dict, touDispatchList: list,
                          now: datetime, prefix: str) -> dict:
        """Build a dict of block info with prefixed keys.

        Parameters
        ----------
        block : dict
            A detailVoList entry
        touDispatchList : list
            Available dispatch definitions from detailDefaultVo
        now : datetime
            Current datetime for remaining time calculation
        prefix : str
            'active' or 'next' — determines output key names

        Returns
        -------
        dict
            Block info with prefixed keys
        """
        block_id = str(block.get("id", ""))
        name = block.get("name", "")
        dispatch_id = block.get("dispatchId", 0)
        wave_type = block.get("waveType", 0)
        start_time = block.get("startHourTime", "00:00")
        end_time = block.get("endHourTime", "24:00")

        # Resolve dispatch details from touDispatchList
        dispatch_details = [x for x in touDispatchList if x.get("id") == dispatch_id]
        if dispatch_details:
            dd = dispatch_details[0]
            dispatch_code = dd.get("dispatchCode", "")
            title = dd.get("title", "")
            recommend_scene = dd.get("recommendScene", "")
            content = dd.get("content", "")
            solar_priority = dd.get("solarPriority", "")
            load_priority = dd.get("loadPriority", "")
        else:
            dispatch_code = ""
            title = ""
            recommend_scene = ""
            content = ""
            solar_priority = ""
            load_priority = ""

        grid_desc = DISPATCH_CODES.get(dispatch_code, "Unknown")

        # Calculate remaining time
        end_for_calc = end_time if end_time != "24:00" else "23:59"
        try:
            current_time = now.strftime("%H:%M")
            ct = datetime.strptime(current_time, "%H:%M")
            et = datetime.strptime(end_for_calc, "%H:%M")
            if et <= ct:
                et += timedelta(days=1)
            diff = et - ct
            hours = diff.seconds // 3600
            minutes = (diff.seconds % 3600) // 60
            time_left = f"{hours:02d}:{minutes:02d}"
        except (ValueError, TypeError):
            time_left = "00:00"

        if prefix == "active":
            return {
                "activeTOUid": block_id,
                "activeTOUname": name,
                "activeTOUdispatchId": dispatch_id,
                "activeWaveType": wave_type,
                "activeTOUdispatchCode": dispatch_code,
                "activeTOUtitle": title,
                "activeTOUdispatchDesc": grid_desc,
                "activeTOUrecommendScene": recommend_scene,
                "activeTOUcontent": content,
                "activeTOUsolarPriority": solar_priority,
                "activeTOUloadPriority": load_priority,
                "activeStartTime": start_time,
                "activeEndTime": end_time,
                "activeRemainingTime": time_left,
            }
        else:
            return {
                "nextTOUid": block_id,
                "nextTOUname": name,
                "nextTOUdispatchId": dispatch_id,
                "nextWaveType": wave_type,
                "nextTOUdispatchCode": dispatch_code,
                "nextTOUtitle": title,
                "nextTOUdispatchDesc": grid_desc,
                "nextTOUrecommendScene": recommend_scene,
                "nextTOUcontent": content,
                "nextTOUsolarPriority": solar_priority,
                "nextTOUloadPriority": load_priority,
                "nextStartTime": start_time,
                "nextEndTime": end_time,
                "nextRemainingTime": time_left,
            }

    # ── Rate field mapping (user-friendly key → API field) ────────
    RATE_FIELD_MAP = {
        "peak": "eleticRatePeak",
        "sharp": "eleticRateSharp",
        "shoulder": "eleticRateShoulder",
        "off_peak": "eleticRateValley",
        "super_off_peak": "eleticRateSuperOffPeak",
        "sell_peak": "eleticSellPeak",
        "sell_sharp": "eleticSellSharp",
        "sell_shoulder": "eleticSellShoulder",
        "sell_off_peak": "eleticSellValley",
        "sell_super_off_peak": "eleticSellSuperOffPeak",
        "grid_fee": "eleticRateGridFee",
    }

    # All rate API fields (for read-merge)
    _ALL_RATE_FIELDS = list(RATE_FIELD_MAP.values())

    # Day type constants
    DAY_TYPE_WEEKDAY = 1
    DAY_TYPE_WEEKEND = 2
    DAY_TYPE_EVERYDAY = 3

    async def set_tou_schedule(
        self,
        touMode: str,
        touSchedule: list = None,
        operation: int = 0,
        default_mode: str = "SELF",
        default_tariff: str = "OFF_PEAK",
        *,
        rates: dict = None,
        seasons: list = None,
        month: int = None,
        day_type: int = 3,
        day_schedules: dict = None,
    ):
        """Set the Custom or Predefined Time-of-Use Work Mode Schedule.

        Once inputs are validated, the schedule is submitted to the aGate.
        It will schedule execution and set touSendStatus=1 to indicate a
        new schedule is pending. Generally applied immediately, but the
        aGate may take a few minutes. touSendStatus=1 may persist as a
        false positive even after the schedule is applied.

        CAUTION: The Cloud API's saveTouDispatch endpoint is destructive —
        a full overwrite, with no 'update data only' path.

        It does NOT reliably switch the system to TOU mode. It did so
        through app 2.11.0 (CONFIRMED: 38 saves in the corpus, none
        followed by a mode call), but current firmware saves only and
        leaves the mode alone, with the app offering the switch as a
        separate step. Call ``set_mode("Time of Use")`` afterwards if the
        schedule is meant to take effect now.
        See DEF-TOU-SAVE-NO-LONGER-SWITCHES-MODE.

        Parameters
        ----------
        touMode : str
            Can be one of the following strings:
                'CUSTOM'       — User-defined TOU schedule provided as JSON list via touSchedule
                'PREDEFINED'   — Pre-defined schedule name from built-in fixtures
                'HOME'         — Prioritise home loads, then charge battery, then export
                'STANDBY'      — Battery on standby, solar powers home, export excess
                'SELF'         — Prioritise self-consumption: solar → battery → grid
                'SOLAR'        — Charge battery from solar only, grid supports home
                'GRID_EXPORT'  — Force battery to export to grid (if configured)
                'GRID_CHARGE'  — Force battery to import from grid (if configured)

        touSchedule : list or dict, optional
            Schedule entries — required for CUSTOM and PREDEFINED modes.

            For CUSTOM mode: a list of dicts (or single dict) with keys:
                startHourTime, endHourTime, waveType, name, dispatchId
            Schedule must cover exactly 24 hours (1440 min). Gaps are auto-filled
            using default_mode/default_tariff values.

            For PREDEFINED mode: a string name of a built-in fixture, e.g.:
                'charge_from_grid', 'export_to_grid_always',
                'export_to_grid_peakonly', 'standby_schedule',
                'power_home_only', 'charge_from_solar', 'self_schedule'

        operation : int
            Type of operation (currently only 0 is implemented):
                0 = Overwrite all (replace entire schedule)
                1 = Insert entry (not yet implemented)
                2 = Delete entry by id (not yet implemented)
                3 = Update tariff pricing rates (not yet implemented)

        default_mode : str
            TOU dispatch mode for gap-filling when schedule < 24 hours
            (default: 'SELF')
        default_tariff : str
            Default tariff type for gap-filling (default: 'OFF_PEAK')

        rates : dict, optional (keyword-only)
            Pricing rates to set. Keys use friendly names mapped to API fields:
                peak, sharp, shoulder, off_peak, super_off_peak (buy rates)
                sell_peak, sell_sharp, sell_shoulder, sell_off_peak,
                sell_super_off_peak (sell rates)
                grid_fee (grid fee)
            Values are floats (e.g. 0.32 = $0.32/kWh).
            If None, existing rates from the current schedule are preserved.

        seasons : list, optional (keyword-only)
            Explicit full season override. Each entry:
                {"name": "Summer", "months": "10,11,12,1,2,3"}
            When provided, the full strategyList is replaced with exactly
            these seasons. No existing-config read is performed.
            Use this for full schedule creation/restore only.

        month : int, optional (keyword-only)
            Target month (1-12) for the schedule update.
            When ``seasons`` is not provided, the library reads the existing
            strategyList, resolves which season owns this month, and updates
            ONLY that season's blocks — all other seasons are left untouched.
            Defaults to ``datetime.now().month`` (today's month).
            Ignored when ``seasons`` is provided.

        day_type : int, optional (keyword-only)
            Day type for the schedule (default: 3 = everyDay):
                1 = Weekdays (Mon-Fri)
                2 = Weekends (Sat-Sun)
                3 = Every day
            Only used when day_schedules is None.

        day_schedules : dict, optional (keyword-only)
            Separate schedules per day type. Keys are 'weekday' and 'weekend',
            values are detailVoList arrays. Example:
                {"weekday": [...blocks...], "weekend": [...blocks...]}
            When provided, day_type is ignored and two dayTypeVoList entries
            are created.

        Returns
        -------
        dict
            API response from saveTouDispatch.

        Raises
        ------
        InvalidTOUScheduleOption
            If touMode or touSchedule is invalid.
        ValidationError
            If schedule doesn't cover exactly 24 hours or API call fails.

        Note
        ----
        When using CUSTOM mode with set_mode(), the flow is:
            1. set_mode('tou_custom', ...) or set_mode(1, ...)
            2. set_tou_schedule('CUSTOM', touSchedule=[...list of entries...])

        The touSchedule list format matches the FranklinWH saveTouDispatch API.
        See const/test_fixtures.py for example schedule formats.
        """
        logger.debug(f"set_tou_schedule:  touMode = '{touMode}' for aGate {_mask_serial(self.gateway)}")
        validate_tou_mode = str(touMode).upper().replace(' ', '_').replace('-', '_')
        logger.debug(f"set_tou_schedule: Validating TOU mode '{validate_tou_mode}' for aGate {_mask_serial(self.gateway)}")

        if validate_tou_mode in valid_tou_modes:
            logger.debug(f"set_mode: Validated requested TOU mode: {touMode}")
        else:
            try:
                numeric_tou = int(touMode)
            except ValueError:
                numeric_tou = None

            matched = False
            if numeric_tou is not None:
                for mode_str in valid_tou_modes:
                    if DISPATCH_CODES.get(mode_str) == numeric_tou:
                        touMode = mode_str
                        matched = True
                        logger.debug(f"set_mode: Mapped numeric dispatch ID {numeric_tou} to canonical string mode: {touMode}")
                        break
            
            if not matched:
                raise InvalidTOUScheduleOption(f"Invalid TOU mode requested: {touMode}")

        logger.debug(f"set_tou_schedule: Preparing to set TOU schedule mode '{touMode}' for aGate {_mask_serial(self.gateway)}")
        res = await self._read_tou_detail_for_save()
        template = res["result"].get("template", None)

        saveTOUdispatch_template = None
        null = 'null'

        if template:
            account = null
            res = await self.get_home_gateway_list()
            logger.debug(f"set_tou_schedule: Retrieved Home Gateway List for aGate {_mask_serial(self.gateway)}")
            for agate in res["result"]:
                if agate["id"] == self.gateway:
                    account = res["result"][0]["account"]
                    break

            saveTOUdispatch_template = {
                "id": template["id"],
                "gatewayId": self.gateway,
                "electricCompany": template["electricCompany"],
                "eletricCompanyId": template["eletricCompanyId"],
                "sdcpCompanyFlag": null,
                "name": template["name"],
                "electricityType": 1,
                "workMode": template["workMode"],
                "countryId": template["countryId"],
                "provinceId": template["provinceId"],
                "account": account,
                "accountId": -1,
                "accountType": 0,
                "countryEn": template["countryEn"],
                "countryZh": template["countryZh"],
                "eleCompanyFullName": template["eleCompanyFullName"],
                "tariffName": template["name"],
                "env": null,
                "gridType": null,
                "mookRunCount": null,
                "priority": null,
                "provinceEn": "",
                "provinceZh": "",
                "solarChargeMin": null,
                "sourceType": null,
                "status": null,
                "templateFromType": null,
                "templateId": null,
                "updateTime": null,
                "derSchdule": "Other",
            }
        else:
            account = null
            try:
                gw_res = await self.get_home_gateway_list()
                for gw in (gw_res.get("result") or []):
                    if gw.get("id") == self.gateway:
                        account = gw.get("account")
                        break
            except Exception:
                pass

            saveTOUdispatch_template = {
                "id": null,
                "gatewayId": self.gateway,
                "electricCompany": null,
                "eletricCompanyId": -1,
                "sdcpCompanyFlag": null,
                "name": null,
                "electricityType": 1,
                "workMode": 1,
                "countryId": null,
                "provinceId": null,
                "account": account,
                "accountId": -1,
                "accountType": 0,
                "countryEn": null,
                "countryZh": null,
                "eleCompanyFullName": null,
                "tariffName": null,
                "env": null,
                "gridType": null,
                "mookRunCount": null,
                "priority": null,
                "provinceEn": "",
                "provinceZh": "",
                "solarChargeMin": null,
                "sourceType": null,
                "status": null,
                "templateFromType": null,
                "templateId": null,
                "updateTime": null,
                "derSchdule": "Other",
            }

        def parse_datetime(value, date_format="%Y-%m-%d %H:%M"):
            if isinstance(value, datetime):
                return value
            if isinstance(value, str):
                try:
                    return datetime.strptime(value, date_format)
                except ValueError:
                    logger.debug(f"set_tou_schedule: Warning: Invalid date format '{value}'. Skipping.")
                    return None
            return None

        def count_dicts_in_list(data_list):
            if not isinstance(data_list, list):
                raise TypeError("Input must be a list.")
            return sum(1 for item in data_list if isinstance(item, dict))

        tou_predefined_builtin = {
            "charge_from_grid": charge_from_grid,
            "power_home_only": power_home_only,
            "charge_from_solar": charge_from_solar,
            "export_to_grid_always": export_to_grid_always,
            "export_to_grid_peakonly": export_to_grid_peakonly,
            "export_to_grid_peak2": export_to_grid_peak2,
            "standby_schedule": standby_schedule,
            "self_schedule": self_schedule,
            "custom_schedule": custom_schedule,
            "gap_schedule": gap_schedule,
        }

        logger.debug(f"default_mode = {default_mode}, default_tariff = {default_tariff}")
        detailVoList = []
        if default_mode is not None:
            default_dispatchId = DISPATCH_CODES[default_mode]
            default_tariff = WAVE_TYPES.get(default_tariff, "Unknown")
            default_name = WAVE_TYPES.get(default_dispatchId, "Unknwown")
        else:
            default_dispatchId = dispatchCodeType.SELF_CONSUMPTION.value
            default_tariff = WaveType.OFF_PEAK.value
            default_name = WAVE_TYPES.get(default_dispatchId, "Unknwown")

        logger.debug(f"default_mode = {default_mode}")
        logger.debug(f"default_dispatchId = {default_dispatchId}, default_tariff = {default_tariff},  default_name = {default_name}")
        logger.debug(f"set_tou_schedule: Setup default values default_dispatchId={default_dispatchId}, default_tariff={default_tariff}, default_name={default_name}")

        match touMode:
            case "PREDEFINED":
                tou_predefined = touSchedule
                if tou_predefined not in tou_predefined_builtin:
                    logger.error(f"set_tou_schedule: tou_predefined specified is invalid: {tou_predefined}")
                    raise InvalidTOUScheduleOption(f"tou_predefined specified is invalid: {tou_predefined}")
                else:
                    logger.debug(f"set_mode: Predfined schedule = {tou_predefined}")
                    detailVoList = tou_predefined_builtin.get(tou_predefined)

            case "CUSTOM":
                def is_valid_json(data):
                    try:
                        json.dumps(data)
                        json.loads(json.dumps(data))
                        return True
                    except (TypeError, json.JSONDecodeError):
                        return False

                def validate_json_object(json_data):
                    try:
                        validate(instance=json_data, schema=tou_json_schema)
                        return True, None
                    except ValidationError as e:
                        msg = f"JSON Validation failed: {e.message}"
                        if e.path:
                            msg += f" at {list(e.path)}"
                        logger.error(f"set_tou_schedule: {msg}")
                        return False, msg

                msg = f"type = {type(touSchedule)}"
                logger.debug(f"set_mode: CUSTOM/JSON schedule = {touSchedule} - {msg}")
                if isinstance(touSchedule, dict):
                    detailVoList = [touSchedule]
                else:
                    detailVoList = touSchedule
                    if is_valid_json(touSchedule):
                        logger.debug("JSON basic structure validated")
                        is_valid, validation_msg = validate_json_object(detailVoList)
                        if is_valid:
                            logger.debug("set_tou_schedule: Success: The JSON data is valid.")
                        else:
                            msg = f"set_tou_schedule: {validation_msg}"
                            logger.error(msg)
                            raise InvalidTOUScheduleOption(msg)
                    else:
                        logger.debug(f"set_mode: invalid JSON - exiting with error")
                        logger.debug(f"set_mode: JSON ={touSchedule}")
                        raise ValueError("Error: failed to parse JSON string")

            case _:
                if touSchedule is not None:
                    detailVoList = touSchedule
                # else: leave detailVoList = [] (predefined modes: SELF, HOME, STANDBY, etc.)
                logger.debug(f"set_tou_schedule: predefined/simple mode '{touMode}' — detailVoList={detailVoList}")

        logger.debug(f"set_tou_schedule: Generated detailVoList = {detailVoList}")
        dict_count = False
        SINGLE_ENTRY = False
        if isinstance(detailVoList, dict):
            try:
                dict_count = count_dicts_in_list(detailVoList)
            except TypeError as e:
                logger.debug(f"Error: {e}")
        else:
            dict_count = True
            SINGLE_ENTRY = True

        logger.debug(f"set_tou_schedule: touMode = {touMode} detailVoList has {dict_count} dict entries = {detailVoList}")
        elapsed_minutes = 0
        add_one_minute = False
        entries = []
        seq = 0

        if detailVoList:
            # ── Schedule processing, gap-repair, 1440-minute validation ─────
            # Only runs for CUSTOM / schedule-bearing modes. Predefined modes
            # (SELF, HOME, STANDBY, etc.) have an empty detailVoList and skip
            # this entire section, going straight to the strategyList build.
            for key, value in enumerate(detailVoList):
                startTime = value["startHourTime"]
                endTime = value["endHourTime"]
                waveType = value["waveType"]
                name = value["name"]
                dispatchId = value["dispatchId"]
                seq = seq + 1
                duration = 0
                if endTime == "24:00":
                    endTime = "23:59"
                    add_one_minute = True
                EndTime = datetime.strptime(endTime, "%H:%M")
                StartTime = datetime.strptime(startTime, "%H:%M")
                duration = EndTime - StartTime
                elapsed_minutes = elapsed_minutes + int(duration.total_seconds() / 60)
                if endTime == "23:59":
                    endTime = "24:00"
                entries.append({"id": seq, "elapsed_minutes": elapsed_minutes, "duration": str(duration), "startHourTime": str(startTime), "endHourTime": str(endTime), "waveType": waveType, "name": name, "dispatchId": dispatchId})

            logger.debug("set_tou_schedule: Inserted duration and elapsed minutes - ready for sorting / parsing...")
            if add_one_minute:
                elapsed_minutes = elapsed_minutes + 1

            logger.debug(f"set_tou_schedule: Checking scheduled total elapsed time: {elapsed_minutes} minutes")
            sorted_data = sorted(entries, key=lambda x: parse_datetime(x.get("startHourTime"), date_format="%H:%M") or datetime.max)
            logger.debug("set_tou_schedule: Checking for missing time periods in sorted_data...")
            logger.debug(f"set_tou_schedule: Sorted data = {sorted_data}")

            repaired_entries = []
            repaired_entries = detailVoList.copy()
            amended = False

            for key, value in enumerate(sorted_data):
                startTime = value["startHourTime"]
                endTime = value["endHourTime"]
                waveType = value["waveType"]
                name = value["name"]
                dispatchId = value["dispatchId"]

                if key == 0:
                    if startTime != "00:00":
                        logger.debug(f"set_tou_schedule: Validate time entries - first entry does not start at 00:00 - found startHourTime = {startTime}")
                        insert_list = {"startHourTime": "00:00", "endHourTime": str(startTime), "waveType": default_tariff, "name": default_name, "dispatchId": default_dispatchId}
                        repaired_entries.insert(0, insert_list)
                        logger.debug(f"set_tou_schedule: Inserting missing time period entry at start: {insert_list} ")
                        amended = True
                else:
                    priorEndTime = sorted_data[key - 1]["endHourTime"]

                    if startTime != priorEndTime:
                        if priorEndTime != "24:00":
                            insert_list = {"startHourTime": str(priorEndTime), "endHourTime": str(startTime), "waveType": default_tariff, "name": default_name, "dispatchId": default_dispatchId}
                            repaired_entries.append(insert_list)
                            amended = True

                if key == (len(sorted_data) - 1):
                    if endTime != "24:00":
                        logger.debug(f"set_tou_schedule: Last entry does not end at 24:00 - found endHourTime = {endTime}")
                        if SINGLE_ENTRY:
                            priorEndTime = endTime
                        if priorEndTime != "24:00":
                            insert_list = {"startHourTime": str(priorEndTime), "endHourTime": "24:00", "waveType": default_tariff, "name": default_name, "dispatchId": default_dispatchId}
                            repaired_entries.append(insert_list)
                            logger.debug(f"set_tou_schedule: Inserting missing time period entry at end: {insert_list} ")
                            amended = True

            if amended:
                logger.debug(f"set_tou_schedule: Amended sorted_data with missing time periods: {repaired_entries}")
                detailVoList = repaired_entries

            elapsed_minutes = 0
            for key, value in enumerate(detailVoList):
                startTime = value["startHourTime"]
                endTime = value["endHourTime"]
                waveType = value["waveType"]
                name = value["name"]
                dispatchId = value["dispatchId"]
                duration = 0
                if endTime == "24:00":
                    endTime = "23:59"
                    add_one_minute = True
                EndTime = datetime.strptime(endTime, "%H:%M")
                StartTime = datetime.strptime(startTime, "%H:%M")
                duration = EndTime - StartTime
                elapsed_minutes = elapsed_minutes + int(duration.total_seconds() / 60)

            if add_one_minute:
                elapsed_minutes = elapsed_minutes + 1
            logger.debug(f"DetailVoList Entry {key}: startHourTime={startTime}, endHourTime={endTime}, waveType={waveType}, name={name}, dispatchId={dispatchId}, duration={duration}, elapsed_minutes={elapsed_minutes}")
            if elapsed_minutes != 1440:
                msg = f"set_tou_schedule: Error: Total elapsed minutes not equal to 1440 minutes (24 hours)! elapsed_minutes = {elapsed_minutes}"
                logger.debug(msg)
                raise ValidationError(msg)

            detailVoList = sorted(detailVoList.copy(), key=lambda x: parse_datetime(x.get("startHourTime"), date_format="%H:%M") or datetime.max)
            logger.debug(f"set_tou_schedule: Final detailVoList ready for submission:\n{detailVoList}\n")
        else:
            # Predefined mode (SELF, HOME, STANDBY, SOLAR, GRID_CHARGE, GRID_EXPORT)
            # called without a touSchedule. Synthesise a full 24-hour single block
            # so the strategyList is valid. Each mode maps to a distinct dispatchId,
            # so SELF → 6 (self-consumption) and GRID_CHARGE → 8 (charge from grid)
            # produce different and correct schedules.
            mode_key = str(touMode).upper()
            dispatch_id = DISPATCH_CODES.get(mode_key)
            if dispatch_id is None:
                raise InvalidTOUScheduleOption(
                    f"Unknown predefined mode '{touMode}'. "
                    f"Valid: SELF, HOME, STANDBY, SOLAR, GRID_CHARGE, GRID_EXPORT, CUSTOM"
                )
            mode_name = WAVE_TYPES.get(dispatch_id, mode_key)
            detailVoList = [{
                "startHourTime": "00:00",
                "endHourTime":   "24:00",
                "waveType":      WaveType.OFF_PEAK.value,
                "name":          mode_name,
                "dispatchId":    dispatch_id,
            }]
            logger.debug(
                f"set_tou_schedule: predefined mode '{touMode}' → "
                f"synthesised full-day block dispatchId={dispatch_id} ({mode_name})"
            )


        # ── Read existing config from current schedule ──────────────────────
        # Preserves rates, seasons, day types, and schedule blocks when
        # the user hasn't explicitly overridden them (two-context separation).
        existing_rates = {}
        existing_seasons = None    # list of strategyList entries
        existing_day_types = None  # list of dayTypeVoList entries
        existing_blocks = None     # detailVoList from first day type

        # A failed read raises (DEF-TOU-FAILED-READ-OVERWRITES): saving
        # "defaults" here would replace the whole tariff with zero rates.
        existing = await self._read_tou_detail_for_save()
        existing_strategies = (existing["result"].get("strategyList") or [])
        if existing_strategies:
            # Preserve full season structure
            existing_seasons = existing_strategies

            # Preserve day types and rates from first season
            existing_dt_list = (existing_strategies[0].get("dayTypeVoList") or [])
            if existing_dt_list:
                existing_day_types = existing_dt_list
                # Extract rates from first day type
                for field in self._ALL_RATE_FIELDS:
                    existing_rates[field] = existing_dt_list[0].get(field, 0)
                # Extract existing schedule blocks
                existing_blocks = (existing_dt_list[0].get("detailVoList") or [])

        # ── Build rate values: existing → overridden by user rates ──
        rate_values = {field: existing_rates.get(field, 0) for field in self._ALL_RATE_FIELDS}
        if rates:
            for user_key, value in rates.items():
                api_field = self.RATE_FIELD_MAP.get(user_key)
                if api_field:
                    rate_values[api_field] = value
                else:
                    logger.warning(f"set_tou_schedule: Unknown rate key '{user_key}' — ignoring")

        # ── Day type names and codes ───────────────────────────────
        DAY_TYPE_NAMES = {
            1: ("weekDay", 1),
            2: ("weekendDay", 2),
            3: ("everyDay", 3),
        }

        # Extract dispatch list to find default solarPriority and loadPriority
        dispatch_list = []
        try:
            if 'existing' in locals() and existing:
                dispatch_list = (((existing.get("result") or {}).get("detailDefaultVo") or {}).get("touDispatchList") or [])
        except Exception:
            pass

        def _get_dispatch_priorities(disp_id):
            for item in dispatch_list:
                if item.get("id") == disp_id:
                    return item.get("solarPriority", ""), item.get("loadPriority", "")
            fallbacks = {
                1: ("1,2,0", "1,2,3"),
                2: ("1,2,0", "1,2,0"),
                3: ("1,2,3", "1,2,0"),
                6: ("1,3,2", "1,3,2"),
                7: ("1,2,0", "1,2,3"),
                8: ("1,2,3", "1,2,0"),
            }
            return fallbacks.get(disp_id, ("", ""))

        def _enrich_block(block, existing_blocks_list=None, s_id=None):
            # Create a shallow copy of the block to avoid modifying input
            enriched = block.copy()
            
            # Find an existing block with the exact same time window to inherit properties from
            matching_existing = None
            if existing_blocks_list:
                for eb in existing_blocks_list:
                    if eb.get("startHourTime") == enriched.get("startHourTime") and eb.get("endHourTime") == enriched.get("endHourTime"):
                        matching_existing = eb
                        break
            
            # Set default keys that must exist
            disp_id = enriched.get("dispatchId")
            default_solar, default_load = _get_dispatch_priorities(disp_id)
            
            defaults = {
                "id": None,
                "strategyId": s_id,
                "briefDescribe": "",
                "solarPriority": default_solar,
                "gridDischargeMax": None,
                "gridChargeMax": None,
                "chargeMax": None,
                "chargePower": None,
                "gridFeedMax": None,
                "dischargePower": None,
                "dischargeMax": None,
                "solarCutoff": 0,
                "gridMax": None,
                "loadPriority": default_load,
                "maxChargeSoc": None,
                "minDischargeSoc": None,
                "heatEnable": None,
                "powerOffApower": None,
                "offGrid": None,
                "gcaoMax": None,
                "rampTime": None,
                "useModeFlag": 0,
                "dispatch": None,
                "buyRate": None,
                "sellRate": None,
            }
            
            # Apply defaults for any key not present in enriched block
            for k, v in defaults.items():
                if k not in enriched:
                    enriched[k] = v
                    
            # If there's a matching existing block, merge its system-assigned/custom values
            if matching_existing:
                keys_to_preserve = [
                    "id", "strategyId", "briefDescribe", "solarPriority", 
                    "gridDischargeMax", "gridChargeMax", "chargeMax", "chargePower",
                    "gridFeedMax", "dischargePower", "dischargeMax", "solarCutoff",
                    "gridMax", "loadPriority", "maxChargeSoc", "minDischargeSoc",
                    "heatEnable", "powerOffApower", "offGrid", "gcaoMax", "rampTime",
                    "useModeFlag", "dispatch", "buyRate", "sellRate"
                ]
                for k in keys_to_preserve:
                    if k in matching_existing:
                        # Only copy if the key wasn't explicitly provided by the user in enriched
                        if k not in block:
                            enriched[k] = matching_existing[k]
                            
            return enriched

        def _build_day_type_entry(dt_code, schedule_blocks, existing_dt=None, strategy_id=None):
            """Build a single dayTypeVoList entry with rates and schedule."""
            dt_name, dt_val = DAY_TYPE_NAMES.get(dt_code, ("everyDay", 3))
            
            # Resolve existing blocks for matching and merging
            existing_dt_blocks = None
            if existing_dt:
                existing_dt_blocks = (existing_dt.get("detailVoList") or [])
            elif existing_blocks:
                existing_dt_blocks = existing_blocks
                
            # Enrich blocks
            enriched_blocks = [
                _enrich_block(b, existing_blocks_list=existing_dt_blocks, s_id=strategy_id)
                for b in schedule_blocks
            ]
            
            entry = {
                "dayName": dt_name,
                "dayType": dt_val,
                "detailVoList": enriched_blocks,
            }
            if existing_dt:
                # Preserve existing fields
                if "id" in existing_dt:
                    entry["id"] = existing_dt["id"]
                if "ccociateType" in existing_dt:
                    entry["ccociateType"] = existing_dt["ccociateType"]
                if "ladderRate" in existing_dt:
                    entry["ladderRate"] = existing_dt["ladderRate"]
            entry.update(rate_values)
            return entry

        # Helper to find matching existing day type
        def _find_existing_day_type(edt_list, dt_val):
            if edt_list:
                for edt in edt_list:
                    if edt.get("dayType") == dt_val:
                        return edt
            return None

        def _build_day_types_for_season(schedule_blocks, edt_list=None, s_id=None):
            # Priority: explicit day_schedules > explicit day_type > existing > default
            if day_schedules:
                built = []
                if "weekday" in day_schedules:
                    edt = _find_existing_day_type(edt_list, 1)
                    built.append(_build_day_type_entry(1, day_schedules["weekday"], existing_dt=edt, strategy_id=s_id))
                if "weekend" in day_schedules:
                    edt = _find_existing_day_type(edt_list, 2)
                    built.append(_build_day_type_entry(2, day_schedules["weekend"], existing_dt=edt, strategy_id=s_id))
                if not built:
                    edt = _find_existing_day_type(edt_list, 3)
                    built.append(_build_day_type_entry(3, schedule_blocks, existing_dt=edt, strategy_id=s_id))
                return built
            elif day_type != 3 or not edt_list:
                edt = _find_existing_day_type(edt_list, day_type)
                return [_build_day_type_entry(day_type, schedule_blocks, existing_dt=edt, strategy_id=s_id)]
            else:
                built = []
                for existing_dt in edt_list:
                    dt_code = existing_dt.get("dayType", 3)
                    built.append(_build_day_type_entry(dt_code, schedule_blocks, existing_dt=existing_dt, strategy_id=s_id))
                return built

        # ── Build strategyList (seasons) ───────────────────────────
        # Priority:
        #   1. explicit seasons= arg     → full caller-controlled replacement
        #   2. no seasons= arg           → transparent season resolution:
        #        read existing config, find the season that owns today's month
        #        (or the month= arg), replace ONLY that season's blocks,
        #        leave all other seasons untouched.
        #   3. no existing config at all → fresh single all-months season
        if seasons:
            # ── Path 1: Explicit caller override ─────────────────────────────
            strategyList = []
            for s in seasons:
                s_id = s.get("id", null)
                t_id = s.get("templateId", null)
                built_dts = _build_day_types_for_season(detailVoList, edt_list=None, s_id=s_id)
                strategyList.append({
                    "id": s_id,
                    "seasonName": s.get("name", f"Season {len(strategyList) + 1}"),
                    "month": s.get("months", "1,2,3,4,5,6,7,8,9,10,11,12"),
                    "templateId": t_id,
                    "dayTypeVoList": built_dts,
                })
        elif existing_seasons:
            # ── Path 2: Transparent season resolution ─────────────────────────
            from datetime import datetime as _dt
            target_month = str(month if month is not None else _dt.now().month)

            target_idx = None
            for i, s in enumerate(existing_seasons):
                owned = [m.strip() for m in s.get("month", "").split(",") if m.strip()]
                if target_month in owned:
                    target_idx = i
                    break

            if target_idx is None:
                target_idx = 0
                logger.warning(
                    f"set_tou_schedule: month {target_month} not found in any "
                    f"existing season — updating season[0] as fallback"
                )
            else:
                logger.debug(
                    f"set_tou_schedule: month {target_month} → season[{target_idx}] "
                    f"'{existing_seasons[target_idx].get('seasonName', '?')}'"
                )

            strategyList = []
            for i, existing_s in enumerate(existing_seasons):
                s_id = existing_s.get("id", null)
                t_id = existing_s.get("templateId", null)
                if i == target_idx:
                    # Update this season's day types and schedules.
                    edt_list = (existing_s.get("dayTypeVoList") or [])
                    built_dts = _build_day_types_for_season(detailVoList, edt_list=edt_list, s_id=s_id)
                    strategyList.append({
                        "id": s_id,
                        "seasonName": existing_s.get("seasonName", "Season 1"),
                        "month": existing_s.get("month", "1,2,3,4,5,6,7,8,9,10,11,12"),
                        "templateId": t_id,
                        "dayTypeVoList": built_dts,
                    })
                else:
                    # Preserve all other seasons exactly as they are.
                    strategyList.append({
                        "id": s_id,
                        "seasonName": existing_s.get("seasonName", f"Season {i+1}"),
                        "month": existing_s.get("month", ""),
                        "templateId": t_id,
                        "dayTypeVoList": existing_s.get("dayTypeVoList"),
                    })
        else:
            # ── Path 3: No existing config — fresh single all-months season ───
            built_dts = _build_day_types_for_season(detailVoList, edt_list=None, s_id=null)
            strategyList = [{
                "id": null,
                "seasonName": "Season 1",
                "month": "1,2,3,4,5,6,7,8,9,10,11,12",
                "templateId": null,
                "dayTypeVoList": built_dts,
            }]

        payload = {"template": saveTOUdispatch_template, "strategyList": strategyList, "nemType": 0, "coverContentFlag": False}  # bool, as the app sends (35/35)
        logger.debug("set_tou_schedule: Finalised payload now sending to saveTouDispatch")
        key = "dispatchId"
        dispatchIdList = list(dict.fromkeys(
            d[key] for d in (detailVoList or []) if key in d
        ))

        res = await self.get_pcs_hintinfo(dispatchIdList)
        logger.debug(f"set_tou_schedule: JSON: {_redact_secrets(payload)}")
        logger.debug("set_tou_schedule: Convert payload to JSON prior to calling saveTouDispatch")

        res = await self.save_tou_dispatch(payload)
        if res["code"] == 200:
            touId = res["result"]["id"]
            logger.debug(f"set_tou_schedule: saveTouDispatch successful, touId = {touId}")
        else:
            msg = f"set_tou_schedule: Error: saveTouDispatch failed with response: {res}"
            logger.debug(msg)
            raise ValidationError(msg)

        return res

    # ────────────────────────────────────────────────────────────────
    # Tariff management endpoints (discovered from HTTPToolKit HAR)
    # ────────────────────────────────────────────────────────────────

    async def get_utility_companies(self, country_id: int = 3,
                                     province_id: int = 87,
                                     page_num: int = 1,
                                     page_size: int = 20,
                                     latitude: float | None = None,
                                     longitude: float | None = None):
        """Search utility companies by region.

        Parameters
        ----------
        country_id : int
            Country (e.g. 3 = Australia, 1 = USA)
        province_id : int
            Province/state ID (e.g. 87 = NSW)
        page_num, page_size : int
            Pagination
        latitude, longitude : float, optional
            GPS coordinates for proximity matching

        Returns
        -------
        dict
            {dataList: [{id, companyName, ...}], postCodeHave: bool}
        """
        url = self.url_base + "hes-gateway/terminal/tou/getTouCompanyListPageV2"
        params = {
            "countryId": str(country_id),
            "pageNum": str(page_num),
            "pageSize": str(page_size),
            "provinceId": str(province_id),
            "gatewayId": self.gateway,
        }
        if latitude is not None:
            params["latitude"] = str(latitude)
        if longitude is not None:
            params["longitude"] = str(longitude)
        data = await self._post(url, "", params=params)
        return data

    async def get_tariff_list(self, company_id: int,
                               page_num: int = 1, page_size: int = 10,
                               latitude: float | None = None,
                               longitude: float | None = None,
                               search_key: str = ""):
        """List tariff plans for a specific utility company.

        Parameters
        ----------
        company_id : int
            Utility company ID (from get_utility_companies)
        search_key : str
            Optional search filter for tariff names

        Returns
        -------
        dict
            {dataList: [{id, name, electricityType, ...}], postCodeHave: bool}
        """
        url = self.url_base + "hes-gateway/terminal/tou/getTariffListByCompanyId"
        params = {
            "eletricCompanyId": str(company_id),
            "gatewayId": self.gateway,
            "pageNum": str(page_num),
            "pageSize": str(page_size),
            "searchKey": search_key,
            "ptoDate": "",
        }
        if latitude is not None:
            params["latitude"] = str(latitude)
        if longitude is not None:
            params["longitude"] = str(longitude)
        data = await self._get(url, params=params)
        return data

    async def get_tariff_detail(self, tariff_id: int):
        """Get the full tariff template detail by ID.

        Returns the complete tariff structure including seasons,
        day types, rates, dispatch blocks, and advanced settings.

        Parameters
        ----------
        tariff_id : int
            Tariff template ID (from get_tariff_list)

        Returns
        -------
        dict
            {template, extraDTO, strategyList, advancedSettings,
             bbDefaultVo, detailDefaultVo, alertMessage, sendStatus,
             batteryRatedCapacity, tariffSettingFlag, ...}
        """
        url = self.url_base + "hes-gateway/terminal/tou/getTariffDetailByIdV2"
        params = {"tariffId": str(tariff_id)}
        data = await self._get(url, params=params)
        return data

    async def get_tou_detail_by_id(self, tou_id: int, from_type: int = 0):
        """Get a specific TOU configuration by its ID.

        Similar to get_tariff_detail but for applied/saved TOU configs.

        Parameters
        ----------
        tou_id : int
            TOU configuration ID
        from_type : int
            Source type (0 = default)

        Returns
        -------
        dict
            Same shape as get_tariff_detail
        """
        url = self.url_base + "hes-gateway/terminal/tou/getIotTouDetailById"
        params = {
            "gatewayId": self.gateway,
            "id": str(tou_id),
            "fromType": str(from_type),
        }
        data = await self._post(url, "", params=params)
        return data

    async def get_custom_dispatch_list(self, strategy_list: list):
        """Get available dispatch options for a custom schedule.

        Given time blocks with wave types, returns valid dispatch
        codes and strategy configurations.

        Parameters
        ----------
        strategy_list : list
            Time blocks, e.g.:
            [{"startHourTime": "0:00", "endHourTime": "24:00", "waveType": 1}]

        Returns
        -------
        dict
            {dispatchList: [...], strategyList: [...]}
        """
        url = self.url_base + "hes-gateway/terminal/tou/getCustomEnergyDispatchList"
        payload = {
            "gatewayId": self.gateway,
            "strategyList": strategy_list,
        }
        data = await self._post(url, payload)
        return data

    async def get_bonus_info(self):
        """Get TOU bonus/incentive information for this gateway.

        Returns
        -------
        dict
            {bonusEnable, touEleCompanyFullName, extraDTO, bbDefaultVo,
             batteryRatedCapacity, alertMessage, sendStatus,
             switchBonusFlag, pcsVo, apowerCount}
        """
        url = self.url_base + "hes-gateway/terminal/tou/getBonusInfo"
        params = {"gatewayId": self.gateway}
        data = await self._get(url, params=params)
        return data

    async def get_vpp_tip(self):
        """Get VPP (Virtual Power Plant) tips for TOU schedule updates.

        Returns
        -------
        dict
            VPP participation tips and recommendations
        """
        url = self.url_base + "hes-gateway/terminal/tou/getVppTipForUpdateTou"
        params = {"gatewayId": self.gateway}
        data = await self._get(url, params=params)
        return data

    async def get_recommend_dispatch_list(self, strategy_list: list):
        """Get AI-recommended dispatch options for a schedule.

        Parameters
        ----------
        strategy_list : list
            Season/day type structure with rates and blocks

        Returns
        -------
        dict
            {strategyList: [...]} with recommended dispatch codes
        """
        url = self.url_base + "hes-gateway/terminal/tou/getRecommendEnergyDispatchList"
        payload = {
            "gatewayId": self.gateway,
            "strategyList": strategy_list,
        }
        data = await self._post(url, payload)
        return data

    async def calculate_expected_earnings(self, template: dict):
        """Calculate expected savings/earnings for a tariff template.

        Parameters
        ----------
        template : dict
            Full template payload (same shape as saveTouDispatch body)

        Returns
        -------
        dict
            {historyRealSavings, estimatedSavings, estimatedSavings30,
             estimatedSavings365, ...}
        """
        url = self.url_base + "hes-gateway/terminal/tou/calculate/expected/earnings"
        data = await self._post(url, template)
        return data

    async def apply_tariff_template(self, template_id: int, name: str,
                                     work_mode: int = 1,
                                     electricity_type: int = 8,
                                     strategy_detail_custom: list | None = None):
        """Apply a pre-built utility tariff template with optional overrides.

        This is a WRITE operation — it will change the active TOU schedule.

        Parameters
        ----------
        template_id : int
            Tariff template ID (from get_tariff_detail)
        name : str
            Schedule name (e.g. "Grid Charge")
        work_mode : int
            Work mode (1 = TOU)
        electricity_type : int
            Electricity type (8 = grid charge pattern)
        strategy_detail_custom : list, optional
            Custom overrides per strategy, e.g.:
            [{"startHourTime": "00:00", "endHourTime": "05:00", "gridMax": 1000.0}]

        Returns
        -------
        dict
            {id: touId} on success
        """
        url = self.url_base + "hes-gateway/terminal/tou/saveTouDispatchUseTemplate"
        payload = {
            "gatewayId": self.gateway,
            "templateId": template_id,
            "name": name,
            "workMode": work_mode,
            "electricityType": electricity_type,
        }
        if strategy_detail_custom is not None:
            payload["strategyList"] = strategy_detail_custom
        data = await self._post(url, payload)
        return data

    # ────────────────────────────────────────────────────────────────
    # Multi-season scheduling (FEAT-TOU-MULTISEASON)
    # ────────────────────────────────────────────────────────────────

    @staticmethod
    def _validate_strategy_months(strategy_list: list) -> None:
        """Validate that all 12 months are covered exactly once across seasons.

        Parameters
        ----------
        strategy_list : list
            List of season dicts, each with a 'month' key (CSV string like '1,2,3').

        Raises
        ------
        InvalidTOUScheduleOption
            If months are missing, duplicated, or out of range.
        """
        seen: set[int] = set()
        for i, season in enumerate(strategy_list):
            month_str = season.get("month", "")
            if not month_str:
                raise InvalidTOUScheduleOption(
                    f"Season {i+1} ('{season.get('seasonName', '?')}') has no 'month' key."
                )
            months = [m.strip() for m in str(month_str).split(",")]
            for m in months:
                if not m.isdigit() or not 1 <= int(m) <= 12:
                    raise InvalidTOUScheduleOption(
                        f"Season '{season.get('seasonName', '?')}' has invalid month: '{m}'"
                    )
                m_int = int(m)
                if m_int in seen:
                    raise InvalidTOUScheduleOption(
                        f"Month {m_int} appears in more than one season."
                    )
                seen.add(m_int)
        missing = set(range(1, 13)) - seen
        if missing:
            raise InvalidTOUScheduleOption(
                f"Not all 12 months are covered. Missing: {sorted(missing)}"
            )

    async def set_tou_schedule_multi(
        self,
        strategy_list: list,
        *,
        nem_type: int = 0,
        cover_content: bool = False,
    ) -> dict:
        """Set a full multi-season, multi-day-type TOU schedule.

        .. deprecated::
            For targeted single-season dispatch updates, prefer
            ``set_tou_schedule(touMode, touSchedule=[...], month=N)`` which
            transparently resolves the correct season by date and preserves
            all other seasons. ``set_tou_schedule_multi`` remains the correct
            path for full schedule creation, template restore, or when you need
            independent per-season weekday/weekend splits with distinct rates.

        Unlike set_tou_schedule(), which applies a single detailVoList to all
        seasons and day types, this method accepts a fully-specified strategyList
        where each season and each day type inside it has its own independent
        schedule blocks and pricing rates.

        This maps directly to the saveTouDispatch API payload — designed from
        the captured HAR fixture in tests/fixtures/tou_save_multi_season.json.

        Parameters
        ----------
        strategy_list : list
            List of season strategy dicts. Each entry must contain:
                seasonName : str   — e.g. 'Summer'
                month      : str   — comma-separated months e.g. '10,11,12,1,2,3'
                dayTypeVoList : list — list of day type dicts, each with:
                    dayName     : str   — 'weekday' / 'weekend' / 'everyday'
                    dayType     : int   — 1=weekday, 2=weekend, 3=everyday
                    detailVoList: list  — time blocks (startHourTime, endHourTime,
                                         waveType, name, dispatchId)
                    [optional rate fields]: eleticRatePeak, eleticRateShoulder,
                    eleticRateValley, eleticSellPeak, eleticSellShoulder, ...

        nem_type : int, optional
            NEM type (0=NEM 2.0, 1=NEM 3.0). Default 0. AU systems ignore this.

        cover_content : bool, optional
            Whether to overwrite the tariff template content. Default False.

        Returns
        -------
        dict
            API response from saveTouDispatch (includes touId on success).

        Raises
        ------
        InvalidTOUScheduleOption
            If months are missing, duplicated, or out of range across seasons.
        ValidationError
            If the API call fails.

        Example
        -------
        Use tests/fixtures/tou_save_multi_season.json as a template:
        ::

            with open("tou_save_multi_season.json") as f:
                fixture = json.load(f)
            # Adjust strategy_list entries for your own tariff, then:
            await client.set_tou_schedule_multi(fixture["strategyList"])

        See also: docs/TOU_SCHEDULE_GUIDE.md, docs/API_COOKBOOK.md
        """
        logger.debug(
            f"set_tou_schedule_multi: {len(strategy_list)} seasons for aGate {_mask_serial(self.gateway)}"
        )

        # Validate months cover all 12
        self._validate_strategy_months(strategy_list)

        # Read existing template for metadata
        null = None
        res = await self.get_tou_dispatch_detail()
        template = ((res.get("result") or {}).get("template") or {})

        # Build account info
        account = null
        try:
            gw_res = await self.get_home_gateway_list()
            for gw in (gw_res.get("result") or []):
                account = gw.get("account", null)
                break
        except Exception:
            logger.warning("set_tou_schedule_multi: Could not fetch account from gateway list")

        if template:
            save_template = {
                "id": template.get("id"),
                "gatewayId": self.gateway,
                "electricCompany": template.get("electricCompany") or "Unknown",
                "eletricCompanyId": template.get("eletricCompanyId", -1),
                "sdcpCompanyFlag": null,
                "name": template.get("name") or "Custom",
                "electricityType": template.get("electricityType", 1),
                "workMode": template.get("workMode", 1),
                "countryId": template.get("countryId"),
                "provinceId": template.get("provinceId"),
                "account": account,
                "accountId": -1,
                "accountType": 0,
                "countryEn": template.get("countryEn") or "Australia",
                "countryZh": template.get("countryZh") or "澳大利亚",
                "eleCompanyFullName": template.get("eleCompanyFullName") or "Unknown",
                "tariffName": template.get("name") or "Custom",
                "env": null,
                "gridType": null,
                "mookRunCount": null,
                "priority": null,
                "provinceEn": "",
                "provinceZh": "",
                "solarChargeMin": null,
                "sourceType": null,
                "status": null,
                "templateFromType": null,
                "templateId": null,
                "updateTime": null,
                "derSchdule": "Other",
            }
        else:
            # No existing template — build minimal stub
            save_template = {
                "id": null,
                "gatewayId": self.gateway,
                "electricCompany": null,
                "eletricCompanyId": -1,
                "sdcpCompanyFlag": null,
                "name": null,
                "electricityType": 1,
                "workMode": 1,
                "countryId": null,
                "provinceId": null,
                "account": account,
                "accountId": -1,
                "accountType": 0,
                "countryEn": null,
                "countryZh": null,
                "eleCompanyFullName": null,
                "tariffName": null,
                "env": null,
                "gridType": null,
                "mookRunCount": null,
                "priority": null,
                "provinceEn": "",
                "provinceZh": "",
                "solarChargeMin": null,
                "sourceType": null,
                "status": null,
                "templateFromType": null,
                "templateId": null,
                "updateTime": null,
                "derSchdule": "Other",
            }

        # Normalise strategy_list — preserve persisted IDs, day type metadata, and enrich/preserve all time block properties
        dispatch_list = []
        try:
            if res:
                dispatch_list = (((res.get("result") or {}).get("detailDefaultVo") or {}).get("touDispatchList") or [])
        except Exception:
            pass

        def _get_dispatch_priorities(disp_id):
            for item in dispatch_list:
                if item.get("id") == disp_id:
                    return item.get("solarPriority", ""), item.get("loadPriority", "")
            fallbacks = {
                1: ("1,2,0", "1,2,3"),
                2: ("1,2,0", "1,2,0"),
                3: ("1,2,3", "1,2,0"),
                6: ("1,3,2", "1,3,2"),
                7: ("1,2,0", "1,2,3"),
                8: ("1,2,3", "1,2,0"),
            }
            return fallbacks.get(disp_id, ("", ""))

        normalised = []
        for s in strategy_list:
            day_types = []
            s_id = s.get("id", null)
            for dt in (s.get("dayTypeVoList") or []):
                dt_entry = {
                    "dayName": dt.get("dayName", "weekday"),
                    "dayType": dt.get("dayType", 3),
                    "eleticRatePeak": dt.get("eleticRatePeak"),
                    "eleticRateSharp": dt.get("eleticRateSharp"),
                    "eleticRateShoulder": dt.get("eleticRateShoulder"),
                    "eleticRateValley": dt.get("eleticRateValley"),
                    "eleticRateSuperOffPeak": dt.get("eleticRateSuperOffPeak"),
                    "eleticSellPeak": dt.get("eleticSellPeak"),
                    "eleticSellSharp": dt.get("eleticSellSharp"),
                    "eleticSellShoulder": dt.get("eleticSellShoulder"),
                    "eleticSellValley": dt.get("eleticSellValley"),
                    "eleticSellSuperOffPeak": dt.get("eleticSellSuperOffPeak"),
                }
                # Preserve metadata keys from existing day types
                if "id" in dt:
                    dt_entry["id"] = dt["id"]
                if "ccociateType" in dt:
                    dt_entry["ccociateType"] = dt["ccociateType"]
                if "ladderRate" in dt:
                    dt_entry["ladderRate"] = dt["ladderRate"]
                if "eleticRateGridFee" in dt:
                    dt_entry["eleticRateGridFee"] = dt["eleticRateGridFee"]

                enriched_blocks = []
                for blk in (dt.get("detailVoList") or []):
                    enriched_blk = blk.copy()
                    
                    disp_id = enriched_blk.get("dispatchId")
                    default_solar, default_load = _get_dispatch_priorities(disp_id)
                    
                    defaults = {
                        "id": None,
                        "strategyId": s_id,
                        "briefDescribe": "",
                        "solarPriority": default_solar,
                        "gridDischargeMax": None,
                        "gridChargeMax": None,
                        "chargeMax": None,
                        "chargePower": None,
                        "gridFeedMax": None,
                        "dischargePower": None,
                        "dischargeMax": None,
                        "solarCutoff": 0,
                        "gridMax": None,
                        "loadPriority": default_load,
                        "maxChargeSoc": None,
                        "minDischargeSoc": None,
                        "heatEnable": None,
                        "powerOffApower": None,
                        "offGrid": None,
                        "gcaoMax": None,
                        "rampTime": None,
                        "useModeFlag": 0,
                        "dispatch": None,
                        "buyRate": None,
                        "sellRate": None,
                    }
                    for k, v in defaults.items():
                        if k not in enriched_blk:
                            enriched_blk[k] = v
                    enriched_blocks.append(enriched_blk)

                dt_entry["detailVoList"] = enriched_blocks
                day_types.append(dt_entry)

            normalised.append({
                "id": s_id,
                "seasonName": s.get("seasonName", f"Season {len(normalised) + 1}"),
                "month": s.get("month", ""),
                "templateId": s.get("templateId", null),
                "dayTypeVoList": day_types,
            })

        payload = {
            "template": save_template,
            "strategyList": normalised,
            "nemType": nem_type,
            "coverContentFlag": cover_content,
        }

        logger.debug(
            f"set_tou_schedule_multi: submitting {len(normalised)} seasons to saveTouDispatch"
        )
        res = await self.save_tou_dispatch(payload)
        if res.get("code") == 200:
            tou_id = (res.get("result") or {}).get("id")
            logger.debug(f"set_tou_schedule_multi: success — touId={tou_id}")
        else:
            msg = f"set_tou_schedule_multi: saveTouDispatch failed: {res}"
            logger.error(msg)
            raise ValueError(msg)
        return res

    # ────────────────────────────────────────────────────────────────
    # Real-time TOU price query (FEAT-TOU-CURRENT-PRICE)
    # ────────────────────────────────────────────────────────────────

    async def get_current_tou_price(self, *, now: datetime | None = None, option: int = 0) -> dict:
        """Return the current TOU pricing tier and block details.

        Fetches the active TOU dispatch schedule, determines which day type
        applies (weekday vs weekend), finds the active time block for the
        current time, and returns pricing rates + time remaining in the block.

        Parameters
        ----------
        now : datetime, optional
            Override the current time (useful for testing / dry-run). If None,
            uses datetime.now() (local time, matching aGate system assumption).
        option : int, optional
            0 = Return full comprehensive pricing metadata dictionary.
            1 = Return only the active buy/sell exchange rates for the current tier.

        Returns
        -------
        dict
            {
                "season_name"      : str,        # e.g. 'Summer'
                "day_type"         : int,         # 1=weekday, 2=weekend, 3=everyday
                "day_type_name"    : str,         # 'Weekday' / 'Weekend'
                "block_name"       : str,         # e.g. 'On-peak'
                "wave_type"        : int,         # 0=off-peak, 1=mid, 2=on-peak
                "wave_type_name"   : str,         # 'Off-Peak' / 'Mid-Peak' / 'On-Peak'
                "dispatch_id"      : int,         # dispatch strategy code
                "block_start"      : str,         # 'HH:MM'
                "block_end"        : str,         # 'HH:MM'
                "minutes_remaining": int,         # minutes until block ends
                "buy_rates"        : dict,        # peak/shoulder/valley/off_peak rates
                "sell_rates"       : dict,        # sell_peak/sell_shoulder/... rates
            }
            Returns empty dict if no schedule is configured.

        Raises
        ------
        FranklinWHTimeoutError
            If the API call times out.
        """
        WAVE_TYPE_NAMES = {0: "Off-Peak", 1: "Mid-Peak", 2: "On-Peak", 3: "Super-Peak", 4: "Super-Off-Peak"}
        DAY_TYPE_NAMES  = {1: "Weekday", 2: "Weekend", 3: "Everyday"}

        if now is None:
            now = datetime.now()

        res = await self.get_tou_dispatch_detail()
        result = (res.get("result") or {})
        strategy_list = (result.get("strategyList") or [])
        if not strategy_list:
            logger.debug("get_current_tou_price: no strategyList in response")
            return {}

        # Determine active season by current month
        current_month = now.month
        active_season = None
        for season in strategy_list:
            months = [int(m.strip()) for m in str(season.get("month", "")).split(",") if m.strip().isdigit()]
            if current_month in months:
                active_season = season
                break

        if active_season is None:
            logger.warning(f"get_current_tou_price: month {current_month} not in any season")
            return {}

        # Determine day type: 1=weekday, 2=weekend
        is_weekend = now.weekday() >= 5  # Saturday=5, Sunday=6
        preferred_dt = 2 if is_weekend else 1

        # Find best matching dayTypeVoList entry
        day_types = (active_season.get("dayTypeVoList") or [])
        active_dt = None
        for dt in day_types:
            if dt.get("dayType") == preferred_dt:
                active_dt = dt
                break
        if active_dt is None and day_types:
            # Fallback: everyday (3) or first entry
            for dt in day_types:
                if dt.get("dayType") == 3:
                    active_dt = dt
                    break
            if active_dt is None:
                active_dt = day_types[0]

        if active_dt is None:
            return {}

        # Find active time block
        current_hhmm = now.strftime("%H:%M")
        current_minutes = now.hour * 60 + now.minute
        detail_list = (active_dt.get("detailVoList") or [])
        active_block = None

        for block in detail_list:
            start_str = block.get("startHourTime", "00:00")
            end_str   = block.get("endHourTime", "24:00")
            end_cmp   = "23:59" if end_str == "24:00" else end_str
            start_m   = int(start_str[:2]) * 60 + int(start_str[3:])
            end_m     = int(end_cmp[:2]) * 60 + int(end_cmp[3:])
            if end_str == "24:00":
                end_m += 1  # midnight inclusive
            if start_m <= current_minutes < end_m:
                active_block = block
                break

        if active_block is None:
            logger.warning(f"get_current_tou_price: no block found for {current_hhmm}")
            return {}

        # Calculate minutes remaining in block
        end_str = active_block.get("endHourTime", "24:00")
        if end_str == "24:00":
            end_total = 24 * 60
        else:
            end_total = int(end_str[:2]) * 60 + int(end_str[3:])
        minutes_remaining = end_total - current_minutes

        wave_type = active_block.get("waveType", 0)
        day_type  = active_dt.get("dayType", 3)

        buy_rates = {
            "peak":          active_dt.get("eleticRatePeak"),
            "shoulder":      active_dt.get("eleticRateShoulder"),
            "valley":        active_dt.get("eleticRateValley"),
            "sharp":         active_dt.get("eleticRateSharp"),
            "super_off_peak":active_dt.get("eleticRateSuperOffPeak"),
        }
        sell_rates = {
            "peak":          active_dt.get("eleticSellPeak"),
            "shoulder":      active_dt.get("eleticSellShoulder"),
            "valley":        active_dt.get("eleticSellValley"),
            "sharp":         active_dt.get("eleticSellSharp"),
            "super_off_peak":active_dt.get("eleticSellSuperOffPeak"),
        }

        # Map waveType enum to price dictionary index
        wave_map = {0: "valley", 1: "shoulder", 2: "peak", 3: "sharp", 4: "super_off_peak"}
        active_key = wave_map.get(wave_type, "peak")

        current_buy_rate = buy_rates.get(active_key)
        current_sell_rate = sell_rates.get(active_key)

        if option == 1:
            return {
                "buy_rate": current_buy_rate,
                "sell_rate": current_sell_rate
            }

        return {
            "season_name":       active_season.get("seasonName", ""),
            "day_type":          day_type,
            "day_type_name":     DAY_TYPE_NAMES.get(day_type, "Unknown"),
            "block_name":        active_block.get("name", ""),
            "wave_type":         wave_type,
            "wave_type_name":    WAVE_TYPE_NAMES.get(wave_type, "Unknown"),
            "dispatch_id":       active_block.get("dispatchId"),
            "block_start":       active_block.get("startHourTime"),
            "block_end":         active_block.get("endHourTime"),
            "minutes_remaining": max(0, minutes_remaining),
            "current_buy_rate":  current_buy_rate,
            "current_sell_rate": current_sell_rate,
            "buy_rates":         buy_rates,
            "sell_rates":        sell_rates,
        }

    # ── TOU Health Check ──────────────────────────────────────────────────────

    # dispatchId → expected gateway action for health cross-reference
    _DISPATCH_TO_ACTION = {
        8: "GRID_CHARGE",    # FORCE_CHARGE / GRID_IMPORT
        7: "GRID_EXPORT",    # FORCE_DISCHARGE / GRID_DISCHARGE
        6: "SELF_CONSUME",   # SELF_CONSUMPTION
        3: "SELF_CONSUME",   # SOLAR_CHARGE — battery charges from solar, not forced grid action
        2: "STANDBY",        # explicit standby block
        1: "SELF_CONSUME",   # HOME_LOADS — self-consume mode
        0: "UNKNOWN",        # custom/predefined, no expected run_status
    }

    # run_status int → human label (mirrors franklinwh_cloud/const/modes.py RUN_STATUS)
    _RUN_STATUS_LABELS = {
        0: "Standby",
        1: "Charging",
        2: "Discharging",
        3: "Unknown (3)",
        4: "Unknown (4)",
        5: "Off-Grid Standby",
        6: "Off-Grid Charging",
        7: "Off-Grid Discharging",
        8: "Debug Mode",
        9: "VPP Mode",
    }

    async def get_tou_health(
        self,
        *,
        live_stats: dict = None,
        strict: bool = False,
    ) -> dict:
        """TOU Execution Health Check.

        Cross-references three data sources to determine whether the gateway
        is executing the current TOU schedule block as expected:

          1. get_gateway_tou_list()  — active mode, cloud sync status, stopMode
          2. get_tou_info(1)         — active schedule block + expected dispatch action
          3. get_stats()             — live run_status + grid power (skipped if live_stats passed)

        Parameters
        ----------
        live_stats : dict, optional
            Pre-fetched normalised stats dict (FHAI last_data).
            Must contain 'run_status' (int) and optionally 'grid_kw' (float).
            If provided, avoids an extra get_stats() API call.
        strict : bool, optional
            If True, run_status=Standby during a GRID_CHARGE or GRID_EXPORT block
            is always FAULT. If False (default), it is DEGRADED — acknowledging that
            SOC guards (maxChargeSoc / minDischargeSoc) can legitimately suppress
            forced dispatch.

        Returns
        -------
        dict
            ok                 : bool
            health_status      : 'HEALTHY' | 'DEGRADED' | 'FAULT' | 'UNKNOWN'
            active_mode        : 'Time-of-Use' | 'Self-Consumption' | 'Emergency Backup',
                                 or the mode_list entry's name for other modes
            is_tou_mode        : bool
            sync_status        : 'SYNC_OK' | 'SYNC_PENDING' | 'SYNC_ALERT' | 'UNKNOWN'
            sync_message       : str  (touAlertMessage or '')
            active_block       : dict (from get_tou_info active prefix keys)
            expected_action    : str
            actual_run_status  : int
            actual_run_label   : str
            grid_kw            : float
            fault_reasons      : list[str]
            stop_mode          : int
            grid_charge_en     : int
            tariff_setting_flag: bool
        """
        import asyncio

        fault_reasons = []
        health_status = "UNKNOWN"

        # ── Step 1: mode list (getGatewayTouListV2) ──────────────────────────
        try:
            mode_resp = await self.get_gateway_tou_list()
            result = (mode_resp.get("result") or {})
        except Exception as exc:
            return {
                "ok": False,
                "health_status": "UNKNOWN",
                "error": f"get_gateway_tou_list failed: {exc}",
                "fault_reasons": [f"Could not fetch mode list: {exc}"],
            }

        current_id = result.get("currendId")
        mode_list  = (result.get("list") or [])
        stop_mode  = result.get("stopMode", 0) or 0
        grid_charge_en = result.get("gridChargeEn", 0) or 0
        tariff_setting_flag = bool(result.get("tariffSettingFlag", True))

        # Resolve active workMode and label from currendId
        _WORK_MODE_LABELS = {1: "Time-of-Use", 2: "Self-Consumption", 3: "Emergency Backup"}
        active_work_mode = None
        active_entry_name = None
        for m in mode_list:
            if m.get("id") == current_id:
                active_work_mode = m.get("workMode")
                active_entry_name = m.get("name")
                break
        # Modes 1-3 keep their fixed labels; other modes (e.g. workMode 7,
        # "Smart Energy Dispatch") take the name from their mode_list entry.
        active_mode = (_WORK_MODE_LABELS.get(active_work_mode)
                       or active_entry_name
                       or f"Mode {active_work_mode}")
        is_tou_mode = (active_work_mode == 1)

        # Derive sync_status from touSendStatus / touAlertMessage.
        #
        # All observed values confirmed from HTTP Toolkit HAR corpus (1,253 samples):
        #
        #   null  (1141×) → idle, no pending sync               → SYNC_OK
        #   2      (25×)  → "Package settings are taking effect" → SYNC_PENDING
        #                   Schedule sent, gateway currently applying it.
        #                   Cleared to null once gateway ACK received.
        #   3      (87×)  → "Package settings synchronization of failed,
        #                    please check after setting again"   → SYNC_ALERT
        #                   Cloud did not receive gateway ACK.
        #                   FALSE POSITIVE RISK: gateway may have applied the
        #                   schedule to its local DB without the response
        #                   reaching the cloud platform (e.g. brief disconnect).
        #                   Mobile app shows a modal dialog with the alert message;
        #                   user can tap "Apply Again" to retry.
        tou_send_status   = result.get("touSendStatus")
        tou_alert_message = result.get("touAlertMessage") or ""
        if tou_send_status is None:
            sync_status = "SYNC_OK"
        elif tou_send_status in (3, "3"):
            # Confirmed sync failure sentinel — mobile app surfaces touAlertMessage as modal
            sync_status = "SYNC_ALERT"
        else:
            # Any other non-null value: schedule sent, awaiting gateway ACK
            sync_status = "SYNC_PENDING"

        # ── Step 2: active schedule block ────────────────────────────────────
        active_block = {}
        expected_action = "UNKNOWN"
        try:
            tou_info = await self.get_tou_info(1)
            if tou_info:
                active_block = {k: v for k, v in tou_info.items() if k.startswith("active")}
                dispatch_id = tou_info.get("activeTOUdispatchId", 0)
                expected_action = self._DISPATCH_TO_ACTION.get(dispatch_id, "UNKNOWN")
            else:
                # No schedule block found for today — not a fault
                health_status = "UNKNOWN"
        except Exception as exc:
            fault_reasons.append(f"Could not fetch TOU schedule block: {exc}")
            health_status = "UNKNOWN"

        # ── Step 3: live run_status ───────────────────────────────────────────
        actual_run_status = None
        grid_kw = 0.0
        if live_stats and "run_status" in live_stats:
            actual_run_status = int(live_stats.get("run_status", 0) or 0)
            grid_kw = float(live_stats.get("grid_kw") or live_stats.get("grid_use") or 0.0)
        else:
            try:
                stats = await self.get_stats()
                # get_stats() returns a Stats dataclass or dict
                if hasattr(stats, "run_status"):
                    actual_run_status = int(stats.run_status or 0)
                elif isinstance(stats, dict):
                    actual_run_status = int(stats.get("run_status", 0) or 0)
                    grid_kw = float(stats.get("grid_kw") or stats.get("grid_use") or 0.0)
            except Exception as exc:
                fault_reasons.append(f"Could not fetch live run_status: {exc}")

        actual_run_label = self._RUN_STATUS_LABELS.get(actual_run_status, f"Unknown ({actual_run_status})")

        # ── Step 4: synthesise health verdict ────────────────────────────────
        if not is_tou_mode:
            # Gateway is not in TOU mode — health check is not applicable
            health_status = "UNKNOWN"

        elif stop_mode != 0:
            # Manually stopped by user or firmware override
            health_status = "DEGRADED"
            fault_reasons.append(
                f"Gateway is in stopMode={stop_mode} — TOU schedule execution paused."
            )

        elif expected_action == "UNKNOWN" or actual_run_status is None:
            health_status = "UNKNOWN"

        elif expected_action == "GRID_CHARGE":
            if actual_run_status == 1 and grid_kw > 0:
                health_status = "HEALTHY"
            elif actual_run_status == 1 and grid_kw <= 0:
                # Charging but from solar, not grid — schedule says grid charge
                health_status = "DEGRADED"
                fault_reasons.append(
                    f"Schedule requires GRID_CHARGE but gateway is charging from solar "
                    f"(grid_kw={grid_kw:.2f} kW ≤ 0). gridChargeEn={grid_charge_en}."
                )
            elif actual_run_status == 0:
                health_status = "FAULT" if strict else "DEGRADED"
                fault_reasons.append(
                    f"Schedule block {active_block.get('activeStartTime','?')}–"
                    f"{active_block.get('activeEndTime','?')} requires GRID_CHARGE "
                    f"(dispatchId={dispatch_id}) but run_status is Standby (0). "
                    f"gridChargeEn={grid_charge_en}. SOC guard may be suppressing dispatch."
                )
            else:
                health_status = "FAULT"
                fault_reasons.append(
                    f"Schedule requires GRID_CHARGE but run_status={actual_run_status} "
                    f"({actual_run_label}) with grid_kw={grid_kw:.2f} kW."
                )

        elif expected_action == "GRID_EXPORT":
            if actual_run_status == 2 and grid_kw < 0:
                health_status = "HEALTHY"
            elif actual_run_status == 2 and grid_kw >= 0:
                # Discharging to home, not exporting — partial execution
                health_status = "DEGRADED"
                fault_reasons.append(
                    f"Schedule requires GRID_EXPORT but gateway is discharging to home only "
                    f"(grid_kw={grid_kw:.2f} kW ≥ 0). Grid export may be capped."
                )
            elif actual_run_status == 0:
                health_status = "FAULT" if strict else "DEGRADED"
                fault_reasons.append(
                    f"Schedule block {active_block.get('activeStartTime','?')}–"
                    f"{active_block.get('activeEndTime','?')} requires GRID_EXPORT "
                    f"(dispatchId={dispatch_id}) but run_status is Standby (0). "
                    f"minDischargeSoc guard may be suppressing dispatch."
                )
            else:
                health_status = "FAULT"
                fault_reasons.append(
                    f"Schedule requires GRID_EXPORT but run_status={actual_run_status} "
                    f"({actual_run_label}) with grid_kw={grid_kw:.2f} kW."
                )

        elif expected_action == "SELF_CONSUME":
            # Any of Standby/Charging/Discharging is valid for self-consumption
            if actual_run_status in (0, 1, 2):
                health_status = "HEALTHY"
            elif actual_run_status in (5, 6, 7):
                # Off-grid states during on-grid self-consume — unexpected
                health_status = "DEGRADED"
                fault_reasons.append(
                    f"Schedule is SELF_CONSUME but run_status is {actual_run_label} — "
                    f"gateway appears to be in an off-grid state."
                )
            else:
                health_status = "HEALTHY"  # VPP/Debug/other — not a TOU fault

        elif expected_action == "STANDBY":
            if actual_run_status == 0:
                health_status = "HEALTHY"
            else:
                # Active dispatch during a scheduled standby block — unusual but not necessarily broken
                health_status = "DEGRADED"
                fault_reasons.append(
                    f"Schedule block is STANDBY (dispatchId={dispatch_id}) but gateway "
                    f"run_status is {actual_run_label} ({actual_run_status}). "
                    f"Solar-driven activity may be legitimate."
                )

        else:
            health_status = "HEALTHY"

        # ── touSendStatus != null: independently cap the health verdict ───────
        #
        # When touSendStatus is non-null, the cloud↔gateway schedule sync is
        # either in flight or has failed. We cannot fully trust that the gateway
        # is executing the correct schedule — regardless of what run_status shows.
        #
        # SYNC_ALERT (touSendStatus=3):
        #   The cloud platform confirmed the sync failed. The gateway local DB
        #   may be stale. Cap verdict to DEGRADED even if run_status matched.
        #   False positives exist (gateway may have applied silently), so we do
        #   not escalate to FAULT — but HEALTHY would be misleading.
        #   Surface the touAlertMessage in fault_reasons in all cases.
        #
        # SYNC_PENDING (any other non-null):
        #   Schedule was sent but gateway ACK not yet received. Transition state.
        #   Downgrade HEALTHY → DEGRADED only. FAULT/DEGRADED stay unchanged.
        if sync_status == "SYNC_ALERT":
            if health_status == "HEALTHY":
                health_status = "DEGRADED"
            fault_reasons.insert(0, (
                f"Cloud sync alert (touSendStatus=3): gateway schedule sync failed. "
                f"Message: '{tou_alert_message}'. "
                f"Run 'Reset TOU Mode' to re-apply and re-test. "
                f"Note: false positives occur — gateway may have applied successfully "
                f"without ACK reaching the cloud platform."
            ))
        elif sync_status == "SYNC_PENDING":
            if health_status == "HEALTHY":
                health_status = "DEGRADED"
            fault_reasons.insert(0, (
                f"Schedule sync pending (touSendStatus={tou_send_status}): "
                f"gateway has not yet acknowledged the updated TOU schedule. "
                f"Run status cannot be definitively correlated until sync clears."
            ))

        ok = health_status == "HEALTHY"
        return {
            "ok":                   ok,
            "health_status":        health_status,
            "active_mode":          active_mode,
            "is_tou_mode":          is_tou_mode,
            "sync_status":          sync_status,
            "sync_message":         tou_alert_message,
            "active_block":         active_block,
            "expected_action":      expected_action,
            "actual_run_status":    actual_run_status,
            "actual_run_label":     actual_run_label,
            "grid_kw":              grid_kw,
            "fault_reasons":        fault_reasons,
            "stop_mode":            stop_mode,
            "grid_charge_en":       grid_charge_en,
            "tariff_setting_flag":  tariff_setting_flag,
        }

    async def check_ai_dispatch_invitation(self):
        """Read the Smart Energy Dispatch (AI dispatch) invitation flag.

        Returns the response's ``result`` as received: a bare boolean, not a
        dict. Observed ``false`` in 18 of 18 captures (app 2.26.1,
        2026-12-03) on a gateway that *is* enrolled. INFERRED: it means "no
        invitation pending", so it can't tell an accepted invitation from
        none at all. Don't use it to decide enrolment; use
        :meth:`get_smart_energy_dispatch_status`.

        Returns
        -------
        bool
            The flag as received (``True`` never observed).
        """
        url = self.url_base + "hes-gateway/terminal/aiDispatch/checkAiDispatchInvitation"
        params = {"gatewayId": self.gateway}
        data = await self._get(url, params=params)
        return data.get("result", data)

    async def get_ai_offline_disable_flag(self):
        """Read the AI dispatch "offline disable" flag.

        Returns the response's ``result`` as received: a bare integer, not a
        dict. Observed ``0`` in 18 of 18 captures (app 2.26.1, 2026-12-03)
        on an enrolled gateway. Meaning unknown; no other value seen, so
        nothing here interprets it.

        Returns
        -------
        int
            The flag as received.
        """
        url = self.url_base + "hes-gateway/terminal/aiDispatch/getAiOfflineDisableFlag"
        params = {"gatewayId": self.gateway}
        data = await self._get(url, params=params)
        return data.get("result", data)

    async def get_ai_dispatch_summary(self):
        """Get the Smart Energy Dispatch (AI dispatch) summary for the gateway.

        The app (2.26.1, AU) shows this mode as "Energy Optimiser". The
        response is returned raw; no field is interpreted here.

        CONFIRMED: endpoint and top-level keys from 1 capture (app 2.26.1,
        2026-12-03): ``savingsAmount``, ``savingsAmountByPeriod``, ``battery``
        (``soc``, ``status``, ``reservedSoc``), ``aiDispatchEffectiveTime``,
        ``deviceTime``, ``mergedArrays`` (``solar``, ``load``, ``battery``,
        ``soc``, ``grid``, ``ev``, ``smartLoad``), ``electricityRate``,
        ``tariffName``, ``fromCache``.

        INFERRED (1 sample): each ``mergedArrays`` series has 288 slots, one
        per 5 minutes of the local day. Slots before ``deviceTime`` are
        measured, the slot at it is ``null``, and later slots are a forecast
        in hourly blocks. Disproved by a capture whose series length or
        ``null`` position doesn't line up with ``deviceTime``.

        INFERRED (1 sample, plus the app's "Today's Plan" chart, which draws
        these series solid up to now and dashed after it): battery negative
        = charging, grid positive = importing. In the chart the SoC rises
        while the battery series is below zero. The app labels the
        ``battery`` series "aPowers".

        ASSUMED (owner report, not captured): the forecast is generated only
        when the tariff has rates for every period, so a summary without a
        plan points to missing ``electricityRate`` entries rather than to
        the mode being off. Settled by a capture from a gateway whose tariff
        leaves a period without a rate.

        Returns
        -------
        dict
            The ``result`` object, or the whole response if it has none.
        """
        url = self.url_base + "hes-gateway/terminal/aiDispatch/getAiDispatchSummary"
        params = {"gatewayId": self.gateway}
        data = await self._get(url, params=params)
        return data.get("result", data)

    async def get_ai_dispatch_explanation(self, date=None, lang="en_US",
                                          env_id=None, user_type=1):
        """Get the Smart Energy Dispatch plan explanation for one day.

        This is the text the app shows under "Today's Plan" (app 2.26.1, AU,
        where the mode is called "Energy Optimiser"): a headline, the day's
        dispatch actions and the estimated saving. The response is returned
        raw.

        CONFIRMED (1 capture, app 2.26.1, 2026-12-03): ``POST
        api-smart/ai/assistant/dispatch/explanation`` with no query string
        and a JSON body ``{deviceId, date, lang, userId, envId, userType}``.
        This is a different service from ``hes-gateway``, and its envelope is
        ``{code, msg, data, success}``. ``data`` holds ``type``, ``title``
        and ``data``, and the inner ``data`` holds ``headline``,
        ``dispatchActions`` (each with ``timeRange``, ``startIndex``,
        ``endIndex``, ``strategy``, ``phaseType``, ``phaseName``,
        ``socFrom``, ``socTo``, ``summary``, ``detail``), ``date``,
        ``deviceTimezone`` and ``estimatedSaving`` (``amount``,
        ``currency``, ``symbol``, ``label``).

        CONFIRMED (2 samples: the app capture and 1 live library call,
        2026-12-04): ``startIndex``/``endIndex`` index 288 five-minute slots
        of the local day, with the end index included. In the live call 9
        actions covered 0-287 with no gap or overlap, and each
        ``timeRange`` matched (0-46 = 00:00-03:55). INFERRED: these are the
        same slots as ``get_ai_dispatch_summary()``'s ``mergedArrays``.

        OBSERVED codes (2 samples, meanings not documented): ``strategy``
        ``C``, ``D``, ``E``, ``F``, ``H``, ``UNKNOWN``; ``phaseType``
        ``SELF_CONSUMPTION``, ``APOWER_STANDBY``, ``APOWER_TO_HOME``,
        ``APOWER_TO_HOME_GRID``, ``UNKNOWN`` (the last with phaseName
        "Smart dispatch not running"). ``socFrom``/``socTo`` can be null.

        ``estimatedSaving`` can be absent. It was present in the app capture
        (the mode active, ``amount`` equal to the summary's
        ``savingsAmount``) and absent in the live call (Self-Consumption
        active). INFERRED: it appears only while the mode is running.

        ``envId`` is not required. CONFIRMED by 1 live call without it,
        which returned a full plan (2026-12-04). The app sends its own
        installation ID (``AND-…``, also its push-token ``identity``); this
        library has none, so the field is omitted unless ``env_id`` is given.

        ASSUMED, with what would settle each:

        - ``userType`` 1 is right for a homeowner. The capture sent 1, but
          the login type for a homeowner is 0 (``LOGIN_TYPE_USER``), so it
          is a different code with an unknown meaning.
        - ``date`` is the gateway's local date. It defaults to this
          machine's local date, which matches when both are in the same
          timezone.

        Parameters
        ----------
        date : str, optional
            ``YYYY-MM-DD``. Defaults to today's local date.
        lang : str
            Response language, as the app sends it (``en_US``).
        env_id : str, optional
            The app's installation ID. Omitted when ``None``.
        user_type : int
            Sent as ``userType``; 1 as captured.

        Returns
        -------
        dict
            The ``data`` object, or the whole response if it has none.

        Raises
        ------
        ValueError
            If no ``userId`` is known (it comes from a password login).
        """
        import datetime

        # fetcher.info is refreshed on re-login; self.info is a copy from init.
        info = (getattr(getattr(self, "fetcher", None), "info", None)
                or getattr(self, "info", None) or {})
        user_id = str(info.get("userId") or "")
        if not user_id:
            raise ValueError(
                "get_ai_dispatch_explanation needs the account's userId, "
                "which comes from a password login; none is known."
            )
        payload = {
            "deviceId": self.gateway,
            "date": date or datetime.date.today().isoformat(),
            "lang": lang,
            "userId": user_id,
            "userType": user_type,
        }
        if env_id is not None:
            payload["envId"] = env_id
        url = self.url_base + "api-smart/ai/assistant/dispatch/explanation"
        data = await self._post(url, payload, suppress_params=True,
                                suppress_gateway=True)
        return data.get("data", data)

    async def check_vpp_eligibility(self):
        """Check if the user is eligible for VPP programs.

        Returns
        -------
        dict
            VPP eligibility details
        """
        url = self.url_base + "hes-gateway/terminal/checkUserVppEligibility"
        data = await self._get(url, suppress_params=True, suppress_gateway=True)
        return data.get("result", data)

    async def query_compliance_capacity(self):
        """Query compliance cycling capacity (JA12 compliance details).

        Returns
        -------
        dict
            Compliance cycling capacity details
        """
        url = self.url_base + "hes-gateway/terminal/ja12/queryComplianceCapacity"
        params = {"gatewayId": self.gateway}
        data = await self._get(url, params=params)
        return data.get("result", data)

    async def notify_ai_cache(self):
        """Notify the AI dispatch system to warm or refresh its cache.

        Returns
        -------
        dict
            API response details
        """
        url = self.url_base + "hes-gateway/terminal/tou/notify/ai/cache"
        payload = {"gatewayId": self.gateway}
        data = await self._post(url, payload, suppress_params=True, suppress_gateway=True)
        return data

    async def get_nps_show_tip(self):
        """Get Net Promoter Score (NPS) dialog show status and tips.

        Returns
        -------
        dict
            NPS tips and dialog configuration
        """
        url = self.url_base + "hes-gateway/terminal/nps/getNpsShowTip"
        data = await self._post(url, {}, suppress_params=True, suppress_gateway=True)
        return data.get("result", data)

    async def whether_popup(self, popup_type: int = 4):
        """Check if feedback/popup rating forms should be presented.

        Parameters
        ----------
        popup_type : int, optional
            The feedback popup type, defaults to 4.
        """
        url = self.url_base + "hes-gateway/terminal/feedback/whetherPopUp"
        params = {"gatewayId": self.gateway, "type": str(popup_type)}
        data = await self._get(url, params=params)
        return data.get("result", data)
