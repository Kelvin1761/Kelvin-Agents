# ruff: noqa: F821 - 接喺共用計法後面一齊跑，np／pd／Path／json 由前面提供
# 接喺 dimension_deep_remote.py 後面一齊跑（EXP-20261224-37 網球）：計法、五條問題同判法完全共用，呢度只定義網球輸入。永遠唔改模型。
# 一行 = 一場波，由模型賽前較看好嗰位做主體：y＝佢贏；所有數字＝佢減對手。「同場」＝同一個賽事開始日、同一個巡迴賽，打亂只喺入面調位。
DIMS = {
    'rating': (['z_rating_overall', 'z_rating_surface'], ['z_rating_rank_gap', 'z_rating_has_rank', 'z_rating_n']),
    'serve': (['z_serve_edge'], ['z_serve_first', 'z_serve_second', 'z_serve_return', 'z_serve_ace']),
    'form': (['z_form_edge'], ['z_form_n90', 'z_form_win10', 'z_form_opponent']),
    'rank': (['z_rank_edge'], ['z_rating_rank_gap', 'z_rank_top_n']),
    'level': (['z_level_edge'], ['z_level_n', 'z_level_surface_n']),
    'round': (['z_round_edge'], ['z_rating_n', 'z_form_n90']),
    'pressure': (['z_pressure_edge', 'z_pressure_big'], ['z_pressure_tiebreak', 'z_pressure_saved']),
}


def inside(v, unit):
    """唔減當日平均：當日最後邊幾場打得成係賽後先知。數字本身已經係兩人之差，0 = 冇分別。"""
    return v


_plain_folds = folds_of


def folds_of(day):
    """來源得賽事開始日：訓練段要留 14 日空隙，等跨兩星期嘅賽事打完先可以用佢嘅賽果。"""
    return [(tr & (START_DAY < START_DAY[te].min() - np.timedelta64(13, 'D')), te) for tr, te in _plain_folds(day)]


def prepare(t):
    """b1 = 正式模型賽前勝算 logit；b2 = 挑戰賽再校準一次。賽事條件 = 挑戰賽、女子、硬地。
    女子賽八成冇標級別，所以「級別不明」唔當低級。"""
    global START_DAY
    START_DAY = pd.to_datetime(t.date).to_numpy()
    side = np.where(t.z_rating_model < 0, -1., 1.)
    edges = [c for c in t if c.startswith('z_') and c != 'z_h2h_n']
    t = t.assign(**{c: t[c] * side for c in edges}, y=np.where(side > 0, t.y, 1 - t.y))
    low = t.tier.eq('CHALLENGER').astype(float)
    t = t.assign(unit=t.date + '|' + t.tour, b1=t.z_rating_model, b2=t.z_rating_model * low)
    for name, (leaves, _) in DIMS.items():
        t[f'm_{name}'] = t[leaves[0]].fillna(0.)                 # 冇資料 = 正式模型當冇分別
    # 評分係模型主幹，「加大比重」會被 b1 吸收晒、永遠量唔到；改問答得到嘅：場地對整體嘅份額（正式 65／35）要唔要改。
    t['m_rating'] = (t.z_rating_surface - t.z_rating_overall).fillna(0.)
    # 關鍵分係兩項按正式比重合成（match.py：0.30／0.20）
    t['m_pressure'] = (t.z_pressure_edge.fillna(0) * .30 + t.z_pressure_big.fillna(0) * .20) / .5
    return t.assign(x_hv=low, x_awt=t.tour.eq('WTA').astype(float), x_dist=t.surface.eq('hard').astype(float))


def main_tennis():
    files = sorted(Path('/content').glob('tennis.*.csv'))
    if not files:
        raise FileNotFoundError('搵唔到輸入表')
    table = prepare(pd.concat([pd.read_csv(f) for f in files], ignore_index=True))
    Path('/content/dimension.json').write_text(json.dumps(run(JOB_DIMENSION, table, NULLS), ensure_ascii=False, indent=1, allow_nan=False), encoding='utf-8')
    print('DONE')


if __name__ == '__main__' and 'JOB_DIMENSION' in globals():
    main_tennis()
