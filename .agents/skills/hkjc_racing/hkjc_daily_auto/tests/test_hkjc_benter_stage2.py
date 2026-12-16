import importlib.util
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

path = Path(__file__).resolve().parents[1] / 'hkjc_benter_stage2.py'
sys.path.insert(0, str(path.parent))
spec = importlib.util.spec_from_file_location('hkjc_benter_stage2', path)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


def test_cutoff_and_evidence(tmp_path):
    pool = {'pre_race': True, 'win_status': 'START_SELL', 'runners': {'1': {'win': 2.0}, '2': {'win': 4.0}}}
    history = {'snapshots': [{'captured_at': '2026-12-16T10:50:00+08:00', 'races': {'1': pool}},
                             {'captured_at': '2026-12-16T10:51:00+08:00', 'races': {'1': pool}}]}
    start = datetime.fromisoformat('2026-12-16T11:00:00+08:00')
    path = tmp_path / 'HKJC_Odds_History.json'
    path.write_text(json.dumps(history))
    quote = m.select_quote(history, 1, start)
    assert quote['captured_at'].endswith('10:50:00+08:00')
    assert m.market_probs(quote['pool'], ['1', '2']) == pytest.approx({'1': 2/3, '2': 1/3})
    assert m.verify_quote(path, 1, start, quote['captured_at'], quote['sha256']) == quote
    with pytest.raises(ValueError):
        m.verify_quote(path, 1, start, quote['captured_at'], '0' * 64)
    with pytest.raises(ValueError):
        m.verify_quote(path, 1, start, history['snapshots'][1]['captured_at'], quote['sha256'])


def test_tied_timestamp_and_closed_pool_rejected():
    pool = {'pre_race': True, 'win_status': 'START_SELL'}
    snapshot = {'captured_at': '2026-12-16T00:00:00+00:00', 'races': {'1': pool}}
    start = datetime(2026, 12, 16, 1, tzinfo=timezone.utc)
    with pytest.raises(ValueError):
        m.select_quote({'snapshots': [snapshot, snapshot]}, 1, start)
    pool['win_status'] = 'CLOSED'
    assert m.select_quote({'snapshots': [snapshot]}, 1, start) is None


def test_warmup_and_strict_dates():
    params = m.coefficients([], ['2026-12-15'], '2026-12-16')
    assert params['alpha'] == 0 and params['beta'] == 1
    assert m.combine({'1': .1, '2': .9}, {'1': .6, '2': .4}, 0, 1) == pytest.approx({'1': .6, '2': .4})
    with pytest.raises(ValueError):
        m.coefficients([], ['2026-12-16'], '2026-12-16')


@pytest.mark.parametrize('at', ['2026-12-16T05:00:00+08:00',
                                '2026-12-15T23:00:00+08:00',
                                '2026-12-16T10:51:00+08:00'])
def test_reject_quote_outside_six_hours_or_hong_kong_day(tmp_path, at):
    start = datetime.fromisoformat('2026-12-16T11:00:00+08:00')
    pool = {'pre_race': True, 'win_status': 'START_SELL', 'runners': {}}
    snapshot = {'captured_at': at, 'races': {'1': pool}}
    path = tmp_path / 'history.json'
    path.write_text(json.dumps({'snapshots': [snapshot]}))
    assert m.select_quote({'snapshots': [snapshot]}, 1, start) is None
    with pytest.raises(ValueError):
        m.verify_quote(path, 1, start, at, m.quote_digest(snapshot))


def test_hong_kong_date_not_utc_date(tmp_path):
    start = datetime.fromisoformat('2026-12-16T00:30:00+08:00')
    at = '2026-12-15T16:10:00+00:00'
    pool = {'pre_race': True, 'win_status': 'START_SELL'}
    snapshot = {'captured_at': at, 'races': {'1': pool}}
    path = tmp_path / 'history.json'
    path.write_text(json.dumps({'snapshots': [snapshot]}))
    assert m.verify_quote(path, 1, start, at, m.quote_digest(snapshot))


def test_model_requires_twenty_same_version_days():
    class Model:
        current_model_races = staticmethod(lambda races, platform, mid, epoch: [r for r in races if r['model'] == mid])
        params_before = staticmethod(lambda races, day, platform: {'status': 'ok', 'n_days': len(races),
                                                                   'fit_until': '2026-12-15', 'beta_win': 1})
        win_probs = staticmethod(lambda scores, beta: [.4, .6])
    races = [{'model': 'old'}] * 20 + [{'model': 'new'}] * 19
    with pytest.raises(ValueError, match='same-model'):
        m.model_probabilities(Model, races, '2026-12-16', 'new', {'1': 1, '2': 2})
    races.append({'model': 'new'})
    assert m.model_probabilities(Model, races, '2026-12-16', 'new', {'1': 1, '2': 2}) == {'1': .4, '2': .6}


def test_settlement_rejects_unknown_status_and_name_mismatch():
    runners = {'1': '甲', '2': '乙'}
    results = [{'number': '1', 'name': '甲', 'status': 'finished', 'placing': 1},
               {'number': '2', 'name': '乙', 'status': 'finished', 'placing': 2}]
    assert m.match_result(runners, results) == '1'
    results[1]['status'] = 'unknown'
    with pytest.raises(ValueError, match='status'):
        m.match_result(runners, results)
    results[1]['status'] = 'finished'
    results[1]['name'] = '丙'
    with pytest.raises(ValueError, match='identity'):
        m.match_result(runners, results)


def test_append_once_retries_and_conflicts(tmp_path):
    path = tmp_path / 'sealed.jsonl'
    row = {'day': '2026-12-16', 'meeting': '2026-12-16_HappyValley', 'race': 1, 'sha': 'a'}
    assert m.append_once(path, row)
    assert not m.append_once(path, dict(row))
    with pytest.raises(ValueError, match='conflicting'):
        m.append_once(path, {**row, 'sha': 'b'})
    assert len(path.read_text().splitlines()) == 1


def test_coefficients_need_twenty_days_of_actual_data():
    from datetime import date, timedelta
    days = [(date(2026, 10, 1) + timedelta(days=i)).isoformat() for i in range(20)]
    params = m.coefficients([{'day': days[0]}], days, '2026-12-16')
    assert params['version'] == 'insufficient_fit'
    assert (params['alpha'], params['beta']) == (0.0, 1.0)


def test_meeting_missing_post_time(tmp_path):
    meeting = tmp_path / '2026-12-16_HappyValley'
    meeting.mkdir()
    assert m.run_for_meeting(meeting, data_root=tmp_path)['skipped'][0]['reason'] == 'no_post_time'


def test_meeting_snapshot_offline(tmp_path, monkeypatch):
    import sys
    sys.path.insert(0, str(path.parents[4]))
    import wongchoi_paths
    def offline(*args):
        raise wongchoi_paths.SnapshotArchiveOffline('offline')
    monkeypatch.setattr(wongchoi_paths, 'prediction_snapshot_dir', offline)
    meeting = tmp_path / '2026-12-16_HappyValley'
    result = m.run_for_meeting(meeting, data_root=tmp_path)
    assert result['skipped'][0]['reason'] == 'snapshot_offline'


def test_meeting_reads_only_verified_sealed_times(tmp_path):
    import hashlib
    meeting = tmp_path / '2026-12-16_HappyValley'
    snap = meeting / 'Prediction_Snapshots' / 'one'
    snap.mkdir(parents=True)
    created = '2026-12-16T09:00:00+08:00'
    files = {'Race_Start_Times.sealed.json': {'decision_at': created, 'missing': [],
              'races': {'1': '2026-12-16T11:00:00+08:00'}},
             'Race_1_Logic.json': {'horses': {}}}
    entries = []
    for name, data in files.items():
        raw = json.dumps(data).encode()
        (snap / name).write_bytes(raw)
        entries.append({'name': name, 'sha256': hashlib.sha256(raw).hexdigest()})
    (snap / 'manifest.json').write_text(json.dumps({'immutable_prediction_snapshot': True,
                                                    'created_at': created, 'files': entries}))
    result = m.run_for_meeting(meeting, data_root=tmp_path)
    assert result['sealed'] == 0
    assert result == m.run_for_meeting(meeting, data_root=tmp_path)
    (snap / 'Race_Start_Times.sealed.json').write_text('{}')
    assert m.run_for_meeting(meeting, data_root=tmp_path)['skipped'][0]['reason'] == 'no_post_time'


def _integration_meeting(tmp_path, monkeypatch, result_name=None):
    import hashlib
    import sys
    sys.path.insert(0, str(path.parents[4] / '.agents/skills/shared_racing/scripts'))
    import model_probability as model
    monkeypatch.setattr(model, 'model_id', lambda platform: 'v1')
    monkeypatch.setattr(model, 'collect', lambda *a, **kw: ([], {}))
    monkeypatch.setattr(m, 'model_probabilities', lambda *a: {'1': .4, '2': .6})
    meeting = tmp_path / '2026-12-16_HappyValley'
    snap = meeting / 'Prediction_Snapshots' / 'one'
    snap.mkdir(parents=True)
    created = '2026-12-16T10:00:00+08:00'
    files = {'Race_Start_Times.sealed.json': {'decision_at': created, 'missing': [],
             'races': {'1': '2026-12-16T11:00:00+08:00'}},
             'Race_1_Logic.json': {'horses': {str(n): {'horse_name': name, 'python_auto': {
                 'ability_score_raw': n, 'scoring_contract_id': 'v1'}} for n, name in [(1, '甲'), (2, '乙')]}}}
    entries = []
    for name, data in files.items():
        raw = json.dumps(data, ensure_ascii=False).encode()
        (snap / name).write_bytes(raw)
        entries.append({'name': name, 'sha256': hashlib.sha256(raw).hexdigest()})
    (snap / 'manifest.json').write_text(json.dumps({'immutable_prediction_snapshot': True,
        'created_at': created, 'files': entries}))
    pool = {'pre_race': True, 'win_status': 'START_SELL', 'runners': {'1': {'win': 2}, '2': {'win': 4}}}
    (meeting / 'HKJC_Odds_History.json').write_text(json.dumps({'platform': 'hkjc', 'source': 'bet.hkjc.com GraphQL sp4e_racing_pmPool (WIN, PLA)', 'date': '2026-12-16', 'venue': 'HappyValley', 'snapshots': [
        {'captured_at': '2026-12-16T10:50:00+08:00', 'races': {'1': pool}}]}))
    if result_name is not None:
        (meeting / '全日賽果.json').write_text(json.dumps({'1': {'results': [
            {'horse_no': '1', 'horse_name': result_name, 'pos': '1'}, {'horse_no': '2', 'horse_name': '乙', 'pos': '2'}]}}, ensure_ascii=False))
    return meeting


@pytest.mark.parametrize('result_name,kind', [('甲', 'result'), (None, None), ('丙', 'settle_error')])
def test_meeting_end_to_end(tmp_path, monkeypatch, result_name, kind):
    meeting = _integration_meeting(tmp_path, monkeypatch, result_name)
    first = m.run_for_meeting(meeting, data_root=tmp_path)
    second = m.run_for_meeting(meeting, data_root=tmp_path)
    rows = m._read_records(tmp_path / 'HKJC_Benter_Stage2.jsonl')
    assert first['sealed'] == 1 and second['sealed'] == second['settled'] == 0
    assert first['settled'] == (kind == 'result')
    assert [r['kind'] for r in rows] == ['seal'] + ([kind] if kind else [])
    assert (rows[0]['alpha'], rows[0]['beta'], rows[0]['calibration']) == (0, 1, 'warmup')
    assert sum(r['p'] for r in rows[0]['runners']) == pytest.approx(1)


def test_fit_uses_only_settled_prior_same_version(tmp_path):
    rows = []
    for i in range(20):
        day = f'2026-11-{i + 1:02d}'
        meeting = tmp_path / f'{day}_HV'
        meeting.mkdir()
        (meeting / '全日賽果.json').write_text(json.dumps({'1': {'results': [
            {'horse_no': '1', 'horse_name': '甲', 'pos': '1'},
            {'horse_no': '2', 'horse_name': '乙', 'pos': '2'}]}}))
        rows.extend([{'kind': 'seal', 'date': day, 'venue': 'HV', 'race': 1, 'model_version': 'old',
                      'runners': [{'no': '1', 'name': '甲', 'f': .5, 'pi': .5}, {'no': '2', 'name': '乙', 'f': .5, 'pi': .5}]},
                     {'kind': 'result', 'date': day, 'venue': 'HV', 'race': 1, 'winner_no': '1', 'winner_name': '甲'}])
    assert m.fit_alpha_beta(rows, '2026-12-16', 'new', tmp_path)['calibration'] == 'warmup'
    assert m.fit_alpha_beta(rows, '2026-12-16', 'old', tmp_path)['calibration'] == 'mle'
    assert m.fit_alpha_beta(rows, '2026-11-20', 'old', tmp_path)['calibration'] == 'warmup'


def test_forward_rechecks_files_and_quote_cutoff(tmp_path, monkeypatch):
    import sys
    sys.path.insert(0, str(path.parent))
    sys.path.insert(0, str(path.parents[4] / '.agents/skills/shared_wong_choi'))
    import hkjc_benter_forward as forward
    meeting = _integration_meeting(tmp_path, monkeypatch, '甲')
    monkeypatch.setattr(forward.stage, 'model_probabilities', lambda *a: {'1': .4, '2': .6})
    m.run_for_meeting(meeting, data_root=tmp_path)
    good = forward.evaluate(tmp_path, minimum=1)
    assert good['count'] == 1 and good['verdict'] == 'FAIL'
    assert good['rejected_evidence'] == []
    logic = meeting / 'Prediction_Snapshots/one/Race_1_Logic.json'
    original = logic.read_bytes()
    logic.write_bytes(b'{}')
    bad = forward.evaluate(tmp_path, minimum=1)
    assert bad['count'] == 0 and len(bad['rejected_evidence']) == 1
    logic.write_bytes(original)
    ledger = tmp_path / 'HKJC_Benter_Stage2.jsonl'
    rows = m._read_records(ledger)
    rows[0]['quote_ts'] = '2026-12-16T10:51:00+08:00'
    ledger.write_text(''.join(json.dumps(r) + '\n' for r in rows))
    bad = forward.evaluate(tmp_path, minimum=1)
    assert bad['count'] == 0 and len(bad['rejected_evidence']) == 1


def test_history_metadata_rejected(tmp_path, monkeypatch):
    meeting = _integration_meeting(tmp_path, monkeypatch, '甲')
    history = meeting / 'HKJC_Odds_History.json'
    doc = json.loads(history.read_text())
    for field, value in [('source', 'fake'), ('date', '2026-12-15'), ('venue', 'ShaTin')]:
        history.write_text(json.dumps({**doc, field: value}))
        report = m.run_for_meeting(meeting, data_root=tmp_path)
        assert report['sealed'] == 0
        assert any('metadata' in x.get('detail', '') for x in report['skipped'])


@pytest.mark.parametrize('change', ['missing', 'unknown'])
def test_full_field_required(tmp_path, monkeypatch, change):
    meeting = _integration_meeting(tmp_path, monkeypatch, '甲 (J123)')
    file = meeting / '全日賽果.json'
    doc = json.loads(file.read_text())
    if change == 'missing':
        doc['1']['results'].pop()
    else:
        doc['1']['results'][1]['pos'] = 'WV' if change == 'withdrawn' else '???'
    file.write_text(json.dumps(doc))
    m.run_for_meeting(meeting, data_root=tmp_path)
    assert [x['kind'] for x in m._read_records(tmp_path / 'HKJC_Benter_Stage2.jsonl')] == ['seal', 'settle_error']


def test_normalized_name_settles(tmp_path, monkeypatch):
    meeting = _integration_meeting(tmp_path, monkeypatch, ' 甲 (J123) ')
    assert m.run_for_meeting(meeting, data_root=tmp_path)['settled'] == 1


def test_forward_rejects_forged_f_and_mixed_versions(tmp_path, monkeypatch):
    import sys
    sys.path.insert(0, str(path.parent))
    sys.path.insert(0, str(path.parents[4] / '.agents/skills/shared_wong_choi'))
    import hkjc_benter_forward as forward
    meeting = _integration_meeting(tmp_path, monkeypatch, '甲')
    monkeypatch.setattr(forward.stage, 'model_probabilities', lambda *a: {'1': .4, '2': .6})
    m.run_for_meeting(meeting, data_root=tmp_path)
    ledger = tmp_path / 'HKJC_Benter_Stage2.jsonl'
    rows = m._read_records(ledger)
    rows[0]['runners'][0]['f'], rows[0]['runners'][1]['f'] = .8, .2
    ledger.write_text(''.join(json.dumps(r) + '\n' for r in rows))
    assert forward.evaluate(tmp_path, minimum=1)['rejected_evidence']
    rows[0]['runners'][0]['f'], rows[0]['runners'][1]['f'] = .4, .6
    rows.append({**rows[0], 'date': '2026-12-17', 'model_version': 'v2'})
    ledger.write_text(''.join(json.dumps(r) + '\n' for r in rows))
    result = forward.evaluate(tmp_path, minimum=1)
    assert result['count'] == 0 and 'verdict' not in result and result['rejected_evidence']


@pytest.mark.parametrize('marker', ['WV', 'WV-A', 'WX', 'WX-A', 'SCR', ' wx-a '])
def test_official_scratch_voids_and_excludes_forward(tmp_path, monkeypatch, marker):
    import sys
    sys.path.insert(0, str(path.parent))
    import hkjc_benter_forward as forward
    meeting = _integration_meeting(tmp_path, monkeypatch, '甲')
    file = meeting / '全日賽果.json'
    doc = json.loads(file.read_text())
    doc['1']['results'][1]['pos'] = marker
    file.write_text(json.dumps(doc))
    m.run_for_meeting(meeting, data_root=tmp_path)
    m.run_for_meeting(meeting, data_root=tmp_path)
    rows = m._read_records(tmp_path / 'HKJC_Benter_Stage2.jsonl')
    assert [r['kind'] for r in rows] == ['seal', 'void']
    assert rows[-1]['reason'] == 'scratched_after_seal'
    assert forward.evaluate(tmp_path, minimum=1)['count'] == 0


def test_scratch_does_not_hide_identity_error(tmp_path, monkeypatch):
    meeting = _integration_meeting(tmp_path, monkeypatch, '甲')
    file = meeting / '全日賽果.json'
    doc = json.loads(file.read_text())
    doc['1']['results'][1].update(pos='SCR', horse_name='錯')
    file.write_text(json.dumps(doc))
    m.run_for_meeting(meeting, data_root=tmp_path)
    assert m._read_records(tmp_path / 'HKJC_Benter_Stage2.jsonl')[-1]['kind'] == 'settle_error'


def test_scratch_code_property():
    import random
    import string
    rng = random.Random(20261216)
    samples = ['S...C.R...', '退出', 'WVA', 'WXA', ' W . V - A '] + [
        ''.join(rng.choices(string.ascii_letters + '.- \t', k=rng.randrange(1, 15)))
        for _ in range(5000)]
    for value in samples:
        normalized = value.strip().upper()
        assert (m.result_status(value) == 'scratched') == (normalized in {'WV', 'WV-A', 'WX', 'WX-A', 'SCR'})


def test_scratch_without_winner_retries(tmp_path, monkeypatch):
    meeting = _integration_meeting(tmp_path, monkeypatch, '甲')
    file = meeting / '全日賽果.json'
    doc = json.loads(file.read_text())
    doc['1']['results'][0]['pos'] = 'SCR'
    file.write_text(json.dumps(doc))
    report = m.run_for_meeting(meeting, data_root=tmp_path)
    assert [x['kind'] for x in m._read_records(tmp_path / 'HKJC_Benter_Stage2.jsonl')] == ['seal']
    assert any(x['reason'] == 'unsettled' for x in report['skipped'])


def test_forward_rejects_conflicting_result_void_error(tmp_path, monkeypatch):
    import sys
    sys.path.insert(0, str(path.parent))
    import hkjc_benter_forward as forward
    meeting = _integration_meeting(tmp_path, monkeypatch, '甲')
    m.run_for_meeting(meeting, data_root=tmp_path)
    ledger = tmp_path / 'HKJC_Benter_Stage2.jsonl'
    base = {'date': '2026-12-16', 'venue': 'HappyValley', 'race': 1}
    m._append_event(ledger, {**base, 'kind': 'void', 'reason': 'scratched_after_seal'})
    m._append_event(ledger, {**base, 'kind': 'settle_error', 'reason': 'bad'})
    output = forward.evaluate(tmp_path, minimum=1)
    assert output['count'] == 0 and 'conflicting' in output['rejected_evidence'][0]['reason']


def test_forward_rejects_sixty_days_forged_coefficients(tmp_path, monkeypatch):
    import hashlib
    import sys
    from datetime import date, timedelta
    sys.path.insert(0, str(path.parent))
    import hkjc_benter_forward as forward
    meeting = _integration_meeting(tmp_path, monkeypatch, '甲')
    monkeypatch.setattr(forward.stage, 'model_probabilities', lambda *a: {'1': .4, '2': .6})
    m.run_for_meeting(meeting, data_root=tmp_path)
    seal, result = m._read_records(tmp_path / 'HKJC_Benter_Stage2.jsonl')
    original_files = {p.name: p.read_text() for p in (meeting / 'Prediction_Snapshots/one').iterdir()}
    original_history = (meeting / 'HKJC_Odds_History.json').read_text()
    original_result = (meeting / '全日賽果.json').read_text()
    rows = []
    for i in range(60):
        day = (date(2026, 12, 16) + timedelta(days=i)).isoformat()
        directory = tmp_path / f'{day}_HappyValley'
        snap = directory / 'Prediction_Snapshots/one'
        snap.mkdir(parents=True, exist_ok=True)
        manifest = json.loads(original_files['manifest.json'].replace('2026-12-16', day))
        for entry in manifest['files']:
            raw = original_files[entry['name']].replace('2026-12-16', day).encode()
            (snap / entry['name']).write_bytes(raw)
            entry['sha256'] = hashlib.sha256(raw).hexdigest()
        raw_manifest = json.dumps(manifest).encode()
        (snap / 'manifest.json').write_bytes(raw_manifest)
        history = json.loads(original_history.replace('2026-12-16', day))
        (directory / 'HKJC_Odds_History.json').write_text(json.dumps(history))
        forged = dict(seal, date=day, snapshot_path=str(snap), snapshot_sha256=hashlib.sha256(raw_manifest).hexdigest(),
                      snapshot_ts=seal['snapshot_ts'].replace('2026-12-16', day),
                      post_time=seal['post_time'].replace('2026-12-16', day),
                      quote_ts=seal['quote_ts'].replace('2026-12-16', day),
                      quote_sha256=m.quote_digest(history['snapshots'][0]), alpha=1.0, beta=0.0,
                      runners=[dict(x, p=x['f']) for x in seal['runners']])
        rows.extend([forged, dict(result, date=day)])
    (tmp_path / 'HKJC_Benter_Stage2.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in rows))
    output = forward.evaluate(tmp_path)
    assert output.get('verdict') != 'PASS' and output['count'] == 0
    assert any('coefficient mismatch' in r['reason'] for r in output['rejected_evidence'])


def test_backfill_cli_uses_requested_date(tmp_path, monkeypatch, capsys):
    for day in ('2026-12-16', '2026-12-20'):
        meeting = tmp_path / f'{day}_HappyValley'
        meeting.mkdir()
        (meeting / '全日賽果.json').write_text('{}')
    called = []
    monkeypatch.setattr(m, 'run_for_meeting', lambda meeting, **kw: called.append(meeting.name) or {})
    assert m.main(['--backfill-from', '2026-12-19', '--data-root', str(tmp_path)]) == 0
    assert called == (['2026-12-20_HappyValley'] if datetime.now(m.HK).date().isoformat() >= '2026-12-20' else [])


@pytest.mark.parametrize('marker', ['S...C.R...', 'W.V.', 'W-V-A', 'WVA', 'W.X.A'])
def test_punctuated_or_unlisted_status_is_settlement_error(tmp_path, monkeypatch, marker):
    meeting = _integration_meeting(tmp_path, monkeypatch, '甲')
    file = meeting / '全日賽果.json'
    doc = json.loads(file.read_text())
    doc['1']['results'][1]['pos'] = marker
    file.write_text(json.dumps(doc))
    m.run_for_meeting(meeting, data_root=tmp_path)
    assert m._read_records(tmp_path / 'HKJC_Benter_Stage2.jsonl')[-1]['kind'] == 'settle_error'


def test_forward_sixty_days_uses_recomputed_probabilities(tmp_path, monkeypatch):
    import hashlib
    import sys
    from datetime import date, timedelta
    sys.path.insert(0, str(path.parent))
    import hkjc_benter_forward as forward
    meeting = _integration_meeting(tmp_path, monkeypatch, '甲')
    monkeypatch.setattr(forward.stage, 'model_probabilities', lambda *a: {'1': .4, '2': .6})
    monkeypatch.setattr(forward.stage, 'fit_alpha_beta', lambda *a: {'alpha': 0., 'beta': 1.})
    m.run_for_meeting(meeting, data_root=tmp_path)
    ledger = tmp_path / 'HKJC_Benter_Stage2.jsonl'
    seal, result = m._read_records(ledger)
    original_files = {p.name: p.read_text() for p in (meeting / 'Prediction_Snapshots/one').iterdir()}
    original_history = (meeting / 'HKJC_Odds_History.json').read_text()
    original_result = (meeting / '全日賽果.json').read_text()
    rows = []
    for i in range(60):
        day = (date(2026, 12, 16) + timedelta(days=i)).isoformat()
        directory = tmp_path / f'{day}_HappyValley'
        snap = directory / 'Prediction_Snapshots/one'
        snap.mkdir(parents=True, exist_ok=True)
        manifest = json.loads(original_files['manifest.json'].replace('2026-12-16', day))
        for entry in manifest['files']:
            raw = original_files[entry['name']].replace('2026-12-16', day).encode()
            (snap / entry['name']).write_bytes(raw)
            entry['sha256'] = hashlib.sha256(raw).hexdigest()
        raw_manifest = json.dumps(manifest).encode()
        (snap / 'manifest.json').write_bytes(raw_manifest)
        history = json.loads(original_history.replace('2026-12-16', day))
        (directory / 'HKJC_Odds_History.json').write_text(json.dumps(history))
        (directory / '全日賽果.json').write_text(original_result)
        rows.extend([dict(seal, date=day, snapshot_path=str(snap),
                          snapshot_sha256=hashlib.sha256(raw_manifest).hexdigest(),
                          snapshot_ts=seal['snapshot_ts'].replace('2026-12-16', day),
                          post_time=seal['post_time'].replace('2026-12-16', day),
                          quote_ts=seal['quote_ts'].replace('2026-12-16', day),
                          quote_sha256=m.quote_digest(history['snapshots'][0]),
                          runners=[dict(x) for x in seal['runners']]), dict(result, date=day)])
    def write_rows():
        ledger.write_text(''.join(json.dumps(r) + '\n' for r in rows))
    write_rows()
    baseline = forward.evaluate(tmp_path)
    assert baseline['count'] == 60 and baseline['verdict'] == 'FAIL'
    for row in rows[::2]:
        row['runners'][0]['p'] += 5e-10
    write_rows()
    assert forward.evaluate(tmp_path) == baseline
    rows[0]['runners'][0]['p'] += 1e-8
    write_rows()
    rejected = forward.evaluate(tmp_path)
    assert rejected['count'] == 59
    assert 'model probability mismatch' in rejected['rejected_evidence'][0]['reason']


def test_warmup_identical_prices_is_a_tie_not_pass():
    """Astra r4：α=0 β=1、同賠率 → p 必須等於 π（唔可以靠浮點誤差 PASS）。"""
    import hkjc_benter_stage2 as stage
    import hkjc_benter_forward as fwd
    pi = {str(i): 0.1 for i in range(1, 11)}
    f = {str(i): 0.1 for i in range(1, 11)}
    assert stage.combine(f, pi, 0.0, 1.0) == pi
    assert fwd.PASS_MARGIN > 0


@pytest.mark.parametrize('change, reason', [('mismatch', 'official_mismatch'), ('dead_heat', 'settle_error')])
def test_win_official_recheck_excludes_forward_and_fit(tmp_path, monkeypatch, caplog, change, reason):
    import sys
    sys.path.insert(0, str(path.parent))
    sys.path.insert(0, str(path.parents[4] / '.agents/skills/shared_wong_choi'))
    import hkjc_benter_forward as forward
    meeting = _integration_meeting(tmp_path, monkeypatch, '甲')
    m.run_for_meeting(meeting, data_root=tmp_path)
    evidence = tmp_path / 'HKJC_Benter_Stage2.jsonl'
    rows = m._read_records(evidence)
    if change == 'mismatch':
        result = next(r for r in rows if r['kind'] == 'result')
        result.update(winner_no='2', winner_name='乙')
        evidence.write_text(''.join(json.dumps(row, ensure_ascii=False) + '\n' for row in rows))
    else:
        official = meeting / '全日賽果.json'
        payload = json.loads(official.read_text())
        payload['1']['results'][0]['pos'] = '1 平頭馬'
        payload['1']['results'][1]['pos'] = '1 平頭馬'
        official.write_text(json.dumps(payload, ensure_ascii=False))
    result = forward.evaluate(tmp_path, minimum=1)
    assert result['count'] == 0 and 'verdict' not in result
    assert reason in result['rejected_evidence'][0]['reason']
    assert m.fit_alpha_beta(rows, '2026-12-17', 'v1', tmp_path)['calibration'] == 'warmup'
    assert reason in caplog.text
