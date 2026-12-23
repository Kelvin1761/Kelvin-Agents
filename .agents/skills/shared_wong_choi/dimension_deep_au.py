#!/usr/bin/env python3
"""澳洲馬每日維度深入查（EXP-20261224-32）：接喺 dimension_deep_remote.py 之後跑，五條問題、計法同判法完全一樣。永遠唔改評分。

同香港馬唔同嘅只係輸入：比較對象 = 現行澳洲馬能力分（未有新模型入分）；`x_hv` = 濕地、`x_awt` = 人造地。
第五條用嘅原始資料 = 逐匹因素表（EXP-20261224-21 至 -31 同一份），只喺澳洲馬 dev 日子。
"""
z = lambda group, *names: [f'z_{group}_{n}' for n in names]  # noqa: E731
RUNS = z('spell', 'days', 'run_no')
DIMS = {
    'jockey_trainer': (['f_jockey_score', 'f_trainer_score', 'f_jockey_horse_fit_score'],
                       [*z('claim', 'kg', 'jockey_changed'), *z('intent', 'trainer_90d_n', 'trainer_90d_rate', 'trainer_fresh_n', 'trainer_fresh_rate'),
                        *z('cmove', 'trainer_up_n', 'trainer_up_rate', 'trainer_down_n', 'trainer_down_rate'), *RUNS]),
    'stability': (['f_form_quality_score', 'f_form_score', 'f_performance_quality_score', 'f_consistency_score'],
                  [*RUNS, *z('spell', 'first_n', 'first_rate', 'second_n', 'second_rate', 'third_n', 'third_rate'), *z('cmove', 'prize_log')]),
    'pace_perf': (['f_pace_figure_score', 'f_sectional_score'], ['barrier', 'distance_m', 'field_size', *z('home', 'change_m', 'off_best_m')]),
    'preparation': (['f_preparation_score', 'f_trial_speed_score', 'f_trial_score', 'f_health_score'],
                    [*z('trial', 'n_prep', '1_frac', '1_margin', '1_days', '2_frac', '2_margin', '2_days'), *RUNS, *z('debut', 'first', 'age', 'male', 'gelding')]),
    'class_weight': (['f_rating_score', 'f_class_score', 'f_weight_score'], ['weight_kg', *z('wt', 'change_kg', 'rating_edge', 'field_edge'), *z('cmove', 'prize_log')]),
    'track': (['f_track_score'], [*z('wet', 'going_no', 'n', 'rate'), *z('synth', 'switch', 'today', 'syn_n', 'syn_rate', 'turf_n', 'turf_rate'),
                                  *z('straight', 'today', 'n', 'rate'), *z('away', 'interstate')]),
    'distance': (['f_distance_score'], ['distance_m', *z('home', 'change_m', 'off_best_m', 'return_big'), *z('spell', 'run_no')]),
    'form_line': (['f_formline_score'], [*z('cmove', 'prize_log'), *RUNS]),
    'race_shape': (['f_pace_map_score'], ['barrier', 'distance_m', 'field_size', *z('straight', 'today'), *z('synth', 'today')]),
}


shared_columns = columns  # noqa: F821 - 前面共用計法定義咗


def columns(name, own, raw, d, unit):
    """互相影響：澳洲馬有三個維度未入能力分，所以乘積先扣走各維度本身嘅直線作用（只用最早訓練段估），先叫互相影響。其餘照共用計法。"""
    if name != 'interaction':
        return shared_columns(name, own, raw, d, unit)
    c = inside(own[:, 0], unit)
    others = np.column_stack([inside(o, unit) for o in d['others'].T])
    main, both, early = np.column_stack([c, others]), c[:, None] * others / 100, d['early']
    both = np.column_stack([inside(v, unit) for v in both.T])
    return np.column_stack([c, both - main @ np.linalg.lstsq(main[early], both[early], rcond=None)[0]])


def prepare(t):
    """由逐匹表砌返 run() 要嘅欄。同場平均同馬匹數用賽前名單全部馬；冇名次嘅（退出、未完成、配唔到賽果）y 留空，唔訓練唔計分。"""
    n = t.groupby('race_id').horse_no.transform('size')
    t = t[n > 3].reset_index(drop=True)
    n = t.groupby('race_id').horse_no.transform('size')
    t['y'], t['unit'] = (t.finish_pos <= 3).astype(float).where(t.finish_pos.notna()), t.race_id
    t['b1'] = t.ability - t.groupby('race_id').ability.transform('mean')
    t['b2'] = np.log(3 / (n - 3))
    t['m_distance'] = t.f_distance_score                          # 路程而家唔入排名，只有一個底層分
    wet = t.z_wet_going_no
    t['x_dist'], t['x_hv'] = t.distance_m, (wet >= 5).astype(float).where(wet.notna(), .5)      # 地況不明 = 中間，唔當乾地
    t['x_awt'] = (t.z_synth_today == 1).astype(float)
    return t.copy()


def main_au(argv):
    dim, folder, out = (argv[0], Path(argv[1]), Path(argv[2])) if argv else (globals()['JOB_DIMENSION'], Path('/content'), Path('/content/dimension.json'))
    files = sorted(folder.glob('au.*.csv'))
    if not files:
        raise FileNotFoundError('搵唔到輸入表')
    table = prepare(pd.concat([pd.read_csv(f) for f in files], ignore_index=True))
    out.write_text(json.dumps(run(dim, table, int(argv[3]) if len(argv) > 3 else NULLS), ensure_ascii=False, indent=1, allow_nan=False), encoding='utf-8')
    print('DONE')


if __name__ == '__main__':
    main_au(sys.argv[1:] if len(sys.argv) >= 4 else [])
