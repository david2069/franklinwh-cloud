import asyncio, io, json, logging, os, tempfile, httpx
from franklinwh_cloud.client import Client
os.chdir(tempfile.mkdtemp())
buf = io.StringIO(); logging.basicConfig(stream=buf, level=logging.WARNING, force=True)
class F:
    info = {"token": "t"}
    async def get_token(self, force_refresh=False): return "t"
mode = {"v": 102}
def handler(req):
    if mode["v"] == "timeout": raise httpx.ReadTimeout("t/o", request=req)
    return httpx.Response(200, json={"code": mode["v"], "message": "srv-msg"})
async def main():
    c = Client(F(), "FAKEGW0000001234", heartbeat=False); c.token = "t"
    c.session = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    for v in (102, 136, 400, "timeout"):
        mode["v"] = v
        try:
            await c._mqtt_send(c._build_payload(311, {"opt": 1, "Sw1Mode": 1}))
        except Exception as e:
            print(v, "->", type(e).__name__, "| bases:", [b.__name__ for b in type(e).__mro__[1:3]], "| str:", str(e)[:110],
                  "| code attr:", getattr(e, "code", "<none>"), "| __cause__:", type(e.__cause__).__name__, "| __context__:", type(e.__context__).__name__)
    print("log at default level:", repr(buf.getvalue()))
asyncio.run(main())
