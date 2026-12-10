"""The HTTP status is no longer ignored when decoding a response.

DEF-EMPTY-BODY-ANY-STATUS-IS-SUCCESS: an empty body was success at any status.
DEF-HTTP-STATUS-IGNORED-JSON-ERROR: a 500 with the cloud's Spring error body
  (no ``code``) came back as a normal result. Both shapes are in the HARs:
  empty 500s (obtainApowersInfo, selectDeviceOverallInfo) and
  ``{"status":500,"message":""}`` / ``{"timestamp":…,"status":500,"error":…}``.
DEF-NON-DICT-JSON-ATTRIBUTEERROR: ``null`` / ``[]`` raised a bare AttributeError.

Offline: httpx.MockTransport; nothing leaves the machine (AP-13).
"""
import httpx
import pytest

from franklinwh_cloud.client import Client
from franklinwh_cloud.exceptions import FranklinWHError, InvalidResponseError

SERIAL = "99900000000000009999"
URL = f"https://example.invalid/hes-gateway/terminal/getDeviceInfoV2?gatewayId={SERIAL}"


class _T:
    info = {}


def _client(tmp_path, *responses):
    """A client whose session answers with ``responses`` in turn."""
    seen = []
    queue = list(responses)

    def handler(request):
        seen.append(request)
        return queue.pop(0) if len(queue) > 1 else queue[0]

    c = Client(_T(), SERIAL, force_state_dir=str(tmp_path), heartbeat=False)
    c.session = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    c.token = "tok-old"
    return c, seen


@pytest.mark.asyncio
@pytest.mark.parametrize("call", ["get", "post"])
class TestStatusAware:

    async def _call(self, c, call):
        return await (c._get(URL) if call == "get" else c._post(URL, {"a": 1}))

    async def test_empty_200_is_still_success(self, tmp_path, call):
        c, _ = _client(tmp_path, httpx.Response(200, text=""))
        assert (await self._call(c, call))["code"] == 200

    async def test_empty_204_is_success(self, tmp_path, call):
        c, _ = _client(tmp_path, httpx.Response(204))
        assert (await self._call(c, call))["code"] == 200

    @pytest.mark.parametrize("status", [500, 503, 403])
    async def test_empty_error_status_raises(self, tmp_path, call, status):
        c, _ = _client(tmp_path, httpx.Response(status, text=""))
        with pytest.raises(InvalidResponseError) as ei:
            await self._call(c, call)
        assert ei.value.status_code == status
        assert isinstance(ei.value, FranklinWHError)
        assert SERIAL not in str(ei.value)

    @pytest.mark.parametrize("body", [
        '{"status":500,"message":""}',
        '{"timestamp":"2026-01-16T11:02:36.504+00:00","path":"/hes-gateway/terminal/x",'
        '"status":500,"error":"Internal Server Error","message":"","requestId":"r"}',
    ])
    async def test_json_500_without_code_raises(self, tmp_path, call, body):
        c, _ = _client(tmp_path, httpx.Response(500, text=body))
        with pytest.raises(InvalidResponseError) as ei:
            await self._call(c, call)
        assert ei.value.status_code == 500
        assert "HTTP 500" in str(ei.value)

    async def test_json_error_status_with_code_is_returned_as_before(self, tmp_path, call):
        """A body carrying its own ``code`` is still the caller's to read."""
        c, _ = _client(tmp_path, httpx.Response(400, json={"code": 400, "message": "bad"}))
        assert (await self._call(c, call))["code"] == 400

    @pytest.mark.parametrize("body", ["null", "[]", "[1, 2]", "3"])
    async def test_non_object_json_raises_typed(self, tmp_path, call, body):
        c, _ = _client(tmp_path, httpx.Response(200, text=body))
        with pytest.raises(InvalidResponseError) as ei:
            await self._call(c, call)
        assert "not an object" in str(ei.value)

    @pytest.mark.parametrize("first", [
        httpx.Response(401, text=""),
        httpx.Response(401, json={"status": 401, "message": "Unauthorized"}),
    ])
    async def test_http_401_without_code_refreshes_token(self, tmp_path, call, first):
        c, seen = _client(tmp_path, first, httpx.Response(200, json={"code": 200, "result": {}}))
        refreshed = []

        async def fake_refresh(sent_with=None):
            refreshed.append(sent_with)
            c.token = "tok-new"
        c.refresh_token = fake_refresh

        assert (await self._call(c, call))["code"] == 200
        assert refreshed == ["tok-old"]
        assert len(seen) == 2
        assert seen[1].headers["loginToken"] == "tok-new"
