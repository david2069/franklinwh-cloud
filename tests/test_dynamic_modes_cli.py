"""FEAT-DYNAMIC-MODES phase 2: the CLI lists modes from the gateway's own list.

Fixtures are shaped like the 2026-12-03 getGatewayTouListV2 captures (app
2.26.1): an enrolled gateway has a workMode 7 entry carrying sdCanEnable,
sdDisableReason and sdLearningDay. Placeholder values only; no real IDs.
Offline: no test here reaches the cloud (AP-13).
"""
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from franklinwh_cloud.cli_commands import support as support_cmd
from franklinwh_cloud.cli_commands.mode import run as mode_run


def _entry(entry_id, work_mode, name, soc, **extra):
    e = {"id": entry_id, "workMode": work_mode, "name": name, "soc": soc,
         "minSoc": 5.0, "maxSoc": 100.0, "editSocFlag": True, "electricityType": 1}
    e.update(extra)
    return e


SED = _entry(9007, 7, "Smart Energy Dispatch", 13.0, sdCanEnable=True,
             sdDisableReason=None, sdLearningDay=None, sdActiveTimeUtc=None)
TOU = _entry(9001, 1, "Time-of-Use ", 20.0)
SELF = _entry(9002, 2, "Self-Consumption", 5.0)
BACKUP = _entry(9003, 3, "Emergency Backup", 100.0)


def _tou_list(entries, current_id):
    return {"code": 200, "result": {"list": entries, "currendId": current_id,
                                    "stopMode": 0, "gridChargeEn": 0,
                                    "backupForeverFlag": 0}}


async def _snapshot(entries, current_id):
    """The support snapshot's operating_modes, built from a mode list alone."""
    ml = _tou_list(entries, current_id)["result"]
    return {"operating_modes": support_cmd.summarise_operating_modes(ml, True, True)}


@pytest.mark.asyncio
class TestSupportOperatingModes:

    async def test_enrolled_gateway_lists_mode_7(self):
        snap = await _snapshot([SED, TOU, SELF, BACKUP], 9002)
        om = snap["operating_modes"]
        assert [m["workMode"] for m in om["modes"]] == [7, 1, 2, 3]
        sed = om["modes"][0]
        assert sed["name"] == "Smart Energy Dispatch"
        assert sed["configured"] is True
        assert sed["available"] is True
        assert sed["soc"] == 13.0
        assert sed["sdCanEnable"] is True
        assert om["smart_energy_dispatch"]["enrolled"] is True

    async def test_active_marks_current_entry_only(self):
        snap = await _snapshot([SED, TOU, SELF, BACKUP], 9002)
        active = [m["workMode"] for m in snap["operating_modes"]["modes"] if m["active"]]
        assert active == [2]

    async def test_display_name_is_stripped(self):
        snap = await _snapshot([SED, TOU, SELF, BACKUP], 9002)
        tou = next(m for m in snap["operating_modes"]["modes"] if m["workMode"] == 1)
        assert tou["displayName"] == "Time-of-Use"
        assert tou["name"] == "Time-Of-Use"       # canonical, unchanged

    async def test_not_enrolled_has_no_mode_7(self):
        snap = await _snapshot([TOU, SELF, BACKUP], 9001)
        om = snap["operating_modes"]
        assert 7 not in [m["workMode"] for m in om["modes"]]
        assert om["smart_energy_dispatch"] == {"enrolled": False, "can_enable": None,
                                               "disable_reason": None, "learning_day": None}

    async def test_sd_can_enable_false_is_not_available_with_reason(self):
        blocked = dict(SED, sdCanEnable=False, sdDisableReason="learning")
        snap = await _snapshot([blocked, TOU, SELF, BACKUP], 9001)
        sed = snap["operating_modes"]["modes"][0]
        assert sed["available"] is False
        assert sed["reason"] == "learning"

    async def test_missing_fixed_mode_still_shown_as_not_configured(self):
        snap = await _snapshot([SELF, BACKUP], 9002)
        tou = next(m for m in snap["operating_modes"]["modes"] if m["workMode"] == 1)
        assert tou["configured"] is False
        assert tou["available"] is False

    async def test_existing_json_keys_kept(self):
        snap = await _snapshot([SED, TOU, SELF, BACKUP], 9002)
        om = snap["operating_modes"]
        for key in ("modes", "stop_mode", "grid_charge_enabled", "backup_forever_flag"):
            assert key in om
        for m in om["modes"]:
            for key in ("workMode", "name", "configured", "available", "reason"):
                assert key in m

    async def test_text_view_shows_sed_and_active(self, capsys):
        snap = await _snapshot([SED, TOU, SELF, BACKUP], 9002)
        with patch.object(support_cmd, "collect_snapshot", AsyncMock(return_value=snap)):
            await support_cmd.run(None)
        out = capsys.readouterr().out
        assert "Smart Energy Dispatch" in out
        assert "Enrolled" in out
        line = next(l for l in out.splitlines() if "Self-Consumption" in l and "Available" in l)
        assert "← active" in line

    async def test_text_view_not_enrolled(self, capsys):
        snap = await _snapshot([TOU, SELF, BACKUP], 9001)
        with patch.object(support_cmd, "collect_snapshot", AsyncMock(return_value=snap)):
            await support_cmd.run(None)
        assert "Not enrolled" in capsys.readouterr().out


def _mode_client():
    client = MagicMock()
    client.set_mode = AsyncMock(return_value=True)
    client.get_available_modes = AsyncMock(return_value=[
        {"workMode": 7, "name": "Smart Energy Dispatch"},
        {"workMode": 1, "name": "Time-of-Use"},
        {"workMode": 2, "name": "Self-Consumption"},
        {"workMode": 3, "name": "Emergency Backup"},
    ])
    return client


@pytest.mark.asyncio
class TestModeCommand:

    async def test_set_sed_message_uses_mode_name(self, capsys):
        client = _mode_client()
        await mode_run(client, set_mode="sed")
        out = capsys.readouterr().out
        assert "Setting mode to Smart Energy Dispatch..." in out
        assert client.set_mode.await_args.kwargs["requestedOperatingMode"] == 7

    async def test_set_tou_message_unchanged(self, capsys):
        await mode_run(_mode_client(), set_mode="tou")
        assert "Setting mode to Time-Of-Use..." in capsys.readouterr().out

    async def test_unknown_mode_hint_lists_gateway_modes(self, capsys):
        client = _mode_client()
        code = await mode_run(client, set_mode="nonsense")
        out = capsys.readouterr().out
        assert code == 1
        client.set_mode.assert_not_called()
        assert "sed (7: Smart Energy Dispatch)" in out
        assert "tou (1: Time-of-Use)" in out

    async def test_unknown_reserve_mode_hint_lists_gateway_modes(self, capsys):
        client = _mode_client()
        client.update_soc = AsyncMock()
        code = await mode_run(client, soc=15, reserve_for="nonsense")
        assert code == 1
        client.update_soc.assert_not_called()
        assert "sed (7: Smart Energy Dispatch)" in capsys.readouterr().out
