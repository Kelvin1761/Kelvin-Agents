"""Document the current source/validator interface gap using synthetic bytes.

Real source files are not the normalized evidence envelope. A caller cannot
derive an envelope and reuse the source seal as if it sealed that envelope.
"""
import hashlib
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import learning_arm_dsl as dsl


@pytest.mark.parametrize(('domain', 'template', 'key', 'source'), [
    ('au', 'days_ind', {'meeting': '2026-12-08 Test', 'race': 1, 'horse_no': 1},
     {'horses': [{'horse_no': 1, 'days_since_last': 40}]}),
    ('nba', 'hyp_gap', {'date': '2026-12-08', 'game': 'A_B', 'player': 'Lee',
                        'market': 'pts', 'line': 20, 'side': 'over'},
     {'row_type': 'model_obs', 'snapshot_id': 's1', 'p_final': 0.4}),
    ('tennis', 'exclude_game_hcp', {'match_id': 1, 'prop_id': 2},
     {'id': 2, 'match_id': 1, 'market_key': 'player_game_handicap_2.5'}),
])
def test_original_seal_does_not_authenticate_derived_metadata(domain, template, key, source):
    raw = json.dumps(source).encode()
    digest = hashlib.sha256(raw).hexdigest()
    atom = dsl.TEMPLATES[template]['atom']
    version = {'version': 'v1', 'entity_key': key, 'source_field': atom.split(':')[0],
               'source_bytes': raw, 'source_sha256': digest}
    accepted, reasons, _ = dsl.validate_time_evidence(domain, atom, key, [version], {'v1': digest})
    assert not accepted
    assert reasons == ['metadata differs from sealed source']

import learning_sealed_extract as sealed


@pytest.fixture(autouse=True)
def isolate_observation_root(monkeypatch, tmp_path):
    import learning_snapshot_observer as observer
    monkeypatch.setattr(observer.hypothesis_judge, 'control_root', lambda: tmp_path / 'control')
    monkeypatch.setattr(observer, 'first_observation', lambda *a, **kw: None)


def _raw(obj):
    return json.dumps(obj, ensure_ascii=False).encode()


def _fixture(domain):
    day = '2026-12-08'
    meeting = day + ('_ShaTin' if domain == 'hkjc' else ' Randwick Race 1-1')
    info = {'race_number': 1, 'race_date': day, 'venue': '沙田'} if domain == 'hkjc' else {
        'race_number': 1, 'meeting_intelligence': {'date': day, 'venue': 'Randwick'}}
    logic = _raw({'race_analysis': info, 'horses': {'1': {'horse_number': 1, 'days_since_last': 40}}})
    if domain == 'hkjc':
        logic_obj = json.loads(logic)
        logic_obj['horses']['1']['_data'] = {'recent_6_detail': '第1仗(29/10/2026 第四班): 5名'}
        logic = _raw(logic_obj)
    if domain in ('au', 'hkjc'):
        key = {'meeting': meeting, 'race': 1, 'horse_no': 1}
        atom = 'days:隔 36–89 日'
        sources = {'Race_1_Logic.json': logic}
        if domain == 'au':
            sources['Race_Start_Times.json'] = _raw({'venue': 'Randwick', 'races': {'1': day + 'T14:00:00+11:00'}})
            sources['Race_Schedule.json'] = _raw({'meeting': meeting, 'race_count': 1, 'races': {'1': 'scheduled'}})
        else:
            sources['Race 1 排位表.md'] = f'場次: 第1場\n日期: {day}\n地點: 沙田\n時間: 14:00\n'.encode()
        sources['Race_Start_Times.sealed.json'] = _raw({'decision_at': day + 'T02:00:00Z', 'missing': [], 'races': {'1': day + ('T03:00:00Z' if domain == 'au' else 'T06:00:00Z')}})
        if domain == 'hkjc':
            sources['Extraction_Readiness.json'] = _raw({'meeting_date': day, 'expected_races': 1, 'races': [{'race': 1}]})
            seal = json.loads(sources['Race_Start_Times.sealed.json'])
            card = sources['Race 1 排位表.md']
            seal['source'] = {'1': {'name': 'Race 1 排位表.md', 'sha256': hashlib.sha256(card).hexdigest()}}
            sources['Race_Start_Times.sealed.json'] = _raw(seal)
        else:
            seal = json.loads(sources['Race_Start_Times.sealed.json'])
            seal['source'] = {'name': 'Race_Start_Times.json', 'sha256': hashlib.sha256(sources['Race_Start_Times.json']).hexdigest()}
            seal['tz_basis'] = {'timezone': 'Australia/Sydney', 'state': 'NSW', 'source': 'venue_state_exact'}
            sources['Race_Start_Times.sealed.json'] = _raw(seal)
        event = meeting
    else:
        key = {'date': day, 'game': 'A_B', 'player': 'Lee', 'market': 'pts', 'line': 20, 'side': 'over'}
        atom = 'gap:模型低過模型時隱含 ≥5pp'
        sources = {'Game_A_B_Full_Analysis.md.market_legs.json': _raw({'captured_at_utc': day + 'T01:00:00Z', 'game_date': '2026-12-08T05:00Z', 'away': 'Away', 'home': 'Home', 'sportsbet_event_id': '123', 'legs': [{'player': 'Lee', 'market': 'pts', 'line': 20, 'side': 'over', 'p_final': 0.4, 'price': 2.0}]}),
                   'NBA_Tip_Offs.json': _raw({'date': day, 'games': {'A_B': {'date': day, 'away': 'Away', 'home': 'Home', 'away_abbr': 'A', 'home_abbr': 'B', 'event_id': '123', 'start': day + 'T05:00:00Z'}}})}
        sources['Tip_Off_Times.sealed.json'] = _raw({'status': 'ok', 'decision_at': day + 'T02:00:00Z',
            'captured_at_utc': day + 'T02:00:00Z', 'source': {'name': 'NBA_Tip_Offs.json', 'sha256': hashlib.sha256(sources['NBA_Tip_Offs.json']).hexdigest()},
            'games': {'A_B': {'event_id': 'A_B', 'start_utc': day + 'T05:00:00Z'}}, 'no_trusted_start': []})
        event = day
    manifest = {'schema_version': 1 if domain == 'nba' else 'wong-choi-prediction-snapshot/v1', 'domain': domain, 'event_id': event, 'created_at': day + 'T02:00:00Z', 'append_only': True, 'files': [{'name': n, 'sha256': hashlib.sha256(b).hexdigest(), 'bytes': len(b)} for n, b in sources.items()]}
    if domain == 'nba':
        manifest['target_date'] = day
        manifest['game_tags'] = ['A_B']
        manifest['blocked_game_tags'] = []
        manifest['snapshot_role'] = 'production'
    return atom, key, manifest, sources


def _check(domain, atom, key, manifest, sources, observation_root=None):
    return sealed.validate_sealed_extract(domain, atom, key, manifest_bytes=manifest if isinstance(manifest, bytes) else _raw(manifest), sources=sources, extractor_id=domain + '-v1', observation_root=observation_root or Path('/nonexistent-learning-test-root'))


def test_hkjc_draw_uses_only_verified_prerace_logic():
    _, key, manifest, sources = _fixture('hkjc')
    name = 'Race_1_Logic.json'
    logic = json.loads(sources[name])
    logic['horses']['1']['barrier'] = '1'
    _replace_source(manifest, sources, name, _raw(logic))
    assert _check('hkjc', 'draw:1檔', key, manifest, sources)[0]
    altered = dict(sources, **{name: sources[name].replace(b'"1"', b'"2"')})
    assert _check('hkjc', 'draw:1檔', key, manifest, altered)[1] == ['source_hash_mismatch']
    logic['horses']['1']['barrier'] = '2'
    _replace_source(manifest, sources, name, _raw(logic))
    assert _check('hkjc', 'draw:1檔', key, manifest, sources)[1] == ['atom_mismatch']
    del logic['horses']['1']['barrier']
    _replace_source(manifest, sources, name, _raw(logic))
    assert _check('hkjc', 'draw:1檔', key, manifest, sources)[1] == ['missing_atom_value']


@pytest.mark.parametrize('domain', ['au', 'hkjc', 'nba'])
def test_sealed_extract_accepts_consistent_snapshot(domain):
    atom, key, manifest, sources = _fixture(domain)
    accepted, reasons, ev = _check(domain, atom, key, manifest, sources)
    assert accepted, reasons
    assert ev['anchor'] == 'manifest' and ev['anchor_strength'] == 'file_consistency_only'
    assert ev['manifest_sha256'] == hashlib.sha256(_raw(manifest)).hexdigest()
    assert ev['source_sha256'] == {n: hashlib.sha256(b).hexdigest() for n, b in sources.items()}
    assert ev['extractor_id'] == domain + '-v1' and len(ev['extractor_code_sha256']) == 64
    assert ev['observed_at'] is None
    assert ev['entity_key'] == key and ev['atom'] == atom
    assert ev['available_at'] == '2026-12-08T02:00:00+00:00'
    assert ev['decision_at'] == manifest['created_at']
    expected = {'au': '2026-12-08T03:00:00+00:00', 'hkjc': '2026-12-08T06:00:00+00:00', 'nba': '2026-12-08T05:00:00+00:00'}
    from datetime import datetime, timezone
    assert datetime.fromisoformat(ev['event_start']).astimezone(timezone.utc).isoformat() == expected[domain]
    assert datetime.fromisoformat(ev['cutoff']).astimezone(timezone.utc).isoformat() == expected[domain]


@pytest.mark.parametrize('domain', ['au', 'hkjc', 'nba'])
def test_reject_tamper_and_unsealed_source(domain):
    atom, key, manifest, sources = _fixture(domain)
    name = next(iter(sources))
    changed = dict(sources, **{name: sources[name] + b' '})
    assert _check(domain, atom, key, manifest, changed)[1] == ['source_hash_mismatch']
    assert _check(domain, atom, key, manifest, dict(sources, extra=b'x'))[1] == ['source_not_in_manifest']
    manifest['files'][0]['sha256'] = '0' * 64
    assert _check(domain, atom, key, manifest, sources)[1] == ['source_hash_mismatch']
    assert sealed.validate_sealed_extract(domain, atom, key, manifest_bytes=manifest, sources=sources, extractor_id=domain + '-v1')[1] == ['invalid_input']


@pytest.mark.parametrize(('domain', 'file', 'reason'), [
    ('au', 'Race_Start_Times.sealed.json', 'no_seal'),
    ('hkjc', 'Race_Start_Times.sealed.json', 'no_seal'),
    ('nba', 'NBA_Tip_Offs.json', 'missing_sealed_dependency:tip_off'),
    ('au', 'Race_1_Logic.json', 'missing_sealed_dependency:logic'),
    ('nba', 'Game_A_B_Full_Analysis.md.market_legs.json', 'missing_sealed_dependency:model_legs'),
])
def test_missing_dependencies(domain, file, reason):
    atom, key, manifest, sources = _fixture(domain)
    del sources[file]
    assert _check(domain, atom, key, manifest, sources)[1] == [reason]


def _sync_nba_seal(manifest, sources):
    name = 'Tip_Off_Times.sealed.json'
    seal = json.loads(sources[name])
    seal['decision_at'] = manifest['created_at']
    seal['captured_at_utc'] = manifest['created_at']
    seal['source']['sha256'] = hashlib.sha256(sources['NBA_Tip_Offs.json']).hexdigest()
    _replace_source(manifest, sources, name, _raw(seal))


def test_reject_other_cases():
    atom, key, manifest, sources = _fixture('nba')
    assert _check('nba', 'picked:是', key, manifest, sources)[1] == ['atom_unsupported_no_seal']
    assert _check('tennis', 'family:局數讓分', {}, manifest, sources)[1] == ['invalid_manifest']
    assert _check('nba', atom, dict(key, player='Other'), manifest, sources)[1] == ['entity_key_mismatch']
    assert _check('nba', 'band:模型 ≥80%', key, manifest, sources)[1] == ['atom_mismatch']
    manifest['created_at'] = '2026-12-08T05:00:00Z'
    _sync_nba_seal(manifest, sources)
    assert _check('nba', atom, key, manifest, sources)[1] == ['invalid_time_order']
    manifest['created_at'] = '2026-12-08T02:00:00Z'
    _sync_nba_seal(manifest, sources)
    assert _check('nba', atom, key, manifest, sources)[0]
    valid = _raw(manifest).decode()
    duplicate = valid.replace('\"domain\": \"nba\"', '\"domain\": \"nba\", \"domain\": \"nba\"', 1).encode()
    assert duplicate != _raw(manifest)
    assert not _check('nba', atom, key, duplicate, sources)[0]
    assert sealed.validate_sealed_extract('nba', atom, key, manifest_bytes=_raw(manifest), sources=sources, extractor_id='bogus')[1] == ['unknown_extractor']


def test_reject_time_and_unsafe_status():
    atom, key, manifest, sources = _fixture('nba')
    manifest['backfilled'] = True
    assert _check('nba', atom, key, manifest, sources)[1] == ['unsafe_status']
    del manifest['backfilled']
    manifest['snapshot_role'] = 'research'
    assert _check('nba', atom, key, manifest, sources)[1] == ['invalid_snapshot_role']
    manifest['snapshot_role'] = 'production'
    manifest['created_at'] = '2026-12-08T00:00:00Z'
    _sync_nba_seal(manifest, sources)
    assert _check('nba', atom, key, manifest, sources)[1] == ['odds_after_decision']
    manifest['created_at'] = '2026-12-08T02:00:00'
    assert not _check('nba', atom, key, manifest, sources)[0]


def _replace_source(manifest, sources, name, raw):
    sources[name] = raw
    entry = next(e for e in manifest['files'] if e['name'] == name)
    entry.update(sha256=hashlib.sha256(raw).hexdigest(), bytes=len(raw))


def test_strict_native_input_and_portable_names():
    atom, key, manifest, sources = _fixture('hkjc')
    class EvilDict(dict):
        pass
    class EvilBytes(bytes):
        pass
    class EvilStr(str):
        pass
    assert _check('hkjc', atom, key, manifest, EvilDict(sources))[1] == ['invalid_input']
    assert sealed.validate_sealed_extract('hkjc', atom, key, manifest_bytes=EvilBytes(_raw(manifest)), sources=sources, extractor_id='hkjc-v1')[1] == ['invalid_input']
    name = next(iter(sources))
    assert _check('hkjc', atom, key, manifest, dict(sources, **{name: EvilBytes(sources[name])}))[1] == ['invalid_source_bytes']
    bad = dict(sources); bad[EvilStr(name)] = bad.pop(name)
    assert _check('hkjc', atom, key, manifest, bad)[1] == ['source_not_in_manifest']
    for name in ('..', '.', '../x', 'a\\b', 'a\x00b', 'a:b', 'x.', 'x ', 'CON.txt'):
        m = dict(manifest, files=manifest['files'] + [{'name': name, 'sha256': '0' * 64}])
        assert _check('hkjc', atom, key, m, sources)[1] == ['invalid_manifest_files']


def test_source_duplicate_json_key_rejected():
    atom, key, manifest, sources = _fixture('hkjc')
    name = 'Race_1_Logic.json'
    original = sources[name]
    duplicate = original.replace(b'"race_number": 1', b'"race_number": 1, "race_number": 1')
    assert duplicate != original
    _replace_source(manifest, sources, name, duplicate)
    assert not _check('hkjc', atom, key, manifest, sources)[0]


def _au_count(key, manifest, sources, count, venue='Randwick'):
    meeting = f'2026-12-08 {venue} Race 1-{count}'
    logic = json.loads(sources['Race_1_Logic.json'])
    logic['race_analysis']['meeting_intelligence']['venue'] = venue
    _replace_source(manifest, sources, 'Race_1_Logic.json', _raw(logic))
    key['meeting'] = manifest['event_id'] = meeting
    for name in ('Race_Start_Times.json', 'Race_Schedule.json'):
        data = json.loads(sources[name]); data['meeting'] = meeting
        _replace_source(manifest, sources, name, _raw(data))


@pytest.mark.parametrize(('domain', 'field', 'bad'), [
    ('au', 'date', '2026-12-09'), ('au', 'venue', 'Flemington'),
    ('hkjc', 'race_date', '2026-12-09'), ('hkjc', 'venue', '跑馬地'),
])
def test_logic_meeting_identity(domain, field, bad):
    atom, key, manifest, sources = _fixture(domain)
    assert _check(domain, atom, key, manifest, sources)[0]
    name = 'Race_1_Logic.json'
    logic = json.loads(sources[name])
    info = logic['race_analysis']
    (info['meeting_intelligence'] if domain == 'au' else info)[field] = bad
    _replace_source(manifest, sources, name, _raw(logic))
    assert _check(domain, atom, key, manifest, sources)[1] == ['entity_key_mismatch']


def test_nba_producer_timestamp_uses_sydney_date():
    atom, key, manifest, sources = _fixture('nba')
    name = 'Game_A_B_Full_Analysis.md.market_legs.json'
    side = json.loads(sources[name]); side['game_date'] = '2026-12-07T23:30Z'
    side['captured_at_utc'] = '2026-12-07T21:00:00Z'
    manifest['created_at'] = '2026-12-07T22:00:00Z'
    tips = json.loads(sources['NBA_Tip_Offs.json']); tips['games']['A_B']['start'] = side['game_date']
    _replace_source(manifest, sources, 'NBA_Tip_Offs.json', _raw(tips))
    seal = json.loads(sources['Tip_Off_Times.sealed.json'])
    seal['decision_at'] = manifest['created_at']; seal['captured_at_utc'] = manifest['created_at']
    seal['source']['sha256'] = hashlib.sha256(sources['NBA_Tip_Offs.json']).hexdigest()
    seal['games']['A_B']['start_utc'] = side['game_date']
    _replace_source(manifest, sources, 'Tip_Off_Times.sealed.json', _raw(seal))
    _replace_source(manifest, sources, name, _raw(side))
    assert _check('nba', atom, key, manifest, sources)[0]
    side['game_date'] = '2026-12-08T13:00:00Z'
    _replace_source(manifest, sources, name, _raw(side))
    assert _check('nba', atom, key, manifest, sources)[1] == ['entity_key_mismatch']


@pytest.mark.parametrize('field,value', [('game_date', '2026-12-07'), ('away', 'Other'), ('home', 'Other'), ('sportsbet_event_id', '999')])
def test_nba_sidecar_cross_game(field, value):
    atom, key, manifest, sources = _fixture('nba')
    name = 'Game_A_B_Full_Analysis.md.market_legs.json'
    side = json.loads(sources[name]); side[field] = value
    _replace_source(manifest, sources, name, _raw(side))
    assert _check('nba', atom, key, manifest, sources)[1] == ['entity_key_mismatch']


def test_nba_blocked_and_boolean_line():
    atom, key, manifest, sources = _fixture('nba')
    manifest['blocked_game_tags'] = ['A_B']
    assert _check('nba', atom, key, manifest, sources)[1] == ['entity_key_mismatch']
    manifest['blocked_game_tags'] = []
    name = 'Game_A_B_Full_Analysis.md.market_legs.json'
    side = json.loads(sources[name]); side['legs'][0]['line'] = True
    _replace_source(manifest, sources, name, _raw(side))
    assert _check('nba', atom, dict(key, line=1), manifest, sources)[1] == ['entity_key_mismatch']


def test_equal_instants_with_different_offsets_and_producer_time():
    atom, key, manifest, sources = _fixture('nba')
    manifest['created_at'] = '2026-12-08T16:00:00+11:00'
    _sync_nba_seal(manifest, sources)
    assert _check('nba', atom, key, manifest, sources)[1] == ['invalid_time_order']
    manifest['created_at'] = '2026-12-08T02:00:00Z'
    _sync_nba_seal(manifest, sources)
    name = 'Game_A_B_Full_Analysis.md.market_legs.json'
    side = json.loads(sources[name]); side['odds_extraction_time'] = '2026-12-08 12:00:00'; del side['captured_at_utc']
    _replace_source(manifest, sources, name, _raw(side))
    assert not _check('nba', atom, key, manifest, sources)[0]
    side['captured_at_utc'] = '2026-12-08T01:00:00+00:00'
    _replace_source(manifest, sources, name, _raw(side))
    assert _check('nba', atom, key, manifest, sources)[0]


@pytest.mark.parametrize(('domain', 'suffix'), [
    ('au', 'cohort_defs.py'), ('hkjc', 'learning_arm_dsl.py'),
    ('nba', 'probability_gap.py'), ('nba', 'post_review_sports.py'),
    ('nba', 'learning_cohort_atoms.json'), ('au', 'learning_sealed_extract.py'),
])
def test_fingerprint_tracks_dependencies(monkeypatch, domain, suffix):
    original = Path.read_bytes
    baseline = sealed._fingerprint(domain)
    def changed(path):
        data = original(path)
        return data + b'changed' if path.name == suffix else data
    monkeypatch.setattr(Path, 'read_bytes', changed)
    assert sealed._fingerprint(domain) != baseline


def test_nba_rejects_conflicting_start_even_if_later_cutoff_would_allow_decision():
    atom, key, manifest, sources = _fixture('nba')
    manifest['created_at'] = '2026-12-08T06:00:00Z'
    name = 'NBA_Tip_Offs.json'
    tips = json.loads(sources[name])
    for start in ('2026-12-08T13:00:00Z', '2026-12-08T07:00:00Z'):
        tips['games']['A_B']['start'] = start
        _replace_source(manifest, sources, name, _raw(tips))
        _sync_nba_seal(manifest, sources)
        assert _check('nba', atom, key, manifest, sources)[1] == ['entity_key_mismatch']


def test_exact_venue_lookup_matches_known_venues_and_rejects_fuzzy():
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'au_racing/au_wong_choi_auto/scripts'))
    import au_venue_state as v
    assert v.venue_state_exact('Warwick-Farm') == 'NSW' and v.venue_state_exact('Warwick') == 'QLD'
    assert v.venue_state_exact('Broome') == 'WA' and v.venue_state_exact('Albury') == 'NSW'
    assert v.venue_state_exact('Gold Coast Poly') == 'QLD' and v.venue_state_exact('Sandown Lakeside') == 'VIC'
    for bad in ('Unknown Ascot Circuit', 'grange', 'kembla', ''):
        assert v.venue_state_exact(bad) == '?'
    assert v.venue_state('Unknown Ascot Circuit') == 'WA'   # 覆盤用嘅近似版行為不變


def test_observation_failure_is_offline(monkeypatch, tmp_path):
    import learning_snapshot_observer as observer
    monkeypatch.setattr(observer, 'first_observation', lambda *a, **k: (_ for _ in ()).throw(OSError('unavailable')))
    atom, key, manifest, sources = _fixture('nba')
    with pytest.raises(observer.WitnessOffline):
        _check('nba', atom, key, manifest, sources, tmp_path)
    assert not list(tmp_path.iterdir())


def test_extractor_retains_witness_and_racing_cutoff(monkeypatch, tmp_path):
    from datetime import datetime, timezone
    import learning_snapshot_observer as observer
    atom, key, manifest, sources = _fixture('hkjc')
    observed = datetime(2026, 12, 8, 2, 30, tzinfo=timezone.utc)
    def witness(domain, sha, start, *, decision_at, root):
        assert start.isoformat() == '2026-12-08T06:00:00+00:00'
        assert decision_at <= observed < start
        return observed
    monkeypatch.setattr(observer, 'first_observation', witness)
    accepted, _, evidence = _check('hkjc', atom, key, manifest, sources, tmp_path)
    assert accepted and evidence['observed_at'] == observed.isoformat()
    assert evidence['anchor_strength'] == 'observed_before_start'


def test_racing_batch_exclusions_and_sealed_start(monkeypatch, tmp_path):
    from datetime import datetime, timezone
    import learning_snapshot_observer as observer
    monkeypatch.setattr(observer, 'first_observation', lambda *a, **k: datetime(2026, 12, 8, 2, 30, tzinfo=timezone.utc))
    for domain in ('au', 'hkjc'):
        atom, key, manifest, sources = _fixture(domain)
        def snapshot(m, s):
            return {'entity_key': dict(key), 'manifest_bytes': _raw(m), 'sources': dict(s)}
        def batch(items, registered='2026-12-08T01:59:59Z'):
            return sealed.extract_racing_samples(domain, atom, items, registered_at=registered, observation_root=tmp_path)
        good = snapshot(manifest, sources)
        result = batch([good])
        assert len(result['samples']) == 1
        old = dict(sources); del old['Race_Start_Times.sealed.json']
        assert batch([snapshot(manifest, old)])['excluded']['no_seal'] == 1
        assert batch([good], '2026-12-08T02:00:00Z')['excluded']['order'] == 1
        other_m = json.loads(json.dumps(manifest)); other_s = dict(sources)
        seal = json.loads(other_s['Race_Start_Times.sealed.json'])
        seal['races']['1'] = '2026-12-08T07:00:00Z'
        if domain == 'au':
            table = json.loads(other_s['Race_Start_Times.json'])
            table['races']['1'] = '2026-12-08T18:00:00+11:00'
            _replace_source(other_m, other_s, 'Race_Start_Times.json', _raw(table))
            seal['source']['sha256'] = hashlib.sha256(other_s['Race_Start_Times.json']).hexdigest()
        if domain == 'hkjc':
            name = seal['source']['1']['name']
            _replace_source(other_m, other_s, name, other_s[name].replace(b'14:00', b'15:00'))
            seal['source']['1']['sha256'] = hashlib.sha256(other_s[name]).hexdigest()
        _replace_source(other_m, other_s, 'Race_Start_Times.sealed.json', _raw(seal))
        assert batch([good, snapshot(other_m, other_s)])['excluded']['conflict'] == 2
        _replace_source(other_m, other_s, 'Race_Start_Times.sealed.json', _raw({'status': 'unavailable'}))
        assert batch([snapshot(other_m, other_s)])['excluded']['unavailable'] == 1
        # A later live schedule or card is irrelevant to the sealed time.
        mutable = 'Race_Start_Times.json' if domain == 'au' else 'Race 1 排位表.md'
        other_m = json.loads(json.dumps(manifest)); other_s = dict(sources)
        _replace_source(other_m, other_s, mutable, b'later start')
        changed = batch([snapshot(other_m, other_s)])
        assert changed['excluded']['unavailable'] == 1


def test_late_comparison_still_detects_reschedule(monkeypatch):
    from datetime import datetime, timezone
    import learning_snapshot_observer as observer
    monkeypatch.setattr(observer, 'first_observation', lambda *a, **k: datetime(2026, 12, 8, 2, 30, tzinfo=timezone.utc))
    _, key, manifest, sources = _fixture('au')
    race_key = {'meeting': key['meeting'], 'race': 1}
    first = {'entity_key': race_key, 'manifest_bytes': _raw(manifest), 'sources': sources}
    other_m = json.loads(json.dumps(manifest)); other_s = dict(sources)
    other_m['created_at'] = '2026-12-08T04:00:00Z'
    seal = json.loads(other_s['Race_Start_Times.sealed.json'])
    seal['decision_at'] = other_m['created_at']
    seal['races']['1'] = '2026-12-08T03:30:00Z'
    table = json.loads(other_s['Race_Start_Times.json'])
    table['races']['1'] = '2026-12-08T14:30:00+11:00'
    _replace_source(other_m, other_s, 'Race_Start_Times.json', _raw(table))
    seal['source']['sha256'] = hashlib.sha256(other_s['Race_Start_Times.json']).hexdigest()
    _replace_source(other_m, other_s, 'Race_Start_Times.sealed.json', _raw(seal))
    late = {'entity_key': race_key, 'manifest_bytes': _raw(other_m), 'sources': other_s, 'comparison_only': True}
    result = sealed.extract_racing_samples('au', None, [first, late], registered_at='2026-12-08T01:00:00Z')
    assert result['excluded']['conflict'] == 2 and not result['samples']


def test_pre_registration_comparison_only_checks_reschedule(monkeypatch):
    from datetime import datetime, timezone
    import learning_snapshot_observer as observer
    monkeypatch.setattr(observer, 'first_observation', lambda *a, **k: datetime(2026, 12, 8, 2, 30, tzinfo=timezone.utc))
    _, key, manifest, sources = _fixture('au')
    race_key = {'meeting': key['meeting'], 'race': 1}
    first = {'entity_key': race_key, 'manifest_bytes': _raw(manifest), 'sources': sources}
    old_m = json.loads(json.dumps(manifest)); old_s = dict(sources)
    old_m['created_at'] = '2026-12-08T01:00:00Z'
    seal = json.loads(old_s['Race_Start_Times.sealed.json']); seal['decision_at'] = old_m['created_at']
    _replace_source(old_m, old_s, 'Race_Start_Times.sealed.json', _raw(seal))
    comparison = {'entity_key': race_key, 'manifest_bytes': _raw(old_m), 'sources': old_s, 'comparison_only': True}
    result = sealed.extract_racing_samples('au', None, [first, comparison], registered_at='2026-12-08T01:30:00Z')
    assert len(result['samples']) == 1 and not any(result['excluded'].values())


def test_au_partial_timetable_compares_verified_times_but_never_admits(monkeypatch):
    from datetime import datetime, timezone
    import learning_snapshot_observer as observer
    monkeypatch.setattr(observer, 'first_observation', lambda *a, **k: datetime(2026, 12, 8, 3, 40, tzinfo=timezone.utc))
    _, key, manifest, sources = _fixture('au')
    meeting = '2026-12-08 Randwick Race 1-2'
    key = {'meeting': meeting, 'race': 1}
    manifest['event_id'] = meeting
    manifest['created_at'] = '2026-12-08T03:30:00Z'
    table = {'venue': 'Randwick', 'races': {'1': '2026-12-08T15:00:00+11:00', '2': '2026-12-08T16:00:00+11:00'}}
    _replace_source(manifest, sources, 'Race_Start_Times.json', _raw(table))
    seal = json.loads(sources['Race_Start_Times.sealed.json'])
    seal.update(decision_at=manifest['created_at'], races={'1': '2026-12-08T04:00:00Z', '2': '2026-12-08T05:00:00Z'})
    seal['source']['sha256'] = hashlib.sha256(sources['Race_Start_Times.json']).hexdigest()
    _replace_source(manifest, sources, 'Race_Start_Times.sealed.json', _raw(seal))
    old = {'entity_key': key, 'manifest_bytes': _raw(manifest), 'sources': dict(sources)}
    new_m = json.loads(json.dumps(manifest)); new_s = dict(sources)
    new_m['created_at'] = '2026-12-08T04:30:00Z'
    table['races'] = {'1': '2026-12-08T14:00:00+11:00'}
    _replace_source(new_m, new_s, 'Race_Start_Times.json', _raw(table))
    seal.update(decision_at=new_m['created_at'], races={'1': '2026-12-08T03:00:00Z'}, missing=['2'])
    seal['source']['sha256'] = hashlib.sha256(new_s['Race_Start_Times.json']).hexdigest()
    _replace_source(new_m, new_s, 'Race_Start_Times.sealed.json', _raw(seal))
    partial = {'entity_key': key, 'manifest_bytes': _raw(new_m), 'sources': new_s, 'comparison_only': True}
    batch = lambda items: sealed.extract_racing_samples('au', None, items, registered_at='2026-12-08T01:00:00Z')
    assert len(batch([old])['samples']) == 1
    result = batch([old, partial])
    assert result['excluded']['conflict'] == 2 and not result['samples']
    partial['comparison_only'] = False
    assert batch([partial])['excluded']['unavailable'] == 1 and not batch([partial])['samples']
    assert not _check('au', None, key, new_m, new_s)[0]
    # R2 is missing in the revised table, but its verified R1 time still
    # invalidates an R2 snapshot taken after the meeting began.
    race2 = {'meeting': meeting, 'race': 2}
    old_r2 = dict(old, entity_key=race2)
    partial_r2 = dict(partial, entity_key=race2, comparison_only=True)
    assert len(batch([old_r2])['samples']) == 1
    result = batch([old_r2, partial_r2])
    assert not result['samples'] and result['excluded']['conflict'] == 2
    result = batch([old_r2, dict(partial, comparison_only=True)])
    assert not result['samples']
    # R2 was created before the revised R1 start, but first seen after it.
    early_m = json.loads(json.dumps(manifest)); early_s = dict(sources)
    early_m['created_at'] = '2026-12-08T02:30:00Z'
    early_seal = json.loads(early_s['Race_Start_Times.sealed.json'])
    early_seal['decision_at'] = early_m['created_at']
    _replace_source(early_m, early_s, 'Race_Start_Times.sealed.json', _raw(early_seal))
    monkeypatch.setattr(observer, 'first_observation', lambda *a, **k: datetime(2026, 12, 8, 3, 30, tzinfo=timezone.utc))
    early_r2 = {'entity_key': race2, 'manifest_bytes': _raw(early_m), 'sources': early_s}
    assert len(batch([early_r2])['samples']) == 1
    result = batch([early_r2, dict(partial, comparison_only=True)])
    assert not result['samples'] and result['excluded']['order'] == 1
    assert not batch([dict(partial_r2, comparison_only=False)])['samples']
    # A seal whose claimed time differs from its source cannot establish a conflict.
    seal['races']['1'] = '2026-12-08T02:00:00Z'
    _replace_source(new_m, new_s, 'Race_Start_Times.sealed.json', _raw(seal))
    partial.update(manifest_bytes=_raw(new_m), comparison_only=True)
    assert len(batch([old, partial])['samples']) == 1


def test_hkjc_seal_requires_card_and_matching_clock():
    atom, key, manifest, sources = _fixture('hkjc')
    missing = dict(sources)
    del missing['Race 1 排位表.md']
    assert not _check('hkjc', atom, key, manifest, missing)[0]
    seal = json.loads(sources['Race_Start_Times.sealed.json'])
    seal['races']['1'] = '2026-12-08T07:00:00Z'
    _replace_source(manifest, sources, 'Race_Start_Times.sealed.json', _raw(seal))
    assert _check('hkjc', atom, key, manifest, sources)[1] == ['racecard_time_mismatch']


def test_hkjc_cannot_omit_first_race_from_complete_inventory():
    atom, key, manifest, sources = _fixture('hkjc')
    readiness = {'meeting_date': '2026-12-08', 'expected_races': 2, 'races': [{'race': 1}, {'race': 2}]}
    _replace_source(manifest, sources, 'Extraction_Readiness.json', _raw(readiness))
    assert not _check('hkjc', atom, key, manifest, sources)[0]


def test_au_sealed_clock_must_match_original_timetable():
    atom, key, manifest, sources = _fixture('au')
    seal = json.loads(sources['Race_Start_Times.sealed.json'])
    seal['races']['1'] = '2026-12-08T04:00:00Z'
    _replace_source(manifest, sources, 'Race_Start_Times.sealed.json', _raw(seal))
    assert _check('au', atom, key, manifest, sources)[1] == ['racecard_time_mismatch']


def test_racing_witness_must_precede_revised_meeting_start(monkeypatch):
    # R1 alone supplies the revised start; R2 was created before it but witnessed after it.
    def validate(domain, atom, key, *, manifest_bytes, **kwargs):
        if manifest_bytes == b'revised-r1':
            return True, [], {'decision_at': '2026-12-08T04:30:00Z',
                              'observed_at': None, 'event_start': '2026-12-08T03:00:00Z',
                              'cutoff': '2026-12-08T03:00:00Z'}
        return True, [], {'decision_at': '2026-12-08T02:30:00Z',
                          'observed_at': '2026-12-08T03:30:00Z',
                          'event_start': '2026-12-08T05:00:00Z',
                          'cutoff': '2026-12-08T04:00:00Z'}
    monkeypatch.setattr(sealed, 'validate_sealed_extract', validate)
    items = [
        {'entity_key': {'meeting': 'meeting', 'race': 2}, 'manifest_bytes': b'r2', 'sources': {}},
        {'entity_key': {'meeting': 'meeting', 'race': 1}, 'manifest_bytes': b'revised-r1',
         'sources': {}, 'comparison_only': True},
    ]
    result = sealed.extract_racing_samples('au', None, items, registered_at='2026-12-08T01:00:00Z')
    assert not result['samples']
    assert result['excluded']['order'] == 1


def test_nba_batch_quarantines_reschedule_and_late_witness(monkeypatch, tmp_path):
    from datetime import datetime, timezone
    import learning_snapshot_observer as observer
    atom, key, manifest, sources = _fixture('nba')
    def item(m, s):
        return {'entity_key': key, 'manifest_bytes': _raw(m), 'sources': s}
    early = item(manifest, sources)
    monkeypatch.setattr(observer, 'first_observation', lambda *a, **kw: datetime(2026, 12, 8, 2, 30, tzinfo=timezone.utc))
    batch = lambda items: sealed.extract_nba_samples(atom, items, registered_at='2026-12-08T01:30:00Z', observation_root=tmp_path)
    assert len(batch([early])['samples']) == 1
    other_m = json.loads(_raw(manifest)); other_s = dict(sources)
    tip = json.loads(other_s['NBA_Tip_Offs.json']); tip['games']['A_B']['start'] = '2026-12-08T07:00:00Z'
    _replace_source(other_m, other_s, 'NBA_Tip_Offs.json', _raw(tip))
    side_name = 'Game_A_B_Full_Analysis.md.market_legs.json'
    side = json.loads(other_s[side_name]); side['game_date'] = '2026-12-08T07:00:00Z'
    _replace_source(other_m, other_s, side_name, _raw(side))
    seal = json.loads(other_s['Tip_Off_Times.sealed.json']); seal['source']['sha256'] = hashlib.sha256(other_s['NBA_Tip_Offs.json']).hexdigest()
    seal['games']['A_B']['start_utc'] = side['game_date']
    _replace_source(other_m, other_s, 'Tip_Off_Times.sealed.json', _raw(seal))
    assert batch([early, item(other_m, other_s)])['excluded']['conflict'] == 2
    monkeypatch.setattr(observer, 'first_observation', lambda *a, **kw: None)
    assert batch([early])['excluded']['no_witness'] == 1
    monkeypatch.setattr(observer, 'first_observation', lambda *a, **kw: datetime(2026, 12, 8, 5, tzinfo=timezone.utc))
    assert batch([early])['excluded']['order'] == 1


def test_nba_forward_selects_before_cohort_and_retains_verified_values(monkeypatch):
    from datetime import datetime, timezone
    import learning_snapshot_observer as observer
    atom, key, manifest, sources = _fixture('nba')
    name = 'Game_A_B_Full_Analysis.md.market_legs.json'
    side = json.loads(sources[name])
    side['legs'][0].update(p_final=0.49, probability_model_id='model-v1')
    _replace_source(manifest, sources, name, _raw(side))
    early = {'entity_key': key, 'manifest_bytes': _raw(manifest), 'sources': dict(sources)}
    later_m, later_s = json.loads(_raw(manifest)), dict(sources)
    later_m['created_at'] = '2026-12-08T03:00:00Z'
    seal = json.loads(later_s['Tip_Off_Times.sealed.json'])
    seal['decision_at'] = seal['captured_at_utc'] = later_m['created_at']
    _replace_source(later_m, later_s, 'Tip_Off_Times.sealed.json', _raw(seal))
    side['legs'][0].update(p_final=0.4, probability_model_id='model-v2')
    _replace_source(later_m, later_s, name, _raw(side))
    later = {'entity_key': key, 'manifest_bytes': _raw(later_m), 'sources': later_s}
    monkeypatch.setattr(observer, 'first_observation', lambda *a, **kw: datetime(2026, 12, 8, 3, 30, tzinfo=timezone.utc))
    result = sealed.extract_nba_forward(atom, [later, early], registered_at='2026-12-08T01:30:00Z')
    assert len(result['samples']) == 1
    row = result['samples'][0]
    assert row['group'] is False and row['p_final'] == 0.49 and row['price'] == 2.0
    assert row['probability_model_id'] == 'model-v1'


@pytest.mark.parametrize(('registered', 'witness', 'accepted'), [
    ('2026-12-08T02:00:00Z', '2026-12-08T02:30:00Z', False),
    ('2026-12-08T01:59:59Z', '2026-12-08T02:00:00Z', True),
    ('2026-12-08T01:59:59Z', '2026-12-08T01:59:59Z', False),
    ('2026-12-08T01:59:59Z', '2026-12-08T05:00:00Z', False),
])
def test_nba_forward_selection_time_boundaries(monkeypatch, registered, witness, accepted):
    from datetime import datetime
    import learning_snapshot_observer as observer
    _, key, manifest, sources = _fixture('nba')
    monkeypatch.setattr(observer, 'first_observation', lambda *a, **kw: datetime.fromisoformat(witness.replace('Z', '+00:00')))
    result = sealed.select_nba_production_versions(
        [{'entity_key': key, 'manifest_bytes': _raw(manifest), 'sources': sources}], registered_at=registered)
    assert bool(result['versions']) is accepted


def test_nba_forward_conflicting_starts_quarantine_game(monkeypatch):
    from datetime import datetime, timezone
    import learning_snapshot_observer as observer
    _, key, manifest, sources = _fixture('nba')
    first = {'entity_key': key, 'manifest_bytes': _raw(manifest), 'sources': dict(sources)}
    other_m, other_s = json.loads(_raw(manifest)), dict(sources)
    tip = json.loads(other_s['NBA_Tip_Offs.json'])
    tip['games']['A_B']['start'] = '2026-12-08T07:00:00Z'
    _replace_source(other_m, other_s, 'NBA_Tip_Offs.json', _raw(tip))
    seal = json.loads(other_s['Tip_Off_Times.sealed.json'])
    seal['source']['sha256'] = hashlib.sha256(other_s['NBA_Tip_Offs.json']).hexdigest()
    seal['games']['A_B']['start_utc'] = '2026-12-08T07:00:00Z'
    _replace_source(other_m, other_s, 'Tip_Off_Times.sealed.json', _raw(seal))
    second = {'entity_key': key, 'manifest_bytes': _raw(other_m), 'sources': other_s}
    monkeypatch.setattr(observer, 'first_observation', lambda *a, **kw: datetime(2026, 12, 8, 2, 30, tzinfo=timezone.utc))
    result = sealed.select_nba_production_versions([first, second], registered_at='2026-12-08T01:00:00Z')
    assert not result['versions'] and result['excluded']['conflict'] == 2


def test_nba_forward_quarantines_start_shift_across_sydney_midnight(monkeypatch):
    from datetime import datetime, timezone
    import learning_snapshot_observer as observer
    _, key, manifest, sources = _fixture('nba')
    first = {'entity_key': key, 'manifest_bytes': _raw(manifest), 'sources': dict(sources)}
    changed_m, changed_s = json.loads(_raw(manifest)), dict(sources)
    tip = json.loads(changed_s['NBA_Tip_Offs.json'])
    tip['games']['A_B']['start'] = '2026-12-08T13:30:00Z'
    _replace_source(changed_m, changed_s, 'NBA_Tip_Offs.json', _raw(tip))
    seal = json.loads(changed_s['Tip_Off_Times.sealed.json'])
    seal['source']['sha256'] = hashlib.sha256(changed_s['NBA_Tip_Offs.json']).hexdigest()
    seal['games']['A_B']['start_utc'] = '2026-12-08T13:30:00Z'
    _replace_source(changed_m, changed_s, 'Tip_Off_Times.sealed.json', _raw(seal))
    second = {'entity_key': key, 'manifest_bytes': _raw(changed_m), 'sources': changed_s}
    monkeypatch.setattr(observer, 'first_observation', lambda *a, **kw: datetime(2026, 12, 8, 2, 30, tzinfo=timezone.utc))
    selected = sealed.select_nba_production_versions([first, second], registered_at='2026-12-08T01:00:00Z')
    assert not selected['versions'] and selected['excluded']['conflict'] == 2


def test_nba_forward_selection_propagates_witness_offline(monkeypatch):
    import learning_snapshot_observer as observer
    _, key, manifest, sources = _fixture('nba')
    def offline(*args, **kwargs):
        raise observer.WitnessOffline('offline')
    monkeypatch.setattr(observer, 'first_observation', offline)
    with pytest.raises(observer.WitnessOffline):
        sealed.select_nba_production_versions(
            [{'entity_key': key, 'manifest_bytes': _raw(manifest), 'sources': sources}],
            registered_at='2026-12-08T01:00:00Z')


def test_nba_forward_uses_sydney_game_date_across_utc_midnight(monkeypatch):
    from datetime import datetime, timezone
    import learning_snapshot_observer as observer
    atom, key, manifest, sources = _fixture('nba')
    # Sydney is UTC+11: 2026-12-07 15:30 UTC is already 8 December.
    manifest['created_at'] = '2026-12-07T15:30:00Z'
    seal = json.loads(sources['Tip_Off_Times.sealed.json'])
    seal['decision_at'] = seal['captured_at_utc'] = manifest['created_at']
    _replace_source(manifest, sources, 'Tip_Off_Times.sealed.json', _raw(seal))
    name = 'Game_A_B_Full_Analysis.md.market_legs.json'
    side = json.loads(sources[name])
    side['captured_at_utc'] = '2026-12-07T15:20:00Z'
    side['legs'][0]['probability_model_id'] = 'model-v1'
    _replace_source(manifest, sources, name, _raw(side))
    monkeypatch.setattr(observer, 'first_observation', lambda *a, **kw: datetime(2026, 12, 7, 15, 31, tzinfo=timezone.utc))
    result = sealed.extract_nba_forward(atom, [{'entity_key': key, 'manifest_bytes': _raw(manifest), 'sources': sources}],
                                        registered_at='2026-12-07T15:00:00Z')
    assert result['samples'][0]['date'] == '2026-12-08'


def test_nba_collect_reads_only_blind_snapshot_dependencies(tmp_path, monkeypatch):
    from datetime import datetime, timezone
    import immutable_snapshot
    import learning_snapshot_observer as observer
    import nba_registered_arm
    import nba_registered_forward as forward
    atom, _, manifest, sources = _fixture('nba')
    name = 'Game_A_B_Full_Analysis.md.market_legs.json'
    side = json.loads(sources[name])
    side['legs'][0]['probability_model_id'] = 'model-v1'
    _replace_source(manifest, sources, name, _raw(side))
    result_name = 'NBA_Results.json'
    sources[result_name] = _raw({'private': 'outcome'})
    manifest['files'].append({'name': result_name, 'sha256': hashlib.sha256(sources[result_name]).hexdigest()})
    live, archive = tmp_path / 'live', tmp_path / 'archive'
    folder = live / '2026-12-08 NBA Analysis' / '_prediction_snapshots' / 'one'
    folder.mkdir(parents=True)
    archive.mkdir()
    (folder / 'manifest.json').write_bytes(_raw(manifest))
    for filename, contents in sources.items():
        (folder / filename).write_bytes(contents)
    control = tmp_path / 'control'
    (control / 'learning').mkdir(parents=True)
    (control / 'learning' / 'snapshot_observer_status.json').write_text(json.dumps({'nba_live': {'state': 'succeeded'}, 'rows': 0}))
    monkeypatch.setattr(observer, '_witness_root', lambda root: control)
    verified = []
    monkeypatch.setattr(observer, 'verified_observations', lambda **kw: verified.append(1) or [])
    monkeypatch.setattr(observer, 'first_observation', lambda *a, **kw: datetime(2026, 12, 8, 2, 30, tzinfo=timezone.utc))
    real_read = immutable_snapshot.bounded_regular_read
    def blind_read(path, *args, **kwargs):
        assert Path(path).name != result_name
        return real_read(path, *args, **kwargs)
    monkeypatch.setattr(immutable_snapshot, 'bounded_regular_read', blind_read)
    treatment = nba_registered_arm.fixed_offset('nba-test', 'hyp_gap', 0.1)
    arm = {'manifest': {'registered_at': '2026-12-08T01:00:00Z', 'dsl': {'end_date': '2026-12-31', 'cohort': [atom]}},
           'treatment': treatment}
    rows, info = forward.collect(arm, (live, archive))
    assert len(rows) == 1 and rows[0]['group'] and not info['offline']
    assert len(verified) == 1
    # A damaged archive cannot hide a good live copy with the same manifest.
    import shutil
    bad = archive / '2026-12-08 NBA Analysis' / '_prediction_snapshots' / 'one'
    shutil.copytree(folder, bad)
    (bad / name).unlink()
    rows, info = forward.collect(arm, (archive, live))
    assert len(rows) == 1 and not info['offline']
    assert forward.collect(arm, (archive,))[1]['offline']
    (bad / name).write_text('{}')
    rows, info = forward.collect(arm, (archive, live))
    assert len(rows) == 1 and not info['offline']
    assert forward.collect(arm, (archive,))[1]['offline']
    shutil.rmtree(bad.parent.parent)
    snapshots = []
    def record_versions(_atom, versions, **kwargs):
        snapshots.extend(versions)
        return {'samples': [], 'excluded': {}}
    monkeypatch.setattr(sealed, 'extract_nba_forward', record_versions)
    arm['manifest']['registered_at'] = '2026-12-09T01:00:00Z'
    forward.collect(arm, (live, archive))
    assert len(snapshots) == 1 and snapshots[0]['comparison_only'] is True
    assert name not in snapshots[0]['sources']
    snapshots.clear()
    arm['manifest']['registered_at'] = '2026-12-01T01:00:00Z'
    arm['manifest']['dsl']['end_date'] = '2026-12-07'
    forward.collect(arm, (live, archive))
    assert len(snapshots) == 1 and snapshots[0]['comparison_only'] is True
    import wongchoi_paths
    def offline_archive(_day):
        raise wongchoi_paths.SnapshotArchiveOffline('offline')
    monkeypatch.setattr(wongchoi_paths, 'prediction_snapshot_dir', offline_archive)
    assert forward.collect(arm, (live, archive))[1]['offline']


def test_nba_forward_duplicate_legs_keep_equal_and_quarantine_conflicting(monkeypatch):
    from datetime import datetime, timezone
    import learning_snapshot_observer as observer
    atom, key, manifest, sources = _fixture('nba')
    name = 'Game_A_B_Full_Analysis.md.market_legs.json'
    side = json.loads(sources[name])
    side['legs'][0]['probability_model_id'] = 'model-v1'
    side['legs'].append(dict(side['legs'][0]))
    _replace_source(manifest, sources, name, _raw(side))
    monkeypatch.setattr(observer, 'first_observation', lambda *a, **kw: datetime(2026, 12, 8, 2, 30, tzinfo=timezone.utc))
    def run():
        return sealed.extract_nba_forward(atom, [{'entity_key': key, 'manifest_bytes': _raw(manifest), 'sources': sources}], registered_at='2026-12-08T01:00:00Z')
    assert len(run()['samples']) == 1
    side['legs'][1]['p_final'] = 0.3
    _replace_source(manifest, sources, name, _raw(side))
    assert not run()['samples']


def test_nba_reschedule_across_sydney_dates_quarantined(monkeypatch, tmp_path):
    from datetime import datetime, timezone
    import learning_snapshot_observer as observer
    atom, key, manifest, sources = _fixture('nba')
    first = {'entity_key': key, 'manifest_bytes': _raw(manifest), 'sources': sources}
    other_m, other_s = json.loads(_raw(manifest)), dict(sources)
    new_key = dict(key, date='2026-12-09')
    other_m['event_id'] = other_m['target_date'] = '2026-12-09'
    tip = json.loads(other_s['NBA_Tip_Offs.json']); tip['date'] = tip['games']['A_B']['date'] = '2026-12-09'
    tip['games']['A_B']['start'] = '2026-12-09T05:00:00Z'
    _replace_source(other_m, other_s, 'NBA_Tip_Offs.json', _raw(tip))
    side_name = 'Game_A_B_Full_Analysis.md.market_legs.json'
    side = json.loads(other_s[side_name]); side['game_date'] = '2026-12-09T05:00:00Z'
    _replace_source(other_m, other_s, side_name, _raw(side))
    seal = json.loads(other_s['Tip_Off_Times.sealed.json'])
    seal['source']['sha256'] = hashlib.sha256(other_s['NBA_Tip_Offs.json']).hexdigest()
    seal['games']['A_B']['start_utc'] = side['game_date']
    _replace_source(other_m, other_s, 'Tip_Off_Times.sealed.json', _raw(seal))
    monkeypatch.setattr(observer, 'first_observation', lambda *a, **kw: datetime(2026, 12, 8, 2, 30, tzinfo=timezone.utc))
    second = {'entity_key': new_key, 'manifest_bytes': _raw(other_m), 'sources': other_s}
    result = sealed.extract_nba_samples(atom, [first, second], registered_at='2026-12-08T01:30:00Z', observation_root=tmp_path)
    assert result['excluded']['conflict'] == 2 and not result['samples']
    second['comparison_only'] = True  # rescheduled beyond the arm's cutoff
    result = sealed.extract_nba_forward(atom, [first, second], registered_at='2026-12-08T01:30:00Z', observation_root=tmp_path)
    assert result['excluded']['conflict'] == 1 and not result['samples']


@pytest.mark.parametrize('role,other_atom', [('warmup', False), ('production', True)])
def test_nba_earliest_start_considers_other_role_or_atom(monkeypatch, tmp_path, role, other_atom):
    from datetime import datetime, timezone
    import learning_snapshot_observer as observer
    atom, key, manifest, sources = _fixture('nba')
    later_m, later_s = json.loads(_raw(manifest)), dict(sources)
    later_m['created_at'] = '2026-12-08T04:15:00Z'
    later_seal = json.loads(later_s['Tip_Off_Times.sealed.json'])
    later_seal['decision_at'] = later_m['created_at']
    later_seal['captured_at_utc'] = '2026-12-08T04:16:00Z'
    _replace_source(later_m, later_s, 'Tip_Off_Times.sealed.json', _raw(later_seal))
    early_m, early_s = json.loads(_raw(manifest)), dict(sources)
    early_m['snapshot_role'] = role
    tip = json.loads(early_s['NBA_Tip_Offs.json'])
    tip['games']['A_B']['start'] = '2026-12-08T04:00:00Z'
    _replace_source(early_m, early_s, 'NBA_Tip_Offs.json', _raw(tip))
    side_name = 'Game_A_B_Full_Analysis.md.market_legs.json'
    side = json.loads(early_s[side_name]); side['game_date'] = '2026-12-08T04:00:00Z'
    if other_atom:
        side['legs'][0]['p_final'] = 0.01
    _replace_source(early_m, early_s, side_name, _raw(side))
    seal = json.loads(early_s['Tip_Off_Times.sealed.json'])
    seal['source']['sha256'] = hashlib.sha256(early_s['NBA_Tip_Offs.json']).hexdigest()
    seal['games']['A_B']['start_utc'] = '2026-12-08T04:00:00Z'
    _replace_source(early_m, early_s, 'Tip_Off_Times.sealed.json', _raw(seal))
    monkeypatch.setattr(observer, 'first_observation', lambda *a, **kw: datetime(2026, 12, 8, 4, 30, tzinfo=timezone.utc))
    items = [{'entity_key': key, 'manifest_bytes': _raw(early_m), 'sources': early_s, 'comparison_only': True},
             {'entity_key': key, 'manifest_bytes': _raw(later_m), 'sources': later_s}]
    result = sealed.extract_nba_samples(atom, items, registered_at='2026-12-08T01:30:00Z', observation_root=tmp_path)
    assert not result['samples'] and result['excluded']['conflict'] == 1


def test_nba_dual_source_seal_extraction_and_tampering():
    atom, key, manifest, sources = _fixture('nba')
    side_name = 'Game_A_B_Full_Analysis.md.market_legs.json'
    side = json.loads(sources[side_name]); side.update(away='A', home='B')
    _replace_source(manifest, sources, side_name, _raw(side))
    espn_name, odds_name = 'nba_game_data_A_B.json', 'Sportsbet_Odds_A_B.json'
    manifest['files'].extend({'name': name, 'sha256': '', 'bytes': 0} for name in (espn_name, odds_name))
    _replace_source(manifest, sources, espn_name, _raw({'meta': {'date': '2026-12-08T05:00:00Z', 'away': {'abbr': 'A'}, 'home': {'abbr': 'B'}}}))
    odds = {'target_analysis_date': key['date'], 'away_team': 'A', 'home_team': 'B', 'sportsbet_event_id': 123, 'event_start_time': '2026-12-08T05:10:00Z'}
    _replace_source(manifest, sources, odds_name, _raw(odds))
    seal = json.loads(sources['Tip_Off_Times.sealed.json']); seal.pop('source')
    seal['sources'] = {'A_B': {n: hashlib.sha256(sources[n]).hexdigest() for n in (espn_name, odds_name)}}
    _replace_source(manifest, sources, 'Tip_Off_Times.sealed.json', _raw(seal))
    assert _check('nba', atom, key, manifest, sources)[0]
    odds['event_start_time'] = '2026-12-08T05:16:00Z'
    _replace_source(manifest, sources, odds_name, _raw(odds))
    seal['sources']['A_B'][odds_name] = hashlib.sha256(sources[odds_name]).hexdigest()
    _replace_source(manifest, sources, 'Tip_Off_Times.sealed.json', _raw(seal))
    assert not _check('nba', atom, key, manifest, sources)[0]


def test_nba_espn_id_joins_changed_bookmaker_ids_across_dates(monkeypatch, tmp_path):
    from datetime import datetime, timezone
    import learning_snapshot_observer as observer
    atom, key, manifest, sources = _fixture('nba')
    def version(day, start, book_id, created, espn_id='same-espn'):
        m, s = json.loads(_raw(manifest)), dict(sources)
        m['event_id'] = m['target_date'] = day
        m['created_at'] = created
        side_name = 'Game_A_B_Full_Analysis.md.market_legs.json'
        side = json.loads(s[side_name]); side.update(game_date=start, away='A', home='B', sportsbet_event_id=book_id)
        _replace_source(m, s, side_name, _raw(side))
        names = ('nba_game_data_A_B.json', 'Sportsbet_Odds_A_B.json')
        m['files'].extend({'name': n, 'sha256': '', 'bytes': 0} for n in names)
        _replace_source(m, s, names[0], _raw({'meta': {'game_id': espn_id, 'date': start, 'away': {'abbr': 'A'}, 'home': {'abbr': 'B'}}}))
        _replace_source(m, s, names[1], _raw({'target_analysis_date': day, 'away_team': 'A', 'home_team': 'B', 'sportsbet_event_id': book_id, 'event_start_time': start}))
        seal = {'status': 'ok', 'decision_at': created, 'captured_at_utc': created,
                'games': {'A_B': {'event_id': 'A_B', 'espn_event_id': espn_id, 'start_utc': start}},
                'sources': {'A_B': {n: hashlib.sha256(s[n]).hexdigest() for n in names}}}
        _replace_source(m, s, 'Tip_Off_Times.sealed.json', _raw(seal))
        return {'entity_key': dict(key, date=day), 'manifest_bytes': _raw(m), 'sources': s}
    early = version('2026-12-08', '2026-12-08T04:00:00Z', '123', '2026-12-08T02:00:00Z')
    early['comparison_only'] = True
    later = version('2026-12-09', '2026-12-09T05:00:00Z', '456', '2026-12-08T04:15:00Z')
    monkeypatch.setattr(observer, 'first_observation', lambda *a, **kw: datetime(2026, 12, 8, 4, 30, tzinfo=timezone.utc))
    result = sealed.extract_nba_samples(atom, [early, later], registered_at='2026-12-08T01:30:00Z', observation_root=tmp_path)
    assert not result['samples'] and result['excluded']['conflict'] == 1

    # An old version without ESPN ID still joins by its Sportsbet ID.
    early = version('2026-12-08', '2026-12-08T04:00:00Z', '123', '2026-12-08T02:00:00Z', '')
    early['comparison_only'] = True
    later = version('2026-12-09', '2026-12-09T05:00:00Z', '123', '2026-12-08T04:15:00Z')
    result = sealed.extract_nba_samples(atom, [early, later], registered_at='2026-12-08T01:30:00Z', observation_root=tmp_path)
    assert not result['samples'] and result['excluded']['conflict'] == 1

    # A rejected conflict retains its earlier live observation for the next version.
    rejected = version('2026-12-08', '2026-12-08T05:00:00Z', '123', '2026-12-08T02:00:00Z')
    m, sources = json.loads(rejected['manifest_bytes']), rejected['sources']
    names = ('nba_game_data_A_B.json', 'Sportsbet_Odds_A_B.json')
    candidate = {'times': {'espn': '2026-12-08T05:00:00Z', 'sportsbet': '2026-12-08T05:00:00Z', 'schedule': '2026-12-08T04:00:00Z'},
                 'espn_event_id': 'same-espn', 'sportsbet_event_id': '123',
                 'espn_sha256': hashlib.sha256(sources[names[0]]).hexdigest(),
                 'sportsbet_sha256': hashlib.sha256(sources[names[1]]).hexdigest()}
    doc = {'status': 'unavailable', 'decision_at': m['created_at'], 'captured_at_utc': m['created_at'],
           'games': {}, 'no_trusted_start': ['A_B'], 'candidates': {'A_B': candidate}}
    _replace_source(m, sources, 'Tip_Off_Times.sealed.json', _raw(doc))
    rejected['manifest_bytes'] = _raw(m)
    standalone = sealed.extract_nba_samples(None, [rejected], registered_at='2026-12-08T01:30:00Z', observation_root=tmp_path)
    assert not standalone['samples'] and standalone['excluded']['unavailable'] == 1
    rejected['comparison_only'] = True
    later = version('2026-12-08', '2026-12-08T05:00:00Z', '123', '2026-12-08T04:15:00Z')
    result = sealed.extract_nba_samples(atom, [rejected, later], registered_at='2026-12-08T01:30:00Z', observation_root=tmp_path)
    assert not result['samples'] and result['excluded']['conflict'] == 1


def test_hkjc_days_uses_dates_and_rejects_missing():
    atom, key, manifest, sources = _fixture('hkjc')
    logic = json.loads(sources['Race_1_Logic.json'])
    horse = logic['horses']['1']
    horse['days_since_last'] = 20
    sources['Race_1_Logic.json'] = _raw(logic)
    assert sealed._racing(manifest, sources, key, atom)['atom'] == atom
    with pytest.raises(ValueError, match='atom_mismatch'):
        sealed._racing(manifest, sources, key, 'days:隔 15–35 日')
    del horse['_data']
    sources['Race_1_Logic.json'] = _raw(logic)
    with pytest.raises(ValueError, match='missing_atom_value'):
        sealed._racing(manifest, sources, key, atom)
    horse['_data'] = 'invalid'
    sources['Race_1_Logic.json'] = _raw(logic)
    with pytest.raises(ValueError, match='missing_atom_value'):
        sealed._racing(manifest, sources, key, atom)


def test_hkjc_days_prerace_snapshot_unchanged_by_later_snapshot(monkeypatch, tmp_path):
    from datetime import datetime, timezone
    import learning_snapshot_observer as observer
    monkeypatch.setattr(observer, 'first_observation', lambda *a, **k: datetime(2026, 12, 8, 2, 30, tzinfo=timezone.utc))
    atom, key, manifest, sources = _fixture('hkjc')
    early = {'entity_key': key, 'manifest_bytes': _raw(manifest), 'sources': sources}
    batch = lambda items: sealed.extract_racing_samples('hkjc', atom, items, registered_at='2026-12-08T01:59:59Z', observation_root=tmp_path)
    before = batch([early])
    assert len(before['samples']) == 1 and before['samples'][0]['atom'] == atom
    later_manifest = json.loads(json.dumps(manifest))
    later_sources = dict(sources)
    logic = json.loads(later_sources['Race_1_Logic.json'])
    logic['horses']['1']['_data']['recent_6_detail'] = '第1仗(01/12/2026 第四班): 5名'
    _replace_source(later_manifest, later_sources, 'Race_1_Logic.json', _raw(logic))
    later_manifest['created_at'] = '2026-12-08T07:00:00Z'
    seal = json.loads(later_sources['Race_Start_Times.sealed.json'])
    seal['decision_at'] = later_manifest['created_at']
    _replace_source(later_manifest, later_sources, 'Race_Start_Times.sealed.json', _raw(seal))
    later = {'entity_key': key, 'manifest_bytes': _raw(later_manifest), 'sources': later_sources, 'comparison_only': True}
    assert batch([early, later]) == before


def test_au_days_keeps_preparation_and_legacy_behavior():
    _, key, manifest, sources = _fixture('au')
    logic = json.loads(sources['Race_1_Logic.json'])
    horse = logic['horses']['1']
    horse['python_auto'] = {'preparation_cycle': {'days_since_last_run': 20}}
    sources['Race_1_Logic.json'] = _raw(logic)
    assert sealed._racing(manifest, sources, key, 'days:隔 15–35 日')['atom'] == 'days:隔 15–35 日'
    del horse['python_auto']
    sources['Race_1_Logic.json'] = _raw(logic)
    assert sealed._racing(manifest, sources, key, 'days:隔 36–89 日')['atom'] == 'days:隔 36–89 日'
