import sys
import json
from datetime import date, timedelta
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'shared_wong_choi'))
import hkjc_benter_place as place


def test_market_and_warmup():
    runners = [str(i) for i in range(1, 8)]
    pool = {'runners': {n: {'place': 3.0} for n in runners}}
    pi = place.market_probs(pool, runners)
    assert sum(pi.values()) == pytest.approx(3)
    assert place.combine({n: 0.3 for n in runners}, pi, 0, 1, 3) == pi
    assert sum(place.combine({n: 0.3 for n in runners}, pi, .5, .8, 3).values()) == pytest.approx(3)
    pool['runners']['1']['place'] = 999
    with pytest.raises(ValueError):
        place.market_probs(pool, runners)


def test_minimum_place_dividend_is_a_real_price():
    # 12-23 跑馬地第 9 場真實 T-10 位置賠率（5 號 1.0）；v1 因此成場冇封存。
    prices = [4.0, 3.4, 16.0, 3.3, 1.0, 3.6, 3.8, 9.0, 5.0, 13.0, 5.6, 1.9]
    runners = [str(i) for i in range(1, 13)]
    pool = {'runners': {n: {'place': p} for n, p in zip(runners, prices)}}
    pi = place.market_probs(pool, runners)
    total = sum(1 / p for p in prices)
    assert sum(pi.values()) == pytest.approx(3)
    assert pi == pytest.approx({n: 3 / p / total for n, p in zip(runners, prices)})
    for bad in (0.99, 0, True, None, float('nan'), '1.0'):
        pool['runners']['5']['place'] = bad
        with pytest.raises(ValueError, match='missing_or_invalid_pla_price'):
            place.market_probs(pool, runners)


def test_days_before_v2_never_sealed_fitted_or_judged(tmp_path, monkeypatch):
    # 賽後重試舊場次會以 v2 補封，混入擬合同判決（覆核 12-24 搵到）。
    import hkjc_benter_place_forward as forward
    meeting = tmp_path / '2026-12-23_HappyValley'
    meeting.mkdir()
    monkeypatch.setattr(place, 'compute_stage2', lambda *a, **k: pytest.fail('舊場次唔可以補封'))
    start = datetime.fromisoformat('2026-12-23T22:50:00+08:00')
    place.run_for_meeting(meeting, '2026-12-23', 'HappyValley', tmp_path / 'HKJC_Benter_Stage2.jsonl',
                          {'9': (start, start, meeting / 'x', meeting / 'y')}, None, tmp_path)
    old = [{'kind': 'place_seal', 'arm': 'hkjc_pla_t10', 'date': day, 'venue': 'HappyValley', 'race': 9,
            'protocol': place.PROTOCOL, 'code_version': version, 'model_version': 'v1', 'k': 3, 'runners': []}
           for day, version in (('2026-12-20', 'hkjc-place-code-v1'), ('2026-12-23', place.CODE_VERSION))]
    (tmp_path / 'HKJC_Benter_Stage2.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in old))
    seen = []
    monkeypatch.setattr(place, 'coefficients', lambda history, days, target: seen.extend(days))
    monkeypatch.setattr(place, 'verify_settlement', lambda *a: {'1'})
    place.fit_records(old + [dict(r, kind='place_result', placed=[]) for r in old], '2026-12-30', 'v1', tmp_path)
    assert not seen
    result = forward.evaluate(tmp_path)
    assert result['count'] == 0 and 'error' not in result


def test_latest_snapshot_requires_both_pools():
    start = datetime.fromisoformat('2026-12-17T14:00:00+08:00')
    pool = {'pre_race': True, 'win_status': 'START_SELL', 'place_status': 'CLOSED'}
    history = {'snapshots': [{'captured_at': '2026-12-17T13:50:00+08:00', 'races': {'1': pool}}]}
    assert place.select_quote(history, 1, start) is None
    pool['place_status'] = 'START_SELL'
    assert place.select_quote(history, 1, start) is not None


def test_full_field_and_places():
    runners = {str(i): f'Horse {i}' for i in range(1, 5)}
    rows = [{'number': n, 'name': name, 'status': 'finished', 'placing': int(n)} for n, name in runners.items()]
    assert place.match_result(runners, rows, 2) == ['1', '2']
    rows[3]['name'] = 'Another horse'
    with pytest.raises(ValueError):
        place.match_result(runners, rows, 2)


def test_official_dead_heat_crosses_top_three(tmp_path):
    meeting = tmp_path / '2026-12-16_HappyValley'
    meeting.mkdir()
    names = {str(i): f'Horse {i}' for i in range(1, 8)}
    positions = ['1', '2', '3 平頭馬', '3 平頭馬', '5', '6', '7']
    rows = [{'horse_no': n, 'horse_name': name, 'pos': pos}
            for (n, name), pos in zip(names.items(), positions)]
    (meeting / '全日賽果.json').write_text(json.dumps({'1': {'racedate': '2026-12-16', 'venue': 'HappyValley', 'race_no': 1, 'results': rows}}, ensure_ascii=False))
    seal = {'date': '2026-12-16', 'venue': 'HappyValley', 'race': 1, 'k': 3,
            'arm': 'hkjc_pla_t10', 'runners': [{'no': n, 'name': name} for n, name in names.items()]}
    result = {'arm': 'hkjc_pla_t10', 'placed': [{'no': n, 'name': names[n]} for n in ('1', '2', '3', '4')]}
    assert place.verify_settlement(tmp_path, seal, result) == {'1', '2', '3', '4'}
    result['placed'].pop()
    with pytest.raises(ValueError, match='official placed set mismatch'):
        place.verify_settlement(tmp_path, seal, result)


def test_sixty_forged_days_excluded_from_fit_and_forward(tmp_path, monkeypatch):
    import hkjc_benter_place_forward as forward
    monkeypatch.setattr(place, 'PLACE_V2_SWITCH_DAY', '2026-01-01')
    names = {str(i): f'Horse {i}' for i in range(1, 5)}
    records = []
    for offset in range(60):
        day = (date(2026, 1, 1) + timedelta(days=offset)).isoformat()
        meeting = tmp_path / f'{day}_HV'
        meeting.mkdir()
        official = [{'horse_no': n, 'horse_name': name, 'pos': n} for n, name in names.items()]
        (meeting / '全日賽果.json').write_text(json.dumps({'1': {'racedate': day, 'venue': 'HV', 'race_no': 1, 'results': official}}))
        seal = {'kind': 'place_seal', 'arm': 'wrong', 'date': day, 'venue': 'HV', 'race': 1,
                'protocol': place.PROTOCOL, 'code_version': place.CODE_VERSION, 'model_version': 'v1', 'k': 2,
                'runners': [{'no': n, 'name': name, 'f': .5, 'pi': .5} for n, name in names.items()]}
        result = {'kind': 'place_result', 'arm': 'wrong', 'date': day, 'venue': 'HV', 'race': 1,
                  'placed': [{'no': n, 'name': names[n]} for n in ('3', '4')]}
        records.extend([seal, result])
    (tmp_path / 'HKJC_Benter_Stage2.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in records))
    assert 'verdict' not in forward.evaluate(tmp_path, since='2026-01-01')
    seen = []
    monkeypatch.setattr(place, 'coefficients', lambda history, days, target: seen.extend(history))
    place.fit_records(records, '2026-04-01', 'v1', tmp_path)
    assert not seen
    for record in records:
        record['arm'] = 'hkjc_pla_t10'
    place.fit_records(records, '2026-04-01', 'v1', tmp_path)
    assert not seen
    (tmp_path / 'HKJC_Benter_Stage2.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in records))
    outcome = forward.evaluate(tmp_path, since='2026-01-01')
    assert outcome['count'] == 0 and outcome['error'] == 'settle_error' and 'verdict' not in outcome


def test_registered_one_sided_bound_differs_from_live_quantile():
    """第九輪 3-forward 第 2 項：只證明兩個分位會反轉判決；改判決 code 要 Kelvin 批。"""
    import importlib.util
    path = Path(__file__).resolve().parents[5] / 'docs/experiments/patches/hkjc_benter_place_ci/recompute.py'
    spec = importlib.util.spec_from_file_location('hkjc_place_ci', path)
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    live, registered = tool.bounds(tool.synthetic())
    assert live == pytest.approx(-0.00002667, abs=1e-8) and registered == pytest.approx(0.00002, abs=1e-8)
