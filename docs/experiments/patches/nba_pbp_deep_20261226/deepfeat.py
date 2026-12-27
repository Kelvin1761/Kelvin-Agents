"""逐球深入特徵：三組貼落現有訓練表（行數、原有欄一個都唔改）。
deepfeat.py <deep.py 輸出夾> <舊 table> <新 table> <季>
deepfeat.py <deep.py 輸出夾> <舊 table> --check <季> <YYYY-MM-DD>…   截止日核對：截走當日同之後嘅賽事再計，逐格要一樣
只用嚴格早過開賽日嘅賽事（同日唔算）；收縮目標 = 上一季全聯盟。唔睇今場邊個冇上陣，C 組全部係往績描述。"""
import shutil, sys, hashlib, json
from pathlib import Path
import numpy as np, pandas as pd
from deep import allowed

# 名: (分子, 分母, 收縮分母, 半衰期場數)
SHOT = dict(z_rate_sq_xpts=('xp', 'fga', 100, 20), z_rate_sq_luck=('extra', 'fga', 600, 10), z_rate_sq_fd=('fd', 'mins', 100, 20),
            z_rate_sq_and1=('a1', 'made', 100, 40), z_rate_sq_catch3=('cs3', 'three', 40, 20), z_rate_sq_blocked=('blk', 'fga', 100, 20))
ROT = dict(z_rate_ro_pf=('pf', 'mins', 60, 20), z_minutes_ro_foulsit=('fom', 'one', 5, 20), z_minutes_ro_q2=('q2m', 'one', .5, 5), z_minutes_ro_q3=('q3m', 'one', .5, 5),
           z_minutes_ro_q4=('q4m', 'one', .5, 5), z_minutes_ro_up=('up', 'g_up', 1200, 10), z_minutes_ro_dn=('dn', 'g_dn', 1200, 10))
DEPTH = dict(z_minutes_ro_depth=('deep', 'one', 2, 5))
STAR = dict(z_minutes_mt_star=('smin', 'mins', 60, 10))
GROUPS = dict(shotq=[*SHOT], rot=[*ROT, 'z_minutes_ro_trend', *DEPTH], mate=[*STAR, 'z_rate_mt_dfga', 'z_rate_mt_dast', 'z_minutes_mt_samepos'])
NEW = sum(GROUPS.values(), [])
OFF_K, OFF_HALF = 300, 20                                    # 隊友離場變化：收縮去上一季聯盟平均變化，當 300 分鐘


def decay(d, key, cols, half):
    """每場賽後嘅衰減加總（連埋嗰場）。d 要先按 key、日期排好。"""
    new, f, x = d[key].ne(d[key].shift()).to_numpy(), .5 ** (1 / half), d[cols].to_numpy(float)
    v, s = np.empty_like(x), np.zeros(len(cols))
    for i in range(len(d)):
        s = x[i] if new[i] else s * f + x[i]
        v[i] = s
    return v


def order(d, key):
    return d.sort_values([key, 'date', 'game_id'], kind='stable').reset_index(drop=True)


def ratio(prior, a, b):
    return prior[a].sum() / prior[b].sum()


def rolling(d, key, spec, prior, targets=None):
    d = order(d, key)
    out = {key: d[key], 'date': d.date}
    for name, (a, b, k, half) in spec.items():
        v = decay(d, key, [a, b], half)
        target = targets[name] if targets and name in targets else ratio(prior, a, b)
        out[name] = (v[:, 0] + k * target) / (v[:, 1] + k)
    return pd.DataFrame(out)


def asof(g, state, key):
    """只攞日期嚴格早過嗰行嘅最近狀態。"""
    left = g.assign(_i=np.arange(len(g))).sort_values('date', kind='stable')
    m = pd.merge_asof(left, state.sort_values('date', kind='stable'), on='date', by=key, allow_exact_matches=False)
    return m.sort_values('_i', kind='stable').drop(columns='_i').set_index(g.index)


def with_star(a, pairs, prior):
    """每場過往賽事：邊個係球權最高嘅隊友（只睇嗰場之前嘅球權），同佢同場同唔同場各有幾多分鐘、出手、助攻。"""
    use = asof(a[['player_id', 'date', 'game_id', 'team_id']], rolling(a, 'player_id', {'use': ('load', 'tload', 200, 10)}, prior, {'use': .2}), 'player_id')
    use['use'] = use.use.fillna(.2)
    m = a[['game_id', 'team_id', 'player_id']].merge(use[['game_id', 'team_id', 'player_id', 'use']].rename(columns={'player_id': 'mate_id'}), on=['game_id', 'team_id'])
    m = m[m.player_id != m.mate_id].sort_values(['game_id', 'player_id', 'use', 'mate_id'], ascending=[True, True, False, True], kind='stable')
    m = m.drop_duplicates(['game_id', 'player_id']).merge(pairs[['game_id', 'player_id', 'mate_id', 'sec', 'fga', 'ast']], on=['game_id', 'player_id', 'mate_id'], how='left')
    m = a.merge(m[['game_id', 'player_id', 'sec', 'fga', 'ast']].rename(columns=dict(sec='smin', fga='on_fga', ast='on_ast')), on=['game_id', 'player_id'], how='left')
    m[['smin', 'on_fga', 'on_ast']] = m[['smin', 'on_fga', 'on_ast']].fillna(0.)
    m['smin'] /= 60
    m['off_min'] = (m.mins - m.smin).clip(lower=0)
    return m.assign(off_fga=m.fga - m.on_fga, off_ast=m.ast - m.on_ast)


def validate_pairs(a, pairs):
    if set(a.game_id) != set(pairs.game_id) or pairs.duplicated(['game_id', 'player_id', 'mate_id']).any():
        raise ValueError('配搭場次遺失或者重複')
    rev = pairs.rename(columns={'player_id': 'mate_id', 'mate_id': 'player_id', 'sec': 'reverse_sec'})
    check = pairs.merge(rev[['game_id', 'player_id', 'mate_id', 'reverse_sec']], on=['game_id', 'player_id', 'mate_id'], how='left')
    if check.reverse_sec.isna().any() or not np.allclose(check.sec, check.reverse_sec):
        raise ValueError('配搭同場秒數唔對稱')
    totals = pairs.groupby(['game_id', 'player_id'])[['sec', 'fga', 'ast']].sum()
    expected = a.set_index(['game_id', 'player_id'])[['min', 'fga', 'ast']] * 4
    if not np.allclose(totals.reindex(expected.index, fill_value=0).to_numpy(), expected.to_numpy()):
        raise ValueError('配搭同場秒數、出手或助攻唔完整')


def off_change(m, prior, key='pt'):
    """嗰個隊友離場時每分鐘出手／助攻 減 在場時。按（球員, 球隊）分開衰減：換隊由零計起。"""
    m = order(m, key)
    out, base = {key: m[key], 'date': m.date}, {}
    for s in ('fga', 'ast'):
        on0 = ratio(prior, 'on_' + s, 'smin')
        gap = ratio(prior, 'off_' + s, 'off_min') - on0
        v = decay(m, key, ['on_' + s, 'smin', 'off_' + s, 'off_min'], OFF_HALF)
        on = (v[:, 0] + 100 * on0) / (v[:, 1] + 100)
        out['z_rate_mt_d' + s] = (v[:, 2] + OFF_K * (on + gap)) / (v[:, 3] + OFF_K) - on
        base['z_rate_mt_d' + s] = gap
    return pd.DataFrame(out), base


def trend(a):
    """近 3 場平均分鐘 減 近 10 場；未夠 10 場就按場數縮細。"""
    a = order(a, 'player_id')
    r = a.groupby('player_id').mins
    three, ten = (r.rolling(w, min_periods=1).mean().to_numpy() for w in (3, 10))
    return a[['player_id', 'date']].assign(z_minutes_ro_trend=(three - ten) * ((r.cumcount() + 1).clip(upper=10) / 10).to_numpy())


def same_position(a, g):
    """球隊近 5 場（唔計今日）入面，同位置分鐘最多嗰個隊友平均分鐘；嗰幾場冇上陣當 0。自己未有往績或者位置不明 = 缺。"""
    a = a.sort_values(['date', 'game_id'], kind='stable')
    games = {t: list(dict.fromkeys(zip(x.date, x.game_id))) for t, x in a.groupby('team_id')}
    rows = {k: list(zip(x.player_id, x.mins)) for k, x in a.groupby(['team_id', 'game_id'])}
    hist = {p: (x.date.to_numpy(), x.team_id.tolist(), x.pos.tolist()) for p, x in a.groupby('player_id')}

    def latest(p, day):
        when, team, pos = hist.get(p, (np.array([], 'datetime64[ns]'), [], []))
        i = np.searchsorted(when, np.datetime64(day), side='left') - 1
        return (team[i], pos[i]) if i >= 0 else (None, '')
    memo, out = {}, []
    for t, day, p in zip(g.team_id, g.date, g.player_id):
        if (t, day) not in memo:
            last, tot = [x for x in games.get(t, []) if x[0] < day][-5:], {}
            for _, gid in last:
                for q, m in rows[t, gid]:
                    tot[q] = tot.get(q, 0.) + m / len(last)
            memo[t, day] = [(q, m, latest(q, day)) for q, m in tot.items()] if last else None
        mates, me = memo[t, day], latest(p, day)[1]
        out.append(np.nan if mates is None or not me else max([m for q, m, (now, pos) in mates if q != p and now == t and pos == me], default=0.))
    return np.array(out)


def build(a, pairs, prior_season, rows, cut=None):
    """rows = 要計特徵嘅 (date, player_id, team_id)；回傳同樣次序嘅特徵表、缺舊紀錄比例、喺今隊未有往績比例。
    配搭三欄（star、dfga、dast）用 pt =（球員, 球隊）做 key：換隊後只睇新隊往績，未有就補上一季聯盟中性值。"""
    assert allowed(a.date).all() and allowed(rows.date).all(), '有唔准入表嘅日子'
    prior_dates = pd.to_datetime(a.loc[a.yr == prior_season, 'date']).dt.normalize()
    if prior_dates.isna().any() or (len(prior_dates) and len(rows) and prior_dates.max() >= pd.to_datetime(rows.date).dt.normalize().min()):
        raise ValueError('上一季日期唔早過目標日')
    a = a.assign(date=pd.to_datetime(a.date).dt.normalize(), one=1., mins=a['min'] / 60, extra=a.pts - a.xp, fom=a.fo / 60, q2m=a.q2 / 60, q3m=a.q3 / 60, q4m=a.q4 / 60,
                 pt=a.player_id * 100 + a.team_id)                                   # 正式球隊編號 1–30
    if cut:
        a = a[a.date < pd.Timestamp(cut).normalize()]
    prior = a[a.yr == prior_season]
    m = with_star(a, pairs, prior)
    mp = m[m.yr == prior_season]
    t = a.assign(deep=(a.box_min >= 10) * 1.).groupby(['game_id', 'team_id', 'date', 'yr'], as_index=False).deep.sum().assign(one=1.)
    tp = t[t.yr == prior_season]
    change, gap = off_change(m, mp)
    g = rows[['date', 'player_id', 'team_id']].assign(date=pd.to_datetime(rows.date).dt.normalize(), pt=rows.player_id * 100 + rows.team_id)
    f = pd.concat([asof(g, rolling(a, 'player_id', {**SHOT, **ROT}, prior), 'player_id')[[*SHOT, *ROT]], asof(g, trend(a), 'player_id')[['z_minutes_ro_trend']],
                   asof(g, rolling(t, 'team_id', DEPTH, tp), 'team_id')[[*DEPTH]], asof(g, rolling(m, 'pt', STAR, mp), 'pt')[[*STAR]],
                   asof(g, change, 'pt')[[*gap]]], axis=1)
    f['z_minutes_mt_samepos'] = same_position(a, g)
    miss = f[[*SHOT, *ROT, 'z_minutes_ro_trend', *DEPTH]].isna().any(axis=1).mean()          # 按球員／球隊嘅欄：缺 = 冇舊逐球
    fresh = f[[*STAR, *gap]].isna().any(axis=1).mean()                                      # 按（球員, 球隊）：缺 = 喺今隊未打過
    fill = {**{n: ratio(prior, v[0], v[1]) for n, v in {**SHOT, **ROT}.items()}, **{n: ratio(tp, v[0], v[1]) for n, v in DEPTH.items()},
            **{n: ratio(mp, v[0], v[1]) for n, v in STAR.items()}, **gap, 'z_minutes_ro_trend': 0., 'z_minutes_mt_samepos': np.nanmean(same_position(prior, prior))}
    f = f.fillna(fill)
    f['z_rate_sq_catch3'] -= fill['z_rate_sq_catch3']                                     # 急停標籤逐年多咗，要對上一季聯盟先跨季比得
    return f[NEW], miss, fresh


def load(agg, y, already_locked=False):
    from deep import verify, locked
    from contextlib import nullcontext
    with nullcontext() if already_locked else locked(agg, False):
        for k in (y - 1, y):
            verify(agg, k)
        a = pd.concat([pd.read_parquet(agg / f'deep.{k}.parquet').assign(yr=k) for k in (y - 1, y)], ignore_index=True)
        pairs = pd.concat([pd.read_parquet(agg / f'pair.{k}.parquet') for k in (y - 1, y)], ignore_index=True)
    validate_pairs(a, pairs)
    return a, pairs


def feature_fingerprint(agg, table, y):
    from deep import verify
    verify(agg, y)
    paths = [agg / f'done.{k}.json' for k in (y - 1, y)] + [table / f'{k}.{y}.csv' for k in ('feat', 'label')]
    return {str(p.resolve()): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}


def seal_features(agg, table, y):
    (table / f'done.{y}.json').write_text(json.dumps(feature_fingerprint(agg, table, y), sort_keys=True))


def verify_features(agg, table, y):
    try:
        saved = json.loads((table / f'done.{y}.json').read_text())
        if saved != feature_fingerprint(agg, table, y):
            raise ValueError('特徵來源已變，必須重跑')
    except (OSError, ValueError) as e:
        raise ValueError(f'{y} 特徵未封存或來源已變，必須重跑') from e


def main():
    AGG, OLD, CHECK = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3] == '--check'
    Y = int(sys.argv[4])
    assert Y <= 2026
    a, pairs = load(AGG, Y, already_locked=True)
    f = pd.read_csv(OLD / f'feat.{Y}.csv')
    z, miss, fresh = build(a, pairs, Y - 1, f)
    if CHECK:
        for day in sys.argv[5:]:
            now = f[f.date == day]
            if now.empty:
                raise SystemExit(f'{day} 冇賽事，核對唔到')
            cut, _, _ = build(a, pairs, Y - 1, now, cut=day)
            bad = [c for c in NEW if not np.array_equal(cut[c].to_numpy(), z.loc[now.index, c].to_numpy())]
            print(day, len(now), '行', '逐格一樣' if not bad else f'唔同：{bad}', flush=True)
            if bad:
                raise SystemExit(1)
        raise SystemExit
    if miss > .002:
        raise SystemExit(f'{Y}：{miss:.3%} 行冇舊逐球')
    out = pd.concat([f, z], axis=1)
    assert len(out) == len(f) and not out.isna().any().any() and not set(NEW) & set(f)
    dst = Path(sys.argv[3]); dst.mkdir(parents=True, exist_ok=True)
    (dst / f'done.{Y}.json').unlink(missing_ok=True)
    out.to_csv(dst / f'feat.{Y}.csv', index=False, float_format='%.5g')
    shutil.copy(OLD / f'label.{Y}.csv', dst / f'label.{Y}.csv')
    seal_features(AGG, dst, Y)
    print(Y, len(out), out.shape[1], f'補中性 {miss:.4%}', f'；喺今隊未有往績（配搭補中性） {fresh:.4%}', '；最高同最低', {c: (round(z[c].min(), 3), round(z[c].max(), 3)) for c in NEW}, flush=True)


if __name__ == '__main__':
    from deep import locked
    with locked(sys.argv[1], True):
        main()
