"""`franklinwh-cli mode --soc N --for MODE`: change one mode's reserve only.

The app set the Smart Energy Dispatch reserve with
`tou/updateSocV2 …&workMode=7&electricityType=1&soc=13` (1 capture, app
2.26.1, 2026-12-03). The CLI sends the same request through `update_soc()`,
never switches mode, and confirms by reading the mode list back.
"""
from unittest.mock import AsyncMock, patch

import pytest

from franklinwh_cloud import cli
from franklinwh_cloud.cli_commands import mode


def _entry(work_mode, soc, **kw):
    e = {"workMode": work_mode, "name": {7: "Smart Energy Dispatch", 2: "Self-Consumption",
                                         3: "Emergency Backup"}.get(work_mode, "Time-of-Use "),
         "soc": soc, "minSoc": 0.0, "maxSoc": 100.0, "editSocFlag": True,
         "electricityType": None if work_mode == 7 else 1}
    e.update(kw)
    return e


def _client(before, after=None, present=True):
    """get_mode_info returns `before` first, then `after` (the read-back)."""
    c = AsyncMock()
    seq = [[before], [after or before]] if present else [[], []]
    c.get_mode_info = AsyncMock(side_effect=seq)
    c.update_soc = AsyncMock(return_value={"code": 200})
    c.set_mode = AsyncMock()
    return c


async def test_sets_the_mode7_reserve_like_the_app():
    c = _client(_entry(7, 13.0), _entry(7, 15.0))
    with patch("builtins.print"):
        rc = await mode.run(c, soc=15, reserve_for="sed")

    assert rc == 0
    c.update_soc.assert_awaited_once_with(requestedSOC=15, workMode=7, electricityType=1)
    c.set_mode.assert_not_awaited()


async def test_uses_the_entry_electricity_type_when_present():
    c = _client(_entry(2, 5.0), _entry(2, 10.0))
    with patch("builtins.print"):
        await mode.run(c, soc=10, reserve_for="self")
    assert c.update_soc.call_args.kwargs == {"requestedSOC": 10, "workMode": 2,
                                             "electricityType": 1}


async def test_read_back_mismatch_is_not_reported_as_success(capsys):
    c = _client(_entry(7, 13.0), _entry(7, 13.0))
    rc = await mode.run(c, soc=15, reserve_for="sed")

    assert rc == 1
    assert "read-back shows 13.0%" in capsys.readouterr().out


async def test_not_enrolled_sends_nothing(capsys):
    c = _client(None, present=False)
    rc = await mode.run(c, soc=15, reserve_for="sed")

    assert rc == 1
    c.update_soc.assert_not_awaited()
    out = capsys.readouterr()
    assert "invitation" in out.out + out.err


async def test_non_editable_reserve_sends_nothing():
    c = _client(_entry(3, 100.0, editSocFlag=False))
    with patch("builtins.print"):
        rc = await mode.run(c, soc=50, reserve_for="backup")
    assert rc == 1
    c.update_soc.assert_not_awaited()


@pytest.mark.parametrize("soc", [-1, 101])
async def test_out_of_range_sends_nothing(soc):
    c = _client(_entry(7, 13.0))
    with patch("builtins.print"):
        rc = await mode.run(c, soc=soc, reserve_for="sed")
    assert rc == 1
    c.update_soc.assert_not_awaited()


async def test_entry_min_max_are_respected():
    c = _client(_entry(7, 13.0, minSoc=10.0, maxSoc=90.0))
    with patch("builtins.print"):
        rc = await mode.run(c, soc=5, reserve_for="sed")
    assert rc == 1
    c.update_soc.assert_not_awaited()


async def test_unknown_mode_sends_nothing():
    c = _client(_entry(7, 13.0))
    with patch("builtins.print"):
        rc = await mode.run(c, soc=15, reserve_for="turbo")
    assert rc == 1
    c.get_mode_info.assert_not_awaited()
    c.update_soc.assert_not_awaited()


async def test_soc_alone_is_refused_not_silently_ignored(capsys):
    c = _client(_entry(7, 13.0))
    rc = await mode.run(c, soc=15)
    assert rc == 1
    c.update_soc.assert_not_awaited()
    c.set_mode.assert_not_awaited()
    assert "--for" in capsys.readouterr().out


async def test_for_with_set_is_refused():
    c = _client(_entry(7, 13.0))
    with patch("builtins.print"):
        rc = await mode.run(c, set_mode="sed", soc=15, reserve_for="sed")
    assert rc == 1
    c.update_soc.assert_not_awaited()
    c.set_mode.assert_not_awaited()


async def test_for_without_soc_is_refused():
    c = _client(_entry(7, 13.0))
    with patch("builtins.print"):
        rc = await mode.run(c, reserve_for="sed")
    assert rc == 1
    c.update_soc.assert_not_awaited()


async def test_set_with_soc_still_switches():
    """The existing --set --soc path is unchanged."""
    c = _client(_entry(7, 13.0))
    c.set_mode = AsyncMock(return_value=True)
    with patch("builtins.print"):
        await mode.run(c, set_mode="sed", soc=15)
    assert c.set_mode.call_args.kwargs["requestedSOC"] == 15
    c.update_soc.assert_not_awaited()


def test_parser_accepts_for():
    args = cli.build_parser().parse_args(["mode", "--soc", "15", "--for", "sed"])
    assert args.reserve_for == "sed" and args.soc == 15


def test_reserve_only_counts_as_a_write_for_timeouts():
    args = cli.build_parser().parse_args(["mode", "--soc", "15", "--for", "sed"])
    assert "mode --json" in cli._write_readback(args)
