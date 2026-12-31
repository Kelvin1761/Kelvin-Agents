"""EXP-20261231-02 得分核對診斷（本機、唯讀；唔改 2% 閘）。逐季數 hoopR「球員得分加埋 ≠ team box 得分」嘅場，列細節幫手查上游差異，
再按預先登記規則印 FIRST（最早特徵季）。

  python -I scorecheck.py --player <hoopR>/player --team <hoopR>/team --years 2019-2027 [--show 8]

每季：場數、對唔到場數同比例、過唔過閘（同 build.clean 同一條式、同一批行）。
頭 --show 場細節：每隊球員得分（過濾前全部行／過濾後 = 入歷史嗰批）、team_score、
過濾走嘅行（MIN 0／缺、season_type、隊號）有冇分、同一球員重複行、PTS ≠ 2·FGM + FG3M + FTM 嘅行、兩隊得分係咪互換咗。

FIRST 規則（跑之前寫死）：最早嘅 Y ≥ 2021，令 Y−1 至 2027 每季都過閘；搵唔到或者 Y > 2022（測試季少過 3 季）就停，返總指揮。
"""
import argparse
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))          # -I 唔會自動加腳本資料夾
import build  # noqa: E402

FIRST_MIN, FIRST_MAX, LAST = 2021, 2022, 2027


def first_season(passed):
    """passed = {季: 過唔過閘}。回傳 FIRST 或 None。"""
    for y in range(FIRST_MIN, FIRST_MAX + 1):
        if all(passed.get(s) is True for s in range(y - 1, LAST + 1)):
            return y
    return None


def season(raw, team, y, show):
    p = build.clean(raw, y)                                         # 唔帶 team：攞過濾後嘅行（同 build 入歷史前一樣）
    bad, n = build.score_check(p, team)
    gate = len(bad) <= max(3, build.BAD_MAX * n)
    print(f'{y} 季：{n} 場，對唔到 {len(bad)} 場（{len(bad) / max(n, 1):.2%}）→ {"過閘" if gate else "唔過閘（build 會停）"}', flush=True)
    num = lambda d, cols: d.assign(**{c: pd.to_numeric(d[c], errors='coerce') for c in cols})  # noqa: E731
    r = num(raw.rename(columns=build.REN), ['game_id', 'team_id', 'athlete_id'])
    tm = num(team, ['game_id', 'team_id', 'team_score']).drop_duplicates(['game_id', 'team_id']).set_index(['game_id', 'team_id']).team_score
    for g in sorted(bad)[:show]:
        rows = r[r.game_id == g]
        kept = p[p.game_id == g]
        print(f'　{g}（{kept.date.iloc[0] if len(kept) else "?"}）', flush=True)
        for t, x in rows.groupby('team_id'):
            k = kept[kept.team_id == t]
            dropped = x[~x.athlete_id.isin(k.athlete_id)]
            dup = int(x.duplicated('athlete_id', keep=False).sum())
            calc = 2 * x.FGM.fillna(0) + x.FG3M.fillna(0) + x.FTM.fillna(0)
            odd = int((calc != x.PTS.fillna(0)).sum())
            print(f'　　隊 {t}：全部行 {x.PTS.fillna(0).sum():.0f} 分（{len(x)} 行）、入歷史 {k.PTS.sum():.0f} 分（{len(k)} 行）、'
                  f'team_score {tm.get((int(g), int(t)), float("nan"))}；過濾走 {len(dropped)} 行共 {dropped.PTS.fillna(0).sum():.0f} 分、'
                  f'重複球員行 {dup}、PTS ≠ 2FGM+3PM+FTM {odd} 行', flush=True)
        two = sorted(kept.team_id.unique())
        if len(two) == 2:
            a, b = (kept[kept.team_id == t].PTS.sum() for t in two)
            swap = abs(a - tm.get((g, two[1]), -1)) <= .5 and abs(b - tm.get((g, two[0]), -1)) <= .5
            print(f'　　兩隊得分互換咗：{"係" if swap else "唔係"}', flush=True)
    return gate


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--player', required=True)
    ap.add_argument('--team', required=True)
    ap.add_argument('--years', default=f'2019-{LAST}')
    ap.add_argument('--show', type=int, default=8)
    a = ap.parse_args(argv)
    lo, hi = map(int, a.years.split('-'))
    passed = {}
    for y in range(lo, hi + 1):
        try:
            raw = build.read_parquet(Path(a.player) / f'player_box_{y}.parquet')
            team = build.read_parquet(Path(a.team) / f'team_box_{y}.parquet')
        except FileNotFoundError as e:
            print(f'{y} 季：{e}', flush=True)
            passed[y] = False
            continue
        passed[y] = season(raw, team, y, a.show)
    first = first_season(passed)
    if first is None:
        raise SystemExit(f'FIRST：{FIRST_MIN}–{FIRST_MAX} 都搵唔到 Y−1 至 {LAST} 全部過閘嘅起點：停，返總指揮（閘唔放寬）')
    print(f'FIRST = {first}（特徵季 {first}–2026、測試季 {first + 2}–2026；讀 {first - 1} 季只做歷史同先驗）')


if __name__ == '__main__':
    main()
