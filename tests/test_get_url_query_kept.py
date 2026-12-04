"""`_get` keeps a query written into the URL itself.

httpx 0.28 replaces a URL's query whenever ``params=`` is passed (even
``{}``), so ``get_geography_list``'s ``countryId`` never reached the server
(found by the 2026-12-05 app-vs-library request audit; the app sends
``countryId`` in 14/28 samples). Offline: an ``httpx.MockTransport`` records
each request; nothing leaves the machine.
"""
import httpx
import pytest

from franklinwh_cloud.client import Client

SERIAL = "99900000000000009999"        # mock serial (PII policy)


class _TokenFetcher:
    info = {}


@pytest.fixture
def client_and_seen(tmp_path):
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"code": 200, "result": {}})

    c = Client(_TokenFetcher(), SERIAL, force_state_dir=str(tmp_path), heartbeat=False)
    c.session = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return c, seen


def _q(request):
    return dict(request.url.params)


@pytest.mark.asyncio
class TestUrlQueryKept:

    async def test_geography_list_sends_country_id(self, client_and_seen):
        c, seen = client_and_seen
        await c.get_geography_list(3)
        q = _q(seen[-1])
        assert q["countryId"] == "3"
        assert q["gatewayId"] == SERIAL and q["lang"] == "en_US"

    async def test_url_query_merged_with_params(self, client_and_seen):
        c, seen = client_and_seen
        await c._get("https://example.invalid/x?countryId=3", params={"a": "1"})
        assert _q(seen[-1]) == {"countryId": "3", "a": "1", "gatewayId": SERIAL, "lang": "en_US"}

    async def test_params_win_on_clash(self, client_and_seen):
        """What was actually sent before stays the same: the default lang wins."""
        c, seen = client_and_seen
        await c._get(f"https://example.invalid/x?gatewayId={SERIAL}&lang=EN_US")
        assert _q(seen[-1]) == {"gatewayId": SERIAL, "lang": "en_US"}

    async def test_suppressed_params_still_keep_url_query(self, client_and_seen):
        c, seen = client_and_seen
        await c._get("https://example.invalid/x?countryId=3",
                     suppress_params=True, suppress_gateway=True)
        assert _q(seen[-1]) == {"countryId": "3"}

    async def test_no_query_unchanged(self, client_and_seen):
        c, seen = client_and_seen
        await c._get("https://example.invalid/x")
        assert str(seen[-1].url) == f"https://example.invalid/x?gatewayId={SERIAL}&lang=en_US"

    async def test_device_info_and_power_settings_send_lang_en_us(self, client_and_seen):
        c, seen = client_and_seen
        await c.get_device_info()
        await c.get_power_control_settings()
        for req in seen[-2:]:
            assert _q(req) == {"gatewayId": SERIAL, "lang": "en_US"}
