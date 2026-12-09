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
                   correction='holm', members=[json.loads(json.dumps(dsl.mechanism_key(domain, [t['atom']], t['direction']))) for t in dsl.TEMPLATES.values() if t['domain'] == domain], sealed_at='2026-12-08T00:00:00Z')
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
    assert accepted == (name in ('days_ind', 'venue_poor', 'third_up', 'trip_cut', 'hkjc_draw_one', 'hkjc_days_ind', 'hyp_gap', 'exclude_game_hcp'))
    if name == 'home_revert':
        assert any('blocked_open_prefix' in reason for reason in reasons)
    else:
        assert reasons == []


def test_hkjc_v2_sample_unit_is_explicit_and_legacy_unchanged():
    legacy = arm('hkjc_draw_one')
    assert dsl.validate_dsl(legacy, date(2026, 12, 8))[0]
    new = dict(legacy, version=2, sample_unit='race: meeting|race')
    assert dsl.validate_dsl(new, date(2026, 12, 8))[0]
    for change in ({'sample_unit': 'horse: meeting|race|horse_no'}, {'version': True}, {'N': 399}, {'min_days': 29}):
        assert not dsl.validate_dsl(dict(new, **change), date(2026, 12, 8))[0]
    assert not dsl.validate_dsl(dict(arm('days_ind'), version=2, sample_unit='race: meeting|race'), date(2026, 12, 8))[0]


def test_family_reader_hong_kong_quarter_boundary(tmp_path):
    import quarterly_screen as screen
    from datetime import datetime, timezone
    instant = datetime(2026, 12, 31, 14, tzinfo=timezone.utc)
    directory = tmp_path / 'learning' / 'families'
    directory.mkdir(parents=True, exist_ok=True)
    for domain in ('hkjc', 'au'):
        family = screen.make_family(domain, '2027Q1', instant)
        (directory / (family['family_id'] + '.json')).write_text(json.dumps(family))
        loaded = dsl.read_family(family['family_id'], domain, root=tmp_path)
        assert (loaded is not None) == (domain == 'hkjc')
        assert dsl.read_family(family['family_id'], domain, root=tmp_path, allow_exploratory=True) is not None


def test_hkjc_quota_checks_versioned_manifest_unit():
    import learning_quota as quota
    unit = 'race: meeting|race'
    manifest = {'dsl': {'domain': 'hkjc', 'version': 2, 'sample_unit': unit}, 'sample_unit': unit}
    quota.validate_manifest_unit(manifest)
    for field, value in [('version', True), ('version', 1), ('sample_unit', 'horse')]:
        invalid = copy.deepcopy(manifest)
        invalid['dsl'][field] = value
        with pytest.raises(ValueError):
            quota.validate_manifest_unit(invalid)
    invalid = copy.deepcopy(manifest)
    invalid['sample_unit'] = 'horse'
    with pytest.raises(ValueError):
        quota.validate_manifest_unit(invalid)
    quota.validate_manifest_unit({'dsl': {'domain': 'hkjc'}, 'sample_unit': 'horse'})


def test_priced_tennis_families_only():
    import generate_learning_cohort_atoms as gen
    catalogue = gen.generate()['atoms']['tennis']
    families = {x for x in catalogue if x.startswith('family:')}
    assert families == {'family:player_total_games', 'family:player_win_a_set',
                        'family:首盤勝出',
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
    {'backfilled': True}, {'snapshot_id': 'other'}, {'snapshot_id': 1, 'model_obs_snapshot_id': True}, {'version': ''},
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


@pytest.mark.parametrize('text', [
    '{"gap_pp":50,"gap_pp":5}',
    '{"params":{"gap_pp":50,"gap_pp":5}}',
    '{"x":NaN}', '{"x":Infinity}', '{"x":-Infinity}',
])
def test_strict_dsl_json_rejects_duplicates_and_constants(text):
    with pytest.raises(ValueError):
        dsl.load_dsl_json(text)


def test_strict_dsl_json_then_validate():
    assert dsl.validate_dsl(dsl.load_dsl_json(json.dumps(arm('hyp_gap'))), date(2026, 12, 8))[0]


@pytest.mark.parametrize('change', [
    {'sealed_at': 'not-a-date'}, {'sealed_at': '2026-12-08'},
    {'sealed_at': '2099-01-01T00:00:00Z'},            # 登記之後先封印
    {'sealed_at': '9999-12-31T23:59:59-23:59'},        # 轉 UTC 溢位要 reject 唔係 crash
    {'members': ['bad']}, {'members': [123]}, {'members': []},
    {'members': [['au', ['other'], 'model_over']]},
])
def test_family_rejects_invalid_sealed_content(tmp_path, change):
    a = arm('days_ind'); path = tmp_path / 'learning' / 'families' / (a['family'] + '.json')
    payload = json.loads(path.read_text()); payload.update(change)
    payload['sha256'] = dsl.family_digest(payload); path.write_text(json.dumps(payload))
    assert not dsl.validate_dsl(a, date(2026, 12, 8))[0]


def test_family_duplicate_members_and_json_keys(tmp_path):
    a = arm('days_ind'); path = tmp_path / 'learning' / 'families' / (a['family'] + '.json')
    payload = json.loads(path.read_text()); payload['members'].append(payload['members'][0])
    payload['sha256'] = dsl.family_digest(payload); path.write_text(json.dumps(payload))
    assert not dsl.validate_dsl(a, date(2026, 12, 8))[0]
    payload['members'].pop(); payload['sha256'] = dsl.family_digest(payload)
    path.write_text(json.dumps(payload).replace('"alpha": 0.05', '"alpha": 0.9, "alpha": 0.05'))
    assert not dsl.validate_dsl(a, date(2026, 12, 8))[0]


@pytest.mark.parametrize('change', [
    {'price_at_model': -2}, {'price_at_model': 1}, {'price_at_model': True},
    {'price_at_model': float('inf')}, {'price_at_model': float('nan')},
    {'odds_captured_at': '2026-12-08T08:45:00Z'}, {'late_write': True},
    {'available_at': None}, {'snapshot_created_at': None}, {'odds_captured_at': None},
])
def test_sol_time_counterexamples(change):
    m = nba_evidence(); m.update(change)
    assert not check(m)[0]


def test_type_sensitive_key_and_sealed_metadata():
    m = nba_evidence(); m['entity_key']['line'] = 1
    assert not check(m, dict(m['entity_key'], line=True))[0]
    v, hashes = seal(m); v['entity_key']['line'] = True
    assert not dsl.validate_time_evidence('nba', dsl.TEMPLATES['hyp_gap']['atom'], v['entity_key'], [v], hashes)[0]


def test_latest_includes_actual_snapshot_time():
    m = nba_evidence(); m['snapshot_created_at'] = '2026-12-08T08:45:00Z'
    assert check(m) == (True, [], '2026-12-08T08:45:00+00:00')


def test_blocked_hkjc_atom_rejected_by_time_helper():
    assert not dsl.validate_time_evidence('hkjc', dsl.TEMPLATES['home_revert']['atom'], {}, [], {})[0]


def test_actual_tennis_combination_key_and_gap_boundaries():
    import generate_learning_cohort_atoms as gen
    from probability_gap import at_least
    key = 'player_first_set_match_42_win_first'
    assert gen.sports._family(key) == key
    assert 'family:' + gen.sports._family(key) not in gen.generate()['atoms']['tennis']
    assert 'family:player_first_set_match' not in gen.generate()['atoms']['tennis']
    assert at_least(0.05, 0.05) and not at_least(0.049, 0.05)
    assert gen.sports._gap_band_open(-0.05) == '模型低過模型時隱含 ≥5pp'
    assert 'probability_gap.__file__' in gen.source_hashes()


def test_family_member_direction_whitelist(tmp_path):
    a = arm('days_ind'); path = tmp_path / 'learning' / 'families' / (a['family'] + '.json')
    payload = json.loads(path.read_text())
    bad = list(payload['members'][0]); bad[2] = 'nonsense'
    payload['members'].append(bad)
    payload['sha256'] = dsl.family_digest(payload); path.write_text(json.dumps(payload))
    assert not dsl.validate_dsl(a, date(2026, 12, 8))[0]


def test_strict_json_rejects_overflowing_numbers():
    with pytest.raises(ValueError):
        dsl.load_dsl_json('{"x": 1e999}')
    with pytest.raises(ValueError):
        dsl.load_dsl_json('{"x": {"y": -1e999}}')


def test_au_new_atoms_use_engine_and_reject_leakage():
    from learning_sealed_extract import au_atom_value
    from au_racing_engine.preparation_cycle import preparation_cycle
    import pytest
    meeting = '2026-12-01 Randwick Race 1-8'
    race = {'meeting_intelligence': {'date': '2026-12-01', 'venue': 'Randwick'}, 'track_profile': {'venue': 'Randwick'}, 'distance': '1200m'}
    entries = [{'date': d} for d in ('2026-11-01', '2026-10-10', '2026-04-01')]
    horse = {'_data': {'track_stats_line': '3:0-0-0', 'form_quality_runs': [{'date': '2026-11-01', 'distance': 1600}]}, 'python_auto': {'preparation_cycle': preparation_cycle(entries, '2026-12-01')}}
    for atom in ('venue:同場未上過名', 'prep:休後第三仗', 'trip:大幅縮程'):
        assert au_atom_value(horse, race, meeting, atom, witnessed=True)
    with pytest.raises(ValueError):
        au_atom_value(horse, {**race, 'track_profile': {'venue': 'Flemington'}}, meeting, 'venue:同場未上過名')
    horse['_data']['form_quality_runs'][0]['date'] = '2026-12-01'
    for atom in ('venue:同場未上過名', 'trip:大幅縮程'):
        with pytest.raises(ValueError):
            au_atom_value(horse, race, meeting, atom, witnessed=True)
    horse['python_auto']['preparation_cycle']['as_of'] = '2026-12-02'
    with pytest.raises(ValueError):
        au_atom_value(horse, race, meeting, 'prep:休後第三仗')


def test_new_au_atom_requires_witness_and_original_record():
    from learning_sealed_extract import au_atom_value
    meeting = '2026-12-08 Darwin Race 1-5'
    race = {'meeting_intelligence': {'date': '2026-12-08', 'venue': 'Darwin'}}
    horse = {'career_race_starts': 0, '_data': {'career_record_line': '0 : 0-0-0'}}
    assert au_atom_value(horse, race, meeting, 'career:初出') is None
    assert au_atom_value(horse, race, meeting, 'career:初出', witnessed=True) is True
    horse['_data'].pop('career_record_line')
    assert au_atom_value(horse, race, meeting, 'career:初出', witnessed=True) is None
