"""A string payload (every sendMqtt) is sent with httpx ``content=``, not the
deprecated ``data=``. The bytes on the wire are unchanged: the UTF-8 string,
``Content-Type: application/json``. Offline: httpx.MockTransport (AP-13).
"""
import warnings

import httpx
import pytest

from franklinwh_cloud.client import Client


class _T:
    info = {}


@pytest.mark.asyncio
async def test_string_payload_sent_as_is_without_deprecation(tmp_path):
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"code": 200})

    c = Client(_T(), "99900000000000009999", force_state_dir=str(tmp_path), heartbeat=False)
    c.session = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    payload = '{"a": "é", "b": 1}'
    with warnings.catch_warnings():
        warnings.simplefilter("error", DeprecationWarning)
        await c._post("https://example.invalid/hes-gateway/terminal/sendMqtt", payload)
    req = seen[0]
    assert req.content == payload.encode("utf-8")
    assert req.headers["content-type"] == "application/json"
    assert req.headers["content-length"] == str(len(payload.encode("utf-8")))
