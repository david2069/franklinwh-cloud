"""get_tou_health() names the active mode, including modes beyond 1-3."""

import pytest

from franklinwh_cloud.mixins.tou import TouMixin


class _Client(TouMixin):
    def __init__(self, work_mode, name):
        self._entry = {"id": 1088, "workMode": work_mode, "name": name}

    async def get_gateway_tou_list(self):
        return {"result": {"currendId": 1088, "list": [self._entry]}}

    async def get_tou_info(self, option):
        return {}


async def _active_mode(work_mode, name):
    health = await _Client(work_mode, name).get_tou_health(live_stats={})
    return health["active_mode"]


async def test_smart_energy_dispatch_uses_its_mode_list_name():
    assert await _active_mode(7, "Smart Energy Dispatch") == "Smart Energy Dispatch"


@pytest.mark.parametrize("work_mode, name, label", [
    (1, "Time of Use", "Time-of-Use"),
    (2, "Self Consumption", "Self-Consumption"),
    (3, "Emergency Backup", "Emergency Backup"),
])
async def test_modes_1_to_3_keep_their_labels(work_mode, name, label):
    assert await _active_mode(work_mode, name) == label


async def test_unnamed_unknown_mode_falls_back_to_number():
    assert await _active_mode(9, None) == "Mode 9"
