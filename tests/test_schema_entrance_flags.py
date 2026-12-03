"""DEF-SCHEMA-ENTRANCE-FLAGS-MISSING: schema shows get_entrance_info flags.

Values shaped like the 53 captured responses (app 2.26.1, 2026-12-03).
See docs/SCHEMA_ENTRANCE_FLAGS_PLAN.md.
"""
import asyncio
import json
from unittest.mock import AsyncMock

import pytest

from franklinwh_cloud.cli_commands import schema

ENTRANCE = {"sgipEntrance": 0, "bbEntrance": 0, "pcsEntrance": 1, "ja12Entrance": 0,
            "tariffSettingFlag": True, "sdcpFlag": False, "slSettingFlag": 1,
            "needCtTest": False, "bonusEnable": None, "ahubAddressingFlag": None,
            "chargingPowerLimited": False, "backupSolution": None,
            "gridFlag": True, "solarFlag": True}
KEYS = ["sgipEntrance", "bbEntrance", "pcsEntrance", "ja12Entrance", "tariffSettingFlag",
        "sdcpFlag", "slSettingFlag", "needCtTest", "bonusEnable", "ahubAddressingFlag",
        "chargingPowerLimited", "backupSolution"]


def _client(entrance=ENTRANCE):
    c = AsyncMock()
    c.get_stats = AsyncMock(side_effect=RuntimeError("offline"))
    c.get_power_control_settings = AsyncMock(return_value={"result": {"sgipFlag": 1}})
    c.get_network_state = AsyncMock(side_effect=RuntimeError("offline"))
    c.get_generator_info = AsyncMock(side_effect=RuntimeError("offline"))
    c.get_smart_circuits_info = AsyncMock(side_effect=RuntimeError("offline"))
    # Real shape: get_entrance_info() returns the unwrapped result dict.
    c.get_entrance_info = AsyncMock(return_value=entrance)
    c.query_compliance_capacity = AsyncMock(return_value={"isJoin": 0})
    return c


def _json(capsys, **kw):
    capsys.readouterr()
    asyncio.run(schema.run(kw.pop("client", None) or _client(), json_output=True, **kw))
    return json.loads(capsys.readouterr().out)


def test_every_entrance_key_is_in_the_schema():
    assert set(KEYS) == set(schema.ENTRANCE_SCHEMA)
    for _, (key, source, _, _) in schema.ENTRANCE_SCHEMA.items():
        assert source == "get_entrance_info"


def test_power_control_keys_are_not_duplicated():
    assert not set(schema.ENTRANCE_SCHEMA) & set(schema.GRID_LIMITS_SCHEMA)


def test_bb_entrance_sits_with_battery_bonus():
    assert schema.ENTRANCE_SCHEMA["bbEntrance"][3] == "Battery Bonus (HI)"
    assert schema.GRID_LIMITS_SCHEMA["bbDischargePower"][3] == "Battery Bonus (HI)"


def test_json_lists_all_keys_without_live(capsys):
    out = _json(capsys)
    assert set(out["entrance"]) == set(KEYS)
    assert "live_value" not in out["entrance"]["bbEntrance"]
    # pre-existing top-level keys are untouched
    for k in ("current", "totals", "grid_limits", "tou", "mode", "network"):
        assert k in out


def test_json_live_values_use_one_entrance_read(capsys):
    c = _client()
    out = _json(capsys, client=c, show_live=True)
    assert out["entrance"]["pcsEntrance"]["live_value"] == 1
    assert out["entrance"]["sdcpFlag"]["live_value"] is False
    c.get_entrance_info.assert_awaited_once()
    c.query_compliance_capacity.assert_not_awaited()   # ja12Entrance is 0


def test_ja12_gate_still_queries_when_available(capsys):
    c = _client(dict(ENTRANCE, ja12Entrance=1))
    out = _json(capsys, client=c, show_live=True)
    c.query_compliance_capacity.assert_awaited_once()
    c.get_entrance_info.assert_awaited_once()
    assert out["ja12_compliance_capacity"] == {"isJoin": 0}


def test_sgip_note_separates_the_two_fields(capsys):
    out = _json(capsys)
    assert "sgipFlag" in out["entrance"]["sgipEntrance"]["note"]


@pytest.mark.parametrize("flt, present, absent", [
    ("battery bonus", {"bbEntrance", "bonusEnable"}, {"pcsEntrance"}),
    ("entrance", set(KEYS), set()),
    ("programmes", {"sgipEntrance", "ja12Entrance", "sdcpFlag"}, {"bbEntrance"}),
])
def test_filter(capsys, flt, present, absent):
    out = _json(capsys, filter_group=flt)
    assert present <= set(out["entrance"])
    assert not absent & set(out["entrance"])


def test_terminal_section_states_available_not_enrolled(capsys):
    asyncio.run(schema.run(_client(), show_live=True, filter_group="entrance"))
    text = capsys.readouterr().out
    assert "Programme & Feature Flags" in text
    assert "AVAILABLE to this gateway, not that it joined" in text
    for k in KEYS:
        assert k in text


def test_live_values_render_in_terminal(capsys):
    """Regression: a double unwrap left every live value as '—'."""
    asyncio.run(schema.run(_client(), show_live=True, filter_group="entrance"))
    text = capsys.readouterr().out
    pcs = next(l for l in text.splitlines() if l.strip().startswith("pcsEntrance"))
    assert "get_entrance_info     0/1      1" in pcs


def test_library_returns_the_unwrapped_result():
    """Pin the contract the schema code relies on."""
    from unittest.mock import patch
    from franklinwh_cloud.client import Client
    c = Client.__new__(Client)
    c.url_base = "https://energy.franklinwh.com/"
    with patch.object(Client, "_get", AsyncMock(return_value={"code": 200, "result": ENTRANCE})):
        assert asyncio.run(c.get_entrance_info()) == ENTRANCE


def test_entrance_fetch_failure_does_not_break_schema(capsys):
    c = _client()
    c.get_entrance_info = AsyncMock(side_effect=RuntimeError("HTTP 504"))
    out = _json(capsys, client=c, show_live=True)
    assert "live_value" not in out["entrance"]["bbEntrance"]
    c.query_compliance_capacity.assert_not_awaited()
