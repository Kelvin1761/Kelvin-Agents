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
    monkeypatch.setattr(m, 'HKJC_WIN_V2_SWITCH_DAY', '2026-01-01')
    import hkjc_benter_stage2 as imported_stage
    monkeypatch.setattr(imported_stage, 'HKJC_WIN_V2_SWITCH_DAY', '2026-01-01')
    import hkjc_benter_place as imported_place
    monkeypatch.setattr(imported_place, 'PLACE_V2_SWITCH_DAY', '2026-01-01')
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
        (meeting / '全日賽果.json').write_text(json.dumps({'1': {'racedate': '2026-12-16', 'venue': 'HappyValley', 'race_no': 1, 'results': [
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
        (meeting / '全日賽果.json').write_text(json.dumps({'1': {'racedate': day, 'venue': 'HV', 'race_no': 1, 'results': [
            {'horse_no': '1', 'horse_name': '甲', 'pos': '1'},
            {'horse_no': '2', 'horse_name': '乙', 'pos': '2'}]}}))
        rows.extend([{'kind': 'seal', 'date': day, 'venue': 'HV', 'race': 1, 'model_version': 'old',
                      'runners': [{'no': '1', 'name': '甲', 'f': .5, 'pi': .5}, {'no': '2', 'name': '乙', 'f': .5, 'pi': .5}]},
                     {'kind': 'result', 'date': day, 'venue': 'HV', 'race': 1, 'winner_no': '1', 'winner_name': '甲'}])
    assert m.fit_alpha_beta(rows, '2026-12-16', 'new', tmp_path)['calibration'] == 'warmup'
    assert m.fit_alpha_beta(rows, '2026-12-16', 'old', tmp_path)['calibration'] == 'warmup'
    assert m.fit_alpha_beta(rows, '2026-12-16', 'old', tmp_path, None)['calibration'] == 'mle'
    assert m.fit_alpha_beta(rows, '2026-11-20', 'old', tmp_path)['calibration'] == 'warmup'
    for row in rows:
        if row['kind'] == 'seal' and row['date'] <= '2026-11-10':
            row['code_version'] = m.WIN_CODE_VERSION
    assert m.fit_alpha_beta(rows, '2026-12-16', 'old', tmp_path)['calibration'] == 'warmup'
    assert m.fit_alpha_beta(rows, '2026-12-16', 'old', tmp_path, None)['calibration'] == 'warmup'


@pytest.mark.parametrize('value', [999, 1000, 0, -1, 1, None, float('nan'), float('inf'), True, False])
@pytest.mark.parametrize('arm', ['win', 'place'])
def test_invalid_price_skips_entire_market(value, arm):
    if arm == 'place' and value is not True and value == 1:
        pytest.skip('位置賠率 1.0 係馬會最低派彩，v2 照收（I199）')
    import hkjc_benter_place as place
    runners = ['1', '2', '3', '4']
    pool = {'runners': {n: {'win': 4, 'place': 2} for n in runners}}
    pool['runners']['1'][arm] = value
    module = m if arm == 'win' else place
    with pytest.raises(ValueError, match=f'missing_or_invalid_{"win" if arm == "win" else "pla"}_price'):
        module.market_probs(pool, runners)
    del pool['runners']['1'][arm]
    with pytest.raises(ValueError, match='missing_or_invalid'):
        module.market_probs(pool, runners)


def test_forward_reads_legacy_only_on_explicit_version(tmp_path, monkeypatch):
    import hkjc_benter_forward as forward
    meeting = _integration_meeting(tmp_path, monkeypatch, '甲')
    monkeypatch.setattr(forward.stage, 'model_probabilities', lambda *a: {'1': .4, '2': .6})
    m.run_for_meeting(meeting, data_root=tmp_path)
    ledger = tmp_path / 'HKJC_Benter_Stage2.jsonl'
    rows = m._read_records(ledger)
    assert rows[0].pop('code_version') == m.WIN_CODE_VERSION
    ledger.write_text(''.join(json.dumps(row) + '\n' for row in rows))
    before = ledger.read_bytes()
    assert forward.evaluate(tmp_path, minimum=1)['count'] == 0
    assert forward.evaluate(tmp_path, minimum=1, code_version=None)['count'] == 1
    assert ledger.read_bytes() == before
    # A later v2 seal with another model must not contaminate legacy evaluation.
    v2 = dict(rows[0], date='2026-12-17', model_version='different', code_version=m.WIN_CODE_VERSION)
    with ledger.open('a') as stream:
        stream.write(json.dumps(v2) + '\n')
    assert forward.evaluate(tmp_path, minimum=1, code_version=None)['count'] == 1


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


def test_rerun_after_results_superseded_adds_no_ledger_rows(tmp_path, monkeypatch):
    """補抓更齊取代正式檔（舊名改正式名、加咗一場冇封印嘅場次）：已結算事件 key 已存在，重跑兩次都唔加行。"""
    db_path = path.parents[1] / 'hkjc_reflector' / 'scripts' / 'hkjc_results_db.py'
    db_spec = importlib.util.spec_from_file_location('_hkjc_results_db_benter', db_path)
    db = importlib.util.module_from_spec(db_spec)
    db_spec.loader.exec_module(db)
    import hashlib
    meeting = _integration_meeting(tmp_path, monkeypatch, '甲')
    original = meeting / '全日賽果.json'
    payload = json.loads(original.read_text())
    payload['1']['results'].append({'horse_no': '3', 'horse_name': '丙', 'pos': '3'})
    original.write_text(json.dumps(payload))
    snap = meeting / 'Prediction_Snapshots' / 'one'
    logic_path = snap / 'Race_1_Logic.json'
    logic = json.loads(logic_path.read_text())
    logic['horses']['3'] = {'horse_name': '丙', 'python_auto': {'ability_score_raw': 3, 'scoring_contract_id': 'v1'}}
    logic_path.write_text(json.dumps(logic))
    manifest_path = snap / 'manifest.json'
    manifest = json.loads(manifest_path.read_text())
    next(item for item in manifest['files'] if item['name'] == logic_path.name)['sha256'] = hashlib.sha256(logic_path.read_bytes()).hexdigest()
    manifest_path.write_text(json.dumps(manifest))
    odds_path = meeting / 'HKJC_Odds_History.json'
    odds = json.loads(odds_path.read_text())
    odds['snapshots'][0]['races']['1']['runners']['3'] = {'win': 5}
    odds_path.write_text(json.dumps(odds))
    monkeypatch.setattr(m, 'model_probabilities', lambda *a: {'1': .4, '2': .4, '3': .2})
    assert m.run_for_meeting(meeting, data_root=tmp_path)['settled'] == 1
    ledger = tmp_path / 'HKJC_Benter_Stage2.jsonl'
    before = ledger.read_bytes()
    extra = {'2': {'racedate': '2026-12-16', 'venue': 'HappyValley', 'race_no': 2, 'results': [
        {'horse_no': str(n), 'horse_name': f'馬{n}', 'pos': str(n)} for n in (1, 2, 3)]}}
    target = meeting / f'{meeting.name}_全日賽果.json'
    assert db.install_results(target, extra)
    assert [p.name for p in meeting.glob('*全日賽果.json')] == [target.name]
    for _ in range(2):
        assert m.run_for_meeting(meeting, data_root=tmp_path)['settled'] == 0
    assert ledger.read_bytes() == before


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
    assert [x['kind'] for x in m._read_records(tmp_path / 'HKJC_Benter_Stage2.jsonl')] == ['seal', 'settle_error']
    assert any(x['reason'] == 'settle_error' for x in report['skipped'])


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
        (directory / '全日賽果.json').write_text(original_result.replace('2026-12-16', day))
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


def test_v2_switch_prevents_backfill_and_retry(tmp_path, monkeypatch):
    meeting = _integration_meeting(tmp_path, monkeypatch, '甲')
    monkeypatch.setattr(m, 'HKJC_WIN_V2_SWITCH_DAY', '2026-12-20')
    for _ in range(2):
        m.run_for_meeting(meeting, data_root=tmp_path)
    assert not [r for r in m._read_records(tmp_path / 'HKJC_Benter_Stage2.jsonl')
                if r.get('kind') == 'seal' and r.get('code_version') == m.WIN_CODE_VERSION]


def test_scoring_snapshot_selection_before_quote():
    early = m.timestamp('2026-12-20T10:00:00+08:00')
    late = m.timestamp('2026-12-20T10:55:00+08:00')
    quote = {'captured_at': '2026-12-20T10:50:00+08:00'}
    assert m.select_scoring_snapshot([(late, 'late'), (early, 'early')], quote)[1] == 'early'
    assert m.select_scoring_snapshot([(late, 'late')], quote) is None


@pytest.mark.parametrize('days,expected', [(19, 'warmup'), (20, 'mle'), (21, 'mle')])
def test_v2_fit_warmup_boundary(tmp_path, monkeypatch, days, expected):
    from datetime import date, timedelta
    import scipy.optimize
    from types import SimpleNamespace
    monkeypatch.setattr(m, 'verify_win_settlement', lambda *a: '1')
    monkeypatch.setattr(scipy.optimize, 'minimize', lambda *a, **kw: SimpleNamespace(success=True, x=[.2, .8]))
    rows = []
    for i in range(days):
        day = (date(2026, 12, 20) + timedelta(days=i)).isoformat()
        base = {'date': day, 'venue': 'HV', 'race': 1}
        rows.extend([{**base, 'kind': 'seal', 'model_version': 'v1', 'code_version': m.WIN_CODE_VERSION,
                      'runners': [{'no': '1', 'f': .5, 'pi': .5}, {'no': '2', 'f': .5, 'pi': .5}]},
                     {**base, 'kind': 'result'}])
    assert m.fit_alpha_beta(rows, '2027-03-01', 'v1', tmp_path)['calibration'] == expected


def test_later_snapshot_does_not_hide_eligible_snapshot(tmp_path, monkeypatch):
    import hashlib
    import shutil
    import hkjc_benter_preview as preview
    import model_probability as model
    meeting = _integration_meeting(tmp_path, monkeypatch, '甲')
    history_path = meeting / 'HKJC_Odds_History.json'
    history = json.loads(history_path.read_text())
    history['snapshots'][0]['captured_at'] = '2026-12-16T10:45:00+08:00'
    history_path.write_text(json.dumps(history))
    snap = meeting / 'Prediction_Snapshots' / 'one'
    later = snap.parent / 'two'
    shutil.copytree(snap, later)
    manifest_path = later / 'manifest.json'
    manifest = json.loads(manifest_path.read_text())
    manifest['created_at'] = '2026-12-16T10:48:00+08:00'
    times_path = later / 'Race_Start_Times.sealed.json'
    times = json.loads(times_path.read_text())
    times['decision_at'] = manifest['created_at']
    times_path.write_text(json.dumps(times))
    for entry in manifest['files']:
        entry['sha256'] = hashlib.sha256((later / entry['name']).read_bytes()).hexdigest()
    manifest_path.write_text(json.dumps(manifest))
    seen = []
    original = model._hkjc_logic_rows
    def record_snapshot(directory, *args, **kwargs):
        seen.append(Path(directory).name)
        return original(directory, *args, **kwargs)
    monkeypatch.setattr(model, '_hkjc_logic_rows', record_snapshot)
    payload = preview.build_preview(meeting, m.timestamp('2026-12-16T10:50:00+08:00'), data_root=tmp_path)
    row = next(row for row in payload['races'] if row['arm'] == 'hkjc_win_t10')
    result = m.run_for_meeting(meeting, data_root=tmp_path)
    assert result['sealed'] == 1
    seal = m._read_records(tmp_path / 'HKJC_Benter_Stage2.jsonl')[0]
    assert seen[:2] == ['one', 'one']
    assert Path(seal['snapshot_path']).name == 'one'
    assert row['quote_at'] == seal['quote_ts']
    assert {r['no']: r['pi'] for r in row['runners']} == {r['no']: r['pi'] for r in seal['runners']}


def test_conflicting_post_times_skip_preview_and_win_seal(tmp_path, monkeypatch):
    import hashlib
    import shutil
    import hkjc_benter_preview as preview
    import hkjc_benter_place as place
    meeting = _integration_meeting(tmp_path, monkeypatch)
    snap = meeting / 'Prediction_Snapshots' / 'one'
    other = snap.parent / 'two'
    shutil.copytree(snap, other)
    times_path = other / 'Race_Start_Times.sealed.json'
    times = json.loads(times_path.read_text())
    times['races']['1'] = '2026-12-16T11:30:00+08:00'
    times_path.write_text(json.dumps(times))
    manifest_path = other / 'manifest.json'
    manifest = json.loads(manifest_path.read_text())
    for entry in manifest['files']:
        entry['sha256'] = hashlib.sha256((other / entry['name']).read_bytes()).hexdigest()
    manifest_path.write_text(json.dumps(manifest))
    payload = preview.build_preview(meeting, m.timestamp('2026-12-16T10:50:00+08:00'), data_root=tmp_path)
    assert payload['races'] == []
    received = []
    monkeypatch.setattr(place, 'run_for_meeting', lambda meeting, day, venue, output, races, *args, **kwargs: received.append(races))
    report = m.run_for_meeting(meeting, data_root=tmp_path)
    assert report['sealed'] == 0 and received == [{}]
    assert {'race': 1, 'reason': 'conflicting_post_times'} in report['skipped']


def _resolve(day, *pairs):
    from datetime import timedelta
    seen = [(m.timestamp(f'{day}T{c}:00+08:00'), m.timestamp(f'{day}T{p}:00+08:00')) for c, p in pairs]
    rows = [(c, p, i) for i, (c, p) in enumerate(seen) if c <= p - timedelta(minutes=10)]
    kept = m.resolve_post_times({6: rows}, {6: seen})
    return [row[2] for row in kept[6]] if 6 in kept else None


def test_postponed_race_uses_latest_sealed_time_from_switch_day():
    new = '2026-12-31'
    assert _resolve(new, ('20:55', '21:15'), ('08:00', '21:10'), ('20:51', '21:15')) == [0, 2]
    # 過咗原截點先再推遲：保守用截點前嗰個時間
    assert _resolve(new, ('08:00', '21:10'), ('21:14', '21:20')) == [0]
    # 改早、先遲後早、早咗又遲返、截點後先改早、同刻兩個時間：全部成場剔
    for pairs in ([('08:00', '21:15'), ('20:51', '21:10')],
                  [('08:00', '21:10'), ('20:25', '21:15'), ('21:01', '21:10')],
                  [('08:00', '21:15'), ('20:25', '21:10'), ('20:40', '21:15')],
                  [('08:00', '21:15'), ('21:01', '21:10')],
                  [('20:51', '21:10'), ('20:51', '21:15')]):
        assert _resolve(new, *pairs) is None, pairs
    # 截點前最後時間嗰張冇評分檔：剔，唔退返舊時間
    at = lambda clock: m.timestamp(f'{new}T{clock}:00+08:00')
    scored = [(at('18:10'), at('21:00')), (at('20:33'), at('21:05'))]
    assert m.resolve_post_times({6: scored}, {6: scored + [(at('20:44'), at('21:10'))]}) == {}
    # 切換日之前一字不變
    assert _resolve('2026-12-30', ('08:00', '21:10'), ('20:51', '21:15')) is None
    assert _resolve('2026-12-30', ('08:00', '21:15'), ('21:01', '21:15'), ('21:06', '21:10')) == [0, 1]


def test_postponed_race_seals_win_and_place_with_the_new_time(tmp_path, monkeypatch):
    import hashlib
    import shutil
    import hkjc_benter_place as place
    monkeypatch.setattr(m, 'POST_TIME_SWITCH_DAY', '2026-12-16')
    import hkjc_benter_stage2 as imported_stage
    monkeypatch.setattr(imported_stage, 'POST_TIME_SWITCH_DAY', '2026-12-16')
    meeting = _integration_meeting(tmp_path, monkeypatch)
    snap = meeting / 'Prediction_Snapshots' / 'one'
    old_post = json.loads((snap / 'Race_Start_Times.sealed.json').read_text())['races']['1']
    earlier = snap.parent / 'zero'
    shutil.copytree(snap, earlier)
    from datetime import timedelta
    before = (m.timestamp(old_post) - timedelta(minutes=5)).isoformat()
    manifest = json.loads((earlier / 'manifest.json').read_text())
    created = (m.timestamp(manifest['created_at']) - timedelta(minutes=5)).isoformat()
    times = json.loads((earlier / 'Race_Start_Times.sealed.json').read_text())
    times['races']['1'] = before
    times['decision_at'] = manifest['created_at'] = created
    (earlier / 'Race_Start_Times.sealed.json').write_text(json.dumps(times))
    for entry in manifest['files']:
        entry['sha256'] = hashlib.sha256((earlier / entry['name']).read_bytes()).hexdigest()
    (earlier / 'manifest.json').write_text(json.dumps(manifest))
    received = []
    monkeypatch.setattr(place, 'run_for_meeting', lambda meeting, day, venue, output, races, *a, **k: received.append(races))
    assert m.run_for_meeting(meeting, data_root=tmp_path)['sealed'] == 1
    seal = m._read_records(tmp_path / 'HKJC_Benter_Stage2.jsonl')[0]
    assert m.timestamp(seal['post_time']) == m.timestamp(old_post)
    assert Path(seal['snapshot_path']).name == 'one'
    assert [row[2].parent.name for row in received[0]['1']] == ['one']

    # 之後一張冇評分檔、但將時間改早嘅快照，都要令成場剔走
    late = snap.parent / 'late'
    shutil.copytree(earlier, late)
    for logic in late.glob('Race_*_Logic.json'):
        logic.unlink()
    manifest = json.loads((late / 'manifest.json').read_text())
    manifest['files'] = [e for e in manifest['files'] if not e['name'].endswith('_Logic.json')]
    times = json.loads((late / 'Race_Start_Times.sealed.json').read_text())
    times['decision_at'] = manifest['created_at'] = (m.timestamp(old_post) - timedelta(minutes=9)).isoformat()
    (late / 'Race_Start_Times.sealed.json').write_text(json.dumps(times))
    for entry in manifest['files']:
        entry['sha256'] = hashlib.sha256((late / entry['name']).read_bytes()).hexdigest()
    (late / 'manifest.json').write_text(json.dumps(manifest))
    conflicts = set()
    assert m.scoring_candidates(snap.parent, conflicts=conflicts) == {} and conflicts == {1}


def test_backfill_before_switch_and_cross_day_retry(tmp_path, monkeypatch):
    from datetime import datetime as real_datetime
    meeting = _integration_meeting(tmp_path, monkeypatch, '甲')
    monkeypatch.setattr(m, 'HKJC_WIN_V2_SWITCH_DAY', '2026-12-20')
    class Clock(real_datetime):
        day = 20
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, cls.day, 12, tzinfo=tz)
    monkeypatch.setattr(m, 'datetime', Clock)
    assert m.main(['--backfill-from', '2026-12-16', '--data-root', str(tmp_path)]) == 0
    Clock.day = 21
    assert m.main(['--backfill-from', '2026-12-16', '--data-root', str(tmp_path)]) == 0
    assert not [r for r in m._read_records(tmp_path / 'HKJC_Benter_Stage2.jsonl')
                if r.get('kind') == 'seal' and r.get('code_version') == m.WIN_CODE_VERSION]


def _dead_heat_rows(second='1 平頭馬'):
    return {'1': {'racedate': '2026-12-16', 'venue': 'HappyValley', 'race_no': 1,
                  'results': [{'horse_no': '1', 'horse_name': '甲', 'pos': '1 平頭馬'},
                              {'horse_no': '2', 'horse_name': '乙', 'pos': second}]}}


def test_english_dead_heat_and_incomplete_marker():
    from hkjc_result_position import is_confirmed_race
    race = _dead_heat_rows('1DH')['1']
    race['results'][0]['pos'] = '1DH'
    assert is_confirmed_race(race, '2026-12-16', 'HappyValley', 1)
    normalized = m.official_rows(race, ['甲', '乙'])
    with pytest.raises(m.DeadHeatWinner):
        m.match_result({'1': '甲', '2': '乙'}, normalized)
    race['results'][1]['pos'] = '2'
    assert not is_confirmed_race(race, '2026-12-16', 'HappyValley', 1)
    with pytest.raises(ValueError):
        m.match_result({'1': '甲', '2': '乙'}, m.official_rows(race, ['甲', '乙']))


def test_official_dead_heat_is_excluded_not_an_error(tmp_path, monkeypatch):
    meeting = _integration_meeting(tmp_path, monkeypatch, '甲')
    official = meeting / '全日賽果.json'
    output = tmp_path / 'HKJC_Benter_Stage2.jsonl'
    # 兩隻都要官方寫明平頭；淨係撞咗兩個第一仍然係錯誤。
    official.write_text(json.dumps(_dead_heat_rows('1'), ensure_ascii=False))
    m.run_for_meeting(meeting, data_root=tmp_path)
    assert [r['kind'] for r in m._read_records(output)] == ['seal', 'settle_error']
    # 未確認賽果唔准剔出。
    provisional = _dead_heat_rows()
    provisional['1']['provisional'] = True
    official.write_text(json.dumps(provisional, ensure_ascii=False))
    m.run_for_meeting(meeting, data_root=tmp_path)
    assert [r['kind'] for r in m._read_records(output)] == ['seal', 'settle_error']
    official.write_text(json.dumps(_dead_heat_rows(), ensure_ascii=False))
    for _ in range(2):
        assert m.run_for_meeting(meeting, data_root=tmp_path)['settled'] == 0
    rows = m._read_records(output)
    assert [(r['kind'], r.get('reason')) for r in rows[1:]] == [
        ('settle_error', 'unconfirmed official race'), ('void', 'dead_heat_winner')]
    assert m.verify_dead_heat(tmp_path, rows[0])
    changed = _dead_heat_rows()
    changed['1']['results'][1]['horse_name'] = '丙'
    official.write_text(json.dumps(changed, ensure_ascii=False))
    assert not m.verify_dead_heat(tmp_path, rows[0])
    for key, value in (('racedate', '2026-12-17'), ('venue', 'ShaTin'), ('race_no', 2)):
        wrong = _dead_heat_rows()
        wrong['1'][key] = value
        official.write_text(json.dumps(wrong, ensure_ascii=False))
        assert not m.verify_dead_heat(tmp_path, rows[0])
    # 官方之後改做單一冠軍：唔准報已結算，要留錯誤。
    single = _dead_heat_rows('2')
    single['1']['results'][0]['pos'] = '1'
    official.write_text(json.dumps(single, ensure_ascii=False))
    assert m.run_for_meeting(meeting, data_root=tmp_path)['settled'] == 0
    last = m._read_records(output)[-1]
    assert (last['kind'], last['reason']) == ('settle_error', 'official_result_changed_after_dead_heat')
    size = output.stat().st_size
    m.run_for_meeting(meeting, data_root=tmp_path)
    assert output.stat().st_size == size  # 重跑唔會愈寫愈長


def test_provisional_dead_heat_after_result_stays_an_error(tmp_path, monkeypatch):
    meeting = _integration_meeting(tmp_path, monkeypatch, '甲')
    assert m.run_for_meeting(meeting, data_root=tmp_path)['settled'] == 1
    rows = _dead_heat_rows()
    rows['1']['provisional'] = True
    (meeting / '全日賽果.json').write_text(json.dumps(rows, ensure_ascii=False))
    m.run_for_meeting(meeting, data_root=tmp_path)
    assert m._read_records(tmp_path / 'HKJC_Benter_Stage2.jsonl')[-1]['kind'] == 'settle_error'


def test_correction_with_scratching_after_dead_heat_is_recorded(tmp_path, monkeypatch):
    meeting = _integration_meeting(tmp_path, monkeypatch, '甲')
    output = tmp_path / 'HKJC_Benter_Stage2.jsonl'
    (meeting / '全日賽果.json').write_text(json.dumps(_dead_heat_rows(), ensure_ascii=False))
    m.run_for_meeting(meeting, data_root=tmp_path)
    rows = m._read_records(output)
    rows[-1]['race'] = '1'
    output.write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in rows))
    changed = _dead_heat_rows()
    changed['1']['results'][0]['pos'] = '1'
    changed['1']['results'][1]['pos'] = 'WV'
    (meeting / '全日賽果.json').write_text(json.dumps(changed, ensure_ascii=False))
    assert m.run_for_meeting(meeting, data_root=tmp_path)['settled'] == 0
    last = m._read_records(output)[-1]
    assert (last['kind'], last['reason']) == ('settle_error', 'official_result_changed_after_dead_heat')
