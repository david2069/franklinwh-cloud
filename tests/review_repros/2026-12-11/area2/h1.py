import pathlib as _pl; REPO = _pl.Path(__file__).resolve().parents[4]
import json, glob, collections
n=0; strnull=0; types=collections.Counter(); files=0
for f in glob.glob(str(REPO / "hars" / "*.har")):
    try: h=json.load(open(f, encoding="utf-8", errors="replace"))
    except Exception: continue
    hit=False
    for e in h.get("log",{}).get("entries",[]):
        r=e.get("request",{})
        if "saveTouDispatch" in r.get("url","") and "UseTemplate" not in r.get("url",""):
            t=(r.get("postData") or {}).get("text") or ""
            try: b=json.loads(t)
            except Exception: continue
            n+=1; hit=True
            if '"null"' in t: strnull+=1
            tp=b.get("template") or {}
            for k in ("id","sdcpCompanyFlag","env","templateId"):
                types[(k, type(tp.get(k)).__name__ if k in tp else "absent")]+=1
            for s in b.get("strategyList") or []:
                types[("season.id", type(s.get("id")).__name__ if "id" in s else "absent")]+=1
    files+=hit
print("saves", n, "files", files, "bodies containing string \"null\":", strnull)
for k,v in sorted(types.items()): print(k, v)
