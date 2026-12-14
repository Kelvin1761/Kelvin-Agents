"""Only review drafts: no live data, scheduler, judgement or model access."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import generate_learning_field_catalogue as catalog
import learning_specificity as S


def test_catalogue_is_reproducible():
    assert catalog.OUTPUT.read_text(encoding='utf-8') == catalog.render()
    for domain in ('au', 'hkjc', 'nba', 'tennis'):
        for entry in S.catalogue(domain)['fields'] + S.catalogue(domain)['conditions']:
            assert (catalog.ROOT / entry['source']).is_file()
            assert entry['coverage'] is None and isinstance(entry['pit_safe'], bool)


def proposal(domain, field, condition, value):
    return {'domain': domain, 'field': field, 'condition': condition,
            'comparator': {'op': 'eq', 'value': value}, 'direction': 'model_under',
            'mechanism': '可測試機制', 'pit_safe': True}


def test_requested_examples_and_unverified_inputs():
    # The repository's 30-day trainer field is a historical place rate,
    # not a confirmed pre-race 30-day win rate; do not invent the latter.
    trainer = proposal('hkjc', 'trainer_30d_rate', {'trainer_trials_21d': 1,
                       'venue': '跑馬地', 'distance': 1200, '_draw_group': 'inner'}, 0.2)
    assert S.validate(trainer, 'hkjc') == '欄位賽前可用性未核實'
    rail = proposal('hkjc', 'classify', {'venue': '跑馬地', 'rail': 'C+3',
                    'distance': 1650, '_draw_group': 'outer'}, '放頭')
    assert S.validate(rail, 'hkjc') is None
    au = proposal('au', 'trip_change_from_runs', {'stage': 'third_up'}, '縮程')
    assert S.validate(au, 'au') is None
    nba = proposal('nba', 'minutes', {'home_away': 'away', 'b2b': True, 'pace': 'fast'}, '球員賽前歷史基準')
    nba['direction'] = 'decrease'
    assert S.validate(nba, 'nba') == '條件欄位唔喺目錄或賽前可用性未核實'


def test_bad_proposals_are_rejected():
    good = proposal('nba', 'minutes', {'b2b': True}, 20)
    assert S.validate(good, 'nba') is None
    for change in ({'field': 'made_up'}, {'condition': {}}, {'direction': '待驗證'},
                   {'pit_safe': False}, {'condition': {'b2b': '高'}}, {'comparator': {}}):
        assert S.validate(dict(good, **change), 'nba')


@pytest.mark.parametrize('domain', ['au', 'hkjc', 'nba', 'tennis'])
def test_generated_drafts_are_specific_and_unpowered(domain):
    rows = S.generate(domain)
    assert rows and len(rows) <= 50
    assert len({json.dumps(row, sort_keys=True) for row in rows}) == len(rows)
    assert all(S.validate(row, domain) is None for row in rows)
    if domain in ('nba', 'tennis'):
        assert all(row['needed_n'] == {'3': 4356, '5': 1565} for row in rows)
    else:
        assert all(row['needed_n'] is None and '未執行' in row['power_note'] for row in rows)
    assert all(row['ruler'] for row in rows)
    assert S.generate(domain, limit=0) == []
