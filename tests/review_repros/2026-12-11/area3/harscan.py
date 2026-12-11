import pathlib as _pl; REPO = _pl.Path(__file__).resolve().parents[4]
import json, glob, collections, sys
c = collections.Counter(); nullshape = collections.Counter(); ds = collections.Counter(); wm=collections.Counter()
types = collections.Counter()
for f in glob.glob(str(REPO / "hars" / "*.har")):
    try: har = json.load(open(f, errors='replace'))
    except Exception as e: c['unreadable_har'] += 1; continue
    for e in har.get('log', {}).get('entries', []):
        if 'getDeviceCompositeInfo' not in e['request']['url']: continue
        txt = (e['response'].get('content') or {}).get('text')
        if not txt: c['no_body'] += 1; continue
        try: b = json.loads(txt)
        except Exception: c['non_json'] += 1; continue
        if not isinstance(b, dict): c['non_dict'] += 1; continue
        r = b.get('result')
        if not r: c[f'result_falsy code={b.get("code")}'] += 1; continue
        rd = r.get('runtimeData', 'MISSING')
        if rd is None or rd == 'MISSING' or rd == {}:
            c[f'runtimeData={rd!r} code={b.get("code")}'] += 1
            nullshape[tuple(sorted(k for k,v in r.items() if v is not None))] += 1
            ds[r.get('deviceStatus')] += 1; wm[r.get('currentWorkMode')] += 1
        else:
            c['runtimeData_ok'] += 1
            for k in ('soc','p_sun','main_sw','pro_load','run_status','mode'):
                types[(k, type(rd.get(k, 'MISSING')).__name__ if rd.get(k,'MISSING')!='MISSING' else 'MISSING')] += 1
            types[('currentWorkMode', type(r.get('currentWorkMode','MISSING')).__name__)] += 1
            types[('solarHaveVo', type(r.get('solarHaveVo','MISSING')).__name__)] += 1
print(c); print('non-null keys when runtimeData null:', nullshape); print('deviceStatus:', ds, 'workMode:', wm); print(sorted(types.items()))
