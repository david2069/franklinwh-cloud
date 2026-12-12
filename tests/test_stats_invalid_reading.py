"""DEF-STATS-INVALID-READING-AS-ZEROS: a reply marked ``valid: false`` (or with
no ``runtimeData``) is not a reading.

HAR corpus, getDeviceCompositeInfo replies: valid true with data x20403,
valid false with runtimeData null x98, valid absent with data x93, result
null x16. Before the fix, the 98 were read as a real reading of all zeros
and stored as the last-known-good. Offline: respx mocks only (AP-13).
"""

import httpx
import pytest
import respx

from franklinwh_cloud.client import Client
from franklinwh_cloud.metrics import ClientMetrics
from tests.test_get_stats import SAMPLE_RUNTIME

URL = "https://energy.franklinwh.com/hes-gateway/terminal/getDeviceCompositeInfo"

INVALID = {"valid": False, "deviceStatus": 1, "runtimeData": None,
           "solarHaveVo": None, "currentWorkMode": None}


def _good(**extra):
    result = {"valid": True, "deviceStatus": 1,
              "runtimeData": dict(SAMPLE_RUNTIME, pro_load=[0, 0, 0]),
              "solarHaveVo": {}, "currentWorkMode": 2}
    result.update(extra)
    return httpx.Response(200, json={"code": 200, "result": result})


def _reply(result):
    return httpx.Response(200, json={"code": 200, "result": result})


@pytest.fixture
async def client():
    async with httpx.AsyncClient() as session:
        c = Client.__new__(Client)
        c.gateway = "TEST-GW-001"
        c.snno = 0
        c.url_base = "https://energy.franklinwh.com/"
        c.token = "test-token"
        c.session = session
        c.fetcher = None
        c.metrics = ClientMetrics()
        c.rate_limiter = None
        c.stale_cache = None
        c.edge_tracker = None
        c._not_grid_tied = False
        from franklinwh_cloud.heartbeat import GatewayHeartbeat
        c._heartbeat = GatewayHeartbeat("test-gateway", None)
        yield c


@respx.mock
async def test_first_poll_invalid_is_stale_zeros(client):
    respx.get(URL).mock(return_value=_reply(INVALID))
    stats = await client.get_stats()
    assert stats.is_stale is True
    assert stats.stale_reason == "invalid_reading"
    assert stats.current.battery_soc == 0.0


@respx.mock
async def test_invalid_after_good_returns_last_known(client):
    respx.get(URL).mock(side_effect=[_good(), _reply(INVALID)])
    first = await client.get_stats()
    assert first.is_stale is False
    soc = first.current.battery_soc
    assert soc > 0
    second = await client.get_stats()
    assert second.is_stale is True
    assert second.stale_reason == "invalid_reading"
    assert second.current.battery_soc == soc


@respx.mock
async def test_invalid_is_not_stored_as_last_known(client):
    """good -> invalid -> result null: the last fallback is still the good reading."""
    respx.get(URL).mock(side_effect=[_good(), _reply(INVALID), _reply(None)])
    soc = (await client.get_stats()).current.battery_soc
    await client.get_stats()
    third = await client.get_stats()
    assert third.is_stale is True and third.stale_reason == "empty_payload"
    assert third.current.battery_soc == soc


@respx.mock
async def test_fresh_reading_after_invalid_is_not_stale(client):
    respx.get(URL).mock(side_effect=[_reply(INVALID), _good()])
    await client.get_stats()
    fresh = await client.get_stats()
    assert fresh.is_stale is False and fresh.stale_reason == ""
    assert fresh.current.battery_soc > 0


@pytest.mark.parametrize("runtime", [None, {}])
@respx.mock
async def test_no_runtime_data_is_invalid(client, runtime):
    respx.get(URL).mock(return_value=_reply(
        {"valid": True, "deviceStatus": 1, "runtimeData": runtime,
         "solarHaveVo": {}, "currentWorkMode": 2}))
    stats = await client.get_stats()
    assert stats.is_stale is True and stats.stale_reason == "invalid_reading"


@respx.mock
async def test_missing_valid_with_data_is_accepted(client):
    """93 corpus replies omit "valid" and carry real data."""
    good = _good()
    body = good.json()
    del body["result"]["valid"]
    respx.get(URL).mock(return_value=httpx.Response(200, json=body))
    stats = await client.get_stats()
    assert stats.is_stale is False
    assert stats.current.battery_soc > 0


@respx.mock
async def test_valid_none_with_data_is_accepted(client):
    respx.get(URL).mock(return_value=_good(valid=None))
    stats = await client.get_stats()
    assert stats.is_stale is False


@respx.mock
async def test_invalid_reply_makes_no_extra_calls(client):
    """No 353 / grid-status follow-ups are sent for a reply that isn't a reading."""
    route = respx.get(URL).mock(return_value=_reply(INVALID))
    mqtt = respx.post(url__regex=r".*sendMqtt.*").mock(
        return_value=httpx.Response(500))
    await client.get_stats()
    assert route.call_count == 1
    assert mqtt.call_count == 0
