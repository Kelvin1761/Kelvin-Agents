import copy
from datetime import date
import hashlib
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import learning_arm_dsl as dsl

FAMILIES = {}


@pytest.fixture(autouse=True)
def synthetic_families(tmp_path, monkeypatch):
    monkeypatch.setenv('WONGCHOI_CONTROL_STATE_ROOT', str(tmp_path))
    directory = tmp_path / 'learning' / 'families'
    directory.mkdir(parents=True)
    for domain in ('au', 'hkjc', 'nba', 'tennis'):
        family_id = domain + '-L4-2027Q1'
        obj = dict(family_id=family_id, domain=domain, quarter='2027Q1', alpha=0.05,
                   correction='holm', members=[], sealed_at='2026-12-08T00:00:00Z')
        obj['sha256'] = dsl.family_digest(obj)
        (directory / (family_id + '.json')).write_text(json.dumps(obj), encoding='utf-8')



def arm(name):
    t = dsl.TEMPLATES[name]
    return dict(domain=t['domain'], template_id=name, direction=t['direction'], ruler=t['ruler'],
                family=t['domain'] + '-L4-2027Q1', cohort=[t['atom']], params=t['params'].copy(),
                N=t['N'], min_days=t['min_days'], end_date='2027-12-31')


@pytest.mark.parametrize('name', dsl.TEMPLATES)
def test_examples(name):
    accepted, reasons = dsl.validate_dsl(arm(name), date(2026, 12, 8), FAMILIES)
    assert accepted == (name in ('days_ind', 'hyp_gap', 'exclude_game_hcp'))
    if name == 'home_revert':
        assert any('blocked_open_prefix' in reason for reason in reasons)
    else:
        assert reasons == []


def test_priced_tennis_families_only():
    import generate_learning_cohort_atoms as gen
    catalogue = gen.generate()['atoms']['tennis']
    families = {x for x in catalogue if x.startswith('family:')}
    assert families == {'family:player_total_games', 'family:player_win_a_set',
                        'family:首盤勝出', 'family:player_first_set_match',
                        'family:首盤局數讓分', 'family:局數讓分', 'family:盤數讓分'}


@pytest.mark.parametrize('change', [
    {'cohort': ['days:不存在']}, {'cohort': ['days:隔 36–89 日', 'tag:foo']},
    {'family': 'au-test-sealed; DROP TABLE arms'}, {'params': {'path': '../x'}},
    {'template_id': '__import__("os")'}, {'N': True}, {'end_date': '2026-12-08'},
    {'direction': 'model_under'}, {'extra': 'code'},
])
def test_invalid_arm(change):
    a = arm('days_ind'); a.update(change)
    assert not dsl.validate_dsl(a, date(2026, 12, 8), FAMILIES)[0]


def seal(metadata):
    raw = json.dumps(metadata, ensure_ascii=False, sort_keys=True).encode()
    sha = hashlib.sha256(raw).hexdigest()
    return dict(metadata, source_bytes=raw, source_sha256=sha), {metadata['version']: sha}


def nba_evidence():
    return dict(source_field='gap', entity_key={'date': '2026-12-08', 'game': 'A-B', 'player': 'Lee', 'market': 'pts', 'line': 20, 'side': 'over'},
                version='v1', available_at='2026-12-08T08:00:00Z', decision_at='2026-12-08T09:00:00Z',
                event_start='2026-12-08T10:00:00Z', status='prerace', backfilled=False,
                snapshot_id='s1', model_obs_snapshot_id='s1', snapshot_created_at='2026-12-08T08:00:00Z',
                price_at_model=2, odds_captured_at='2026-12-08T08:00:00Z', dependencies=['2026-12-08T08:30:00Z'])


def check(m, key=None):
    v, hashes = seal(m)
    return dsl.validate_time_evidence('nba', dsl.TEMPLATES['hyp_gap']['atom'], key or m['entity_key'], [v], hashes)


def test_valid_latest_dependency():
    assert check(nba_evidence()) == (True, [], '2026-12-08T08:30:00+00:00')


@pytest.mark.parametrize('change', [
    {'odds_captured_at': '2026-12-08T11:00:00Z'}, {'event_start': '2026-12-08T09:00:00Z'},
    {'status': 'post_tip'}, {'status': 'late_write'}, {'status': 'tip_unknown'},
    {'backfilled': True}, {'snapshot_id': 'other'}, {'version': ''},
    {'dependencies': ['2026-12-08T09:01:00Z']}, {'decision_at': '2026-12-08T09:00:00'},
])
def test_reject_unsafe_time(change):
    m = nba_evidence(); m.update(change)
    assert not check(m)[0]


def test_cross_game_same_name_rejected():
    m = nba_evidence(); key = dict(m['entity_key'], game='C-D')
    assert not check(m, key)[0]


def test_hash_and_seal_and_duplicate_rejected():
    v, hashes = seal(nba_evidence()); bad = copy.deepcopy(v); bad['decision_at'] = '2026-12-08T08:45:00Z'
    atom = dsl.TEMPLATES['hyp_gap']['atom']; key = v['entity_key']
    assert not dsl.validate_time_evidence('nba', atom, key, [bad], hashes)[0]
    assert not dsl.validate_time_evidence('nba', atom, key, [v], {})[0]
    assert not dsl.validate_time_evidence('nba', atom, key, [v, v], hashes)[0]


def test_tennis_fake_pit_rejected():
    m = nba_evidence(); m.update(source_field='family', entity_key={'match_id': 'm', 'prop_id': 'p'}, is_point_in_time=False, priced_at=m['available_at'])
    v, hashes = seal(m)
    assert not dsl.validate_time_evidence('tennis', dsl.TEMPLATES['exclude_game_hcp']['atom'], m['entity_key'], [v], hashes)[0]


def test_generated_catalogue_matches_golden():
    import generate_learning_cohort_atoms as gen
    assert gen.OUTPUT.read_text(encoding='utf-8') == gen.render()


def test_missing_tampered_and_wrong_family(tmp_path):
    obj = arm('days_ind')
    path = tmp_path / 'learning' / 'families' / (obj['family'] + '.json')
    payload = json.loads(path.read_text())
    payload['members'].append('tampered')
    path.write_text(json.dumps(payload))
    assert not dsl.validate_dsl(obj, date(2026, 12, 8))[0]
    path.unlink()
    assert not dsl.validate_dsl(obj, date(2026, 12, 8))[0]
    obj['family'] = 'nba-L4-2027Q1'
    assert not dsl.validate_dsl(obj, date(2026, 12, 8))[0]
    obj['family'] = '../au-L4-2027Q1'
    assert not dsl.validate_dsl(obj, date(2026, 12, 8))[0]
