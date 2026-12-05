"""FEAT-SET-MODE-7: set_mode() switches to Smart Energy Dispatch (workMode 7).

CONFIRMED request shape from 1 app capture (2.26.1, 2026-12-03):
updateTouModeV2 ...&currendId=<mode7 entry id>&soc=20&oldIndex=3&workMode=7
&stromEn=0&electricityType=1, preceded by notify/ai/cache. The mode-7 list
entry has electricityType null and sdCanEnable true.
See docs/SET_MODE_SMART_ENERGY_DISPATCH_PLAN.md.
"""
from unittest.mock import AsyncMock, patch

import pytest

from franklinwh_cloud.const import MODE_MAP, SMART_ENERGY_DISPATCH
from franklinwh_cloud.exceptions import InvalidOperatingModeOption

MODE7_ID = 4007


def _mode7_entry(**overrides):
    entry = {
        "id": MODE7_ID, "oldIndex": 3, "name": "Smart Energy Dispatch", "soc": 20.0,
        "maxSoc": 100.0, "minSoc": 0.0, "editSocFlag": True, "workMode": 7,
        "electricityType": None, "sdCanEnable": True, "sdDisableReason": None,
        "sdLearningDay": None,
    }
    entry.update(overrides)
    return entry


def _client(mode7=True, **entry_overrides):
    from franklinwh_cloud.client import Client
    c = Client.__new__(Client)
    c.gateway = "10060006AXXXXXXXXX"
    c.url_base = "https://energy.franklinwh.com/"
    c.get_device_composite_info = AsyncMock(return_value={
        "code": 200,
        "result": {"valid": 1, "currentWorkMode": 2, "deviceStatus": 1, "runtimeData": {"mode": 1}},
    })
    modes = [
        {"workMode": 1, "id": 4001, "oldIndex": 3, "name": "Time-of-Use ", "soc": 20.0,
         "editSocFlag": True, "electricityType": None, "maxSoc": 100.0, "minSoc": 0.0},
        {"workMode": 2, "id": 4002, "oldIndex": 2, "name": "Self-Consumption", "soc": 5.0,
         "editSocFlag": True, "electricityType": None, "maxSoc": 100.0, "minSoc": 0.0},
    ]
    if mode7:
        modes.insert(0, _mode7_entry(**entry_overrides))
    c.get_gateway_tou_list = AsyncMock(return_value={"result": {
        "currendId": 4002, "backupForeverFlag": 1, "nextWorkMode": 2,
        "tariffSettingFlag": True, "touSendStatus": 0, "stopMode": 0, "list": modes,
    }})
    c.get_storm_settings = AsyncMock(return_value={"result": {"enableStorm": 0}})
    c.notify_ai_cache = AsyncMock(return_value={"code": 200, "message": "success"})
    c._post = AsyncMock(return_value={"code": 200, "message": "Operate success!",
                                      "result": {"tariffSettingFlag": True}})
    return c


@pytest.mark.asyncio
@pytest.mark.parametrize("alias", [
    7, "7", "smart_energy_dispatch", "Smart Energy Dispatch", "smart-dispatch",
    "SED", "energy_optimiser", "energy_optimizer",
])
async def test_aliases_send_the_app_request(alias):
    c = _client()
    assert await c.set_mode(alias) is True
    url = c._post.call_args[0][0]
    assert "hes-gateway/terminal/tou/updateTouModeV2" in url
    assert "workMode=7" in url
    assert f"currendId={MODE7_ID}" in url
    assert "oldIndex=3" in url
    assert "soc=20" in url
    assert "electricityType=1" in url   # entry has null; app sent 1
    assert "stromEn=0" in url


@pytest.mark.asyncio
async def test_requested_soc_overrides_entry_soc():
    c = _client()
    await c.set_mode("sed", requestedSOC=13)
    assert "soc=13" in c._post.call_args[0][0]


@pytest.mark.asyncio
async def test_notify_ai_cache_runs_before_the_switch():
    c = _client()
    order = []
    c.notify_ai_cache.side_effect = lambda: order.append("notify") or {"code": 200}
    c._post.side_effect = lambda *a, **k: order.append("switch") or {"code": 200}
    await c.set_mode(7)
    assert order == ["notify", "switch"]


@pytest.mark.asyncio
async def test_notify_failure_does_not_block_the_switch():
    c = _client()
    c.notify_ai_cache.side_effect = RuntimeError("HTTP 504")
    assert await c.set_mode(7) is True
    c._post.assert_awaited_once()


@pytest.mark.asyncio
async def test_sd_can_enable_false_refuses_without_writing():
    c = _client(sdCanEnable=False, sdDisableReason="Tariff incomplete")
    with pytest.raises(InvalidOperatingModeOption, match="Tariff incomplete"):
        await c.set_mode(7)
    c._post.assert_not_awaited()
    c.notify_ai_cache.assert_not_awaited()


@pytest.mark.asyncio
async def test_missing_sd_can_enable_does_not_block():
    c = _client()
    del c.get_gateway_tou_list.return_value["result"]["list"][0]["sdCanEnable"]
    assert await c.set_mode(7) is True


@pytest.mark.asyncio
async def test_not_enrolled_refuses_without_writing():
    c = _client(mode7=False)
    with pytest.raises(InvalidOperatingModeOption, match="invitation"):
        await c.set_mode(7)
    c._post.assert_not_awaited()
    c.notify_ai_cache.assert_not_awaited()


@pytest.mark.asyncio
async def test_other_modes_do_not_call_notify_ai_cache():
    c = _client()
    await c.set_mode(2)
    c.notify_ai_cache.assert_not_awaited()
    assert "workMode=2" in c._post.call_args[0][0]


def test_mode_map_is_unchanged():
    """Callers iterate MODE_MAP to list modes; 7 exists only when enrolled."""
    assert SMART_ENERGY_DISPATCH == 7
    assert set(MODE_MAP) == {1, 2, 3}


@pytest.mark.asyncio
@pytest.mark.parametrize("arg", ["sed", "7", "smart_energy_dispatch"])
async def test_cli_mode_set_reaches_set_mode_7(arg):
    from franklinwh_cloud.cli_commands import mode
    client = AsyncMock()
    client.set_mode = AsyncMock(return_value=True)
    with patch("builtins.print"):
        await mode.run(client, set_mode=arg)
    assert client.set_mode.call_args.kwargs["requestedOperatingMode"] == 7


@pytest.mark.asyncio
async def test_slow_notify_is_cut_off_and_the_switch_still_goes(monkeypatch):
    """notify_ai_cache() gets at most NOTIFY_AI_CACHE_WAIT_S (15 s), not 30 s."""
    import asyncio
    import time
    from franklinwh_cloud.mixins import modes as modes_mod
    monkeypatch.setattr(modes_mod, "NOTIFY_AI_CACHE_WAIT_S", 0.05)
    c = _client()

    async def _hang():
        await asyncio.sleep(5)

    c.notify_ai_cache = AsyncMock(side_effect=_hang)
    t0 = time.monotonic()
    assert await c.set_mode("sed") is True
    assert time.monotonic() - t0 < 1
    assert "workMode=7" in c._post.call_args[0][0]


def test_notify_wait_is_15_seconds():
    from franklinwh_cloud.mixins.modes import NOTIFY_AI_CACHE_WAIT_S
    assert NOTIFY_AI_CACHE_WAIT_S == 15.0
