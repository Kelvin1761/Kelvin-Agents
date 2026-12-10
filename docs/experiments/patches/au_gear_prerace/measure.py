#!/usr/bin/env python3
"""Compare pre-race frozen gear changes with current racecard; descriptive only."""
import collections, importlib.util, json, random, re, sys
from pathlib import Path
W = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(W), str(W / '.agents/skills/shared_racing/scripts'), str(W / '.agents/skills/shared_racing/race_reflector/scripts')]
from corpus_paths import meeting_dirs
from wongchoi_paths import AU_RACING
import unified_reflector_core as core
spec = importlib.util.spec_from_file_location('labels', W / 'docs/experiments/patches/au_labels/measure.py')
labels = importlib.util.module_from_spec(spec); spec.loader.exec_module(labels)

def first_on(s):
    # Individual changes can coexist; remove only the Gelded/OFF item.
    return any(re.search(r'\bFIRST TIME\b', x, re.I) and not re.search(r'\b(?:OFF|GELDED|閹割)\b', x, re.I) for x in re.split(r'[;；,，\n]+', s or ''))

def main(base, out):
    races = [r for r in json.loads(Path(base).read_text())['races'] if '2026-08-05' <= r['date'] <= '2026-11-12' and sum(x['pos'] <= 3 for x in r['rows']) >= 3 and any(x['pos'] == 1 for x in r['rows'])]
    meetings = {m.name: m for m in meeting_dirs(Path(AU_RACING))}
    fc, sc, lc, rows, skipped = {}, {}, {}, [], collections.Counter()
    for r in races:
        m = meetings.get(r['meeting'])
        if not m: skipped['meeting_missing'] += 1; continue
        key = r['meeting']
        if key not in fc: fc[key] = labels.facts(str(m))
        if key not in sc:
            try:
                s, created, cutoff = core.select_prerace_snapshot(m, 'au')
                sc[key] = s if s is not None and created is not None and cutoff is not None and created < cutoff else None
            except Exception as e:
                sc[key] = None; skipped['snapshot_error_' + type(e).__name__] += 1
        s = sc[key]
        lk = (key, r['race'])
        if lk not in lc:
            p = s / f"Race_{r['race']}_Logic.json" if s else None
            try:
                data = json.loads(p.read_text()) if p and p.exists() else {}
                lc[lk] = {int(float(h['horse_number'])): h for h in (data.get('horses') or {}).values() if h.get('horse_number') is not None}
            except (OSError, ValueError, TypeError, KeyError): lc[lk] = {}
        order = sorted(range(len(r['rows'])), key=lambda i: -r['rows'][i]['ability'])
        ranks = {i:k+1 for k,i in enumerate(order)}
        fb = 's' if len(order)<=7 else 'm' if len(order)<=11 else 'l'
        for i,x in enumerate(r['rows']):
            f = fc[key].get((r['race'],x['n']))
            if not f: continue
            h = lc[lk].get(x['n']); d = h.get('_data') if h else None
            valid = isinstance(d,dict) and 'gear_changes' in d
            rows.append(dict(day=r['date'], cell=(min(ranks[i],8),fb), rank=ranks[i], y=int(x['pos']<=3), valid=valid, frozen=first_on(d.get('gear_changes','')) if valid else False, current=first_on(f['gear'])))
    cells=collections.defaultdict(list)
    for z in rows: cells[z['cell']].append(z['y'])
    rates={k:sum(v)/len(v) for k,v in cells.items()}
    outdata={'baseline_runners':len(rows),'matched_runners':sum(z['valid'] for z in rows),'skipped':dict(skipped),'results':{}}
    for name in ('frozen','current'):
        selected=[z for z in rows if z['valid'] and z[name]]
        by=collections.defaultdict(list)
        for z in selected: by[z['day']].append(z['y']-rates[z['cell']])
        days=sorted(by); rng=random.Random(7); bs=[]
        for _ in range(2000):
            v=[e for d in (rng.choice(days) for _ in days) for e in by[d]]
            bs.append(sum(v)/len(v))
        bs.sort()
        outdata['results'][name]={'n':len(selected),'days':len(days),'coverage_matched':len(selected)/outdata['matched_runners'],'actual_pct':100*sum(z['y'] for z in selected)/len(selected),'expected_pct':100*sum(rates[z['cell']] for z in selected)/len(selected),'residual_pp':100*sum(sum(v) for v in by.values())/len(selected),'ci_pp':[100*bs[50],100*bs[1949]]}
    outdata['disagreement'] = sum(z['frozen'] != z['current'] for z in rows if z['valid'])
    Path(out).write_text(json.dumps(outdata,ensure_ascii=False,indent=2)+'\n'); print(json.dumps(outdata,ensure_ascii=False,indent=2))
if __name__ == '__main__': main(*sys.argv[1:])
