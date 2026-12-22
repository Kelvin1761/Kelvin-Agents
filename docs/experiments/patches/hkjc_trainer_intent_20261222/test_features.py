from features import features


def test_same_day_and_future_runs_do_not_change_features():
    info = {'班次':'第四班', '地點':'沙田', '場地':'草地', '路程':'1200米'}
    horse = {'騎師':'甲', '練馬師':'乙', '評分':'50', '配備':'B1/TT-'}
    history = [
        {'iso':'2023-03-01', 'jockey':'丙', 'class':'3', 'distance':'1400', 'pos':'2'},
        {'iso':'2022-11-01', 'jockey':'甲', 'class':'4', 'distance':'1200', 'pos':'1', 'rating':'55', 'venue_track':'沙田草地'},
        {'iso':'2022-01-01', 'jockey':'甲', 'pos':'4'},
    ]
    before = features('2023-04-01', info, horse, history, {'甲'})
    added = history + [dict(history[1], iso='2023-04-01'), dict(history[0], iso='2024-01-01')]
    assert features('2023-04-01', info, horse, added, {'甲'}) == before
    f = before[1]
    assert all(f[k] == 1 for k in ('top_jockey', 'return_win_jockey', 'gear_first', 'gear_removed', 'class_drop', 'rating_win', 'win_surface_distance', 'distance_down', 'second_up'))


def test_missing_is_not_false_and_first_run_after_long_rest():
    _, f = features('2023-04-01', {}, {}, [], None)
    assert all(v is None for v in f.values())
    _, f = features('2023-04-01', {}, {}, [{'iso':'2022-01-01'}], None)
    assert f['layoff60'] == 1 and f['second_up'] == 0 and f['third_up'] == 0
