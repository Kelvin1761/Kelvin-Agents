"""Synthetic cohort guard tests; no data roots or external inputs."""
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path
import sys

import pytest

REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO / '.agents/skills/shared_racing/scripts'))
import agreement_blocks as blocks
import agreement_replay as replay


def synthetic_counts():
    result = {}
    for key, size in blocks.SIZES.items():
        days = [defaultdict(lambda: [0]*6) for _ in range(blocks.DAYS)]
        for i in range(2422):
            agreed = i < 1250
            j = i if agreed else i - 1250
            top = j < (751 if agreed else 376)
            win = j < (350 if agreed else 314)
            cell = days[i % blocks.DAYS][i % size]
            offset = 0 if agreed else 3
            cell[offset] += 1
            cell[offset + 1] += int(top)
            cell[offset + 2] += int(win)
        result[key] = [[[idx, *vals] for idx, vals in sorted(day.items())] for day in days]
    return result


@pytest.fixture(autouse=True)
def synthetic_manifest(monkeypatch):
    dates = [(date(2026, 1, 1) + timedelta(days=i)).isoformat() for i in range(86)]
    monkeypatch.setattr(replay, 'DAY_ROSTER', replay.day_fingerprint(dates))
    monkeypatch.setattr(blocks, 'COUNTS_SHA256', blocks.fingerprint(synthetic_counts()))


def test_blocks_accept_matching_cohort():
    counts = synthetic_counts()
    assert blocks.checked(counts) is counts


@pytest.mark.parametrize('mutation', ['missing_method', 'missing_day', 'empty_day', 'bool_count',
    'negative', 'duplicate_cell', 'bad_index', 'win_exceeds_top', 'top_exceeds_n', 'too_many',
    'missing_stratum', 'unequal_daily', 'changed_cohort'])
def test_blocks_reject_corrupt_counts(mutation):
    c = synthetic_counts()
    if mutation == 'missing_method': del c['C']
    elif mutation == 'missing_day': c['A'].pop()
    elif mutation == 'empty_day': c['A'][0] = []
    elif mutation == 'bool_count': c['A'][0][0][1] = True
    elif mutation == 'negative': c['A'][0][0][1] = -1
    elif mutation == 'duplicate_cell': c['A'][0].append(c['A'][0][0].copy())
    elif mutation == 'bad_index': c['A'][0][0][0] = blocks.SIZES['A']
    elif mutation == 'win_exceeds_top': c['A'][0][0][3] = c['A'][0][0][2] + 1
    elif mutation == 'top_exceeds_n': c['A'][0][0][2] = c['A'][0][0][1] + 1
    elif mutation == 'too_many': c['A'][0][0][1] = 201
    elif mutation == 'missing_stratum':
        for day in c['C']:
            for cell in day:
                if cell[0] == 286: cell[0] = 285
    elif mutation == 'unequal_daily': c['A'][0][0][1] += 1
    else:
        for k in c:
            c[k][0][0][1] += 1
    with pytest.raises(ValueError): blocks.checked(c)


def fake_replay(monkeypatch, *, changes=None, bad_date=False):
    def fake(source, audit, root, observe):
        for i in range(2422):
            agreed = i < 1250
            j = i if agreed else i - 1250
            row = {'agreed': agreed, 'n': 4, 'leader_top2': int(j < (751 if agreed else 376)),
                   'leader_win': int(j < (350 if agreed else 314)),
                   'model_leader_prob': .4, 'market_prob_model_leader': .3}
            day = ((date(2026, 1, 1) + timedelta(days=i % 86)).isoformat() if not bad_date
                   else f'not-a-date-{i % 86:02d}')
            observe(day, row, None, None, None)
        meta = {'price_index_sha256': replay.PRICE_INDEX, 'days': 86, 'input_races': 4213, 'paired_races': 2422}
        meta.update(changes or {})
        return meta
    monkeypatch.setattr(replay, 'paired_replay', fake)
    monkeypatch.setattr(replay, 'metrics', lambda model, *args: model)


def test_collect_aggregates_synthetic_partition(monkeypatch):
    fake_replay(monkeypatch)
    # This fixture deliberately has a single occupied cell per partition.
    monkeypatch.setattr(blocks, 'SIZES', dict.fromkeys('ABC', 1))
    counts = synthetic_counts()
    monkeypatch.setattr(blocks, 'COUNTS_SHA256', blocks.fingerprint(counts))
    out = replay.collect(None, None, None)
    assert out['research_only'] and not out['promotion_allowed']
    for k in 'ABC':
        assert len(out['counts'][k]) == 86
        totals = [sum(row[i] for day in out['counts'][k] for row in day) for i in range(1, 7)]
        assert totals == [1250, 751, 350, 1172, 376, 314]
        assert sum(s['agreed']['n'] + s['differs']['n'] for s in out['groups'][k]['strata']) == 2422


@pytest.mark.parametrize('changes', [{'days':85}, {'input_races':4212}, {'paired_races':2421},
                                      {'price_index_sha256':'incorrect'}])
def test_collect_rejects_incorrect_metadata(monkeypatch, changes):
    fake_replay(monkeypatch, changes=changes)
    with pytest.raises(ValueError): replay.collect(None, None, None)


def test_collect_rejects_changed_valid_dates(monkeypatch):
    fake_replay(monkeypatch)
    monkeypatch.setattr(replay, 'DAY_ROSTER', 'f' * 64)
    with pytest.raises(ValueError, match='cohort'):
        replay.collect(None, None, None)


def test_collect_rejects_malformed_dates(monkeypatch):
    fake_replay(monkeypatch, bad_date=True)
    with pytest.raises(ValueError): replay.collect(None, None, None)


def test_blocks_rejects_same_day_swap_for_all_partitions():
    c = synthetic_counts()
    for k in c: c[k][0], c[k][1] = c[k][1], c[k][0]
    with pytest.raises(ValueError): blocks.checked(c)


def test_blocks_rejects_tampered_stratum_attribution():
    c = synthetic_counts()
    c['A'][0][0][0], c['A'][0][1][0] = c['A'][0][1][0], c['A'][0][0][0]
    with pytest.raises(ValueError): blocks.checked(c)


def test_collect_rejects_small_fields(monkeypatch):
    fake_replay(monkeypatch)
    original = replay.metrics
    monkeypatch.setattr(replay, 'metrics', lambda *args: {**original(*args), 'n': 3})
    with pytest.raises(ValueError, match='small field'): replay.collect(None, None, None)
