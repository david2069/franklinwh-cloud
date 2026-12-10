"""Stale cache and metrics fixes (opt-in ``tolerate_stale_data=True``).

DEF-STALE-CACHE-KEYED-BY-ENDPOINT: keyed by endpoint only, so a failed call
  for day B returned day A's data; and any non-429 response was cached,
  including a token error still standing after the refresh.
DEF-STALE-CACHE-AND-METRICS-MISS-TIMEOUT: instrumented_retry caught the httpx
  timeout that _get had already converted, so stale-on-timeout never fired
  and timeouts / 5xx bodies were missing from metrics.

Offline: httpx.MockTransport (AP-13).
"""
import httpx
import pytest

from franklinwh_cloud.client import Client
from franklinwh_cloud.exceptions import FranklinWHTimeoutError, InvalidResponseError

SERIAL = "99900000000000009999"
URL = "https://example.invalid/hes-gateway/terminal/getPower"


class _T:
    info = {}


def _client(tmp_path, handler, **kw):
    c = Client(_T(), SERIAL, force_state_dir=str(tmp_path), heartbeat=False, **kw)
    c.session = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return c


def _ok(day):
    return httpx.Response(200, json={"code": 200, "success": True, "result": {"day": day}})


@pytest.mark.asyncio
class TestKeyedPerRequest:

    async def test_other_params_never_answer_for_each_other(self, tmp_path):
        def handler(request):
            if request.url.params.get("day") == "A":
                return _ok("A")
            raise httpx.ConnectError("down", request=request)
        c = _client(tmp_path, handler, tolerate_stale_data=True)
        assert (await c._get(URL, {"day": "A"}))["result"]["day"] == "A"
        with pytest.raises(Exception):
            await c._get(URL, {"day": "B"})        # nothing cached for B

    async def test_same_params_still_served_stale(self, tmp_path):
        calls = []

        def handler(request):
            calls.append(1)
            if len(calls) == 1:
                return _ok("A")
            raise httpx.ConnectError("down", request=request)
        c = _client(tmp_path, handler, tolerate_stale_data=True)
        first = await c._get(URL, {"day": "A"})
        assert await c._get(URL, {"day": "A"}) == first

    async def test_serial_not_in_cache_keys(self, tmp_path):
        c = _client(tmp_path, lambda r: _ok("A"), tolerate_stale_data=True)
        await c._get(URL, {"day": "A"})
        assert SERIAL not in str(c.stale_cache.snapshot())

    async def test_error_codes_are_not_cached(self, tmp_path):
        """A gateway error (181) is not "last good data"."""
        c = _client(tmp_path, lambda r: httpx.Response(200, json={"code": 181, "success": False}),
                    tolerate_stale_data=True)
        await c._get(URL)
        assert c.stale_cache.snapshot()["cached_endpoints"] == 0


@pytest.mark.asyncio
class TestTypedErrorsReachCacheAndMetrics:

    def _first_ok_then(self, effect):
        calls = []

        def handler(request):
            calls.append(1)
            if len(calls) == 1:
                return _ok("A")
            return effect(request)
        return handler

    async def test_timeout_served_stale_and_counted(self, tmp_path):
        def boom(request):
            raise httpx.ReadTimeout("slow", request=request)
        c = _client(tmp_path, self._first_ok_then(boom), tolerate_stale_data=True)
        first = await c._get(URL)
        assert await c._get(URL) == first
        assert c.metrics.errors_by_type["timeout"] == 1

    async def test_timeout_without_cache_still_raises_and_counted(self, tmp_path):
        def boom(request):
            raise httpx.ReadTimeout("slow", request=request)
        c = _client(tmp_path, boom)
        with pytest.raises(FranklinWHTimeoutError):
            await c._get(URL)
        assert c.metrics.errors_by_type["timeout"] == 1

    async def test_5xx_served_stale_and_counted(self, tmp_path):
        c = _client(tmp_path, self._first_ok_then(
            lambda r: httpx.Response(504, text="<html>504</html>")), tolerate_stale_data=True)
        first = await c._get(URL)
        assert await c._get(URL) == first
        assert c.metrics.errors_by_type["server_5xx"] == 1

    async def test_4xx_body_counted_as_parse_and_raised(self, tmp_path):
        c = _client(tmp_path, self._first_ok_then(
            lambda r: httpx.Response(404, json={"status": 404, "message": ""})),
            tolerate_stale_data=True)
        await c._get(URL)
        with pytest.raises(InvalidResponseError):
            await c._get(URL)
        assert c.metrics.errors_by_type["parse"] == 1
