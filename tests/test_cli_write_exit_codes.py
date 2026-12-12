"""DEF-CLI-WRITE-FAIL-EXIT-0: `tou`, `raw`, `sc` and `fetch` exit non-zero
when a write fails.

cli.py used to discard what these four commands returned, and they caught
every exception themselves, so a refused or timed-out write exited 0.

Exit codes after the fix:
    0  success
    1  the write failed or was refused
    2  bad arguments or input; nothing was sent
    5  no answer, or the connection dropped after sending: the change may
       have been applied (cli.EXIT_OUTCOME_UNKNOWN, unchanged)

Offline: cli.async_main is driven with PasswordAuth and Client mocked (AP-13).
"""
import asyncio
import contextlib
import io
import json
import sys
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from franklinwh_cloud import cli
from franklinwh_cloud.cli_commands import tou as tou_cmd
from franklinwh_cloud.exceptions import (
    DeviceTimeoutException, FranklinWHConnectionError, FranklinWHError,
    FranklinWHTimeoutError, InvalidTOUScheduleOption,
)

GW = "99900000000000009999"
BASE = "https://energy.franklinwh.com/"
TIMEOUT = FranklinWHTimeoutError(BASE + "hes-gateway/terminal/tou/saveTouDispatch", 30)


def _client():
    c = AsyncMock()
    c.gateway = GW
    c.url_base = BASE
    c.token = "tok"
    c.info = {}
    c.tou_backup_list = AsyncMock(return_value=[])
    c.get_tou_dispatch_detail = AsyncMock(return_value={"code": 200, "result": {"strategyList": []}})
    return c


def _run(argv, client, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    auth = MagicMock()
    auth.return_value.get_token = AsyncMock(return_value="tok")
    auth.return_value.info = {}
    out, err = io.StringIO(), io.StringIO()
    code = 0
    with patch.object(cli, "PasswordAuth", auth), \
         patch.object(cli, "Client", MagicMock(return_value=client)), \
         patch.object(sys, "argv", ["franklinwh-cli", "-e", "user@example.com",
                                    "-p", "x", "-g", GW] + argv), \
         contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            asyncio.run(asyncio.wait_for(cli.async_main(), 15))
        except SystemExit as e:
            code = e.code or 0
    return code, out.getvalue(), err.getvalue()


# ── tou ──────────────────────────────────────────────────────────

class TestTou:

    def test_set_ok_exits_0(self, monkeypatch, tmp_path):
        c = _client()
        c.set_tou_schedule = AsyncMock(return_value={"code": 200, "result": {"id": 7}})
        code, out, _ = _run(["tou", "--set", "SELF"], c, monkeypatch, tmp_path)
        assert code == 0
        assert "touId=7" in out

    def test_set_timeout_exits_5_with_readback(self, monkeypatch, tmp_path):
        c = _client()
        c.set_tou_schedule = AsyncMock(side_effect=TIMEOUT)
        code, _, err = _run(["tou", "--set", "SELF"], c, monkeypatch, tmp_path)
        assert code == cli.EXIT_OUTCOME_UNKNOWN == 5
        assert "may already have been applied" in err
        assert "franklinwh-cli tou" in err

    def test_set_connection_dropped_exits_5(self, monkeypatch, tmp_path):
        c = _client()
        c.set_tou_schedule = AsyncMock(side_effect=FranklinWHConnectionError(
            BASE, httpx.RemoteProtocolError("reset"), may_have_reached_server=True))
        code, _, _ = _run(["tou", "--set", "SELF"], c, monkeypatch, tmp_path)
        assert code == 5

    def test_set_never_connected_exits_1(self, monkeypatch, tmp_path):
        c = _client()
        c.set_tou_schedule = AsyncMock(side_effect=FranklinWHConnectionError(
            BASE, httpx.ConnectError("refused"), may_have_reached_server=False))
        code, _, _ = _run(["tou", "--set", "SELF"], c, monkeypatch, tmp_path)
        assert code == 1

    def test_set_raises_refusal_exits_1(self, monkeypatch, tmp_path):
        c = _client()
        c.set_tou_schedule = AsyncMock(side_effect=FranklinWHError("refused", code=400))
        code, _, err = _run(["tou", "--set", "SELF"], c, monkeypatch, tmp_path)
        assert code == 1
        assert "refused" in err

    def test_set_refused_reply_exits_1(self, monkeypatch, tmp_path):
        c = _client()
        c.set_tou_schedule = AsyncMock(return_value={"code": 400, "message": "refused"})
        code, _, _ = _run(["tou", "--set", "SELF"], c, monkeypatch, tmp_path)
        assert code == 1

    def test_set_refused_reply_json_exits_1(self, monkeypatch, tmp_path):
        c = _client()
        c.set_tou_schedule = AsyncMock(return_value={"code": 400, "message": "refused"})
        code, out, _ = _run(["--json", "tou", "--set", "SELF"], c, monkeypatch, tmp_path)
        assert code == 1
        assert json.loads(out)["code"] == 400

    def test_validation_error_exits_2(self, monkeypatch, tmp_path):
        c = _client()
        c.set_tou_schedule = AsyncMock(side_effect=InvalidTOUScheduleOption("bad block"))
        code, _, _ = _run(["tou", "--set", "SELF"], c, monkeypatch, tmp_path)
        assert code == 2

    def test_unknown_dispatch_mode_exits_2_and_sends_nothing(self, monkeypatch, tmp_path):
        c = _client()
        c.set_tou_schedule = AsyncMock()
        code, _, _ = _run(["tou", "--set", "NOPE"], c, monkeypatch, tmp_path)
        assert code == 2
        c.set_tou_schedule.assert_not_awaited()

    def test_missing_schedule_file_exits_2(self, monkeypatch, tmp_path):
        c = _client()
        c.set_tou_schedule = AsyncMock()
        code, _, _ = _run(["tou", "--set", "CUSTOM", "--file", "missing.json"],
                          c, monkeypatch, tmp_path)
        assert code == 2
        c.set_tou_schedule.assert_not_awaited()

    def test_failed_readback_after_save_still_exits_0(self, monkeypatch, tmp_path):
        """The save was accepted; a failed follow-up read is a warning, not a failure."""
        c = _client()
        c.set_tou_schedule = AsyncMock(return_value={"code": 200, "result": {"id": 7}})
        monkeypatch.setattr(tou_cmd, "_handle_next", AsyncMock(side_effect=TIMEOUT))
        code, out, _ = _run(["tou", "--set", "SELF"], c, monkeypatch, tmp_path)
        assert code == 0
        assert "Schedule saved, but the follow-up failed" in out

    @pytest.mark.parametrize("reply, side_effect, expected", [
        ({"code": 200, "result": {"id": 3}}, None, 0),
        ({"code": 500, "message": "no"}, None, 1),
        (None, ValueError("saveTouDispatch failed"), 1),
        (None, TIMEOUT, 5),
    ])
    def test_multi_season(self, monkeypatch, tmp_path, reply, side_effect, expected):
        (tmp_path / "ms.json").write_text(json.dumps({"strategyList": [{"month": "1"}]}))
        c = _client()
        c.set_tou_schedule_multi = AsyncMock(return_value=reply, side_effect=side_effect)
        code, _, _ = _run(["tou", "--multi-season", "ms.json"], c, monkeypatch, tmp_path)
        assert code == expected

    def test_read_only_tou_still_exits_0(self, monkeypatch, tmp_path):
        c = _client()
        code, _, _ = _run(["tou"], c, monkeypatch, tmp_path)
        assert code == 0


# ── raw ──────────────────────────────────────────────────────────

class TestRaw:

    def test_timeout_exits_5(self, monkeypatch, tmp_path):
        c = _client()
        c.set_mode = AsyncMock(side_effect=TIMEOUT)
        code, _, err = _run(["raw", "set_mode", "1"], c, monkeypatch, tmp_path)
        assert code == 5
        assert "may already have been applied" in err

    def test_error_exits_1(self, monkeypatch, tmp_path):
        c = _client()
        c.get_stats = AsyncMock(side_effect=DeviceTimeoutException("no answer"))
        code, _, _ = _run(["raw", "get_stats"], c, monkeypatch, tmp_path)
        assert code == 1

    def test_false_result_exits_1(self, monkeypatch, tmp_path):
        c = _client()
        c.set_mode = AsyncMock(return_value=False)
        code, _, err = _run(["raw", "set_mode", "1"], c, monkeypatch, tmp_path)
        assert code == 1
        assert "returned False" in err

    def test_ok_exits_0(self, monkeypatch, tmp_path):
        c = _client()
        c.get_mode = AsyncMock(return_value={"workMode": 2})
        code, _, _ = _run(["raw", "get_mode"], c, monkeypatch, tmp_path)
        assert code == 0

    def test_missing_args_exits_2(self, monkeypatch, tmp_path):
        c = _client()
        c.get_power_by_day = AsyncMock()
        code, _, _ = _run(["raw", "get_power_by_day"], c, monkeypatch, tmp_path)
        assert code == 2
        c.get_power_by_day.assert_not_awaited()


# ── sc ───────────────────────────────────────────────────────────

class TestSc:

    def test_schedule_not_stored_exits_1(self, monkeypatch, tmp_path):
        c = _client()
        c.set_smart_circuit_schedule = AsyncMock(return_value={"verified": False, "mismatches": []})
        code, out, _ = _run(["sc", "--set-schedule", "1", "--window", "12:00-13:00", "--yes"],
                            c, monkeypatch, tmp_path)
        assert code == 1
        assert "NOT STORED" in out

    def test_bad_window_exits_2(self, monkeypatch, tmp_path):
        c = _client()
        c.set_smart_circuit_schedule = AsyncMock()
        code, _, _ = _run(["sc", "--set-schedule", "1", "--window", "garbage", "--yes"],
                          c, monkeypatch, tmp_path)
        assert code == 2
        c.set_smart_circuit_schedule.assert_not_awaited()

    def test_list_read_failure_exits_1(self, monkeypatch, tmp_path):
        c = _client()
        c.get_smart_circuits = AsyncMock(side_effect=FranklinWHError("boom", code=500))
        code, _, _ = _run(["sc"], c, monkeypatch, tmp_path)
        assert code == 1

    def test_switch_on_ok_exits_0(self, monkeypatch, tmp_path):
        c = _client()
        c.set_smart_switch_state = AsyncMock(return_value={"code": 200})
        code, _, _ = _run(["sc", "--on", "1"], c, monkeypatch, tmp_path)
        assert code == 0

    def test_switch_on_timeout_exits_5(self, monkeypatch, tmp_path):
        c = _client()
        c.set_smart_switch_state = AsyncMock(side_effect=TIMEOUT)
        code, _, _ = _run(["sc", "--on", "1"], c, monkeypatch, tmp_path)
        assert code == 5


# ── fetch ────────────────────────────────────────────────────────

def _resp(status, body, method="POST"):
    return httpx.Response(status, json=body, request=httpx.Request(method, BASE + "x"))


class TestFetch:

    @pytest.mark.parametrize("status, body, expected", [
        (200, {"code": 200, "result": {}}, 0),
        (200, {"success": True, "code": 0}, 0),
        (200, {"result": {}}, 0),
        (200, {"code": 400, "message": "refused"}, 1),
        (500, {"message": "error"}, 1),
    ])
    def test_post_status(self, monkeypatch, tmp_path, status, body, expected):
        c = _client()
        c.session = MagicMock()
        c.session.post = AsyncMock(return_value=_resp(status, body))
        code, _, _ = _run(["fetch", "POST", "/hes-gateway/x", "--data", "{}"],
                          c, monkeypatch, tmp_path)
        assert code == expected

    def test_post_json_refused_exits_1(self, monkeypatch, tmp_path):
        c = _client()
        c.session = MagicMock()
        c.session.post = AsyncMock(return_value=_resp(200, {"code": 400}))
        code, out, _ = _run(["--json", "fetch", "POST", "/hes-gateway/x", "--data", "{}"],
                            c, monkeypatch, tmp_path)
        assert code == 1
        assert json.loads(out)["body"]["code"] == 400

    def test_post_timeout_exits_5(self, monkeypatch, tmp_path):
        c = _client()
        c.session = MagicMock()
        c.session.post = AsyncMock(side_effect=httpx.ReadTimeout("slow"))
        code, _, err = _run(["fetch", "POST", "/hes-gateway/x", "--data", "{}"],
                            c, monkeypatch, tmp_path)
        assert code == 5
        assert "may already have been applied" in err

    def test_post_never_connected_exits_1(self, monkeypatch, tmp_path):
        c = _client()
        c.session = MagicMock()
        c.session.post = AsyncMock(side_effect=httpx.ConnectError("refused"))
        code, _, _ = _run(["fetch", "POST", "/hes-gateway/x", "--data", "{}"],
                          c, monkeypatch, tmp_path)
        assert code == 1

    def test_get_timeout_exits_1(self, monkeypatch, tmp_path):
        c = _client()
        c.session = MagicMock()
        c.session.get = AsyncMock(side_effect=httpx.ReadTimeout("slow"))
        code, _, _ = _run(["fetch", "GET", "/hes-gateway/x"], c, monkeypatch, tmp_path)
        assert code == 1

    def test_bad_json_exits_2(self, monkeypatch, tmp_path):
        c = _client()
        c.session = MagicMock()
        c.session.post = AsyncMock()
        code, _, _ = _run(["fetch", "POST", "/hes-gateway/x", "--data", "{nope"],
                          c, monkeypatch, tmp_path)
        assert code == 2
        c.session.post.assert_not_awaited()
