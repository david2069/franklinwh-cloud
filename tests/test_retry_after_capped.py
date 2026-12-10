"""DEF-RETRY-AFTER-UNCAPPED: a Retry-After header is capped to 0..300 s
everywhere it is read (data calls, the rate limiter's backoff, login).

Offline: httpx.MockTransport; no request leaves the machine (AP-13).
"""
import time

import httpx
import pytest

from franklinwh_cloud.auth import _retry_after
from franklinwh_cloud.client import Client
from franklinwh_cloud.metrics import RETRY_AFTER_MAX_S, RateLimiter, clamp_retry_after

SERIAL = "99900000000000009999"
URL = f"https://example.invalid/hes-gateway/terminal/getDeviceInfoV2?gatewayId={SERIAL}"


class _T:
    info = {}


@pytest.mark.parametrize("raw, want", [
    ("86400", RETRY_AFTER_MAX_S), ("-5", 0), ("0", 0), ("45", 45),
    ("Wed, 21 Oct 2015 07:28:00 GMT", 30), (None, 30), ("", 30),
])
def test_clamp(raw, want):
    assert clamp_retry_after(raw) == want


def test_rate_limiter_backoff_capped():
    rl = RateLimiter()
    rl.record_429(86400)
    assert rl._retry_after_until - time.time() <= RETRY_AFTER_MAX_S + 1
    rl.record_429(-100)
    assert not rl.is_rate_limited


@pytest.mark.asyncio
@pytest.mark.parametrize("raw, want", [("86400", RETRY_AFTER_MAX_S), ("-5", 0), ("12", 12)])
async def test_client_429_reports_capped_value(tmp_path, raw, want):
    def handler(request):
        return httpx.Response(429, headers={"Retry-After": raw})
    c = Client(_T(), SERIAL, force_state_dir=str(tmp_path), heartbeat=False,
               rate_limiter=True)
    c.session = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    res = await c._get(URL)
    assert res["code"] == 429 and res["retry_after"] == want
    assert c.rate_limiter._retry_after_until - time.time() <= RETRY_AFTER_MAX_S + 1


def test_login_retry_after_capped():
    assert _retry_after(httpx.Response(429, headers={"Retry-After": "86400"})) == RETRY_AFTER_MAX_S
    assert _retry_after(httpx.Response(429)) == 30
