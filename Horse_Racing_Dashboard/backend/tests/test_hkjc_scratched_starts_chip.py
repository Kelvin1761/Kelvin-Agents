import json
from types import SimpleNamespace

from services.parser_hkjc import _attach_scratched_starts


def test_chip_requires_matching_horse_and_changed_count(tmp_path):
    horses = [SimpleNamespace(horse_number=n, horse_name=name, analysis_summary=None)
              for n, name in [(1, '甲'), (2, '乙'), (3, '丙')]]
    payload = {'meeting': tmp_path.name, 'races': {'1': [
        {'horse_no': 1, 'horse_name': '甲', 'new_starts': 4, 'legacy_starts': 5},
        {'horse_no': 2, 'horse_name': '乙', 'new_starts': 4, 'legacy_starts': 4},
        {'horse_no': 3, 'horse_name': '另一匹', 'new_starts': 2, 'legacy_starts': 3},
    ]}}
    (tmp_path / 'HKJC_Scratched_Starts_Shadow.json').write_text(json.dumps(payload), encoding='utf-8')
    _attach_scratched_starts(horses, tmp_path, 1)
    chip = horses[0].analysis_summary['tags']['note'][0]
    assert 'forward' in chip['label'] and '新出賽數 4；舊出賽數 5' in chip['why']
    assert horses[1].analysis_summary is None and horses[2].analysis_summary is None


def test_mismatch_suppresses_entire_race(tmp_path):
    horse = SimpleNamespace(horse_number=1, horse_name='甲', analysis_summary=None)
    payload = {'meeting': tmp_path.name, 'control_mismatch': [{'race': '1'}], 'races': {'1': [
        {'horse_no': 1, 'horse_name': '甲', 'new_starts': 1, 'legacy_starts': 2}]}}
    (tmp_path / 'HKJC_Scratched_Starts_Shadow.json').write_text(json.dumps(payload))
    _attach_scratched_starts([horse], tmp_path, 1)
    assert horse.analysis_summary is None
