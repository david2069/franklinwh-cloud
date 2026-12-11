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
    return asyncio.run(probe_mod.probe(fake, cmds, numbers=numbers, sleep=_nosleep))


@pytest.mark.parametrize("numbers", [False, True])
def test_reads_only_once_each_no_retry(numbers):
    f = _Fake({311: REPLY_311, 387: REPLY_387, 353: {}, 389: {}})
    _run(f, (311, 387, 353, 389), numbers)
    assert [s[0] for s in f.sent] == [311, 387, 353, 389]
    assert all(s[1] == {"opt": 0} and s[2] is True and s[3] == 0 for s in f.sent)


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
