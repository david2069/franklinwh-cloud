"""DEF-SET-MODE-APP-PARAMS: set_mode() sends the updateTouModeV2 query the app sends.

Evidence (unique requests in hars/, docs/SET_MODE_APP_PARAMS_PLAN.md):
- modes 1/2/7: gatewayId, currendId, soc, oldIndex, workMode, stromEn,
  electricityType; never backupForeverFlag (52/52).
- mode 3: gatewayId, currendId, electricityType, oldIndex, workMode,
  backupForeverFlag, nextWorkMode, [durationMinute]; no soc/stromEn (11/13).
Offline: every call is mocked (AP-13).
"""
from unittest.mock import AsyncMock, MagicMock
from urllib.parse import parse_qsl, urlsplit

import pytest

from franklinwh_cloud.cli_commands.mode import run as mode_run
from franklinwh_cloud.exceptions import InvalidOperatingModeOption
from tests.test_set_mode_smart_energy_dispatch import _client


def _sent(c):
    """(keys in order, dict) of the updateTouModeV2 query."""
    pairs = parse_qsl(urlsplit(c._post.call_args[0][0]).query)
    return [k for k, _ in pairs], dict(pairs)


def _with_backup(c):
    lst = c.get_gateway_tou_list.return_value["result"]["list"]
    lst.append({"workMode": 3, "id": 4003, "oldIndex": 1, "name": "Emergency Backup",
                "soc": 100.0, "editSocFlag": False, "electricityType": None,
                "maxSoc": 100.0, "minSoc": 0.0})
    return c


@pytest.mark.asyncio
class TestNonBackupModes:

    @pytest.mark.parametrize("mode, old_index", [(1, "3"), (2, "2"), (7, "3")])
    async def test_app_keys_in_app_order(self, mode, old_index):
        c = _client()
        assert await c.set_mode(mode) is True
        keys, q = _sent(c)
        assert keys == ["gatewayId", "currendId", "soc", "oldIndex", "workMode",
                        "stromEn", "electricityType"]
        assert q["oldIndex"] == old_index and q["workMode"] == str(mode)

    async def test_caller_backup_flag_ignored_for_other_modes(self):
        c = _client()
        await c.set_mode(2, reqbackupForeverFlag=2)
        assert "backupForeverFlag" not in _sent(c)[1]


@pytest.mark.asyncio
class TestEmergencyBackup:

    async def test_until_changed_by_default(self):
        c = _with_backup(_client())
        c.get_gateway_tou_list.return_value["result"]["backupForeverFlag"] = 2
        assert await c.set_mode(3) is True
        keys, q = _sent(c)
        assert keys == ["gatewayId", "currendId", "electricityType", "oldIndex",
                        "workMode", "backupForeverFlag", "nextWorkMode"]
        assert q == {"gatewayId": c.gateway, "currendId": "4003", "electricityType": "1",
                     "oldIndex": "1", "workMode": "3", "backupForeverFlag": "1",
                     "nextWorkMode": "2"}
        c.get_storm_settings.assert_not_called()

    @pytest.mark.parametrize("flag, minutes", [(0, 30), ("0", 45), (2, 1440), ("2", 4320)])
    async def test_timed_sends_duration(self, flag, minutes):
        c = _with_backup(_client())
        await c.set_mode(3, reqbackupForeverFlag=flag, reqdurationMinutes=minutes)
        keys, q = _sent(c)
        assert keys[-1] == "durationMinute"
        assert q["backupForeverFlag"] == str(flag)
        assert q["durationMinute"] == str(minutes)
        assert q["nextWorkMode"] == "2"
        assert "soc" not in q and "stromEn" not in q

    async def test_next_work_mode_tou(self):
        c = _with_backup(_client())
        await c.set_mode(3, reqbackupForeverFlag=0, reqdurationMinutes=60, reqnextWorkMode=1)
        assert _sent(c)[1]["nextWorkMode"] == "1"

    @pytest.mark.parametrize("kwargs", [
        {"reqbackupForeverFlag": 0, "reqdurationMinutes": 20},
        {"reqbackupForeverFlag": 2, "reqdurationMinutes": 4321},
        {"reqbackupForeverFlag": 0},
        {"reqbackupForeverFlag": 2},
        {"reqbackupForeverFlag": 1, "reqdurationMinutes": 60},
        {"reqbackupForeverFlag": 3},
        {"reqbackupForeverFlag": "x"},
    ])
    async def test_bad_backup_options_raise_before_any_request(self, kwargs):
        c = _with_backup(_client())
        with pytest.raises(InvalidOperatingModeOption):
            await c.set_mode(3, **kwargs)
        c._post.assert_not_called()


def _cli_client():
    client = MagicMock()
    client.set_mode = AsyncMock(return_value=True)
    return client


@pytest.mark.asyncio
class TestCliDurationFlag:

    @pytest.mark.parametrize("duration, flag, minutes", [
        (45, 0, 45), (1439, 0, 1439), (1440, 2, 1440), (4320, 2, 4320), (0, 1, None),
    ])
    async def test_flag_by_length(self, duration, flag, minutes):
        client = _cli_client()
        await mode_run(client, set_mode="backup", duration=duration)
        kw = client.set_mode.await_args.kwargs
        assert kw["reqbackupForeverFlag"] == flag
        assert kw["reqdurationMinutes"] == minutes

    async def test_no_duration_leaves_flag_to_library(self):
        client = _cli_client()
        await mode_run(client, set_mode="backup")
        assert client.set_mode.await_args.kwargs["reqbackupForeverFlag"] is None
