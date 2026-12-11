"""scripts/probe_mqtt_cmdtypes.py: reads only, and never outputs text values.

Offline: the client is a fake (AP-13). The probe itself is owner-run.
"""
import importlib.util
import json
import pathlib

import pytest

from franklinwh_cloud.exceptions import DeviceTimeoutException, FranklinWHError

_PATH = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "probe_mqtt_cmdtypes.py"
_spec = importlib.util.spec_from_file_location("probe_mqtt_cmdtypes", _PATH)
probe_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(probe_mod)

GW = "FAKEGW0000000000001234"
REPLY_311 = {"SwMerge": 0, "Sw1Name": "Pool pump", "Sw1Mode": 1, "Sw1ProLoad": 0,
             "Sw1Time": ["2026-09-18 12:00"], "order": GW, "userId": 424242,
             "Sw1TimeEn": [1, 1, 0, 0]}
REPLY_387 = {"merge": [1, 2], "smartSwitch": [
    {"name": "Hot water", "openAction": 2, "socThreshold": 20, "schedule": {"start": "07:00"}}]}


class _Fake:
    gateway = GW
    mqtt_read_retries = 1

    def __init__(self, replies):
        self.replies = replies
        self.sent = []

    def _build_payload(self, cmd, data):
        return (cmd, json.dumps(data))

    async def _mqtt_send(self, payload, *, read_only=False):
        cmd, data = payload
        self.sent.append((cmd, json.loads(data), read_only, self.mqtt_read_retries))
        r = self.replies[cmd]
        if isinstance(r, BaseException):
            raise r
        return {"code": 200, "message": "ok", "result": {"dataArea": json.dumps(r), "rid": 1}}


async def _nosleep(_):
    pass


def _run(fake, cmds, numbers):
    import asyncio
    return asyncio.run(probe_mod.probe(fake, cmds, numbers=numbers, sleep=_nosleep,
                                       progress=lambda m: None))


@pytest.mark.parametrize("numbers", [False, True])
def test_reads_only_once_each_no_retry(numbers):
    f = _Fake({311: REPLY_311, 203: {"pro_load": [0, 0, 0]}, 387: REPLY_387, 353: {}, 389: {}})
    _run(f, probe_mod.DEFAULT_ORDER, numbers)
    assert [s[0] for s in f.sent] == [311, 203, 387, 353, 389]
    forms = {s[0]: s[1] for s in f.sent}
    assert forms[203] == {"opt": 1, "refreshData": 1}          # app's read form (935 captures)
    assert all(forms[c] == {"opt": 0} for c in (311, 353, 387, 389))
    assert all(s[2] is True and s[3] == 0 for s in f.sent)


def test_unlisted_cmdtype_refused_before_sending():
    f = _Fake({})
    with pytest.raises(ValueError):
        _run(f, (311, 211), False)
    assert f.sent == []
    with pytest.raises(SystemExit):
        probe_mod._parser().parse_args(["--cmd", "211"])


@pytest.mark.parametrize("numbers", [False, True])
def test_no_text_or_id_values_in_output(numbers):
    f = _Fake({311: REPLY_311, 387: REPLY_387})
    text = json.dumps(_run(f, (311, 387), numbers))
    for secret in ("Pool pump", "Hot water", GW, "424242", "2026-09-18", "07:00"):
        assert secret not in text


def test_numbers_mode_keeps_mapping_fields():
    f = _Fake({311: REPLY_311, 387: REPLY_387})
    r311, r387 = _run(f, (311, 387), True)
    assert r311["dataArea"]["Sw1Mode"] == 1 and r311["dataArea"]["Sw1ProLoad"] == 0
    assert r311["dataArea"]["Sw1TimeEn"] == [1, 1, 0, 0]
    assert r311["dataArea"]["userId"] == "<masked>"
    assert r387["dataArea"]["merge"] == [1, 2]
    assert r387["dataArea"]["smartSwitch"][0]["openAction"] == 2


def test_shape_mode_has_no_numbers():
    f = _Fake({311: REPLY_311})
    (r,) = _run(f, (311,), False)
    assert r["dataArea"]["Sw1Mode"] == "int"
    assert r["result_keys"] == ["rid"]


def test_errors_recorded_and_probing_continues():
    f = _Fake({387: DeviceTimeoutException(f"no reply from {GW}"),
               389: FranklinWHError("bad cmd", code=400), 311: REPLY_311})
    r387, r389, r311 = _run(f, (387, 389, 311), False)
    assert r387["outcome"] == "error" and r387["error_type"] == "DeviceTimeoutException"
    assert GW not in r387["message"]
    assert r389["code"] == 400
    assert r311["outcome"] == "answered"


# ── scripts/har_smart_circuit_state.py (offline HAR counts) ──────────────────

_HPATH = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "har_smart_circuit_state.py"
_hspec = importlib.util.spec_from_file_location("har_smart_circuit_state", _HPATH)
har_mod = importlib.util.module_from_spec(_hspec)
_hspec.loader.exec_module(har_mod)


def _entry(t, cmd, area, reply):
    return {"startedDateTime": f"2026-09-18T12:00:{t:02d}Z",
            "request": {"url": "https://x/hes-gateway/terminal/sendMqtt",
                        "postData": {"text": json.dumps({"cmdType": cmd, "dataArea": area})}},
            "response": {"content": {"text": json.dumps(
                {"code": 200, "result": {"dataArea": json.dumps(reply)}})}}}


def test_har_tool_counts(tmp_path, capsys):
    read = {"Sw1Mode": 1, "Sw1ProLoad": 1, "Sw2Mode": 0, "Sw2ProLoad": 0,
            "Sw3Mode": 1, "Sw3ProLoad": 0, "Sw1Name": "Pool pump"}
    write = {"opt": 1, "SwMerge": 0, "Sw1MsgType": 1, "Sw1Mode": 1, "Sw1ProLoad": 0,
             "Sw2MsgType": 0, "Sw3MsgType": 0}
    har = {"log": {"entries": [
        _entry(1, 311, {"opt": 0}, read),
        _entry(5, 203, {"opt": 1, "refreshData": 1}, {"pro_load": [1, 0, 0]}),
        _entry(9, 311, write, {"result": 0}),
    ]}}
    (tmp_path / "a.har").write_text(json.dumps(har))
    r = har_mod.analyse(str(tmp_path))
    assert r["writes"] == {(1, 1, 1, 0): 1}
    assert r["reads"][(1, 1, 1)] == 1 and r["reads"][(3, 1, 0)] == 1
    assert r["pairs"] == {((1, 0, 1), (1, 0, 0)): 1}
    har_mod.main([str(tmp_path)])
    out = capsys.readouterr().out
    assert "Pool pump" not in out and "387/389 present: False" in out


def test_progress_reported_per_command():
    import asyncio
    lines = []
    f = _Fake({311: REPLY_311, 387: DeviceTimeoutException("x")})
    asyncio.run(probe_mod.probe(f, (311, 387), sleep=_nosleep, progress=lines.append))
    assert len(lines) == 4 and "311" in lines[0] and "answered" in lines[1]
    assert "387" in lines[2] and "DeviceTimeoutException" in lines[3]
    assert not any(GW in l or "Pool pump" in l for l in lines)
