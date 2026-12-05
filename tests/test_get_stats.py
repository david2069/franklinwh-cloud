"""Tests for get_stats — response parsing, conditional API calls, empty fallback.

Uses respx to mock httpx responses without hitting the real API.
"""

import json

import pytest
import respx
import httpx

from franklinwh_cloud.client import Client, Stats, Current, Totals
from franklinwh_cloud.metrics import ClientMetrics


# ── Sample Data ──────────────────────────────────────────────────────

SAMPLE_RUNTIME = {
    "p_sun": 5.23,
    "p_gen": 0.0,
    "p_fhp": -2.1,
    "p_uti": 0.5,
    "p_load": 3.63,
    "soc": 85.0,
    "genEn": 0,
    "genStat": 0,
    "run_status": 2,
    "mode": 10001,
    "name": "Solar Export",
    "offgridreason": 0,
    "offGridFlag": 0,
    "main_sw": [1, 0, 1],       # ground truth: [Grid=1(OPEN), Generator=0(CLOSED), Solar=1(OPEN)]
    "pro_load": [1, 0, 0],
    "v2lModeEnable": 0,
    "v2lRunState": 0,
    "fhpSn": ["AP2-001"],
    "fhpSoc": [85.0],
    "fhpPower": [-2.1],
    "bms_work": [2],
    "t_amb": 28.5,
    "signal": 75.0,
    "wifiSignal": -45.0,
    "connType": 1,
    "gridChBat": 0.0,
    "soOutGrid": 1.2,
    "soChBat": 0.8,
    "batOutGrid": 0.0,
    "apbox20Pv": 0.0,
    "remoteSolarEn": 0,
    "mpptSta": 0,
    "mpptAllPower": 0.0,
    "mpptActPower": 0.0,
    "mPanPv1Power": 0.0,
    "mPanPv2Power": 0.0,
    "remoteSolar1Power": 0.0,
    "remoteSolar2Power": 0.0,
    "kwh_fhp_chg": 10.5,
    "kwh_fhp_di": 8.2,
    "kwh_uti_in": 3.1,
    "kwh_uti_out": 5.4,
    "kwh_sun": 22.7,
    "kwh_gen": 0.0,
    "kwh_load": 18.3,
    "kwhSolarLoad": 12.1,
    "kwhGridLoad": 2.5,
    "kwhFhpLoad": 3.7,
    "kwhGenLoad": 0.0,
    "mpanPv1Wh": 0.0,
    "mpanPv2Wh": 0.0,
}

SAMPLE_SWITCH_DATA = {
    "SW1ExpPower": 0.45,
    "SW2ExpPower": 0.0,
    "CarSWPower": 0.0,
    "SW1ExpEnergy": 2.3,
    "SW2ExpEnergy": 0.0,
    "CarSWExpEnergy": 0.0,
    "CarSWImpEnergy": 0.0,
}


class TestGetStatsResponseParsing:
    """get_stats correctly parses API responses into Stats dataclass."""

    @pytest.fixture
    async def mock_client(self):
        """Create a Client with mocked httpx transport."""
        async with httpx.AsyncClient() as session:
            c = Client.__new__(Client)
            c.gateway = "TEST-GW-001"
            c.snno = 0
            c.url_base = "https://energy.franklinwh.com/"
            c.token = "test-token"
            c.session = session
            c.fetcher = None
            c.metrics = ClientMetrics()
            c.rate_limiter = None
            c.stale_cache = None
            c.edge_tracker = None
            c._not_grid_tied = False   # default: grid-tied (set by Client.__init__ in production)
            # In-memory only (state_dir=None) so tests never touch disk.
            from franklinwh_cloud.heartbeat import GatewayHeartbeat
            c._heartbeat = GatewayHeartbeat("test-gateway", None)
            yield c

    @respx.mock
    async def test_returns_stats_type(self, mock_client):
        """get_stats should return a Stats namedtuple."""
        respx.get(
            "https://energy.franklinwh.com/hes-gateway/terminal/getDeviceCompositeInfo"
        ).mock(return_value=httpx.Response(200, json={
            "code": 200,
            "result": {"currentWorkMode": 1, "runtimeData": SAMPLE_RUNTIME},
        }))
        # Mock switch usage (MQTT via POST)
        respx.post(
            "https://energy.franklinwh.com/hes-gateway/terminal/sendMqtt"
        ).mock(return_value=httpx.Response(200, json={
            "code": 200,
            "result": {"dataArea": json.dumps(SAMPLE_SWITCH_DATA)},
        }))

        stats = await mock_client.get_stats()
        assert isinstance(stats, Stats)
        assert isinstance(stats.current, Current)
        assert isinstance(stats.totals, Totals)

    @respx.mock
    async def test_parses_current_power(self, mock_client):
        """Current power values are correctly extracted."""
        respx.get(
            "https://energy.franklinwh.com/hes-gateway/terminal/getDeviceCompositeInfo"
        ).mock(return_value=httpx.Response(200, json={
            "code": 200,
            "result": {
                "currentWorkMode": 1,
                "runtimeData": {**SAMPLE_RUNTIME, "pro_load": [0, 0, 0]},
            },
        }))

        stats = await mock_client.get_stats()
        assert stats.current.solar_production == 5.23
        assert stats.current.battery_use == -2.1
        assert stats.current.grid_use == 0.5
        assert stats.current.home_load == 3.63
        assert stats.current.battery_soc == 85.0

    @respx.mock
    async def test_parses_totals(self, mock_client):
        """Daily totals are correctly extracted."""
        respx.get(
            "https://energy.franklinwh.com/hes-gateway/terminal/getDeviceCompositeInfo"
        ).mock(return_value=httpx.Response(200, json={
            "code": 200,
            "result": {
                "currentWorkMode": 1,
                "runtimeData": {**SAMPLE_RUNTIME, "pro_load": [0, 0, 0]},
            },
        }))

        stats = await mock_client.get_stats()
        assert stats.totals.battery_charge == 10.5
        assert stats.totals.battery_discharge == 8.2
        assert stats.totals.grid_import == 3.1
        assert stats.totals.grid_export == 5.4
        assert stats.totals.solar == 22.7
        assert stats.totals.home_use == 18.3

    @respx.mock
    async def test_parses_relay_states(self, mock_client):
        """Relay index order and raw firmware values must be pinned.

        Ground truth (confirmed live against AU aGate, 2026-04-07):
          main_sw = [Grid, Generator, Solar]  — encoding: 1=OPEN, 0=CLOSED
          main_sw[0] -> grid_relay1
          main_sw[1] -> generator_relay
          main_sw[2] -> solar_relay1

        Raw firmware values must pass through unchanged; the display layer
        (fmt_relay) handles the 1=OPEN / 0=CLOSED inversion, not get_stats().
        """
        runtime = {
            **SAMPLE_RUNTIME,
            "main_sw": [1, 0, 1],   # Grid=OPEN(1), Generator=CLOSED(0), Solar=OPEN(1)
            "pro_load": [0, 0, 0],
        }
        respx.get(
            "https://energy.franklinwh.com/hes-gateway/terminal/getDeviceCompositeInfo"
        ).mock(return_value=httpx.Response(200, json={
            "code": 200,
            "result": {"currentWorkMode": 2, "runtimeData": runtime},
        }))

        stats = await mock_client.get_stats()
        # Index order: [0]=Grid, [1]=Generator, [2]=Solar
        assert stats.current.grid_relay1 == 1,       "main_sw[0] must map to grid_relay1"
        assert stats.current.generator_relay == 0,   "main_sw[1] must map to generator_relay"
        assert stats.current.solar_relay1 == 1,      "main_sw[2] must map to solar_relay1"

    @respx.mock
    async def test_empty_result_returns_empty_stats(self, mock_client):
        """Empty API result should return empty_stats() fallback."""
        from franklinwh_cloud.client import empty_stats

        respx.get(
            "https://energy.franklinwh.com/hes-gateway/terminal/getDeviceCompositeInfo"
        ).mock(return_value=httpx.Response(200, json={
            "code": 200,
            "result": None,
        }))

        stats = await mock_client.get_stats()
        expected = empty_stats()
        assert stats.current.solar_production == expected.current.solar_production

    @respx.mock
    async def test_get_power_details_strict_url(self, mock_client):
        """Ensure get_power_details constructs the URL exactly without double slashes.

        After DEF-STATS-DOUBLE-SLASH fix: method uses self.url_base + "api-energy/..."
        so the full URL is https://energy.franklinwh.com/api-energy/electric/getFhpElectricData
        (no hes-gateway/ prefix, no double slash).
        """
        respx.get(
            "https://energy.franklinwh.com/api-energy/electric/getFhpElectricData",
            params={"gatewayId": "TEST-GW-001", "type": 1, "dayTime": "2026-03-26"}
        ).mock(return_value=httpx.Response(200, json={
            "code": 200,
            "result": {"timestamp": "2026-03-26T00:00:00Z"}
        }))

        res = await mock_client.get_power_details(type=1, timeperiod="2026-03-26")
        assert res.get("timestamp") == "2026-03-26T00:00:00Z"

    @respx.mock
    async def test_get_power_by_day_strict_url(self, mock_client):
        """Ensure get_power_by_day constructs the URL without double slashes.

        After DEF-STATS-DOUBLE-SLASH fix: method uses self.url_base + "api-energy/..."
        so the full URL is https://energy.franklinwh.com/api-energy/power/getFhpPowerByDay
        (no hes-gateway/ prefix, no double slash).
        """
        respx.get(
            "https://energy.franklinwh.com/api-energy/power/getFhpPowerByDay",
            params={"gatewayId": "TEST-GW-001", "dayTime": "2026-03-26"}
        ).mock(return_value=httpx.Response(200, json={
            "code": 200,
            "result": {"timestamp": "2026-03-26T00:00:00Z"}
        }))

        res = await mock_client.get_power_by_day(dayTime="2026-03-26")
        assert res.get("timestamp") == "2026-03-26T00:00:00Z"



class TestGetStatsConditionalCalls:
    """get_stats conditionally fetches switch_usage and power_info."""

    @pytest.fixture
    async def mock_client(self):
        async with httpx.AsyncClient() as session:
            c = Client.__new__(Client)
            c.gateway = "TEST-GW-001"
            c.snno = 0
            c.url_base = "https://energy.franklinwh.com/"
            c.token = "test-token"
            c.session = session
            c.fetcher = None
            c.metrics = ClientMetrics()
            c.rate_limiter = None
            c.stale_cache = None
            c.edge_tracker = None
            c._not_grid_tied = False   # default: grid-tied (set by Client.__init__ in production)
            # In-memory only (state_dir=None) so tests never touch disk.
            from franklinwh_cloud.heartbeat import GatewayHeartbeat
            c._heartbeat = GatewayHeartbeat("test-gateway", None)
            yield c

    @respx.mock
    async def test_no_switch_call_when_inactive(self, mock_client):
        """When pro_load=[0,0,0], _switch_usage should NOT be called."""
        composite_route = respx.get(
            "https://energy.franklinwh.com/hes-gateway/terminal/getDeviceCompositeInfo"
        ).mock(return_value=httpx.Response(200, json={
            "code": 200,
            "result": {
                "currentWorkMode": 2,
                "runtimeData": {**SAMPLE_RUNTIME, "pro_load": [0, 0, 0]},
            },
        }))
        mqtt_route = respx.post(
            "https://energy.franklinwh.com/hes-gateway/terminal/sendMqtt"
        ).mock(return_value=httpx.Response(200, json={
            "code": 200,
            "result": {"dataArea": "{}"},
        }))

        await mock_client.get_stats()
        assert composite_route.called
        assert not mqtt_route.called  # No switch_usage call

    @respx.mock
    async def test_switch_call_when_active(self, mock_client):
        """When pro_load has active circuits, _switch_usage SHOULD be called."""
        respx.get(
            "https://energy.franklinwh.com/hes-gateway/terminal/getDeviceCompositeInfo"
        ).mock(return_value=httpx.Response(200, json={
            "code": 200,
            "result": {
                "currentWorkMode": 1,
                "runtimeData": {**SAMPLE_RUNTIME, "pro_load": [1, 0, 0]},
            },
        }))
        mqtt_route = respx.post(
            "https://energy.franklinwh.com/hes-gateway/terminal/sendMqtt"
        ).mock(return_value=httpx.Response(200, json={
            "code": 200,
            "result": {"dataArea": json.dumps(SAMPLE_SWITCH_DATA)},
        }))

        await mock_client.get_stats()
        assert mqtt_route.called


class TestSolarHaveVoFlags:
    """MPPT and PV-port flags come from result.solarHaveVo, and null stays None."""

    @pytest.fixture
    async def mock_client(self):
        async with httpx.AsyncClient() as session:
            c = Client.__new__(Client)
            c.gateway = "TEST-GW-001"
            c.snno = 0
            c.url_base = "https://energy.franklinwh.com/"
            c.token = "test-token"
            c.session = session
            c.fetcher = None
            c.metrics = ClientMetrics()
            c.rate_limiter = None
            c.stale_cache = None
            c.edge_tracker = None
            c._not_grid_tied = False
            from franklinwh_cloud.heartbeat import GatewayHeartbeat
            c._heartbeat = GatewayHeartbeat("test-gateway", None)
            yield c

    async def _current(self, client, solar_have_vo, runtime=None):
        respx.get(
            "https://energy.franklinwh.com/hes-gateway/terminal/getDeviceCompositeInfo"
        ).mock(return_value=httpx.Response(200, json={
            "code": 200,
            "result": {
                "currentWorkMode": 1,
                "runtimeData": {**SAMPLE_RUNTIME, "pro_load": [0, 0, 0], **(runtime or {})},
                "solarHaveVo": solar_have_vo,
            },
        }))
        return (await client.get_stats()).current

    @respx.mock
    async def test_reads_flags_from_solar_have_vo(self, mock_client):
        cur = await self._current(mock_client, {
            "mpptEnFlag": True, "mpptExportEn": 1,
            "installPv1Port": 1, "installPv2Port": 1,
        })
        assert cur.mppt_en_flag is True
        assert cur.mppt_export_en == 1
        assert cur.install_pv1_port == 1
        assert cur.install_pv2_port == 1

    @respx.mock
    async def test_null_mppt_flags_stay_none(self, mock_client):
        cur = await self._current(mock_client, {"mpptEnFlag": None, "mpptExportEn": None})
        assert cur.mppt_en_flag is None
        assert cur.mppt_export_en is None

    @respx.mock
    async def test_disabled_is_false_not_none(self, mock_client):
        cur = await self._current(mock_client, {"mpptEnFlag": False, "mpptExportEn": 0})
        assert cur.mppt_en_flag is False
        assert cur.mppt_export_en == 0

    @respx.mock
    async def test_falls_back_to_runtime_data(self, mock_client):
        cur = await self._current(mock_client, {}, runtime={"mpptEnFlag": True, "installPv1Port": 1})
        assert cur.mppt_en_flag is True
        assert cur.install_pv1_port == 1
