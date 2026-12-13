from test_facts_display_batch_b2_b4_b8 import _entry, facts


def test_engine_counts_each_race_once():
    result = facts.classify_engine_type([_entry(1200, 1, settled=p) for p in (1, 1, 4, 4)])
    assert result['type'] == 'A'
    assert any('前領 2/4' in item for item in result['evidence'])
