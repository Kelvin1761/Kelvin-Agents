"""EXP-20261224-20 Colab：澳洲馬新模型逐個維度消融（只診斷）。O＝現行；N＝冇引擎總分 ability；其餘＝N 再拆走一組。"""
import glob, time
from datetime import date, timedelta
import numpy as np, pandas as pd
GROUPS = {
    'stability': ['m_stability', 'f_form_score', 'f_performance_quality_score', 'f_form_quality_score', 'f_consistency_score'],
    'pace_perf': ['m_pace_perf', 'f_pace_figure_score', 'f_sectional_score'],
    'race_shape': ['m_race_shape', 'f_pace_map_score', 'barrier'],
    'jockey_trainer': ['m_jockey_trainer', 'f_jockey_score', 'f_trainer_score', 'f_jockey_horse_fit_score'],
    'class_weight': ['m_class_weight', 'f_rating_score', 'f_class_score', 'f_weight_score', 'weight_kg'],
    'track': ['m_track', 'f_track_score'],
    'form_line': ['m_form_line', 'f_formline_score'],
    'preparation': ['m_preparation', 'f_preparation_score', 'f_trial_speed_score', 'f_trial_score'],
    'distance': ['f_distance_score'],
    'health_confidence': ['f_health_score', 'f_confidence_score'],
}
SKIP = {'race_id', 'date', 'horse_no', 'finish_pos'}


def folds(days):
    days = sorted(set(days)); start = date.fromisoformat(days[60]); last = date.fromisoformat(days[-1])
    while start <= last:
        stop = start + timedelta(days=14)
        yield start.isoformat(), stop.isoformat()
        start = stop


def feats(df, arm):
    drop = SKIP | (set() if arm == 'O' else {'ability', *GROUPS.get(arm, [])})
    c = [k for k in df.columns if k not in drop]; X = df[c].astype(float); rel = [k for k in c if k not in ('distance_m', 'field_size')]
    return pd.concat([X, (X[rel] - X[rel].groupby(df['race_id']).transform('mean')).add_suffix('_d')], axis=1).to_numpy(np.float32)


def main():
    from tabicl import TabICLClassifier
    df = pd.concat([pd.read_csv(q) for q in sorted(glob.glob('/content/au_rows_*.csv'))], ignore_index=True)
    assert df.date.min() >= '2026-08-05' and df.date.max() <= '2026-11-23'
    assert all(c in df for g in GROUPS.values() for c in g) and not df.duplicated(['race_id', 'horse_no']).any()
    known = df.finish_pos.notna().to_numpy(); res = []
    for seed in range(3):
        for arm in ['O', 'N', *GROUPS]:
            X = feats(df, arm)
            for k, (lo, hi) in enumerate(folds(df.date)):
                t = time.time(); tr = (df.date < lo).to_numpy() & known; te = ((df.date >= lo) & (df.date < hi)).to_numpy()
                d = df.loc[te, ['race_id', 'date', 'horse_no', 'ability', 'finish_pos']].copy()
                for name, y in (('p_win', df.finish_pos == 1), ('p_top3', df.finish_pos <= 3)):
                    m = TabICLClassifier(random_state=20261222 + seed * 100 + k * 2 + (name == 'p_top3'), n_estimators=2)
                    m.fit(X[tr], y.to_numpy()[tr].astype(int)); d[name] = m.predict_proba(X[te])[:, 1]
                d['arm'] = arm; d['seed'] = seed; d['fold'] = k; res.append(d); print(seed, arm, lo, X.shape, round(time.time() - t), '秒', flush=True)
            pd.concat(res).to_csv('/content/pred.csv', index=False)


if __name__ == '__main__':
    main()
