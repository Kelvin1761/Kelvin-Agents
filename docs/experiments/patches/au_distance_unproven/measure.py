#!/usr/bin/env python3
"""Descriptive AU dev-only rank/field-size residual; no model changes."""
import collections, glob, json, random, re, sys
from pathlib import Path

W = Path(__file__).resolve().parents[4]
ROOT = Path((W / '.wongchoi_au_data_root').read_text().strip())
HEAD = re.compile(r'^### 馬匹 #(\d+) .*?\| 練馬師: ([^|]+?) \| 負重: ([\d.]+)kg', re.M)
TABLE = re.compile(r'^\|\s*\d+\s*\|\s*([^|]+)\|\s*([^|]+)\|\s*([^|]+)\|\s*([^|]+)\|', re.M)

def facts(directory, date):
    out = {}
    for f in Path(directory).glob('* Race * Facts.md'):
        m = re.search(r' Race (\d+) Facts\.md$', f.name)
        if not m: continue
        text = f.read_text(encoding='utf-8', errors='replace')
        heads = list(HEAD.finditer(text))
        for i, h in enumerate(heads):
            block = text[h.end():heads[i+1].start() if i+1 < len(heads) else len(text)]
            part = block.split('完整賽績檔案', 1)
            if len(part) < 2:
                out[(int(m.group(1)), int(h.group(1)))] = ([], 'missing_table'); continue
            part = part[1].split('\n- **', 1)[0]
            runs, invalid = [], False
            for row in TABLE.finditer(part):
                typ, day, venue, dist = (s.strip() for s in row.groups())
                if '試閘' in typ or 'trial' in typ.lower() or 'trial' in venue.lower(): continue
                dm = re.fullmatch(r'(\d{3,4})m', dist, re.I)
                if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', day) or not dm or day >= date:
                    invalid = True; continue
                runs.append(int(dm.group(1)))
            out[(int(m.group(1)), int(h.group(1)))] = (runs, 'invalid' if invalid else 'ok')
    return out

def main(base, output):
    races = [r for r in json.loads(Path(base).read_text())['races'] if r['date'] >= '2026-08-05' and sum(x['pos'] <= 3 for x in r['rows']) >= 3 and any(x['pos'] == 1 for x in r['rows'])]
    dirs = {Path(d).name: d for d in glob.glob(str(ROOT / '2026-*')) + glob.glob(str(ROOT / 'Archive/**/2026-*'), recursive=True)}
    cache, rows, counts = {}, [], collections.Counter()
    for r in races:
        d = dirs.get(r['meeting'])
        if not d: counts['missing_meeting_races'] += 1; continue
        if r['meeting'] not in cache: cache[r['meeting']] = facts(d, r['date'])
        order = sorted(range(len(r['rows'])), key=lambda i: -r['rows'][i]['ability'])
        rank = {i: k + 1 for k, i in enumerate(order)}
        fb = 's' if len(r['rows']) <= 7 else 'm' if len(r['rows']) <= 11 else 'l'
        for i, x in enumerate(r['rows']):
            f = cache[r['meeting']].get((r['race'], x['n']))
            if not f: counts['missing_fact_runner'] += 1; continue
            runs, status = f
            dist = re.fullmatch(r'(\d{3,4})m', str(x.get('distance', '')), re.I)
            label = None
            if status != 'ok': counts[status] += 1
            elif not dist: counts['missing_distance'] += 1
            elif len(runs) < 3: counts['fewer_than_3'] += 1
            else:
                D = int(dist.group(1))
                if all(v < D-100 for v in runs): label = 'up'
                elif all(v > D+100 for v in runs): label = 'down'
                elif all(abs(v-D) > 100 for v in runs): counts['mixed'] += 1
                else: counts['near'] += 1
                if label: counts[label] += 1
            rows.append({'day': r['date'], 'cell': (min(rank[i], 8), fb), 'y': int(x['pos'] <= 3), 'label': label})
    cells = collections.defaultdict(list)
    for z in rows: cells[z['cell']].append(z['y'])
    rates = {k: sum(v)/len(v) for k,v in cells.items()}
    result = {'races': len(races), 'date_min': min(r['date'] for r in races), 'date_max': max(r['date'] for r in races), 'baseline_runners': len(rows), 'counts': dict(counts)}
    for label in ('up','down'):
        sel = [z for z in rows if z['label'] == label]
        by = collections.defaultdict(list)
        for z in sel: by[z['day']].append(z['y']-rates[z['cell']])
        days = list(by); rng = random.Random(7); bs = []
        for _ in range(2000):
            sample = [e for d in (rng.choice(days) for _ in days) for e in by[d]]
            bs.append(sum(sample)/len(sample))
        bs.sort()
        result[label] = {'n': len(sel), 'days': len(days), 'actual_pct': 100*sum(z['y'] for z in sel)/len(sel), 'expected_pct': 100*sum(rates[z['cell']] for z in sel)/len(sel), 'residual_pp': 100*sum(z['y']-rates[z['cell']] for z in sel)/len(sel), 'ci_pp': [100*bs[50],100*bs[1949]]}
    Path(output).write_text(json.dumps(result, ensure_ascii=False, indent=2)+'\n')
    print(json.dumps(result, ensure_ascii=False, indent=2))
if __name__ == '__main__': main(*sys.argv[1:3])
