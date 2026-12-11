"""`set_tou_schedule` saves nothing when it can't read the current tariff.

DEF-TOU-FAILED-READ-OVERWRITES: the save rebuilds the whole tariff from two
reads of `getTouDispatchDetail`. A failed second read used to be swallowed
("using defaults"), and an error code on the first went unchecked, so the save
replaced every season with one 12-month season at zero rates.
Offline: the mixin's reads and save are mocked (AP-13).
"""
import copy

import pytest

from franklinwh_cloud.exceptions import (
    FranklinWHConnectionError,
    FranklinWHError,
    FranklinWHTimeoutError,
)
from franklinwh_cloud.mixins.tou import TouMixin

TEMPLATE = {"id": 1, "name": "T", "electricCompany": "C", "eletricCompanyId": 5,
            "workMode": 1, "countryId": 3, "provinceId": 87, "countryEn": "A",
            "countryZh": "z", "eleCompanyFullName": "C"}


def _day(day_type, rate):
    return {"id": 100 + day_type, "dayType": day_type, "dayName": "d",
            "eleticRatePeak": rate, "eleticRateValley": rate / 2,
            "detailVoList": [{"startHourTime": "00:00", "endHourTime": "24:00",
                              "waveType": 0, "name": "x", "dispatchId": 6}]}


def _detail():
    return {"code": 200, "result": {"template": dict(TEMPLATE), "strategyList": [
        {"id": 11, "seasonName": "Summer", "month": "10,11,12,1,2,3", "templateId": 1,
         "dayTypeVoList": [_day(1, 0.50), _day(2, 0.40)]},
        {"id": 12, "seasonName": "Winter", "month": "4,5,6,7,8,9", "templateId": 1,
         "dayTypeVoList": [_day(1, 0.20), _day(2, 0.10)]},
    ]}}


class _Tou(TouMixin):
    gateway = "GW"
    url_base = "https://x/"

    def __init__(self, *reads):
        self.reads = list(reads)
        self.saved = None

    async def get_tou_dispatch_detail(self):
        r = self.reads.pop(0) if len(self.reads) > 1 else self.reads[0]
        if isinstance(r, BaseException):
            raise r
        return copy.deepcopy(r)

    async def get_home_gateway_list(self):
        return {"result": [{"id": "GW", "account": "acct"}]}

    async def get_pcs_hintinfo(self, ids):
        return {}

    async def save_tou_dispatch(self, payload):
        self.saved = payload
        return {"code": 200, "result": {"id": 1}}


BAD_REPLIES = [
    {"code": 500, "message": "system busy", "result": None},
    {"code": 200, "message": "ok", "result": None},
    {"code": 10009, "message": "token expired"},
    {"status": 500, "message": ""},
]


@pytest.mark.asyncio
class TestFailedReadSavesNothing:

    @pytest.mark.parametrize("exc", [
        FranklinWHTimeoutError("https://x/?gatewayId=GW", 30),
        FranklinWHConnectionError("https://x/", OSError("reset")),
    ])
    async def test_second_read_raises(self, exc):
        t = _Tou(_detail(), exc)
        with pytest.raises(type(exc)):
            await t.set_tou_schedule("SELF", month=5)
        assert t.saved is None

    @pytest.mark.parametrize("bad", BAD_REPLIES)
    async def test_second_read_bad_reply(self, bad):
        t = _Tou(_detail(), bad)
        with pytest.raises(FranklinWHError, match="nothing was saved"):
            await t.set_tou_schedule("SELF", month=5)
        assert t.saved is None

    @pytest.mark.parametrize("bad", BAD_REPLIES)
    async def test_first_read_bad_reply(self, bad):
        t = _Tou(bad, _detail())
        with pytest.raises(FranklinWHError) as ei:
            await t.set_tou_schedule("SELF", month=5)
        assert t.saved is None
        assert ei.value.code == bad.get("code")

    async def test_first_read_raises(self):
        t = _Tou(FranklinWHTimeoutError("https://x/", 30))
        with pytest.raises(FranklinWHTimeoutError):
            await t.set_tou_schedule("SELF", month=5)
        assert t.saved is None


@pytest.mark.asyncio
class TestGoodReadUnchanged:

    async def test_existing_seasons_and_rates_kept(self):
        t = _Tou(_detail())
        await t.set_tou_schedule("SELF", month=5)
        assert t.saved is not None
        seasons = t.saved["strategyList"]
        assert [s["seasonName"] for s in seasons] == ["Summer", "Winter"]
        assert t.saved["template"]["id"] == 1
        rates = [d["eleticRatePeak"] for s in seasons for d in s["dayTypeVoList"]]
        assert any(r for r in rates)          # not all zero

    async def test_code_200_with_no_tariff_still_saves(self):
        """ASSUMED first-setup case: a valid reply with no template or seasons."""
        t = _Tou({"code": 200, "result": {"template": None, "strategyList": []}})
        await t.set_tou_schedule("SELF")
        assert t.saved is not None
