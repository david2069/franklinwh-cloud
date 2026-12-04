"""Request bodies match what the app sends (2026-12-05 app-vs-library audit).

- getPcsHintInfo: body key ``dispatchIdLst`` (sic), a flat list of ints
  (29/29 app captures, app 2.4.1-2.26.1). The library sent
  ``dispatchIdList`` wrapped in a second list.
- saveTouDispatch from ``set_tou_schedule``: ``coverContentFlag`` is a JSON
  bool (35/35 app captures). The library sent the string ``"false"``.

Offline: ``_post`` is mocked; nothing reaches the cloud (AP-13).
"""
import json
from unittest.mock import AsyncMock

import pytest

from franklinwh_cloud.client import Client
from tests.test_tou_set import _make_single_season_dispatch_detail, _make_sr_client


def _bare_client():
    c = Client.__new__(Client)
    c.gateway = "TEST-GW-001"
    c.url_base = "http://test/"
    c._post = AsyncMock(return_value={"code": 200, "result": {}})
    return c


@pytest.mark.asyncio
class TestPcsHintBody:

    async def test_flat_list_under_app_key(self):
        c = _bare_client()
        await c.get_pcs_hintinfo([6, 8])
        body = c._post.await_args.kwargs["payload"]
        assert body == {"gatewayId": "TEST-GW-001", "dispatchIdLst": [6, 8]}
        assert "dispatchIdList" not in body

    async def test_single_int_becomes_one_item_list(self):
        c = _bare_client()
        await c.get_pcs_hintinfo(6)
        assert c._post.await_args.kwargs["payload"]["dispatchIdLst"] == [6]

    async def test_set_tou_schedule_passes_flat_ids(self):
        c = _make_sr_client(_make_single_season_dispatch_detail())
        c.get_pcs_hintinfo = Client.get_pcs_hintinfo.__get__(c)
        await c.set_tou_schedule(
            touMode="CUSTOM",
            touSchedule=[{"startHourTime": "01:00", "endHourTime": "02:00",
                          "waveType": 0, "name": "Grid Charge", "dispatchId": 8}],
        )
        hint = next(call for call in c._post.await_args_list
                    if call.args[0].endswith("getPcsHintInfo"))
        ids = hint.kwargs["payload"]["dispatchIdLst"]
        assert ids and all(isinstance(i, int) for i in ids)


@pytest.mark.asyncio
class TestCoverContentFlag:

    async def test_set_tou_schedule_sends_bool(self):
        c = _make_sr_client(_make_single_season_dispatch_detail())
        await c.set_tou_schedule(
            touMode="CUSTOM",
            touSchedule=[{"startHourTime": "01:00", "endHourTime": "02:00",
                          "waveType": 0, "name": "Grid Charge", "dispatchId": 8}],
        )
        body = c._post.call_args[0][1]
        assert body["coverContentFlag"] is False
        assert '"coverContentFlag": false' in json.dumps(body)
