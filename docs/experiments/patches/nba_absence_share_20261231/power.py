"""EXP-20261231-01（第二版）功效估算（本機；開 Colab 之前跑；只決定開唔開，唔准改特徵定義、門檻、家族）。
用法：power.py <EXP-47 pred.csv.gz> <build.py 輸出資料夾（absence.<年>.csv）>

做法（線性代理，同第一版一樣，結果見 power.txt；第一版 V／W／N／S 0%、UB 100%）：
1. 用 EXP-47 已有嘅樣本外預測（同一批 2022–2026 測試行、同一條線）：μ = 新底配方期望值，p_j = 三條線過盤機率。
2. 每個臂每項數據：殘差 y − μ 對 μ·x 做最小二乘（x = 該臂代表欄，見 PROXY），逐季向前（只用之前測試季擬合；2022 唔計分）。
3. Δp_j ≈ 密度_j × Δμ；密度由相鄰兩條線嘅 p 差除線距（線重疊就用 Poisson pmf(l−1; μ)）。p′ 截喺 [1e-4, 1−1e-4]。
4. Δll = 三條線 log-loss 差平均；按比賽日 bootstrap 2,000 次得 SE_sim。
5. 真臂 SE = max(SE_sim × √(4/5), 0.000054)。
6. 功效 ≈ Φ(−Δll / SE − z)，z = Φ⁻¹(1 − 0.05 / len(judge.FAMILY))（家族 = L 一個 → 1.645）。Δll ≥ 0 當 0%。
規則：只有 L 決定開唔開；L 功效 < 50% 成個實驗唔開。L1、L2、UB 只報。家族唔會因為呢度改。
EXP-47 測試行一定要全部配到新欄（覆核甲 3），配唔齊即停。
限制：代理只估整體顯著性，冇模擬「五季至少四季」同逐項護欄；50% 代理功效唔等於 50% 過關機會（逐季、逐項代理數照印出嚟睇）。
"""
import sys
from math import erf, sqrt
from pathlib import Path
from statistics import NormalDist

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import judge  # noqa: E402  （只攞 FAMILY；judge 只用標準庫）

SE_REF, DRAWS, SEED = .000054, 2000, 20261231
Z_FAM = NormalDist().inv_cdf(1 - .05 / len(judge.FAMILY))
DECIDE = 'L'
SEASONS = (2022, 2023, 2024, 2025, 2026)
MAP = dict(PTS='pts', REB='reb', AST='ast', FG3M='fg3a')
DMAP = dict(PTS='pts', REB='reb', AST='ast', FG3M='load')
MINUTES = {'L1': ('z_minutes_lvac', 'z_minutes_lvacgrp'), 'L2': ('z_minutes_gvac', 'z_minutes_gvacgrp')}
PROXY = {
    'L': lambda s: [f'z_usage_lvac_{MAP[s]}', f'z_usage_lvacgrp_{MAP[s]}', 'z_usage_lvac_load', f'z_usage_ldelta_{DMAP[s]}']
                   + (['z_usage_lvac_oreb', 'z_usage_lvac_dreb'] if s == 'REB' else []),
    'L1': lambda s: list(MINUTES['L1']),
    'L2': lambda s: list(MINUTES['L2']),
    'UB': lambda s: [f'z_usage_vacub_{MAP[s]}', 'z_usage_vacub_load', f'z_usage_vacubnew_{DMAP[s]}'],
}


def complete(pred_keys, feat_keys):
    """EXP-47 每個測試球員場次都要配到新欄；唔齊回錯誤訊息（唔齊就唔准估功效）。"""
    miss = set(pred_keys) - set(feat_keys)
    return f'EXP-47 測試行有 {len(miss)} 個球員場次配唔到新欄（漏砌季份或者中斷），唔估' if miss else None


def regressors(np, d, arm, s):
    x = d[PROXY[arm](s)].to_numpy(float)
    if arm in MINUTES:                     # 空出分鐘 ÷ 本人預計分鐘 → 相對變化
        x = x / np.clip(d.em.to_numpy(), 1, None)[:, None]
    return d.mu.to_numpy()[:, None] * x


def density(np, d):
    from scipy.stats import poisson
    p = d[['p0', 'p1', 'p2']].to_numpy(float)
    l = d[['l0', 'l1', 'l2']].to_numpy(float)
    gap = lambda a, b: np.where(l[:, b] > l[:, a], (p[:, a] - p[:, b]) / np.where(l[:, b] > l[:, a], l[:, b] - l[:, a], 1), np.nan)  # noqa: E731
    out = np.c_[gap(0, 1), gap(0, 2), gap(1, 2)]
    fall = poisson.pmf(l - 1, d.mu.to_numpy()[:, None])
    return np.where(np.isfinite(out), np.clip(out, 0, None), fall), p, l


def ll(np, p, l, y):
    p = np.clip(p, 1e-4, 1 - 1e-4)
    o = y[:, None] >= l
    return -np.where(o, np.log(p), np.log(1 - p)).mean(1)


def main(pred, folder):
    import numpy as np
    import pandas as pd
    g = pd.read_csv(pred)
    g['mu'] = (g.mu_two + g.mu_direct) / 2
    g = g.rename(columns={f'p{j}_avg': f'p{j}' for j in range(3)})
    files = sorted(Path(folder).glob('absence.20*.csv'))
    got = {int(f.name.split('.')[1]) for f in files}
    if not set(SEASONS) <= got:
        raise SystemExit(f'absence 檔唔齊：缺 {sorted(set(SEASONS) - got)}')
    feats = pd.concat([pd.read_csv(f) for f in files], ignore_index=True)
    if feats.duplicated(['game_id', 'player_id']).any():
        raise SystemExit('新欄有重複球員場次')
    err = complete(zip(g.game_id, g.player_id), zip(feats.game_id, feats.player_id))
    if err:
        raise SystemExit(err)
    d = g.merge(feats.drop(columns=['date', 'team_id']), on=['game_id', 'player_id'], how='inner', validate='m:1')
    if len(d) != len(g):
        raise SystemExit(f'配對後行數唔同：{len(d)} ≠ {len(g)}')
    print(f'EXP-47 預測 {len(g)} 行，全部配到新欄；家族 {judge.FAMILY}，z = {Z_FAM:.3f}')
    print('上一場有主力缺陣行比例', round(float((d.z_minutes_gvacn > 0).mean()), 3), '；今場（UB）', round(float((d.z_minutes_vacubn > 0).mean()), 3),
          '；L 變化項 < 0', round(float((d.z_minutes_ldelta < 0).mean()), 3))
    dens, p, l = density(np, d)
    y = d.y.to_numpy()
    base = ll(np, p, l, y)
    days = d.date.to_numpy()
    rng = np.random.default_rng(SEED)
    for arm in PROXY:
        change = np.zeros(len(d))
        used = np.zeros(len(d), bool)
        for s in ('PTS', 'REB', 'AST', 'FG3M'):
            for T in (2023, 2024, 2025, 2026):
                tr = ((d.stat == s) & (d.season < T)).to_numpy()
                te = ((d.stat == s) & (d.season == T)).to_numpy()
                beta = np.linalg.lstsq(regressors(np, d[tr], arm, s), (y[tr] - d.mu.to_numpy()[tr]), rcond=None)[0]
                change[te] = regressors(np, d[te], arm, s) @ beta
                used |= te
        p2 = np.clip(p + dens * change[:, None], 1e-4, 1 - 1e-4)
        diff = ll(np, p2, l, y) - base
        frame = pd.DataFrame(dict(day=days[used], v=diff[used])).groupby('day').v.agg(['sum', 'count']).to_numpy()
        idx = rng.integers(0, len(frame), (DRAWS, len(frame)))
        b = frame[idx].sum(1)
        boots = b[:, 0] / b[:, 1]
        est, se_sim = frame[:, 0].sum() / frame[:, 1].sum(), boots.std()
        se = max(se_sim * sqrt(4 / 5), SE_REF)
        power = 0. if est >= 0 else .5 * (1 + erf((-est / se - Z_FAM) / sqrt(2)))
        tag = ('開' if power >= .5 else '唔開（成個實驗唔開）') if arm == DECIDE else '只報'
        print(f'{arm}：代理 Δll {est:+.6f}（SE_sim {se_sim:.6f}，用 SE {se:.6f}）；平均 |Δμ| {np.abs(change[used]).mean():.4f}；功效 {power:.0%} → {tag}')
        sub = pd.DataFrame(dict(season=d.season.to_numpy()[used], stat=d.stat.to_numpy()[used], v=diff[used]))
        print('　逐季：' + '、'.join(f'{k} {v:+.6f}' for k, v in sub.groupby('season').v.mean().items())
              + '｜逐項：' + '、'.join(f'{k} {v:+.6f}' for k, v in sub.groupby('stat').v.mean().items()))


if __name__ == '__main__':
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    main(*sys.argv[1:])
