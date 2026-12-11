import pathlib as _pl; REPO = _pl.Path(__file__).resolve().parents[4]
import asyncio, json, sys, logging
sys.path.insert(0, str(REPO))
from unittest.mock import patch, AsyncMock
from franklinwh_cloud.mixins.modes import ModesMixin
from franklinwh_cloud.mixins.devices import DevicesMixin
from franklinwh_cloud.mixins.network import NetworkMixin
import franklinwh_cloud.mixins.network as netmod
from franklinwh_cloud.exceptions import *
from franklinwh_cloud.models import Stats, Current, Totals, empty_stats
logging.disable(logging.CRITICAL)

def toulist():
    return {"code": 200, "result": {"currendId": 2, "tariffSettingFlag": 0, "touSendStatus": None, "stopMode": 0, "list": [
        {"id": 1, "workMode": 1, "oldIndex": 3, "name": "TOU", "soc": 20, "editSocFlag": True, "electricityType": 1, "maxSoc": 100, "minSoc": 5},
        {"id": 2, "workMode": 2, "oldIndex": 2, "name": "Self", "soc": 20, "editSocFlag": True, "electricityType": 1, "maxSoc": 100, "minSoc": 5},
        {"id": 3, "workMode": 3, "oldIndex": 1, "name": "EB", "soc": 100, "editSocFlag": False, "electricityType": 1, "maxSoc": 100, "minSoc": 100}]}}
def comp(rt={"mode": 1}): return {"code": 200, "result": {"valid": 1, "currentWorkMode": 3, "deviceStatus": 1, "runtimeData": rt}}

class M(ModesMixin, DevicesMixin, NetworkMixin):
    gateway = "GW"; url_base = "https://x/"
    def __init__(self): self.posts = []; self.post_results = []; self.mq = []
    async def get_device_composite_info(self): return self.composite
    composite = comp()
    async def get_gateway_tou_list(self): return toulist()
    async def get_storm_settings(self): return {"result": {"enableStorm": 0}}
    async def _post(self, url, payload=None, params=None, **kw):
        self.posts.append((url.split("/")[-1], payload, params))
        return self.post_results.pop(0) if self.post_results else {"code": 200, "result": {}}
    def _build_payload(self, ty, data): return data
    async def get_stats(self):
        s = empty_stats(); s.current.battery_soc = 3.0; return s

async def main():
    real_sleep = asyncio.sleep
    async def nosleep(*a, **k): await real_sleep(0)
    with patch("asyncio.sleep", nosleep):
        print("1. reset_tou_mode: SOC 3% (< min 10), TOU switch refused")
        m = M(); m.post_results = [{"code": 200}, {"code": 400, "message": "refused"}]
        r = await m.reset_tou_mode(max_verify_attempts=1, verify_interval_s=0)
        print("   ok:", r["ok"], "error:", r["error"]); [print("   ", s) for s in r["steps"][:4]]
        print("   started in workMode 3 (Emergency Backup); writes sent:", [p[0].split("&workMode=")[1][:1] for p in m.posts])
    print("2. set_mode SOC range (minSoc 5, maxSoc 100)")
    for soc in (500, -5, "999"):
        m = M(); ok = await m.set_mode(2, soc); print("   requestedSOC", repr(soc), "->", ok, m.posts[-1][0].split("?")[1].split("&")[2])
    print("3. set_mode with runtimeData null")
    m = M(); m.composite = comp(None)
    try: await m.set_mode(2)
    except Exception as e: print("   raised", type(e).__name__, e, "posts:", len(m.posts))
    print("4. update_soc() defaults / garbage")
    m = M(); await m.update_soc(); await m.update_soc("abc", 9); print("   ", [p[2] for p in m.posts])
    print("5. smart circuit setters")
    class D(M):
        async def get_smart_circuits_info(self): return {"Sw1Mode": 0, "Sw1MsgType": 0, "Sw2Mode": 1, "Sw2MsgType": 0, "Sw1Time": ["2026-06-19 07:00"]*4}
        async def _mqtt_send(self, p, read_only=False): self.mq.append(p); return {"result": {"dataArea": '{"result": 0}'}}
    d = D(); await d.set_smart_circuit_state(1, "off"); print("   set_smart_circuit_state(1,'off') ->", {k: v for k, v in d.mq[-1].items() if k.startswith("Sw1M") or k.startswith("Sw1P")})
    d = D(); await d.set_smart_switch_state(1, "SCHEDULE"); print("   set_smart_switch_state(1,'SCHEDULE') ->", {k: v for k, v in d.mq[-1].items() if k.startswith("Sw1M") or k.startswith("Sw1P")})
    d = D(); await d.set_smart_circuit_soc_cutoff(1, True, 500); await d.set_smart_circuit_load_limit(1, -40); print("   soc_cutoff 500 ->", d.mq[0]["Sw1SocLowSet"], "; load_limit -40 ->", d.mq[1]["Sw1LoadLimit"])
    d = D(); r = await d.set_smart_circuit_schedule(1, [{"start": "7am", "end": None, "enabled": False}], confirm=True, verify=False); print("   disabled window garbage ->", d.mq[-1]["Sw1Time"])
    print("6. set_generator_mode refused")
    m = M(); m.post_results = [{"code": 500, "message": "fail", "result": None}]; print("   returns", await m.set_generator_mode("banana"), "payload", m.posts[-1][1])
    print("7. switch_to_wifi: write answered by code 102 / 504 / dropped connection")
    class W(M):
        async def get_wifi_config(self): return {"wifi_ssid": "home", "wifi_password": self.pw, "ap_ssid": "AP", "ap_password": None}
        pw = "secret"
        async def get_network_state(self): return {"active": {}}
        async def _mqtt_send(self, p, read_only=False):
            self.mq.append(p)
            if self.exc: raise self.exc
            return {"result": {"dataArea": '{"result": 0}'}}
        async def _verify_wifi_switch(self, *a, **k): return {"state": "VERIFY-RAN"}
    with patch.object(netmod, "network_write_preflight", lambda *a, **k: {"passed": True, "reasons": []}):
        for exc in (FranklinWHTimeoutError("u", 30), DeviceTimeoutException("102"), InvalidResponseError("504", status_code=504, body=""), FranklinWHConnectionError("u", OSError("reset"), may_have_reached_server=True)):
            w = W(); w.exc = exc
            try:
                r = await w.switch_to_wifi("home", confirm=True, scan=False); print("   ", type(exc).__name__, "-> returned, verification:", r["verification"]["state"])
            except Exception as e: print("   ", type(exc).__name__, "-> RAISED", type(e).__name__, "(write sent:", len(w.mq), ", no verify)")
        w = W(); w.exc = None; w.pw = None
        r = await w.switch_to_wifi("home", confirm=True, scan=False)
        print("   stored password absent -> wrote wifi_Pw=%r ap_Pw=%r, source=%s" % (w.mq[-1]["wifi_Pw"], w.mq[-1]["ap_Pw"], r["requested"]["password_source"]))
asyncio.run(main())
