import pathlib as _pl; REPO = _pl.Path(__file__).resolve().parents[4]
import asyncio, json, copy, sys, logging
sys.path.insert(0, str(REPO))
from franklinwh_cloud.mixins.tou import TouMixin
from franklinwh_cloud.mixins.modes import ModesMixin
from franklinwh_cloud.mixins.devices import DevicesMixin
from franklinwh_cloud.mixins.network import NetworkMixin
from franklinwh_cloud.exceptions import *
logging.disable(logging.CRITICAL)

def blk(s, e, d=6, w=0): return {"startHourTime": s, "endHourTime": e, "waveType": w, "name": "x", "dispatchId": d}
def dt(daytype, rate, blocks, extra=None):
    d = {"id": 100+daytype, "dayType": daytype, "dayName": "d", "detailVoList": blocks,
         "eleticRatePeak": rate, "eleticRateValley": rate/2, "eleticSellPeak": rate/4}
    return d
TEMPLATE = {"id": 1, "name": "T", "electricCompany": "C", "eletricCompanyId": 5, "workMode": 1, "countryId": 3,
            "provinceId": 87, "countryEn": "A", "countryZh": "z", "eleCompanyFullName": "C"}
def detail():
    return {"code": 200, "result": {"template": dict(TEMPLATE), "strategyList": [
        {"id": 11, "seasonName": "Summer", "month": "10,11,12,1,2,3", "templateId": 1,
         "dayTypeVoList": [dt(1, 0.50, [dict(blk("00:00","24:00",8), id=7, solarPriority="1,2,3", loadPriority="1,2,0", gridChargeMax=5000, maxChargeSoc=100)]),
                           dt(2, 0.40, [blk("00:00","24:00")])]},
        {"id": 12, "seasonName": "Winter", "month": "4,5,6,7,8,9", "templateId": 1,
         "dayTypeVoList": [dt(1, 0.20, [dict(blk("00:00","24:00",8), id=9, solarPriority="1,2,3", loadPriority="1,2,0", gridChargeMax=5000)]), dt(2, 0.10, [blk("00:00","24:00")])]},
    ], "detailDefaultVo": {"touDispatchList": [{"id": 6, "solarPriority": "1,3,2", "loadPriority": "1,3,2"}, {"id": 8, "solarPriority": "1,2,3", "loadPriority": "1,2,0"}]}}}

class C(TouMixin):
    gateway = "GW"; url_base = "https://x/"
    def __init__(self, details): self.details = list(details); self.saved = None
    async def get_tou_dispatch_detail(self):
        d = self.details.pop(0) if len(self.details) > 1 else self.details[0]
        if isinstance(d, Exception): raise d
        return copy.deepcopy(d)
    async def get_home_gateway_list(self): return {"result": [{"id": "OTHER", "account": "first-acct"}, {"id": "GW", "account": "my-acct"}]}
    async def get_pcs_hintinfo(self, l): return {}
    async def save_tou_dispatch(self, p): self.saved = p; return {"code": 200, "result": {"id": 1}}

def summ(p):
    for s in p["strategyList"]:
        print("   season", s["seasonName"], "id", repr(s["id"]), "months", s["month"])
        for d in s["dayTypeVoList"]:
            print("      dayType", d["dayType"], "peak", d.get("eleticRatePeak"), "valley", d.get("eleticRateValley"),
                  "blocks", [(b["startHourTime"], b["endHourTime"], b["dispatchId"], b.get("solarPriority"), b.get("loadPriority"), b.get("gridChargeMax")) for b in d["detailVoList"]])

async def main():
    print("A. second read fails (timeout) -> swallowed, full overwrite")
    c = C([detail(), FranklinWHTimeoutError("u", 30)])
    await c.set_tou_schedule("SELF", month=5); summ(c.saved)
    print("A2. read returns business error code 500 result None (both reads)")
    c = C([{"code": 500, "message": "system busy", "result": None}])
    await c.set_tou_schedule("SELF", month=5); summ(c.saved)
    print("   template id/name sent:", repr(c.saved["template"]["id"]), repr(c.saved["template"]["name"]), json.dumps(c.saved["template"])[:120])
    print("B. Winter (month 5) target: rates taken from Summer weekday")
    c = C([detail()]); await c.set_tou_schedule("SELF", month=5); summ(c.saved)
    print("   account sent:", c.saved["template"]["account"])
    print("C. overlap passes the 1440 check")
    c = C([detail()])
    await c.set_tou_schedule("CUSTOM", [blk("00:00","16:00"), blk("08:00","16:00",8)], month=5)
    print("   ", [(b["startHourTime"], b["endHourTime"], b["dispatchId"], b["name"], b["waveType"]) for b in c.saved["strategyList"][1]["dayTypeVoList"][0]["detailVoList"]])
    print("D. gap fill name/wave")
    c = C([detail()])
    await c.set_tou_schedule("CUSTOM", [blk("01:00","02:00",8)], month=5)
    print("   ", [(b["startHourTime"], b["endHourTime"], b["dispatchId"], b["name"], b["waveType"]) for b in c.saved["strategyList"][1]["dayTypeVoList"][0]["detailVoList"]])
    print("E. day_schedules unvalidated")
    c = C([detail()])
    await c.set_tou_schedule("SELF", month=5, day_schedules={"weekday": [{"startHourTime": "09:00", "endHourTime": "08:00", "dispatchId": 99}]})
    print("   ", [(d["dayType"], [(b.get("startHourTime"), b.get("endHourTime"), b.get("dispatchId"), b.get("waveType","<missing>")) for b in d["detailVoList"]]) for d in c.saved["strategyList"][1]["dayTypeVoList"]])
    print("F. lowercase custom skips schema")
    c = C([detail()])
    try:
        await c.set_tou_schedule("custom", [dict(blk("00:00","24:00", 99), waveType="zz")], month=5)
        print("   sent:", [(b["dispatchId"], b["waveType"]) for b in c.saved["strategyList"][1]["dayTypeVoList"][0]["detailVoList"]])
    except Exception as e: print("   raised", type(e).__name__, e)
    print("G. unknown rate key")
    c = C([detail()]); await c.set_tou_schedule("SELF", month=5, rates={"offpeak": 0.99, "peak": "abc"}); print("   peak", c.saved["strategyList"][1]["dayTypeVoList"][0]["eleticRatePeak"], "valley", c.saved["strategyList"][1]["dayTypeVoList"][0]["eleticRateValley"])
    print("H. save ok but result None")
    c = C([detail()])
    async def s(p): c.saved = p; return {"code": 200, "result": None}
    c.save_tou_dispatch = s
    try: await c.set_tou_schedule("SELF", month=5)
    except Exception as e: print("   raised after write:", type(e).__name__, e, "saved:", c.saved is not None)
    print("I. day_type=1 on season with weekday+weekend")
    c = C([detail()]); await c.set_tou_schedule("SELF", month=5, day_type=1); summ(c.saved)
asyncio.run(main())
