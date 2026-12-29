from copy import deepcopy
import json

import pytest

from nba_engine.slips import adapters, ledger, reconcile


@pytest.fixture
def groups():
    def row(kind):
        return {'id': kind, 'day': '2026-12-14', 'game_tag': kind, 'rule': 'v1',
                'odds': 2.5, 'stake': 1, 'state': 'pending', 'profit': None,
                'legs': [{'player': 'Player A', 'line': 10, 'price': 1.5, 'state': 'pending'}]}
    return {k: [row(k)] for k in ('sgm', 'featured', 'ladbrokes', 'return')}


def test_golden_replay_idempotent_and_settlement_update(tmp_path, groups):
    groups['featured'][0].update(state='void', void_reason='market_withdrawn')
    groups['sgm'][0]['legs'][0]['state'] = 'void'
    first = reconcile.reconcile('2026-12-14', tmp_path, groups)
    assert first['status'] == 'matched'
    assert reconcile.reconcile('2026-12-14', tmp_path, groups)['status'] == 'matched'
    assert len(ledger.project(tmp_path, '2026-12-14')) == 4
    groups['return'][0]['state'] = 'one_miss'
    assert reconcile.reconcile('2026-12-14', tmp_path, groups)['status'] == 'matched'
    projected = ledger.project(tmp_path, '2026-12-14')
    event = next(r['settlement']['source'] for r in projected if r['decision']['kind'] == 'return')
    assert event['profit_bonus'] == pytest.approx(-.3)


def test_changed_price_conflict_and_incomplete(tmp_path, groups):
    reconcile.reconcile('2026-12-14', tmp_path, groups)
    groups['sgm'][0]['odds'] = 3
    report = reconcile.reconcile('2026-12-14', tmp_path, groups, ['missing source'])
    assert report['status'] == 'incomplete'
    assert any(x['reason'] == 'decision hash conflict' for x in report['differences'])
    assert (tmp_path / 'conflicts' / '2026-12-14.jsonl').exists()


def test_duplicate_slot_is_reported(tmp_path, groups):
    groups['sgm'].append(deepcopy(groups['sgm'][0]))
    report = reconcile.reconcile('2026-12-14', tmp_path, groups)
    assert any(x['reason'] == 'duplicate legacy slot' for x in report['differences'])


def test_mirrors_late_price_without_repricing():
    row = {'day': '2026-12-14', 'game_tag': 'A_B', 'rule': 'x', 'odds': None,
           'published_at': '2026-12-14T12:00:00Z', 'start_time_utc': '2026-12-14T11:00:00Z',
           'state': 'pending', 'legs': []}
    decision, _ = adapters.featured(row)
    assert decision['source']['odds'] is None
    assert decision['source']['published_at'] == row['published_at']


def test_clv_update_settles_without_decision_conflict(tmp_path, groups):
    reconcile.reconcile('2026-12-14', tmp_path, groups)
    groups['featured'][0].update(clv={'pp': 2}, state='won', profit=1.5)
    report = reconcile.reconcile('2026-12-14', tmp_path, groups)
    assert report['status'] == 'matched'
    featured = next(x for x in ledger.project(tmp_path, '2026-12-14') if x['decision']['kind'] == 'featured')
    assert featured['settlement']['source']['clv'] == {'pp': 2}
    assert featured['settlement']['source']['state'] == 'won'


def test_actual_tampering_and_duplicate_reported(tmp_path, groups):
    import json
    groups['sgm'][0]['legs'].append({'player': 'B', 'line': 5})
    reconcile.reconcile('2026-12-14', tmp_path, groups)
    path = tmp_path / 'decisions' / '2026-12-14.jsonl'
    rows = [json.loads(x) for x in path.read_text().splitlines()]
    row = next(x for x in rows if x['kind'] == 'sgm')
    row['source']['legs'].reverse()
    rows.append(deepcopy(row))
    path.write_text(''.join(json.dumps(x) + '\n' for x in rows))
    report = reconcile.reconcile('2026-12-14', tmp_path, groups)
    assert report['status'] == 'different'
    assert {'decision mismatch', 'duplicate ledger decision'} <= {x['reason'] for x in report['differences']}


def test_no_bet_card_and_missing_source(tmp_path, groups):
    card = {'target_date': '2026-12-14', 'state': 'NO_BET', 'rule': 'v1'}
    report = reconcile.reconcile('2026-12-14', tmp_path, groups, ['missing source'], [card])
    assert report['status'] == 'incomplete'
    assert any(x['decision']['kind'] == 'return_card' for x in ledger.project(tmp_path, '2026-12-14'))


def test_default_dry_run_leaves_source_untouched(tmp_path, monkeypatch):
    source = tmp_path / 'source'
    source.mkdir()
    (source / 'data').write_text('original')
    before = {p.relative_to(source): (p.stat().st_mtime_ns, p.read_bytes()) for p in source.rglob('*') if p.is_file()}
    def legacy(day, cache_dir):
        (cache_dir / 'reports').mkdir(parents=True)
        (cache_dir / 'reports' / 'cache').write_text('cache')
        return {}, [], []
    monkeypatch.setattr(reconcile, '_legacy', legacy)
    assert reconcile.main(['--day', '2026-12-14', '--root', str(source)]) == 0
    after = {p.relative_to(source): (p.stat().st_mtime_ns, p.read_bytes()) for p in source.rglob('*') if p.is_file()}
    assert before == after


def test_dry_run_export_cache_and_missing_market_source(tmp_path, monkeypatch, capsys):
    import json
    from pathlib import Path
    repo = Path(__file__).resolve().parents[5]
    monkeypatch.syspath_prepend(str(repo / 'Horse_Racing_Dashboard'))
    monkeypatch.syspath_prepend(str(repo / '.agents' / 'skills' / 'nba'))
    from backend.services import nba_tracking
    from nba_daily_auto import nba_bonus_sgm, nba_market_ledger
    source = tmp_path / 'source'
    source.mkdir()
    cards = source / 'cards.jsonl'
    cards.write_text(json.dumps({'target_date': '2026-12-14', 'picks': []}) + '\n')
    monkeypatch.setattr(nba_bonus_sgm, 'RECORDS', cards)
    monkeypatch.setattr(nba_market_ledger, 'read_root', lambda: source)
    def export(repo, cache_dir=None, *, cards_only, target_date):
        assert cards_only and target_date == '2026-12-14'
        cache_dir.mkdir(parents=True, exist_ok=True)
        (cache_dir / 'cache').write_text('cached')
        return {'status': 'valid', 'covered_dates': ['2026-12-14']}
    monkeypatch.setattr(nba_tracking, 'export_tracking', export)
    before = {p.relative_to(source): (p.stat().st_mtime_ns, p.read_bytes()) for p in source.rglob('*') if p.is_file()}
    assert reconcile.main(['--day', '2026-12-14', '--root', str(source)]) == 1
    result = json.loads(capsys.readouterr().out)
    assert result['status'] == 'incomplete'
    assert 'market ledger source missing for day' in result['incomplete']
    assert result['return_cards'] == 1
    assert before == {p.relative_to(source): (p.stat().st_mtime_ns, p.read_bytes()) for p in source.rglob('*') if p.is_file()}


def test_missing_ladbrokes_files_are_incomplete(tmp_path, monkeypatch):
    from pathlib import Path
    repo = Path(__file__).resolve().parents[5]
    monkeypatch.syspath_prepend(str(repo / 'Horse_Racing_Dashboard'))
    monkeypatch.syspath_prepend(str(repo / '.agents' / 'skills' / 'nba'))
    from backend.services import nba_tracking
    from nba_daily_auto import nba_bonus_sgm, nba_market_ledger
    day = '2026-12-14'
    folder = tmp_path / (day + ' NBA Analysis')
    folder.mkdir()
    (tmp_path / 'ledger').mkdir()
    (tmp_path / 'ledger' / (day + '.jsonl')).write_text('')
    cards = tmp_path / 'cards.jsonl'
    cards.write_text('{"target_date":"2026-12-14","picks":[]}\n')
    monkeypatch.setattr(nba_bonus_sgm, 'RECORDS', cards)
    monkeypatch.setattr(nba_market_ledger, 'read_root', lambda: tmp_path)
    monkeypatch.setattr(nba_tracking, '_tracking_roots', lambda _: [tmp_path])
    monkeypatch.setattr(nba_tracking, 'export_tracking', lambda *a, **k: {
        'status': 'valid', 'covered_dates': [day], 'ladbrokes_inception_date': day,
        'ladbrokes_scanned_days': [day]})
    _, reasons, _ = reconcile._legacy(day, tmp_path / 'cache')
    assert 'ladbrokes source files missing for day' in reasons


def test_ladbrokes_per_game_missing_and_no_bet(tmp_path, monkeypatch):
    import json
    from pathlib import Path
    repo = Path(__file__).resolve().parents[5]
    monkeypatch.syspath_prepend(str(repo / 'Horse_Racing_Dashboard'))
    monkeypatch.syspath_prepend(str(repo / '.agents' / 'skills' / 'nba'))
    from backend.services import nba_tracking
    from nba_daily_auto import nba_bonus_sgm, nba_market_ledger
    day = '2026-12-14'
    folder = tmp_path / (day + ' NBA Analysis')
    folder.mkdir()
    (folder / 'Ladbrokes_SGM_NOP_SAC.json').write_text('{}')
    (folder / 'Ladbrokes_Capture.log').write_text(json.dumps({
        'capture': {'written': ['NOP_SAC'], 'unmatched': ['LAC_SAS']},
        'paper_arm': {'written': ['NOP_SAC'], 'skipped': {'LAC_SAS': 'missing odds'}}}))
    (tmp_path / 'ledger').mkdir()
    (tmp_path / 'ledger' / (day + '.jsonl')).write_text('')
    cards = tmp_path / 'cards.jsonl'
    cards.write_text(json.dumps({'target_date': day, 'picks': []}) + '\n')
    monkeypatch.setattr(nba_bonus_sgm, 'RECORDS', cards)
    monkeypatch.setattr(nba_market_ledger, 'read_root', lambda: tmp_path)
    monkeypatch.setattr(nba_tracking, '_tracking_roots', lambda _: [tmp_path])
    monkeypatch.setattr(nba_tracking, 'export_tracking', lambda *a, **k: {
        'status': 'valid', 'covered_dates': [day], 'ladbrokes_inception_date': day,
        'ladbrokes_scanned_days': [day], 'ladbrokes_activity': [
            {'id': 'no-bet', 'day': day, 'game_tag': 'NOP_SAC', 'decision': 'NO_BET',
             'no_bet_reason': 'no_c_combo'}]})
    groups, reasons, frozen = reconcile._legacy(day, tmp_path / 'cache')
    report = reconcile.reconcile(day, tmp_path / 'shadow', groups, reasons, frozen)
    assert report['status'] == 'incomplete'
    assert any('LAC_SAS' in reason and 'missing odds' in reason for reason in reasons)
    entry = next(x for x in ledger.project(tmp_path / 'shadow', day)
                 if x['decision']['kind'] == 'ladbrokes')
    assert entry['decision']['source']['decision'] == 'NO_BET'
    assert report['legacy_buckets']['ladbrokes|legacy-unknown|ladbrokes']['bets'] == 0


def test_production_snapshot_defines_expected_games(tmp_path):
    from nba_engine.slips.reconcile import _production_games
    day = tmp_path / '2026-12-14 NBA Analysis'
    prod = day / 'snapshots' / 'production'
    prod.mkdir(parents=True)
    (prod / 'manifest.json').write_text(json.dumps({'snapshot_role': 'production'}))
    for tag in ('LAC_SAS', 'NOP_SAC'):
        (prod / f'Sportsbet_Odds_{tag}.json').write_text('{}')
    refresh = day / 'snapshots' / 'refresh'
    refresh.mkdir()
    (refresh / 'manifest.json').write_text(json.dumps({'snapshot_role': 'final_refresh'}))
    (refresh / 'Sportsbet_Odds_ZZZ_YYY.json').write_text('{}')
    games, found = _production_games([day])
    assert found and games == {'LAC_SAS', 'NOP_SAC'}
    assert _production_games([tmp_path / 'empty']) == (set(), False)


def test_independent_writes_new_event_and_compares_leg_and_refunds(tmp_path):
    import hashlib
    from datetime import datetime, timezone
    day = '2026-12-14'
    row = {'day': day, 'target_date': day, 'game_tag': 'BOS_LAL', 'odds': 3,
           'state': 'one_miss', 'legs': [{'player': 'A One', 'team': 'BOS', 'market': 'pts',
                                           'line': 10, 'outcome': 'hit', 'actual': 20}]}
    raw = json.dumps({'_version': 'RESULTS_BRIEF_V1', 'date': '2026-12-13', 'games': [{'away': {'team': 'BOS'},
        'home': {'team': 'LAL'}, 'status': 'Final', 'players': [
            {'name': 'A One', 'team': 'BOS', 'minutes': '20', 'pts': 5}]}]}).encode()
    evidence = {'results_bytes': raw, 'results_sha256': hashlib.sha256(raw).hexdigest(),
                'observed_at': '2026-12-14T00:00:00Z'}
    report = reconcile.reconcile(day, tmp_path, {'return': [row]}, independent=True,
                                 evidence=evidence, as_of=datetime(2026, 12, 15, tzinfo=timezone.utc))
    fields = {d.get('field') for d in report['differences']}
    assert {'legs[0].state', 'legs[0].actual'} <= fields
    projected = ledger.project(tmp_path, day)[0]['settlement']
    assert projected['source']['legs'][0]['actual'] == 5
    assert projected['evidence_hash'] == ledger.evidence_hash(projected)
    assert projected['source']['profit_bonus'] == pytest.approx(-.3)


def test_bet_return_inception_exempts_earlier_days(tmp_path, monkeypatch):
    from pathlib import Path
    repo = Path(__file__).resolve().parents[5]
    monkeypatch.syspath_prepend(str(repo / 'Horse_Racing_Dashboard'))
    from backend.services import nba_tracking
    from nba_daily_auto import nba_bonus_sgm, nba_market_ledger
    monkeypatch.setattr(nba_bonus_sgm, 'RECORDS', tmp_path / 'missing')
    monkeypatch.setattr(nba_market_ledger, 'read_root', lambda: tmp_path)
    monkeypatch.setattr(nba_tracking, 'export_tracking', lambda *a, **k: {
        'status': 'valid', 'covered_dates': ['2026-12-08', '2026-12-09']})
    _, before, _ = reconcile._legacy('2026-12-08')
    _, after, _ = reconcile._legacy('2026-12-09')
    assert not any('Bet Return' in reason for reason in before)
    assert 'Bet Return frozen card missing' in after
    assert 'Bet Return source file missing' in after


@pytest.mark.parametrize('legacy_state,new_state', [('one_miss', 'one_miss'), ('one_miss', 'void_refund')])
def test_independent_compares_return_refunds(tmp_path, monkeypatch, legacy_state, new_state):
    from nba_engine.slips import settlement
    def fake_settle(decision, evidence, as_of):
        event = {'day': decision['day'], 'slip_id': decision['slip_id'],
                 'source': {'state': new_state, 'profit': -1 if new_state == 'one_miss' else None,
                            'profit_bonus': -.5 if new_state == 'one_miss' else None,
                            'profit_cash': 0 if new_state == 'one_miss' else None, 'legs': []}}
        event['evidence_hash'] = ledger.evidence_hash(event)
        return event
    monkeypatch.setattr(settlement, 'settle', fake_settle)
    row = {'day': '2026-12-14', 'odds': 2, 'state': legacy_state, 'legs': []}
    report = reconcile.reconcile('2026-12-14', tmp_path, {'return': [row]}, independent=True)
    fields = {item.get('field') for item in report['differences']}
    assert 'profit_bonus' in fields
    if new_state == 'void_refund':
        assert {'state', 'profit_cash'} <= fields


def test_return_swapped_legs_are_different(tmp_path, monkeypatch):
    from nba_engine.slips import settlement
    def fake(decision, evidence, as_of):
        event = {'day': decision['day'], 'slip_id': decision['slip_id'],
                 'source': {'state': 'one_miss', 'profit': -1, 'profit_bonus': -.3, 'profit_cash': 0,
                            'legs': [{'state': 'lost', 'actual': 5}, {'state': 'won', 'actual': 15}]}}
        event['evidence_hash'] = ledger.evidence_hash(event)
        return event
    monkeypatch.setattr(settlement, 'settle', fake)
    row = {'day': '2026-12-14', 'odds': 3, 'state': 'one_miss',
           'legs': [{'outcome': 'hit', 'actual': 15}, {'outcome': 'miss', 'actual': 5}]}
    report = reconcile.reconcile('2026-12-14', tmp_path, {'return': [row]}, independent=True)
    assert {'legs[0].state', 'legs[1].state'} <= {d.get('field') for d in report['differences']}


def test_missing_return_leg_comparison_field_is_difference(tmp_path, monkeypatch):
    from nba_engine.slips import settlement
    def fake(decision, evidence, as_of):
        event = {'day': decision['day'], 'slip_id': decision['slip_id'],
                 'source': {'state': 'pending', 'profit': None, 'profit_bonus': None,
                            'profit_cash': None, 'legs': [{'state': 'pending', 'actual': None}]}}
        event['evidence_hash'] = ledger.evidence_hash(event)
        return event
    monkeypatch.setattr(settlement, 'settle', fake)
    row = {'day': '2026-12-14', 'state': 'pending', 'legs': [{'player': 'A'}]}
    report = reconcile.reconcile('2026-12-14', tmp_path, {'return': [row]}, independent=True)
    assert {d.get('field') for d in report['differences'] if d.get('reason') == 'legacy comparison field missing'} == {'legs[0].state', 'legs[0].actual'}


def test_observation_must_share_folder_with_archived_bytes(tmp_path, monkeypatch):
    import hashlib
    from backend.services import nba_tracking
    monkeypatch.setattr(nba_tracking, '_tracking_roots', lambda _: [tmp_path])
    first = tmp_path / '2026-12-15 NBA Analysis first'
    second = tmp_path / '2026-12-15 NBA Analysis second'
    first.mkdir()
    second.mkdir()
    current = json.dumps({'_version': 'RESULTS_BRIEF_V1', 'date': '2026-12-14', 'games': []}).encode()
    old = b'{"old": true}'
    sha = hashlib.sha256(old).hexdigest()
    for folder in (first, second):
        (folder / 'Results_Brief_2026-12-14.json').write_bytes(current)
    (first / '_results_brief_versions').mkdir()
    (first / '_results_brief_versions' / (sha + '.json')).write_bytes(old)
    (second / '_results_brief_observations').mkdir()
    (second / '_results_brief_observations' / (sha + '.json')).write_text(
        json.dumps({'sha256': sha, 'observed_at': '2026-12-15T10:00:00Z'}))
    evidence, errors = reconcile._raw_evidence('2026-12-15')
    assert not errors
    assert evidence['previous_results'][sha] == old
    assert sha not in evidence['previous_observed_at']
    from nba_results_brief import partial_index_marker
    partial_index_marker(second / 'Results_Brief_2026-12-14.json').touch()
    evidence, errors = reconcile._raw_evidence('2026-12-15')
    assert errors == ['invalid or partial results brief'] and evidence['results_bytes'] is None
    (second / 'Results_Brief_2026-12-14.json').unlink()
    evidence, errors = reconcile._raw_evidence('2026-12-15')
    assert errors == ['invalid or partial results brief'] and evidence['results_bytes'] is None


def test_raw_evidence_reads_availability_like_tracking(tmp_path, monkeypatch):
    """同 nba_tracking 一樣用 nba_featured_availability.read()：正本唔見咗而 .last 在 = error，照帶返上次結果。"""
    from pathlib import Path
    from backend.services import nba_tracking
    monkeypatch.syspath_prepend(str(Path(reconcile.__file__).resolve().parents[2] / 'nba_daily_auto'))
    import nba_featured_availability as fa
    monkeypatch.setattr(nba_tracking, '_tracking_roots', lambda _: [tmp_path])
    folder = tmp_path / '2026-12-15 NBA Analysis'
    folder.mkdir()
    brief = json.dumps({'_version': 'RESULTS_BRIEF_V1', 'date': '2026-12-14', 'games': []})
    (folder / 'Results_Brief_2026-12-14.json').write_text(brief)
    entry = {'pick': ['A', 'pts', 10.5, 'over'], 'withdrawn_at': '2026-12-15T08:00:00+11:00'}
    _, errors = reconcile._raw_evidence('2026-12-15')
    assert not errors                                                     # 從未對過盤 = 正常
    fa.last_copy(folder).write_text(json.dumps({'BOS_LAL': entry}))
    evidence, errors = reconcile._raw_evidence('2026-12-15')
    assert errors == [f'invalid availability: {folder / fa.FILE}']
    assert evidence['availability'] == [{**entry, 'game_tag': 'BOS_LAL'}]


def test_archive_failure_discards_all_unpaired_observation_times(tmp_path, monkeypatch):
    import hashlib
    from backend.services import nba_tracking
    import nba_results_brief as archive

    monkeypatch.setattr(nba_tracking, '_tracking_roots', lambda _: [tmp_path])
    raw = json.dumps({'_version':'RESULTS_BRIEF_V1', 'date':'2026-12-14', 'games':[]}).encode()
    for label in ('one', 'two'):
        folder = tmp_path / ('2026-12-15 NBA Analysis ' + label)
        folder.mkdir()
        (folder / 'Results_Brief_2026-12-14.json').write_bytes(raw)
    old = b'{"old":true}'
    sha = hashlib.sha256(old).hexdigest()
    calls = []

    def snapshots(folder):
        calls.append(folder)
        if len(calls) == 2:
            raise ValueError('bad second archive')
        return {sha: old}

    monkeypatch.setattr(archive, 'archived_results', snapshots)
    monkeypatch.setattr(archive, 'observations', lambda _: {sha:'2026-12-15T10:00:00Z'})
    result, errors = reconcile._raw_evidence('2026-12-15')
    assert len(calls) == 2 and errors
    assert result['previous_results'] == result['previous_observed_at'] == {}


def test_pending_only_preserves_settled_on_evidence_failure_and_recovers(tmp_path):
    import hashlib
    from datetime import datetime, timedelta, timezone

    now = datetime.now(timezone.utc)
    day = now.date().isoformat()
    previous_day = (now.date() - timedelta(days=1)).isoformat()
    row = {'day': day, 'target_date': day, 'game_tag': 'BOS_LAL', 'odds': 3,
           'state': 'won', 'legs': [{'player': 'A One', 'team': 'BOS', 'market': 'pts',
                                     'line': 10, 'outcome': 'hit', 'actual': 20}]}
    def evidence(players):
        raw = json.dumps({'_version': 'RESULTS_BRIEF_V1', 'date': previous_day,
                          'games': [{'away': {'team': 'BOS'}, 'home': {'team': 'LAL'},
                                     'status': 'Final', 'players': players}]}).encode()
        return {'results_bytes': raw, 'results_sha256': hashlib.sha256(raw).hexdigest(),
                'observed_at': now.isoformat()}
    complete = evidence([{'name': 'A One', 'team': 'BOS', 'minutes': '20', 'pts': 20}])
    missing = evidence([])
    groups = {'return': [row]}
    reconcile.reconcile(day, tmp_path, groups, independent=True, evidence=complete, pending_only=True, as_of=now)
    path = tmp_path / 'settlements' / (day + '.jsonl')
    original = path.read_bytes()
    report = reconcile.reconcile(day, tmp_path, groups, ['invalid availability'],
                                 independent=True, evidence=None, pending_only=True, evidence_failed=True, as_of=now)
    assert report['status'] == 'incomplete'
    assert path.read_bytes() == original
    reconcile.reconcile(day, tmp_path, groups, independent=True, evidence=complete, pending_only=True, as_of=now)
    assert path.read_bytes() == original

    pending_root = tmp_path / 'pending'
    reconcile.reconcile(day, pending_root, groups, independent=True, evidence=missing, pending_only=True, as_of=now)
    assert ledger.project(pending_root, day)[0]['settlement']['source']['state'] == 'pending'
    reconcile.reconcile(day, pending_root, groups, independent=True, evidence=complete, pending_only=True, as_of=now)
    assert ledger.project(pending_root, day)[0]['settlement']['source']['state'] == 'won'


def test_recover_when_correct_event_already_exists_in_history(tmp_path):
    from datetime import date
    day = date.today().isoformat()
    decision, won = adapters.adapt('featured', {'day': day, 'game_tag': 'BOS_LAL', 'state': 'won'})
    pending = {**won, 'source': {**won['source'], 'state': 'pending'}}
    ledger.append_decision(tmp_path, decision)
    ledger.append_settlement(tmp_path, won)
    ledger.append_settlement(tmp_path, pending)
    assert ledger.append_settlement(tmp_path, won) == 'appended'
    assert ledger.project(tmp_path, day)[0]['settlement']['source']['state'] == 'won'
    assert ledger.append_settlement(tmp_path, won) == 'duplicate'


def test_pending_only_rechecks_settled_legs_without_writing(tmp_path):
    import hashlib
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc)
    day = now.date().isoformat()
    row = {'day': day, 'game_tag': 'BOS_LAL', 'odds': 3, 'state': 'lost', 'profit': -1,
           'legs': [{'player': 'A One', 'team': 'BOS', 'market': 'ast', 'line': 4,
                     'state': 'won', 'actual': 4},
                    {'player': 'B Two', 'team': 'BOS', 'market': 'pts', 'line': 10,
                     'state': 'lost', 'actual': 2}]}
    def evidence(assists):
        raw = json.dumps({'_version': 'RESULTS_BRIEF_V1', 'date': (now.date() - timedelta(days=1)).isoformat(),
                          'games': [{'away': {'team': 'BOS'}, 'home': {'team': 'LAL'}, 'status': 'Final',
                                     'players': [{'name': 'A One', 'team': 'BOS', 'minutes': '20', 'ast': assists},
                                                 {'name': 'B Two', 'team': 'BOS', 'minutes': '20', 'pts': 2}]}]}).encode()
        return {'results_bytes': raw, 'results_sha256': hashlib.sha256(raw).hexdigest(), 'observed_at': now.isoformat()}
    groups = {'ladbrokes': [row]}
    reconcile.reconcile(day, tmp_path, groups, independent=True, evidence=evidence(4), pending_only=True, as_of=now)
    assert ledger.project(tmp_path, day)[0]['settlement']['source']['state'] == 'lost'
    path = tmp_path / 'settlements' / (day + '.jsonl')
    original = path.read_bytes()
    for _ in range(2):
        report = reconcile.reconcile(day, tmp_path, groups, independent=True, evidence=evidence(3), pending_only=True, as_of=now)
        assert report['status'] == 'different'
        assert {'legs[0].state', 'legs[0].actual'} <= {d.get('field') for d in report['differences']}
        assert path.read_bytes() == original


def test_pending_only_revisits_lost_slip_with_pending_leg(tmp_path):
    import hashlib
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc)
    day = now.date().isoformat()
    start = now - timedelta(hours=49)
    row = {'day': day, 'game_tag': 'BOS_LAL', 'odds': 3, 'state': 'lost', 'profit': -1,
           'legs': [{'player': 'A One', 'team': 'BOS', 'market': 'pts', 'line': 10, 'state': 'pending', 'actual': None},
                    {'player': 'B Two', 'team': 'BOS', 'market': 'pts', 'line': 10, 'state': 'lost', 'actual': 2}]}
    raw = json.dumps({'_version': 'RESULTS_BRIEF_V1', 'date': (now.date() - timedelta(days=1)).isoformat(),
                      'games': [{'away': {'team': 'BOS'}, 'home': {'team': 'LAL'}, 'status': 'Final',
                                 'original_start_time': start.isoformat(),
                                 'players': [{'name': 'A One', 'team': 'BOS', 'minutes': '0:00', 'pts': 0},
                                             {'name': 'B Two', 'team': 'BOS', 'minutes': '20', 'pts': 2}]}]}).encode()
    evidence = {'results_bytes': raw, 'results_sha256': hashlib.sha256(raw).hexdigest(),
                'observed_at': (start + timedelta(hours=1)).isoformat()}
    groups = {'ladbrokes': [row]}
    reconcile.reconcile(day, tmp_path, groups, independent=True, evidence=evidence, as_of=start + timedelta(hours=5), pending_only=True)
    initial = ledger.project(tmp_path, day)[0]['settlement']['source']
    assert initial['state'] == 'lost' and initial['legs'][0]['state'] == 'pending'
    reconcile.reconcile(day, tmp_path, groups, independent=True, evidence=evidence, as_of=now, pending_only=True)
    result = ledger.project(tmp_path, day)[0]['settlement']['source']
    assert result['state'] == 'void' and result['legs'][0]['state'] == 'void'


def test_incomplete_ladbrokes_game_does_not_block_other_slips(tmp_path, groups):
    day = '2026-12-14'
    report = reconcile.reconcile(day, tmp_path, groups,
                                 ['ladbrokes incomplete game ladbrokes: missing valid SGM result'],
                                 pending_only=True)
    assert report['status'] == 'incomplete'
    assert {r['decision']['kind'] for r in ledger.project(tmp_path, day)} == {'sgm', 'featured', 'return'}
