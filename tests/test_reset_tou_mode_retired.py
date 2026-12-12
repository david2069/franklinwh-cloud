"""DEF-RESET-TOU-OK-ON-REFUSAL: reset_tou_mode is retired and sends nothing.

The owner retired it on 2026-12-13: the "stuck in standby" fault was never
substantiated, the toggle was never tested live or simulated, and a mode
toggle doesn't change the dispatch the gateway runs for the current period.
Offline: the client is built without a session; any request would fail (AP-13).
"""
import warnings
from unittest.mock import AsyncMock

import pytest

from franklinwh_cloud.client import Client

KEYS = {"ok", "sync_cleared", "final_send_status", "final_alert_message", "steps", "error"}


def _client():
    c = Client.__new__(Client)
    c.gateway = "99900000000000009999"
    c.set_mode = AsyncMock()
    c.get_stats = AsyncMock()
    c.get_gateway_tou_list = AsyncMock()
    c._post = AsyncMock()
    c._get = AsyncMock()
    return c


async def test_sends_nothing_and_returns_not_ok():
    c = _client()
    with pytest.warns(DeprecationWarning, match="retired"):
        r = await c.reset_tou_mode()
    assert r["ok"] is False
    assert "never substantiated" in r["error"]
    assert set(r) == KEYS
    for m in (c.set_mode, c.get_stats, c.get_gateway_tou_list, c._post, c._get):
        m.assert_not_awaited()


async def test_old_arguments_still_accepted():
    c = _client()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        r = await c.reset_tou_mode(min_soc_pct=20, max_verify_attempts=1, verify_interval_s=0)
    assert r["ok"] is False
    c.set_mode.assert_not_awaited()


async def test_log_masks_serial(caplog):
    c = _client()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        with caplog.at_level("WARNING", logger="franklinwh_cloud"):
            await c.reset_tou_mode()
    assert "retired" in caplog.text
    assert "99900000000000009999" not in caplog.text
