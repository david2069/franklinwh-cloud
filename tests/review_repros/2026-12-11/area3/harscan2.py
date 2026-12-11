import pathlib as _pl; REPO = _pl.Path(__file__).resolve().parents[4]
import json, glob, collections
v = collections.Counter(); keysB = collections.Counter(); nonnullB = collections.Counter(); runs=[]
for f in sorted(glob.glob(str(REPO / "hars" / "*.har"))):
    try: har = json.load(open(f, errors='replace'))
    except Exception: continue
    seq=[]
    for e in har.get('log', {}).get('entries', []):
        if 'getDeviceCompositeInfo' not in e['request']['url']: continue
        txt = (e['response'].get('content') or {}).get('text')
        try: b = json.loads(txt)
        except Exception: continue
        r = b.get('result') if isinstance(b, dict) else None
        if not r: seq.append('x'); continue
        rd = r.get('runtimeData')
        if rd is None:
            v[(type(r.get('valid')).__name__, r.get('valid'), r.get('deviceStatus'), 'solarHaveVo' in r, r.get('solarHaveVo') is None)] += 1; seq.append('N')
        elif rd.get('soc') is None:
            nonnullB[tuple(sorted(k for k,x in rd.items() if x is not None))[:12]] += 1
            keysB[(r.get('currentWorkMode'), r.get('deviceStatus'), r.get('valid'))] += 1; seq.append('n')
        else:
            v[('ok-valid', r.get('valid'), r.get('deviceStatus'))] += 1; seq.append('.')
    s=''.join(seq)
    if 'N' in s or 'n' in s:
        import re
        runs.append((len(s), [(m.start(), len(m.group())) for m in re.finditer(r'[Nn]+', s)][:8]))
print(v); print(keysB); print(nonnullB); print(runs)
