"""DEF-SMART-ASSISTANT-UNBOUND: smart_assistant() accepts int or str requestType.

It matched only the strings "1"/"2", so its own int default raised
UnboundLocalError before any request. Offline: _get/_post are mocked.
"""
from unittest.mock import AsyncMock

import pytest

from franklinwh_cloud.client import Client


def _client():
    c = Client.__new__(Client)
    c.gateway = "TEST-GW-001"
    c.url_base = "http://test/"
    c.fetcher = type("F", (), {"info": {"userId": "0"}})()
    c._get = AsyncMock(return_value={"code": 200, "result": []})
    c._post = AsyncMock(return_value={"code": 200, "result": {}})
    return c


@pytest.mark.asyncio
class TestSmartAssistant:

    @pytest.mark.parametrize("rt", [1, "1"])
    async def test_examples_int_or_str(self, rt):
        c = _client()
        assert await c.smart_assistant(rt) == {"code": 200, "result": []}
        assert "requestType=1" in c._get.await_args.args[0]

    async def test_default_no_longer_crashes(self):
        c = _client()
        await c.smart_assistant()
        c._get.assert_awaited_once()

    @pytest.mark.parametrize("rt", [2, "2"])
    async def test_query_int_or_str(self, rt):
        c = _client()
        await c.smart_assistant(rt, query="battery")
        assert c._post.await_args.kwargs["payload"]["content"] == "battery"

    async def test_unknown_raises_value_error_without_request(self):
        c = _client()
        with pytest.raises(ValueError):
            await c.smart_assistant(3)
        c._get.assert_not_called()
        c._post.assert_not_called()
