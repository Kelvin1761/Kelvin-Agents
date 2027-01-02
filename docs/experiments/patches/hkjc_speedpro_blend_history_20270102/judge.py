#!/usr/bin/env python3
"""EXP-20270102-24 判官（本機）。規則見實驗記錄，登記之後唔准改。

    judge.py <結果>/pred.csv --pack <pack 資料夾> --root <HK_Racing> --out <判決.json>
    judge.py --fake --out <scratch>/fake.json          # 假資料行一次，唔讀任何真結果

任何輸入讀唔到或者壞咗就停；判決檔原子寫入、只寫一次、先存後印；最後一行「判決：…」。
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import itertools
import json
import math
import os
import re
import sys
import tempfile
from pathlib import Path

import numpy as np

REPO = Path(os.environ.get('WC_REPO_ROOT') or Path(__file__).resolve().parents[4])
HERE = REPO / 'docs/experiments/patches/hkjc_speedpro_blend_history_20270102'
for p in (str(HERE), str(REPO / '.agents/skills/shared_racing'), str(REPO / '.agents/skills/shared_racing/scripts')):
    sys.path.insert(0, p)
import build  # noqa: E402  同打包同一套路徑、賽日清單、截點
from build import B, live, monitor, paper  # noqa: E402

W = 0.0558                                   # 凍結幅度（EXP-20270102-11）
IN_SAMPLE = (dt.date(2026, 10, 14), dt.date(2026, 11, 8))
MAIN_HISTORY = (dt.date(2026, 11, 11), dt.date(2026, 12, 20))
SEALED = (dt.date(2026, 12, 23), dt.date(2027, 1, 1))
SEALED_DAYS = ['2026-12-23', '2026-12-26', '2026-12-29', '2027-01-01']     # 已知四個賽日，少一個就停
BOOT, SEED = 10000, 0


# ---------------------------------------------------------------- 統計

def loss(u, pos, k):
    """頭 k 名 Plackett-Luce 損失；平頭 = 所有同名次先後次序（截到頭 k 名、去重）嘅機率相加。"""
    placed = [i for i in np.argsort(pos, kind='stable') if pos[i] <= k]
    groups = [[i for i in placed if pos[i] == v] for v in sorted({pos[i] for i in placed})]
    seqs = {tuple(itertools.chain(*c))[:k] for c in itertools.product(*(itertools.permutations(g) for g in groups))}
    total = -math.inf
    for s in seqs:
        left, lp = np.ones(len(u), bool), 0.0
        for i in s:
            v = u[left]
            m = v.max()
            lp += u[i] - m - math.log(np.exp(v - m).sum())
            left[i] = False
        total = np.logaddexp(total, lp)
    return -total


def boot(days, d):
    """賽日配對 bootstrap（抽中賽日損失總和 ÷ 場數總和），同 EXP-11。"""
    keys = sorted(set(days))
    ix = {x: i for i, x in enumerate(keys)}
    s, c = np.zeros(len(keys)), np.zeros(len(keys))
    for day, v in zip(days, d):
        s[ix[day]] += v
        c[ix[day]] += 1
    g = np.random.default_rng(SEED).integers(0, len(keys), (BOOT, len(keys)))
    b = s[g].sum(1) / c[g].sum(1)
    return [float(np.mean(d)), float(np.quantile(b, .025)), float(np.quantile(b, .975))]


def zscore(diff):
    d = np.array([np.nan if v is None else v for v in diff], float)
    ok = ~np.isnan(d)
    sd = d[ok].std() if ok.any() else 0.0
    return np.where(ok, (d - d[ok].mean()) / sd, 0.0) if sd > 0 else np.zeros(len(d))


def scores(r, P):
    """正式混合分（試閘足額加返，同 model_blend.apply）＋ arm。"""
    p = np.clip(r['p'], P['clip'], 1 - P['clip'])
    u0 = P['a'] * (r['raw'] - r['t']) / 10 + P['b'] * np.log(p / (1 - p)) + P['beta0'] * r['t'] / 10
    return u0, u0 + W * r['z']


def hits(rs, us):
    from eval_metrics import race_metrics
    gold = good = 0
    for r, u in zip(rs, us):
        order = [r['n'][i] for i in np.lexsort((r['n'], -u))]
        m = race_metrics(order, [n for n, q in zip(r['n'], r['pos']) if q <= 3], actual_pos=dict(zip(r['n'], r['pos'])))
        gold += m['gold']
        good += m['good_positional']
    return {'gold': gold, 'good_top2_both_placed': good}


def summarise(rs, P, market=True):
    if not rs:
        return None
    days = [r['day'] for r in rs]
    u = [scores(r, P) for r in rs]
    out = {'races': len(rs), 'days': len(set(days))}
    for k, name in ((3, 'top3_pl'), (1, 'win_nll')):
        out[name] = boot(days, [loss(b, r['pos'], k) - loss(a, r['pos'], k) for (a, b), r in zip(u, rs)])
    out['control'], out['arm'] = hits(rs, [a for a, _ in u]), hits(rs, [b for _, b in u])
    mk = [(r, a, b) for r, (a, b) in zip(rs, u) if market and r.get('q') is not None]
    if mk:
        g0 = [loss(a, r['pos'], 1) - loss(np.log(r['q']), r['pos'], 1) for r, a, _ in mk]
        g1 = [loss(b, r['pos'], 1) - loss(np.log(r['q']), r['pos'], 1) for r, _, b in mk]
        out['market_gap'] = {'races': len(mk), 'control': float(np.mean(g0)), 'arm': float(np.mean(g1)),
                             'change': boot([r['day'] for r, _, _ in mk], [y - x for x, y in zip(g0, g1)])}
    return out


def ruling(s):
    lo, hi = s['top3_pl'][1:]
    if hi < 0:
        return '判決：值得再驗（頭三 PL 95% CI 上界 < 0；可以提議試上線，仍要獨立覆核、標籤、撤回監察同 Kelvin 決定）'
    if lo > 0:
        return '判決：REJECT（明顯變差）'
    return '判決：樣本分唔到'


# ---------------------------------------------------------------- 真資料

def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8'), object_pairs_hook=paper.no_duplicates)


def results_of(meeting):
    """{場次: 原始賽果紀錄}；讀唔到、壞 JSON、重複鍵就停。逐場核對喺 field()。"""
    return {str(race): data for race, data in read_json(monitor._results_file(meeting)).items()}


def field(meeting, race, horses, result):
    """→ (出賽馬號, {馬號: 名次})；唔合格拋 ValueError。
    同 hkjc_model_blend_forward._race 一套：正式確認、馬匹身份（後備頂同號 = 拒）、無馬號退出行、頭三完整。"""
    import hkjc_model_blend_forward as F
    from eval_metrics import complete_top_three
    from hkjc_result_position import is_confirmed_race, result_position, validate_horse_identities
    if not is_confirmed_race(result, meeting.name[:10], meeting.name[11:], race):
        raise ValueError('賽果未確認、暫定或者名次唔連貫')
    rows = result['results']
    validate_horse_identities(rows, horses)
    positions = F._positions(rows, horses)
    withdrawn = {n for n, q in positions.items() if q in {'退出', 'W'} or q.startswith(('WV', 'WX'))}
    starters = set(positions) - withdrawn
    if starters != set(horses):                                  # 快照之後有馬退出 → 成場剔走（登記第 4 條）
        raise ValueError(f'快照出賽馬同賽果唔一樣（差 {sorted(starters ^ set(horses), key=str)}）')
    if any(not positions[n].strip('-') for n in starters):       # 空白或者 "---"：分唔到退出定未跑完
        raise ValueError('有出賽馬冇名次')
    numeric = {n: q for n in starters if (q := result_position(positions[n])) is not None}
    if not complete_top_three([{'horse_no': n, 'placing': q, 'pos_text': positions[n]} for n, q in numeric.items()]):
        raise ValueError('頭三唔齊')
    return sorted(starters, key=int), {n: numeric.get(n, 99) for n in starters}   # 冇跑完 = 99，留喺風險集


def market_index():
    import market_ruler as M
    idx, dup = {}, set()
    for (d, _venue, race, pos), o in M.hkjc_odds().items():   # 香港一日一個場地：唔靠場地字樣
        k = (d, race, pos)
        dup.add(k) if k in idx else None
        idx[k] = o
    return {k: v for k, v in idx.items() if k not in dup}


def assemble(meeting, race, horses, p, seg, results, odds):
    """→ (場 dict, None) 或者 (None, 剔走原因)。"""
    import hkjc_forward_tracker as T
    if results.get(race) is None:
        return None, '冇賽果'
    try:
        nums, placing = field(meeting, race, horses, results[race])
    except ValueError as exc:
        return None, f'賽果唔合格：{exc}'
    pos = np.array([placing[n] for n in nums])
    before = len(T._READ_FAILURES)
    snap = T.speedpro_pre_race_snapshot(build_root, meeting.name)
    if len(T._READ_FAILURES) > before:                           # 上游將 I/O 錯記低後回 None：停，唔當冇快照
        raise SystemExit(f'{meeting.name} R{race}：SpeedPro 快照讀取失敗 {T._READ_FAILURES[-1]}')
    sp = snap / f'sg_race_{race}.json' if snap else None
    if not sp or not sp.is_file():
        return None, '冇賽前 SpeedPro 快照'
    payload = read_json(sp)
    payload = payload.get('zh-hk') or payload.get('en-us') or payload
    by = {str(int(x['runnernumber'])): x for x in payload.get('SpeedPRO', []) if str(x.get('runnernumber', '')).isdigit()}

    def num(v):
        try:
            return float(v)
        except (TypeError, ValueError):
            return None
    auto = [horses[n]['python_auto'] for n in nums]
    day = meeting.name[:10]
    r = dict(day=day, meeting=meeting.name, race=race, seg=seg, n=[int(n) for n in nums], pos=pos,
             raw=np.array([float(a['ability_score_raw']) - float(a.get('model_blend_delta') or 0) for a in auto]),
             t=np.array([float(a.get('trial_score_delta') or 0) for a in auto]),
             p=np.array([float(p[n]) for n in nums]),
             z=zscore([num((by.get(n) or {}).get('speedproenergydifference')) for n in nums]))
    got = [odds.get((day, int(race), int(x))) for x in pos]
    if all(v and v > 1 for v in got):
        q = 1 / np.array(got, float)
        r['q'] = q / q.sum()
    return r, None


def packed_rows(pack):
    with pack.open(encoding='utf-8', newline='') as f:
        return {(r['date'], str(int(r['race'])), str(int(r['n']))) for r in csv.DictReader(f)}


def read_preds(a, pack, doc, frozen):
    meta = read_json(a.pred.with_name('pred_meta.json'))
    checks = {'包雜湊': build.sha(pack) == doc['pack_sha256'] == meta['input_sha256'],
              '凍結模型': build.sha(paper.FROZEN) == doc['frozen_sha256'],
              '預測雜湊': build.sha(a.pred) == meta['output_sha256'],
              '雲端檔': meta['cloud_sha256'] == frozen['cloud_sha256'],
              '訓練表': meta['training_sha256'] == [frozen['training_sha256'][f'features_{i}.csv'] for i in range(3)],
              '模型': meta['model'] == frozen['model'], '重複一致': meta['repeat_identical'] is True,
              'colab.py': meta['script_sha256'] in build.colab_job.D37_SCRIPT_SHA256}
    if not all(checks.values()):
        raise SystemExit('預測來源核唔到：' + '、'.join(k for k, v in checks.items() if not v))
    preds = {}
    with a.pred.open(encoding='utf-8', newline='') as f:
        reader = csv.DictReader(f)
        if reader.fieldnames != ['date', 'race', 'n', 'p']:
            raise SystemExit('pred.csv 欄位唔對')
        for row in reader:
            slot = preds.setdefault(row['date'], {}).setdefault(str(int(row['race'])), {})
            if str(int(row['n'])) in slot or not 0 <= float(row['p']) <= 1:
                raise SystemExit('pred.csv 重複或者機率無效')
            slot[str(int(row['n']))] = float(row['p'])
    if packed_rows(pack) != {(d, r, n) for d, rs in preds.items() for r, hs in rs.items() for n in hs}:
        raise SystemExit('pred.csv 同包嘅馬匹唔一樣')
    return preds


def history_segment(a, frozen, odds, excluded):
    pack = a.pack / build.colab_job.D37_PACK_NAME
    doc = read_json(a.pack / 'pack_manifest.json')
    if a.check:                                                  # 資格核對：冇真機率，填常數，只為行同一條剔走路徑
        if build.sha(pack) != doc['pack_sha256']:
            raise SystemExit('包雜湊唔對')
        preds = {}
        for d, r, n in packed_rows(pack):
            preds.setdefault(d, {}).setdefault(r, {})[n] = .3
    else:
        preds = read_preds(a, pack, doc, frozen)
    listed = set(doc['meetings']) | {x['meeting'] for x in doc['excluded']}
    for m in build.meetings(a.root, IN_SAMPLE[0], MAIN_HISTORY[1]):
        if m.name not in listed:
            raise SystemExit(f'{m.name} 唔喺打包紀錄（包同資料根唔夾）')
    excluded += [{'race': x['meeting'], 'reason': '打包剔走：' + x['reason']} for x in doc['excluded']]
    races = []
    for name, info in doc['meetings'].items():
        meeting = a.root / name
        snap, _, _ = build.prerace_snapshot(meeting)             # 經 wongchoi_paths 搵（本機或者外置碟）；離線／壞 = 停
        if snap.name != info['snapshot_name']:
            raise SystemExit(f'{name}：賽前快照同打包嗰陣唔係同一份（{snap.name} ≠ {info["snapshot_name"]}）')
        logic = {}
        for fname, want in info['logic_sha256'].items():
            if build.sha(snap / fname) != want:
                raise SystemExit(f'{name} {fname} 同打包嗰陣唔一樣')
            logic[re.fullmatch(r'Race_(\d+)_Logic\.json', fname)[1]] = read_json(snap / fname)['horses']
        manifest = info['prepare']
        day = manifest['date']
        blend = live.build(manifest, preds[day], logic, dt.datetime.fromisoformat(info['snapshot_created']))   # 同正式一樣核對
        seg = 'in_sample' if dt.date.fromisoformat(day) <= IN_SAMPLE[1] else 'main' if dt.date.fromisoformat(day) >= MAIN_HISTORY[0] else 'gap'
        results = results_of(meeting)
        with tempfile.TemporaryDirectory(prefix='d37j-') as t:
            live.write_atomic(Path(t) / B.FILE_NAME, blend)
            for race, horses in sorted(logic.items(), key=lambda x: int(x[0])):
                scored = {k: h for k, h in horses.items() if isinstance(h, dict)}
                try:                                             # 檔係頭先自己寫嘅；ValueError＝合資格核對（賽前、名單、指紋）
                    p = B._load(Path(t), {'race_date': day, 'race_number': race}, scored)
                except ValueError as exc:
                    excluded.append({'race': f'{name} R{race}', 'reason': f'新模型機率唔合格：{exc}'})
                    continue
                r, why = assemble(meeting, race, scored, {str(k): v for k, v in p.items()}, seg, results, odds)
                races.append(r) if r else excluded.append({'race': f'{name} R{race}', 'reason': why})
    return races


def sealed_segment(a, odds, excluded):
    races = []
    found = build.meetings(a.root, *SEALED)
    if [m.name[:10] for m in found] != SEALED_DAYS:
        raise SystemExit(f'封存賽日唔齊：{[m.name for m in found]}')
    for meeting in found:
        snap, _ = monitor._prerace_snapshot(meeting)        # 冇或者雜湊唔對 = 拋，停
        results = results_of(meeting)
        for path in sorted(snap.glob('Race_*_Logic.json'), key=lambda p: int(p.name.split('_')[1])):
            race = path.name.split('_')[1]
            logic = read_json(path)
            scored = {k: h for k, h in (logic.get('horses') or {}).items() if isinstance(h, dict)}
            if (logic.get('python_auto_model_blend') or {}).get('applied') is not True:
                excluded.append({'race': f'{meeting.name} R{race}', 'reason': '賽前快照混合唔係 applied'})
                continue
            # 讀快照內已核雜湊、當晚真係發布咗嘅 model_blend_p（同 hkjc_trial_model_feed.rankings），唔讀活目錄可變嘅 Model_Blend.json
            p = {}
            for k, h in scored.items():
                v = (h.get('python_auto') or {}).get('model_blend_p')
                if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v <= 1:   # NaN 亦過唔到
                    raise SystemExit(f'{meeting.name} R{race}：封存快照寫 applied，但 {k} 號馬冇有效 model_blend_p')
                p[str(k)] = float(v)
            r, why = assemble(meeting, race, scored, p, 'main', results, odds)
            races.append(r) if r else excluded.append({'race': f'{meeting.name} R{race}', 'reason': why})
    return races


# ---------------------------------------------------------------- 假資料

def fake():
    rng = np.random.default_rng(1)
    races = []
    for i in range(80):
        k = int(rng.integers(6, 15))
        pos = rng.permutation(k) + 1
        pos[pos == 2] = 1 if i % 20 == 0 else 2                  # 間中平頭
        races.append(dict(day=f'2026-11-{11 + i // 8:02d}', meeting=f'fake{i // 8}', race=str(i % 8 + 1), seg='main' if i >= 16 else 'in_sample',
                          n=list(range(1, k + 1)), pos=pos, raw=rng.normal(60, 8, k), t=np.where(rng.random(k) < .2, rng.normal(0, 2, k), 0.0),
                          p=rng.uniform(.05, .6, k), z=zscore(list(rng.normal(0, 1, k))), q=rng.dirichlet(np.ones(k))))
    return races


# ---------------------------------------------------------------- 主程式

def main(argv=None):
    global build_root
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('pred', type=Path, nargs='?')
    ap.add_argument('--pack', type=Path)
    ap.add_argument('--root', type=Path)
    ap.add_argument('--out', type=Path, required=True)
    ap.add_argument('--fake', action='store_true')
    ap.add_argument('--check', action='store_true', help='只核資格同剔走名單，唔計分；寫去 --out 畀人手核實')
    ap.add_argument('--approved', type=Path, help='人手核實過嘅 --check 輸出；剔走名單要一模一樣先計分')
    a = ap.parse_args(argv)
    if a.out.exists():
        raise SystemExit('判決檔已經存在：唔准重判')
    P = B.frozen()
    excluded = []
    if a.fake:
        races = fake()
    else:
        if not (a.pack and a.root) or not a.check and not (a.pred and a.approved):
            ap.error('真判要 pred.csv、--pack、--root、--approved；--check 要 --pack、--root')
        build_root = a.root
        frozen = json.loads(paper.FROZEN.read_text())
        odds = market_index()
        races = history_segment(a, frozen, odds, excluded) + sealed_segment(a, odds, excluded)
        listing = {'experiment': 'EXP-20270102-24', 'pack_sha256': build.sha(a.pack / build.colab_job.D37_PACK_NAME),
                   'eligible': sorted(f"{r['meeting']} R{r['race']} {r['seg']}" for r in races), 'excluded': excluded}
        if a.check:
            if not paper.write_once(a.out, listing):
                raise SystemExit('核對檔已經存在')
            for x in excluded:
                print('剔走：', x['race'], x['reason'])
            print({s: sum(r['seg'] == s for r in races) for s in ('in_sample', 'main', 'gap')}, '剔走', len(excluded))
            return
        if read_json(a.approved) != listing:
            raise SystemExit('合資格或者剔走名單同人手核實過嗰份唔一樣：停，未計任何分')
    main_rs = [r for r in races if r['seg'] == 'main']
    if not main_rs:
        raise SystemExit('主判冇合資格場次')
    s_main = summarise(main_rs, P)
    s_in = summarise([r for r in races if r['seg'] == 'in_sample'], P, market=False)
    verdict = ruling(s_main) + ('（假資料，唔係結果）' if a.fake else '')
    detail = []
    for r in races:
        u0, u1 = scores(r, P)
        detail.append({'race': f"{r['meeting']} R{r['race']}", 'seg': r['seg'], 'horses': [
            dict(n=n, pos=int(q), raw=round(float(x), 4), trial=round(float(t), 4), p=round(float(p), 6), z=round(float(z), 4),
                 control=round(float(c), 5), arm=round(float(m), 5))
            for n, q, x, t, p, z, c, m in zip(r['n'], r['pos'], r['raw'], r['t'], r['p'], r['z'], u0, u1)]})
    doc = {'experiment': 'EXP-20270102-24', 'fake': a.fake, 'w': W, 'blend_params': P, 'main': s_main,
           'in_sample_description': s_in, 'excluded': excluded, 'verdict': verdict, 'races': detail}
    if not paper.write_once(a.out, doc):                      # 先存（原子、只寫一次）後印
        raise SystemExit('判決檔已經存在：唔准重判')

    print('每場最終分：對照 = a·(raw−試閘)/10 + b·logit(p) + β0·試閘/10（試閘足額加返）；arm = 對照 + 0.0558·z'
          f"（a {P['a']:.4f}、b {P['b']:.4f}、β0 {P['beta0']:.4f}）")
    for r, d in zip(races, detail):
        tr = [h for h in d['horses'] if h['trial']]
        print(f"  {d['race']}［{r['seg']}］{len(r['n'])} 匹；試閘足額加返 {len(tr)} 匹（β0·試閘/10 合共 {P['beta0'] * sum(h['trial'] for h in tr) / 10:+.4f}）；"
              f"z 非零 {int((r['z'] != 0).sum())} 匹；市場價{'有' if r.get('q') is not None else '冇'}")
    for x in excluded:
        print('  剔走（要人手核實）：', x['race'], x['reason'])
    fmt = lambda v: f'{v[0]:+.5f} [{v[1]:+.5f}, {v[2]:+.5f}]'
    if s_in:
        print(f"\n樣本內描述（10-14～11-08，幅度喺呢度擬合，唔入判決）：{s_in['races']} 場 Δ頭三 PL {fmt(s_in['top3_pl'])}")
    print(f"\n主判：{s_main['races']} 場、{s_main['days']} 個賽日（唔係獨立證據：引擎層已用過）")
    print(f"  Δ頭三 PL（arm − 對照，每場）{fmt(s_main['top3_pl'])}")
    print(f"  Δ獨贏 nll {fmt(s_main['win_nll'])}")
    print(f"  Gold／頭兩揀都入位：對照 {s_main['control']['gold']}／{s_main['control']['good_top2_both_placed']} → "
          f"arm {s_main['arm']['gold']}／{s_main['arm']['good_top2_both_placed']}")
    if s_main.get('market_gap'):
        g = s_main['market_gap']
        print(f"  同市場差距（獨贏 nll 模型 − 市場，{g['races']} 場）：對照 {g['control']:+.5f} → arm {g['arm']:+.5f}，變化 {fmt(g['change'])}")
    print(f'判決檔：{a.out}')
    print(verdict)
    return 0


build_root = None

if __name__ == '__main__':
    raise SystemExit(main())
