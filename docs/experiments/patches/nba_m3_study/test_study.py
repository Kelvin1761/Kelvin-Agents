import importlib.util
from datetime import date, timedelta
from pathlib import Path

spec = importlib.util.spec_from_file_location('m3_study', Path(__file__).with_name('study.py'))
study = importlib.util.module_from_spec(spec)
spec.loader.exec_module(study)


def played(minutes, starter=False, pos='G', pts=10.0):
    return {'name': 'x', 'pos': pos, 'starter': starter, 'status': 'played', 'min': float(minutes), 'pts': pts,
            'reb': 3.0, 'ast': 2.0, 'fg3m': 1.0, 'fga': 8.0, 'fg3a': 3.0}


def out(status='inj', reason='KNEE'):
    return {'name': 'x', 'pos': 'G', 'starter': False, 'status': status, 'reason': reason, 'min': 0.0}


def make_games(n=20, edit=None):
    """Team AAA: S star (36 min, G), X/Y/Z rotation, W filler. Team BBB constant. edit(k, a_players) mutates AAA."""
    games = []
    for k in range(n):
        a = {'S': played(36, True), 'X': played(20, False, 'G'), 'Y': played(24, True, 'F'),
             'Z': played(22, False, 'C'), 'W': played(10, False, 'G')}
        b = {f'b{i}': played(30 if i < 4 else 12, i < 2) for i in range(6)}
        if edit:
            edit(k, a)
        games.append((date(2025, 11, 1) + timedelta(days=2 * k),
                      {'eid': f'g{k}', 'spread_home': -3.0,
                       'teams': {'1': {'abbr': 'AAA', 'home': True, 'players': a},
                                 '2': {'abbr': 'BBB', 'home': False, 'players': b}}}))
    return games


def test_dev_dates_exclude_holdout():
    assert study.in_dev(date(2026, 2, 8))
    assert not study.in_dev(date(2026, 2, 9))
    assert not study.in_dev(date(2026, 10, 22))
    assert study.in_explore(date(2026, 10, 22)) and not study.in_explore(date(2026, 9, 30))


def test_dnp_classification_and_rest_bucket():
    assert study.classify_dnp("COACH'S DECISION") == 'cd'
    assert study.classify_dnp('') == 'cd' and study.classify_dnp(None) == 'cd'
    assert study.classify_dnp('REST') == 'rest' and study.classify_dnp('Load management - rest') == 'rest'
    assert study.classify_dnp('RIGHT CALF STRAIN') == 'inj'
    assert [study.rest_bucket(d) for d in (None, 1, 2, 3, 9)] == [2, 0, 1, 2, 2]


def test_main_and_starter_rules():
    assert study.is_main([28] * 5) and not study.is_main([28] * 4)
    assert not study.is_main([27.9] * 10)
    assert study.is_main([10] * 5 + [30] * 10)            # only the last 10 count
    assert study.started_majority([True, True, False, False, True])
    assert not study.started_majority([True, False, True, False])      # exactly half is not "over half"
    assert not study.started_majority([True, True])                    # too few appearances
    assert study.mid_game_injury(20, [32] * 10) and not study.mid_game_injury(23, [32] * 10)
    assert not study.mid_game_injury(None, [32] * 10)


def test_phases():
    assert [study.phase_abs(i) for i in (1, 2, 3, 7)] == ['1', '2', '3+', '3+']
    assert [study.phase_ret(i) for i in (1, 2, 3, 4, 9)] == ['1', '2-3', '2-3', '4+', '4+']


def test_pick_controls_matching_rules():
    d0 = date(2025, 12, 1)
    cands = [{'day': d0 + timedelta(days=i), 'bucket': 1, 'spread': -3.0 + (i % 3)} for i in range(-8, 9) if i != 0]
    cands.append({'day': d0 + timedelta(days=1), 'bucket': 0, 'spread': -3.0})      # wrong rest bucket
    cands.append({'day': d0 + timedelta(days=2), 'bucket': 1, 'spread': 5.0})       # |diff| = 8 > 4
    cands.append({'day': d0 + timedelta(days=3), 'bucket': 1, 'spread': None})      # no spread
    cands.append({'day': d0, 'bucket': 1, 'spread': -3.0})                          # the event's own day
    got = study.pick_controls(cands, d0, 1, -3.0)
    assert len(got) == 5
    assert all(c['bucket'] == 1 and c['spread'] is not None and abs(c['spread'] + 3) <= 4 and c['day'] != d0 for c in got)
    dist = [abs((c['day'] - d0).days) for c in got]
    assert dist == sorted(dist) and max(dist) <= 3
    assert study.pick_controls(cands, d0, 1, None) == []
    assert study.pick_controls([], d0, 1, -3.0) == []


def test_unlisted_gap_is_absence_but_never_returning_is_not():
    def edit(k, a):
        if 8 <= k <= 10:
            del a['S']             # inactive, not in box score, comes back in game 11
        if k >= 15:
            del a['W']             # never returns -> must stay unlisted (ambiguous), not 'inj'
    tl = study.Timeline(make_games(20, edit))
    gs = tl.teams['AAA']
    assert gs[9]['players']['S']['status'] == 'inj' and gs[9]['players']['S']['reason'] == 'UNLISTED'
    assert 'S' in gs[9]['absent']
    assert 'W' not in gs[16]['players']
    assert any(sp['m'] == 'S' and sp['s'] == 8 and sp['e'] == 10 for sp in tl.spells['AAA'])


def _absence_at_15(k, a):
    if k >= 15:
        a['S'] = out()


def test_roles_use_only_pre_event_data():
    tl = study.Timeline(make_games(20, _absence_at_15))
    base = tl.lock_roles('AAA', 'S', 15)
    assert 'S' not in base['ranked']

    def later(k, a):                      # change everything at/after the event: stats, extra games, extra absences
        _absence_at_15(k, a)
        if k >= 15:
            a['X'] = played(48, True)
            a['Z'] = out()
            a['W'] = played(1, True)
    tl2 = study.Timeline(make_games(24, later))
    again = tl2.lock_roles('AAA', 'S', 15)
    assert again['takeover'] == base['takeover']
    assert again['starters'] == base['starters']
    assert again['ranked'] == base['ranked']


def test_takeover_ranked_by_past_minute_rises_then_position_then_minutes():
    def edit(k, a):
        if k == 6:
            a['S'] = out()
            a['X'] = played(34, False, 'G')   # X gets the biggest minute rise when S was out earlier
            a['Y'] = played(26, True, 'F')
        if k >= 15:
            a['S'] = out()
    tl = study.Timeline(make_games(20, edit))
    lock = tl.lock_roles('AAA', 'S', 15)
    assert lock['takeover'] == 'X'            # past rise beats Y's higher average minutes
    assert study.Timeline.role_of(lock, 'X') == study.ROLE_TAKEOVER
    assert study.Timeline.role_of(lock, 'Y') == study.ROLE_STARTER       # started most of the last 5
    assert study.Timeline.role_of(lock, 'W') == study.ROLE_BENCH

    # no earlier absence: same position as S (G) beats the different-position players with more minutes
    lock2 = study.Timeline(make_games(20, _absence_at_15)).lock_roles('AAA', 'S', 15)
    assert lock2['takeover'] == 'X'
    assert lock2['ranked'].index('W') < lock2['ranked'].index('Y')       # W (G, 10 min) before Y (F, 24 min)


def test_timeline_main_set_is_prior_only():
    tl = study.Timeline(make_games(12))
    assert tl.M['AAA'][4] == ()                                          # < 5 appearances so far
    assert 'S' in tl.M['AAA'][5] and 'Y' not in tl.M['AAA'][5]           # Y averages 24 < 28
    tl2 = study.Timeline(make_games(12, lambda k, a: a.__setitem__('S', played(5)) if k >= 8 else None))
    assert tl2.M['AAA'][:8] == tl.M['AAA'][:8]                           # editing the future leaves the past alone


def test_build_rows_end_to_end():
    tl = study.Timeline(make_games(40, lambda k, a: a.__setitem__('S', out()) if 20 <= k <= 22 else None))
    rows, excl = study.build_rows(tl)
    abs_rows = [r for r in rows if r['keys'][0][0] == 'abs_inj']
    assert abs_rows and all(r['spell'][1] == 'S' for r in abs_rows)
    assert all(1 <= r['n_ctrl'] <= 5 for r in abs_rows)
    assert {r['keys'][0][2] for r in abs_rows} == {'1', '2', '3+'}
    assert any(r['keys'][0][0] == 'ret' and r['keys'][0][1] == '本人' for r in rows)
    games = make_games(40, lambda k, a: a.__setitem__('S', out()) if 20 <= k <= 22 else None)
    for _, g in games:
        g['spread_home'] = None                                          # no spread -> nothing enters matching
    rows2, excl2 = study.build_rows(study.Timeline(games))
    assert rows2 == [] and excl2['no_spread'] > 0


def test_holm_and_folds():
    assert study.holm([0.01, 0.04, 0.03]) == [0.03, 0.06, 0.06]
    days = [date(2025, 11, 1) + timedelta(days=i) for i in range(8)]
    edges = study.make_folds(days)
    assert [study.fold_of(d, edges) for d in days] == [0, 0, 1, 1, 2, 2, 3, 3]


def test_estimate_is_minutes_weighted_excess_per_minute():
    base = {'rate': {s: 0.5 for s in study.STATS}, 'cmin': 20.0}
    rows = [dict(base, min=30.0, pts=18.0, day=date(2025, 11, 1)), dict(base, min=10.0, pts=5.0, day=date(2025, 11, 2))]
    assert abs(study.estimate(rows, 'min')) < 1e-9
    assert abs(study.estimate(rows, 'pts') - 3 / 40) < 1e-9
    assert all(abs(a - b) < 1e-9 for a, b in zip(study.residuals(rows, 'pts'), [0.1, 0.0]))
