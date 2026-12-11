"""Offline (httpx.MockTransport): what reaches the log at CLI -vv. All values are fakes."""
import asyncio, io, json, logging, sys, tempfile, os
import httpx
from franklinwh_cloud.cli_output import configure_logging
from franklinwh_cloud.client import Client

GW = "FAKEGATEWAY000011112222"; AP = "FAKEAPOWER0000333344"; TOKEN = "FAKETOKEN-abcdef-0123456789"
EMAIL = "user@example.com"; MAC = "AA:BB:CC:DD:EE:FF"
os.chdir(tempfile.mkdtemp())

class Fetcher:
    info = {"token": TOKEN, "userId": 424242, "email": EMAIL}
    async def get_token(self, force_refresh=False): return TOKEN

def handler(req: httpx.Request):
    if req.url.path.endswith("sendMqtt"):
        return httpx.Response(200, json={"code": 200, "result": {"dataArea": json.dumps({"fhpSn": AP, "wifiMAC": MAC, "alarmEqSn": AP})}})
    return httpx.Response(200, json={"code": 200, "result": {"apowerSn": AP, "wifiMAC": MAC}})

async def main(verbosity):
    buf = io.StringIO()
    configure_logging(verbosity=verbosity)
    h = logging.StreamHandler(buf); h.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))
    logging.getLogger().handlers[:] = [h]
    c = Client(Fetcher(), GW, heartbeat=False)
    c.token = TOKEN
    hooks = c.session.event_hooks
    c.session = httpx.AsyncClient(transport=httpx.MockTransport(handler), event_hooks=hooks)
    await c.get_device_composite_info()
    await c.get_site_and_device_info()
    try: await c.get_bms_info(AP)
    except Exception as e: print("bms err", type(e).__name__, e)
    await c.aclose()
    lines = buf.getvalue().splitlines()
    print(f"=== verbosity={verbosity}: {len(lines)} log lines")
    for label, val in (("gateway serial", GW), ("aPower serial", AP), ("login token", TOKEN), ("e-mail", EMAIL), ("MAC", MAC), ("userId", "424242")):
        hits = [l for l in lines if val in l]
        print(f"-- {label}: {len(hits)} line(s)")
        seen = set()
        for l in hits:
            key = l.split(":")[0] + l[l.find(":")+1:][:40]
            if key in seen: continue
            seen.add(key)
            i = l.find(val)
            print("   ", l[:60].replace("\n"," "), "...", l[max(0,i-50):i+len(val)+10])

asyncio.run(main(int(sys.argv[1])))
