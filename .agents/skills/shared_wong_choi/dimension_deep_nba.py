# ruff: noqa: F821 - 接喺共用計法後面一齊跑，np／pd／Path／json 由前面提供
# 接喺 dimension_deep_remote.py 後面一齊跑（EXP-20261224-34）：計法、五條問題同判法完全共用，呢度只定義 NBA 輸入。永遠唔改模型。
# 一行 = 一個賽前預測（球員 × 得分／籃板／助攻／三分）；「同場」＝ 同一日同一項數據嘅全部預測，打亂只喺入面調位。
DIMS = {
    'minutes': (['z_minutes_trend', 'z_minutes_last'], ['z_minutes_level', 'z_minutes_sd', 'z_minutes_starter']),
    'rate': (['z_rate_trend', 'z_rate_l5'], ['z_rate_level', 'z_rate_cv']),
    'opp': (['z_opp_factor'], ['z_opp_l5', 'z_opp_games']),
    'rest': (['z_rest_days'], ['z_rest_games7', 'z_rest_home', 'z_rest_opp_days']),
    'usage': (['z_usage_trend'], ['z_usage_level', 'z_usage_last']),
    'pace': (['z_pace_factor'], ['z_pace_own', 'z_pace_opp', 'z_pace_margin']),
}

STAT, EARLY = None, None                                          # prepare() 先填


def inside(v, unit):
    """NBA 唔可以減當日平均：邊個當日真係有上陣係賽後先知。改減最早訓練段同一項數據嘅平均。"""
    return v - (np.bincount(STAT[EARLY], v[EARLY]) / np.bincount(STAT[EARLY]))[STAT]  # noqa: F821


def prepare(t):
    """b1 = 正式模型賽前機率嘅 logit；b2 = 係咪得分項（校正得分整體高估／低估）。賽事條件 = 得分項、主場、預計上陣時間。"""
    if t.isna().any().any():
        raise ValueError('輸入表有缺值')
    global STAT, EARLY
    day = t.date.rank(method='dense').astype(int).to_numpy() - 1
    STAT, EARLY = pd.factorize(t.stat)[0], folds_of(day)[0][0]    # noqa: F821
    t = t.assign(unit=t.date + '|' + t.stat, b1=t.z_rate_model, b2=t.stat.eq('PTS').astype(float))
    for name, (leaves, _) in DIMS.items():
        t[f'm_{name}'] = t[leaves[0]]
    return t.assign(x_hv=t.b2, x_awt=t.z_rest_home, x_dist=np.exp(t.z_minutes_level))  # noqa: F821


def main_nba():
    files = sorted(Path('/content').glob('nba.*.csv'))  # noqa: F821
    if not files:
        raise FileNotFoundError('搵唔到輸入表')
    table = prepare(pd.concat([pd.read_csv(f) for f in files], ignore_index=True))  # noqa: F821
    Path('/content/dimension.json').write_text(json.dumps(run(JOB_DIMENSION, table, NULLS), ensure_ascii=False, indent=1, allow_nan=False), encoding='utf-8')  # noqa: F821
    print('DONE')


if __name__ == '__main__' and 'JOB_DIMENSION' in globals():
    main_nba()
