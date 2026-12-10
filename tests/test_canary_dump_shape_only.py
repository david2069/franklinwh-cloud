"""DEF-CANARY-DUMPS-RAW-PAYLOAD: the canary dump holds the response's shape
(keys and value types), never its values, and the URL is redacted.

Offline: the trap is called directly with a made-up payload; the dump is
written to a tmp cwd (AP-13, PII policy: placeholders only).
"""
import json

import pytest

from franklinwh_cloud.client import Client, _json_shape

SERIAL = "99900000000000009999"
URL = f"https://example.invalid/hes-gateway/terminal/getDeviceInfoV2?gatewayId={SERIAL}"
PAYLOAD = {"code": 200, "result": {
    "softwareVersion": "APP9.99.0",
    "userName": "Placeholder Person",
    "address": "1 Example Street",
    "sn": SERIAL,
    "list": [{"email": "user@example.com", "soc": 55.5}],
    "bySerial": {SERIAL: {"on": True}},
}}


class _T:
    info = {}


@pytest.fixture
def dump(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    c = Client(_T(), SERIAL, force_state_dir=str(tmp_path / "state"), heartbeat=False)
    c._check_canary_trap(URL, PAYLOAD, {})
    files = list(tmp_path.glob("franklinwh_cloud_survey_dump_*.json"))
    assert len(files) == 1 and c._canary_tripped
    return files[0].read_text()


def test_no_values_in_dump(dump):
    for value in (SERIAL, "Placeholder Person", "1 Example Street",
                  "user@example.com", "55.5"):
        assert value not in dump


def test_shape_and_version_kept(dump):
    d = json.loads(dump)
    assert d["version"] == "APP9.99.0"
    r = d["shape"]["result"]
    assert r["userName"] == "str" and r["sn"] == "str"
    assert r["list"] == {"list_len": 1, "item": {"email": "str", "soc": "float"}}
    assert r["bySerial"] == {"<id>": {"on": "bool"}}
    assert "getDeviceInfoV2" in d["url"]


def test_shape_helper_edge_cases():
    assert _json_shape([]) == {"list_len": 0, "item": None}
    assert _json_shape(None) == "NoneType"
    assert _json_shape({"a": {"b": 1}}) == {"a": {"b": "int"}}
