import pathlib as _pl; REPO = _pl.Path(__file__).resolve().parents[4]
import asyncio, json, sys, tempfile, pathlib, logging
logging.disable(logging.CRITICAL)
sys.path.insert(0, str(REPO))
import httpx, respx
from unittest.mock import AsyncMock, MagicMock
from franklinwh_cloud.client import Client
from franklinwh_cloud.metrics import ClientMetrics, StaleDataCache, EdgeTracker, RateLimiter, RateLimitExceeded
from franklinwh_cloud.heartbeat import GatewayHeartbeat
from franklinwh_cloud.exceptions import FranklinWHConnectionError, TokenExpiredException, FranklinWHError
from franklinwh_cloud.cache import MethodCache
BASE = "https://energy.franklinwh.com/"

def mqc(side):
    c = MagicMock(spec=Client); c.url_base = BASE
    c._post = AsyncMock(side_effect=side)
    c._heartbeat = GatewayHeartbeat("g", None); c.mqtt_read_retries = 0
    c.metrics = ClientMetrics()
    c._mqtt_send = Client._mqtt_send.__get__(c)
    return c

async def main():
    # H1: non-gateway failures recorded as gateway failures
    cases = {
      "our network down (ConnectError)": FranklinWHConnectionError("u", httpx.ConnectError("dns"), may_have_reached_server=False),
      "token expired": TokenExpiredException("401"),
      "local daily budget exhausted (nothing sent)": RateLimitExceeded("budget"),
    }
    for label, exc in cases.items():
        c = mqc([{"code": 200, "result": {}}, exc])
        await c._mqtt_send("w")
        try: await c._mqtt_send("w")
        except Exception as e: pass
        s = c._heartbeat.snapshot()
        print("H1", label, "->", s["last_outcome"], "consecutive", s["consecutive_failures"], "offline_for_s", s["offline_for_s"])
    c = mqc([{"code": 200, "result": {}}, {"code": 429, "message": "Too Many Requests", "result": None, "retry_after": 30}])
    await c._mqtt_send("w")
    try: await c._mqtt_send("w")
    except Exception as e: print("   429 raised", type(e).__name__)
    print("H1 cloud 429 ->", c._heartbeat.snapshot()["last_outcome"])
    print("RateLimitExceeded is FranklinWHError:", issubclass(RateLimitExceeded, FranklinWHError))

    # H2: state file with valid non-dict JSON / wrong types
    d = pathlib.Path(tempfile.mkdtemp(dir='.'))
    for content in ["null", "[]", '"x"']:
        (d / "g.json").write_text(content)
        try: GatewayHeartbeat("g", d); print("H2", content, "ok")
        except Exception as e: print("H2", content, "-> RAISED in constructor", type(e).__name__, e)
    (d / "g.json").write_text(json.dumps({"consecutive_failures": "3", "last_success": 1733900000, "last_outcome": "failure"}))
    hb = GatewayHeartbeat("g", d)
    for fn in (hb.snapshot, hb.record_failure):
        try: fn(); print("H2 types", fn.__name__, "ok")
        except Exception as e: print("H2 wrong types", fn.__name__, "-> RAISED", type(e).__name__, e)
    (d / "g.json").write_text(json.dumps({"consecutive_failures": 1, "last_success": "2026-12-01T00:00:00", "last_outcome": "failure"}))
    try: print(GatewayHeartbeat("g", d).snapshot()["offline_for_s"])
    except Exception as e: print("H2 naive timestamp -> RAISED", type(e).__name__, e)

    # C1: stale cache stores when disabled, never evicts
    async with httpx.AsyncClient() as session:
        c = Client.__new__(Client)
        c.gateway = "G"; c.snno = 0; c.url_base = BASE; c.token = "t"; c.session = session; c.fetcher=None
        c.metrics = ClientMetrics(); c.rate_limiter = None; c.edge_tracker = None
        c.stale_cache = StaleDataCache(max_age_s=300, enabled=False)   # what Client.__init__ builds by default
        c._canary_tripped = True; c._canary_baseline_version="x"; c._emulate_app_version="x"
        with respx.mock:
            respx.get(url__startswith=BASE).mock(return_value=httpx.Response(200, json={"code": 200, "result": {"pad": "x" * 50000}}))
            for i in range(400):
                await c.get_power_by_day(f"2026-{1 + i // 31:02d}-{1 + i % 31:02d}")
        snap = c.stale_cache.snapshot()
        size = sum(len(json.dumps(v[1])) for v in c.stale_cache._cache.values())
        print("C1 default client (tolerate_stale_data=False): entries", snap["cached_endpoints"], "enabled", snap["enabled"], "retained bytes ~", size, "snapshot endpoints listed", len(snap["endpoints"]))
    sc = StaleDataCache(max_age_s=1, enabled=True); sc.store("k", {"a": 1})
    import time; time.sleep(1.2); print("C1 expired get:", sc.get("k"), "still held:", sc.is_populated("k"))

    # C2: edge tracker transitions unbounded
    et = EdgeTracker()
    for i in range(20000): et.record_response({"x-amz-cf-pop": "A" if i % 2 else "B", "x-cache": "Miss"})
    print("C2 transitions held:", len(et.transitions))

    # C3: method cache returns the same mutable object; expired entries kept
    mc = MethodCache({"m": 60}); r = {"k": [1]}; mc.set("m", 1, r); got = mc.get("m", 1); got["k"].append(2)
    print("C3 cached object mutated by caller:", mc.get("m", 1))

    # R1: limiter doesn't count calls that raise
    from franklinwh_cloud.metrics import instrumented_retry
    from franklinwh_cloud.exceptions import FranklinWHTimeoutError
    rl = RateLimiter(calls_per_minute=5, daily_budget=10); m = ClientMetrics()
    async def boom(): raise FranklinWHTimeoutError("u", 30)
    for _ in range(50):
        try: await instrumented_retry(m, "e", "GET", boom, lambda j: True, None, rate_limiter=rl)
        except Exception: pass
    print("R1 50 timed-out calls; limiter saw:", rl.snapshot()["calls_last_minute"], "calls_today", rl.snapshot()["calls_today"], "| metrics total_calls", m.total_calls)
asyncio.run(main())
