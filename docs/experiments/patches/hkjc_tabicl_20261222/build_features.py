"""本機抽特徵（dev-only）。往績一律 date < 今仗。今仗賠率只寫入本機 eval 檔，唔上傳。"""
import csv, gzip, json, sys
from pathlib import Path
import numpy as np
_SHARED = Path(__file__).resolve().parents[4] / '.agents/skills/hkjc_racing/hkjc_daily_auto'
sys.path.insert(0, str(_SHARED))
from surface_util import card_ids, START, END
from hkjc_tabicl_features import num, lbw, eval_frac, past, load_runs, feature_values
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
            row = dict(race=rid, date=r['date'], n=h['n'], pos=h['pos'] or 99)
            row.update(feature_values(h, t, rr, r['date'], cur, dist, r['venue'], len(r['horses'])))
            rows.append(row); ev.append(dict(race=rid, n=h['n'], date=r['date'], odds=t['odds'] if t else np.nan))
    keys = sorted({k for r in rows for k in r}, key=lambda k: (k not in ('race', 'date', 'n', 'pos'), k))
    for path, data, ks in ((out, rows, keys), (evalout, ev, ['race', 'n', 'date', 'odds'])):
        with gzip.open(path, 'wt', newline='') as f:
            w = csv.DictWriter(f, ks, restval=''); w.writeheader()
            w.writerows({k: ('' if isinstance(v, float) and np.isnan(v) else v) for k, v in r.items()} for r in data)
    print('場', rid, '行', len(rows), '欄', len(keys))
if __name__ == '__main__': main(Path(sys.argv[1]), sys.argv[2], sys.argv[3])
