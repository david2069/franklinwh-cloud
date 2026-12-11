"""Merged smart circuits 1 + 2 are switched together (DEF-SC-MERGED-NO-GUARD).

When ``SwMerge`` is 1, circuits 1 and 2 form one 240 V load. A change to
either used to leave the other as it was, so the pair could be half on. Now
the change is written to both (owner decision 2026-12-11; aanon4/franklinwh
and npds188/homeassistant-franklinwh-local do the same). No merged system is
in the captures, so the merged layout below is ASSUMED.
Offline: the read and the send are mocked (AP-13).
"""
import json
import logging

import pytest

from franklinwh_cloud.mixins.devices import DevicesMixin


def _block(merge):
    b = {"SwMerge": merge, "opt": 0, "modeChoose": 1, "result": 0}
    for i in (1, 2, 3):
        b.update({f"Sw{i}MsgType": 0, f"Sw{i}Mode": 0, f"Sw{i}ProLoad": 1,
                  f"Sw{i}AtuoEn": 0, f"Sw{i}SocLowSet": 0, f"Sw{i}Name": f"c{i}"})
    return b


class _Client(DevicesMixin):
    gateway = "GW"
    url_base = "https://example.invalid/"

    def __init__(self, merge):
        self.block = _block(merge)
        self.sent = None

    async def get_smart_circuits_info(self):
        return dict(self.block)

    def _build_payload(self, cmd, payload):
        return payload

    async def _mqtt_send(self, payload):
        self.sent = payload
        return {"result": {"dataArea": json.dumps({"result": 0})}}


@pytest.mark.asyncio
class TestMerged:

    @pytest.mark.parametrize("circuit, twin", [(1, 2), (2, 1)])
    async def test_switch_on_sets_both(self, circuit, twin, caplog):
        c = _Client(merge=1)
        with caplog.at_level(logging.INFO, logger="franklinwh_cloud"):
            await c.set_smart_circuit_state(circuit, True)
        for i in (circuit, twin):
            assert c.sent[f"Sw{i}MsgType"] == 1
            assert c.sent[f"Sw{i}Mode"] == 1
            assert c.sent[f"Sw{i}ProLoad"] == 0
        assert c.sent["Sw3MsgType"] == 0 and c.sent["Sw3Mode"] == 0
        assert "merged" in caplog.text

    async def test_switch_off_sets_both(self):
        c = _Client(merge=1)
        c.block.update({"Sw1Mode": 1, "Sw1ProLoad": 0, "Sw2Mode": 1, "Sw2ProLoad": 0})
        await c.set_smart_switch_state(1, "OFF")
        assert (c.sent["Sw1Mode"], c.sent["Sw2Mode"]) == (0, 0)
        assert (c.sent["Sw1ProLoad"], c.sent["Sw2ProLoad"]) == (1, 1)

    async def test_config_change_mirrored_with_its_msgtype(self):
        c = _Client(merge=1)
        await c.set_smart_circuit_soc_cutoff(2, True, 40)
        for i in (1, 2):
            assert c.sent[f"Sw{i}MsgType"] == 2
            assert c.sent[f"Sw{i}AtuoEn"] == 1
            assert c.sent[f"Sw{i}SocLowSet"] == 40
        assert c.sent["Sw1Name"] == "c1" and c.sent["Sw2Name"] == "c2"   # untouched

    async def test_circuit_3_not_mirrored(self):
        c = _Client(merge=1)
        await c.set_smart_circuit_state(3, True)
        assert c.sent["Sw3Mode"] == 1
        assert c.sent["Sw1Mode"] == 0 and c.sent["Sw2Mode"] == 0
        assert c.sent["Sw1MsgType"] == 0 and c.sent["Sw2MsgType"] == 0


@pytest.mark.asyncio
class TestNotMerged:

    @pytest.mark.parametrize("merge", [0, None])
    async def test_only_the_named_circuit_changes(self, merge, caplog):
        c = _Client(merge=merge)
        if merge is None:
            del c.block["SwMerge"]
        with caplog.at_level(logging.INFO, logger="franklinwh_cloud"):
            await c.set_smart_circuit_state(1, True)
        assert c.sent["Sw1Mode"] == 1 and c.sent["Sw1MsgType"] == 1
        assert c.sent["Sw2Mode"] == 0 and c.sent["Sw2MsgType"] == 0
        assert "merged" not in caplog.text
