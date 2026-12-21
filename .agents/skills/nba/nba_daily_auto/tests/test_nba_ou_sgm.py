from nba_daily_auto import nba_ou_sgm as ou


def test_candidates_and_buffers():
    odds = {'player_props_two_way': {'points': {'A': {'10.5': {'over': 2, 'under': 2}}}}}
    leg = {'player': 'A', 'team': 'X', 'market': 'pts', 'line': 11,
           'p_final': .65, 'availability': 'ok', 'probability_model_id': 'nba_engine:ms2m3:x',
           'minutes_ratio_m3': 1, 'explain': {'expect': {'mu': 13}}}
    buffer = ou.legs_for_arm(odds, {'legs': [leg]}, ou.BUFFER)
    value = ou.legs_for_arm(odds, {'legs': [leg]}, ou.VALUE)
    assert len(buffer) == len(value) == 1
    assert buffer[0]['side'] == value[0]['side'] == 'over'
    assert buffer[0]['signed_buffer'] == 2.5
    assert value[0]['p_fair'] == .5 and value[0]['edge'] == .15
    assert not ou.legs_for_arm(odds, {'legs': [leg, leg]}, ou.VALUE)


def test_quoted_value_and_return_are_distinct():
    legs = [{'player': n, 'market': 'pts', 'ou_line': 10.5, 'side': 'over', 'p_model': .5, 'price': 2} for n in 'ABC']
    item = {'legs': legs, 'game_tag': 'X_Y', 'price': 7}
    result = ou.select_quoted([item], ou.BUFFER)
    assert len(result) == 1
    assert result[0]['p_win'] == .125
    assert result[0]['p_one_miss'] == .375
    assert result[0]['ev'] == -.125
    assert abs(result[0]['ev_return'] - .1375) < 1e-9
    assert not ou.select_quoted([item], ou.VALUE)
    assert len(ou.ranked_groups(legs, ou.BUFFER)) == 1


def test_verified_settlement():
    legs = [{'ou_line': 10.5, 'side': 'over'}, {'ou_line': 3.5, 'side': 'under'}, {'ou_line': 2.5, 'side': 'over'}]
    rows = [{'actual': 11}, {'actual': 3}, {'actual': 3}]
    assert ou.settle_verified(6, legs, rows) == ('won', 5)
    rows[1]['actual'] = 4
    state, pnl = ou.settle_verified(6, legs, rows)
    assert state == 'lost' and abs(pnl + .3) < 1e-9
    rows[0]['actual'] = 10
    assert ou.settle_verified(6, legs, rows) == ('lost', -1)
    rows[0] = {'outcome': 'void'}
    assert ou.settle_verified(6, legs, rows) == ('void', 0)
    rows[0] = {'actual': None}
    assert ou.settle_verified(6, legs, rows) == ('pending', None)
