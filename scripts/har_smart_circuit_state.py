#!/usr/bin/env python3
"""Offline: how smart-circuit state appears in the HAR captures. Counts only.

Reads every ``*.har`` in the folder given (default ``hars/``) and reports:

1. cmdTypes seen in ``sendMqtt`` (is 387/389 ever used by the app here?)
2. app *writes* to 311: (circuit, MsgType, Mode, ProLoad) and SwMerge values
3. gateway *read replies* from 311: (SwNMode, SwNProLoad) per circuit
4. 311 read vs 203 ``pro_load`` within ``--window`` seconds in the same HAR

Prints field names, enum-like integers and counts; never names, times,
serials or other text. Pair with ``scripts/probe_mqtt_cmdtypes.py`` (live).

    python scripts/har_smart_circuit_state.py hars
"""
from __future__ import annotations

import argparse
import collections
import glob
import json
import os
from datetime import datetime


def _ts(entry) -> float:
    return datetime.fromisoformat(entry["startedDateTime"].replace("Z", "+00:00")).timestamp()


def _mqtt(entry):
    """(cmdType str, request dataArea, reply dataArea or None) for a sendMqtt entry."""
    req = entry.get("request", {})
    if "sendMqtt" not in req.get("url", ""):
        return None
    try:
        body = json.loads((req.get("postData") or {}).get("text") or "")
    except ValueError:
        return None
    reply = None
    try:
        resp = json.loads((entry.get("response", {}).get("content") or {}).get("text") or "")
        reply = resp["result"]["dataArea"]
        reply = json.loads(reply) if isinstance(reply, str) else reply
    except (ValueError, KeyError, TypeError):
        pass
    area = body.get("dataArea")
    if isinstance(area, str):
        try:
            area = json.loads(area)
        except ValueError:
            area = None
    return str(body.get("cmdType")), area if isinstance(area, dict) else {}, reply


def analyse(folder: str, window: float = 30.0) -> dict:
    cmd_types = collections.Counter()
    writes = collections.Counter()
    merge_in_writes = collections.Counter()
    reads = collections.Counter()
    pairs = collections.Counter()
    files = 0
    for path in sorted(glob.glob(os.path.join(folder, "*.har"))):
        try:
            har = json.load(open(path, encoding="utf-8", errors="replace"))
        except (OSError, ValueError):
            continue
        files += 1
        s311, s203 = [], []
        for e in har.get("log", {}).get("entries", []):
            m = _mqtt(e)
            if not m:
                continue
            ct, area, reply = m
            cmd_types[ct] += 1
            if ct == "311" and any(k.startswith("Sw") for k in area):
                merge_in_writes[area.get("SwMerge")] += 1
                for i in (1, 2, 3):
                    if area.get(f"Sw{i}MsgType"):
                        writes[(i, area.get(f"Sw{i}MsgType"), area.get(f"Sw{i}Mode"),
                                area.get(f"Sw{i}ProLoad"))] += 1
            elif ct == "311" and isinstance(reply, dict) and "Sw1Mode" in reply:
                for i in (1, 2, 3):
                    reads[(i, reply.get(f"Sw{i}Mode"), reply.get(f"Sw{i}ProLoad"))] += 1
                s311.append((_ts(e), tuple(reply.get(f"Sw{i}Mode") for i in (1, 2, 3))))
            elif ct == "203" and isinstance(reply, dict) and "pro_load" in reply:
                s203.append((_ts(e), tuple(reply["pro_load"])))
        for t, modes in s311:
            near = [p for t2, p in s203 if abs(t2 - t) <= window]
            if near:
                pairs[(modes, near[-1])] += 1
    return {"files": files, "cmd_types": cmd_types, "writes": writes,
            "merge_in_writes": merge_in_writes, "reads": reads, "pairs": pairs}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("folder", nargs="?", default="hars")
    p.add_argument("--window", type=float, default=30.0, help="seconds for the 311/203 pairing")
    a = p.parse_args(argv)
    r = analyse(a.folder, a.window)
    print(f"HAR files read: {r['files']}")
    print("\n1. sendMqtt cmdTypes:", ", ".join(f"{k}×{v}" for k, v in sorted(r["cmd_types"].items())))
    print("   387/389 present:", any(k in r["cmd_types"] for k in ("387", "389")))
    print("\n2. app writes to 311 (circuit, MsgType, Mode, ProLoad): count")
    for k, v in sorted(r["writes"].items(), key=str):
        print(f"   {k}: {v}")
    print("   SwMerge in writes:", dict(r["merge_in_writes"]))
    print("\n3. gateway 311 read replies (circuit, Mode, ProLoad): count")
    for k, v in sorted(r["reads"].items(), key=str):
        print(f"   {k}: {v}")
    print(f"\n4. 311 Mode (1,2,3) vs 203 pro_load within {a.window:.0f} s: count")
    for (modes, pl), v in r["pairs"].most_common():
        print(f"   311 {modes}  203 {pl}: {v}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
