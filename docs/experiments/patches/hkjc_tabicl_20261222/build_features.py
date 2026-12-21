"""本機抽特徵（dev-only）。往績一律 date < 今仗。今仗賠率只寫入本機 eval 檔，唔上傳。"""
import csv, datetime as dt, gzip, json, sys
from pathlib import Path
import numpy as np
from surface_util import surface, card_ids, START, END
def num(x):
    try: return float(str(x).replace(',', ''))
    except (ValueError, TypeError): return np.nan
def lbw(x, pos):
    if pos == 1: return 0.0
    s = str(x or '').strip(); t = 0.0
    if s in ('', '-', '---'): return np.nan
    for w, v in (('短馬頭', .1), ('鼻位', .05), ('頭位', .2), ('頸位', .3)):
        if w in s: return v
    try:
        for p in s.split('-'): t += eval_frac(p)
        return t
    except ValueError: return np.nan
def eval_frac(p):
    if '/' in p: a, b = p.split('/'); return float(a)/float(b)
    return float(p)
def past(runs, date, cur, dist):
    p = [r for r in runs if r['d'] < date][-10:]; out = {}
    out['n_past'] = len(p); out['days'] = (dt.date.fromisoformat(date)-dt.date.fromisoformat(p[-1]['d'])).days if p else np.nan
    for k in range(6):
        r = p[-1-k] if k < len(p) else None
        for f in ('pos', 'lbw', 'odds', 'rating', 'wt', 'draw', 'cls'): out[f'l{k+1}_{f}'] = r[f] if r else np.nan
        out[f'l{k+1}_same_surf'] = float(r['s'] == cur) if r else np.nan
        out[f'l{k+1}_ddist'] = r['dist']-dist if r else np.nan
    same = [r for r in p if r['s'] == cur]; oth = [r for r in p if r['s'] != cur]
    out['same_n'], out['oth_n'] = len(same), len(oth)
    out['same_pos'] = np.nanmean([r['pos'] for r in same]) if same and not all(np.isnan(r['pos']) for r in same) else np.nan
    out['oth_pos'] = np.nanmean([r['pos'] for r in oth]) if oth and not all(np.isnan(r['pos']) for r in oth) else np.nan
    return out
def load_runs(path):
    runs = {}
    for line in gzip.open(path, 'rt', encoding='utf-8'):
        h = json.loads(line); o = []
        for r in h.get('runs') or []:
            try: d = dt.datetime.strptime(r['date'], '%d/%m/%Y').date().isoformat()
            except (ValueError, KeyError, TypeError): continue
            q = num(''.join(c for c in str(r.get('pos') or '') if c.isdigit()))
            o.append(dict(d=d, s=surface(r.get('venue_track')), dist=num(r.get('distance')), pos=q, lbw=lbw(r.get('lbw'), q), odds=num(r.get('win_odds')),
                          rating=num(r.get('rating')), wt=num(r.get('actual_wt')), draw=num(r.get('draw')), cls=num(''.join(c for c in str(r.get('class') or '') if c.isdigit()))))
        runs[h['horse_id']] = sorted(o, key=lambda x: x['d'])
    return runs
def main(root, out, evalout):
    runs = load_runs(root/'work/data/horses_dev.jsonl.gz'); rows = []; ev = []; rid = 0
    for line in open(root/'results/base.jsonl', encoding='utf-8'):
        r = json.loads(line)
        if not START <= r['date'] <= END: raise SystemExit('超出 dev：'+r['date'])
        card = list((root/'work/data/replay_dev'/r['meeting']).glob(f"* Race {r['race']} 排位表.md"))
        if len(card) != 1: continue
        ids = card_ids(card[0]); cur = 'awt' if r['awt'] else 'turf'; dist = float(r['distance'])
        if sum(1 for h in r['horses'] if h['pos'] and h['pos'] <= 3) < 3: continue
        rid += 1
        for h in r['horses']:
            rr = runs.get(ids.get(h['n']), []); td = [x for x in rr if x['d'] == r['date']]; t = td[0] if td else None
            row = dict(race=rid, date=r['date'], n=h['n'], pos=h['pos'] or 99, raw=h['raw'], debut=float(bool(h['debut'])))
            row.update({'m_'+k: v for k, v in h['m'].items()}); row.update({'f_'+k: v for k, v in h['f'].items() if isinstance(v, (int, float))})
            # 今仗賽前欄：評分（12-22 核實 1,771/1,771 = 賽前值）、負磅、檔位、班次、距離、場地、頭數
            row.update(x_awt=float(cur == 'awt'), x_hv=float('跑馬地' in r['venue']), x_dist=dist, x_field=len(r['horses']),
                       x_rating=t['rating'] if t else np.nan, x_wt=t['wt'] if t else np.nan, x_draw=t['draw'] if t else np.nan, x_cls=t['cls'] if t else np.nan)
            row.update({'x_'+k: v for k, v in past(rr, r['date'], cur, dist).items()})
            rows.append(row); ev.append(dict(race=rid, n=h['n'], date=r['date'], odds=t['odds'] if t else np.nan))
    keys = sorted({k for r in rows for k in r}, key=lambda k: (k not in ('race', 'date', 'n', 'pos'), k))
    for path, data, ks in ((out, rows, keys), (evalout, ev, ['race', 'n', 'date', 'odds'])):
        with gzip.open(path, 'wt', newline='') as f:
            w = csv.DictWriter(f, ks, restval=''); w.writeheader()
            w.writerows({k: ('' if isinstance(v, float) and np.isnan(v) else v) for k, v in r.items()} for r in data)
    print('場', rid, '行', len(rows), '欄', len(keys))
if __name__ == '__main__': main(Path(sys.argv[1]), sys.argv[2], sys.argv[3])
