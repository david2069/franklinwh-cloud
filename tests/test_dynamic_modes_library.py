"""FEAT-DYNAMIC-MODES phase 1: library side.

Mode list shape from 4 captures (app 2.26.1, 2026-12-03, one enrolled AU
gateway); ids are placeholders. See docs/DYNAMIC_OPERATING_MODES_PLAN.md.
"""
from unittest.mock import AsyncMock

import pytest

from franklinwh_cloud.const import CANONICAL_MODE_NAMES, MODE_MAP, OPERATING_MODES

SED = {"id": 4007, "workMode": 7, "oldIndex": 3, "name": "Smart Energy Dispatch",
       "soc": 13.0, "minSoc": 0.0, "maxSoc": 100.0, "editSocFlag": True,
       "electricityType": None, "sdCanEnable": True, "sdDisableReason": None,
       "sdLearningDay": None, "sdActiveTimeUtc": "2026-12-03T06:23:48Z"}
TOU = {"id": 4001, "workMode": 1, "name": "Time-of-Use ", "soc": 20.0,
       "minSoc": 0.0, "maxSoc": 100.0, "editSocFlag": True}
SELF = {"id": 4002, "workMode": 2, "name": "Self-Consumption", "soc": 5.0,
        "minSoc": 0.0, "maxSoc": 100.0, "editSocFlag": True}
BACKUP = {"id": 4003, "workMode": 3, "name": "Emergency Backup", "soc": 100.0,
          "minSoc": 0.0, "maxSoc": 100.0, "editSocFlag": False}


def _client(entries, current_id=4002):
    from franklinwh_cloud.client import Client
    c = Client.__new__(Client)
    c.gateway = "10060006AXXXXXXXXX"
    c.get_gateway_tou_list = AsyncMock(return_value={
        "code": 200, "result": {"currendId": current_id, "list": entries}})
    return c


# ── Canonical names (static, no API call) ────────────────────────────

def test_canonical_names_match_operating_modes_for_1_to_3():
    """DEF-DYNAMIC-MODE-REVERT: 1-3 must not change for existing clients."""
    for wm in (1, 2, 3):
        assert CANONICAL_MODE_NAMES[wm] == OPERATING_MODES[wm]
    assert CANONICAL_MODE_NAMES[7] == "Smart Energy Dispatch"
    assert set(MODE_MAP) == {1, 2, 3}


async def test_operating_mode_name_names_mode_7_without_an_api_call():
    """DEF-STATS-MODE-7-UNNAMED."""
    c = _client([])
    assert await c.get_operating_mode_name(7) == "Smart Energy Dispatch"
    assert await c.get_operating_mode_name(99) == "Mode 99"
    c.get_gateway_tou_list.assert_not_awaited()


# ── get_available_modes() ─────────────────────────────────────────────

async def test_available_modes_follow_the_gateway_list():
    c = _client([SED, TOU, SELF, BACKUP])
    modes = await c.get_available_modes()

    assert [m["workMode"] for m in modes] == [7, 1, 2, 3]
    by_wm = {m["workMode"]: m for m in modes}
    assert by_wm[2]["active"] is True
    assert sum(m["active"] for m in modes) == 1
    assert by_wm[1]["name"] == "Time-of-Use"            # stripped
    assert by_wm[1]["canonicalName"] == "Time-Of-Use"   # static
    assert by_wm[7]["sdCanEnable"] is True
    assert by_wm[7]["soc"] == 13.0
    assert by_wm[3]["editSocFlag"] is False
    assert "sdCanEnable" not in by_wm[1]


async def test_available_modes_never_invent_mode_7():
    c = _client([TOU, SELF, BACKUP])
    modes = await c.get_available_modes()
    assert 7 not in [m["workMode"] for m in modes]


async def test_dealer_name_stays_out_of_canonical_name():
    c = _client([dict(TOU, name="peak")], current_id=4001)
    m = (await c.get_available_modes())[0]
    assert m["name"] == "peak"
    assert m["canonicalName"] == "Time-Of-Use"


async def test_string_current_id_still_marks_active():
    c = _client([SED, SELF], current_id="4007")
    modes = await c.get_available_modes()
    assert [m["active"] for m in modes] == [True, False]


# ── get_smart_energy_dispatch_status() ────────────────────────────────

async def test_status_enrolled():
    c = _client([SED, TOU, SELF, BACKUP])
    st = await c.get_smart_energy_dispatch_status()
    assert st == {"enrolled": True, "can_enable": True, "disable_reason": None,
                  "learning_day": None, "active": False, "reserve_soc": 13.0}


async def test_status_active_and_cannot_enable_reason():
    c = _client([dict(SED, sdCanEnable=False, sdDisableReason="Tariff incomplete")],
                current_id=4007)
    st = await c.get_smart_energy_dispatch_status()
    assert st["active"] is True
    assert st["can_enable"] is False
    assert st["disable_reason"] == "Tariff incomplete"


async def test_status_not_enrolled():
    c = _client([TOU, SELF, BACKUP])
    st = await c.get_smart_energy_dispatch_status()
    assert st["enrolled"] is False and st["can_enable"] is None


async def test_status_reuses_a_modes_list():
    c = _client([SED])
    modes = await c.get_available_modes()
    c.get_gateway_tou_list.reset_mock()
    st = await c.get_smart_energy_dispatch_status(modes=modes)
    assert st["enrolled"] is True
    c.get_gateway_tou_list.assert_not_awaited()


# ── get_stats() path stays network-free for naming ───────────────────

async def test_get_stats_naming_does_not_fetch_the_mode_list():
    """DEF-DYNAMIC-MODE-REVERT: naming in the polling path is static."""
    import inspect
    from franklinwh_cloud.mixins import stats
    src = inspect.getsource(stats)
    assert "get_available_modes" not in src
    assert "get_gateway_tou_list" not in src
