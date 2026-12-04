"""DEF-SENDMQTT-504-NO-RETRY: a sendMqtt read is sent once more when the cloud
gives no answer; a write never is.

Plan: docs/SENDMQTT_READ_RETRY_PLAN.md. Offline only: `_post` is mocked, and
the retry delay is patched to 0.
"""
import ast
import json
import logging
import pathlib

import pytest
from unittest.mock import AsyncMock, MagicMock

from franklinwh_cloud.client import Client
from franklinwh_cloud.exceptions import (
    DeviceTimeoutException,
    FranklinWHError,
    FranklinWHTimeoutError,
    GatewayOfflineException,
    InvalidResponseError,
)
from franklinwh_cloud.heartbeat import GatewayHeartbeat
from franklinwh_cloud.metrics import ClientMetrics

OK = {"code": 200, "message": "Query success!", "result": {"dataArea": "{}"}}
# Envelope as _build_payload lays it out; dataArea last, with a decoy "snno"
# inside to prove only the envelope is renumbered.
WIRE = ('{"lang": "EN_US", "cmdType": 211, "equipNo": "GW", "type": 0, '
        '"timeStamp": 1000, "snno": 1, "len": 11, "crc": "00", '
        '"dataArea": {"snno": 5}}')


def _cdn_504():
    return InvalidResponseError("POST returned a non-JSON body (HTTP 504)",
                                status_code=504, body="<html>504</html>")


def _client(*post_effects, retries=1):
    c = MagicMock(spec=Client)
    c.url_base = "https://example.invalid/"
    c._post = AsyncMock(side_effect=list(post_effects))
    c._heartbeat = GatewayHeartbeat("test-gateway", None)
    c.metrics = ClientMetrics()
    c.mqtt_read_retries = retries
    c.next_snno = MagicMock(return_value=42)
    c._mqtt_send = Client._mqtt_send.__get__(c)
    return c


@pytest.fixture(autouse=True)
def _no_delay(monkeypatch):
    monkeypatch.setattr(Client, "_MQTT_READ_RETRY_DELAY_S", 0)


@pytest.mark.asyncio
class TestReadRetry:

    async def test_504_then_success(self, caplog):
        c = _client(_cdn_504(), OK)
        with caplog.at_level(logging.WARNING, logger="franklinwh_cloud"):
            assert await c._mqtt_send(WIRE, read_only=True) is OK
        assert c._post.await_count == 2
        assert c.metrics.mqtt_read_retries == 1
        assert c.metrics.snapshot()["mqtt_read_retries"] == 1
        msgs = [r.getMessage() for r in caplog.records]
        assert any("HTTP 504" in m and "retry 1 of 1" in m for m in msgs)
        # Nothing from the payload reaches the log (it can carry credentials).
        assert not any("EN_US" in m or "dataArea" in m or "GW" in m for m in msgs)

    async def test_timeout_then_success(self):
        c = _client(FranklinWHTimeoutError("u", 30), OK)
        assert await c._mqtt_send(WIRE, read_only=True) is OK
        assert c._post.await_count == 2

    @pytest.mark.parametrize("status", [502, 503])
    async def test_502_503_also_retried(self, status):
        err = InvalidResponseError("x", status_code=status, body="")
        c = _client(err, OK)
        assert await c._mqtt_send(WIRE, read_only=True) is OK

    async def test_two_failures_raise_the_second(self):
        first, second = _cdn_504(), _cdn_504()
        c = _client(first, second)
        with pytest.raises(InvalidResponseError) as ei:
            await c._mqtt_send(WIRE, read_only=True)
        assert ei.value is second
        assert c._post.await_count == 2

    async def test_retries_zero_switches_it_off(self):
        c = _client(_cdn_504(), OK, retries=0)
        with pytest.raises(InvalidResponseError):
            await c._mqtt_send(WIRE, read_only=True)
        assert c._post.await_count == 1

    async def test_retry_gets_new_snno_envelope_only(self):
        c = _client(_cdn_504(), OK)
        await c._mqtt_send(WIRE, read_only=True)
        resent = c._post.await_args_list[1].args[1]
        body = json.loads(resent)
        assert body["snno"] == 42
        assert body["dataArea"] == {"snno": 5}       # untouched
        assert body["crc"] == "00"

    async def test_heartbeat_resets_after_successful_retry(self):
        c = _client(_cdn_504(), OK)
        await c._mqtt_send(WIRE, read_only=True)
        assert c._heartbeat.snapshot()["consecutive_failures"] == 0


@pytest.mark.asyncio
class TestNeverRetried:

    async def test_write_default_is_not_retried(self):
        c = _client(_cdn_504(), OK)
        with pytest.raises(InvalidResponseError):
            await c._mqtt_send(WIRE)               # read_only defaults to False
        assert c._post.await_count == 1
        assert c.metrics.mqtt_read_retries == 0

    async def test_write_timeout_is_not_retried(self):
        c = _client(FranklinWHTimeoutError("u", 30), OK)
        with pytest.raises(FranklinWHTimeoutError):
            await c._mqtt_send(WIRE)
        assert c._post.await_count == 1

    @pytest.mark.parametrize("response, exc", [
        ({"code": 102, "message": "device timeout"}, DeviceTimeoutException),
        ({"code": 136, "message": "offline"}, GatewayOfflineException),
        ({"code": 429, "message": "rate limited", "result": None}, FranklinWHError),
    ])
    async def test_answers_are_not_retried(self, response, exc):
        c = _client(response, OK)
        with pytest.raises(exc):
            await c._mqtt_send(WIRE, read_only=True)
        assert c._post.await_count == 1

    async def test_http_500_is_not_retried(self):
        c = _client(InvalidResponseError("x", status_code=500, body=""), OK)
        with pytest.raises(InvalidResponseError):
            await c._mqtt_send(WIRE, read_only=True)
        assert c._post.await_count == 1


# ── Which call sites opt in (source scan) ──────────────────────────────

_PKG = pathlib.Path(__file__).resolve().parent.parent / "franklinwh_cloud"

# The 13 read sites from the plan: (file, function) -> number of sends.
EXPECTED_READ_SITES = {
    ("mixins/stats.py", "_status"): 1,
    ("mixins/stats.py", "_switch_status"): 1,
    ("mixins/stats.py", "_switch_usage"): 1,
    ("mixins/devices.py", "get_bms_info"): 2,
    ("mixins/devices.py", "get_smart_circuits_info"): 1,
    ("mixins/devices.py", "get_agate_network_info"): 1,
    ("mixins/devices.py", "get_power_info"): 1,
    ("mixins/devices.py", "get_accessories_power_info"): 1,
    ("mixins/devices.py", "get_network_info"): 1,
    ("mixins/devices.py", "get_wifi_config"): 1,
    ("mixins/devices.py", "get_connection_status"): 1,
    ("mixins/devices.py", "get_network_switches"): 1,
}


def _sends():
    """Yield (file, function, read_only) for every self._mqtt_send(...) call."""
    for path in _PKG.rglob("*.py"):
        tree = ast.parse(path.read_text())
        for fn in ast.walk(tree):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for node in ast.walk(fn):
                if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                        and node.func.attr == "_mqtt_send"):
                    ro = any(k.arg == "read_only" and isinstance(k.value, ast.Constant)
                             and k.value.value is True for k in node.keywords)
                    yield str(path.relative_to(_PKG)), fn.name, ro


def test_exactly_the_planned_read_sites_opt_in():
    found = {}
    for f, fn, ro in _sends():
        if ro:
            found[(f, fn)] = found.get((f, fn), 0) + 1
    assert found == EXPECTED_READ_SITES
    assert sum(found.values()) == 13


def test_no_write_method_opts_in():
    bad = [(f, fn) for f, fn, ro in _sends()
           if ro and (fn.startswith(("set_", "_update_", "led_")) or "write" in fn)]
    assert bad == []


def test_known_writes_still_send():
    """Guard the guard: the write sites exist and don't opt in."""
    writes = {(f, fn) for f, fn, ro in _sends() if not ro}
    assert ("mixins/network.py", "set_wifi_credentials") in writes
    assert ("mixins/devices.py", "_update_smart_circuit_config") in writes
    assert ("mixins/devices.py", "led_light_settings") in writes
