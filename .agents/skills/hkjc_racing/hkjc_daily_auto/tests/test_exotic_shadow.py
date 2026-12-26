import importlib.util
from pathlib import Path
import sys

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(ROOT / '.agents/skills/hkjc_racing/hkjc_daily_auto'))
import hkjc_exotic_shadow as shadow
from hkjc_scratch_status import classify
sys.path.insert(0, str(Path(__file__).resolve().parent))
from verified_fixture import official_meeting  # noqa: E402


def stamped(meeting, races, name='全日賽果.json'):
    """官方格式賽果（每場自帶日期／場地／場號）；排位表唔郁（`_two_races` 已寫）。
    races = {場號: 紀錄}；紀錄自己寫咗嘅身份欄優先（用嚟測錯場號）。"""
    import json
    payload = {str(n): {'racedate': meeting.name[:10], 'venue': meeting.name[11:], 'race_no': int(n), **race}
               for n, race in races.items()}
    path = meeting / name
    path.write_text(json.dumps(payload, ensure_ascii=False))
    return path


@pytest.fixture(autouse=True)
def before_receipt_cutover(monkeypatch):
    """呢批舊測試用 2099 年假賽日；收據規則另外有測試。"""
    from datetime import date
    from model_probability import _core
    monkeypatch.setattr(_core().publication, 'RECEIPT_CUTOVER', date.max)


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
    official_meeting(meeting, {1: rows})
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
    official_meeting(meeting, {1: [
        {'horse_no': str(i), 'horse_name': f'Horse {i}', 'pos': str(i)} for i in range(1, 5)]})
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
    result_path = official_meeting(meeting, {1: [
        {'horse_no': str(i), 'horse_name': f'Horse {i}', 'pos': str(i)} for i in range(1, 5)]})
    race = json.loads(result_path.read_text())['1']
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
    official_meeting(meeting, {1: [
        {'horse_no': str(horse), 'horse_name': f'Horse {horse}', 'pos': str(pos)} for pos, horse in enumerate([3, 4, 7, 1, 2], 1)]})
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
    doc = {'prediction': prediction, 'prediction_sha256': shadow._digest(prediction),
           'sealed_at': '2026-12-16T14:30:00+08:00'}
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
    card = {1: {str(i): f'Horse {i}' for i in (1, 2, 3, 4)}}  # 排位表固定，只係賽果變
    def save(rows):
        official_meeting(meeting, {1: rows}, cards=card)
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
    official_meeting(meeting, {1: rows})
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
        # 排位表跟賽果（官方兩邊一致），統一入口放行；要靠影子帳自己同封印馬名比對
        official_meeting(meeting, {1: rows})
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
    rows = [{'horse_no': str(i), 'horse_name': f'Horse {i}', 'pos': str(i)} for i in range(1, 5)]
    official_meeting(meeting, {1: rows})
    assert shadow.run_for_meeting(meeting)['status'] == 'settled'
    rows[0]['pos'] = rows[1]['pos'] = '1 平頭馬'  # 官方平頭馬：兩匹都標
    official_meeting(meeting, {1: rows})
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
    rows = [{'horse_no': str(i), 'horse_name': f'Horse {i}', 'pos': str(i)} for i in range(1, 5)]
    official_meeting(meeting, {1: rows, 2: rows})
    assert shadow.run_for_meeting(meeting)['status'] == 'settled'
    dead_heat = [dict(row) for row in rows]
    dead_heat[0]['pos'] = dead_heat[1]['pos'] = '1 平頭馬'  # 官方平頭馬：兩匹都標
    official_meeting(meeting, {1: dead_heat, 2: rows})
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
    official_meeting(meeting, {1: rows})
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
    source["sealed_at"] = "2026-12-16T14:30:00+08:00"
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


def recard(meeting, number, horse_no, name):
    """官方排位表改咗（例如封印後換馬）：排位表同賽果一致、只係同封印唔同。"""
    import re
    card = meeting / f"12-16 Race {number} 排位表.md"
    card.write_text(re.sub(rf"(馬號: {horse_no}\n馬名: ).*", lambda m: m.group(1) + name, card.read_text()))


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
    stamped(meeting, results)
    assert shadow.run_for_meeting(meeting)["status"] == "settled"
    assert len(json.loads(path.read_text())["settlement"]["rows"]) == 6
    results["2"]["results"][3]["horse_name"] = "Replacement"
    recard(meeting, 2, 4, "Replacement")
    stamped(meeting, results)
    for _ in range(2):
        out = shadow.run_for_meeting(meeting)
        assert out["status"] == "settle_error" and out["failed_races"] == ["2"]
        doc = json.loads(path.read_text())
        assert doc["prediction"] == source["prediction"]
        assert doc["settlement"]["status"] == "settle_error"
        assert doc["failed_races"] == ["2"]
        assert [x["race"] for x in doc["settlement"]["rows"]] == [1, 1, 1]
    results["2"]["results"][3]["horse_name"] = "Horse 4"
    recard(meeting, 2, 4, "Horse 4")
    stamped(meeting, results)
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
    results = {n: {"results": [{"horse_no": str(i), "horse_name": f"Horse {i}", "pos": str(i)}
                               for i in range(1, 5)]} for n in ("1", "2")}
    result = stamped(meeting, results)
    out = shadow.run_for_meeting(meeting)
    assert out["status"] == "settled" and out["quote_vetoes"] == {"1":"veto_error", "2":"veto_error"}
    assert len(json.loads(path.read_bytes())["settlement"]["rows"]) == 6
    results["1"]["results"][0]["horse_name"] = "New"
    recard(meeting, 1, 1, "New")
    stamped(meeting, results)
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


@pytest.mark.parametrize("problem", ["future", "ambiguous"])
def test_backfill_rejects_invalid_new_price(problem):
    from datetime import datetime
    prediction = {"races": {"1": {"start_at": "2026-12-16T15:00:00+08:00",
        "horse_numbers": [1, 2], "pools": {"Q": [], "QP": [], "TRIO": []}}}}
    doc = {"prediction": prediction, "prediction_sha256": shadow._digest(prediction),
           "sealed_at": "2026-12-16T14:30:00+08:00"}
    pool = {"status": "START_SELL", "odds": {"1,2": 5}}
    if problem == "future":
        pool["lastUpdateTime"] = "2026-12-16T15:01:00+08:00"
    snap = {"captured_at": "2026-12-16T14:50:00+08:00",
            "races": {"1": {"QIN": pool}}}
    snapshots = [snap, snap] if problem == "ambiguous" else [snap]
    # 單場新價唔合格：唔封呢場、記原因，但唔拋錯（唔可以拖死全日已封價嘅結算）
    shadow.refresh_prices(doc, snapshots, datetime.fromisoformat("2026-12-16T16:00:00+08:00"), "2026-12-16")
    assert not doc["price_seals"]["1"]
    assert doc["rejected_new_prices"]["1"] == {"Q": "invalid_new_price"}


@pytest.mark.parametrize('change,expected', [(None, 'settled'), ('sealed', 'settle_error'),
                                              ('pos', 'settle_error'), ('time', 'settle_error'),
                                              ('lbw', 'settle_error'), ('missing', 'settle_error')])
def test_unnumbered_withdrawal_twelve_runner_field(tmp_path, change, expected):
    import json
    meeting = tmp_path / '2026-12-20_ShaTin'
    meeting.mkdir()
    make_seal(meeting / 'HKJC_Exotic_Shadow.json',
              {'Q': [{'combination': [1, 2], 'model_probability': .1}], 'QP': [], 'TRIO': []},
              field=range(1, 13))
    rows = [{'horse_no': str(i), 'horse_name': f'Horse {i}', 'pos': str(i)} for i in range(1, 13)]
    withdrawal = {'horse_no': '', 'horse_name': '幸運有您(E356)', 'pos': '', 'draw': '---', 'lbw': '---',
                  'running_positions': '---', 'finish_time': '---', 'win_odds': '---'}
    if change == 'sealed':
        withdrawal['horse_name'] = 'Horse 1'
    elif change == 'pos':
        withdrawal['pos'] = '1'
    elif change == 'time':
        withdrawal['finish_time'] = '1:10.00'
    elif change == 'lbw':
        withdrawal['lbw'] = '1-1/2'
    elif change == 'missing':
        withdrawal = {'horse_no': '', 'pos': '', 'horse_name': withdrawal['horse_name']}
    rows.append(withdrawal)
    official_meeting(meeting, {1: rows})
    assert shadow.run_for_meeting(meeting)['status'] == expected


# 賽果本身同排位表對唔上、provisional、名次次序唔妥、場號錯：統一入口已經成日拒絕
UNIFIED_ENTRY_REJECTS = {"known_name", "extra_mismatch", "provisional", "unknown_pos", "stranger",
                         "no_winner", "unmarked_tie", "wrong_race_no", "fraction_race_no"}


@pytest.mark.parametrize("change,excluded", [
    (None, True), ("no_withdrawal", False), ("other_withdrawn", False),
    ("known_name", False), ("extra_mismatch", False), ("provisional", False), ("unknown_pos", False),
    ("stranger", False), ("overlap", False), ("twice_withdrawn", False), ("dash_name", False),
    ("no_winner", False), ("unmarked_tie", False), ("wrong_race_no", False), ("fraction_race_no", False), ("no_card", False),
])
def test_only_proven_reserve_substitution_is_excluded(tmp_path, change, excluded):
    import json
    meeting, path, source = _two_races(tmp_path)
    results = {n: {"results": [{"horse_no": str(i), "horse_name": f"Horse {i}", "pos": str(i)}
                               for i in range(1, 5)]} for n in ("1", "2")}
    results["2"].update(racedate=meeting.name[:10], venue=meeting.name[11:], race_no=2)
    rows = results["2"]["results"]
    rows[3]["horse_name"] = "Reserve"
    card = {str(i): {"horse_name": f"Horse {i}"} for i in range(1, 4)}
    card["4"] = {"horse_name": "---" if change == "dash_name" else "Reserve"}
    if change != "no_card":
        (meeting / "Race_2_Logic.json").write_text(json.dumps(
            {"race_analysis": {"race_number": 2}, "horses": card}))
    gone = {"horse_no": "", "pos": "", "horse_name": "Horse 4", "draw": "---", "lbw": "---",
            "running_positions": "---", "finish_time": "---", "win_odds": "---"}
    if change != "no_withdrawal":
        rows.append(gone)
    if change == "other_withdrawn":
        gone["horse_name"] = "Stranger"
    if change == "known_name":
        rows[3]["horse_name"] = "Horse 1"
    if change == "extra_mismatch":
        rows[2]["horse_name"] = "Another"
    if change == "provisional":
        results["2"]["provisional"] = True
    if change == "unknown_pos":
        rows[3]["pos"] = "??"
    if change in ("stranger", "dash_name"):
        rows[3]["horse_name"] = "Nobody" if change == "stranger" else "---"
    if change == "overlap":
        rows.append({**gone, "horse_name": "Reserve"})
    if change == "twice_withdrawn":
        rows.append(dict(gone))
    if change == "no_winner":
        rows[0]["pos"] = "5"
    if change == "unmarked_tie":
        rows[1]["pos"] = "1"
    if change == "wrong_race_no":
        results["2"]["race_no"] = 3
    if change == "fraction_race_no":
        results["2"]["race_no"] = 2.7
    # 官方排位表同計分卡一致（後備馬已上卡）；統一入口按排位表驗，影子帳按封印驗
    recard(meeting, 2, 4, card["4"]["horse_name"])
    stamped(meeting, results)
    out = shadow.run_for_meeting(meeting)
    doc = json.loads(path.read_text())
    assert doc["prediction"] == source["prediction"]
    if change in UNIFIED_ENTRY_REJECTS:
        # 統一入口判成日未齊／衝突：成日唔結算，R1 都唔留（以前逐場驗先會留 R1）
        assert out["status"] == "settle_error" and out["results"] in ("incomplete", "conflict")
        assert doc["settlement"] == {"status": "settle_error", "rows": []}
        assert "failed_races" not in doc and "excluded_races" not in doc
        return
    assert [x["race"] for x in doc["settlement"]["rows"]] == [1, 1, 1]
    if excluded:
        assert out["status"] == "settled"
        assert doc["excluded_races"] == {"2": "reserve_substitution"} and "failed_races" not in doc
        (meeting / "全日賽果.json").unlink()  # 證據唔見咗，唔准繼續當已結算
        saved = path.read_text()
        only = json.loads(saved)
        only.pop("settlement")  # 全日場次都剔出時冇結算欄
        path.write_text(json.dumps(only))
        assert shadow.run_for_meeting(meeting)["status"] == "settle_error"
        path.write_text(saved)
        assert shadow.run_for_meeting(meeting)["status"] == "settle_error"
        assert json.loads(path.read_text())["settlement"]["status"] == "settle_error"
        stamped(meeting, results)
        assert shadow.run_for_meeting(meeting)["status"] == "settled"
    else:
        assert out["status"] == "settle_error"
        assert doc["failed_races"] == ["2"] and "excluded_races" not in doc


def test_rejected_new_prices_identify_each_race(monkeypatch):
    from datetime import datetime
    forecast = {'start_at': '2026-12-16T15:00:00+08:00',
                'horse_numbers': [1, 2], 'pools': {'Q': [], 'QP': [], 'TRIO': []}}
    prediction = {'races': {'1': forecast, '2': forecast}}
    doc = {'prediction': prediction, 'prediction_sha256': shadow._digest(prediction),
           'sealed_at': '2026-12-16T14:30:00+08:00'}
    pool = {'status': 'START_SELL', 'odds': {'1,2': 5}}
    snap = {'captured_at': '2026-12-16T14:50:00+08:00',
            'races': {n: {'QIN': pool} for n in ('1', '2')}}
    monkeypatch.setattr(shadow, '_check_new_price', lambda *a: (_ for _ in ()).throw(ValueError()))
    for _ in range(2):
        shadow.refresh_prices(doc, [snap], datetime.fromisoformat('2026-12-16T14:50:00+08:00'), '2026-12-16')
    assert doc['rejected_new_prices'] == {'1': {'Q': 'invalid_new_price'}, '2': {'Q': 'invalid_new_price'}}

@pytest.mark.parametrize('blended,status', [({1, 2}, 'insufficient_calibration'), ({1}, 'mixed_model_versions')])
def test_blended_card_is_not_sealed_with_engine_calibration(tmp_path, monkeypatch, blended, status):
    import hashlib
    import json
    import model_probability as mp
    meeting = tmp_path / '2099-09-01_ShaTin'
    root = meeting / 'Prediction_Snapshots' / 'snapshot'
    root.mkdir(parents=True)
    base = mp.model_id('hkjc')
    def logic(on):
        traces = {'model_blend_delta': 0.0, 'model_blend_p': .3} if on else {}
        return {'horses': {str(i): {'horse_name': f'Horse {i}', 'python_auto': {
                    'scoring_contract_id': base, 'ability_score_raw': 8 - i, **traces}} for i in range(1, 6)},
                'python_auto_model_blend': {'applied': on}}
    files = {'Race_Start_Times.sealed.json': {'decision_at': '2099-09-01T04:00:00+00:00', 'races': {
                 '1': '2099-09-01T15:00:00+08:00', '2': '2099-09-01T15:30:00+08:00'}},
             **{f'Race_{n}_Logic.json': logic(n in blended) for n in (1, 2)}}
    entries = []
    for name, content in files.items():
        raw = json.dumps(content).encode()
        (root / name).write_bytes(raw)
        entries.append({'name': name, 'sha256': hashlib.sha256(raw).hexdigest()})
    (root / 'manifest.json').write_text(json.dumps({'created_at': '2099-09-01T04:00:00+00:00',
        'immutable_prediction_snapshot': True, 'files': entries}))
    engine = [{'date': f'2099-08-{d:02d}', 'meeting': 'm', 'race': 1, 'model_ids': {base}, 'rows': [
        {'ability': 9. - p, 'pos': p, 'effective_id': base} for p in range(1, 6)]} for d in range(1, 26)]
    monkeypatch.setattr(mp, 'collect', lambda *a, **k: (engine, None))
    assert shadow.run_for_meeting(meeting)['status'] == status
    assert not (meeting / 'HKJC_Exotic_Shadow.json').exists()
    note = json.loads((meeting / shadow.SKIPPED_NAME).read_text())
    assert note['meeting'] == meeting.name and note['status'] == status
    assert note.get('n_days') == (0 if status == 'insufficient_calibration' else None)


def test_unpublished_snapshot_is_never_sealed_after_the_cutover(tmp_path, monkeypatch):
    from datetime import date
    from model_probability import _core
    monkeypatch.setattr(_core().publication, 'RECEIPT_CUTOVER', date(2027, 1, 1))
    with pytest.raises(AssertionError, match='no_published_snapshot'):
        test_blended_card_is_not_sealed_with_engine_calibration(tmp_path, monkeypatch, {1, 2}, 'insufficient_calibration')


@pytest.mark.parametrize('minutes,status,search_minutes', [(1, 'sealed', 0), (60, 'too_late_to_seal', 0), (1, 'too_late_to_seal', 59)])
def test_first_race_starting_during_the_fit_stops_the_seal(tmp_path, monkeypatch, minutes, status, search_minutes):
    """擬合要成分鐘；開始計嗰陣未開跑，計完先開咗跑，就唔可以當賽前封印。"""
    import datetime as real
    import model_probability as mp
    clock = {'now': real.datetime(2099, 9, 1, 6, 0, tzinfo=real.timezone.utc)}      # 首場 = 香港 15:00 = 07:00 UTC

    class Clock(real.datetime):
        @classmethod
        def now(cls, tz=None):
            return clock['now'].astimezone(tz)
    monkeypatch.setattr(real, 'datetime', Clock)
    monkeypatch.setattr(mp, 'params_before', lambda *a: {
        'status': 'ok', 'fit_until': '2099-08-25', 'n_days': 25, 'a': 0., 'alpha': .08, 'gamma': 1., 'beta_win': .08})

    def slow(training, day, params, model):
        clock['now'] += real.timedelta(minutes=minutes)
        return {'model_id': model, 'fit_until': params['fit_until'], 'lambda2': 1., 'lambda3': 1.}
    monkeypatch.setattr(shadow, 'fit_before', slow)
    import hkjc_verified_results as check
    def search(day, venue, **kwargs):
        clock['now'] += real.timedelta(minutes=search_minutes)
        return check.VerifiedResults(check.INCOMPLETE, day, venue, reason=check.NO_RESULTS)
    monkeypatch.setattr(check, 'load_verified_results', search)
    results = []
    run = shadow.run_for_meeting
    monkeypatch.setattr(shadow, 'run_for_meeting', lambda m: results.append(run(m)) or results[-1])
    with pytest.raises(AssertionError):        # 借用佢砌場次；佢預期係「唔夠樣本」，呢度唔係
        test_blended_card_is_not_sealed_with_engine_calibration(tmp_path, monkeypatch, set(), 'insufficient_calibration')
    assert results[0]['status'] == status
    assert bool(list(tmp_path.glob('*/HKJC_Exotic_Shadow.json'))) is (status == 'sealed')


def test_incomplete_sealed_timetable_cannot_omit_an_earlier_race(tmp_path, monkeypatch):
    import hashlib
    import json
    import model_probability as mp
    meeting = tmp_path / '2099-09-01_ShaTin'
    root = meeting / 'Prediction_Snapshots' / 'snapshot'
    root.mkdir(parents=True)
    files = {
        'Race_Start_Times.sealed.json': {'decision_at': '2099-09-01T04:00:00+00:00',
            'races': {'2': '2099-09-01T15:30:00+08:00'}, 'missing': ['1']},
        'Race_2_Logic.json': {'horses': {'1': {'python_auto': {'scoring_contract_id': mp.model_id('hkjc')}}}},
    }
    entries = []
    for name, content in files.items():
        raw = json.dumps(content).encode()
        (root / name).write_bytes(raw)
        entries.append({'name': name, 'sha256': hashlib.sha256(raw).hexdigest()})
    (root / 'manifest.json').write_text(json.dumps({'created_at': '2099-09-01T04:00:00+00:00',
        'immutable_prediction_snapshot': True, 'files': entries}))
    monkeypatch.setattr(mp, 'collect', lambda *a, **k: ([], {}))
    monkeypatch.setattr(mp._core().publication, 'requires_receipt', lambda meeting: False)
    assert shadow.run_for_meeting(meeting)['status'] == 'no_verified_snapshot'


def test_old_skip_reason_does_not_hide_new_missing_snapshot(tmp_path):
    meeting = tmp_path / '2099-09-01_ShaTin'
    meeting.mkdir()
    old = meeting / shadow.SKIPPED_NAME
    old.write_text('{"status": "insufficient_calibration"}')
    assert shadow.run_for_meeting(meeting)['status'] == 'no_verified_snapshot'
    assert not old.exists()


def test_postrace_retry_keeps_calibration_skip_reason(tmp_path, monkeypatch):
    import datetime as real
    test_blended_card_is_not_sealed_with_engine_calibration(tmp_path, monkeypatch, {1, 2}, 'insufficient_calibration')
    meeting = tmp_path / '2099-09-01_ShaTin'
    base = real.datetime
    class Clock(base):
        @classmethod
        def now(cls, tz=None):
            return base(2099, 9, 1, 9, tzinfo=real.timezone.utc).astimezone(tz)
    monkeypatch.setattr(real, 'datetime', Clock)
    assert shadow.run_for_meeting(meeting)['status'] == 'too_late_to_seal'
    assert (meeting / shadow.SKIPPED_NAME).exists()


def test_snapshot_io_error_preserves_skip_reason(tmp_path, monkeypatch):
    import json
    meeting = tmp_path / '2099-09-01_ShaTin'
    snapshot = meeting / 'Prediction_Snapshots' / 'snapshot'
    snapshot.mkdir(parents=True)
    (meeting / shadow.SKIPPED_NAME).write_text('{"status":"insufficient_calibration"}')
    (snapshot / 'manifest.json').write_text(json.dumps({'created_at': '2099-09-01T04:00:00+00:00', 'immutable_prediction_snapshot': True, 'files': []}))
    original = Path.read_bytes
    def read(path):
        if path.name == 'Race_Start_Times.sealed.json':
            raise OSError('temporary I/O failure')
        return original(path)
    monkeypatch.setattr(Path, 'read_bytes', read)
    with pytest.raises(OSError):
        shadow.run_for_meeting(meeting)
    assert (meeting / shadow.SKIPPED_NAME).exists()


def test_fit_rejects_retired_model_even_if_caller_supplies_it():
    params = {'status': 'ok', 'model_id': 'retired-id', 'fit_until': '2026-12-15'}
    with pytest.raises(ValueError, match='model version'):
        shadow.fit_before([], '2026-12-16', params, 'retired-id')


def test_first_post_read_error_is_not_missing(tmp_path, monkeypatch):
    import model_probability as mp
    meeting = tmp_path / '2026-12-23_ST'
    meeting.mkdir()
    card = meeting / 'Race_1_排位表.md'
    card.write_text('時間：15:00')
    core = mp._core()
    assert core.first_post_time(meeting) is not None
    original = Path.read_text
    def broken(path, *args, **kwargs):
        if path == card:
            raise OSError('EIO')
        return original(path, *args, **kwargs)
    monkeypatch.setattr(Path, 'read_text', broken)
    with pytest.raises(OSError):
        core.first_post_time(meeting)


def test_mixed_retired_model_fails_closed(tmp_path, monkeypatch):
    blended = {1}
    import hashlib
    import json
    import model_probability as mp
    meeting = tmp_path / '2099-09-01_ShaTin'
    root = meeting / 'Prediction_Snapshots' / 'snapshot'
    root.mkdir(parents=True)
    base = mp.model_id('hkjc')
    def logic(on):
        traces = {'model_blend_delta': 0.0, 'model_blend_p': .3} if on else {}
        return {'horses': {str(i): {'horse_name': f'Horse {i}', 'python_auto': {
                    'scoring_contract_id': base, 'ability_score_raw': 8 - i, **traces}} for i in range(1, 6)},
                'python_auto_model_blend': {'applied': on}}
    files = {'Race_Start_Times.sealed.json': {'decision_at': '2099-09-01T04:00:00+00:00', 'races': {
                 '1': '2099-09-01T15:00:00+08:00', '2': '2099-09-01T15:30:00+08:00'}},
             **{f'Race_{n}_Logic.json': logic(n in blended) for n in (1, 2)}}
    entries = []
    for name, content in files.items():
        raw = json.dumps(content).encode()
        (root / name).write_bytes(raw)
        entries.append({'name': name, 'sha256': hashlib.sha256(raw).hexdigest()})
    (root / 'manifest.json').write_text(json.dumps({'created_at': '2099-09-01T04:00:00+00:00',
        'immutable_prediction_snapshot': True, 'files': entries}))
    engine = [{'date': f'2099-08-{d:02d}', 'meeting': 'm', 'race': 1, 'model_ids': {base}, 'rows': [
        {'ability': 9. - p, 'pos': p, 'effective_id': base} for p in range(1, 6)]} for d in range(1, 26)]
    monkeypatch.setattr(mp, 'collect', lambda *a, **k: (engine, None))
    calls = iter([base, 'retired-id'])
    monkeypatch.setattr(mp, 'effective_model_id', lambda logic: next(calls))
    with pytest.raises(ValueError, match='unknown model version'):
        shadow.run_for_meeting(meeting)
    assert not (meeting / 'HKJC_Exotic_Shadow.json').exists()
    assert not (meeting / shadow.SKIPPED_NAME).exists()


def test_exotic_settles_with_results_database_fallback(tmp_path, monkeypatch):
    meeting = tmp_path / '2026-12-16_ShaTin'
    meeting.mkdir()
    path = meeting / 'HKJC_Exotic_Shadow.json'
    make_seal(path, {'Q': [{'combination': [1, 4], 'model_probability': .1}], 'QP': [], 'TRIO': []})
    # 本地只有排位表；賽果喺資料庫（統一入口預設位置：賽日資料夾隔籬嘅 HKJC_Race_Results_Database／馬季）
    local = official_meeting(meeting, {1: [{'horse_no': str(i), 'horse_name': f'Horse {i}', 'pos': str(i)} for i in (1, 2, 3, 4)]})
    result = tmp_path / 'HKJC_Race_Results_Database' / 'hkjc results 2026 27' / '2026-12-16' / 'full_day_results.json'
    result.parent.mkdir(parents=True)
    local.rename(result)
    assert shadow.run_for_meeting(meeting)['status'] == 'settled'
    assert shadow.run_for_meeting(meeting)['status'] == 'settled'
