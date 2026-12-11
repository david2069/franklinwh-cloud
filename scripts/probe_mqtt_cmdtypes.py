#!/usr/bin/env python3
"""Probe which sendMqtt read commands this gateway answers. Owner-run, live.

Built to test the cmdType 387/389 smart-circuit commands used by
jkt628/franklinwh-python (probably from captures of different hardware)
against this gateway. 311 and 353 are the commands this library already uses;
they're the controls: if they answer and 387 doesn't, the gateway was online
and 387 is what failed. 203 (status) is read in the same run because its
``pro_load`` and 311's ``SwNMode`` disagree in the HARs (8 pairs within 30 s,
all 311 on / 203 off); one run gives every state source at the same moment.

Safety:
* **Reads only.** Each command's dataArea is fixed in ``PROBES``, never
  taken from the command line: the read form the app sends (311 and 353
  ``{"opt": 0}``, 291 and 1,245 captures; 203 ``{"opt": 1, "refreshData": 1}``,
  935 captures, where ``opt`` 1 is still a read) or, for 387/389, the form the
  fork sends (``{"opt": 0}``). cmdTypes outside ``PROBES`` are refused. Each
  command is sent once (read retry off), with a gap between.
* ASSUMED: an aGate ignores, or answers with an error, a read command it
  doesn't support. Expect a code 102 (no reply) taking about 30 s for those.

Output (JSON) never contains text values:
* default: the sendMqtt ``code``, timings, and each reply's *shape* (keys and
  type names, as the canary dump writes).
* ``--numbers``: also number/bool/null values, for mapping 311 fields against
  387 fields. Strings are still masked, and so are values under ID-like keys
  (``…id``, ``…sn``, serial, account, order …). Keys with 6+ digits are
  masked as ``<id>``.

Usage (from the sandbox holding franklinwh.ini):
    python ~/dev/franklinwh-cloud/scripts/probe_mqtt_cmdtypes.py --numbers --out probe.json
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time

PROBES = {
    203: ("status incl. pro_load (used by this library; control)", {"opt": 1, "refreshData": 1}),
    311: ("smart circuits config (used by this library; control)", {"opt": 0}),
    353: ("accessory loads / smart circuit power (used by this library; control)", {"opt": 0}),
    387: ("smart circuits config (jkt628 fork; untested here)", {"opt": 0}),
    389: ("smart circuits status (jkt628 fork; untested here)", {"opt": 0}),
}
DEFAULT_ORDER = (311, 203, 387, 353, 389)

_MASK_KEY_PARTS = ("serial", "imei", "iccid", "mac", "phone", "user", "account",
                   "email", "order", "equip", "lat", "lon", "addr", "token")


def _id_like(key: str) -> bool:
    k = key.lower()
    return k.endswith("id") or k.endswith("sn") or any(p in k for p in _MASK_KEY_PARTS)


def _mask_key(key) -> str:
    key = str(key)
    return "<id>" if sum(c.isdigit() for c in key) >= 6 else key


def render(value, numbers: bool, key: str = "", _depth: int = 0):
    """Shape of ``value``; with ``numbers``, keep safe numeric/bool/null leaves."""
    if _depth > 12:
        return "..."
    if isinstance(value, dict):
        return {_mask_key(k): render(v, numbers, str(k), _depth + 1) for k, v in value.items()}
    if isinstance(value, list):
        if not numbers:
            return {"list_len": len(value),
                    "item": render(value[0], numbers, key, _depth + 1) if value else None}
        return [render(v, numbers, key, _depth + 1) for v in value[:24]] + (
            [f"... {len(value) - 24} more"] if len(value) > 24 else [])
    if isinstance(value, str):
        return f"<str len {len(value)}>"
    if numbers and (value is None or isinstance(value, (bool, int, float))):
        return "<masked>" if (_id_like(key) and value is not None) else value
    return type(value).__name__


def _clean_message(msg, gateway: str) -> str | None:
    if msg is None:
        return None
    s = str(msg)
    if gateway:
        s = s.replace(gateway, "<gateway>")
    return s[:120]


def _progress(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


async def probe(client, cmds, *, numbers=False, gap=3.0, sleep=asyncio.sleep,
                progress=_progress):
    """Send the read form of each cmdType once; return one record per command."""
    from franklinwh_cloud.exceptions import FranklinWHError

    for cmd in cmds:
        if cmd not in PROBES:
            raise ValueError(f"cmdType {cmd} is not in the read-only probe list")
    client.mqtt_read_retries = 0
    gateway = getattr(client, "gateway", "") or ""
    out = []
    for n, cmd in enumerate(cmds):
        if n:
            await sleep(gap)
        label, read = PROBES[cmd]
        progress(f"  {cmd} ({label}) ... ")
        rec = {"cmdType": cmd, "label": label, "sent": dict(read)}
        t0 = time.monotonic()
        try:
            res = await client._mqtt_send(client._build_payload(cmd, dict(read)), read_only=True)
        except Exception as e:  # noqa: BLE001 — record every failure, keep probing
            rec.update(outcome="error", error_type=type(e).__name__,
                       code=getattr(e, "code", None) if isinstance(e, FranklinWHError) else None,
                       message=_clean_message(getattr(e, "message", None) or str(e), gateway))
        else:
            rec.update(outcome="answered", code=res.get("code"),
                       message=_clean_message(res.get("message"), gateway))
            result = res.get("result")
            if isinstance(result, dict):
                rec["result_keys"] = sorted(_mask_key(k) for k in result if k != "dataArea")
                area = result.get("dataArea")
                try:
                    area = json.loads(area) if isinstance(area, str) else area
                except ValueError:
                    rec["dataArea"] = f"<unparsed str len {len(area)}>"
                else:
                    rec["dataArea"] = render(area, numbers)
            else:
                rec["result"] = render(result, False)
        rec["elapsed_s"] = round(time.monotonic() - t0, 1)
        progress(f"      {rec['outcome']} (code {rec.get('code')}"
                 f"{', ' + rec['error_type'] if rec.get('error_type') else ''}, {rec['elapsed_s']} s)")
        out.append(rec)
    return out


def _parser():
    p = argparse.ArgumentParser(description="Read-only probe of sendMqtt cmdTypes (owner-run, live).")
    p.add_argument("--cmd", type=int, action="append", choices=sorted(PROBES),
                   help="cmdType to probe (repeatable). Default: 311 203 387 353 389")
    p.add_argument("--numbers", action="store_true",
                   help="include number/bool values (text and ID-like keys stay masked)")
    p.add_argument("--gap", type=float, default=3.0, help="seconds between commands (default 3)")
    p.add_argument("--config", "-c", default=None, help="path to franklinwh.ini")
    p.add_argument("--out", default=None, help="write JSON here instead of stdout")
    return p


async def _amain(args) -> int:
    from franklinwh_cloud.auth import PasswordAuth
    from franklinwh_cloud.cli import load_credentials
    from franklinwh_cloud.client import Client

    email, password, gateway = load_credentials(config_path=args.config)
    if not (email and password and gateway):
        print("Need email, password and gateway serial (franklinwh.ini or --config).", file=sys.stderr)
        return 1
    client = Client(PasswordAuth(email, password), gateway)
    cmds = tuple(args.cmd) if args.cmd else DEFAULT_ORDER
    _progress(f"Probing {len(cmds)} read command(s), one at a time. An unsupported one "
              f"takes ~30 s to time out.")
    records = await probe(client, cmds, numbers=args.numbers, gap=args.gap)
    from franklinwh_cloud import __version__
    doc = {"tool": "probe_mqtt_cmdtypes", "library": __version__,
           "when": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "numbers": args.numbers,
           "results": records}
    text = json.dumps(doc, indent=2)
    if args.out:
        with open(args.out, "w") as f:
            f.write(text + "\n")
        print(f"wrote {args.out}")
    else:
        print(text)
    return 0


def main(argv=None) -> int:
    return asyncio.run(_amain(_parser().parse_args(argv)))


if __name__ == "__main__":
    sys.exit(main())
