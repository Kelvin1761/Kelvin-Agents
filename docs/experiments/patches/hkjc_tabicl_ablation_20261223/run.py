"""EXP-20261223-31 Colab：新模型逐個維度消融（只診斷）。O＝現行；N＝冇引擎總分 raw（raw 已包晒全部維度）；其餘＝N 再拆走一組。"""
import glob, time
import numpy as np, pandas as pd
SEASONS = [('2021-09-01', '2022-08-31'), ('2022-09-01', '2023-08-31'), ('2023-09-01', '2024-07-31')]
GROUPS = {
 "stability": [
  "m_stability",
  "f_form_score",
  "f_consistency_score"
 ],
 "trainer_signal": [
  "m_trainer_signal",
  "f_jockey_score",
  "f_trainer_score"
 ],
 "sectional": [
  "m_sectional",
  "f_speed_score"
 ],
 "race_shape": [
  "m_race_shape",
  "f_race_shape_context_score"
 ],
 "horse_health": [
  "m_horse_health",
  "f_risk_score"
 ],
 "trackwork": [
  "m_trackwork",
  "f_trackwork_trend_score"
 ],
 "distance_fit": [
  "m_distance_fit"
 ],
 "form_line": [
  "m_form_line",
  "f_formline_strength_score"
 ],
 "class_advantage": [
  "m_class_advantage",
  "f_class_score",
  "f_weight_score"
 ],
 "other_scores": [
  "f_confidence_score",
  "f_distance_score",
  "f_draw_score",
  "f_margin_trend_score",
  "f_same_distance_signal_score",
  "f_track_going_score"
 ],
 "past_runs": [
  "x_l1_cls",
  "x_l1_ddist",
  "x_l1_draw",
  "x_l1_lbw",
  "x_l1_odds",
  "x_l1_pos",
  "x_l1_rating",
  "x_l1_same_surf",
  "x_l1_wt",
  "x_l2_cls",
  "x_l2_ddist",
  "x_l2_draw",
  "x_l2_lbw",
  "x_l2_odds",
  "x_l2_pos",
  "x_l2_rating",
  "x_l2_same_surf",
  "x_l2_wt",
  "x_l3_cls",
  "x_l3_ddist",
  "x_l3_draw",
  "x_l3_lbw",
  "x_l3_odds",
  "x_l3_pos",
  "x_l3_rating",
  "x_l3_same_surf",
  "x_l3_wt",
  "x_l4_cls",
  "x_l4_ddist",
  "x_l4_draw",
  "x_l4_lbw",
  "x_l4_odds",
  "x_l4_pos",
  "x_l4_rating",
  "x_l4_same_surf",
  "x_l4_wt",
  "x_l5_cls",
  "x_l5_ddist",
  "x_l5_draw",
  "x_l5_lbw",
  "x_l5_odds",
  "x_l5_pos",
  "x_l5_rating",
  "x_l5_same_surf",
  "x_l5_wt",
  "x_l6_cls",
  "x_l6_ddist",
  "x_l6_draw",
  "x_l6_lbw",
  "x_l6_odds",
  "x_l6_pos",
  "x_l6_rating",
  "x_l6_same_surf",
  "x_l6_wt",
  "x_n_past",
  "x_oth_n",
  "x_oth_pos",
  "x_same_n",
  "x_same_pos"
 ]
}


def feats(df, arm):
    drop = set() if arm == 'O' else {'raw', *GROUPS.get(arm, [])}
    c = [k for k in df.columns if (k in ('raw', 'debut') or k.startswith(('m_', 'f_', 'x_'))) and k not in drop]
    X = df[c].astype(float); rel = [k for k in c if k not in ('x_awt', 'x_hv', 'x_dist', 'x_field')]
    return pd.concat([X, (X[rel] - X[rel].groupby(df['race']).transform('mean')).add_suffix('_d')], axis=1).to_numpy(np.float32)


def main():
    from tabicl import TabICLClassifier
    df = pd.concat([pd.read_csv(q) for q in sorted(glob.glob('/content/features_*.csv'))], ignore_index=True)
    assert df.date.min() >= '2020-09-01' and df.date.max() <= '2024-07-31'
    y = (df.pos <= 3).astype(int).to_numpy(); res = []
    for seed in range(3):
        for arm in ['O', 'N', *GROUPS]:
            X = feats(df, arm)
            for lo, hi in SEASONS:
                t = time.time(); tr = (df.date < lo).to_numpy(); te = ((df.date >= lo) & (df.date <= hi)).to_numpy()
                m = TabICLClassifier(random_state=seed, n_estimators=2); m.fit(X[tr], y[tr])
                d = df.loc[te, ['race', 'date', 'n', 'raw']].copy(); d['p'] = m.predict_proba(X[te])[:, 1]; d['arm'] = arm; d['seed'] = seed; res.append(d)
                print(seed, arm, lo, X.shape, round(time.time() - t), '秒', flush=True)
            pd.concat(res).to_csv('/content/pred.csv', index=False)


if __name__ == '__main__':
    main()
