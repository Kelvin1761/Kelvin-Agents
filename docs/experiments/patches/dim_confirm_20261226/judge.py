"""EXP-20261226-10 判決（跑之前寫死）：judge.py <confirm.json>…；要齊 17 條先判。"""
import json, sys
from pathlib import Path

CLUES = {('hkjc', 'race_shape', 'unused'), ('hkjc', 'trainer_signal', 'unused'),
         ('au', 'preparation', 'shape'), ('au', 'preparation', 'unused'), ('au', 'stability', 'unused'), ('au', 'pace_perf', 'unused'),
         ('nba', 'rate', 'unused'), ('nba', 'pace', 'weight'), ('nba', 'minutes', 'shape'), ('nba', 'usage', 'unused'),
         *(('tennis', d, 'unused') for d in ('form', 'round', 'level', 'rating', 'rank')), ('tennis', 'serve', 'weight'), ('tennis', 'rating', 'weight')}
RACING = ('hkjc', 'au')
ALT = dict(au='aumix', nba='z_rate_alt')


def holm(p):
    out, top = {}, 0.
    for i, (k, v) in enumerate(sorted(p.items(), key=lambda x: x[1])):
        top = max(top, min(1., (len(p) - i) * v))
        out[k] = top
    return out


def judge(docs, missing=()):
    """missing = 做唔到嘅線索，照計入 17 條，p 當 1。"""
    main, alt, missing = {}, {}, set(missing)
    for d in docs:
        for r in d['results']:
            key, box = (d['domain'], r['dimension'], r['question']), main if r['base'] == 'main' else alt
            if key not in CLUES or key in box or key in missing or r['base'] not in ('main', ALT.get(d['domain'])) or (r['base'] == 'main' and r['nulls'] != 200):
                raise SystemExit(f'唔啱名單、重複或者對照次數唔夠：{key}')
            box[key] = r
    if set(main) | missing != CLUES or {k for k in main if k[0] in ALT} != set(alt):
        raise SystemExit(f'唔齊，唔判：欠 {sorted(CLUES - set(main) - missing)}')
    adj, rows = holm({k: max(main[k]['own']['p'], main[k]['net']['p']) if k in main else 1. for k in CLUES}), []
    for k, r in sorted(main.items(), key=lambda x: adj[x[0]]):
        fails = [name for name, ok in {
            '原問題範圍': r['own']['hi'] < 0, '對底淨得益範圍': r['net']['hi'] < 0, 'Holm': adj[k] < .05, '打亂對照': r['own']['fake_better'] <= .05,
            '時間分段': sum(v < 0 for v in r['parts']) >= 3,
            '賽馬護欄': k[0] not in RACING or (r['race']['auc_lo'] > -.0015 and r['race']['gold_pp'] > -1 and r['race']['good_pp'] > -1),
            '混合底': k[0] != 'au' or alt[k]['net']['delta'] < 0}.items() if not ok]
        rows.append((k, r, adj[k], fails))
    return rows, alt


def main(args):
    missing = [tuple(a[10:].split(':')) for a in args if a.startswith('--missing=')]
    rows, alt = judge([json.loads(Path(p).read_text(encoding='utf-8')) for p in args if not p.startswith('--missing=')], missing)
    for k in missing:
        print(f"⚪ 做唔到 {' '.join(k)}（照計入 17 條）")
    for k, r, q, fails in rows:
        o, n = r['own'], r['net']
        print(f"{'✅ 值得跟' if not fails else '❌ 放低'} {' '.join(k)}：原問題 {o['delta']:+.5f} [{o['lo']:+.5f},{o['hi']:+.5f}]；對底 {n['delta']:+.5f} [{n['lo']:+.5f},{n['hi']:+.5f}]；校正 p={q:.2g}"
              + (f"；護欄 AUC下界 {r['race']['auc_lo']:+.4f} Gold {r['race']['gold_pp']:+.2f} Good {r['race']['good_pp']:+.2f}" if 'race' in r else '')
              + (f"；另一個底 {alt[k]['net']['delta']:+.5f} [{alt[k]['net']['lo']:+.5f},{alt[k]['net']['hi']:+.5f}]" if k in alt else '') + (f"；唔過：{'、'.join(fails)}" if fails else ''))
    good = [k for k, _, _, f in rows if not f]
    print(f'17 條確認：{len(good)} 條值得用正式引擎重跑（{"、".join(" ".join(k) for k in good) or "冇"}）。評分冇改，未證明贏市場。')


if __name__ == '__main__':
    main(sys.argv[1:])
