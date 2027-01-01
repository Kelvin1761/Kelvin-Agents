from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import au_benter_stage2 as b


@pytest.mark.parametrize('count,k,scenario', [(5, 2, 'normal'), (8, 3, 'normal'),
                                              (5, 2, 'late_file'), (5, 2, 'late_race'),
                                              (5, 2, 'empty_race'), (5, 2, 'removed')])
def test_place_arms_settlement_and_idempotence(tmp_path, monkeypatch, count, k, scenario):
    day = '2026-12-18'
    meeting = tmp_path / f'{day} Venue Race 1-1'
    snapdir = meeting / '_prediction_snapshots' / 'snapshot'
    snapdir.mkdir(parents=True)
    (snapdir / 'manifest.json').write_text(json.dumps({'created_at': '2026-12-18T09:00:00+11:00'}))
    (snapdir / 'Race_1_Auto_Scoring.csv').write_text('sealed')
    rows = [{'horse_no': i, 'horse_name': f'Horse {i}', 'ability_score': i} for i in range(1, count + 1)]
    prices = {str(i): {'Sportsbet-FixedPlace': 2.5} for i in range(1, count + 1)}
    (meeting / 'Odds.json').write_text(json.dumps({'date': day, 'venue': 'Venue', 'snapshots': [{'captured_at': '2026-12-18T10:00:00+11:00', 'races': {'1': prices}}]}))
    logs = tmp_path / 'logs' / day
    logs.mkdir(parents=True)
    start = '2026-12-18T03:00:00+00:00'
    runners = [{'id': i, 'name': f'Horse {i}'} for i in range(1, count + 1)]
    win = {'type': 'WIN', 'market': 'win', 'event_id': 'e', 'venue': 'Venue', 'name': 'R1 1200m', 'start': start, 'runners': runners}
    place = {**win, 'type': 'PLACE', 'market': 'place'}
    (logs / 'catalogue.jsonl').write_text('\n'.join(map(json.dumps, [win, place])) + '\n')
    quote = {'market': 'place', 'start': start, 'ts': datetime(2026, 12, 18, 2, 49, tzinfo=timezone.utc).timestamp() * 1000,
             'status': 'OPEN', 'inplay': False, 'winners': k,
             'runners': [{'id': i, 'status': 'ACTIVE', 'back': 2.5, 'lay': 2.5} for i in range(1, count + 1)]}
    if scenario == 'removed':
        quote['runners'][-1]['status'] = 'REMOVED'
    (logs / 'snapshots.jsonl').write_text(json.dumps(quote) + '\n')
    result_rows = [{'horse_no': i, 'horse_name': f'Horse {i}', 'placing': min(i, k) if i <= k + 1 else i} for i in range(1, count + 1)]
    structured = {1: {'results': result_rows}}
    if scenario == 'removed':
        structured[1] = {'results': result_rows[:-1], 'scratched_horse_numbers': [count]}
    if scenario == 'late_race':
        structured = {2: {'results': result_rows}}
    if scenario == 'empty_race':
        structured[1] = {'results': []}
    file_exists = scenario != 'late_file'
    core = SimpleNamespace(select_prerace_snapshot=lambda *a: (snapdir, datetime(2026, 12, 17, 22, tzinfo=timezone.utc), datetime(2026, 12, 18, 2, tzinfo=timezone.utc)),
                           load_prediction_rows=lambda *a: {1: rows}, find_existing_results_file=lambda *a: (meeting / 'result') if file_exists else None,
                           load_structured_results=lambda *a: structured)
    mp = b.model_probability
    monkeypatch.setattr(mp, '_core', lambda: core)
    monkeypatch.setattr(mp, 'meeting_list', lambda *a: [meeting])
    monkeypatch.setattr(mp, 'collect', lambda *a, **kw: ([], {}))
    monkeypatch.setattr(mp, 'current_model_races', lambda races, *a: races)
    monkeypatch.setattr(mp, 'model_id', lambda *a: 'current')
    monkeypatch.setattr(mp, 'au_model_epoch', lambda: 'epoch')
    params = {'status': 'ok', 'fit_until': '2026-12-15', 'a': 0., 'alpha': .1, 'gamma': 1., 'beta_win': .2}
    monkeypatch.setattr(mp, 'params_before', lambda *a, **kw: params)
    monkeypatch.setattr(mp, 'top2_params_before', lambda *a, **kw: params)
    output = tmp_path / 'out'
    def run():
        return b.run_day(day, data_root=tmp_path, output_root=output, log_root=logs.parent)
    first = run()
    assert first['written'] == 2
    pred = output / 'AU_Benter_Stage2.jsonl'
    results = output / 'AU_Benter_Stage2_Results.jsonl'
    if scenario in ('late_file', 'late_race', 'empty_race'):
        assert not results.exists()
        assert first['status'] == 'pending_results'
        # job_freshness audits every arm when prediction production completed.
        status = json.loads((output / 'AU_Benter_Stage2_Status.jsonl').read_text().splitlines()[-1])
        assert status['status'] == 'ok' and status['settlement_status'] == 'pending_results'
        original = pred.read_bytes()
        event_day = date.fromisoformat(day)
        for offset in (1, 7, 8):
            assert (event_day in b.retry_days(output, event_day + timedelta(days=offset))) == (offset <= 7)
        file_exists = True
        structured[1] = {'results': result_rows}
        assert run()['status'] == 'ok'
        assert event_day not in b.retry_days(output, event_day + timedelta(days=1))
        assert pred.read_bytes() == original
    before = pred.read_bytes(), results.read_bytes()
    records = [json.loads(x) for x in pred.read_text().splitlines()]
    assert {r['arm'] for r in records} == {'bf_place_t10', 'sb_place_early'}
    assert all(r['k'] == k and r['p'] == r['pi'] and len(r['snapshot_sha256']['manifest.json']) == 64 for r in records)
    settled = [json.loads(x) for x in results.read_text().splitlines() if json.loads(x).get('arm')]
    if scenario == 'removed':
        bf = next(r for r in records if r['arm'] == 'bf_place_t10')
        assert len(bf['field']) == len(bf['pi']) + 1
        assert {r['arm']: r['status'] for r in settled} == {'bf_place_t10': 'settle_error', 'sb_place_early': 'void'}
        assert run()['written'] == 0
        assert (pred.read_bytes(), results.read_bytes()) == before
        return
    assert len(settled) == 2 and all(len(r['placed']) == k + 1 for r in settled)
    assert b.run_day(day, data_root=tmp_path, output_root=output, log_root=logs.parent)['written'] == 0
    assert (pred.read_bytes(), results.read_bytes()) == before
    prices.pop('1')
    (meeting / 'Odds.json').write_text(json.dumps({'date': day, 'venue': 'Venue', 'snapshots': [{'captured_at': '2026-12-18T10:00:00+11:00', 'races': {'1': prices}}]}))
    (logs / 'snapshots.jsonl').write_text('')
    missing = tmp_path / 'missing'
    assert b.run_day(day, data_root=tmp_path, output_root=missing, log_root=logs.parent)['written'] == 0
    rows[0]['ability_score'] = None
    invalid = tmp_path / 'invalid'
    b.run_day(day, data_root=tmp_path, output_root=invalid, log_root=logs.parent)
    status = json.loads((invalid / 'AU_Benter_Stage2_Status.jsonl').read_text().splitlines()[-1])
    for counts in status['arms'].values():
        assert counts['candidates'] == counts['skipped'] == 1
        assert counts['written'] == 0
        assert counts['skip_reasons'] == {'invalid_scoring_rows': 1}


@pytest.mark.parametrize('fault,expected', [('scratch', 'void'), ('missing', 'settle_error'), ('name', 'settle_error')])
def test_settlement_checks_every_sealed_runner(tmp_path, fault, expected):
    meeting = tmp_path / 'meeting'
    field = [{'horse_no': i, 'horse_name': f'Horse {i}'} for i in range(1, 6)]
    rows = [{'horse_no': i, 'horse_name': f'Horse {i}', 'placing': i} for i in range(1, 6)]
    result = {'results': rows}
    if fault == 'scratch':
        result['scratched_horse_numbers'] = [5]
    elif fault == 'missing':
        rows.pop()
    else:
        rows[-1]['horse_name'] = 'Wrong'
    pred = tmp_path / 'pred.jsonl'
    pi = {r['horse_name']: .4 for r in field}
    pred.write_text(json.dumps({'day': '2026-12-16', 'meeting': meeting.name, 'race': 1,
                                'arm': 'sb_place_early', 'k': 2,
                                'field': {str(r['horse_no']): r['horse_name'] for r in field},
                                'pi': pi, 'f': pi, 'p': pi,
                                'coefficients': {'alpha': 0, 'beta': 1}}) + '\n')
    out = tmp_path / 'result.jsonl'
    b._settle_places('2026-12-16', meeting, {1: field}, {1: result}, pred, out)
    assert json.loads(out.read_text())['status'] == expected


def test_settlement_rejects_inconsistent_sealed_probability(tmp_path):
    meeting = tmp_path / 'meeting'
    pi = {str(i): .4 for i in range(5)}
    p = dict(pi)
    p['0'] += 2e-9
    pred = tmp_path / 'pred.jsonl'
    pred.write_text(json.dumps({'day': '2026-12-16', 'meeting': meeting.name, 'race': 1,
                                'arm': 'sb_place_early', 'k': 2, 'pi': pi, 'f': pi, 'p': p,
                                'coefficients': {'alpha': 0, 'beta': 1}}) + '\n')
    out = tmp_path / 'result.jsonl'
    b._settle_places('2026-12-16', meeting, {}, {}, pred, out)
    assert json.loads(out.read_text())['status'] == 'settle_error'
