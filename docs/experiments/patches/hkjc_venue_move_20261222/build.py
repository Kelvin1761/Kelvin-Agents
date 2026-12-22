"""EXP-20261222-31：A＝K2 四旗、B＝只留跑馬地↔沙田草地。旗定義直接用引擎 surface_move.flags；β 只用之前季。dev only。
用法：build.py <base.jsonl> <work/data 目錄> <out_prefix> [--flags-only]"""
import datetime as dt, gzip, json, re, sys
from collections import Counter, defaultdict
from pathlib import Path
import numpy as np
ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT/'.agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts'))
from hkjc_racing_engine.starts import is_valid_start  # noqa: E402
from hkjc_racing_engine.surface_move import flags, surface_of  # noqa: E402
START, END = '2020-09-01', '2024-07-31'
ARMS = {'A': ['hv_to_st', 'st_to_hv', 'first_st', 'first_awt'], 'B': ['hv_to_st', 'st_to_hv']}
def season(d): return int(d[:4]) if int(d[5:7]) >= 9 else int(d[:4])-1
def card_ids(path):
    ids, cur = {}, None
    for line in path.open(encoding='utf-8'):
        if m := re.match(r'^馬號\s*:\s*(\d+)\s*$', line): cur = int(m.group(1))
        if (m := re.match(r'^HKJC馬匹ID\s*:\s*(\S+)', line)) and cur is not None: ids[cur] = m.group(1)
    return ids
def load_runs(path):
    out = {}
    for line in gzip.open(path, 'rt', encoding='utf-8'):
        h = json.loads(line); o = []
        for r in h.get('runs') or []:
            if not is_valid_start(r.get('pos')): continue                   # 退出唔算上仗（同 live 一致，修訂 2）
            try: d = dt.datetime.strptime(r['date'], '%d/%m/%Y').date().isoformat()
            except (ValueError, KeyError, TypeError): continue
            if s := surface_of(r.get('venue_track')): o.append((d, s))
        out[h['horse_id']] = sorted(o, reverse=True)
    return out
def fit(races, F):
    from sklearn.linear_model import LogisticRegression
    R, Z, Y = [], [], []
    for x in races:
        keep = [i for i, h in enumerate(x['horses']) if h['pos']]; r = np.array([h['raw'] for h in x['horses']])
        R.append((r-r.mean())[keep]); Z.append(F[id(x)][keep]); Y += [int(x['horses'][i]['pos'] <= 3) for i in keep]
    R, Z = np.concatenate(R), np.vstack(Z); sd = Z.std(axis=0); sd[sd == 0] = 1
    c = LogisticRegression(C=1e6, max_iter=20000, solver='newton-cg').fit(np.column_stack([R/R.std(), Z/sd]), Y).coef_[0]
    return (c[1:]/sd)/(c[0]/R.std())
def main(base, data, prefix, flags_only=False):
    rows = [x for x in map(json.loads, open(base, encoding='utf-8')) if 'horses' in x]
    if any(not START <= x['date'] <= END for x in rows): raise SystemExit('超出 dev')
    runs = load_runs(data/'horses_dev.jsonl.gz'); fl = {}; cnt = Counter()
    for x in rows:
        card = list((data/'replay_dev'/x['meeting']).glob(f"* Race {x['race']} 排位表.md"))
        if len(card) != 1: raise SystemExit(f"排位表 {x['meeting']} R{x['race']}: {len(card)}")
        ids = card_ids(card[0]); today = '泥地' if x['awt'] else ('谷草' if '跑馬地' in x['venue'] else '田草'); fl[id(x)] = []
        for h in x['horses']:
            hist = [{'surface': s} for d, s in runs.get(ids.get(h['n']), []) if d < x['date']]
            f = flags({'_data': {'hk_history': hist}}, today); fl[id(x)].append(f); cnt['runners'] += 1
            cnt['hist'] += bool(hist); cnt.update(k for k, v in f.items() if v)
    print(len(rows), '場', dict(cnt), flush=True)
    if flags_only: return
    by = defaultdict(list)
    for x in rows: by[season(x['date'])].append(x)
    for arm, keys in ARMS.items():
        F = {i: np.array([[float(f[k]) for k in keys] for f in v]) for i, v in fl.items()}
        betas = {s: fit([x for t in by if t < s for x in by[t]], F) for s in sorted(by)[1:]}
        print(arm, keys, {s: [round(float(b), 2) for b in v] for s, v in betas.items()}, flush=True)
        with open(f'{prefix}_{arm}.jsonl', 'w', encoding='utf-8') as out:
            for x in rows:
                y = dict(x, arm=f'venue_move_{arm}'); b = betas.get(season(x['date']))
                if b is not None:
                    add = F[id(x)] @ b; add -= add.mean()
                    y['horses'] = [dict(h, raw=round(h['raw']+float(v), 4)) for h, v in zip(x['horses'], add)]
                    y['picks'] = [h['n'] for h in sorted(y['horses'], key=lambda h: -h['raw'])]
                out.write(json.dumps(y, ensure_ascii=False)+'\n')
if __name__ == '__main__': main(sys.argv[1], Path(sys.argv[2]), sys.argv[3], '--flags-only' in sys.argv)
