import importlib.util
from pathlib import Path
import sys

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(ROOT / '.agents/skills/hkjc_racing/hkjc_daily_auto'))
import hkjc_exotic_shadow as shadow
from hkjc_scratch_status import classify


def test_scratch_status_normalization_properties():
    # 只 strip()+upper()；唔刪標點（Opus 2026-12-16：實際只見 WV／WV-A）
    for code in ('WV', 'WV-A', 'WX', 'WX-A', 'SCR'):
        for pad in ('', ' ', '\t'):
            assert classify(pad + code.lower() + pad) == 'scratched'
    for code in ('1', '12'):
        assert classify(' ' + code + ' ') == 'ran'
    for value in (None, '', '---', 'W???', 'WVX', 'PU', '3DH', '退出',
                  'W.V.', 'S...C.R...', 'WVA', 'W V', 'W-V'):
        assert classify(value) == 'unknown'


@pytest.mark.parametrize('status', ['', '---', 'W???', 'PU', 'WVX', '0'])
def test_unknown_result_status_stops_settlement(tmp_path, status):
    import json
    meeting = tmp_path / '2026-12-16_ShaTin'
    meeting.mkdir()
    path = meeting / 'HKJC_Exotic_Shadow.json'
    make_seal(path, {'Q': [{'combination': [1, 4], 'model_probability': .1}], 'QP': [], 'TRIO': []})
    rows = [{'horse_no': str(i), 'horse_name': f'Horse {i}', 'pos': str(i)} for i in (1, 2, 3)]
    rows.append({'horse_no': '4', 'horse_name': 'Horse 4', 'pos': status})
    (meeting / '全日賽果.json').write_text(json.dumps({'1': {'results': rows}}))
    assert shadow.run_for_meeting(meeting)['status'] == 'settle_error'
    assert json.loads(path.read_text())['settlement'] == {'status': 'settle_error', 'rows': []}


def test_harness_golden_and_combination_mass():
    spec = importlib.util.spec_from_file_location('exotic_harness', ROOT / 'docs/experiments/patches/hkjc_exotic_prob/run.py')
    harness = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(harness)
    f = np.array([.35, .25, .2, .12, .08])
    top = [.77, .68, .62, .49, .44]
    target = harness.project_top3(top, f)
    order, base = harness.joint(f, .81, .75)
    joint = harness.ipf(order, base, f, target)
    # Frozen from the original, pre-extraction research implementation.
    expected = [0.04625887761575969, 0.035990597756314094,
                0.03413068508117405, 0.04213050685676988,
                0.029277401240430528, 0.027764411374829146,
                0.028021263974438805, 0.025028198662110174,
                0.018466283894326904, 0.024315748736798298]
    np.testing.assert_allclose(joint[:10], expected, rtol=0, atol=1e-12)
    dist = shadow.probabilities([1, 2, 3, 4, 5], f, top,
        {'fit_until': '2026-12-15', 'lambda2': .81, 'lambda3': .75}, '2026-12-16')
    assert sum(dist['Q'].values()) == pytest.approx(1, abs=1e-12)
    assert sum(dist['QP'].values()) == pytest.approx(3, abs=1e-12)
    assert sum(dist['TRIO'].values()) == pytest.approx(1, abs=1e-12)
    for (a, b), actual in dist['QP'].items():
        mask = np.any(order == a - 1, axis=1) & np.any(order == b - 1, axis=1)
        assert actual == pytest.approx(joint[mask].sum(), abs=1e-12)


def test_rejects_same_day_fit():
    with pytest.raises(ValueError, match='strictly before'):
        shadow.probabilities([1, 2, 3, 4], [.25] * 4, [.75] * 4,
            {'fit_until': '2026-12-16', 'lambda2': .8, 'lambda3': .7}, '2026-12-16')


def test_prices_are_odds_blind_and_never_normalize_incomplete_books():
    distribution = {(1, 2): .5, (1, 3): .3, (2, 3): .2}
    odds = {(1, 2): 4, (1, 3): 3, (2, 3): 20}
    for pool, total in [('Q', 1), ('QP', 3)]:
        rows = shadow.priced_top_five(distribution, odds, pool)
        assert [r['combination'] for r in rows] == list(distribution)
        assert sum(r['market_probability'] for r in rows) == pytest.approx(total)
        assert rows[0]['ev'] == pytest.approx(1)
    rows = shadow.priced_top_five(distribution, {(1, 2): 4}, 'Q')
    assert all(r['market_probability'] is None for r in rows)
    assert rows[1]['odds'] is None


def test_snapshot_cutoff_and_digest():
    from datetime import datetime
    from zoneinfo import ZoneInfo
    start = datetime(2026, 12, 16, 15, 0, tzinfo=ZoneInfo('Asia/Hong_Kong'))
    def snap(at, status='START_SELL'):
        return {'captured_at': at, 'pool': {'status': status, 'odds': {'01,02': 4}}}
    snapshots = [snap('2026-12-16T09:00:00+08:00'),  # exactly six hours: rejected
                 snap('2026-12-16T14:50:00+08:00'),
                 snap('2026-12-16T14:51:00+08:00'),
                 snap('2026-12-16T14:49:59+08:00', 'UNKNOWN'),
                 snap('2026-12-15T14:50:00+08:00'),
                 snap('2026-12-16T14:50:00')]
    sealed = shadow.select_snapshot(snapshots, '2026-12-16', start, lambda s: s['pool'])
    assert sealed['captured_at'] == '2026-12-16T14:50:00+08:00'
    assert shadow.verify_snapshot(sealed)
    sealed['snapshot']['pool']['odds']['01,02'] = 5
    assert not shadow.verify_snapshot(sealed)
    assert shadow.select_snapshot([snap('2026-12-16T14:40:00+08:00', 'UNKNOWN')],
                                  '2026-12-16', start, lambda s: s['pool']) is None


def test_fit_rejects_wrong_calibration_and_mixed_model(monkeypatch):
    import model_probability as mp
    monkeypatch.setattr(mp, 'model_id', lambda platform: 'current')
    monkeypatch.setattr(mp, 'WARMUP_DAYS', 1)
    params = {'status': 'ok', 'model_id': 'current', 'fit_until': '2026-12-15', 'beta_win': .1}
    with pytest.raises(ValueError, match='version mismatch'):
        shadow.fit_before([{'date': '2026-12-15', 'model_id': 'old'}], '2026-12-16', params)
    with pytest.raises(ValueError, match='status or model version'):
        shadow.fit_before([], '2026-12-16', {**params, 'status': 'unknown'})
    with pytest.raises(ValueError, match='strictly before'):
        shadow.fit_before([], '2026-12-16', {**params, 'fit_until': '2026-12-16'})


def test_newer_unknown_snapshot_does_not_fall_back_to_stale_selling():
    from datetime import datetime
    from zoneinfo import ZoneInfo
    start = datetime(2026, 12, 16, 15, 0, tzinfo=ZoneInfo('Asia/Hong_Kong'))
    snapshots = [{'captured_at': '2026-12-16T14:40:00+08:00', 'pool': {'status': 'START_SELL', 'odds': {'01,02': 4}}},
                 {'captured_at': '2026-12-16T14:45:00+08:00', 'pool': {'status': 'UNKNOWN', 'odds': {'01,02': 4}}}]
    assert shadow.select_snapshot(snapshots, '2026-12-16', start, lambda s: s['pool']) is None


def test_fit_uses_only_earlier_dates(monkeypatch):
    import model_probability as mp
    import hkjc_exotic_probability as formulas
    monkeypatch.setattr(mp, 'model_id', lambda platform: 'current')
    monkeypatch.setattr(mp, 'WARMUP_DAYS', 1)
    seen = []
    monkeypatch.setattr(formulas, 'fit_lambdas', lambda rows, beta: (seen.extend(rows) or (.8, .7)))
    params = {'status': 'ok', 'model_id': 'current', 'fit_until': '2026-12-15', 'beta_win': .1}
    races = [{'date': '2026-12-15', 'model_id': 'current'},
             {'date': '2026-12-16', 'model_id': 'current'}]
    fit = shadow.fit_before(races, '2026-12-16', params)
    assert seen == races[:1]
    assert fit['fit_until'] == '2026-12-15'


def make_seal(path, pools, field=(1, 2, 3, 4)):
    import json
    prediction = {'races': {'1': {'start_at': '2026-12-16T15:00:00+08:00',
                                  'horse_numbers': list(field), 'horse_names': {str(i): f'Horse {i}' for i in field}, 'pools': pools}}}
    path.write_text(json.dumps({'meeting': path.parent.name, 'schema_version': 1,
        'prediction': prediction, 'prediction_sha256': shadow._digest(prediction), 'price_seals': {}}))


def test_existing_seal_waits_for_results_and_settles_idempotently(tmp_path):
    import json
    meeting = tmp_path / '2026-12-16_HappyValley'
    meeting.mkdir()
    path = meeting / 'HKJC_Exotic_Shadow.json'
    rows = lambda combination: [{'combination': combination, 'model_probability': .1}]
    make_seal(path, {'Q': rows([1, 2]), 'QP': rows([1, 3]), 'TRIO': rows([1, 2, 3])})
    assert shadow.run_for_meeting(meeting)['status'] == 'sealed'
    assert 'settlement' not in json.loads(path.read_text())
    (meeting / '全日賽果.json').write_text(json.dumps({'1': {'results': [
        {'horse_no': str(i), 'horse_name': f'Horse {i}', 'pos': str(i)} for i in range(1, 5)]}}))
    assert shadow.run_for_meeting(meeting)['status'] == 'settled'
    first = path.read_bytes()
    records = json.loads(first)['settlement']['rows']
    assert [(r['pool'], r['hit'], r['dividend']) for r in records] == [
        ('Q', True, None), ('QP', True, None), ('TRIO', True, None)]
    shadow.run_for_meeting(meeting)
    assert path.read_bytes() == first


def test_structured_dividend_and_late_arrival(tmp_path):
    import json
    meeting = tmp_path / '2026-12-16_HappyValley'
    meeting.mkdir()
    path = meeting / 'HKJC_Exotic_Shadow.json'
    make_seal(path, {'Q': [{'combination': [1, 2], 'model_probability': .1}],
                     'QP': [{'combination': [1, 3], 'model_probability': .1}], 'TRIO': []})
    result_path = meeting / '全日賽果.json'
    race = {'results': [{'horse_no': str(i), 'horse_name': f'Horse {i}', 'pos': str(i)} for i in range(1, 5)]}
    result_path.write_text(json.dumps({'1': race}))
    shadow.run_for_meeting(meeting)
    assert all(r['dividend'] is None for r in json.loads(path.read_text())['settlement']['rows'])
    race['dividends'] = {'QIN': [{'combination': '2,1', 'dividend_hkd_per_10': 55}],
                         'QPL': [{'combination': '1,3', 'dividend_hkd_per_10': 22.5}]}
    result_path.write_text(json.dumps({'1': race}))
    shadow.run_for_meeting(meeting)
    assert [r['dividend'] for r in json.loads(path.read_text())['settlement']['rows']] == [55, 22.5]
    first = path.read_bytes()
    shadow.run_for_meeting(meeting)
    assert path.read_bytes() == first


@pytest.mark.parametrize('with_dividends', [False, True])
def test_meeting_seal_and_settle_real_dividend_fixture(tmp_path, monkeypatch, with_dividends):
    import hashlib
    import json
    import model_probability as mp

    meeting = tmp_path / '2099-09-01_ShaTin'
    root = meeting / 'Prediction_Snapshots' / 'snapshot'
    root.mkdir(parents=True)
    files = {
        'Race_Start_Times.sealed.json': {'decision_at': '2099-09-01T04:00:00+00:00',
                                         'races': {'1': '2099-09-01T15:00:00+08:00'}},
        'Race_1_Logic.json': {'horses': {str(i): {'horse_name': f'Horse {i}', 'python_auto': {'scoring_contract_id': 'current',
                              'ability_score_raw': 8 - i}} for i in (1, 2, 3, 4, 7)}},
    }
    entries = []
    for name, content in files.items():
        raw = json.dumps(content).encode()
        (root / name).write_bytes(raw)
        entries.append({'name': name, 'sha256': hashlib.sha256(raw).hexdigest()})
    (root / 'manifest.json').write_text(json.dumps({'created_at': '2099-09-01T04:00:00+00:00',
        'immutable_prediction_snapshot': True, 'files': entries}))
    monkeypatch.setattr(mp, 'collect', lambda *a, **k: ([], None))
    monkeypatch.setattr(mp, 'model_id', lambda *a: 'current')
    monkeypatch.setattr(mp, 'current_model_races', lambda rows, *a: rows)
    monkeypatch.setattr(mp, 'eligible', lambda rows, *a: rows)
    monkeypatch.setattr(mp, 'params_before', lambda *a: {'beta_win': .1})
    monkeypatch.setattr(mp, 'win_probs', lambda *a: [.1, .1, .3, .3, .2])
    monkeypatch.setattr(mp, 'top3_probs', lambda *a: [.4, .4, .8, .8, .6])
    monkeypatch.setattr(shadow, 'fit_before', lambda *a: {'fit_until': '2099-08-31',
                                                           'lambda2': 1, 'lambda3': 1})
    assert shadow.run_for_meeting(meeting)['status'] == 'sealed'
    path = meeting / 'HKJC_Exotic_Shadow.json'
    sealed = json.loads(path.read_text())
    assert 'settlement' not in sealed
    (meeting / '全日賽果.json').write_text(json.dumps({'1': {'results': [
        {'horse_no': str(horse), 'horse_name': f'Horse {horse}', 'pos': str(pos)} for pos, horse in enumerate([3, 4, 7, 1, 2], 1)]}}))
    if with_dividends:
        fixture = ROOT / '.agents/skills/hkjc_racing/hkjc_race_extractor/tests/fixtures/dividends_2019-09-01_1.html'
        (meeting / '2099-09-01_1.html').write_text(fixture.read_text())
    assert shadow.run_for_meeting(meeting)['status'] == 'settled'
    first = path.read_bytes()
    doc = json.loads(first)
    assert doc['races'] == sealed['races']
    results = doc['settlement']['rows']
    assert all(set(r) == {'kind', 'date', 'venue', 'race', 'pool', 'combo', 'hit', 'dividend', 'status'} for r in results)
    q = next(r for r in results if r['pool'] == 'Q' and r['combo'] == [3, 4])
    qp = next(r for r in results if r['pool'] == 'QP' and r['combo'] == [3, 4])
    assert q['hit'] and qp['hit']
    assert q['dividend'] == (52.5 if with_dividends else None)
    assert qp['dividend'] == (23 if with_dividends else None)
    assert all(r['dividend'] is None for r in results if not r['hit'])
    shadow.run_for_meeting(meeting)
    assert path.read_bytes() == first


def test_cutoff_price_is_frozen_and_tampering_is_rejected():
    from datetime import datetime
    from zoneinfo import ZoneInfo
    tz = ZoneInfo('Asia/Hong_Kong')
    prediction = {'races': {'1': {'start_at': '2026-12-16T15:00:00+08:00',
        'horse_numbers': [1, 2, 3, 4], 'pools': {'Q': [{'combination': [1, 2], 'model_probability': .2}],
        'QP': [{'combination': [1, 2], 'model_probability': .3}], 'TRIO': []}}}}
    doc = {'prediction': prediction, 'prediction_sha256': shadow._digest(prediction)}
    def snap(minute, price):
        pool = {'status': 'START_SELL', 'odds': {'1,2': price}}
        return {'captured_at': f'2026-12-16T14:{minute}:00+08:00', 'races': {'1': {'QIN': pool, 'QPL': pool}}}
    shadow.refresh_prices(doc, [snap('40', 4)], datetime(2026, 12, 16, 14, 45, tzinfo=tz), '2026-12-16')
    assert doc['races']['1']['pools']['Q']['rows'][0]['odds'] is None
    shadow.refresh_prices(doc, [snap('40', 4), snap('50', 7), snap('51', 9)], datetime(2026, 12, 16, 14, 52, tzinfo=tz), '2026-12-16')
    assert doc['races']['1']['pools']['Q']['rows'][0]['ev'] == pytest.approx(.4)
    shadow.refresh_prices(doc, [snap('50', 99)], datetime(2026, 12, 16, 14, 55, tzinfo=tz), '2026-12-16')
    assert doc['races']['1']['pools']['Q']['rows'][0]['odds'] == 7
    doc['price_seals']['1']['Q']['snapshot']['races']['1']['QIN']['odds']['1,2'] = 99
    with pytest.raises(ValueError, match='digest'):
        shadow.refresh_prices(doc, [], datetime(2026, 12, 16, 14, 55, tzinfo=tz), '2026-12-16')


def test_void_and_invalid_result_numbers(tmp_path):
    import json
    meeting = tmp_path / '2026-12-16_ShaTin'
    meeting.mkdir()
    path = meeting / 'HKJC_Exotic_Shadow.json'
    make_seal(path, {'Q': [{'combination': [1, 4], 'model_probability': .1}], 'QP': [], 'TRIO': []})
    result = meeting / '全日賽果.json'
    def save(rows):
        result.write_text(json.dumps({'1': {'results': rows}}))
    save([{'horse_no': str(i), 'horse_name': f'Horse {i}', 'pos': str(i)} for i in (1, 2, 3)] + [{'horse_no': '4', 'horse_name': 'Horse 4', 'pos': 'WV'}])
    assert shadow.run_for_meeting(meeting)['status'] == 'settled'
    row = json.loads(path.read_text())['settlement']['rows'][0]
    assert row['status'] == 'void' and row['hit'] is None
    save([{'horse_no': '1', 'horse_name': 'Horse 1', 'pos': '1'}, {'horse_no': '1', 'horse_name': 'Horse 1', 'pos': '2'}, {'horse_no': '3', 'horse_name': 'Horse 3', 'pos': '3'}])
    assert shadow.run_for_meeting(meeting)['status'] == 'settle_error'
    save([{'horse_no': '9', 'horse_name': 'Horse 9', 'pos': '1'}, {'horse_no': '2', 'horse_name': 'Horse 2', 'pos': '2'}, {'horse_no': '3', 'horse_name': 'Horse 3', 'pos': '3'}])
    assert shadow.run_for_meeting(meeting)['status'] == 'settle_error'


def test_exotic_collector_appends_pool_snapshots_without_touching_win_place(tmp_path):
    import json
    import urllib.parse
    payload = {'data': {'raceMeetings': [{'pmPools': [
        {'oddsType': kind, 'leg': {'races': [1]}, 'sellStatus': 'START_SELL',
         'oddsNodes': [{'combString': '01,02', 'oddsValue': price}]}
        for kind, price in [('QIN', '8.5'), ('QPL', '3.2')]]}]}}
    def getter(url):
        args = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
        assert json.loads(args['variables'][0])['oddsTypes'] == ['QIN', 'QPL']
        return json.dumps(payload).encode()
    for _ in range(2):
        shadow.capture_exotic_prices(tmp_path, '2026-12-16', 'ST', getter=getter)
    doc = json.loads((tmp_path / 'HKJC_Exotic_Odds_History.json').read_text())
    assert len(doc['snapshots']) == 2
    assert doc['snapshots'][0]['races']['1']['QIN']['odds'] == {'1,2': 8.5}
    assert not (tmp_path / 'HKJC_Odds_History.json').exists()


def test_dead_heat_does_not_settle_ambiguous_pools(tmp_path):
    import json
    meeting = tmp_path / '2026-12-16_ShaTin'
    meeting.mkdir()
    path = meeting / 'HKJC_Exotic_Shadow.json'
    make_seal(path, {'Q': [{'combination': [1, 2], 'model_probability': .1}], 'QP': [], 'TRIO': []})
    rows = [{'horse_no': str(i), 'horse_name': f'Horse {i}', 'pos': pos} for i, pos in enumerate(('1 平頭馬', '1 平頭馬', '3', '4'), 1)]
    (meeting / '全日賽果.json').write_text(json.dumps({'1': {'results': rows}}))
    shadow.run_for_meeting(meeting)
    assert 'settlement' not in json.loads(path.read_text())


def test_identity_and_ambiguous_results_fail_closed(tmp_path):
    import json
    meeting = tmp_path / '2026-12-16_ShaTin'
    meeting.mkdir()
    path = meeting / 'HKJC_Exotic_Shadow.json'
    make_seal(path, {'Q': [{'combination': [1, 2], 'model_probability': .1}], 'QP': [], 'TRIO': []})
    result = meeting / '全日賽果.json'
    rows = [{'horse_no': str(i), 'horse_name': f' Horse {i} (A123) ', 'pos': str(i)} for i in range(1, 5)]
    def save():
        result.write_text(json.dumps({'1': {'results': rows}}))
    save()
    assert shadow.run_for_meeting(meeting)['status'] == 'settled'
    rows[0]['horse_name'] = 'wrong'
    save()
    assert shadow.run_for_meeting(meeting)['status'] == 'settle_error'
    assert json.loads(path.read_text())['settlement']['rows'] == []
    rows[0]['horse_name'] = 'Horse 1'
    save()
    (meeting / 'second_全日賽果.json').write_text(result.read_text())
    assert shadow.run_for_meeting(meeting)['status'] == 'settle_error'
    assert json.loads(path.read_text())['settlement']['rows'] == []


def test_resettlement_dead_heat_removes_old_result_idempotently(tmp_path):
    import json
    meeting = tmp_path / '2026-12-16_ShaTin'
    meeting.mkdir()
    path = meeting / 'HKJC_Exotic_Shadow.json'
    make_seal(path, {'Q': [{'combination': [1, 2], 'model_probability': .1}], 'QP': [], 'TRIO': []})
    result = meeting / '全日賽果.json'
    rows = [{'horse_no': str(i), 'horse_name': f'Horse {i}', 'pos': str(i)} for i in range(1, 5)]
    result.write_text(json.dumps({'1': {'results': rows}}))
    assert shadow.run_for_meeting(meeting)['status'] == 'settled'
    rows[1]['pos'] = '1 平頭馬'
    result.write_text(json.dumps({'1': {'results': rows}}))
    assert shadow.run_for_meeting(meeting)['status'] == 'sealed'
    assert 'settlement' not in json.loads(path.read_text())
    first = path.read_bytes()
    assert shadow.run_for_meeting(meeting)['status'] == 'sealed'
    assert path.read_bytes() == first


def test_dead_heat_removes_only_affected_race_on_rerun(tmp_path):
    import json
    meeting = tmp_path / '2026-12-16_ShaTin'
    meeting.mkdir()
    path = meeting / 'HKJC_Exotic_Shadow.json'
    make_seal(path, {'Q': [{'combination': [1, 2], 'model_probability': .1}], 'QP': [], 'TRIO': []})
    doc = json.loads(path.read_text())
    doc['prediction']['races']['2'] = doc['prediction']['races']['1'].copy()
    doc['prediction_sha256'] = shadow._digest(doc['prediction'])
    path.write_text(json.dumps(doc))
    result = meeting / '全日賽果.json'
    rows = [{'horse_no': str(i), 'horse_name': f'Horse {i}', 'pos': str(i)} for i in range(1, 5)]
    result.write_text(json.dumps({'1': {'results': rows}, '2': {'results': rows}}))
    assert shadow.run_for_meeting(meeting)['status'] == 'settled'
    dead_heat = [dict(row) for row in rows]
    dead_heat[1]['pos'] = '1 平頭馬'
    result.write_text(json.dumps({'1': {'results': dead_heat}, '2': {'results': rows}}))
    assert shadow.run_for_meeting(meeting)['status'] == 'settled'
    assert {r['race'] for r in json.loads(path.read_text())['settlement']['rows']} == {2}
    first = path.read_bytes()
    shadow.run_for_meeting(meeting)
    assert path.read_bytes() == first


def test_legacy_seal_without_names_cannot_settle(tmp_path):
    import json
    meeting = tmp_path / '2026-12-16_ShaTin'
    meeting.mkdir()
    path = meeting / 'HKJC_Exotic_Shadow.json'
    make_seal(path, {'Q': [{'combination': [1, 2], 'model_probability': .1}], 'QP': [], 'TRIO': []})
    doc = json.loads(path.read_text())
    del doc['prediction']['races']['1']['horse_names']
    doc['prediction_sha256'] = shadow._digest(doc['prediction'])
    path.write_text(json.dumps(doc))
    rows = [{'horse_no': str(i), 'horse_name': f'Horse {i}', 'pos': str(i)} for i in range(1, 5)]
    (meeting / '全日賽果.json').write_text(json.dumps({'1': {'results': rows}}))
    assert shadow.run_for_meeting(meeting)['status'] == 'settle_error'
    assert json.loads(path.read_text())['settlement']['rows'] == []


def _two_races(tmp_path):
    import json
    from copy import deepcopy
    meeting = tmp_path / "2026-12-16_ShaTin"
    meeting.mkdir()
    path = meeting / "HKJC_Exotic_Shadow.json"
    rows = lambda combo: [{"combination": combo, "model_probability": .1}]
    make_seal(path, {"Q": rows([1, 2]), "QP": rows([1, 3]), "TRIO": rows([1, 2, 3])})
    source = json.loads(path.read_text())
    races = source["prediction"]["races"]
    races["2"] = deepcopy(races["1"])
    source["prediction_sha256"] = shadow._digest(source["prediction"])
    path.write_text(json.dumps(source))
    for key, race in races.items():
        horses = {n: {"horse_name": name} for n, name in race["horse_names"].items()}
        (meeting / f"Race_{key}_Logic.json").write_text(json.dumps({
            "race_analysis": {"race_number": key}, "horses": horses}))
        card = f"日期: 2026-12-16\n地點: 沙田\n場次: 第{key}場\n時間: 15:00\n"
        card += "".join(f"馬號: {n}\n馬名: {h['horse_name']}\n" for n, h in horses.items())
        (meeting / f"12-16 Race {key} 排位表.md").write_text(card)
    return meeting, path, source


@pytest.mark.parametrize("change", ["name", "missing", "duplicated", "blank", "scratch", "no_number"])
def test_field_checks_include_runners_outside_top_choices(tmp_path, change):
    import json
    from types import SimpleNamespace
    from copy import deepcopy
    from importlib import util
    module = ROOT / "Horse_Racing_Dashboard/backend/services/hkjc_exotic_display.py"
    spec = util.spec_from_file_location("exotic_display_fixture", module)
    display = util.module_from_spec(spec)
    spec.loader.exec_module(display)
    meeting, path, source = _two_races(tmp_path)
    original = path.read_bytes()
    horses = [{"horse_number": n, "horse_name": f" Horse {n} (A123) "} for n in range(1, 5)]
    modified = deepcopy(horses)
    if change == "name":
        modified[-1]["horse_name"] = "Replacement"
    if change == "blank":
        modified[-1]["horse_name"] = "  "
    if change == "missing":
        modified.pop()
    if change == "duplicated":
        modified.append(modified[-1])
    if change == "scratch":
        modified[-1]["scratched"] = True
    if change == "no_number":
        modified[-1].pop("horse_number")
    races = [{"race_number": i, "horses": h, "exotic_shadow": {"stale": True}}
             for i, h in enumerate((horses, modified), 1)]
    ctx = {"races_by_analyst": {"a": races}}
    display.attach_exotic(SimpleNamespace(folder_paths={"a": meeting}), ctx)
    assert set(races[0]["exotic_shadow"]) == {"Q", "QP"}
    assert "exotic_shadow" not in races[1]
    assert original == path.read_bytes()
    assert json.loads(original)["prediction_sha256"] == source["prediction_sha256"]


def test_two_race_result_error_retains_other_rows_and_reports_error(tmp_path):
    import json
    meeting, path, source = _two_races(tmp_path)
    results = {n: {"results": [{"horse_no": str(i), "horse_name": f"Horse {i}", "pos": str(i)}
                               for i in range(1,5)]} for n in ("1", "2")}
    result = meeting / "全日賽果.json"
    result.write_text(json.dumps(results))
    assert shadow.run_for_meeting(meeting)["status"] == "settled"
    assert len(json.loads(path.read_text())["settlement"]["rows"]) == 6
    results["2"]["results"][3]["horse_name"] = "Replacement"
    result.write_text(json.dumps(results))
    for _ in range(2):
        out = shadow.run_for_meeting(meeting)
        assert out["status"] == "settle_error" and out["failed_races"] == ["2"]
        doc = json.loads(path.read_text())
        assert doc["prediction"] == source["prediction"]
        assert doc["settlement"]["status"] == "settle_error"
        assert doc["failed_races"] == ["2"]
        assert [x["race"] for x in doc["settlement"]["rows"]] == [1, 1, 1]
    results["2"]["results"][3]["horse_name"] = "Horse 4"
    result.write_text(json.dumps(results))
    assert shadow.run_for_meeting(meeting)["status"] == "settled"
    assert "failed_races" not in json.loads(path.read_text())


def test_live_replacement_vetoes_only_its_new_seals(tmp_path):
    import json
    from datetime import datetime
    meeting, path, source = _two_races(tmp_path)
    pool = {"status": "START_SELL", "odds": {"1,2": 7.5, "1,3": 6.0}}
    snap = {"captured_at": "2026-12-16T14:50:00+08:00",
            "races": {i: {"QIN": pool, "QPL": pool} for i in ("1", "2")}}
    (meeting / "HKJC_Exotic_Odds_History.json").write_text(json.dumps({
        "date": "2026-12-16", "venue": "ShaTin", "venue_code": "ST", "platform": "hkjc",
        "snapshots": [snap]}))
    for i in ("1", "2"):
        logic = {"race_analysis": {"race_number": i}, "horses": {
            str(n): {"horse_name": f"Horse {n}"} for n in range(1, 5)}}
        if i == "2":
            logic["horses"]["4"]["horse_name"] = "Replacement"
        (meeting / f"Race_{i}_Logic.json").write_text(json.dumps(logic))
    vetoes = shadow.quote_vetoes(meeting, source["prediction"]["races"])
    assert vetoes == {"2": "changed_field"}
    allowed = set(source["prediction"]["races"]) - set(vetoes)
    assert allowed == {"1"}
    shadow.refresh_prices(source, [snap], datetime.fromisoformat("2026-12-16T14:51:00+08:00"),
                          "2026-12-16", quote_races=allowed)
    assert set(source["price_seals"]["1"]) == {"Q", "QP"}
    assert not source["price_seals"]["2"]
    assert source["races"]["2"]["pools"]["Q"]["rows"][0]["odds"] is None
    (meeting / "Race_1_Logic.json").write_text('{"horses": {}, "horses": {}}')
    assert shadow.quote_vetoes(meeting, source["prediction"]["races"])["1"] == "unreadable_logic"
    path.write_text(json.dumps(source))
    result = shadow.run_for_meeting(meeting)
    assert set(result["quote_vetoes"]) == {"1", "2"}
    assert json.loads(path.read_text())["price_seals"] == source["price_seals"]


def test_missing_live_inputs_and_new_card_are_reported(tmp_path):
    import json
    meeting, path, source = _two_races(tmp_path)
    (meeting / "Race_1_Logic.json").unlink()
    card = meeting / "12-16 Race 2 排位表.md"
    text = card.read_text()
    card.write_text(text.replace("Horse 4", "New horse"))
    vetoes = shadow.run_for_meeting(meeting)["quote_vetoes"]
    assert vetoes == {"1": "unreadable_logic", "2": "changed_card"}
    assert json.loads(path.read_text())["quote_vetoes"] == vetoes
    card.write_text(text.replace("15:00", "14:50"))
    assert shadow.quote_vetoes(meeting, source["prediction"]["races"])["2"] == "retimed"


def test_optional_verifier_failure_can_only_veto_new_quotes(tmp_path, monkeypatch):
    import json
    meeting, path, source = _two_races(tmp_path)
    def faulty(*args):
        raise ImportError("extractor unavailable")
    monkeypatch.setattr(shadow, "quote_vetoes", faulty)
    result = meeting / "全日賽果.json"
    results = {n: {"results": [{"horse_no": str(i), "horse_name": f"Horse {i}", "pos": str(i)}
                               for i in range(1, 5)]} for n in ("1", "2")}
    result.write_text(json.dumps(results))
    out = shadow.run_for_meeting(meeting)
    assert out["status"] == "settled" and out["quote_vetoes"] == {"1":"veto_error", "2":"veto_error"}
    assert len(json.loads(path.read_bytes())["settlement"]["rows"]) == 6
    results["1"]["results"][0]["horse_name"] = "New"
    result.write_text(json.dumps(results))
    out = shadow.run_for_meeting(meeting)
    assert out["status"] == "settle_error" and out["failed_races"] == ["1"]
    result.write_text("{")
    assert shadow.run_for_meeting(meeting)["status"] == "settle_error"
    assert "failed_races" not in json.loads(path.read_bytes())


def test_declared_scratch_supersedes_stale_logic_for_prices_only(tmp_path):
    import json
    meeting, path, source = _two_races(tmp_path)
    from datetime import datetime
    data = {"date": "2026-12-16", "venue": "ShaTin", "platform": "hkjc",
            "source": "bet.hkjc.com GraphQL sp4e_racing_pmPool (WIN, PLA)",
            "snapshots": [{"captured_at": "2026-12-16T07:00:00+08:00", "races": {
                "1": {"pre_race": True, "scratched": ["3"]},
                "2": {"pre_race": False, "scratched": ["2"]}}}]}
    (meeting / "HKJC_Odds_History.json").write_text(json.dumps(data))
    cutoff = datetime.fromisoformat("2026-12-16T14:50:00+08:00")
    assert shadow.quote_vetoes(meeting, source["prediction"]["races"], as_of=cutoff) == {"1": "withdrawal"}


def _live_books(tmp_path):
    import json
    from datetime import datetime
    meeting, path, doc = _two_races(tmp_path)
    doc["sealed_at"] = "2026-12-16T09:20:00+08:00"
    doc["quote_vetoes"] = {"2": "changed_field"}
    doc["races"] = {"2": {"test": "untouched"}}
    path.write_text(json.dumps(doc))
    oc = shadow._odds_source()
    at = "2026-12-16T14:48:01+08:00"
    win = {"runners": {str(n): {"win": 4.2, "place": 2.3} for n in range(1, 5)},
           "pre_race": True, "scratched": [], "win_status": "START_SELL", "place_status": "START_SELL"}
    oc.write_snapshot(meeting, race_date=meeting.name[:10], venue="ShaTin", venue_code="ST",
                      races={"1": win, "2": win}, label="live_t10_R1", captured_at=datetime.fromisoformat(at))
    ex = {k: {"status": "START_SELL", "odds": {c: 8.1 for c in ("1,2", "1,3", "2,3")}}
          for k in ("QIN", "QPL")}
    oc.append_exotic_snapshot(meeting, oc.exotic_identity(meeting.name[:10], "ShaTin", "ST"),
                              {"captured_at": at, "races": {"1": ex, "2": ex}})
    return meeting, path, doc, oc, datetime.fromisoformat("2026-12-16T14:55:00+08:00")


def test_live_seal_is_scoped_to_one_race_and_immutable(tmp_path):
    import json
    from datetime import timedelta
    meeting, path, doc, oc, now = _live_books(tmp_path)
    before = path.read_bytes()
    def seal(at):
        return shadow.seal_live_prices(meeting, "1", clock=lambda: at)
    assert seal(now - timedelta(seconds=301)) == "early"
    assert seal(now + timedelta(minutes=5)) == "closed"
    assert path.read_bytes() == before
    assert seal(now - timedelta(minutes=5)) == "sealed"
    first = path.read_bytes()
    new = json.loads(first)
    assert new["prediction"] == doc["prediction"]
    assert new["prediction_sha256"] == doc["prediction_sha256"]
    assert new["quote_vetoes"] == doc["quote_vetoes"]
    assert new["races"]["2"] == doc["races"]["2"]
    assert set(new["price_seals"]) == {"1"}
    assert set(new["price_seals"]["1"]) == {"Q", "QP"}
    assert all(shadow.verify_snapshot(s) for s in new["price_seals"]["1"].values())
    assert seal(now) == "unchanged"
    assert path.read_bytes() == first


@pytest.mark.parametrize("change", [
    "changed_field", "timetable", "withdrawal", "hidden_runner", "closed", "win_history",
    "ex_history", "legacy", "prediction", "after_first_start", "quote_before_forecast", "settled",
    "late_price", "duplicate", "duplicate_pair", "wrong_runner", "future_market", "float_nan",
    "missing", "symlink", "busy", "win_busy", "ex_busy", "preexisting_bad", "after_jump",
    "changed_while_writing"
])
def test_live_ineligible_or_unstable_keeps_original_bytes(tmp_path, change):
    import fcntl
    import json
    from contextlib import ExitStack
    from datetime import timedelta
    meeting, path, doc, oc, now = _live_books(tmp_path)
    wp, ep = meeting / oc.ODDS_HISTORY, meeting / oc.EXOTIC_HISTORY
    win, ex = json.loads(wp.read_bytes()), json.loads(ep.read_bytes())
    q = ex["snapshots"][0]
    pool = q["races"]["1"]["QIN"]
    w = win["snapshots"][0]["races"]["1"]
    if change == "changed_field":
        (meeting / "Race_1_Logic.json").write_text("{}")
    if change == "timetable":
        card = meeting / "12-16 Race 1 排位表.md"
        card.write_text(card.read_text().replace("15:00", "15:02"))
    if change == "withdrawal":
        w["scratched"] = ["4"]
    if change == "hidden_runner":
        del w["runners"]["4"]
    if change == "closed":
        w["place_status"] = "STOP_SELL"
    if change == "win_history":
        win["venue"] = "HappyValley"
    if change == "ex_history":
        ex["date"] = "2026-12-15"
    if change == "legacy":
        ex.pop("source")
    if change == "prediction":
        doc["prediction_sha256"] = "0" * 64
    if change == "after_first_start":
        doc["sealed_at"] = "2026-12-16T15:00:00+08:00"
    if change == "quote_before_forecast":
        doc["sealed_at"] = "2026-12-16T14:49:00+08:00"
    if change == "settled":
        doc["settlement"] = {"rows": []}
    if change == "late_price":
        q["captured_at"] = "2026-12-16T14:50:01+08:00"
    if change == "duplicate":
        ex["snapshots"].append(q)
    if change == "duplicate_pair":
        pool["odds"]["02,01"] = 4
    if change == "wrong_runner":
        pool["odds"]["1,5"] = 3
    if change == "future_market":
        pool["lastUpdateTime"] = "2026-12-16T15:06:45+08:00"
    if change == "float_nan":
        pool["odds"]["1,2"] = float("nan")
    if change == "preexisting_bad":
        doc["price_seals"] = {"2": {"QP": {}}}
    path.write_text(json.dumps(doc))
    wp.write_text(json.dumps(win))
    ep.write_text(json.dumps(ex))
    if change == "symlink":
        ep.rename(meeting / "foreign")
        ep.symlink_to(meeting / "foreign")
    if change == "missing":
        path.unlink()
    original = path.read_bytes() if path.exists() else None
    calls = []
    def clock():
        calls.append(1)
        if len(calls) >= 2:
            if change == "changed_while_writing":
                ep.write_bytes(ep.read_bytes() + b" ")
            if change == "after_jump":
                return now + timedelta(minutes=5)
        return now
    with ExitStack() as stack:
        locks = {"busy": ".hkjc_exotic_shadow.lock", "win_busy": oc.WIN_HISTORY_LOCK,
                 "ex_busy": oc.EXOTIC_HISTORY_LOCK}
        if change in locks:
            lock = stack.enter_context((meeting / locks[change]).open("a"))
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            status = shadow.seal_live_prices(meeting, "1", clock=clock)
        except (ValueError, OSError):
            assert change in {"duplicate", "duplicate_pair", "symlink", "ex_history", "legacy",
                              "wrong_runner", "win_history", "after_first_start", "quote_before_forecast",
                              "preexisting_bad", "future_market", "float_nan"}
        else:
            assert status in {"closed", "busy", "changed", "invalid", "missing", "veto", "unavailable"}
    assert not list(meeting.glob(".live-exotic-*"))
    assert (path.read_bytes() if path.exists() else None) == original


def test_live_and_lineup_collectors_keep_each_others_writes(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    import json
    oc = shadow._odds_source()
    payload = {"data": {"raceMeetings": [{"pmPools": [
        {"oddsType": "QIN", "leg": {"races": [1]}, "sellStatus": "START_SELL",
         "oddsNodes": [{"combString": "01,02", "oddsValue": "8.1"}]}]}]}}
    def getter(_):
        return json.dumps(payload).encode()
    def append(n):
        if n % 2:
            shadow.capture_exotic_prices(tmp_path, "2026-12-16", "ST", getter=getter)
        else:
            oc.capture_exotic_meeting(tmp_path, race_date="2026-12-16", venue="ShaTin",
                                      venue_code="ST", label="live_t10_R1", getter=getter)
    with ThreadPoolExecutor(max_workers=5) as pool:
        list(pool.map(append, range(24)))
    doc = json.loads((tmp_path / oc.EXOTIC_HISTORY).read_bytes())
    assert doc["venue_code"] == "ST" and doc["venue"] == "ShaTin"
    assert len(doc["snapshots"]) == 13
    assert sum(s.get("label") == "live_t10_R1" for s in doc["snapshots"]) == 1


@pytest.mark.parametrize("missing", ["ODDS_HISTORY", "EXOTIC_HISTORY"])
def test_missing_source_is_retryable_and_does_not_modify_seal(tmp_path, missing):
    meeting, path, _, oc, now = _live_books(tmp_path)
    before = path.read_bytes()
    (meeting / getattr(oc, missing)).unlink()
    assert shadow.seal_live_prices(meeting, "1", clock=lambda: now) == "missing"
    assert path.read_bytes() == before


def test_padded_live_pairs_survive_full_settlement_and_replay(tmp_path):
    import json
    from datetime import timedelta
    meeting, path, _, oc, now = _live_books(tmp_path)
    history = meeting / oc.EXOTIC_HISTORY
    src = json.loads(history.read_bytes())
    snapshot = src["snapshots"][0]
    for market in snapshot["races"]["1"].values():
        market["odds"] = {"01,02": 7.8, "01,03": 5.2, "02,03": 6.1}
    snapshot["captured_at"] = (now - timedelta(minutes=5) + timedelta(microseconds=1)).isoformat()
    before = path.read_bytes()
    history.write_text(json.dumps(src))
    assert shadow.seal_live_prices(meeting, "1", clock=lambda: now) == "missing"
    assert path.read_bytes() == before
    snapshot["captured_at"] = (now - timedelta(minutes=5, microseconds=1)).isoformat()
    history.write_text(json.dumps(src))
    assert shadow.seal_live_prices(meeting, "1", clock=lambda: now) == "sealed"
    locked = json.loads(path.read_bytes())
    assert locked["races"]["1"]["pools"]["Q"]["rows"][0]["odds"] == 7.8
    assert locked["races"]["1"]["pools"]["QP"]["rows"][0]["odds"] == 5.2
    result = {n: {"results": [{"horse_no": str(i), "horse_name": f"Horse {i}", "pos": str(i)}
                              for i in range(1, 5)]} for n in ("1", "2")}
    output = meeting / "全日賽果.json"
    result["1"]["provisional"] = True
    output.write_text(json.dumps(result))
    assert shadow.run_for_meeting(meeting)["status"] == "settle_error"
    assert {r["race"] for r in json.loads(path.read_bytes())["settlement"]["rows"]} == {2}
    result["1"]["provisional"] = False
    output.write_text(json.dumps(result))
    assert shadow.run_for_meeting(meeting)["status"] == "settled"
    data = path.read_bytes()
    final = json.loads(data)
    assert final["price_seals"]["1"] == locked["price_seals"]["1"]
    assert len(final["settlement"]["rows"]) == 6
    assert shadow.run_for_meeting(meeting)["status"] == "settled"
    assert path.read_bytes() == data


@pytest.mark.parametrize("field", ["lastUpdateTime", "oddsLastUpdateTime"])
@pytest.mark.parametrize("precise", [False, True])
def test_zero_fraction_preserves_capture_precision(tmp_path, field, precise):
    import json
    meeting, path, _, oc, now = _live_books(tmp_path)
    history = meeting / oc.EXOTIC_HISTORY
    doc = json.loads(history.read_bytes())
    snapshot = doc["snapshots"][0]
    if precise:
        snapshot["captured_at"] = "2026-12-16T14:48:01.000000+08:00"
    snapshot["races"]["1"]["QIN"][field] = "2026-12-16T14:48:01.000001+08:00"
    history.write_text(json.dumps(doc))
    before = path.read_bytes()
    if precise:
        with pytest.raises(ValueError, match="future pool update"):
            shadow.seal_live_prices(meeting, "1", clock=lambda: now)
        assert path.read_bytes() == before
    else:
        assert shadow.seal_live_prices(meeting, "1", clock=lambda: now) == "sealed"
