"""`mode --set` says from → to and confirms from the gateway's own mode list.

It used to print "✓ Mode set" even when set_mode() returned False. Now ✓
only when getGatewayTouListV2's currendId entry shows the new mode. The
switch is sent once; only the read-back repeats (up to 3 checks).
Offline: the client is a mock (AP-13); the check delay is 0 (conftest).
"""
import json
from unittest.mock import AsyncMock, MagicMock

import pytest

from franklinwh_cloud.cli_commands import mode as mode_cmd
from franklinwh_cloud.cli_commands.mode import run as mode_run

IDS = {1: 9001, 2: 9002, 3: 9003, 7: 9007}


def _tou(active_mode, flag=0):
    return {"code": 200, "result": {
        "currendId": IDS[active_mode], "backupForeverFlag": flag,
        "list": [{"id": i, "workMode": wm} for wm, i in IDS.items()]}}


def _client(*reads, accepted=True, reply=None):
    c = MagicMock()
    c.get_gateway_tou_list = AsyncMock(side_effect=list(reads))
    c.set_mode = AsyncMock(return_value=accepted)
    c.last_set_mode_response = reply or ({"code": 200, "message": "Operate success!"}
                                         if accepted else {"code": 400, "message": "nope"})
    return c


@pytest.mark.asyncio
class TestSwitchAndConfirm:

    async def test_confirmed_first_check(self, capsys):
        c = _client(_tou(2), _tou(3, flag=0))
        code = await mode_run(c, set_mode="backup", duration=30)
        out = capsys.readouterr().out
        assert code == 0
        assert "Switching mode: Self-Consumption → Emergency Backup (30 min, then Self-Consumption)" in out
        assert "Request accepted" in out and "cloud" not in out
        assert "Confirmed ..." in out and "check 1 of 3, timed" in out
        assert "Now in Emergency Backup" in out
        c.set_mode.assert_awaited_once()

    async def test_confirmed_on_third_check(self, capsys):
        c = _client(_tou(2), _tou(2), _tou(2), _tou(1))
        assert await mode_run(c, set_mode="tou") == 0
        assert "check 3 of 3" in capsys.readouterr().out
        c.set_mode.assert_awaited_once()           # never re-sent

    async def test_not_confirmed(self, capsys):
        c = _client(_tou(2), _tou(2), _tou(2), _tou(2))
        code = await mode_run(c, set_mode="backup", duration=1440)
        out = capsys.readouterr().out
        assert code == 1
        assert "(24 h, then Self-Consumption)" in out
        assert "Not confirmed" in out and "gateway still reports Self-Consumption" in out
        assert "✓" not in out
        c.set_mode.assert_awaited_once()

    async def test_refused_shows_cloud_message_and_no_tick(self, capsys):
        c = _client(_tou(2), accepted=False,
                    reply={"code": 400, "message": "Backup timing requires a minimum of 30 minutes."})
        code = await mode_run(c, set_mode="backup", duration=30)
        cap = capsys.readouterr()
        assert code == 1
        assert "Request refused: Backup timing requires a minimum of 30 minutes." in cap.err
        assert "✓" not in cap.out
        assert c.get_gateway_tou_list.await_count == 1   # no read-back after a refusal

    async def test_until_changed_label(self, capsys):
        c = _client(_tou(2), _tou(3, flag=1))
        await mode_run(c, set_mode="backup")
        out = capsys.readouterr().out
        assert "→ Emergency Backup (until changed)" in out
        assert "until changed)" in out.split("Confirmed")[1]

    async def test_unreadable_before_still_switches(self, capsys):
        c = _client(RuntimeError("boom"), _tou(7))
        assert await mode_run(c, set_mode="sed") == 0
        assert "unknown mode → Smart Energy Dispatch" in capsys.readouterr().out

    async def test_queued_offline_is_not_a_tick(self, capsys):
        c = _client(_tou(2), _tou(2), _tou(2), _tou(2),
                    reply={"code": 176, "message": "queued"})
        assert await mode_run(c, set_mode="tou") == 1
        assert "Request queued (gateway offline)" in capsys.readouterr().out

    async def test_json(self, capsys):
        c = _client(_tou(2), _tou(1))
        assert await mode_run(c, set_mode="tou", json_output=True) == 0
        out = json.loads(capsys.readouterr().out)
        assert out["from"] == "Self-Consumption" and out["to"] == "Time-Of-Use"
        assert out["accepted"] is True and out["confirmed"] is True
        assert out["checks"] == 1 and isinstance(out["elapsed_s"], float)

    async def test_json_refused(self, capsys):
        c = _client(_tou(2), accepted=False)
        assert await mode_run(c, set_mode="tou", json_output=True) == 1
        out = json.loads(capsys.readouterr().out)
        assert out["accepted"] is False and out["refused"]["message"] == "nope"


def test_duration_text():
    assert mode_cmd._duration_text(30) == "30 min"
    assert mode_cmd._duration_text(90) == "1 h 30 min"
    assert mode_cmd._duration_text(4320) == "72 h"
