from datetime import datetime, timedelta, timezone
from pathlib import Path
import hashlib
import json
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import pytest


@pytest.mark.parametrize('arm', ['sb_early', 'sb_place_early'])
def test_sb_fit_identity_requires_current_model_arm_version_and_switch_day(arm):
    row = {'arm': arm, 'code_version': b.CODE_VERSIONS[arm], 'model_version': 'current', 'day': '2026-12-18'}
    assert b.sb_training_identity_matches(row, arm, 'current')
    for field, value in [('arm', 'other'), ('code_version', 'old'), ('model_version', 'old'), ('day', '2026-12-17')]:
        assert not b.sb_training_identity_matches({**row, field: value}, arm, 'current')
    assert not b.sb_training_identity_matches(row, arm, None)

import au_benter_stage2 as b


def test_cutoff_and_no_quote():
    start = datetime(2026, 12, 16, 3, tzinfo=timezone.utc)
    def snap(t, price):
        return {'captured_at': t.isoformat(), 'races': {'1': {'1': {'Sportsbet-FixedWin': price}}}}
    before = snap(start - timedelta(minutes=11), 3)
    after = snap(start - timedelta(minutes=9), 9)
    selected = b.select_quote([after, before], '1', start, start - timedelta(minutes=10))
    assert selected['runners']['1']['Sportsbet-FixedWin'] == 3
    assert len(selected['sha256']) == 64
    assert b.select_quote([after], '1', start, start - timedelta(minutes=10)) is None
    with pytest.raises(ValueError):
        b.select_quote([before], '1', start, start - timedelta(minutes=11))
    with pytest.raises(ValueError):
        b.select_quote([before, before], '1', start, start - timedelta(minutes=10))


def test_market_and_calibration_guards():
    market = b.market_probs({'1': {'Sportsbet-FixedWin': 2}, '2': {'Sportsbet-FixedWin': 2}}, ['1', '2'])
    assert market['1'] == pytest.approx(.5)
    assert b.fundamental_probs({'1': 1, '2': 2}, {'status': 'insufficient'}, '2026-12-16') is None
    assert b.combine(None, market, 0, 1) is None
    with pytest.raises(ValueError):
        b.fundamental_probs({'1': 1, '2': 2}, {'status': 'ok', 'fit_until': '2026-12-16', 'beta_win': 1}, '2026-12-16')
    f = b.fundamental_probs({'1': 1, '2': 2}, {'status': 'ok', 'fit_until': '2026-12-15', 'beta_win': 1}, '2026-12-16')
    assert b.combine(f, market, 0, 1) == pytest.approx(market)
    with pytest.raises(ValueError):
        b.market_probs({'1': {'Sportsbet-FixedWin': 2}}, ['1', '2'])


def test_warmup_future_days_rejected():
    assert b.coefficients([], ['2026-12-01'], '2026-12-16')['version'] == 'warmup'
    with pytest.raises(ValueError):
        b.coefficients([], ['2026-12-16'], '2026-12-16')


def test_append_only(tmp_path):
    path = tmp_path / 'stage2.jsonl'
    assert b.append_once(path, {'meeting': 'a', 'race': 1, 'p': .2})
    previous = path.read_bytes()
    assert not b.append_once(path, {'meeting': 'a', 'race': 1, 'p': .8})
    assert path.read_bytes() == previous
    assert b.append_once(path, {'meeting': 'a', 'race': 2, 'p': .8})
    assert path.read_bytes().startswith(previous)


def test_refit_cadence_excludes_newer_results(monkeypatch):
    from datetime import date
    from types import SimpleNamespace
    import scipy.optimize

    observed = []
    def fake_minimize(loss, initial, method):
        observed.append(loss(initial))
        return SimpleNamespace(success=True, x=initial)
    monkeypatch.setattr(scipy.optimize, 'minimize', fake_minimize)
    days = [(date(2026, 1, 1) + timedelta(days=i)).isoformat() for i in range(27)]
    race = {'f': {'1': .7, '2': .3}, 'pi': {'1': .6, '2': .4}, 'winner': '1'}
    old = {**race, 'day': days[0]}
    newer = {**race, 'day': days[20], 'winner': '2'}
    first = b.coefficients([old, newer], days[:20], '2026-02-01')
    repeated = b.coefficients([old, newer], days[:21], '2026-02-01')
    assert first == repeated
    assert observed[0] == observed[1]
    later = b.coefficients([old, newer], days, '2026-02-01')
    assert later['fit_until'] == days[26]
    assert observed[2] > observed[1]


def test_betfair_cutoff_names_scratches_and_price_fallback():
    start = datetime(2026, 12, 16, 3, tzinfo=timezone.utc)
    cat = {'type': 'WIN', 'market': '1', 'start': start.isoformat(), 'runners': [
        {'id': 1, 'name': "O'Brien (AUS)"}, {'id': 2, 'name': 'Two'},
        {'id': 3, 'name': 'Scratched'}]}
    def snap(minutes, runners):
        return {'market': '1', 'start': start.isoformat(),
                'ts': (start - timedelta(minutes=minutes)).timestamp() * 1000,
                'status': 'OPEN', 'inplay': False, 'delayed': True, 'runners': runners}
    runners = [{'id': 1, 'status': 'ACTIVE', 'back': 2, 'lay': 3, 'ltp': 10},
               {'id': 2, 'status': 'ACTIVE', 'back': 3, 'lay': 6, 'ltp': 4},
               {'id': 3, 'status': 'REMOVED'}]
    q = b.betfair_quote(cat, [snap(11, runners), snap(9, [])],
                        ['OBrien', 'Two', 'Scratched'])
    assert q['status'] == 'ok'
    assert q['prices'] == {'OBrien': 2.5, 'Two': 4}
    assert sum(q['pi'].values()) == pytest.approx(1)
    assert q['delayed'] is True
    assert b.betfair_quote(cat, [snap(9, runners)], ['OBrien', 'Two'])['status'] == 'no_quote'
    assert b.betfair_quote(cat, [snap(11, runners)], ['Missing', 'Two'])['status'] == 'no_match'
    runners[1]['ltp'] = None
    assert b.betfair_quote(cat, [snap(11, runners)], ['OBrien', 'Two'])['status'] == 'no_quote'
    assert b.betfair_quote(cat, [snap(11, runners), snap(11, runners)], ['OBrien', 'Two'])['status'] == 'no_quote'


def test_betfair_recorder_files(tmp_path):
    assert b.betfair_files(tmp_path / 'offline', '2026-12-16', 'Venue', 1, ['A', 'B'])['status'] == 'offline'
    folder = tmp_path / '2026-12-16'
    folder.mkdir()
    cat = {'type': 'WIN', 'market': '1', 'venue': 'Venue', 'name': 'R1 1200m',
           'start': '2026-12-16T03:00:00Z',
           'runners': [{'id': 1, 'name': 'A'}, {'id': 2, 'name': 'B'}]}
    snap = {'market': '1', 'start': cat['start'], 'ts': 1797389400000,
            'status': 'OPEN', 'inplay': False, 'delayed': False,
            'runners': [{'id': 1, 'status': 'ACTIVE', 'back': 2, 'lay': 2},
                        {'id': 2, 'status': 'ACTIVE', 'back': 2, 'lay': 2}]}
    (folder / 'catalogue.jsonl').write_text(json.dumps(cat) + '\n')
    raw = (json.dumps(snap) + '\n').encode()
    (folder / 'snapshots.jsonl').write_bytes(raw)
    result = b.betfair_files(tmp_path, '2026-12-16', 'Venue', 1, ['A', 'B'])
    assert result['status'] == 'ok'
    assert result['snapshots_sha256'] == hashlib.sha256(raw).hexdigest()
    with (folder / 'catalogue.jsonl').open('a') as fh:
        fh.write(json.dumps(cat) + '\n')
    assert b.betfair_files(tmp_path, '2026-12-16', 'Venue', 1, ['A', 'B'])['status'] == 'no_match'


def test_append_key_includes_arm(tmp_path):
    path = tmp_path / 'rows'
    assert b.append_once(path, {'meeting': 'm', 'race': 1, 'arm': 'bf_t10'})
    assert b.append_once(path, {'meeting': 'm', 'race': 1, 'arm': 'sb_early'})
    assert not b.append_once(path, {'meeting': 'm', 'race': 1, 'arm': 'bf_t10'})


def test_offline_and_retry(tmp_path):
    from datetime import date
    root = tmp_path / 'output'
    for day in ('2026-12-08', '2026-12-09', '2026-12-15'):
        assert b.run_day(day, data_root=tmp_path, output_root=root,
                         log_root=tmp_path / 'unmounted')['status'] == 'offline'
    assert [d.isoformat() for d in b.retry_days(root, date(2026, 12, 16))] == [
        '2026-12-09', '2026-12-15', '2026-12-16']
    b._status(root, '2026-12-15', 'ok')
    assert '2026-12-15' not in [d.isoformat() for d in b.retry_days(root, date(2026, 12, 16))]


def test_missing_start_keeps_unsettled_seal_in_seven_day_retry(tmp_path):
    from datetime import date
    day = '2026-12-18'
    b._status(tmp_path, day, 'ok', missing_start=[['other', 2]])
    b.append_once(tmp_path / 'AU_Benter_Stage2.jsonl',
                  {'day': day, 'meeting': 'venue', 'race': 3, 'arm': 'bf_t10'})
    assert date(2026, 12, 18) in b.retry_days(tmp_path, date(2026, 12, 19))
    assert date(2026, 12, 18) in b.retry_days(tmp_path, date(2026, 12, 25))
    assert date(2026, 12, 18) not in b.retry_days(tmp_path, date(2026, 12, 26))
    b.append_once(tmp_path / 'AU_Benter_Stage2_Results.jsonl',
                  {'day': day, 'meeting': 'venue', 'race': 3, 'status': 'matched'})
    assert b.retry_days(tmp_path, date(2026, 12, 19)) == [date(2026, 12, 19)]


def test_retry_missing_status_only_with_results_and_after_switch(tmp_path, monkeypatch):
    from datetime import date
    from types import SimpleNamespace
    monkeypatch.setattr(b.model_probability, 'au_model_epoch', lambda: '2026-12-19T00:00:00+11:00')
    meetings = [tmp_path / (d + ' Venue Race 1-1') for d in ('2026-12-18', '2026-12-20', '2026-12-21')]
    for meeting in meetings:
        meeting.mkdir()
    for meeting in meetings[:2]:
        (meeting / 'result').write_text('{}')
    monkeypatch.setattr(b.model_probability, 'meeting_list', lambda *args: meetings)
    monkeypatch.setattr(b.model_probability, '_core', lambda: SimpleNamespace(
        find_existing_results_file=lambda platform, meeting: (meeting / 'result') if (meeting / 'result').is_file() else None))
    assert b.retry_days(tmp_path, date(2026, 12, 23)) == [date(2026, 12, 20), date(2026, 12, 23)]
    b._status(tmp_path, '2026-12-20', 'ok')
    assert b.retry_days(tmp_path, date(2026, 12, 23)) == [date(2026, 12, 23)]


def test_run_day_prior_only_idempotent_and_sp_not_in_p(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from datetime import timezone
    import au_early_prices
    meeting = tmp_path / '2026-12-18 Venue Race 1-1'
    snap = meeting / '_prediction_snapshots' / 'snapshot'
    snap.mkdir(parents=True)
    (snap / 'manifest.json').write_text(json.dumps({'created_at': '2026-12-17T22:00:00+00:00'}))
    (snap / 'Race_1_Auto_Scoring.csv').write_text('sealed')
    (meeting / 'Odds.json').write_text(json.dumps({'date': '2026-12-18', 'venue': 'Venue', 'snapshots': [{'captured_at': '2026-12-18T10:00:00+11:00', 'races': {'1': {'1': {'Sportsbet-FixedWin': 2}, '2': {'Sportsbet-FixedWin': 2}}}}]}))
    logs = tmp_path / 'logs'
    logs.mkdir()
    (logs / '2026-12-18').mkdir()
    (logs / '2026-12-18' / 'catalogue.jsonl').write_text(json.dumps({
        'type': 'WIN', 'venue': 'Venue', 'name': 'R1', 'start': '2026-12-18T14:00:00+11:00'}) + '\n')
    rows = [{'horse_no': 1, 'horse_name': 'A', 'ability_score': 3}, {'horse_no': 2, 'horse_name': 'B', 'ability_score': 1}]
    sp = {'value': 5}
    core = SimpleNamespace(select_prerace_snapshot=lambda *a: (snap, datetime(2026, 12, 17, 22, tzinfo=timezone.utc), datetime(2026, 12, 18, 2, tzinfo=timezone.utc)),
        load_prediction_rows=lambda *a: {1: rows}, find_existing_results_file=lambda *a: meeting / 'result',
        load_structured_results=lambda *a: {1: {'results': [{'placing': 1, 'horse_no': 1, 'horse_name': 'A', 'odds': sp['value']}]}})
    monkeypatch.setattr(b.model_probability, '_core', lambda: core)
    monkeypatch.setattr(b.model_probability, 'meeting_list', lambda *a: [meeting])
    monkeypatch.setattr(b.model_probability, 'collect', lambda *a, **kw: ([{'date': '2026-12-15'}, {'date': '2026-12-18'}], {}))
    def params(races, target, platform, warmup):
        assert [r['date'] for r in races] == ['2026-12-15']
        return {'status': 'ok', 'fit_until': '2026-12-15', 'beta_win': 0.2}
    monkeypatch.setattr(b.model_probability, 'params_before', params)
    monkeypatch.setattr(b.model_probability, 'current_model_races', lambda races, *args: races)
    monkeypatch.setattr(b.model_probability, 'model_id', lambda *args: 'current')
    monkeypatch.setattr(b.model_probability, 'au_model_epoch', lambda: '2026-12-01T00:00:00+11:00')
    monkeypatch.setattr(b, 'betfair_files', lambda *a, **kw: {'status': 'no_quote'})
    output = tmp_path / 'out'
    catalogue = logs / '2026-12-18' / 'catalogue.jsonl'
    saved_catalogue = catalogue.read_bytes()
    catalogue.unlink()
    pending = b.run_day('2026-12-18', data_root=tmp_path, output_root=output, log_root=logs)
    assert pending['status'] == 'pending_catalogue'
    assert not (output / 'AU_Benter_Stage2_Results.jsonl').exists()
    from datetime import date
    assert date(2026, 12, 18) in b.retry_days(output, date(2026, 12, 19))
    # 檔案讀到但冇呢場（斷網漏錄）：賽日已過 = 補唔返，唔再重試，但缺口要寫低；賽日未過就照等。
    catalogue.write_text(json.dumps({'type': 'WIN', 'venue': 'Elsewhere', 'name': 'R1', 'start': '2026-12-18T14:00:00+11:00'}) + '\n')

    class Clock(datetime):
        today_ = datetime(2026, 12, 18, 23, tzinfo=b.SYD)

        @classmethod
        def now(cls, tz=None):
            return cls.today_.astimezone(tz)
    with monkeypatch.context() as m:
        m.setattr(b, 'datetime', Clock)
        assert b.run_day('2026-12-18', data_root=tmp_path, output_root=output, log_root=logs)['status'] == 'pending_catalogue'
        Clock.today_ = datetime(2026, 12, 19, 1, tzinfo=b.SYD)
        assert b.run_day('2026-12-18', data_root=tmp_path, output_root=output, log_root=logs)['status'] == 'ok'
    last = json.loads((output / 'AU_Benter_Stage2_Status.jsonl').read_text().splitlines()[-1])
    assert last['missing_start'] == [[meeting.name, 1]]
    assert date(2026, 12, 18) not in b.retry_days(output, date(2026, 12, 19))
    catalogue.write_bytes(saved_catalogue)
    assert b.run_day('2026-12-18', data_root=tmp_path, output_root=output, log_root=logs)['written'] == 1
    path = output / 'AU_Benter_Stage2.jsonl'
    before = path.read_bytes()
    sp['value'] = 999
    assert b.run_day('2026-12-18', data_root=tmp_path, output_root=output, log_root=logs)['written'] == 0
    assert path.read_bytes() == before
    assert '999' not in path.read_text()
    assert json.loads(before)['p'] == pytest.approx(json.loads(before)['pi'])
    assert json.loads((output / 'AU_Benter_Stage2_Results.jsonl').read_text())['winner'] == 'A'
    core.load_structured_results = lambda *a: {1: {'results': [{'placing': 1, 'horse_no': 1, 'horse_name': 'B'}]}}
    mismatch = tmp_path / 'mismatch'
    b.run_day('2026-12-18', data_root=tmp_path, output_root=mismatch, log_root=logs)
    assert json.loads((mismatch / 'AU_Benter_Stage2_Results.jsonl').read_text())['status'] == 'unmatched'
    other = tmp_path / 'other'
    assert b.run_day('2026-12-18', data_root=tmp_path, output_root=other, log_root=logs)['written'] == 1
    assert json.loads((other / path.name).read_text())['p'] == json.loads(before)['p']
    core.select_prerace_snapshot = lambda *a: (snap, datetime(2026, 12, 18, 1, tzinfo=timezone.utc), datetime(2026, 12, 18, 2, tzinfo=timezone.utc))
    (snap / 'manifest.json').write_text(json.dumps({'created_at': '2026-12-18T01:00:00+00:00'}))
    odds = meeting / 'Odds.json'
    document = json.loads(odds.read_text())
    for reason, times in [('score_after_quote', ['10:00']), ('no_eligible_early_quote', ['10:30']),
                          ('no_unique_early_quote', ['10:00', '10:00']), ('odds_meeting_mismatch', ['10:30']),
                          ('invalid_odds_file', []),
                          ('missing_odds_file', None)]:
        if times is None:
            odds.unlink()
        elif reason == 'invalid_odds_file':
            odds.write_text('{')
        else:
            snaps = [dict(document['snapshots'][0], captured_at=f'2026-12-18T{t}:00+11:00') for t in times]
            venue = 'Elsewhere' if reason == 'odds_meeting_mismatch' else document['venue']
            odds.write_text(json.dumps(dict(document, venue=venue, snapshots=snaps)))
        late = tmp_path / reason
        assert b.run_day('2026-12-18', data_root=tmp_path, output_root=late, log_root=logs)['written'] == 0
        status = json.loads((late / 'AU_Benter_Stage2_Status.jsonl').read_text())
        for arm in ('sb_early', 'sb_place_early'):
            assert status['arms'][arm]['skip_reasons'] == {reason: 1}


def test_unknown_runner_status_rejects_whole_field():
    cat = {'type': 'WIN', 'market': '1', 'start': '2026-12-16T03:00:00Z',
           'runners': [{'id': 1, 'name': 'A'}, {'id': 2, 'name': 'B'}]}
    snap = {'market': '1', 'start': cat['start'], 'ts': 1797389400000,
            'status': 'OPEN', 'inplay': False, 'runners': [
                {'id': 1, 'status': 'ACTIVE'}, {'id': 2, 'status': 'MYSTERY'}]}
    assert b.betfair_quote(cat, [snap], ['A', 'B'])['status'] == 'unknown_status'


def test_same_model_warmup_filters_old_epoch(monkeypatch):
    from datetime import date
    epoch = '2026-01-10T00:00:00+00:00'
    rows = [{'date': (date(2026, 1, 1) + timedelta(days=i)).isoformat(),
             'published_at': (datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(days=i)).isoformat()}
            for i in range(28)]
    current = b.model_probability.current_model_races(rows, 'au', 'x', epoch)
    assert len(current) == 18
    assert b.model_probability.current_model_races(rows, 'au', 'x', None) == []
    monkeypatch.setattr(b.model_probability, 'eligible', lambda races, platform: races)
    assert b.model_probability.params_before(current, '2026-02-01', 'au', warmup=20)['status'] == 'insufficient'


def test_shared_selector_uses_latest_snapshot_containing_race():
    import au_benter_preview as preview
    t = datetime(2026, 12, 18, tzinfo=timezone.utc)
    pool = {Path('/full'): (t, {1: ['r1'], 2: ['r2']}),
            Path('/r2'): (t + timedelta(minutes=1), {2: ['new']})}
    assert preview._select_race_snapshot is b._select_race_snapshot
    assert b._select_race_snapshot(pool, 1, t + timedelta(minutes=2)) == (t, ['r1'])
    assert b._select_race_snapshot(pool, 2, t + timedelta(minutes=2)) == (t + timedelta(minutes=1), ['new'])


@pytest.mark.parametrize('arm', ['bf_t10', 'bf_place_t10'])
@pytest.mark.parametrize('reason', ['no_match', 'no_quote', 'unknown_status'])
def test_bf_diagnostic_source_reason_does_not_change_result(monkeypatch, arm, reason):
    monkeypatch.setattr(b, 'betfair_files' if arm == 'bf_t10' else 'betfair_place_files',
                        lambda *a, **k: {'status': reason})
    meeting = {'day': '2026-12-18', 'log_root': Path('/synthetic')}
    race = {'rows': [{'horse_name': 'A'}, {'horse_name': 'B'}], 'venue': 'V',
            'number': 1, 'created': datetime(2026, 12, 18, tzinfo=timezone.utc)}
    old = b.compute_stage2(arm, meeting, race, None)
    diagnostic = {}
    new = b.compute_stage2(arm, meeting, race, None, diagnostic=diagnostic)
    assert new == old == {'source': {'status': reason}, 'pi': None, 'p': None}
    assert diagnostic == {'reason': reason}


@pytest.mark.parametrize('arm', ['bf_t10', 'bf_place_t10'])
@pytest.mark.parametrize('late', [False, True])
def test_bf_diagnostic_time_and_calibration_preserve_result(monkeypatch, arm, late):
    created = datetime(2026, 12, 18, tzinfo=timezone.utc)
    source = {'status': 'ok', 'ts': (created.timestamp() + (-1 if late else 1))*1000,
              'pi': {'A': .5, 'B': .5}, 'k': 2}
    monkeypatch.setattr(b, 'betfair_files' if arm == 'bf_t10' else 'betfair_place_files',
                        lambda *a, **k: source.copy())
    meeting = {'day': '2026-12-18', 'log_root': Path('/synthetic'), 'prior': [],
               'predictions': [], 'results': [], 'params': {'status': 'insufficient'},
               '_place_params': {2: {'status': 'insufficient'}}}
    race = {'rows': [{'horse_name': 'A', 'ability_score': 1}, {'horse_name': 'B', 'ability_score': 2}],
            'venue': 'V', 'number': 1, 'created': created}
    old = b.compute_stage2(arm, meeting, race, None)
    diagnostic = {}
    assert b.compute_stage2(arm, meeting, race, None, diagnostic=diagnostic) == old
    assert diagnostic['reason'] == ('scoring_after_quote' if late else 'calibration_unavailable')


def test_no_probability_details_are_anonymous_and_leave_existing_counts():
    counts = b._arm_counts()
    for reason in ('no_match', 'no_quote', 'unknown_status', 'scoring_after_quote',
                   'calibration_unavailable', 'unrecognised'):
        b._skipped(counts, 'bf_t10', 'no_probability', reason)
    b._skipped(counts, 'bf_t10', 'already_sealed')
    info = counts['bf_t10']
    assert info['skipped'] == 7
    assert info['skip_reasons'] == {'no_probability': 6, 'already_sealed': 1}
    assert info['no_probability_details'] == {k: 1 for k in
        ('no_match', 'no_quote', 'unknown_status', 'scoring_after_quote', 'calibration_unavailable', 'unknown')}
    b._skipped(counts, 'sb_early', 'no_probability', 'no_match')
    assert 'no_probability_details' not in counts['sb_early']


@pytest.mark.parametrize('arm', ['bf_t10', 'bf_place_t10'])
def test_bf_diagnostic_success_keeps_probability_and_source(monkeypatch, arm):
    created = datetime(2026, 12, 18, tzinfo=timezone.utc)
    source = {'status': 'ok', 'ts': (created.timestamp() + 1)*1000,
              'pi': {'A': .6, 'B': .4}, 'k': 2}
    monkeypatch.setattr(b, 'betfair_files' if arm == 'bf_t10' else 'betfair_place_files',
                        lambda *a, **k: source.copy())
    monkeypatch.setattr(b, 'fundamental_probs', lambda *a: {'A': .55, 'B': .45})
    monkeypatch.setattr(b, 'coefficients', lambda *a: {'alpha': 1., 'beta': 1.})
    monkeypatch.setattr(b.model_probability, 'top2_probs', lambda *a: [.55, .45])
    monkeypatch.setattr(b, 'place_coefficients', lambda *a: {'alpha': 1., 'beta': 1., 'version': 'test'})
    monkeypatch.setattr(b, 'place_combine', lambda *a: {'A': .55, 'B': .45})
    meeting = {'day': '2026-12-18', 'log_root': Path('/synthetic'), 'prior': [],
               'predictions': [], 'results': [], 'params': {'status': 'ok'},
               '_place_params': {2: {'status': 'ok', 'fit_until': '2026-12-17'}}}
    race = {'rows': [{'horse_name': 'A', 'ability_score': 1}, {'horse_name': 'B', 'ability_score': 2}],
            'venue': 'V', 'number': 1, 'created': created}
    before = b.compute_stage2(arm, meeting, race, None)
    diagnostic = {}
    after = b.compute_stage2(arm, meeting, race, None, diagnostic=diagnostic)
    assert before == after and after['p'] and after['source'] == source
    assert diagnostic == {}


def test_recorder_append_during_read_retries_and_reports_exhaustion(tmp_path, monkeypatch):
    import au_recorder_book as books
    path = tmp_path / 'snapshots.jsonl'
    path.write_text('{"market":"1"}\n')
    original = books._stamp
    calls = []

    def append_during_read(st):
        calls.append(1)
        if len(calls) == 2:
            with path.open('a') as fh:
                fh.write('{"market":"1"}\n')
        return original(st)

    monkeypatch.setattr(books, '_stamp', append_during_read)
    monkeypatch.setattr(b.time, 'sleep', lambda _: None)
    rows, _, _ = b._read_recorder(books.RecorderBook(), path, ['1'])
    assert len(rows) == 2

    class AlwaysChanging:
        def read(self, *args, **kwargs):
            raise OSError('recorder changed during read')

    with pytest.raises(b.RecorderChangedDuringRead):
        b._read_recorder(AlwaysChanging(), path, ['1'])
    counts = b._arm_counts()
    b._skipped(counts, 'bf_t10', 'no_probability', 'recorder_changed_during_read')
    assert counts['bf_t10']['no_probability_details'] == {'recorder_changed_during_read': 1}


@pytest.mark.parametrize('reader', [b.betfair_files, b.betfair_place_files])
def test_recorder_retry_exhaustion_is_exposed_by_both_readers(tmp_path, monkeypatch, reader):
    day = '2026-12-18'
    folder = tmp_path / day
    folder.mkdir()
    catalogue = {'type': 'WIN', 'venue': 'Test', 'name': 'R1 Test',
                 'start': '2026-12-18T03:00:00+00:00', 'market': '1', 'event_id': 'e'}
    (folder / 'catalogue.jsonl').write_text(json.dumps(catalogue) + '\n')
    class AlwaysChanging:
        def read(self, *args, **kwargs):
            raise OSError('recorder changed during read')
    monkeypatch.setattr(b.time, 'sleep', lambda _: None)
    assert reader(tmp_path, day, 'Test', 1, [], recorder=AlwaysChanging()) == {
        'status': 'recorder_changed_during_read'}
