"""DEF-SERIAL-IN-NONJSON-ERROR: a non-JSON error page doesn't put the gateway
serial in the log or in the exception text.

Offline: httpx.MockTransport serves an HTML 504; nothing leaves the machine.
"""
import logging

import httpx
import pytest

from franklinwh_cloud.client import Client
from franklinwh_cloud.exceptions import InvalidResponseError

SERIAL = "99900000000000009999"        # mock serial (PII policy)
URL = f"https://example.invalid/hes-gateway/terminal/getDeviceInfoV2?gatewayId={SERIAL}&lang=en_US"


class _T:
    info = {}


@pytest.fixture
def client(tmp_path):
    def handler(request):
        return httpx.Response(504, text=f"<html>504 Gateway Timeout for {SERIAL}</html>")
    c = Client(_T(), SERIAL, force_state_dir=str(tmp_path), heartbeat=False)
    c.session = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return c


@pytest.mark.asyncio
async def test_serial_not_in_exception_or_log(client, caplog):
    with caplog.at_level(logging.ERROR, logger="franklinwh_cloud"):
        with pytest.raises(InvalidResponseError) as ei:
            await client._get(URL)
    assert ei.value.status_code == 504
    assert SERIAL not in str(ei.value)
    assert "getDeviceInfoV2" in str(ei.value)            # still traceable
    logged = " ".join(r.getMessage() for r in caplog.records)
    assert "HTTP 504" in logged and "getDeviceInfoV2" in logged
    assert SERIAL not in logged                          # URL and body both scrubbed
