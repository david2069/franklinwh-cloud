import pathlib as _pl; REPO = _pl.Path(__file__).resolve().parents[4]
import asyncio, json, sys, tempfile
sys.path.insert(0, str(REPO))
import httpx, respx
from franklinwh_cloud.client import Client
from franklinwh_cloud.metrics import ClientMetrics, StaleDataCache, EdgeTracker
from franklinwh_cloud.heartbeat import GatewayHeartbeat
from tests.test_get_stats import SAMPLE_RUNTIME, SAMPLE_SWITCH_DATA

BASE = "https://energy.franklinwh.com/"
COMP = BASE + "hes-gateway/terminal/getDeviceCompositeInfo"
MQTT = BASE + "hes-gateway/terminal/sendMqtt"
OFFG = BASE + "hes-gateway/terminal/selectOffgrid"

def mk(session, stale=None):
    c = Client.__new__(Client)
    c.gateway = "TEST-GW-001"; c.snno = 0; c.url_base = BASE; c.token = "t"
    c.session = session; c.fetcher = None; c.metrics = ClientMetrics()
    c.rate_limiter = None; c.stale_cache = stale; c.edge_tracker = None
    c._not_grid_tied = False; c._heartbeat = GatewayHeartbeat("g", None)
    c.mqtt_read_retries = 0; c._canary_tripped = True; c._canary_baseline_version="x"; c._emulate_app_version="x"
    return c

def ok(result): return httpx.Response(200, json={"code": 200, "result": result})

def brief(s):
    cu = s.current
    return dict(soc=cu.battery_soc, solar=cu.solar_production, load=cu.home_load, grid=cu.grid_connection_state.value,
                work_mode=cu.work_mode, desc=cu.work_mode_desc, relay1=cu.grid_relay1, stale=s.is_stale, reason=s.stale_reason)

async def run(name, coro):
    try:
        r = await coro
        print(name, '->', brief(r) if hasattr(r, 'current') else r)
        return r
    except Exception as e:
        print(name, '-> RAISED', type(e).__name__, str(e)[:100])

async def main():
    async with httpx.AsyncClient() as session:
        # 1. corpus shape: valid False, runtimeData null (98 samples)
        with respx.mock:
            respx.get(url__startswith=COMP).mock(return_value=ok({"valid": False, "deviceStatus": 1, "runtimeData": None, "solarHaveVo": None, "currentWorkMode": None}))
            c = mk(session)
            await run("1 valid=False runtimeData=null", c.get_stats())
        # 1b. good then invalid then result null
        with respx.mock:
            good = ok({"valid": True, "deviceStatus": 1, "runtimeData": dict(SAMPLE_RUNTIME, pro_load=[0,0,0]), "solarHaveVo": {}, "currentWorkMode": 2})
            bad = ok({"valid": False, "deviceStatus": 1, "runtimeData": None, "solarHaveVo": None, "currentWorkMode": None})
            respx.get(url__startswith=COMP).mock(side_effect=[good, bad, httpx.Response(200, json={"code":200,"result":None})])
            c = mk(session)
            s1 = await run("1b good", c.get_stats())
            await run("1b then invalid", c.get_stats())
            s3 = await run("1b then result null (last-known = the zeros)", c.get_stats())
        # 2. corpus shape B: runtimeData dict, fields null (10 samples)
        with respx.mock:
            respx.get(url__startswith=COMP).mock(return_value=ok({"valid": None, "deviceStatus": 1, "runtimeData": {k: None for k in SAMPLE_RUNTIME} | {"completeInstallFlag": 1}, "solarHaveVo": {}, "currentWorkMode": 2}))
            c = mk(session)
            await run("2 runtimeData fields null", c.get_stats())
        # 3. switch usage fails while composite fine
        for label, resp in [("code136", httpx.Response(200, json={"code":136,"message":"offline"})), ("504 html", httpx.Response(504, text="<html>504</html>"))]:
            with respx.mock:
                respx.get(url__startswith=COMP).mock(return_value=ok({"valid": True, "runtimeData": SAMPLE_RUNTIME, "solarHaveVo": {}, "currentWorkMode": 2}))
                respx.post(url__startswith=MQTT).mock(return_value=resp)
                c = mk(session)
                await run(f"3 smart circuit on + sendMqtt {label}", c.get_stats())
        # 3b. include_electrical failure for comparison
        with respx.mock:
            respx.get(url__startswith=COMP).mock(return_value=ok({"valid": True, "runtimeData": dict(SAMPLE_RUNTIME, pro_load=[0,0,0]), "solarHaveVo": {}, "currentWorkMode": 2}))
            respx.post(url__startswith=MQTT).mock(return_value=httpx.Response(504, text="<html>"))
            c = mk(session)
            await run("3b include_electrical + sendMqtt 504", c.get_stats(include_electrical=True))
        # 4. shape changes
        shapes = {
            "main_sw int": dict(SAMPLE_RUNTIME, main_sw=1, pro_load=[0,0,0]),
            "run_status 'charging'": dict(SAMPLE_RUNTIME, run_status="charging", pro_load=[0,0,0]),
            "soc string '85'": dict(SAMPLE_RUNTIME, soc="85", pro_load=[0,0,0]),
            "soc key renamed": {k: v for k, v in dict(SAMPLE_RUNTIME, pro_load=[0,0,0]).items() if k != "soc"},
            "runtimeData list": [SAMPLE_RUNTIME],
            "pro_load int 1": dict(SAMPLE_RUNTIME, pro_load=1),
            "main_sw missing": {k: v for k, v in dict(SAMPLE_RUNTIME, pro_load=[0,0,0]).items() if k != "main_sw"},
        }
        for label, rd in shapes.items():
            with respx.mock:
                respx.get(url__startswith=COMP).mock(return_value=ok({"valid": True, "runtimeData": rd, "solarHaveVo": {}, "currentWorkMode": 2}))
                c = mk(session)
                await run(f"4 {label}", c.get_stats())
        with respx.mock:
            respx.get(url__startswith=COMP).mock(return_value=ok([{"runtimeData": SAMPLE_RUNTIME}]))
            c = mk(session); await run("4 result is list", c.get_stats())
        # 5. stale cache + get_stats
        with respx.mock:
            good = ok({"valid": True, "runtimeData": dict(SAMPLE_RUNTIME, pro_load=[0,0,0]), "solarHaveVo": {}, "currentWorkMode": 2})
            respx.get(url__startswith=COMP).mock(side_effect=[good, httpx.Response(504, text="<html>504</html>"), httpx.ConnectTimeout("t")])
            c = mk(session, StaleDataCache(max_age_s=300, enabled=True))
            await run("5 fresh", c.get_stats())
            await run("5 then 504 (tolerate_stale_data)", c.get_stats())
            await run("5 then timeout (tolerate_stale_data)", c.get_stats())
        # 6. aliasing of last-known
        with respx.mock:
            good = ok({"valid": True, "runtimeData": dict(SAMPLE_RUNTIME, pro_load=[0,0,0]), "solarHaveVo": {}, "currentWorkMode": 2})
            respx.get(url__startswith=COMP).mock(side_effect=[good, httpx.Response(200, json={"code":200,"result":None}), httpx.Response(200, json={"code":136,"message":"Current gateway offline","result":None})])
            c = mk(session)
            s1 = await c.get_stats(); before = s1.is_stale
            s2 = await c.get_stats()
            print("6 same object:", s1 is s2, "| first reading is_stale before/after:", before, s1.is_stale)
            await run("6 code 136 result null", c.get_stats())
        # 7. grid status lookup fails -> OUTAGE
        with respx.mock:
            respx.get(url__startswith=COMP).mock(return_value=ok({"valid": True, "runtimeData": dict(SAMPLE_RUNTIME, pro_load=[0,0,0], main_sw=[0,0,1]), "solarHaveVo": {}, "currentWorkMode": 2}))
            respx.get(url__startswith=OFFG).mock(return_value=httpx.Response(504, text="<html>"))
            c = mk(session); await run("7 relay open + selectOffgrid 504", c.get_stats())
        with respx.mock:
            respx.get(url__startswith=COMP).mock(return_value=ok({"valid": True, "runtimeData": dict(SAMPLE_RUNTIME, pro_load=[0,0,0], main_sw=[0,0,1]), "solarHaveVo": {}, "currentWorkMode": 2}))
            respx.get(url__startswith=OFFG).mock(return_value=httpx.Response(200, json={"code":200,"result":None}))
            c = mk(session); await run("7b relay open + selectOffgrid result null", c.get_stats())
asyncio.run(main())
