"""Synthetic reproductions of 7–9 December investigator findings."""
from datetime import datetime
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[5]
sys.path[:0] = [str(ROOT / '.agents/scripts'), str(ROOT / '.agents/skills/au_racing')]
import inject_fact_anchors as facts
import sb_horse_index as idx


@pytest.mark.parametrize(('name', 'runs', 'expected'), [
    ('Viperstrike', [
        {'date': '2026-07-16', 'venue': 'Barrier Trial Donald', 'finish': 1},
        {'date': '2026-07-20', 'venue': 'Donald', 'race_no': '2', 'finish': 5},
    ], '出 1 次: 0 勝'),
    ('Pac Fair', [
        {'date': '2026-10-09', 'venue': 'First Start Launceston', 'race_no': '3', 'finish': 1, 'is_trial': False, 'partial': True},
        {'date': '2026-10-09', 'venue': 'Launceston', 'race_no': '3', 'finish': 1, 'is_trial': False},
    ], '出 1 次: 1 勝'),
    ('Desert Edge', [
        {'date': '2026-11-16', 'venue': 'Barrier Trial Lark Hill', 'finish': 1},
        {'date': '2026-11-17', 'venue': 'Lark Hill', 'finish': -4},
    ], '未有出賽'),
])
def test_investigator_examples(monkeypatch, name, runs, expected):
    slug = name.lower().replace(' ', '-')
    monkeypatch.setattr(facts, '_sb_index_lookup', lambda *args: idx.lookup([name], index={slug: {'runs': runs}}))
    monkeypatch.setattr(facts, '_AS_OF', '2026-12-10')
    result = facts.compute_form_lines_via_api([{
        'is_trial': False, 'result_line': f'1-{name} (57kg)', 'finish_pos': 2,
        'date_dt': datetime(2026, 1, 1),
    }])
    assert expected in result['table_lines'][0]
    assert all(r['finish'] > 0 and 'trial' not in r['venue'].lower()
               for r in result['evidence']['rows'][0]['followups'])


def test_empty_opponent_positions_do_not_borrow_next_name(monkeypatch):
    looked_up = []
    monkeypatch.setattr(facts, '_sb_index_lookup', lambda names, as_of: looked_up.extend(names) or {})
    monkeypatch.setattr(facts, '_AS_OF', '2026-12-10')
    facts.compute_form_lines_via_api([{
        'is_trial': False, 'result_line': '1-, 2-, 3-Money Bags (57.0kg)',
        'finish_pos': 4, 'date_dt': datetime(2026, 1, 1),
    }])
    assert looked_up == ['Money Bags']
