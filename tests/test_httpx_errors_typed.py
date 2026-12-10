"""DEF-HTTPX-ERRORS-ESCAPE-RAW: network failures leave the library as typed
errors under FranklinWHError, never as raw httpx exceptions.

Offline only (AP-13): httpx.MockTransport raises the transport errors, and
auth and the CLI's client are mocked. Nothing leaves the machine.
"""
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from franklinwh_cloud import cli
from franklinwh_cloud import auth as auth_mod
from franklinwh_cloud.auth import PasswordAuth
from franklinwh_cloud.client import Client
from franklinwh_cloud.exceptions import (
    FranklinWHConnectionError,
    FranklinWHError,
    FranklinWHTimeoutError,
    LoginError,
)
from franklinwh_cloud.heartbeat import GatewayHeartbeat
from franklinwh_cloud.metrics import ClientMetrics

SERIAL = "99900000000000009999"        # mock serial (PII policy)
URL = f"https://example.invalid/hes-gateway/terminal/getDeviceInfoV2?gatewayId={SERIAL}"
OK = {"code": 200, "message": "ok", "result": {"dataArea": "{}"}}


class _T:
    info = {}


def _client(tmp_path, handler, **kw):
    c = Client(_T(), SERIAL, force_state_dir=str(tmp_path), heartbeat=False, **kw)
    c.session = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return c


def _raises(exc_cls):
    def handler(request):
        raise exc_cls("boom", request=request)
    return handler


@pytest.mark.asyncio
class TestGetPost:

    @pytest.mark.parametrize("exc_cls, reached", [
        (httpx.ConnectError, False),
        (httpx.ReadError, True),
        (httpx.RemoteProtocolError, True),
        (httpx.WriteError, True),
    ])
    async def test_get_raises_typed_error(self, tmp_path, exc_cls, reached):
        c = _client(tmp_path, _raises(exc_cls))
        with pytest.raises(FranklinWHConnectionError) as ei:
            await c._get(URL)
        err = ei.value
        assert isinstance(err, FranklinWHError)
        assert isinstance(err.__cause__, exc_cls)
        assert err.may_have_reached_server is reached
        assert SERIAL not in str(err)                  # URL redacted
        assert exc_cls.__name__ in str(err)

    async def test_post_raises_typed_error(self, tmp_path):
        c = _client(tmp_path, _raises(httpx.RemoteProtocolError))
        with pytest.raises(FranklinWHConnectionError):
            await c._post("https://example.invalid/hes-gateway/terminal/sendMqtt", "{}")

    async def test_timeout_still_a_timeout_and_now_a_franklinwh_error(self, tmp_path):
        c = _client(tmp_path, _raises(httpx.ReadTimeout))
        with pytest.raises(FranklinWHTimeoutError) as ei:
            await c._get(URL)
        assert isinstance(ei.value, FranklinWHError)

    async def test_stale_cache_still_answers_a_network_error(self, tmp_path):
        calls = []

        def handler(request):
            calls.append(1)
            if len(calls) == 1:
                return httpx.Response(200, json={"code": 200, "result": {"v": 1}})
            raise httpx.ConnectError("down", request=request)

        c = _client(tmp_path, handler, tolerate_stale_data=True)
        first = await c._get(URL)
        assert await c._get(URL) == first


# ── sendMqtt read retry treats a network error as "no answer" ───────────

def _mqtt_client(*effects):
    c = MagicMock(spec=Client)
    c.url_base = "https://example.invalid/"
    c._post = AsyncMock(side_effect=list(effects))
    c._heartbeat = GatewayHeartbeat("test-gateway", None)
    c.metrics = ClientMetrics()
    c.mqtt_read_retries = 1
    c.next_snno = MagicMock(return_value=42)
    c._mqtt_send = Client._mqtt_send.__get__(c)
    return c


WIRE = ('{"lang": "EN_US", "cmdType": 211, "equipNo": "GW", "type": 0, '
        '"timeStamp": 1000, "snno": 1, "len": 2, "crc": "00", "dataArea": {}}')


@pytest.fixture
def _no_delay(monkeypatch):
    monkeypatch.setattr(Client, "_MQTT_READ_RETRY_DELAY_S", 0)


def _net_err():
    return FranklinWHConnectionError("u", httpx.ReadError("reset"))


@pytest.mark.asyncio
async def test_read_is_retried_after_network_error(_no_delay):
    c = _mqtt_client(_net_err(), OK)
    assert await c._mqtt_send(WIRE, read_only=True) is OK
    assert c._post.await_count == 2


@pytest.mark.asyncio
async def test_write_is_never_retried_after_network_error(_no_delay):
    c = _mqtt_client(_net_err(), OK)
    with pytest.raises(FranklinWHConnectionError):
        await c._mqtt_send(WIRE)
    assert c._post.await_count == 1


# ── Login ───────────────────────────────────────────────────────────────

def _patch_login_transport(monkeypatch, handler):
    real = httpx.AsyncClient
    monkeypatch.setattr(auth_mod.httpx, "AsyncClient",
                        lambda **kw: real(transport=httpx.MockTransport(handler)))


@pytest.mark.asyncio
async def test_login_network_error_is_typed(monkeypatch):
    _patch_login_transport(monkeypatch, _raises(httpx.ConnectError))
    with pytest.raises(FranklinWHConnectionError) as ei:
        await PasswordAuth._login("user@example.com", "pw")
    assert ei.value.may_have_reached_server is False


@pytest.mark.asyncio
async def test_login_timeout_is_typed(monkeypatch):
    _patch_login_transport(monkeypatch, _raises(httpx.ConnectTimeout))
    with pytest.raises(FranklinWHTimeoutError):
        await PasswordAuth._login("user@example.com", "pw")


@pytest.mark.asyncio
async def test_login_http_500_is_a_login_error(monkeypatch):
    _patch_login_transport(monkeypatch, lambda r: httpx.Response(500, text=""))
    with pytest.raises(LoginError) as ei:
        await PasswordAuth._login("user@example.com", "pw")
    assert ei.value.code == 500


# ── CLI: message and exit code ──────────────────────────────────────────

async def _run_cli(argv, capsys, err):
    a = AsyncMock()
    a.get_token = AsyncMock(return_value="token")
    with patch.object(cli, "load_credentials", return_value=("u", "p", "g")), \
         patch.object(cli, "PasswordAuth", return_value=a), \
         patch.object(cli, "Client", return_value=AsyncMock()), \
         patch("franklinwh_cloud.cli_commands.mode.run", AsyncMock(side_effect=err)), \
         patch("franklinwh_cloud.cli_commands.status.run", AsyncMock(side_effect=err)), \
         patch("sys.argv", ["franklinwh-cli", *argv]):
        with pytest.raises(SystemExit) as e:
            await cli.async_main()
    out = capsys.readouterr()
    return e.value.code, out.out + out.err


@pytest.mark.asyncio
async def test_cli_write_dropped_after_send_exits_5(capsys):
    code, text = await _run_cli(["mode", "--set", "sed"], capsys,
                                FranklinWHConnectionError(URL, httpx.ReadError("reset")))
    assert code == 5
    assert "may already have been applied" in text and "mode --json" in text


@pytest.mark.asyncio
async def test_cli_write_never_connected_exits_1(capsys):
    err = FranklinWHConnectionError(URL, httpx.ConnectError("refused"),
                                    may_have_reached_server=False)
    code, text = await _run_cli(["mode", "--set", "sed"], capsys, err)
    assert code == 1
    assert "try again" in text and "may already" not in text


@pytest.mark.asyncio
async def test_cli_read_network_error_exits_1(capsys):
    code, text = await _run_cli(["status"], capsys,
                                FranklinWHConnectionError(URL, httpx.ReadError("reset")))
    assert code == 1
    assert "Network error" in text and SERIAL not in text
