"""Synthetic checks of pinned gap replay and its anonymous daily counters."""
from copy import deepcopy
from datetime import date, timedelta
from pathlib import Path
import re
import sys

import pytest

REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO / '.agents/skills/shared_racing/scripts'))
import agreement_blocks as blocks
import gap_replay as replay


def small_counts(monkeypatch):
    # 47 strata, two days, identical daily population across all contrasts.
    cells = [[[i, 1, 1, 1, 1, 0, 0] for i in range(47)],
             [[i, 1, 0, 0, 1, 1, 0] for i in range(47)]]
    data = {key: deepcopy(cells) for key in ('10', '4', '15')}
    monkeypatch.setattr(blocks, 'DAYS', 2)
    monkeypatch.setattr(blocks, 'GAP_TOTALS', {k:(94,47,47,94,47,0) for k in data})
    monkeypatch.setattr(blocks, 'GAP_SHA256', blocks.fingerprint(data))
    return data


def test_checked_accepts_synthetic_counts(monkeypatch):
    data = small_counts(monkeypatch)
    assert blocks.checked(data, gaps=True) is data


@pytest.mark.parametrize('kind', ['day_swap', 'cell_swap', 'missing_race', 'wrong_group', 'wrong_roster'])
def test_checked_rejects_mutations(monkeypatch, kind):
    data = small_counts(monkeypatch)
    if kind == 'day_swap':
        for value in data.values(): value[0], value[1] = value[1], value[0]
    elif kind == 'cell_swap':
        data['10'][0][0][0], data['10'][0][1][0] = data['10'][0][1][0], data['10'][0][0][0]
    elif kind == 'missing_race': data['10'][0][0][4] -= 1
    elif kind == 'wrong_group':
        for day in data['10']:
            for row in day:
                row[1], row[4] = row[4], row[1]
                row[2], row[5] = row[5], row[2]
                row[3], row[6] = row[6], row[3]
    elif kind == 'wrong_roster': data['10'][0][0][0] = 99
    with pytest.raises(ValueError): blocks.checked(data, gaps=True)


def setup_replay(monkeypatch, *, count=2422, bad_day=False, bad_level=False, bad_roster=False):
    days = [(date(2026, 1, 1) + timedelta(days=i)).isoformat() for i in range(86)]
    monkeypatch.setattr(replay, 'DAY_ROSTER', replay.day_fingerprint(days))
    monkeypatch.setattr(replay, 'metrics', lambda model, *unused: model)
    def fake(source, audit, root, observe_level):
        for i in range(count):
            day = days[i % 86]
            if bad_day and i % 86 == 0: day = 'invalid-day'
            if bad_roster and i % 86 == 0: day = '2027-01-01'
            row = {'n': 4, 'leader_top2': int(i < 1127), 'leader_win': int(i < 664),
                   'market_prob_model_leader': .2, 'model_leader_prob': .3}
            observe_level(day, 'wrong' if bad_level and i == 0 else ('S' if i % 2 else 'C'), row, None, None, None)
        return {'price_index_sha256': replay.PRICE_INDEX, 'days':86, 'input_races':4213, 'paired_races':2422}
    monkeypatch.setattr(replay, 'paired_replay', fake)


def contains_date(value):
    if isinstance(value, dict):
        return any(contains_date(k) or contains_date(v) for k, v in value.items())
    if isinstance(value, (tuple, list)):
        return any(contains_date(v) for v in value)
    return isinstance(value, str) and bool(re.search(r'\b\d{4}-\d{2}-\d{2}\b', value))


def test_collect_valid_and_no_dates(monkeypatch):
    setup_replay(monkeypatch)
    result = replay.collect(None, None, None)
    assert result['research_only'] and result['promotion_allowed'] is False
    assert sum(b['n'] for b in result['bands'].values()) == 2422
    assert all(len(c['days']) == 86 for c in result['contrasts'].values())
    assert not contains_date(result)


@pytest.mark.parametrize('kwargs', [{'count':2421}, {'bad_day':True}, {'bad_level':True}, {'bad_roster':True}])
def test_collect_rejects_missing_day_level_and_roster(monkeypatch, kwargs):
    setup_replay(monkeypatch, **kwargs)
    with pytest.raises(ValueError): replay.collect(None, None, None)
