"""DEF-REFRESH-NO-SINGLE-FLIGHT: one login for many concurrent 401s, and no
automatic login after the server refuses the credentials.

Offline (AP-13): the token fetcher is a fake and httpx.MockTransport answers;
no login or request leaves the machine.
"""
import asyncio

import httpx
import pytest

from franklinwh_cloud.client import Client
from franklinwh_cloud.exceptions import AccountLockedException, InvalidCredentialsException

SERIAL = "99900000000000009999"        # mock serial (PII policy)
URL = "https://example.invalid/hes-gateway/terminal/getDeviceInfoV2"


class _Fetcher:
    def __init__(self, fail=None):
        self.info = {"token": "old"}
        self.logins = 0
        self.fail = fail

    async def get_token(self, force_refresh=False):
        self.logins += 1
        await asyncio.sleep(0.01)                    # let other callers pile up
        if self.fail:
            raise self.fail
        self.info["token"] = f"new{self.logins}"
        return self.info["token"]


def _client(tmp_path, fetcher):
    def handler(request):
        if request.headers["loginToken"] == "old":
            return httpx.Response(200, json={"code": 401, "message": "expired"})
        return httpx.Response(200, json={"code": 200, "result": {"ok": True}})
    c = Client(fetcher, SERIAL, force_state_dir=str(tmp_path), heartbeat=False)
    c.session = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return c


@pytest.mark.asyncio
async def test_six_concurrent_401s_make_one_login(tmp_path):
    f = _Fetcher()
    c = _client(tmp_path, f)
    results = await asyncio.gather(*(c._get(URL) for _ in range(6)))
    assert f.logins == 1
    assert all(r["code"] == 200 for r in results)


@pytest.mark.asyncio
async def test_a_late_401_after_refresh_does_not_log_in_again(tmp_path):
    f = _Fetcher()
    c = _client(tmp_path, f)
    await c._get(URL)                               # refreshes once
    await c.refresh_token(sent_with="old")          # a straggler with the old token
    assert f.logins == 1


@pytest.mark.asyncio
async def test_explicit_refresh_still_logs_in(tmp_path):
    f = _Fetcher()
    c = _client(tmp_path, f)
    await c.refresh_token()
    await c.refresh_token()
    assert f.logins == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("err", [
    InvalidCredentialsException("bad password", code=400),
    AccountLockedException("locked", code=400),
])
async def test_refused_login_stops_further_logins(tmp_path, err):
    f = _Fetcher(fail=err)
    c = _client(tmp_path, f)
    for _ in range(2):                              # two poll passes of 6 calls
        results = await asyncio.gather(*(c._get(URL) for _ in range(6)),
                                       return_exceptions=True)
        assert all(isinstance(r, type(err)) for r in results)
    assert f.logins == 1                            # was 12 before the fix


@pytest.mark.asyncio
async def test_clear_login_block_allows_a_login_again(tmp_path):
    f = _Fetcher(fail=InvalidCredentialsException("bad", code=400))
    c = _client(tmp_path, f)
    with pytest.raises(InvalidCredentialsException):
        await c._get(URL)
    f.fail = None                                   # owner fixed the password
    with pytest.raises(InvalidCredentialsException):
        await c._get(URL)                           # still blocked
    c.clear_login_block()
    assert (await c._get(URL))["code"] == 200
    assert f.logins == 2


@pytest.mark.asyncio
async def test_post_uses_single_flight_too(tmp_path):
    f = _Fetcher()
    c = _client(tmp_path, f)
    await asyncio.gather(*(c._post(URL, "{}") for _ in range(4)))
    assert f.logins == 1
