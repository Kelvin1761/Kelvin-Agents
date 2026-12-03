"""EXP-20261203-01 修訂 3 第 3a 步：殘差核查（只量度，唔改 live code，唔用 holdout）。

Re-run from repo root:
  PATH="/usr/bin:$PATH" PYTHONDONTWRITEBYTECODE=1 python3 docs/experiments/patches/nba_m3_study/residual.py
同一 dev 母體、同一套事件／角色／對照定義（study.py）。每個受試球員場次加兩個賽前分鐘預測：
  M2 = 凍結 coef_p1.json（P1，23 個係數；特徵 = nba_minutes.feature_vector_m2）
  v2 = nba_minutes_v2/min_coef2.json 'shrink+rest+spread+role+pool_prev'（20 個係數；nba_minutes.feature_vector）
特徵由 min_corpus_m2.build（as-of，只用當日之前比賽）重算。輸出 .scratch/m3_study/residual.md + residual.json。
"""
from __future__ import annotations

import importlib.util
import json
import pickle
import subprocess
import sys
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
PATCHES = HERE.parent
NBA = ROOT / '.agents/skills/nba'
OUT = ROOT / '.scratch/m3_study'


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


study = _load('m3_study', HERE / 'study.py')
sys.path.insert(0, str(NBA))
import nba_minutes as NM  # noqa: E402

M2_COEF = json.loads((PATCHES / 'nba_minutes_m2/coef_p1.json').read_text())['P1']
V2_COEF = json.loads((PATCHES / 'nba_minutes_v2/min_coef2.json').read_text())['shrink+rest+spread+role+pool_prev']
HL_MIN = 15.0  # M2/v2 fitted population: base >= 15 minutes, spread present, >= 5 games

CELLS = [('abs_inj', role, ph) for role in ('板凳', '接手人', '原正選') for ph in ('1', '2', '3+')] + \
        [('abs_inj_single_pooled', role, 'all') for role in ('板凳', '接手人', '原正選')] + \
        [('multi_abs', role, 'all') for role in ('板凳', '接手人', '原正選')] + \
        [('ret', '本人', '1'), ('ret', '本人', '2-3')]


# ----------------------------------------------------------------------------- predictions

def feat_dict(r):
    return {'m_hl': r['m_hl'], 'm_season': r['m_season'], 'm_l10': r['m_l10'], 'm_last': r['m_last'],
            'games': r['n'], 'started_prev': r['started_prev'], 'start_share': r['start_share'],
            'rest': r['rest'], 'gap_last': r['gap_last'], 'missed_prev': r['missed_prev'],
            'pool_prev': r['pool_prev']}


def predict(r):
    """(M2 minutes, v2 minutes) for one corpus row, unclipped (as in the fitting scripts)."""
    f = feat_dict(r)
    fav = bool(r['is_fav'])
    v2 = NM.feature_vector(f, r['spread'], fav)
    m2 = NM.feature_vector_m2(f, r['spread'], fav, r['pool_persist'])
    return (sum(c * v for c, v in zip(M2_COEF, m2)), sum(c * v for c, v in zip(V2_COEF, v2)))


def corpus_index(rows):
    return {(r['gid'], r['pid']): r for r in rows if r['m_hl'] >= HL_MIN and r['spread'] is not None}


# ----------------------------------------------------------------------------- S per-minute rate

def s_per_minute(tl, row, stat):
    """S formula (nba_engine/model.py season_fit) per-minute rate for this player before this game.
    Uses only the player's earlier same-team games of the same season (no previous-season weights; neutral
    opponent factor), so it is the 'rate' part of mu = minutes x per_minute x opponent_factor."""
    from nba_engine import model  # type: ignore
    abbr, pid, k = row['abbr'], row['pid'], row['k']
    gs = tl.teams[abbr]
    prior = tl.prior(abbr, pid, k)[::-1]  # newest first
    cols = {f: [] for f in model.LOG_FIELDS}
    dates = []
    for a in prior:
        g = gs[a[0]]
        pr = g['players'][pid]
        dates.append(g['day'].isoformat())
        for f, key in (('MIN', 'min'), ('PTS', 'pts'), ('REB', 'reb'), ('AST', 'ast'), ('FG3M', 'fg3m'), ('FGA', 'fga'),
                       ('FG3A', 'fg3a'), ('FTA', 'fta'), ('FGM', 'fgm'), ('FTM', 'ftm')):
            cols[f].append(pr[key])
    log = {'dates': dates, **cols, 'season_types': ['Regular Season'] * len(dates),
           'seasons': ['2025-26'] * len(dates), 'teams': [abbr] * len(dates)}
    opp = {'status': 'available', 'allowed': {s: [1.0] * 10 for s in model.STATS}, 'league_avg': {s: 1.0 for s in model.STATS}}
    fit = model.season_fit(log, stat, opp, '2025-26', abbr)
    return None if fit is None else fit['per_minute']


# ----------------------------------------------------------------------------- statistics helpers

def day_boot(days, num, den, rng, reps=study.BOOT_REPS):
    import numpy as np
    uniq = sorted(set(days))
    idx = {d: i for i, d in enumerate(uniq)}
    n = np.zeros(len(uniq))
    d_ = np.zeros(len(uniq))
    for dd, a, b in zip(days, num, den):
        n[idx[dd]] += a
        d_[idx[dd]] += b
    counts = rng.multinomial(len(uniq), [1.0 / len(uniq)] * len(uniq), size=reps).astype(float)
    bn, bd = counts @ n, counts @ d_
    with np.errstate(divide='ignore', invalid='ignore'):
        est = np.where(bd > 0, bn / bd, np.nan)
    return est[~np.isnan(est)]


def summarize(sub, resid_key, rng, fold_edges):
    """sub: rows with 'day','spell', and resid_key (residual per row; weight 1)."""
    import numpy as np
    vals = [r[resid_key] for r in sub]
    mean = sum(vals) / len(vals)
    out = {'player_games': len(sub), 'spells': len({r['spell'] for r in sub}), 'days': len({r['day'] for r in sub}),
           'mean': mean, 'sd': study.stdev(vals), 'p10': study.percentile(vals, 0.1), 'p90': study.percentile(vals, 0.9),
           'ci': None}
    if out['days'] > 1:
        b = day_boot([r['day'] for r in sub], vals, [1.0] * len(vals), rng)
        out['ci'] = [float(np.percentile(b, 2.5)), float(np.percentile(b, 97.5))]
    same = withdata = 0
    dirs = []
    for f in range(4):
        fr = [r[resid_key] for r in sub if study.fold_of(r['day'], fold_edges) == f]
        if len(fr) >= 3:
            withdata += 1
            m = sum(fr) / len(fr)
            dirs.append(round(m, 3))
            same += int(m != 0 and mean != 0 and (m > 0) == (mean > 0))
        else:
            dirs.append(None)
    out.update(folds_same_dir=same, folds_with_data=withdata, fold_means=dirs)
    out['candidate'] = bool(out['ci'] and (out['ci'][0] > 0 or out['ci'][1] < 0)
                            and out['spells'] >= study.MIN_SPELLS and same >= 3)
    return out


# ----------------------------------------------------------------------------- live-consistency check

def live_consistency(explore_corpus, explore_tl, limit=None):
    """Recompute M2/v2 ratios from the historical corpus for 2026-27 player-games the ledger also has."""
    ledger = study.LEDGER
    names = {}
    for abbr, nm in explore_tl.names.items():
        for pid, name in nm.items():
            names[(abbr, study.name_key(name))] = pid
    abbr_of = {}
    for r in explore_corpus:
        abbr_of[r['team']] = r['team']
    # corpus team = canonical abbr; box abbr may differ (GS vs GSW): map both to a pid by name only
    by_name = defaultdict(list)
    for r in explore_corpus:
        if r['m_hl'] >= HL_MIN and r['spread'] is not None:
            by_name[(r['day'], r['pid'])].append(r)
    pid_by_key = defaultdict(set)
    for (abbr, key), pid in names.items():
        pid_by_key[key].add(pid)
    pairs, seen = [], set()
    for path in sorted(ledger.glob('*.jsonl')):
        try:
            us_day = (date.fromisoformat(path.stem) - timedelta(days=1)).isoformat()
        except ValueError:
            continue
        if not '2026-10-01' <= us_day <= '2026-12-02':
            continue
        for line in path.open(encoding='utf-8'):
            if '"minutes_ratio_m2"' not in line:
                continue
            r = json.loads(line)
            if r.get('row_type') != 'model_obs' or r.get('post_tip') \
                    or r.get('late_write') or r.get('minutes_ratio_m2') is None or r.get('target_date') != path.stem:
                continue
            key = study.name_key(r.get('player'))
            for pid in pid_by_key.get(key, ()):
                c = by_name.get((us_day, pid))
                if not c or (us_day, pid) in seen:
                    continue
                seen.add((us_day, pid))
                c = c[0]
                m2, v2 = predict(c)
                clip = lambda x: min(max(x / c['m_hl'], NM.RATIO_CLIP[0]), NM.RATIO_CLIP[1])  # noqa: E731
                pairs.append({'day': us_day, 'pid': pid, 'player': r.get('player'),
                              'ledger_m2': r['minutes_ratio_m2'], 'hist_m2': clip(m2),
                              'ledger_v2': r.get('minutes_ratio'), 'hist_v2': clip(v2),
                              'ledger_pool_persist': r.get('pool_persist'), 'hist_pool_persist': c['pool_persist']})
    def stats(a, b):
        d = [abs(x[a] - x[b]) for x in pairs if x[a] is not None and x[b] is not None]
        if not d:
            return None
        d.sort()
        return {'n': len(d), 'median_abs_diff': d[len(d) // 2], 'p90_abs_diff': d[int(len(d) * .9)], 'max_abs_diff': d[-1],
                'share_within_0.005': sum(x <= 0.005 for x in d) / len(d)}
    persist_equal = sum(1 for x in pairs if (x['ledger_pool_persist'] or 0) == 0 and (x['hist_pool_persist'] or 0) == 0
                        or abs((x['ledger_pool_persist'] or 0) - (x['hist_pool_persist'] or 0)) < 0.5)
    worst = sorted(pairs, key=lambda x: -abs(x['ledger_m2'] - x['hist_m2']))[:5]
    return {'pairs': len(pairs), 'm2_ratio': stats('ledger_m2', 'hist_m2'), 'v2_ratio': stats('ledger_v2', 'hist_v2'),
            'pool_persist_agree': persist_equal,
            'pool_persist_nonzero_ledger': sum(1 for x in pairs if (x['ledger_pool_persist'] or 0) > 0),
            'pool_persist_nonzero_hist': sum(1 for x in pairs if (x['hist_pool_persist'] or 0) > 0),
            'worst5': worst}


# ----------------------------------------------------------------------------- driver

def main():
    import numpy as np
    OUT.mkdir(parents=True, exist_ok=True)
    commit = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
    sys.path.insert(0, str(PATCHES / 'nba_minutes_m2'))
    import min_corpus_m2 as C
    dev_corpus = C.build('2025-26', '02/08/2026')
    explore_corpus = C.build('2026-27', '12/02/2026')
    idx = corpus_index(dev_corpus)
    games, tl = study.build_timeline(study.in_dev)
    rows, excl = study.build_rows(tl)
    fold_edges = study.make_folds([d for d, _ in games])
    joined = []
    for r in rows:
        c = idx.get((r['eid'], r['pid']))
        if c is None:
            continue
        m2, v2 = predict(c)
        r['res_m2'] = r['min'] - m2
        r['res_v2'] = r['min'] - v2
        r['abs_m2'], r['abs_v2'] = abs(r['res_m2']), abs(r['res_v2'])
        r['res_naive'] = r['min'] - c['m_hl']          # base projection (no adjustment) for reference
        r['res_ctrl'] = r['min'] - r['cmin']           # step-1 effect (control matched), for reference
        joined.append(r)
    rng = np.random.default_rng(study.SEED)
    cells = defaultdict(list)
    cover = defaultdict(lambda: [0, 0])
    for r in rows:
        for key in r['keys']:
            cover[key][0] += 1
    for r in joined:
        for key in r['keys']:
            cells[key].append(r)
            cover[key][1] += 1
    results = []
    for key in CELLS:
        sub = cells.get(key, [])
        rec = {'family': key[0], 'role': key[1], 'phase': key[2], 'rows_total': cover[key][0], 'rows_joined': cover[key][1]}
        if sub:
            for name in ('res_m2', 'res_v2', 'res_naive', 'res_ctrl'):
                rec[name] = summarize(sub, name, rng, fold_edges)
            rec['mae_m2'] = sum(r['abs_m2'] for r in sub) / len(sub)
            rec['mae_v2'] = sum(r['abs_v2'] for r in sub) / len(sub)
            rec['m3_candidate'] = rec['res_m2']['candidate']
        results.append(rec)

    # S per-minute rate residual for 接手人 single-absence (also the other roles for context)
    srows = []
    for r in rows:
        if r['keys'][0][0] != 'abs_inj':
            continue
        out = dict(r)
        ok = True
        for stat, key in (('PTS', 'pts'), ('FG3M', 'fg3m')):
            rate = s_per_minute(tl, r, stat)
            if rate is None:
                ok = False
                break
            out['S_' + key] = rate
        if ok:
            srows.append(out)
    s_results = []
    for role in ('接手人', '板凳', '原正選'):
        for phase in ('1', '2', '3+', 'all'):
            sub = [r for r in srows if r['keys'][0][1] == role and (phase == 'all' or r['keys'][0][2] == phase)]
            if not sub:
                continue
            rec = {'role': role, 'phase': phase, 'player_games': len(sub), 'spells': len({r['spell'] for r in sub})}
            for key in ('pts', 'fg3m'):
                num = [r[key] - r['min'] * r['S_' + key] for r in sub]
                den = [r['min'] for r in sub]
                days = [r['day'] for r in sub]
                est = sum(num) / sum(den)
                b = day_boot(days, num, den, rng) if len(set(days)) > 1 else None
                # also the step-1 control-based excess, same rows, for comparison
                cn = [r[key] - r['min'] * r['rate'][key] for r in sub]
                folds = []
                for f in range(4):
                    fr = [(n, d) for n, d, r in zip(num, den, sub) if study.fold_of(r['day'], fold_edges) == f]
                    folds.append(round(sum(a for a, _ in fr) / sum(d for _, d in fr), 4) if len(fr) >= 3 else None)
                same = sum(1 for v in folds if v is not None and est != 0 and (v > 0) == (est > 0))
                ci = [float(np.percentile(b, 2.5)), float(np.percentile(b, 97.5))] if b is not None and len(b) else None
                rec[key] = {'resid_per_min': est, 'ci': ci, 'mean_S_rate': sum(r['S_' + key] * r['min'] for r in sub) / sum(den),
                            'vs_control_excess_per_min': sum(cn) / sum(den), 'fold_means': folds,
                            'folds_same_dir': same, 'folds_with_data': sum(v is not None for v in folds),
                            'candidate': bool(ci and (ci[0] > 0 or ci[1] < 0) and rec['spells'] >= study.MIN_SPELLS and same >= 3)}
            s_results.append(rec)

    live = live_consistency(explore_corpus, study.Timeline([(d, g) for d, g in study.build_timeline(study.in_explore)[0]]))
    result = {'command': 'PATH="/usr/bin:$PATH" PYTHONDONTWRITEBYTECODE=1 python3 docs/experiments/patches/nba_m3_study/residual.py',
              'commit': commit, 'seed': study.SEED, 'boot_reps': study.BOOT_REPS, 'fold_edges': [str(d) for d in fold_edges],
              'coef_files': ['docs/experiments/patches/nba_minutes_m2/coef_p1.json',
                             'docs/experiments/patches/nba_minutes_v2/min_coef2.json'],
              'dev_rows': len(rows), 'dev_rows_joined_to_m2_population': len(joined), 'excluded': excl,
              'cells': results, 's_formula': s_results, 'live_consistency': live}
    (OUT / 'residual.json').write_text(json.dumps(result, indent=2, ensure_ascii=False, default=str) + '\n')
    write_md(result)
    print(json.dumps({k: result[k] for k in ('dev_rows', 'dev_rows_joined_to_m2_population', 'live_consistency')},
                     indent=1, ensure_ascii=False, default=str)[:3000])


def fmt(x, nd=2):
    return '' if x is None else f'{x:.{nd}f}'


def write_md(res):
    L = ['# EXP-20261203-01 修訂 3 第 3a 步：殘差核查（dev，只量度）', '',
         f"- 指令：`{res['command']}`", f"- commit：{res['commit']}；seed {res['seed']}；bootstrap {res['boot_reps']} 次（按日叢集）",
         f"- dev fold 2–4 首日：{res['fold_edges']}", f"- 受試場次 {res['dev_rows']}，其中喺 M2 擬合母體（base ≥15 分鐘＋有讓分）{res['dev_rows_joined_to_m2_population']}",
         '', '殘差 = 實際分鐘 − 預測分鐘（正 = 模型低估）。M2 係凍結 coef_p1（dev 全期擬合，所以全母體殘差約 0、格內係 in-sample）；v2 係 min_coef2（頭 60% dev 擬合）。',
         '「對照差」= 步驟 1 嘅配對效應（同一批場次），「對 base」= 實際 − m_hl（未調整嘅 S 分鐘）。', '',
         '## M3 候選格（M2 殘差 CI 唔跨零、≥10 段、≥3/4 fold 同向）', '']
    cand = [c for c in res['cells'] if c.get('m3_candidate')]
    L += ['| 格 | 段數 | 場次 | M2 殘差 | CI | fold 同向 | v2 殘差 | CI |', '|---|---|---|---|---|---|---|---|']
    for c in cand:
        m, v = c['res_m2'], c['res_v2']
        L.append(f"| {c['family']}/{c['role']}/{c['phase']} | {m['spells']} | {m['player_games']} | {fmt(m['mean'])} | "
                 f"[{fmt(m['ci'][0])}, {fmt(m['ci'][1])}] | {m['folds_same_dir']}/{m['folds_with_data']} | {fmt(v['mean'])} | "
                 f"[{fmt(v['ci'][0])}, {fmt(v['ci'][1])}] |")
    if not cand:
        L.append('| （冇格過關） | | | | | | | |')
    L += ['', '## 全部指定格', '',
          '| 格 | 段數 | 場次(入/總) | M2 殘差 [CI] | fold | v2 殘差 [CI] | 對base | 對照差 | MAE M2/v2 | 候選 |', '|---|---|---|---|---|---|---|---|---|---|']
    for c in res['cells']:
        if 'res_m2' not in c:
            L.append(f"| {c['family']}/{c['role']}/{c['phase']} | 0 | {c['rows_joined']}/{c['rows_total']} | | | | | | | |")
            continue
        m, v = c['res_m2'], c['res_v2']
        ci = lambda s: f"[{fmt(s['ci'][0])}, {fmt(s['ci'][1])}]" if s['ci'] else '[]'  # noqa: E731
        L.append(f"| {c['family']}/{c['role']}/{c['phase']} | {m['spells']} | {c['rows_joined']}/{c['rows_total']} | "
                 f"{fmt(m['mean'])} {ci(m)} | {m['folds_same_dir']}/{m['folds_with_data']} {m['fold_means']} | "
                 f"{fmt(v['mean'])} {ci(v)} | {fmt(c['res_naive']['mean'])} | {fmt(c['res_ctrl']['mean'])} | "
                 f"{fmt(c['mae_m2'])}/{fmt(c['mae_v2'])} | {'Y' if c['m3_candidate'] else ''} |")
    L += ['', '## S 公式每分鐘率 vs 實際（單缺；殘差 = Σ(實際 − 分鐘×S率)/Σ分鐘）', '',
          '| 角色 | 階段 | 段數 | 場次 | PTS 殘差/分 [CI] | 同向 | 對照差/分 | 3PM 殘差/分 [CI] | 同向 | 對照差/分 | 候選(PTS/3PM) |', '|---|---|---|---|---|---|---|---|---|---|---|']
    for s in res['s_formula']:
        p, t = s['pts'], s['fg3m']
        ci = lambda x: f"[{fmt(x['ci'][0], 3)}, {fmt(x['ci'][1], 3)}]" if x['ci'] else '[]'  # noqa: E731
        L.append(f"| {s['role']} | {s['phase']} | {s['spells']} | {s['player_games']} | {fmt(p['resid_per_min'], 3)} {ci(p)} | "
                 f"{p['folds_same_dir']}/{p['folds_with_data']} | {fmt(p['vs_control_excess_per_min'], 3)} | "
                 f"{fmt(t['resid_per_min'], 3)} {ci(t)} | {t['folds_same_dir']}/{t['folds_with_data']} | {fmt(t['vs_control_excess_per_min'], 3)} | "
                 f"{'Y' if p['candidate'] else '-'}/{'Y' if t['candidate'] else '-'} |")
    L += ['', '## 歷史重算 vs live 一致性（今季 ledger 有 minutes_ratio_m2 嘅球員場次）', '', '```',
          json.dumps(res['live_consistency'], indent=2, ensure_ascii=False, default=str), '```', '', ASSUMPTIONS]
    (OUT / 'residual.md').write_text('\n'.join(L) + '\n', encoding='utf-8')


ASSUMPTIONS = """## 假設同不確定

1. 母體 = study.py 嘅 dev 受試球員場次（單缺／多缺／復出），再同 M2 corpus（min_corpus_m2.build('2025-26', to 02/08/2026)，冇碰 holdout）按 (event id, 球員) 配對；
   只留 M2 擬合母體（≥5 場、base m_hl ≥15 分鐘、有讓分）。所以細分鐘嘅板凳被剔走（見「入/總」），結果只代表 ≥15 分鐘 base 球員。
2. M2 corpus 嘅 pool_persist = 上一場冇打嘅 regular 而今場箱面列名 DNP（非教練）；live 用 21:00 Out。歷史版本漏咗「箱面冇列名」嘅缺陣，所以歷史 pool_persist 會偏低（見一致性檢查）。
   研究事件（study.py）就包咗「冇列名」缺陣；即係事件有、M2 特徵冇，部分殘差來自呢個代理差異，唔一定係模型結構問題。
3. M2 係用成個 dev 擬合，所以格內殘差係 in-sample（會偏向 0）；v2 頭 60% dev 擬合，後 40% 係 out-of-sample。未做 fold 內重擬合（3b 先做）。
4. 預測唔 clip（同 min_fit_m2 一致）；live 比率有 clip(0.5,1.6)。一致性檢查比較已 clip 比率。
5. S 每分鐘率：用 nba_engine.model.season_fit 嘅 per_minute（PTS 用 2PT／3PT／FT 效率拆解，其餘直接率），只用球員同隊、同賽季、事件前嘅上陣紀錄（冇上季權重、冇對手因子）；live 會加上季 0.25 權重，所以季初會有差。
6. 殘差 = 實際 − 預測；每分鐘殘差 = Σ(實際 − 分鐘×S 率)/Σ實際分鐘（分鐘加權，已用實際分鐘，只量產出率）。
7. 候選規則同步驟 1：段數 ≥10、有數據 fold ≥3 同向、CI 唔跨零；沒有多重比較校正。格有殘差 ≠ 模型漏咗可用嘅訊號（只量度）。
"""


if __name__ == '__main__':
    main()
