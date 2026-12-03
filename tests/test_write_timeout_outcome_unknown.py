"""DEF-CLI-WRITE-TIMEOUT-SAYS-RETRY: a timed-out write is "outcome unknown".

OBSERVED 2026-12-04 (1 sample): `network set-wifi --use-stored` timed out at
30 s on its write, and the aGate was on WiFi 4 minutes later. The CLI had
said "try again". See docs/troubleshooting/2026-12-03_sendmqtt_504.md and
docs/CLI_WRITE_TIMEOUT_PLAN.md.
"""
import argparse
from unittest.mock import AsyncMock, patch

import pytest

from franklinwh_cloud import cli
from franklinwh_cloud.exceptions import FranklinWHTimeoutError
from tests.test_network_write import ON_4G, ON_WIFI, _SwitchClient, nosleep  # noqa: F401

URL = "https://energy.franklinwh.com/hes-gateway/terminal/sendMqtt"


class _TimeoutOnWrite(_SwitchClient):
    async def set_wifi_credentials(self, ssid, password, *, confirm=False):
        self.writes.append({"ssid": ssid, "confirm": confirm})
        raise FranklinWHTimeoutError(URL, 30)


class _TimeoutOnFirstPoll(_SwitchClient):
    """A verify poll that gets no answer, then the aGate shows up on WiFi."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self._raised = False

    async def get_network_info(self):
        if not self._raised:
            self._raised = True
            raise FranklinWHTimeoutError(URL, 30)
        return await super().get_network_info()


# ── Library: switch_to_wifi() ────────────────────────────────────────

async def test_write_timeout_falls_through_to_verify(nosleep):
    c = _TimeoutOnWrite(net_sequence=[ON_4G, ON_WIFI, ON_WIFI])
    r = await c.switch_to_wifi("home-net", "pw", confirm=True,
                               timeout_s=60, poll_interval_s=5)

    assert r["write_ack"]["state"] == "unknown"
    assert "may have been applied" in r["write_ack"]["reason"]
    assert r["verification"]["state"] == "connected"


async def test_write_timeout_is_never_retried(nosleep):
    c = _TimeoutOnWrite(net_sequence=[ON_4G] * 20)
    r = await c.switch_to_wifi("home-net", "pw", confirm=True,
                               timeout_s=30, poll_interval_s=5)

    assert len(c.writes) == 1
    assert r["verification"]["state"] == "timeout"


async def test_write_timeout_without_verify_returns_skipped(nosleep):
    c = _TimeoutOnWrite()
    r = await c.switch_to_wifi("home-net", "pw", confirm=True, verify=False)

    assert r["write_ack"]["state"] == "unknown"
    assert r["verification"]["state"] == "skipped"
    assert len(c.writes) == 1


async def test_verify_counts_a_timed_out_poll_as_unreachable(nosleep):
    c = _TimeoutOnFirstPoll(net_sequence=[ON_WIFI, ON_WIFI])
    r = await c.switch_to_wifi("home-net", "pw", confirm=True,
                               timeout_s=60, poll_interval_s=5)

    assert r["verification"]["state"] == "connected"
    assert r["verification"]["unreachable_polls"] >= 1


# ── CLI: which invocations count as writes ───────────────────────────

def _ns(command, **kw):
    return argparse.Namespace(command=command, **kw)


@pytest.mark.parametrize("args, expect", [
    (_ns("mode", set_mode="sed"), "mode --json"),
    (_ns("tou", set_mode="SELF", schedule_file=None, multi_season_file=None,
         tou_restore=False, rates_file=None), "franklinwh-cli tou"),
    (_ns("tou", set_mode=None, schedule_file="s.json", multi_season_file=None,
         tou_restore=False, rates_file=None), "franklinwh-cli tou"),
    (_ns("sc", on=1, off=None, set_schedule=None, cutoff=None,
         disable_cutoff=None, load_limit=None), "franklinwh-cli sc"),
    (_ns("gen", schedule=["11:00-23:59"]), "franklinwh-cli gen"),
    (_ns("network", network_action="set-wifi"), "franklinwh-cli network"),
    (_ns("fetch", http_method="POST"), "matching read"),
    (_ns("raw", method="set_mode"), "matching read"),
    (_ns("something-new"), "matching read"),   # unclassified: assume write
])
def test_write_invocations_get_a_readback(args, expect):
    assert expect in cli._write_readback(args)


@pytest.mark.parametrize("args", [
    _ns("status"), _ns("schema"), _ns("energy"), _ns("support"),
    _ns("mode", set_mode=None),
    _ns("tou", set_mode=None, schedule_file=None, multi_season_file=None,
        tou_restore=False, rates_file=None),
    _ns("sc", on=None, off=None, set_schedule=None, cutoff=None,
        disable_cutoff=None, load_limit=None),
    _ns("gen", schedule=None),
    _ns("network", network_action="status"),
    _ns("network", network_action="scan"),
    _ns("fetch", http_method="get"),
])
def test_read_invocations_get_none(args):
    assert cli._write_readback(args) is None


# ── CLI: the message and exit code ───────────────────────────────────

async def _run_cli(argv, capsys):
    """Run async_main with every command's run() raising a timeout."""
    # Offline only (AP-13): auth and the client are both mocked, so no login
    # or API request can leave the machine.
    auth = AsyncMock()
    auth.get_token = AsyncMock(return_value="token")
    with patch.object(cli, "load_credentials", return_value=("u", "p", "g")), \
         patch.object(cli, "PasswordAuth", return_value=auth), \
         patch.object(cli, "Client", return_value=AsyncMock()), \
         patch("franklinwh_cloud.cli_commands.mode.run",
               AsyncMock(side_effect=FranklinWHTimeoutError(URL, 30))), \
         patch("franklinwh_cloud.cli_commands.status.run",
               AsyncMock(side_effect=FranklinWHTimeoutError(URL, 30))), \
         patch("sys.argv", ["franklinwh-cli", *argv]):
        with pytest.raises(SystemExit) as e:
            await cli.async_main()
    return e.value.code, capsys.readouterr()


async def test_cli_write_timeout_says_check_first_and_exits_5(capsys):
    code, out = await _run_cli(["mode", "--set", "sed"], capsys)
    text = out.out + out.err

    assert code == cli.EXIT_OUTCOME_UNKNOWN == 5
    assert "may already have been applied" in text
    assert "mode --json" in text
    assert "try again" not in text


async def test_cli_read_timeout_keeps_try_again_and_exits_1(capsys):
    code, out = await _run_cli(["status"], capsys)
    text = out.out + out.err

    assert code == 1
    assert "try again" in text
