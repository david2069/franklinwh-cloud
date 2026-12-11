"""DEF-STALE-CACHE-UNBOUNDED: the stale cache stored every distinct successful
GET even when disabled, never evicted, and after #88 was keyed per request,
so a long-running poller grew without bound. EdgeTracker.transitions grew by
one per PoP change. Offline (AP-13).
"""
import httpx
import pytest

from franklinwh_cloud.client import Client
from franklinwh_cloud.metrics import EdgeTracker, StaleDataCache

SERIAL = "99900000000000009999"
URL = "https://example.invalid/hes-gateway/terminal/getPowerByDay"


class _T:
    info = {}


def _ok(request):
    return httpx.Response(200, json={"code": 200, "result": {"d": request.url.params.get("day")}})


@pytest.mark.asyncio
async def test_default_client_stores_nothing(tmp_path):
    c = Client(_T(), SERIAL, force_state_dir=str(tmp_path), heartbeat=False)
    c.session = httpx.AsyncClient(transport=httpx.MockTransport(_ok))
    for d in range(50):
        await c._get(URL, {"day": str(d)})
    assert c.stale_cache.snapshot()["cached_endpoints"] == 0


@pytest.mark.asyncio
async def test_enabled_cache_is_capped(tmp_path, monkeypatch):
    monkeypatch.setattr(StaleDataCache, "MAX_ENTRIES", 10)
    c = Client(_T(), SERIAL, force_state_dir=str(tmp_path), heartbeat=False,
               tolerate_stale_data=True)
    c.session = httpx.AsyncClient(transport=httpx.MockTransport(_ok))
    for d in range(40):
        await c._get(URL, {"day": str(d)})
    assert c.stale_cache.snapshot()["cached_endpoints"] == 10


def test_oldest_dropped_newest_kept(monkeypatch):
    monkeypatch.setattr(StaleDataCache, "MAX_ENTRIES", 3)
    cache = StaleDataCache(max_age_s=0)
    for k in "abcd":
        cache.store(k, {"code": 200, "k": k})
    cache.store("b", {"code": 200, "k": "b2"})      # refresh b → newest
    cache.store("e", {"code": 200, "k": "e"})
    assert list(cache._cache) == ["d", "b", "e"]
    assert cache.get("b")["k"] == "b2"


def test_expired_entries_evicted_on_store(monkeypatch):
    import franklinwh_cloud.metrics as m
    now = [1000.0]
    monkeypatch.setattr(m.time, "time", lambda: now[0])
    cache = StaleDataCache(max_age_s=60)
    cache.store("old", {"code": 200})
    now[0] += 120
    cache.store("new", {"code": 200})
    assert list(cache._cache) == ["new"]


def test_edge_transitions_bounded_but_counted():
    et = EdgeTracker()
    for i in range(500):
        et.record_response({"x-amz-cf-pop": "SYD1-P1" if i % 2 else "MEL50-C1",
                            "x-cache": "Miss from cloudfront"})
    snap = et.snapshot()
    assert len(et.transitions) == 50
    assert snap["edge_transitions"] == 499
    assert len(snap["transition_log"]) == 10
