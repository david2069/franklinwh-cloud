"""Offline: drive cli.async_main with mocked auth + client; report exit code."""
import asyncio, sys, io, contextlib, os, tempfile
from unittest.mock import AsyncMock, MagicMock, patch
from franklinwh_cloud import cli
from franklinwh_cloud.exceptions import FranklinWHTimeoutError, FranklinWHError, DeviceTimeoutException

FAKE = "FAKESERIAL00001234"
os.chdir(tempfile.mkdtemp())

N=[0]
def run(argv, setup):
    N[0]+=1
    if str(N[0]) != sys.argv[1]: return
    sys.stdin = io.StringIO('')
    client = AsyncMock(); client.gateway = FAKE
    setup(client)
    auth = MagicMock(); auth.return_value.get_token = AsyncMock(return_value="tok"); auth.return_value.info = {}
    out, err = io.StringIO(), io.StringIO()
    code = 0
    with patch.object(cli, "PasswordAuth", auth), patch.object(cli, "Client", MagicMock(return_value=client)), \
         patch.object(sys, "argv", ["franklinwh-cli", "-e", "user@example.com", "-p", "x", "-g", FAKE] + argv), \
         contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            asyncio.run(asyncio.wait_for(cli.async_main(), 15))
        except SystemExit as e:
            code = e.code
        except BaseException as e:
            code = 'EXC ' + type(e).__name__
    print(f"\n### {' '.join(argv)}\nEXIT={code}\nSTDERR: {err.getvalue().strip()[:400]}\nSTDOUT(tail): {out.getvalue().strip()[-250:]}")

TO = FranklinWHTimeoutError("https://x.invalid/hes-gateway/terminal/tou/saveTouDispatch", 30)
def tou_timeout(c):
    c.get_tou_dispatch_detail.return_value = {"code": 200, "result": {"strategyList": []}}
    c.set_tou_schedule = AsyncMock(side_effect=TO)
    c.tou_backup_list = MagicMock(return_value=[])
run(["tou", "--set", "SELF"], tou_timeout)

def tou_refused(c):
    c.get_tou_dispatch_detail.return_value = {"code": 200, "result": {"strategyList": []}}
    c.set_tou_schedule = AsyncMock(return_value={"code": 400, "message": "refused"})
    c.tou_backup_list = MagicMock(return_value=[])
run(["tou", "--set", "SELF"], tou_refused)

def raw_timeout(c):
    c.set_mode = AsyncMock(side_effect=TO)
run(["raw", "set_mode", "1"], raw_timeout)
def raw_fail(c):
    c.get_stats = AsyncMock(side_effect=DeviceTimeoutException("gateway did not answer"))
run(["raw", "get_stats"], raw_fail)

def sc_notstored(c):
    c.set_smart_circuit_schedule = AsyncMock(return_value={"verified": False, "mismatches": []})
run(["sc", "--set-schedule", "1", "--window", "12:00-13:00", "--yes"], sc_notstored)
run(["sc", "--set-schedule", "1", "--window", "garbage", "--yes"], sc_notstored)

def sc_fail(c):
    c.get_smart_circuits = AsyncMock(side_effect=FranklinWHError("boom", code=500))
run(["sc"], sc_fail)
run(["sc", "--json"], sc_fail)

def status_to(c):
    c.get_stats = AsyncMock(side_effect=FranklinWHTimeoutError(f"https://x.invalid/hes-gateway/terminal/getDeviceCompositeInfo?gatewayId={FAKE}", 30))
    c.get_mode = AsyncMock(side_effect=FranklinWHTimeoutError(f"https://x.invalid/hes-gateway/terminal/getDeviceCompositeInfo?gatewayId={FAKE}", 30))
    c.get_device_composite_info = AsyncMock(side_effect=FranklinWHTimeoutError(f"https://x.invalid/hes-gateway/terminal/getDeviceCompositeInfo?gatewayId={FAKE}", 30))
run(["status"], status_to)
