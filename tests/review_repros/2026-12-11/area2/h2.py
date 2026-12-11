import pathlib as _pl; REPO = _pl.Path(__file__).resolve().parents[4]
import json, glob, collections
c=collections.Counter()
def walk(o, path):
    if isinstance(o, dict):
        for k,v in o.items(): walk(v, path+"."+k)
    elif isinstance(o, list):
        for v in o: walk(v, path+"[]")
    elif o == "null": c[path]+=1
for f in glob.glob(str(REPO / "hars" / "*.har")):
    try: h=json.load(open(f, encoding="utf-8", errors="replace"))
    except Exception: continue
    for e in h.get("log",{}).get("entries",[]):
        r=e.get("request",{})
        if "saveTouDispatch" in r.get("url","") and "UseTemplate" not in r.get("url",""):
            try: walk(json.loads((r.get("postData") or {}).get("text") or ""), "")
            except Exception: pass
print(c)
