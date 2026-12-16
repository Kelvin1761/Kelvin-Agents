import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from hkjc_racing_engine.last200 import deltas, latest_feature, race_features, shadow_features, valid_sub200


def test_shadow_uses_last_hk_start_and_never_backfills_older_split():
    horses = {
        "1": {"horse_code": "A001", "_data": {"hk_history": [{"date": "2026-12-10"}, {"date": "2026-12-16"}]}},
        "2": {"horse_code": "A002", "_data": {"hk_history": [{"date": "2026-12-12"}]}},
        "3": {"horse_code": "A003", "_data": {"hk_history": [{"date": "2026-12-10"}]}},
    }
    table = {"horses": {
        "A001": [{"date": "2026-12-10", "c": 0.4}, {"date": "2026-12-16", "c": 1}],
        "A002": [{"date": "2026-12-10", "c": 0.8}],
        "A003": [{"date": "2026-12-10", "c": -0.4}],
    }}
    result = shadow_features(horses, "2026-12-16", table)
    assert result["1"]["last200"]["date"] == "2026-12-10"
    assert result["2"] == {"last200": None, "l200c_delta": 0.0}
    assert result["1"]["l200c_delta"] == -result["3"]["l200c_delta"]


def test_validation_and_minimum_field():
    assert valid_sub200({'time': 24, 'sub200': [12, 12.02]}) == (12, 12.02)
    assert valid_sub200({'time': 24, 'sub200': [12, 12.03]}) is None
    horses = [{'code': str(i), 'sections': [{'time': 24, 'sub200': [12, 12]}]} for i in range(6)]
    assert all(v['c'] is None for v in race_features(horses[:5]).values())
    assert all(v['c'] == 0 for v in race_features(horses).values())


def test_as_of_and_latest_missing():
    records = [{'date': '2026-12-01', 'c': .2}, {'date': '2026-12-10', 'c': None}]
    assert latest_feature(records, '2026-12-10', '2026-12-10') is None
    assert latest_feature(records, '2026-12-16', '2026-12-10')['c'] is None
    assert latest_feature(records, '2026-12-16', '2026-12-12') is None


def test_missing_neutral_and_cap():
    result = deltas({'a': 1, 'b': -1, 'missing': None})
    assert result == {'a': 2, 'b': -2, 'missing': 0}


def test_missing_final_section_neutral():
    valid = {'time': 24, 'sub200': [12, 12]}
    horses = [{'code': str(i), 'sections': [valid, valid, valid]} for i in range(6)]
    horses[0]['sections'] = [valid, valid]
    result = race_features(horses, 1200)
    assert result['0']['sub200'] is None
    assert result['0']['c'] is None
    horses[0]['sections'] = [valid, valid, {}]
    assert race_features(horses, 1200)['0']['sub200'] is None
