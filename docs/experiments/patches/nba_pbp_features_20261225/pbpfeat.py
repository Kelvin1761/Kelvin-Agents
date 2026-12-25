"""EXP-20261225-01：將逐球彙總砌成賽前特徵，貼落 EXP-47 訓練表（行數、原有欄一個都唔改）。
pbpfeat.py <agg 夾> <舊 table> <新 table> <季> [--cut YYYY-MM-DD：洩漏核對，只畀佢睇到呢日之前嘅逐球]
只用嚴格早過開賽日嘅賽事（同日唔算）；收縮目標 = 上一季全聯盟，唔用今季。"""
import shutil, sys
from pathlib import Path
import numpy as np, pandas as pd

AGG, OLD, NEW, Y = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]), int(sys.argv[4])
CUT = sys.argv[6] if len(sys.argv) > 6 else None
assert Y <= 2026
# 名: (分子, 分母, 收縮分母, 半衰期場數)
PLAYER = dict(z_rate_pb_rim=('rim', 'mins', 60, 10), z_rate_pb_mid=('mid', 'mins', 60, 10), z_rate_pb_three=('three', 'mins', 60, 10),
              z_rate_pb_asd=('asd', 'made', 15, 20), z_rate_pb_trans=('trans', 'fga', 30, 20), z_rate_pb_putb=('putb', 'mins', 100, 20),
              z_rate_pb_ast=('ast', 'tmm', 30, 10), z_rate_pb_tmpct=('tmm', 'tma', 150, 10), z_rate_pb_drc=('dr', 'dch', 40, 10),
              z_rate_pb_orc=('or_', 'och', 40, 10), z_rate_pb_dchm=('dch', 'mins', 60, 10), z_usage_pb_load=('load', 'tload', 40, 10),
              z_minutes_pb_ng=('ngm', 'one', .5, 5), z_minutes_pb_ngshare=('ng', 'g_ng', 1000, 5), z_minutes_pb_q1=('q1m', 'one', .5, 5),
              z_minutes_pb_first=('firstm', 'one', .5, 5), z_minutes_pb_stints=('stints', 'one', .5, 5), z_minutes_pb_close=('cl', 'g_cl', 600, 5))
# 對手防守：對住佢哋嘅球隊加埋
TEAM = dict(z_opp_pb_rim=('rim', 'fga', 200, 10), z_opp_pb_three=('three', 'fga', 200, 10), z_opp_pb_asd=('asd', 'made', 100, 10),
            z_opp_pb_drc=('dr', 'dch', 1000, 10), z_opp_pb_orc=('or_', 'och', 1000, 10))


def rolling(d, key, spec, prior):
    """每場賽後狀態（指數衰減加總）；用嗰陣再以「日期嚴格早過」去攞。"""
    d = d.sort_values([key, 'date', 'game_id'], kind='stable').reset_index(drop=True)
    new, out = d[key].ne(d[key].shift()).to_numpy(), {key: d[key], 'date': d.date}
    for name, (a, b, k, half) in spec.items():
        f, r = .5 ** (1 / half), prior[a].sum() / prior[b].sum()
        n, m, x, z, v = 0., 0., d[a].to_numpy(float), d[b].to_numpy(float), np.empty(len(d))
        for i in range(len(d)):
            if new[i]:
                n = m = 0.
            n, m = n * f + x[i], m * f + z[i]
            v[i] = (n + k * r) / (m + k)
        out[name] = v
    return pd.DataFrame(out).sort_values('date', kind='stable')


a = pd.concat([pd.read_parquet(AGG / f'agg.{y}.parquet').assign(yr=y) for y in (Y - 1, Y)], ignore_index=True)
a = a.assign(date=pd.to_datetime(a.date), mins=a['min'] / 60, ngm=a.ng / 60, q1m=a.q1 / 60, firstm=a['first'] / 60, one=1.)
# 對手由官方逐場數據認：個別場次冇逐球檔，嗰場只係唔入歷史，唔影響其他場
BOX = Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/research/nba-hoopr-20261224/player')
pair = pd.concat([pd.read_parquet(BOX / f'player_box_{y}.parquet', columns=['game_id', 'team_id', 'opponent_team_id']) for y in (Y - 1, Y)])
pair = pair.drop_duplicates().astype('int64').rename(columns={'opponent_team_id': 'team_id_o'})
assert not pair.duplicated(['game_id', 'team_id']).any()
if CUT:
    a = a[a.date < CUT]
cols = sorted({c for v in TEAM.values() for c in v[:2]})
t = a.groupby(['game_id', 'team_id', 'date', 'yr'], as_index=False)[cols].sum().merge(pair, on=['game_id', 'team_id'])
P = rolling(a, 'player_id', PLAYER, a[a.yr == Y - 1])
T = rolling(t, 'team_id_o', TEAM, t[t.yr == Y - 1])
f = pd.read_csv(OLD / f'feat.{Y}.csv')
f = f[f.date == CUT] if CUT else f
g = f[['game_id', 'date', 'player_id', 'team_id']].reset_index().merge(pair, on=['game_id', 'team_id'], how='left')
g['date'] = pd.to_datetime(g.date)
assert g.team_id_o.notna().all(), '對手未知'
g = g.astype({'team_id_o': 'int64'}).sort_values('date', kind='stable')
g = pd.merge_asof(g, P, on='date', by='player_id', allow_exact_matches=False)
g = pd.merge_asof(g, T, on='date', by='team_id_o', allow_exact_matches=False).set_index('index').loc[f.index]
Z = [*PLAYER, *TEAM]
miss = g[Z].isna().any(axis=1).mean()
if miss > .002:
    raise SystemExit(f'{Y}：{miss:.3%} 行冇舊逐球')
fill = {**{n: a[a.yr == Y - 1][v[0]].sum() / a[a.yr == Y - 1][v[1]].sum() for n, v in PLAYER.items()},
        **{n: t[t.yr == Y - 1][v[0]].sum() / t[t.yr == Y - 1][v[1]].sum() for n, v in TEAM.items()}}
out = pd.concat([f, g[Z].fillna(fill)], axis=1)
assert len(out) == len(f) and not out.isna().any().any()
NEW.mkdir(parents=True, exist_ok=True)
out.to_csv(NEW / f'feat.{Y}.csv', index=False, float_format='%.5g')
if not CUT:
    shutil.copy(OLD / f'label.{Y}.csv', NEW / f'label.{Y}.csv')
print(Y, len(out), out.shape[1], '冇逐球檔場數', len(set(f.game_id) - set(a.game_id)), '/', f.game_id.nunique(), f'補中性 {miss:.4%}', flush=True)
