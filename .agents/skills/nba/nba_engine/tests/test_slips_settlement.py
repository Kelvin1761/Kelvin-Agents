import hashlib
import json
from datetime import datetime, timezone

from nba_engine.slips.settlement import settle

NOW = datetime(2026, 12, 16, tzinfo=timezone.utc)


def evidence(players, availability=()):
    raw = json.dumps({'_version': 'RESULTS_BRIEF_V1', 'date': '2026-12-14', 'games': [{'away': {'team': 'BOS'}, 'home': {'team': 'LAL'}, 'status': 'Final', 'players': players}]}).encode()
    return {'results_bytes': raw, 'results_sha256': hashlib.sha256(raw).hexdigest(), 'availability': availability, 'observed_at': '2026-12-15T00:00:00Z'}


def decision(kind='sgm', legs=None):
    return {'day': '2026-12-15', 'slip_id': 'test', 'kind': kind, 'source': {'game_tag': 'BOS_LAL', 'odds': 3, 'legs': legs or [{'player': 'A One', 'market': 'pts', 'line': 10}, {'player': 'B Two', 'market': 'pts', 'line': 10}]}}


def state(d, e):
    return settle(d, e, NOW)['source']


def test_precedence_and_later_void():
    missing = evidence([{'name': 'A One', 'minutes': '25', 'pts': 5}])
    assert state(decision(), missing)['state'] == 'lost'
    assert state(decision('return'), missing)['state'] == 'pending'
    void = evidence([{'name': 'A One', 'minutes': '0', 'comment': 'DNP'}])
    assert state(decision(), void)['state'] == 'void'
    assert state(decision('return'), void)['state'] == 'void_refund'
    assert state(decision(), {})['state'] == 'pending'


def test_return_one_miss_and_unpriced():
    e = evidence([{'name': 'A One', 'minutes': '25', 'pts': 5}, {'name': 'B Two', 'minutes': '25', 'pts': 15}])
    r = state(decision('return'), e)
    assert r['state'] == 'one_miss' and abs(r['profit_bonus'] + .3) < 1e-9 and r['profit_cash'] == 0
    d = decision(); d['source']['odds'] = None
    assert state(d, e)['state'] == 'unpriced'


def test_featured_original_line_and_permanent_withdrawal():
    leg = {'player': 'A One', 'market': 'pts', 'ou_line': 9.5, 'side': 'over'}
    d = decision('featured', [leg])
    player = [{'name': 'A One', 'minutes': '20', 'pts': 10}]
    moved = {'game_tag': 'BOS_LAL', 'pick': ['A One', 'pts', 9.5, 'over'], 'last_status': 'line_moved'}
    assert state(d, evidence(player, [moved]))['state'] == 'won'
    moved['withdrawn_at'] = '2026-12-14T00:00:00Z'
    assert state(d, evidence(player, [moved]))['state'] == 'void'


def test_untrusted_or_future_results_do_not_settle():
    e = evidence([{'name': 'A One', 'minutes': '20', 'pts': 20}])
    e['results_sha256'] = '0' * 64
    assert state(decision(), e)['state'] == 'pending'


def test_tracking_market_label_uses_stat_identity():
    d = decision(legs=[{'player': 'A One', 'market': 'Player REB', 'stat': 'REB', 'line': 8}])
    assert state(d, evidence([{'name': 'A One', 'minutes': '20', 'reb': 9}]))['state'] == 'won'
    e = evidence([{'name': 'A One', 'minutes': '20', 'pts': 20}])
    e['observed_at'] = '2026-12-17T00:00:00Z'
    assert state(decision(), e)['state'] == 'pending'


def test_settlement_event_accepted_by_ledger(tmp_path):
    from nba_engine.slips import ledger
    event = settle(decision(), evidence([]), NOW)
    assert ledger.append_settlement(tmp_path, event) == 'appended'


def test_missing_and_null_stats_are_pending():
    leg = {'player': 'A One', 'market': 'pra', 'line': 10}
    for player in ({'name': 'A One', 'minutes': '20', 'pts': 5, 'reb': 3},
                   {'name': 'A One', 'minutes': '20', 'pts': None, 'reb': 3, 'ast': 4}):
        result = state(decision(legs=[leg]), evidence([player]))['legs'][0]
        assert result['state'] == 'pending' and result['reason'] == 'stat_missing_or_invalid'


def test_wrong_team_same_name_stays_pending():
    leg = {'player': 'A One', 'team': 'BOS', 'market': 'pts', 'line': 10}
    result = state(decision(legs=[leg]), evidence([{'name': 'A One', 'team': 'LAL', 'minutes': '20', 'pts': 20}]))['legs'][0]
    assert result['state'] == 'pending' and result['reason'] == 'player_team_mismatch_or_missing'


def test_null_player_and_minutes_stay_pending():
    leg = {'player': 'A One', 'market': 'pts', 'line': 10}
    for players in ([None], [{'name': 'A One', 'minutes': None, 'pts': 0}]):
        result = state(decision(legs=[leg]), evidence(players))['legs'][0]
        assert result['state'] == 'pending' and result['reason']


def test_wrong_date_or_game_id_stays_pending():
    e = evidence([{'name': 'A One', 'minutes': '20', 'pts': 20}])
    brief = json.loads(e['results_bytes'])
    brief['date'] = '2026-12-13'
    e['results_bytes'] = json.dumps(brief).encode()
    e['results_sha256'] = hashlib.sha256(e['results_bytes']).hexdigest()
    result = state(decision(), e)['legs'][0]
    assert result['state'] == 'pending' and result['reason'] == 'results_date_mismatch_or_missing'
    brief['date'] = '2026-12-14'
    brief['games'][0]['game_id'] = 'espn:123'
    e['results_bytes'] = json.dumps(brief).encode()
    e['results_sha256'] = hashlib.sha256(e['results_bytes']).hexdigest()
    d = decision(); d['source']['game_id'] = 'espn:456'
    result = state(d, e)['legs'][0]
    assert result['state'] == 'pending' and result['reason'] == 'game_identity_mismatch_or_missing'


def inactive_briefs():
    game = {'away': {'team': 'BOS'}, 'home': {'team': 'LAL'}, 'status': 'Final',
            'final_score': 'BOS 100 - 99 LAL', 'sydney_date': '2026-12-15',
            'espn_event_id': '17', 'game_id': 'espn:17',
            'players': [{'name': 'B Two', 'team': 'LAL', 'minutes': '32', 'pts': 14}]}
    inactive = dict(name='A One', team='BOS', minutes='0', starter=False,
                    comment='Inactive (ESPN injuries: Out)', pts=0, ast=0, reb=0,
                    stl=0, blk=0, fg3m=0, tov=0)
    brief = {'_version': 'RESULTS_BRIEF_V1', 'date': '2026-12-14', 'games': [game]}
    raw = json.dumps(brief).encode()
    old = {**brief, 'games': [{**game, 'players': [inactive] + game['players']}]}
    return {'results_bytes': raw, 'results_sha256': hashlib.sha256(raw).hexdigest(),
            'observed_at': '2026-12-15T10:00:00Z', 'previous_results': {}}, old


def add_version(ev, brief):
    raw = json.dumps(brief).encode()
    sha = hashlib.sha256(raw).hexdigest()
    ev['previous_results'][sha] = raw
    ev.setdefault('previous_observed_at', {})[sha] = '2026-12-15T10:00:00Z'
    return sha


def test_verified_inactive_evidence_retains_source_hash_and_is_idempotent():
    ev, old = inactive_briefs()
    assert state(decision(), ev)['state'] == 'pending'
    sha = add_version(ev, old)
    event = settle(decision(), ev, NOW)
    assert event['source']['state'] == 'void'
    assert event['source']['legs'][0]['actual'] is None
    assert event['provenance']['confirmed_inactive'] == [
        {'espn_event_id': '17', 'team': 'BOS', 'player': 'A One', 'results_sha256': [sha]}]
    assert settle(decision(), ev, NOW) == event
    assert state(decision('return'), ev)['state'] == 'void_refund'
    ev['previous_results'][sha] += b' '
    assert state(decision(), ev)['state'] == 'pending'


def test_inactivity_requires_matching_final_explicit_identity_and_zero_stats():
    for changed in ({'team': 'OTHER'}, {'minutes': ''}, {'comment': ''}, {'starter': True},
                    {'name': 'A. One'}, {'pts': 1}, {'minutes': True}, {'tov': None}):
        ev, old = inactive_briefs()
        old['games'][0]['players'][0].update(changed)
        add_version(ev, old)
        assert state(decision(), ev)['state'] == 'pending', changed
    for changed in ({'espn_event_id': '18'}, {'status': 'in progress'}, {'game_id': 'espn:99'},
                    {'away': {'team': 'NYK'}}, {'sydney_date': None}, {'final_score': 'BOS 100 - 98 LAL'}):
        ev, old = inactive_briefs()
        old['games'][0].update(changed)
        add_version(ev, old)
        assert state(decision(), ev)['state'] == 'pending', changed
    ev, old = inactive_briefs()
    add_version(ev, old)
    d = decision()
    d['source']['legs'][0]['team'] = 'LAL'
    assert state(d, ev)['state'] == 'pending'
    assert state(decision(), dict(ev, observed_at='2026-12-17T00:00:00Z'))['state'] == 'pending'
    assert state(decision(), dict(ev, results_sha256='0'*64))['state'] == 'pending'
    old['games'][0]['players'][0]['minutes'] = '12'
    add_version(ev, old)
    assert state(decision(), ev)['state'] == 'pending'


def test_archive_cannot_override_a_current_player_or_use_a_partial_index():
    ev, old = inactive_briefs()
    add_version(ev, dict(old, index_partial=True))
    assert state(decision(), ev)['state'] == 'pending'
    add_version(ev, old)
    new = json.loads(ev['results_bytes'])
    new['games'][0]['players'].append(dict(name='A One', team='BOS', minutes='10', pts=11))
    raw = json.dumps(new).encode()
    ev.update(results_bytes=raw, results_sha256=hashlib.sha256(raw).hexdigest())
    assert state(decision(), ev)['state'] == 'won'
    assert 'confirmed_inactive' not in settle(decision(), ev, NOW)['provenance']


def test_inactive_archive_rejects_tampering_and_links(tmp_path):
    import pytest
    import nba_results_brief as archive
    assert archive.archived_results(tmp_path) == {}
    folder = tmp_path / '_results_brief_versions'
    folder.mkdir()
    sha = hashlib.sha256(b'{}').hexdigest()
    path = folder / (sha + '.json')
    path.write_bytes(b'{}')
    assert archive.archived_results(tmp_path) == {sha: b'{}'}
    path.write_bytes(b'{ }')
    with pytest.raises(ValueError):
        archive.archived_results(tmp_path)
    path.unlink()
    path.symlink_to(tmp_path / 'other')
    with pytest.raises(ValueError):
        archive.archived_results(tmp_path)


def test_inactive_version_requires_timely_observation():
    ev, old = inactive_briefs()
    sha = add_version(ev, old)
    ev['previous_observed_at'].pop(sha)
    assert state(decision(), ev)['state'] == 'pending'
    ev['previous_observed_at'][sha] = '2026-12-17T00:00:00Z'
    assert state(decision(), ev)['state'] == 'pending'
    ev['previous_observed_at'][sha] = '2026-12-15T10:00:00Z'
    assert state(decision(), ev)['state'] == 'void'


def test_writer_records_first_observation_without_dating_old_bytes(tmp_path):
    import nba_results_brief as archive
    path = tmp_path / 'Results_Brief_2026-12-14.json'
    old = b'{"old": true}'
    path.write_bytes(old)
    archive.write_results_brief(path, {'new': True})
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    first = archive.observations(tmp_path)
    assert sha in first
    assert hashlib.sha256(old).hexdigest() not in first
    archive.write_results_brief(path, {'new': True})
    assert archive.observations(tmp_path) == first


def test_future_conflict_cannot_veto_but_undated_conflict_does():
    ev, old = inactive_briefs()
    add_version(ev, old)
    expected = settle(decision(), ev, NOW)
    conflicting = json.loads(json.dumps(old))
    conflicting['games'][0]['players'][0]['minutes'] = '12'
    sha = add_version(ev, conflicting)
    ev['previous_observed_at'][sha] = '2026-12-17T00:00:00Z'
    assert settle(decision(), ev, NOW) == expected
    del ev['previous_observed_at'][sha]
    assert state(decision(), ev)['state'] == 'pending'
    ev['previous_observed_at'][sha] = 'invalid'
    assert state(decision(), ev)['state'] == 'pending'
    ev['previous_observed_at'][sha] = '2026-12-15T10:00:00Z'
    assert state(decision(), ev)['state'] == 'pending'


def test_observations_reject_bad_or_linked_sidecars(tmp_path):
    import pytest
    import nba_results_brief as archive
    path = tmp_path / 'results.json'
    archive.write_results_brief(path, {'a': 1})
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    sidecar = tmp_path / '_results_brief_observations' / (sha + '.json')
    sidecar.write_text(json.dumps({'sha256': '0' * 64, 'observed_at': '2026-12-15T10:00:00Z'}))
    with pytest.raises(ValueError):
        archive.observations(tmp_path)
    sidecar.unlink()
    sidecar.symlink_to(path)
    with pytest.raises(ValueError):
        archive.observations(tmp_path)


def test_partial_final_can_veto_but_never_support_archived_inactive():
    for reversed_order in (False, True):
        ev, old = inactive_briefs()
        conflict = json.loads(json.dumps(old))
        conflict['index_partial'] = True
        player = conflict['games'][0]['players'][0]
        player.update(minutes='13', pts=8, comment='')
        for value in ((conflict, old) if reversed_order else (old, conflict)):
            add_version(ev, value)
        assert state(decision(), ev)['state'] == 'pending'
        assert state(decision('return'), ev)['state'] == 'pending'
    ev, old = inactive_briefs()
    add_version(ev, dict(old, index_partial=True))
    assert state(decision(), ev)['state'] == 'pending'
    sha = add_version(ev, old)
    event = settle(decision(), ev, NOW)
    assert event['provenance']['confirmed_inactive'][0]['results_sha256'] == [sha]


def test_broken_team_identity_does_not_raise_or_void():
    from nba_engine.slips import settlement
    ev, old = inactive_briefs()
    add_version(ev, old)
    for malformed in ({}, [], None, {'team': ''}):
        game = dict(old['games'][0], home=malformed)
        assert settlement._archived_inactive(
            game, {'player':'A One'}, ev, '2026-12-15', '2026-12-14', NOW) is None


def test_independent_settlement_verified_alias_and_missing_identity():
    leg = {'player': 'Jabari Smith', 'roster_name': 'Jabari Smith Jr.', 'player_id': '4432639', 'team': 'BOS', 'market': 'pts', 'line': 10}
    players = [{'name': 'Jabari Smith Jr.', 'team': 'BOS', 'minutes': '30', 'pts': 20}]
    assert state(decision(legs=[leg]), evidence(players))['legs'][0]['state'] == 'won'
    for change in ({'player_id': None}, {'team': 'LAL'}, {'roster_name': 'Wrong Name'}):
        assert state(decision(legs=[{**leg, **change}]), evidence(players))['legs'][0]['state'] == 'pending'
    wrong = state(decision(legs=[{**leg, 'player_id': '1'}]), evidence(players))['legs'][0]
    assert wrong['reason'] == 'player_identity_unverified'


def test_legacy_alias_leg_without_identity_keeps_old_matching():
    """舊單冇 roster_name／player_id：沿用舊配對（名前綴 + 同姓唯一），唔會卡住。"""
    old = {'player': 'Cam Johnson', 'team': 'BOS', 'market': 'pts', 'line': 10}
    players = [{'name': 'Cameron Johnson', 'team': 'BOS', 'minutes': '30', 'pts': 14}]
    result = state(decision('return', legs=[old]), evidence(players))
    assert result['state'] == 'won' and result['legs'][0]['actual'] == 14
    # 舊配對本身都對唔上（Jr. 後綴）就同以前一樣 pending，唔會變差
    jabari = {'player': 'Jabari Smith', 'team': 'BOS', 'market': 'pts', 'line': 10}
    out = state(decision(legs=[jabari]), evidence([{'name': 'Jabari Smith Jr.', 'team': 'BOS', 'minutes': '30', 'pts': 20}]))
    assert out['legs'][0]['state'] == 'pending'


def test_verified_alias_inactive_archive_voids():
    ev, old = inactive_briefs()
    inactive = dict(old['games'][0]['players'][0], name='Jabari Smith Jr.')
    old = {**old, 'games': [{**old['games'][0], 'players': [inactive] + old['games'][0]['players'][1:]}]}
    add_version(ev, old)
    leg = {'player': 'Jabari Smith', 'roster_name': 'Jabari Smith Jr.', 'player_id': '4432639',
           'team': 'BOS', 'market': 'pts', 'line': 10}
    assert state(decision(legs=[leg]), ev)['state'] == 'void'
    assert state(decision(legs=[{**leg, 'player_id': '1'}]), ev)['state'] == 'pending'


def test_zero_minutes_with_activity_settles_and_without_evidence_waits():
    leg = {'player': 'A One', 'market': 'ast', 'line': 4.5}
    player = {'name': 'A One', 'minutes': '0:00', 'ast': 0, 'stl': 1}
    assert state(decision(legs=[leg]), evidence([player]))['legs'][0]['state'] == 'lost'
    player.pop('stl')
    assert state(decision(legs=[leg]), evidence([player]))['legs'][0]['state'] == 'pending'


def test_zero_minutes_no_stats_voids_after_deadline_with_reason():
    from datetime import timedelta
    leg = {'player': 'A One', 'market': 'ast', 'line': 4.5}
    player = {'name': 'A One', 'minutes': '0:00', 'comment': '', 'pts': 0, 'reb': 0, 'ast': 0, 'stl': 0, 'plus_minus': 0}
    for hours, expected in ((47, 'pending'), (49, 'void')):
        e = evidence([player])
        brief = json.loads(e['results_bytes'])
        brief['games'][0]['original_start_time'] = (NOW - timedelta(hours=hours)).isoformat()
        raw = json.dumps(brief).encode()
        e.update(results_bytes=raw, results_sha256=hashlib.sha256(raw).hexdigest())
        result = state(decision(legs=[leg]), e)['legs'][0]
        assert result['state'] == expected
    assert result['reason'] == 'zero_minutes_no_stats_48h'


def test_missing_minutes_with_activity_settles():
    leg = {'player': 'A One', 'market': 'ast', 'line': 2.5}
    for minutes in ('--', 0, None):
        player = {'name': 'A One', 'minutes': minutes, 'ast': 3}
        assert state(decision(legs=[leg]), evidence([player]))['legs'][0]['state'] == 'won'
