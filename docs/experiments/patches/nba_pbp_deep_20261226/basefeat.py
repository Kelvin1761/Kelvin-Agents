"""將舊 23 欄逐球特徵（_pb_）由已封存 agg.<y>.parquet（只含 ok 場）貼落乾淨 102 欄底表 → 129 欄 base129。
basefeat.py <agg 夾> <base102 夾> <輸出 base129 夾> <季>
basefeat.py <agg 夾> <base102 夾> --check <季> <YYYY-MM-DD>…   截止日核對：截走當日及之後賽事再計，逐格要一樣
公式、半衰期、收縮分母同 EXP-20261225-01 嘅 pbpfeat.py 完全一樣；唔再讀外置碟硬編碼 BOX 路徑，對手直接由 agg.opp_team_id 攞。"""
import hashlib, json, shutil, sys
from contextlib import nullcontext
from pathlib import Path
import numpy as np, pandas as pd

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import deep, deepfeat  # noqa: E402

PLAYER = dict(z_rate_pb_rim=('rim', 'mins', 60, 10), z_rate_pb_mid=('mid', 'mins', 60, 10), z_rate_pb_three=('three', 'mins', 60, 10),
              z_rate_pb_asd=('asd', 'made', 15, 20), z_rate_pb_trans=('trans', 'fga', 30, 20), z_rate_pb_putb=('putb', 'mins', 100, 20),
              z_rate_pb_ast=('ast', 'tmm', 30, 10), z_rate_pb_tmpct=('tmm', 'tma', 150, 10), z_rate_pb_drc=('dr', 'dch', 40, 10),
              z_rate_pb_orc=('or_', 'och', 40, 10), z_rate_pb_dchm=('dch', 'mins', 60, 10), z_usage_pb_load=('load', 'tload', 40, 10),
              z_minutes_pb_ng=('ngm', 'one', .5, 5), z_minutes_pb_ngshare=('ng', 'g_ng', 1000, 5), z_minutes_pb_q1=('q1m', 'one', .5, 5),
              z_minutes_pb_first=('firstm', 'one', .5, 5), z_minutes_pb_stints=('stints', 'one', .5, 5), z_minutes_pb_close=('cl', 'g_cl', 600, 5))
TEAM = dict(z_opp_pb_rim=('rim', 'fga', 200, 10), z_opp_pb_three=('three', 'fga', 200, 10), z_opp_pb_asd=('asd', 'made', 100, 10),
            z_opp_pb_drc=('dr', 'dch', 1000, 10), z_opp_pb_orc=('or_', 'och', 1000, 10))
COLS = [*PLAYER, *TEAM]


def load_agg(agg, y, already_locked=False):
    with nullcontext() if already_locked else deep.locked(agg, False):
        for k in (y - 1, y):
            deep.verify(agg, k)
        a = pd.concat([pd.read_parquet(agg / f'agg.{k}.parquet').assign(yr=k) for k in (y - 1, y)], ignore_index=True)
    return a


def verify_base102(agg, base102, y):
    saved = json.loads((base102 / f'done.{y}.json').read_text())
    paths = [agg / f'done.{k}.json' for k in (y - 1, y)] + [base102 / f'{k}.{y}.csv' for k in ('feat', 'label')]
    now = {str(p.resolve()): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
    if saved != now:
        raise ValueError(f'{y} base102 來源已變，必須重跑 build_base.py')


def build(a, prior_season, rows, cut=None):
    assert deep.allowed(a.date).all() and deep.allowed(rows.date).all(), '有唔准入表嘅日子'
    a = a.assign(date=pd.to_datetime(a.date).dt.normalize(), mins=a['min'] / 60, ngm=a.ng / 60, q1m=a.q1 / 60, firstm=a['first'] / 60, one=1.)
    prior_dates = a.loc[a.yr == prior_season, 'date']
    if prior_dates.isna().any() or (len(prior_dates) and len(rows) and prior_dates.max() >= pd.to_datetime(rows.date).dt.normalize().min()):
        raise ValueError('上一季日期唔早過目標日')
    pair = a[['game_id', 'team_id', 'opp_team_id']].drop_duplicates().astype('int64').rename(columns={'opp_team_id': 'team_id_o'})
    if pair.duplicated(['game_id', 'team_id']).any():
        raise ValueError('同一場同一隊有多過一個對手')
    if cut:
        a = a[a.date < pd.Timestamp(cut).normalize()]
    tcols = sorted({c for v in TEAM.values() for c in v[:2]})
    t = a.groupby(['game_id', 'team_id', 'date', 'yr'], as_index=False)[tcols].sum().merge(pair, on=['game_id', 'team_id'], validate='m:1')
    prior_a, prior_t = a[a.yr == prior_season], t[t.yr == prior_season]
    g = rows[['game_id', 'date', 'player_id', 'team_id']].assign(date=pd.to_datetime(rows.date).dt.normalize()).merge(pair, on=['game_id', 'team_id'], how='left', validate='m:1')
    if g.team_id_o.isna().any():
        raise ValueError('底表有場次唔喺 ok 核對表入面（對手未知）')
    g = g.astype({'team_id_o': 'int64'}).set_index(rows.index)
    P = deepfeat.rolling(a, 'player_id', PLAYER, prior_a)
    T = deepfeat.rolling(t, 'team_id_o', TEAM, prior_t)
    z = pd.concat([deepfeat.asof(g, P, 'player_id')[list(PLAYER)], deepfeat.asof(g, T, 'team_id_o')[list(TEAM)]], axis=1)
    miss = z[COLS].isna().any(axis=1).mean()
    fill = {**{n: deepfeat.ratio(prior_a, v[0], v[1]) for n, v in PLAYER.items()},
            **{n: deepfeat.ratio(prior_t, v[0], v[1]) for n, v in TEAM.items()}}
    return z[COLS].fillna(fill), miss


def fingerprint(agg, out, y):
    deep.verify(agg, y)
    paths = [agg / f'done.{k}.json' for k in (y - 1, y)] + [out / f'{k}.{y}.csv' for k in ('feat', 'label')]
    return {str(p.resolve()): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}


def main():
    agg, base102, check = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3] == '--check'
    y = int(sys.argv[4])
    assert y <= 2026
    verify_base102(agg, base102, y)
    a = load_agg(agg, y, already_locked=True)
    f = pd.read_csv(base102 / f'feat.{y}.csv')
    z, miss = build(a, y - 1, f)
    if check:
        for day in sys.argv[5:]:
            now = f[f.date == day]
            if now.empty:
                raise SystemExit(f'{day} 冇賽事，核對唔到')
            cut, _ = build(a, y - 1, now, cut=day)
            bad = [c for c in COLS if not np.array_equal(cut[c].to_numpy(), z.loc[now.index, c].to_numpy())]
            print(day, len(now), '行', '逐格一樣' if not bad else f'唔同：{bad}', flush=True)
            if bad:
                raise SystemExit(1)
        raise SystemExit
    if miss > .002:
        raise SystemExit(f'{y}：{miss:.3%} 行冇舊逐球')
    out = pd.concat([f, z], axis=1)
    assert len(out) == len(f) and out.shape[1] == 129 and not out.isna().any().any() and not set(COLS) & set(f)
    dst = Path(sys.argv[3]); dst.mkdir(parents=True, exist_ok=True)
    (dst / f'done.{y}.json').unlink(missing_ok=True)
    out.to_csv(dst / f'feat.{y}.csv', index=False, float_format='%.5g')
    shutil.copy(base102 / f'label.{y}.csv', dst / f'label.{y}.csv')
    (dst / f'done.{y}.json').write_text(json.dumps(fingerprint(agg, dst, y), sort_keys=True))
    print(y, len(out), out.shape[1], '冇逐球場數', len(set(f.game_id) - set(a.game_id)), '/', f.game_id.nunique(), f'補中性 {miss:.4%}', flush=True)


if __name__ == '__main__':
    with deep.locked(sys.argv[1], True):
        main()
