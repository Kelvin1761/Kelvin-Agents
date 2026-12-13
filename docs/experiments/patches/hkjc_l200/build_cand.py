"""EXP-20261214-02：由 baseline.jsonl 砌 L200S／L200C candidate（Δraw 加喺 raw 最後，picks 按新 raw 重排）。"""
import gzip, json, sys
from collections import defaultdict
import numpy as np
SEC = '/Volumes/Kelvin Hardisk 1/WongChoi-Archive/hkjc-history/parsed/sectionals.jsonl.gz'
BL, OUT, ARM = sys.argv[1], sys.argv[2], sys.argv[3]
K = {'S': 0.376, 'C': 2.184}[ARM]
runs = defaultdict(list)    # horse_id -> [(date, S|None, c|None)]  每仗都記（冇效 = None）
idmap = {}
with gzip.open(SEC, 'rt') as f:
    for l in f:
        r = json.loads(l)
        if r['date'] > '2024-07-31': continue
        ds, ids = {}, []
        for h in r['horses']:
            hid = h.get('horse_id')
            if not hid: continue
            ids.append(hid)
            try: idmap[(r['date'], int(r['race_no']), int(h['horse_no']))] = hid
            except Exception: pass
            secs = h.get('sections') or []
            s = (secs[-1].get('sub200') or []) if secs else []
            if len(s) == 2 and secs[-1].get('time') and abs(s[0]+s[1]-secs[-1]['time']) <= 0.02: ds[hid] = s[0]-s[1]
        med = float(np.median(list(ds.values()))) if len(ds) >= 6 else None
        for hid in ids:
            d = ds.get(hid) if med is not None else None
            runs[hid].append((r['date'], None if d is None else (1.0 if d > med else 0.0), None if d is None else max(-1.0, min(1.0, d-med))))
for v in runs.values(): v.sort(key=lambda t: t[0])
changed = cov = tot = 0
with open(BL) as fi, open(OUT, 'w') as fo:
    for l in fi:
        r = json.loads(l); xs = {}
        for h in r['horses']:
            tot += 1
            hid = idmap.get((r['date'], r['race'], h['n']))
            prev = [t for t in runs.get(hid, []) if t[0] < r['date']] if hid else []
            if prev:
                v = prev[-1][1] if ARM == 'S' else prev[-1][2]
                if v is not None: xs[h['n']] = v
        cov += len(xs)
        if xs:
            m = sum(xs.values())/len(xs)
            for h in r['horses']:
                if h['n'] in xs:
                    h['raw'] = round(h['raw'] + max(-2.0, min(2.0, K*(xs[h['n']]-m))), 6)
        new = [h['n'] for h in sorted(r['horses'], key=lambda h: (-h['raw'], h['n']))][:len(r['picks'])]
        changed += new != r['picks']; r['picks'] = new; r['arm'] = 'L200' + ARM
        fo.write(json.dumps(r, ensure_ascii=False) + '\n')
print(ARM, 'runners', tot, 'with value', cov, 'races picks changed', changed)
