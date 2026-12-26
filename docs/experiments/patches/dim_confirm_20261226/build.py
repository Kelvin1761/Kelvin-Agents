"""砌確認輸入表（只讀本機，欄名同原表一樣，只換底）：build.py au|nba|tennis <輸出資料夾>
au：ability 換做 EXP-20261224-61 補齊嘅正式分；另出 aumix 一份，ability = 凍結混合分（只有新模型有預測嗰 50 日）。
nba：原表同一段程式，改食 2021-22 至 2024-25 公開逐場數據；z_rate_model 換做 EXP-20261224-47 重新校準 S 喺中間線嘅機率，y 用同一條線；另加 z_rate_alt = 新模型。
tennis：兩項實力分換做開波前評分（v2，場地 35%），其餘加減分照舊。"""
import hashlib, json, sqlite3, sys
from pathlib import Path
import numpy as np, pandas as pd
ROOT = Path(__file__).resolve().parents[4]
DISK = Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive')
RESULTS = Path.home() / 'WongChoiData/WongChoiControl/colab_queue/results'
logit = lambda p: np.log(np.clip(p, 1e-4, 1 - 1e-4) / (1 - np.clip(p, 1e-4, 1 - 1e-4)))  # noqa: E731


def read(folder, pattern):
    return pd.concat([pd.read_csv(f) for f in sorted((DISK / folder).glob(pattern))], ignore_index=True)


def au():
    t, key = read('research/au-dimension-table-20261224', 'au.*.csv'), ['race_id', 'horse_no']
    f = pd.read_csv(DISK / 'scratch/au-mix-rejudge-20261224/full/features.csv.gz')[[*key, 'ability']]
    p = pd.read_csv(RESULTS / 'au-mix-rejudge-20261224/attempt-1/pred.csv')[[*key, 'p_win']]
    m = t.rename(columns={'ability': 'old'}).merge(f, on=key, validate='1:1').merge(p, on=key, how='left', validate='1:1')
    assert len(m) == len(t) == len(f) and m.ability.notna().all() and m.p_win.notna().sum() == len(p)
    w = json.loads((ROOT / '.agents/skills/au_racing/au_daily_auto/resources/au_tabicl_frozen.json').read_text())['blend_weights']
    mix = m[m.p_win.notna()]
    expected = sorted(m.date.unique())[60:]                          # 原預測程式：頭 60 個賽日只訓練
    assert len(expected) == 50 and m.p_win.notna().eq(m.date.isin(expected)).all(), '混合底要齊 60 日之後每場每匹馬'
    mix = mix.assign(ability=w[0] * mix.ability / 10 + w[1] * logit(mix.p_win))
    print('正式分有變', float((m.ability - m.old).abs().gt(.01).mean()))
    return dict(au=m[t.columns], aumix=mix[t.columns])


def nba():
    import tempfile
    F = dict(minutes='minutes', points='pts', rebounds='reb', assists='ast', three_point_field_goals_made='fg3m', field_goals_attempted='fga',
             three_point_field_goals_attempted='fg3a', free_throws_attempted='fta', field_goals_made='fgm', free_throws_made='ftm', turnovers='tov')
    boxes = []
    for y in range(2021, 2026):
        b = pd.read_parquet(DISK / f'research/nba-hoopr-20261224/player/player_box_{y}.parquet').rename(columns=F)
        b = b[(b.minutes.fillna(0) > 0) & b.season_type.isin([2, 3])]
        size = b.groupby('team_id').game_id.nunique()
        good = size.index[size >= 40]
        b = b[b.team_id.isin(good) & b.opponent_team_id.isin(good)].drop_duplicates(['game_id', 'athlete_id'])
        b = b[b.groupby('game_id').team_id.transform('nunique') == 2]
        b[list(F.values())] = b[list(F.values())].fillna(0).astype(float)
        boxes.append(b.assign(game_date=b.game_date.astype(str), event_id=b.game_id.astype(int), season=f'{y - 1}-{y % 100:02d}', team=b.team_abbreviation,
                              opponent=b.opponent_team_abbreviation, player_id=b.athlete_id.astype(int), starter=b.starter.astype(bool),
                              kind=np.where(b.season_type == 2, 'regular', 'playoff')))
    b = pd.concat(boxes)
    source = (ROOT / 'docs/experiments/patches/dimension_pair_20261224/build_tables.py').read_text(encoding='utf-8')
    fixed = "league['2025-26']"                                     # 原表只做一季，開季聯盟平均寫死用上一季；呢度逐季用返上一季
    assert source.count(fixed) == 1
    source = source.replace(fixed, "league[f'{int(season[:4]) - 1}-{int(season[:4]) % 100:02d}']").replace('Path(__file__).resolve().parents[4]', f'Path({str(ROOT)!r})')
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        b[['event_id', 'kind']].drop_duplicates().rename(columns={'kind': 'season_type'}).to_csv(tmp / 'nba_event_types.csv', index=False)
        cols = ['game_date', 'event_id', 'season', 'team', 'opponent', 'home_away', 'player_id', 'starter', 'pts', 'reb', 'ast', 'fg3m', 'tov', 'minutes', 'fga', 'fta', 'fg3a', 'fgm', 'ftm']
        b[cols].to_csv(tmp / 'box.csv', index=False)
        env = {'__file__': str(tmp / 'build_tables.py'), '__name__': 'original'}
        exec(compile(source, 'build_tables.py', 'exec'), env)
        t = env['nba'](tmp / 'box.csv')
    p = pd.read_csv(RESULTS / 'nba-stat-model-20261224/attempt-1/pred.csv.gz')
    p = p[p.season.between(2022, 2025)][['game_id', 'player_id', 'stat', 'y', 'l1', 'p1_base', 'p1_avg']].rename(columns={'y': 'actual'})
    m = t.merge(p, on=['game_id', 'player_id', 'stat'], validate='1:1')
    print('原表', len(t), '基準', len(p), '對到', len(m), '逐季', m.groupby(m.date.str[:4]).size().to_dict())
    print('原 S 同重新校準 S 相關', float(np.corrcoef(m.z_rate_model, logit(m.p1_base))[0, 1]))
    m['z_rate_model'], m['z_rate_alt'], m['y'] = logit(m.p1_base), logit(m.p1_avg), (m.actual >= m.l1).astype(int)
    return m[[*t.columns, 'z_rate_alt']]


def tennis():
    sys.path.insert(0, str(ROOT / 'tennis-wong-choi/src'))
    from tennis_wc.model.elo_history import start_of_day_rating
    from tennis_wc.model.features.elo import elo_probability
    t = read('research/tennis-dimension-table-20261224d', 'tennis.*.csv')
    c = sqlite3.connect('file:/Users/imac/Antigravity-repo/tennis-wong-choi/tennis_wc.db?mode=ro', uri=True)
    c.row_factory = sqlite3.Row
    ids = {r[0]: r[1:] for r in c.execute('select id,player_id,opponent_id,won,match_date from player_match_history')}
    out = []
    for r in t.itertuples():                                         # match_id = 賽果紀錄編號；主體次序同 tennis_replay.py 一樣（編號細者先，指紋單數就對調）
        me, other, won, day = ids[r.match_id]
        a, b = sorted((me, other))
        if hashlib.sha256(str(r.match_id).encode()).digest()[0] & 1:
            a, b = b, a
        assert day == r.date and (won if me == a else 1 - won) == r.y, r.match_id
        o = [start_of_day_rating(c, x, r.date) for x in (a, b)]
        if None in o:
            out.append((np.nan, np.nan))
            continue
        s = [start_of_day_rating(c, x, r.date, r.surface) for x in (a, b)]
        s = [q if q is not None else k for q, k in zip(s, o)]
        out.append((elo_probability(*map(float, s)), elo_probability(*map(float, o))))
    v = logit(np.array(out, float))
    old = .65 * t.z_rating_surface.fillna(0) + .35 * t.z_rating_overall.fillna(0)
    assert t.z_rating_model.abs().max() < np.log(.98 / .02) - 1e-6                               # 原表冇一場掂到上下限，先可以咁減返加減分出嚟
    nudge = t.z_rating_model - old
    has = np.isfinite(v[:, 0])
    print('新舊相關', float(np.corrcoef(v[has, 1], t.z_rating_overall[has].fillna(0))[0, 1]))
    print('有新評分', float(has.mean()), '加減分分佈', nudge.describe().round(3).to_dict())
    for col, x in (('z_rating_surface', v[:, 0]), ('z_rating_overall', v[:, 1])):
        t[col] = np.where(has, x, t[col])
    t['z_rating_model'] = np.where(has, np.clip(.35 * v[:, 0] + .65 * v[:, 1] + nudge, np.log(.02 / .98), np.log(.98 / .02)), t.z_rating_model)   # 正式版勝算限喺 2%–98%； 冇新評分嘅場次正式版一樣用返舊評分
    return t


if __name__ == '__main__':
    kind, out = sys.argv[1], Path(sys.argv[2])
    out.mkdir(parents=True)
    made = dict(au=au, nba=nba, tennis=tennis)[kind]()
    for name, t in (made.items() if isinstance(made, dict) else [(kind, made)]):
        assert t.date.max() <= '2026-11-30' and not t.duplicated([c for c in ('match_id', 'race_id', 'game_id', 'horse_no', 'player_id', 'stat') if c in t]).any()
        n = max(1, -(-int(t.memory_usage(index=False).sum()) // 7_000_000))
        size = -(-len(t) // n)
        for i in range(n):                                           # 順住切，讀返入去行序同原表一樣（打亂同樹模型抽樣都跟行序）
            t.iloc[i * size:(i + 1) * size].to_csv(out / f'{name}.{i:02d}.csv', index=False, float_format='%.7g')   # 8 位小數會俾上傳守門當係日期
        print(name, len(t), n, '份', t.date.min(), t.date.max())
