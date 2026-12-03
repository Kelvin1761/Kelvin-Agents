"""Frozen EXP-20261201-21 boundaries and strict as-of invariance."""
import sys
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import pit_backtest as pit
from hkjc_racing_engine import live_priors, engine_core
from hkjc_racing_engine._leaves import LeafScores
from hkjc_racing_engine.features.jockey import JockeyScorer


def rows(n, jockey='A', start='2018-01-01'):
    return pd.DataFrame([dict(Date=start, SeasonTag=pit._season_tag(start), Jockey=jockey,
                              Trainer='T', Horse='H', Distance=1200,
                              Win=int(i == 0), Place=int(i == 0)) for i in range(n)])


def test_d_29_30_and_two_season_cutoff():
    sub = pd.concat([rows(29), rows(30, 'B'), rows(30, 'C')])
    result = pit._jockey_decay_ratings(sub, '2020-09-01', {'C': {'starts': 30}})
    assert result['A'] == 60
    assert result['B'] != 60
    assert 'C' not in result


@pytest.mark.parametrize('arm', ['A', 'B', 'D'])
def test_appending_same_day_and_future_results_changes_no_priors(monkeypatch, arm):
    monkeypatch.setenv('WC_HKJC_JC_ARM', arm)
    monkeypatch.setattr(live_priors, '_JT_RATINGS', None)
    monkeypatch.setattr(engine_core, '_TRAINER_SIGNAL_PRIORS', None)
    old = pd.concat([rows(31), rows(3, 'B')], ignore_index=True)
    future = pd.concat([rows(40, 'A', '2020-09-01'), rows(40, 'B', '2021-01-01')])
    pit.inject_as_of(old, '2020-09-01')
    before = vars(live_priors._JT_RATINGS).copy()
    pit.inject_as_of(pd.concat([old, future]), '2020-09-01')
    assert before == vars(live_priors._JT_RATINGS)


def test_a_boundary_missing_and_b_reunion(monkeypatch):
    s = LeafScores()
    s.horse_data = {'jockey': 'New', 'horse_name': 'H'}
    s.race_context = {'race_date': '2020-09-01'}
    monkeypatch.setattr(s, '_clean', lambda value: str(value or '').strip(), raising=False)
    monkeypatch.setattr(s, '_recent_jockey_history_rows', lambda: [{'jockey': 'Old'}], raising=False)
    ratings = SimpleNamespace(jockey={'New': {'score': 57}, 'Old': {'score': 60}}, jc_pairs={})
    monkeypatch.setattr(live_priors, 'get_jt_ratings', lambda **kw: ratings)
    monkeypatch.setenv('WC_HKJC_JC_ARM', 'A')
    assert s._experimental_jockey_change(-1.5) == 0
    ratings.jockey['New']['score'] = 56.99
    assert s._experimental_jockey_change(-1.5) == -1.5
    ratings.jockey.pop('Old')
    assert s._experimental_jockey_change(-1.5) == -1.5
    monkeypatch.setenv('WC_HKJC_JC_ARM', 'B')
    ratings.jc_pairs[('H', 'New')] = {'starts': 1, 'places': 1}
    assert s._experimental_jockey_change(-1.5) == -1.5
    ratings.jc_pairs[('H', 'New')]['starts'] = 2
    assert s._experimental_jockey_change(-1.5) == 0
    ratings.jc_pairs[('H', 'New')]['places'] = 0
    assert s._experimental_jockey_change(-1.5) == -1.5


def test_d_unknown_ignores_horse_overseas_and_unique_alias(monkeypatch):
    monkeypatch.setenv('WC_HKJC_JC_ARM', 'D')
    ratings = SimpleNamespace(jockey={}, jc_d={'Long Name': 65.0})
    monkeypatch.setattr(live_priors, 'get_jt_ratings', lambda **kw: ratings)
    horse = {'jockey': 'Unknown', '_data': {'pdf_overseas_races': [{'class_level': 'G1'}]}}
    assert JockeyScorer(horse, {'race_date': '2020-09-01'}).compute()[0] == 60
    horse['jockey'] = 'Long'
    assert JockeyScorer(horse, {'race_date': '2020-09-01'}).compute()[0] == 65


def test_b_archived_name_brand_and_ambiguous_identity():
    frame = pd.concat([rows(2), rows(2, 'B'), rows(1, 'C')], ignore_index=True)
    frame.loc[0:1, 'Horse'] = '馬甲 (A001)'
    frame.loc[2:3, 'Horse'] = '馬乙 (A002)'
    frame.loc[4, 'Horse'] = '馬乙 (A003)'
    pairs = pit._jockey_horse_pairs(frame)
    assert pairs[('馬甲', 'A')]['starts'] == 2
    assert pairs[('馬甲', 'A')]['places'] == 1
    assert ('馬乙', 'B') not in pairs
