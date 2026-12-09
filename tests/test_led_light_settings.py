"""DEF-LED-MISSING-RAISE: a set with no payload is refused before sending,
and the method no longer prints to stdout.

Offline: `_mqtt_send` is mocked (AP-13).
"""
import json
from unittest.mock import AsyncMock

import pytest

from franklinwh_cloud.client import Client
from franklinwh_cloud.exceptions import BadRequestParsingError

SERIAL = "99900000000000009999"        # mock serial (PII policy)
REPLY = {"result": {"dataArea": json.dumps({"opt": 0, "brightness": 50})}}


@pytest.fixture
def client(tmp_path):
    class _T:
        info = {}
    c = Client(_T(), SERIAL, force_state_dir=str(tmp_path), heartbeat=False)
    c._mqtt_send = AsyncMock(return_value=REPLY)
    return c


@pytest.mark.asyncio
class TestLedLightSettings:

    async def test_set_without_payload_raises_and_sends_nothing(self, client):
        with pytest.raises(BadRequestParsingError, match="needs a dataArea"):
            await client.led_light_settings("2", None)
        client._mqtt_send.assert_not_awaited()

    async def test_get_sends_opt_0(self, client):
        assert await client.led_light_settings("1", None) == {"opt": 0, "brightness": 50}
        sent = json.loads(client._mqtt_send.await_args.args[0])
        assert sent["dataArea"] == {"opt": 0}

    async def test_set_with_payload_sends_it(self, client):
        await client.led_light_settings("2", {"opt": 1, "brightness": 20})
        sent = json.loads(client._mqtt_send.await_args.args[0])
        assert sent["dataArea"] == {"opt": 1, "brightness": 20}

    async def test_nothing_printed(self, client, capsys):
        await client.led_light_settings("2", {"opt": 1, "secret": "x"})
        assert capsys.readouterr().out == ""
