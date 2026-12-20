"""Only synthetic projections; no production paths or I/O."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from nba_featured_coverage import diagnose

DAY = '2026-12-18'
TAG = 'AAA_BBB'


def tracking(rows=(), **extra):
    return {'status': 'valid', 'covered_dates': [DAY], 'featured_records': list(rows),
            'warnings': [], 'cards_only': True, 'target_date': DAY, **extra}


def record(tag=TAG):
    return {'id': f'nba:{DAY}:{tag}:featured', 'day': DAY, 'game_tag': tag,
            'tracking_kind': 'featured', 'state': 'pending',
            'legs': [{'player': 'Synthetic Player', 'market': 'pts', 'ou_line': 10.5, 'side': 'over'}]}


def proof(expected=(TAG,), selected=(), **extra):
    return {'day': DAY, 'schedule_verified': True, 'publications_verified': True,
            'expected_tags': list(expected), 'verified_tags': list(expected),
            'selected_tags': list(selected), **extra}


def test_empty_folder_and_valid_status_are_not_proof():
    assert diagnose(tracking(), DAY)['reason'] == 'empty_unproven'
    assert diagnose(tracking(), DAY)['status'] == 'unknown'


def test_observed_pick_without_completeness_proof():
    assert diagnose(tracking([record()]), DAY) == {
        'status': 'observed', 'reason': 'picks_seen', 'observed': 1, 'coverage': 'unverified'}


@pytest.mark.parametrize('expected,reason', [((), 'no_games'), ((TAG,), 'no_selections')])
def test_zero_requires_explicit_complete_proof(expected, reason):
    out = diagnose(tracking(), DAY, proof=proof(expected))
    assert (out['status'], out['reason'], out['coverage']) == ('zero_verified', reason, 'verified')


def test_complete_proof_matches_observed():
    out = diagnose(tracking([record()]), DAY, proof=proof(selected=(TAG,)))
    assert (out['status'], out['observed'], out['coverage']) == ('observed', 1, 'verified')


@pytest.mark.parametrize('changes', [
    {'schedule_verified': False}, {'publications_verified': False},
    {'verified_tags': None}, {'expected_tags': [TAG, TAG]},
])
def test_incomplete_or_malformed_proof_never_proves_zero(changes):
    p = proof()
    p.update(changes)
    assert diagnose(tracking(), DAY, proof=p)['status'] == 'unknown'


@pytest.mark.parametrize('changes', [
    {'verified_tags': ['CCC_DDD']}, {'selected_tags': [TAG]},
    {'expected_tags': [], 'verified_tags': [], 'selected_tags': [TAG]},
    {'day': '2026-12-19'},
])
def test_contradictory_proof(changes):
    p = proof()
    p.update(changes)
    assert diagnose(tracking(), DAY, proof=p)['status'] == 'conflict'


def test_missing_publication_is_unknown_not_zero():
    assert diagnose(tracking(), DAY, proof=proof(verified_tags=[]))['reason'] == 'publication_coverage_incomplete'


@pytest.mark.parametrize('changes', [
    {'status': 'unavailable'}, {'covered_dates': []},
    {'warnings': ['publication_unavailable:2026-12-18:AAA_BBB']},
    {'warnings': ['settlement_unavailable:2026-12-18']},
    {'featured_records': None},
])
def test_missing_sources_are_unknown(changes):
    t = tracking()
    t.update(changes)
    assert diagnose(t, DAY, proof=proof())['status'] == 'unknown'


def test_wrong_day_duplicate_and_bad_leg():
    assert diagnose({**tracking(), 'target_date': '2026-12-19'}, DAY)['status'] == 'conflict'
    assert diagnose(tracking([record(), record()]), DAY)['status'] == 'conflict'
    broken = record()
    broken['legs'][0]['ou_line'] = float('nan')
    assert diagnose(tracking([broken]), DAY)['status'] == 'unknown'


def test_full_export_can_have_other_days_but_scoped_export_cannot():
    other = {**record(), 'day': '2026-12-17'}
    assert diagnose({**tracking([other]), 'target_date': None}, DAY)['status'] == 'unknown'
    assert diagnose(tracking([other]), DAY)['status'] == 'conflict'
