"""`mode --set` sends nothing when the gateway is already in that mode.

CLI only: `set_mode()` itself is unchanged. The "before" mode is the read
`mode --set` already does for its "from → to" line, so the skip adds no call.
It reports success (✓, exit 0), not a warning. Emergency Backup and a switch
carrying --soc are always sent; --force sends anyway.
Offline: the client is a mock (AP-13); the check delay is 0 (conftest).
"""
import json
import subprocess
import sys

import pytest

from unittest.mock import AsyncMock, MagicMock

from franklinwh_cloud.cli_commands.mode import run as mode_run

IDS = {1: 9001, 2: 9002, 3: 9003, 7: 9007}


def _tou(active_mode, flag=0):
    return {"code": 200, "result": {
        "currendId": IDS[active_mode], "backupForeverFlag": flag,
        "list": [{"id": i, "workMode": wm} for wm, i in IDS.items()]}}


def _client(*reads):
    c = MagicMock()
    c.get_gateway_tou_list = AsyncMock(side_effect=list(reads))
    c.set_mode = AsyncMock(return_value=True)
    c.last_set_mode_response = {"code": 200, "message": "Operate success!"}
    return c


@pytest.mark.asyncio
class TestSkipSameMode:

    @pytest.mark.parametrize("wm, name, label", [
        (2, "self", "Self-Consumption"),
        (1, "tou", "Time-Of-Use"),
        (7, "sed", "Smart Energy Dispatch"),
    ])
    async def test_same_mode_sends_nothing_and_succeeds(self, capsys, wm, name, label):
        c = _client(_tou(wm))
        assert await mode_run(c, set_mode=name) == 0
        cap = capsys.readouterr()
        assert f"Already in {label}, nothing sent" in cap.out
        assert "Switching mode" not in cap.out
        assert cap.err == ""                          # no warning, no error
        c.set_mode.assert_not_awaited()
        assert c.get_gateway_tou_list.await_count == 1   # the read it already did

    async def test_force_sends_anyway(self, capsys):
        c = _client(_tou(2), _tou(2))
        assert await mode_run(c, set_mode="self", force=True) == 0
        assert "Switching mode: Self-Consumption → Self-Consumption" in capsys.readouterr().out
        c.set_mode.assert_awaited_once()

    async def test_backup_to_backup_is_still_sent(self, capsys):
        """A new --duration replaces the running timer, so it is a real change."""
        c = _client(_tou(3), _tou(3, flag=2))
        assert await mode_run(c, set_mode="backup", duration=1440) == 0
        assert "Already in" not in capsys.readouterr().out
        c.set_mode.assert_awaited_once()

    async def test_soc_with_same_mode_is_still_sent(self, capsys):
        c = _client(_tou(2), _tou(2))
        assert await mode_run(c, set_mode="self", soc=10) == 0
        assert "Already in" not in capsys.readouterr().out
        c.set_mode.assert_awaited_once()

    async def test_unreadable_mode_is_still_sent(self, capsys):
        c = _client(RuntimeError("boom"), _tou(2))
        assert await mode_run(c, set_mode="self") == 0
        c.set_mode.assert_awaited_once()

    async def test_different_mode_unchanged(self, capsys):
        c = _client(_tou(2), _tou(1))
        assert await mode_run(c, set_mode="tou") == 0
        assert "Switching mode: Self-Consumption → Time-Of-Use" in capsys.readouterr().out
        c.set_mode.assert_awaited_once()

    async def test_json(self, capsys):
        c = _client(_tou(2))
        assert await mode_run(c, set_mode="self", json_output=True) == 0
        out = json.loads(capsys.readouterr().out)
        assert out["already_in_mode"] is True and out["confirmed"] is True
        assert out["accepted"] is None and out["checks"] == 0
        assert out["from"] == out["to"] == out["gateway_reports"] == "Self-Consumption"
        c.set_mode.assert_not_awaited()


def test_force_flag_in_help():
    r = subprocess.run([sys.executable, "-m", "franklinwh_cloud.cli", "mode", "--help"],
                       capture_output=True, text=True)
    assert "--force" in r.stdout
