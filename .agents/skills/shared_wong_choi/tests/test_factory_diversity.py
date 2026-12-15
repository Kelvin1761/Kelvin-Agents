from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import hypothesis_factory as factory


def test_covered_templates_balanced_and_source(tmp_path, monkeypatch):
    rows = [{'speed_score': 10 + i, 'venue': '沙田', 'distance': 1200,
             '_draw_group': 'inner'} for i in range(4)]
    tmp_path = tmp_path / 'covered'
    fitted = [{'date': '2024-01-01', 'rows': rows}]
    monkeypatch.setattr(factory.specificity, 'load_dev_misses', lambda *a, **k: [])
    result = factory.build_queue(tmp_path, 'hkjc', {'items': []},
                                 as_of=datetime.now(timezone.utc), fitted=fitted, limit=60)
    created = result['created']
    counts = Counter(tuple(sorted(r['condition'])) for r in created)
    assert len(counts) >= 6 and max(counts.values()) / len(created) <= .3
    assert all(r['source']['kind'] == 'template' and r['field'] == 'speed_score' for r in created)
    assert all(set(r['condition']) <= {'venue', 'distance', '_draw_group'} for r in created)


def test_missing_pack_and_missing_source_are_rejected(tmp_path, monkeypatch):
    monkeypatch.setattr(factory.specificity, 'load_dev_misses', lambda *a, **k: [])
    candidate = {'domain': 'hkjc', 'field': 'speed_score', 'condition': {'venue': '沙田'},
                 'comparator': {'op': 'gt', 'value': '同場賽前中位數'},
                 'direction': 'model_under', 'mechanism': 'test', 'pit_safe': True}
    now = datetime.now(timezone.utc)
    result = factory.build_queue(tmp_path, 'hkjc', {'items': []}, as_of=now, external_candidates=[candidate])
    assert result['created'] and all(r['data_status'] == 'needs_data' for r in result['created'])
    fitted = [{'date': '2024-01-01', 'rows': [{'speed_score': 5, 'venue': '沙田'}]}]
    result = factory.build_queue(tmp_path, 'hkjc', {'items': []}, as_of=now, fitted=fitted, external_candidates=[candidate])
    assert not result['created'] and any('欠來源' in r['reason'] for r in result['rejected'])
