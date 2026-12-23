#!/usr/bin/env python3
"""EXP-20261223-10 holdout 確認（只可以開一次）。

  preflight  只睇 baseline、排位表、試閘覆蓋；唔計候選、唔印任何賽果指標
  rehearse   用 dev 最後一季扮確認窗，行晒同一條路（證明判決碼同比較器一致）
  open       寫低開封標記先計；已有標記就拒絕
"""
import collections, datetime, hashlib, json, re, subprocess, sys
from pathlib import Path

import numpy as np

import final
import parse

W = Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/hkjc-surface-credit-20261222'); H = W / 'current-main'; OUT = W / 'trialtxt/final'
REPO = Path('/private/tmp/wc-r2base'); REPLAY = Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/hkjc-history/replay_all'); PAGES = REPLAY.parent / 'raw/trials'
TABLE = Path.home() / 'WongChoiData/Wong Choi Horse Race Analysis/HK_Racing/HKJC_Sections/barrier_trials.json'
HERE = Path(__file__).resolve().parent; FROZEN = HERE / 'frozen_final.json'; EXPECT = HERE / 'holdout_expect.json'; MARK = HERE / 'HOLDOUT_OPENED.json'
sys.path[:0] = [str(REPO / '.agents/skills/hkjc_racing/hkjc_reflector/scripts'), str(REPO / '.agents/skills/shared_racing/scripts')]
import hkjc_replay_compare_v5 as cmp  # noqa: E402
import market_ruler  # noqa: E402

BASES = [H / 'main-2024.jsonl', H / 'main-2025.jsonl']; LO, HI = '2024-09-01', '2026-07-31'
sha = lambda p: hashlib.sha256(Path(p).read_bytes()).hexdigest()
code_sha = lambda: {f: sha(HERE / f) for f in ('final.py', 'confirm.py', 'parse.py', 'run.py', 'fit.py', 'frozen_final.json')}


def preflight():
    rows = [json.loads(l) for p in BASES for l in open(p)]; have = {(r['meeting'], int(r['race'])) for r in rows if 'horses' in r}
    cards = {(d.name, int(re.search(r'Race (\d+) ', c.name).group(1))) for d in REPLAY.iterdir() if LO <= d.name[:10] <= HI for c in d.glob('* Race * 排位表.md')}
    trials = collections.defaultdict(list)
    for t in parse.load(PAGES, HI):
        trials[t['code']].append(t)
    x = final.load(BASES, REPLAY, trials); cov = collections.defaultdict(lambda: [0, 0])
    tab = json.load(open(TABLE))['trials']; tf = final.figures(tab, HI)
    miss = sum((c, t['day']) not in tf for r in x for t, c in zip(r['trial'], r['codes']) if t)
    for r in x:
        cov[r['date'][:7]][0] += sum(t is not None for t in r['trial']); cov[r['date'][:7]][1] += len(r['horses'])
    e = {'races': len(have), 'days': len({r['date'] for r in x}), 'horses': sum(len(r['horses']) for r in x), 'with_trial': sum(v[0] for v in cov.values()), 'trial_no_time': miss,
         'cards_without_replay': sorted(map(list, cards - have)), 'replay_without_card': sorted(map(list, have - cards)), 'coverage': {k: round(a / b, 3) for k, (a, b) in sorted(cov.items())},
         'sha256': {str(p): sha(p) for p in [*BASES, H / 'main-dev.jsonl', TABLE]}, 'code': code_sha()}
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
    pb, pc = cmp.fit([B[k] for k in dev]), cmp.fit([C[k] for k in dev]); odds = market_ruler.hkjc_odds(); rows = []
    for k in sorted(B):
        b, c = B[k], C[k]
        if not (lo <= b['date'] <= hi and sum(1 for h in b['horses'] if h['pos'] and h['pos'] <= 3) >= 3):
            continue
        lb, n = cmp.ll(b, pb); lc, _ = cmp.ll(c, pc); pos = {h['n']: h['pos'] for h in b['horses'] if h['pos']}
        hit = lambda p: (lambda q: (int(pos[q[0]] == 1), sum(pos[i] <= 3 for i in q)))([i for i in p if i in pos][:2])
        v = str(b.get('venue') or ''); sp = {i: odds.get((b['date'], v.replace('AWT', ''), int(b["race"]), int(pos[i]))) for i in pos}
        ok = {i: s for i, s in sp.items() if s}; low = [i for i, s in ok.items() if s == min(ok.values())] if len(ok) == len(pos) else []
        first = [i for i in b['picks'] if i in pos][0]
        rows.append(dict(day=b['date'], d=lc - lb, n=n, win=hit(c['picks'])[0] - hit(b['picks'])[0], top=hit(c['picks'])[1] - hit(b['picks'])[1],
                         g={'全部': True, '原首選係最低 SP': first in low, '原首選係唯一最低 SP': low == [first], '冇初出馬': not any(h['debut'] for h in b['horses']), '第五班': klass(b) == '第五班',
                            '泥地': bool(b.get('awt')), '跑馬地': '跑馬地' in v, '沙田草地': '沙田' in v and not b.get('awt')}))
    return rows


def klass(r):
    root = REPLAY / r['meeting']; card, = root.glob(f'* Race {r["race"]} 排位表.md')
    m = re.search(r'^班次: *(.+)$', card.read_text(encoding='utf-8')[:600], re.M); return m.group(1).strip() if m else ''


def boot(rows, f, q, n=10000):
    days = sorted({r['day'] for r in rows}); ix = {d: i for i, d in enumerate(days)}; a = np.zeros((len(days), 2))
    for r in rows:
        a[ix[r['day']]] += f(r)
    s = a[np.random.default_rng(20261223).integers(0, len(days), (n, len(days)))].sum(1); return a.sum(0), np.percentile(s[:, 0] / s[:, 1], q)


def report(rows):
    t, (l1, l2, h2, h1) = boot(rows, lambda r: (r['d'], r['n']), [1.25, 2.5, 97.5, 98.75]); d = t[0] / t[1]
    print(f'主指標 Δlog-loss {d:.5f}｜95% [{l2:.5f}, {h2:.5f}]｜97.5%（Bonferroni k=2）[{l1:.5f}, {h1:.5f}] → {"過" if h1 < 0 else "唔過"}')
    for g in rows[0]['g']:
        s = [r for r in rows if r['g'][g]]
        if s:
            k = len(s) ; out = []
            for f in ('win', 'top'):
                tt, c = boot(s, lambda r: (r[f], 1), [2.5, 97.5]); out.append(f'{int(tt[0]):+d} [{c[0] * k:+.0f}, {c[1] * k:+.0f}]')
            print(f'  {g} {k} 場：首選贏 {out[0]}｜頭二入位 {out[1]}')
    return d, h1


def compare(b, c, w):
    p = subprocess.run([sys.executable, str(REPO / '.agents/skills/hkjc_racing/hkjc_reflector/scripts/hkjc_replay_compare_v5.py'), str(b), str(c), '--window', w, '--null', '200'], capture_output=True, encoding='utf-8')
    if p.returncode:
        raise RuntimeError(p.stderr[-800:])
    return p.stdout


def main():
    m = sys.argv[1]
    if m == 'preflight':
        return preflight()
    if m == 'rehearse':
        rows = judge(OUT / 'base_dev.jsonl', OUT / 'walk_dev.jsonl', '2023-09-01', '2024-07-31', '2023-07-31'); print(len(rows), '場（dev 最後一季扮演）'); return report(rows)
    e = json.load(open(EXPECT))
    if MARK.exists():
        raise SystemExit('holdout 已經開過，拒絕再開')
    if e['code'] != code_sha() or any(sha(p) != s for p, s in e['sha256'].items()):
        raise SystemExit('code 或輸入同 preflight 登記唔同，停')
    if json.load(open(FROZEN))['base_sha256'] != [e['sha256'][str(H / 'main-dev.jsonl')]]:
        raise SystemExit('凍結係數唔係由登記嘅 dev 基準擬合')
    MARK.write_text(json.dumps({'opened_at': datetime.datetime.now().astimezone().isoformat(), 'expect_sha256': sha(EXPECT)}) + '\n')
    subprocess.run([sys.executable, str(HERE / 'final.py'), 'holdout', '--pages', str(PAGES), '--table', str(TABLE), '--corpus', str(REPLAY), '--out', str(OUT), '--frozen', str(FROZEN), '--base', *map(str, BASES)], check=True)
    n = sum(LO <= json.loads(l)['date'] <= HI for l in open(OUT / 'cand_all.jsonl'))
    if n != e['races']:
        raise SystemExit(f'候選 {n} 場 ≠ 登記 {e["races"]} 場')
    txt = compare(OUT / 'base_all.jsonl', OUT / 'cand_all.jsonl', 'holdout'); print(txt)
    d, hi = report(judge(OUT / 'base_all.jsonl', OUT / 'cand_all.jsonl', LO, HI, cmp.WIN['dev'][1]))
    if abs(d - float(re.search(r'Δlog-loss（每匹）([+-][\d.]+)', txt).group(1))) > 2e-5:
        raise SystemExit('兩個判決碼唔一致')
    print('最終判決：', 'PASS' if hi < 0 and 'v5.2 判決：PASS' in txt else 'REJECT')
    mr = subprocess.run([sys.executable, str(REPO / '.agents/skills/shared_racing/scripts/market_ruler.py'), '--platform', 'hkjc', '--window', 'holdout', str(OUT / 'base_all.jsonl'), str(OUT / 'cand_all.jsonl')], capture_output=True, encoding='utf-8'); print(mr.stdout[-900:], mr.stderr[-300:])


if __name__ == '__main__':
    main()
