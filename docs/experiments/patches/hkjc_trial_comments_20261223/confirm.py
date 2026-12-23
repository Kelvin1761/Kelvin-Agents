#!/usr/bin/env python3
"""EXP-20261223-10 holdout 確認（只可以開一次）。

  preflight  只睇 baseline、排位表、試閘覆蓋；唔計候選、唔印任何賽果指標
  rehearse   用 dev 最後一季扮確認窗，行晒同一條路（證明判決碼同比較器一致）
  open       寫低開封標記先計；已有標記就拒絕
"""
import collections, datetime, hashlib, json, re, subprocess, sys, traceback
from pathlib import Path

import numpy as np

import final
import parse

W = Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/hkjc-surface-credit-20261222'); H = W / 'current-main'; OUT = W / 'trialtxt/final'
REPO = Path('/private/tmp/wc-r2base'); REPLAY = Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/hkjc-history/replay_all'); PAGES = REPLAY.parent / 'raw/trials'
TABLE = Path.home() / 'WongChoiData/Wong Choi Horse Race Analysis/HK_Racing/HKJC_Sections/barrier_trials.json'
HERE = Path(__file__).resolve().parent; FROZEN = HERE / 'frozen_final.json'; EXPECT = HERE / 'holdout_expect.json'; MARK = W / 'trialtxt/HOLDOUT_OPENED_EXP-20261223-10.json'  # 跨 worktree 固定位置
KNOWN = HERE / 'holdout_known_missing.json'  # 開封前人手核實過原因嘅缺場（例如取消）
sys.path[:0] = [str(REPO / '.agents/skills/hkjc_racing/hkjc_reflector/scripts'), str(REPO / '.agents/skills/shared_racing/scripts')]
import hkjc_replay_compare_v5 as cmp  # noqa: E402
import market_ruler  # noqa: E402

BASES = [H / 'main-2024.jsonl', H / 'main-2025.jsonl']; LO, HI = '2024-09-01', '2026-07-31'
sha = lambda p: hashlib.sha256(Path(p).read_bytes()).hexdigest()
CMP = REPO / '.agents/skills/hkjc_racing/hkjc_reflector/scripts/hkjc_replay_compare_v5.py'
SEALED = [*BASES, H / 'main-dev.jsonl', OUT / 'base_dev.jsonl', OUT / 'cand_dev.jsonl', TABLE, CMP, REPO / '.agents/skills/shared_racing/scripts/market_ruler.py',
          REPO / '.agents/skills/shared_racing/eval_metrics.py', *(HERE / f for f in ('final.py', 'confirm.py', 'parse.py', 'run.py', 'fit.py', 'rank_vs_text.py', 'frozen_final.json'))]


def seal():
    tree = lambda fs: hashlib.sha256('\n'.join(f'{f.name}|{f.parent.name}|{sha(f)}' for f in sorted(fs)).encode()).hexdigest()
    cards = [c for d in REPLAY.iterdir() if '2020-09-01' <= d.name[:10] <= HI for c in d.glob('* Race * 排位表.md')]
    return {**{str(p): sha(p) for p in SEALED}, '排位表': tree(cards), '試閘頁': tree([f for f in PAGES.rglob('*') if f.is_file()])}


def roster(path):
    out = {}
    for l in open(path):
        r = json.loads(l)
        if 'horses' in r:
            k = (r['meeting'], int(r['race'])); v = (r['date'], tuple((h['n'], h['pos'], h['debut']) for h in r['horses']))
            if k in out or len({h[0] for h in v[1]}) != len(v[1]) or sorted(r['picks']) != sorted(h[0] for h in v[1]):
                raise SystemExit(f'重複或排序不完整 {k}')
            out[k] = v
    return out


def check_dev():
    """重新由封印輸入生成 dev 候選，要同實際校準檔逐匹一樣。"""
    frozen = json.load(open(FROZEN))
    if frozen['base_sha256'] != [sha(H / 'main-dev.jsonl')]:
        raise SystemExit('凍結係數唔係由登記嘅 dev 基準擬合')
    trials = collections.defaultdict(list)
    for t in parse.load(PAGES, '2024-07-31'):
        trials[t['code']].append(t)
    rows = final.load([H / 'main-dev.jsonl'], REPLAY, trials); xs = final.matrix(rows, final.figures(json.load(open(TABLE))['trials'], '2024-07-31'))
    want = final.apply(rows, xs, np.array(frozen['points'])); got = [json.loads(l) for l in open(OUT / 'cand_dev.jsonl')]; base = [json.loads(l) for l in open(OUT / 'base_dev.jsonl')]
    strip = lambda r: {k: v for k, v in r.items() if k not in ('trial', 'codes')}
    if json.loads(json.dumps(want)) != got or [strip(r) for r in rows] != base:
        raise SystemExit('dev 校準檔同封印輸入重新生成嘅結果唔一致')


def scoreable(rows):
    return sorted((r['meeting'], int(r['race'])) for r in rows if sum(1 for h in r['horses'] if h['pos'] and h['pos'] <= 3) >= 3)


def material():
    """確認窗嘅場次、試閘同特徵；日期、重疊、排位表檢查全部喺開封之前做完。"""
    rows = [json.loads(l) for p in BASES for l in open(p)]
    if not all(LO <= r['date'] <= HI for r in rows):
        raise SystemExit('有場次超出確認窗')
    trials = collections.defaultdict(list)
    for t in parse.load(PAGES, HI):
        trials[t['code']].append(t)
    x = final.load(BASES, REPLAY, trials); tf = final.figures(json.load(open(TABLE))['trials'], HI)
    xs = final.matrix(x, tf); num = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool) and np.isfinite(v)
    if not all(num(h['raw']) for r in x for h in r['horses']) or not all(np.isfinite(m).all() and m.shape == (len(r['horses']), len(final.COLS)) for r, m in zip(x, xs)):
        raise SystemExit('有馬原始分或者特徵唔係有限數值，停')
    p = json.load(open(FROZEN))['points']
    if len(p) != len(final.COLS) or not all(map(num, p)):
        raise SystemExit('凍結係數唔完整，停')
    return x, tf, xs


def preflight():
    rows = [json.loads(l) for p in BASES for l in open(p)]; have = {(r['meeting'], int(r['race'])) for r in rows if 'horses' in r}
    cards = {(d.name, int(re.search(r'Race (\d+) ', c.name).group(1))) for d in REPLAY.iterdir() if LO <= d.name[:10] <= HI for c in d.glob('* Race * 排位表.md')}
    missing = sorted(map(list, cards ^ have)); known = json.load(open(KNOWN)) if KNOWN.exists() else {}
    if [m for m in missing if f'{m[0]}|{m[1]}' not in known]:
        raise SystemExit(f'排位表同基準唔齊，要逐場核實原因先：{missing}')
    roster(BASES[0]); roster(BASES[1]); check_dev()
    x, tf, _ = material(); cov = collections.defaultdict(lambda: [0, 0]); short = sorted({(r['meeting'], int(r['race'])) for r in x} - set(scoreable(x)))
    if [k for k in short if f'{k[0]}|{k[1]}' not in known]:
        raise SystemExit(f'有場次頭三名唔齊、計唔到分，要逐場核實先：{short}')
    miss = sum((c, t['day']) not in tf for r in x for t, c in zip(r['trial'], r['codes']) if t)
    for r in x:
        cov[r['date'][:7]][0] += sum(t is not None for t in r['trial']); cov[r['date'][:7]][1] += len(r['horses'])
    e = {'races': len(cards) - sum(tuple(m) in cards for m in missing), 'days': len({r['date'] for r in x}), 'horses': sum(len(r['horses']) for r in x), 'with_trial': sum(v[0] for v in cov.values()), 'trial_no_time': miss,
         'scored_races': len(scoreable(x)), 'missing': missing, 'not_scoreable': short, 'known_missing': known, 'coverage': {k: round(a / b, 3) for k, (a, b) in sorted(cov.items())},
         'seal': seal()}
    EXPECT.write_text(json.dumps(e, ensure_ascii=False, indent=1) + '\n'); print(json.dumps(e, ensure_ascii=False)[:2500])


def judge(bp, cp, lo, hi, dev_hi):
    B, C = cmp.load(bp), cmp.load(cp)
    if set(B) != set(C):
        raise ValueError('場次唔齊')
    for k in B:
        f = lambda r: [(h['n'], h['pos'], h['debut']) for h in r['horses']]
        if f(B[k]) != f(C[k]):
            raise ValueError(f'馬匹唔同 {k}')
    dev = [k for k in sorted(B) if cmp.WIN['dev'][0] <= B[k]['date'] <= dev_hi]
    pb, pc = cmp.fit([B[k] for k in dev]), cmp.fit([C[k] for k in dev]); rows = []
    for k in sorted(B):
        b, c = B[k], C[k]
        if not (lo <= b['date'] <= hi and sum(1 for h in b['horses'] if h['pos'] and h['pos'] <= 3) >= 3):
            continue
        lb, n = cmp.ll(b, pb); lc, _ = cmp.ll(c, pc); pos = {h['n']: h['pos'] for h in b['horses'] if h['pos']}
        hit = lambda p: (lambda q: (int(pos[q[0]] == 1), sum(pos[i] <= 3 for i in q)))([i for i in p if i in pos][:2])
        rows.append(dict(k=k, day=b['date'], d=lc - lb, n=n, win=hit(c['picks'])[0] - hit(b['picks'])[0], top=hit(c['picks'])[1] - hit(b['picks'])[1]))
    return rows


def klass(r):
    root = REPLAY / r['meeting']; card, = root.glob(f'* Race {r["race"]} 排位表.md')
    m = re.search(r'^班次: *(.+)$', card.read_text(encoding='utf-8')[:600], re.M); return m.group(1).strip() if m else ''


def boot(rows, f, q, n=10000):
    days = sorted({r['day'] for r in rows}); ix = {d: i for i, d in enumerate(days)}; a = np.zeros((len(days), 2))
    for r in rows:
        a[ix[r['day']]] += f(r)
    s = a[np.random.default_rng(20261223).integers(0, len(days), (n, len(days)))].sum(1); return a.sum(0), np.percentile(s[:, 0] / s[:, 1], q)


def primary(rows):
    t, (l1, l2, h2, h1) = boot(rows, lambda r: (r['d'], r['n']), [1.25, 2.5, 97.5, 98.75]); d = t[0] / t[1]
    print(f'主指標 Δlog-loss {d:.5f}｜95% [{l2:.5f}, {h2:.5f}]｜97.5%（Bonferroni k=2）[{l1:.5f}, {h1:.5f}] → {"過" if h1 < 0 else "唔過"}')
    return d, h1


def groups(rows, bp):
    """事後描述（唔入判決）：首選傷害分組。"""
    B = cmp.load(bp); odds = market_ruler.hkjc_odds()
    for r in rows:
        b = B[r['k']]; v = str(b.get('venue') or ''); pos = {h['n']: h['pos'] for h in b['horses'] if h['pos']}
        sp = {i: odds.get((b['date'], v.replace('AWT', ''), int(b['race']), int(p))) for i, p in pos.items()}
        low = [i for i in sp if sp[i] == min(sp.values())] if all(sp.values()) else []; first = [i for i in b['picks'] if i in pos][0]
        r['g'] = {'全部': True, '原首選係最低 SP': first in low, '原首選係唯一最低 SP': low == [first], '冇初出馬': not any(h['debut'] for h in b['horses']), '第五班': klass(b) == '第五班',
                  '泥地': bool(b.get('awt')), '跑馬地': '跑馬地' in v, '沙田草地': '沙田' in v and not b.get('awt')}
    for g in rows[0]['g']:
        s = [r for r in rows if r['g'][g]]
        if s:
            k = len(s); out = []
            for f in ('win', 'top'):
                tt, c = boot(s, lambda r: (r[f], 1), [2.5, 97.5]); out.append(f'{int(tt[0]):+d} [{c[0] * k:+.0f}, {c[1] * k:+.0f}]')
            print(f'  {g} {k} 場：首選贏 {out[0]}｜頭二入位 {out[1]}')


def compare(b, c, w):
    p = subprocess.run([sys.executable, str(REPO / '.agents/skills/hkjc_racing/hkjc_reflector/scripts/hkjc_replay_compare_v5.py'), str(b), str(c), '--window', w, '--null', '200'], capture_output=True, encoding='utf-8')
    if p.returncode:
        raise RuntimeError(p.stderr[-800:])
    return p.stdout


def main():
    if len(sys.argv) != 2 or sys.argv[1] not in ('preflight', 'rehearse', 'open'):
        raise SystemExit('用法：confirm.py preflight｜rehearse｜open')
    m = sys.argv[1]
    if m == 'preflight':
        return preflight()
    if m == 'rehearse':
        rows = judge(OUT / 'base_dev.jsonl', OUT / 'walk_dev.jsonl', '2023-09-01', '2024-07-31', '2023-07-31'); print(len(rows), '場（dev 最後一季扮演）'); primary(rows); return groups(rows, OUT / 'base_dev.jsonl')
    e = json.load(open(EXPECT))
    if MARK.exists():
        raise SystemExit('holdout 已經開過，拒絕再開')
    if e['seal'] != seal():
        raise SystemExit('code 或輸入同 preflight 登記唔同，停')
    check_dev(); x, _, xs = material(); expect = {tuple(k) for k in scoreable(x)}
    if len(x) != e['races'] or len(expect) != e['scored_races']:
        raise SystemExit('場數同登記唔同，停')
    dev_b, dev_c = ([json.loads(l) for l in open(OUT / f)] for f in ('base_dev.jsonl', 'cand_dev.jsonl')); points = np.array(json.load(open(FROZEN))['points'])
    with open(MARK, 'x', encoding='utf-8') as f:   # 獨佔建立：同時開兩個，只有一個過到。之後先第一次計候選
        json.dump({'opened_at': datetime.datetime.now().astimezone().isoformat(), 'expect_sha256': sha(EXPECT)}, f)
    final.dump(dev_b + x, OUT / 'base_all.jsonl'); final.dump(dev_c + final.apply(x, xs, points), OUT / 'cand_all.jsonl')
    if not roster(OUT / 'base_all.jsonl') == roster(OUT / 'cand_all.jsonl') == {**roster(H / 'main-dev.jsonl'), **roster(BASES[0]), **roster(BASES[1])}:
        raise SystemExit('候選同基準名單唔一致，未計成績')
    rows = judge(OUT / 'base_all.jsonl', OUT / 'cand_all.jsonl', LO, HI, cmp.WIN['dev'][1])
    if {(r['k'] if isinstance(r['k'], tuple) else tuple(r['k']))[:2] for r in rows} != expect:
        raise SystemExit('實際計分場次同登記唔一致，未印成績')
    txt = compare(OUT / 'base_all.jsonl', OUT / 'cand_all.jsonl', 'holdout'); print(txt); d, hi = primary(rows)
    if abs(d - float(re.search(r'Δlog-loss（每匹）([+-][\d.]+)', txt).group(1))) > 2e-5:
        raise SystemExit('兩個判決碼唔一致')
    print('最終判決：', 'PASS' if hi < 0 and 'v5.2 判決：PASS' in txt else 'REJECT', flush=True)
    for name, f in (('首選分組', lambda: groups(rows, OUT / 'base_all.jsonl')), ('市場尺', lambda: print(subprocess.run(
            [sys.executable, str(REPO / '.agents/skills/shared_racing/scripts/market_ruler.py'), '--platform', 'hkjc', '--window', 'holdout', str(OUT / 'base_all.jsonl'), str(OUT / 'cand_all.jsonl')],
            capture_output=True, encoding='utf-8', check=True).stdout[-900:]))):
        try:
            f()
        except Exception:   # 描述診斷失敗唔影響已印出嘅判決，但要睇得到
            print(f'❌ {name}診斷失敗（唔影響判決）'); traceback.print_exc()


if __name__ == '__main__':
    main()
