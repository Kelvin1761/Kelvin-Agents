"""Synthetic tests for dev_pack_census.py and dev_pack_verifier.py (PR2a/PR2b)."""
from __future__ import annotations

import errno
import concurrent.futures
import hashlib
import json
import os
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parents[1]
REPO = HERE.parents[2]
for _p in (str(HERE), str(REPO)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import dev_inventory  # noqa: E402
import dev_pack_census  # noqa: E402
import dev_pack_verifier as dpv  # noqa: E402
import wongchoi_paths  # noqa: E402
from learning_chain import canonical  # noqa: E402

PRODUCER = {'id': 'terra-builder', 'model': 'gpt-5-terra', 'role': 'build', 'thread_id': 'thread-prod-1'}
VERIFIER = {'id': 'astra-verifier', 'model': 'gpt-5-astra', 'role': 'verify', 'thread_id': 'thread-ver-1'}


def _sha_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _sha_text(text: str) -> str:
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def _au_races(days: int = 80, runners_per_race: int = 2):
    start = date(2026, 8, 5)
    races = []
    participants = {}
    for d in range(days):
        day = (start + timedelta(days=d)).isoformat()
        races.append([day, 'Randwick', '1'])
        participants[f'{day}|Randwick|1'] = [f'H{i}' for i in range(1, runners_per_race + 1)]
    return races, participants


def _hkjc_races():
    races = []
    for year in (2020, 2021, 2022, 2023):
        for offset in range(75):
            day = (date(year, 9, 1) + timedelta(days=offset)).isoformat()
            races.append([day, 'ShaTin', '1'])
    return races


def _make_signoff(ctl: Path, att_like: dict, *, model='gpt-6.2-sol', verdict='SHIP',
                  thread_id='thread-sign-1', record_delegation=True, ts_offset=10.0) -> dict:
    signed_dt = datetime.now(timezone.utc)
    review = f'Review thread {thread_id}.\nVERDICT: {verdict}\n'
    review_sha = _sha_text(review)
    prompt_sha = _sha_text(dpv.make_signoff_prompt(att_like))
    ts = signed_dt.timestamp() - ts_offset
    if record_delegation:
        log = ctl / 'codex_delegations.jsonl'
        log.parent.mkdir(parents=True, exist_ok=True)
        row = {
            'ts': ts,
            'role': 'review',
            'ok': True,
            'model': model,
            'thread_id': thread_id,
            'output_sha256': review_sha,
            'prompt_sha256': prompt_sha,
        }
        with log.open('a', encoding='utf-8') as fh:
            fh.write(json.dumps(row) + '\n')
    return {
        'provenance': {'ts': ts, 'thread_id': thread_id, 'output_sha256': review_sha},
        'reviewer_model': model,
        'review_sha256': review_sha,
        'review': review,
        'verdict': verdict,
        'signed_at': signed_dt.isoformat(),
    }


def _setup_au_pack(tmp_path: Path, *, producer=PRODUCER, races=None):
    data_root = tmp_path / 'data'
    data_root.mkdir(parents=True, exist_ok=True)
    ctl = tmp_path / 'ctl'
    ctl.mkdir(parents=True, exist_ok=True)
    if races is None:
        races, participants = _au_races(80)
    else:
        participants = {f'{d}|{m}|{r}': ['H1', 'H2'] for d, m, r in races}
    allowed = sorted({d for d, _, _ in races})
    pack_path = data_root / 'pack.json'
    dates_path = data_root / 'dates.json'
    census_path = data_root / 'census.json'
    census_result_path = data_root / 'census_result.json'
    pit_result_path = data_root / 'pit_result.json'
    pack_records = [{'date': d, 'meeting': m, 'race': int(r), 'rows': []} for d, m, r in races]
    pack_path.write_text(json.dumps({'domain': 'au', 'producer': producer, 'records': pack_records, 'participants': participants}))
    pack_sha = _sha_file(pack_path)
    dates_path.write_text(json.dumps(allowed))
    census_path.write_text(json.dumps({'domain': 'au', 'races': races, 'participants': participants}))
    census_result_path.write_text(json.dumps({
        'domain': 'au', 'result_type': 'census_result', 'status': 'verified', 'verified': True, 'pack_sha256': pack_sha,
    }))
    pit_result_path.write_text(json.dumps({
        'domain': 'au', 'result_type': 'pit_result', 'status': 'verified', 'verified': True, 'pack_sha256': pack_sha,
    }))
    inv = dev_inventory.build(
        'au', [{'id': d} for d in allowed], allowed,
        as_of=datetime.now(timezone.utc).date(),
        source_sha256=_sha_file(census_path),
        au_date_index=allowed,
    )
    dev_inventory.freeze(ctl, inv)
    evidence = [
        {'type': 'census', 'path': str(census_path), 'sha256': _sha_file(census_path)},
        {'type': 'census', 'path': str(census_result_path), 'sha256': _sha_file(census_result_path)},
        {'type': 'pit_lineage', 'path': str(pit_result_path), 'sha256': _sha_file(pit_result_path)},
    ]
    expected_census = {'domain': 'au', 'status': 'verified', 'verified': True, 'races': races, 'participants': participants}
    return {
        'data_root': data_root,
        'ctl': ctl,
        'pack_path': pack_path,
        'pack_sha': pack_sha,
        'dates_path': dates_path,
        'census_path': census_path,
        'census_result_path': census_result_path,
        'pit_result_path': pit_result_path,
        'inv': inv,
        'evidence': evidence,
        'expected_census': expected_census,
        'sources': [{'kind': 'synthetic_official_calendar', 'sha256': 'a' * 64}],
    }


def _au_future_invariance_cases(work_dir: Path | None = None) -> dict:
    import dev_pack_pit

    if work_dir is None:
        import tempfile
        work_dir = Path(tempfile.mkdtemp(prefix='au-prod-inv-'))
    return dev_pack_pit.build_au_production_invariance_cases(work_dir)


def _build_verified_au_report(ctx: dict) -> dict:
    inv_cases = _au_future_invariance_cases(ctx['data_root'] / 'prod_inv')
    pre = dpv.audit_pack(
        'au',
        pack_path=ctx['pack_path'],
        allowed_dates_path=ctx['dates_path'],
        census_path=ctx['census_path'],
        census_result_path=ctx['census_result_path'],
        pit_result_path=ctx['pit_result_path'],
        control_root=ctx['ctl'],
        verifier=VERIFIER,
        sources=ctx['sources'],
        evidence=ctx['evidence'],
        census_builder=lambda domain, idx, src: ctx['expected_census'],
        pit_checker=lambda domain, pack: {'status': 'verified', 'verified': True},
        future_invariance_cases=inv_cases,
        allowed_roots=(ctx['data_root'],),
    )
    signoff = _make_signoff(ctx['ctl'], pre)
    return dpv.audit_pack(
        'au',
        pack_path=ctx['pack_path'],
        allowed_dates_path=ctx['dates_path'],
        census_path=ctx['census_path'],
        census_result_path=ctx['census_result_path'],
        pit_result_path=ctx['pit_result_path'],
        control_root=ctx['ctl'],
        verifier=VERIFIER,
        signoff=signoff,
        sources=ctx['sources'],
        evidence=ctx['evidence'],
        census_builder=lambda domain, idx, src: ctx['expected_census'],
        pit_checker=lambda domain, pack: {'status': 'verified', 'verified': True},
        future_invariance_cases=inv_cases,
        allowed_roots=(ctx['data_root'],),
    )


def test_build_expected_census_non_au_unsupported_and_rejects_pack():
    for domain in ('nba', 'tennis'):
        res = dev_pack_census.build_expected_census(domain, {'dates': ['2026-08-05']}, {'kind': 'official'})
        assert res['status'] == 'unsupported' and res['verified'] is False
    # HKJC is in DIAGNOSTIC_DOMAINS (PR2c): incomplete sources block instead of unsupported.
    hk_res = dev_pack_census.build_expected_census('hkjc', {'seasons': list(dev_pack_census.HKJC_DEV_SEASONS)}, {'kind': 'official'})
    assert hk_res['status'] == 'blocked' and hk_res['verified'] is False
    assert hk_res['reason'] == 'hkjc_sources_incomplete'
    # AU runs diagnostic offline builder and blocks when sources are incomplete (never guesses).
    au_res = dev_pack_census.build_expected_census('au', {'dates': ['2026-08-05']}, {'kind': 'official'})
    assert au_res['status'] == 'blocked' and au_res['verified'] is False
    assert au_res['reason'] == 'au_sources_incomplete'
    with pytest.raises(ValueError, match='pack'):
        dev_pack_census.build_expected_census('au', {}, {'pack': []})
    with pytest.raises(ValueError, match='pack'):
        dev_pack_census.build_expected_census('au', {}, {'pack_path': '/tmp/p.json'})
    with pytest.raises(ValueError, match='pack'):
        dev_pack_census.build_expected_census('au', {}, {'nested': [{'pack_records': []}]})


def test_compare_census_catches_missing_day_season_race_participant_and_duplicates():
    races, parts = _au_races(3)
    expected = {'domain': 'au', 'status': 'verified', 'verified': True, 'races': races, 'participants': parts}
    actual = {'domain': 'au', 'races': list(races), 'participants': dict(parts)}
    assert dpv.compare_census(expected, actual, allowed_dates=sorted({d for d, _, _ in races}))['verified'] is True

    # Missing whole day
    miss_day = {'domain': 'au', 'races': races[:-1], 'participants': parts}
    r = dpv.compare_census(expected, miss_day)
    assert not r['verified'] and 'missing_dates' in r['blockers']

    # Missing single race
    races2 = races + [[races[0][0], races[0][1], '2']]
    exp2 = {'domain': 'au', 'status': 'verified', 'verified': True, 'races': races2}
    r = dpv.compare_census(exp2, {'domain': 'au', 'races': races})
    assert not r['verified'] and r['reason'] == 'missing_races'

    # Missing single participant
    bad_parts = dict(parts)
    first_key = f'{races[0][0]}|{races[0][1]}|{races[0][2]}'
    bad_parts[first_key] = ['H1']
    r = dpv.compare_census(expected, {'domain': 'au', 'races': races, 'participants': bad_parts}, check_participants=True)
    assert not r['verified'] and 'missing_participants' in r['blockers']

    # Duplicate race
    r = dpv.compare_census(expected, {'domain': 'au', 'races': races + [races[0]]})
    assert not r['verified'] and 'duplicate_race' in r['blockers']

    # Fake / unverified expected census
    fake_exp = {'domain': 'au', 'status': 'blocked', 'verified': False, 'races': races}
    assert not dpv.compare_census(fake_exp, actual)['verified']

    # Source conflict
    conflict_exp = dict(expected, conflicts=[{'race': races[0], 'reason': 'disagreement'}])
    assert dpv.compare_census(conflict_exp, actual)['reason'] == 'source_conflict'

    # HKJC missing season
    hk_races = _hkjc_races()
    hk_exp = {'domain': 'hkjc', 'status': 'verified', 'verified': True, 'races': hk_races}
    three_seasons = [row for row in hk_races if not row[0].startswith('2023-')]
    r = dpv.compare_census(hk_exp, {'domain': 'hkjc', 'races': three_seasons})
    assert not r['verified'] and 'hkjc_seasons_incomplete' in r['blockers']

    # Sports canonical IDs (no racing triplets)
    s_exp = {'domain': 'nba', 'status': 'verified', 'verified': True, 'ids': ['401', '402']}
    assert dpv.compare_census(s_exp, {'domain': 'nba', 'ids': ['401', '402']})['verified'] is True
    assert dpv.compare_census(s_exp, {'domain': 'nba', 'ids': ['401']})['reason'] == 'missing_ids'


def test_audit_pack_defaults_diagnostic_and_never_auto_verifies(tmp_path):
    ctx = _setup_au_pack(tmp_path)
    report = dpv.audit_pack(
        'au',
        pack_path=ctx['pack_path'],
        allowed_dates_path=ctx['dates_path'],
        census_path=ctx['census_path'],
        census_result_path=ctx['census_result_path'],
        pit_result_path=ctx['pit_result_path'],
        control_root=ctx['ctl'],
        verifier=VERIFIER,
        sources=ctx['sources'],
        evidence=ctx['evidence'],
        allowed_roots=(ctx['data_root'],),
    )
    assert report['status'] == 'blocked'
    assert report['race_completeness'] == 'blocked'
    assert report['pit_provenance'] == 'blocked'
    assert not (ctx['ctl'] / 'learning/v2/packs/au.verification.json').exists()
    with pytest.raises(dpv.AttestationRefused):
        dpv.issue_attestation(ctx['ctl'], 'au', report, allowed_roots=(ctx['data_root'],))

    # HKJC remains unsupported; sports remain pending_pack
    hk_rep = dpv.audit_pack('hkjc')
    assert hk_rep['status'] == 'unsupported'
    sports_rep = dpv.audit_pack('nba')
    assert sports_rep['status'] == 'pending_pack'
    assert not (ctx['ctl'] / 'learning/v2/packs/nba.verification.json').exists()


def test_issue_attestation_and_self_certification_blocked(tmp_path):
    """PR2b diagnostic-only: audit_pack diagnoses cleanly, issue_attestation is ALWAYS blocked."""
    ctx = _setup_au_pack(tmp_path)
    inv_cases = _au_future_invariance_cases(ctx['data_root'] / 'prod_inv')
    pre_report = dpv.audit_pack(
        'au',
        pack_path=ctx['pack_path'],
        allowed_dates_path=ctx['dates_path'],
        census_path=ctx['census_path'],
        census_result_path=ctx['census_result_path'],
        pit_result_path=ctx['pit_result_path'],
        control_root=ctx['ctl'],
        verifier=VERIFIER,
        sources=ctx['sources'],
        evidence=ctx['evidence'],
        census_builder=lambda domain, idx, src: ctx['expected_census'],
        pit_checker=lambda domain, pack: {'status': 'verified', 'verified': True},
        future_invariance_cases=inv_cases,
        allowed_roots=(ctx['data_root'],),
    )
    assert pre_report['status'] == 'blocked'  # signoff still missing
    with pytest.raises(dpv.AttestationRefused, match='blocked'):
        dpv.issue_attestation(ctx['ctl'], 'au', pre_report, allowed_roots=(ctx['data_root'],))
    assert not (ctx['ctl'] / 'learning/v2/packs/au.verification.json').exists()

    signoff = _make_signoff(ctx['ctl'], pre_report)
    verified_report = dpv.audit_pack(
        'au',
        pack_path=ctx['pack_path'],
        allowed_dates_path=ctx['dates_path'],
        census_path=ctx['census_path'],
        census_result_path=ctx['census_result_path'],
        pit_result_path=ctx['pit_result_path'],
        control_root=ctx['ctl'],
        verifier=VERIFIER,
        signoff=signoff,
        sources=ctx['sources'],
        evidence=ctx['evidence'],
        census_builder=lambda domain, idx, src: ctx['expected_census'],
        pit_checker=lambda domain, pack: {'status': 'verified', 'verified': True},
        future_invariance_cases=inv_cases,
        allowed_roots=(ctx['data_root'],),
    )
    assert verified_report['status'] == 'diagnostic_pass'  # 只診斷：未開放簽署唔准報 verified
    assert verified_report['future_invariance']['verified'] is True
    # PR2b diagnostic-only: even a fully verified diagnostic report MUST NOT issue an attestation
    with pytest.raises(dpv.AttestationRefused, match='blocked'):
        dpv.issue_attestation(ctx['ctl'], 'au', verified_report, allowed_roots=(ctx['data_root'],))
    assert not (ctx['ctl'] / 'learning/v2/packs/au.verification.json').exists()

    # Same producer & verifier identity blocked
    self_rep = dpv.audit_pack(
        'au',
        pack_path=ctx['pack_path'],
        allowed_dates_path=ctx['dates_path'],
        census_path=ctx['census_path'],
        census_result_path=ctx['census_result_path'],
        pit_result_path=ctx['pit_result_path'],
        control_root=ctx['ctl'],
        verifier=PRODUCER,
        signoff=signoff,
        sources=ctx['sources'],
        evidence=ctx['evidence'],
        census_builder=lambda domain, idx, src: ctx['expected_census'],
        pit_checker=lambda domain, pack: {'status': 'verified', 'verified': True},
        future_invariance_cases=inv_cases,
        allowed_roots=(ctx['data_root'],),
    )
    assert self_rep['status'] == 'blocked'
    assert 'non_independent_verifier' in {b['reason'] for b in self_rep['blockers']}

    # Same signer thread_id as producer blocked
    bad_sig = _make_signoff(ctx['ctl'], pre_report, thread_id=PRODUCER['thread_id'], ts_offset=2.0)
    ok, reason, _ = dpv.verify_signoff(ctx['ctl'], pre_report, signoff=bad_sig)
    assert not ok and reason == 'signoff_same_as_producer'


def test_evidence_allowlist_symlink_and_external_offline(tmp_path, monkeypatch):
    data_root = tmp_path / 'data'
    outside = tmp_path / 'outside'
    data_root.mkdir()
    outside.mkdir()
    good = data_root / 'census.json'
    good.write_text('{}')
    ext = outside / 'secret.json'
    ext.write_text('{}')
    link = data_root / 'link.json'
    link.symlink_to(ext)

    # Valid entry
    ok, reason, _ = dpv.validate_evidence_entry(
        {'type': 'census', 'path': str(good), 'sha256': _sha_file(good)},
        allowed_roots=(data_root,),
    )
    assert ok and reason is None

    # Wrong SHA
    ok, reason, _ = dpv.validate_evidence_entry(
        {'type': 'census', 'path': str(good), 'sha256': '0' * 64},
        allowed_roots=(data_root,),
    )
    assert not ok and reason == 'evidence_sha_mismatch'

    # Outside allowed root
    ok, reason, _ = dpv.validate_evidence_entry(
        {'type': 'census', 'path': str(ext), 'sha256': _sha_file(ext)},
        allowed_roots=(data_root,),
    )
    assert not ok and reason == 'evidence_path_not_allowed'

    # Symlink rejected
    ok, reason, _ = dpv.validate_evidence_entry(
        {'type': 'census', 'path': str(link), 'sha256': _sha_file(ext)},
        allowed_roots=(data_root,),
    )
    assert not ok and reason in ('evidence_path_not_allowed', 'evidence_symlink_rejected')

    # Bad type rejected
    ok, reason, _ = dpv.validate_evidence_entry(
        {'type': 'random_file', 'path': str(good), 'sha256': _sha_file(good)},
        allowed_roots=(data_root,),
    )
    assert not ok and reason == 'evidence_type_invalid'

    # External volume offline
    fake_vol = tmp_path / 'offline_vol'
    monkeypatch.setattr(dpv, 'EXTERNAL_VOLUME', fake_vol)
    ok, reason, _ = dpv.validate_evidence_entry(
        {'type': 'census', 'path': str(fake_vol / 'WongChoi-Archive/x.json'), 'sha256': 'a' * 64},
        allowed_roots=(fake_vol / 'WongChoi-Archive',),
    )
    assert not ok and reason == 'external_volume_not_mounted'


def _make_signed_verified_au_attestation(tmp_path: Path) -> tuple[dict, dict, bytes]:
    ctx = _setup_au_pack(tmp_path)
    census_res = {
        'domain': 'au',
        'result_type': 'census_result',
        'status': 'verified',
        'verified': True,
        'reason': None,
        'pack_sha256': ctx['pack_sha'],
        'path': str(ctx['census_result_path']),
        'sha256': _sha_file(ctx['census_result_path']),
    }
    pit_res = {
        'domain': 'au',
        'result_type': 'pit_result',
        'status': 'verified',
        'verified': True,
        'reason': None,
        'pack_sha256': ctx['pack_sha'],
        'path': str(ctx['pit_result_path']),
        'sha256': _sha_file(ctx['pit_result_path']),
    }
    att = {
        'schema': dpv.PACK_SCHEMA,
        'attestation_version': dpv.ATTESTATION_VERSION,
        'verifier_version': dpv.VERIFIER_VERSION,
        'policy_sha256': dpv.policy_sha256(),
        'domain': 'au',
        'status': 'verified',
        'race_completeness': 'verified',
        'pit_provenance': 'verified',
        'blockers': [],
        'diffs': {},
        'census_result': census_res,
        'pit_result': pit_res,
        'future_invariance': None,
        'pack_path': str(ctx['pack_path']),
        'pack_sha256': ctx['pack_sha'],
        'allowed_dates_path': str(ctx['dates_path']),
        'allowed_dates_sha256': _sha_file(ctx['dates_path']),
        'census_path': str(ctx['census_path']),
        'census_sha256': _sha_file(ctx['census_path']),
        'inventory_sha256': ctx['inv']['sha256'],
        'producer': PRODUCER,
        'verifier': VERIFIER,
        'evidence': ctx['evidence'],
        'sources': ctx['sources'],
    }
    sealed = dpv.audit_result_body(att)
    att['audit_result'] = sealed
    att['audit_result_sha256'] = dpv.audit_result_sha256(sealed)
    att['signoff'] = _make_signoff(ctx['ctl'], att)
    raw = (canonical(att) + '\n').encode('utf-8')
    return ctx, att, raw


def test_publish_atomic_concurrent_and_crash(tmp_path, monkeypatch):
    # PR2c/PR2d2: no global token table and no module-level token-returning publisher builder
    assert not hasattr(dpv, '_PUBLISH_TOKENS')
    assert not hasattr(dpv, '_build_atomic_publisher')
    # Direct publish_atomic_exclusive calls MUST ALWAYS be refused
    direct_target = tmp_path / 'packs' / 'au.verification.json'
    ctx, att, raw = _make_signed_verified_au_attestation(tmp_path / 'att_ctx')
    with pytest.raises(dpv.AttestationRefused):
        dpv.publish_atomic_exclusive(direct_target, raw)
    with pytest.raises(dpv.AttestationRefused):
        dpv.publish_atomic_exclusive(direct_target, raw, _issue_token='forged-token')
    # Default closed SUPPORTED_DOMAINS refuses verified publisher entry
    with pytest.raises(dpv.AttestationRefused, match='SUPPORTED_DOMAINS'):
        dpv._publish_verified_attestation(
            direct_target, raw, domain='au', attestation=att,
            control_root=ctx['ctl'], allowed_roots=(ctx['data_root'],),
        )
    assert not direct_target.exists()
    assert not direct_target.parent.exists()

    monkeypatch.setattr(dpv.dev_pack_census, 'SUPPORTED_DOMAINS', ('au',))
    monkeypatch.setattr(dpv.dev_pack_pit, 'SUPPORTED_PIT_DOMAINS', ('au',))

    # Missing parent directory MUST fail closed without mkdir (no symlink follow)
    with pytest.raises(dpv.AttestationRefused, match='missing'):
        dpv._publish_verified_attestation(
            direct_target, raw, domain='au', attestation=att,
            control_root=ctx['ctl'], allowed_roots=(ctx['data_root'],),
        )
    assert not direct_target.parent.exists()

    # Missing lock directory MUST fail closed without mkdir
    direct_target.parent.mkdir()
    missing_lock = tmp_path / 'missing_lock_dir' / 'x.lock'
    with pytest.raises(dpv.AttestationRefused, match='lock directory missing'):
        dpv._publish_verified_attestation(
            direct_target, raw, domain='au', attestation=att,
            control_root=ctx['ctl'], allowed_roots=(ctx['data_root'],), lock_path=missing_lock,
        )
    assert not missing_lock.parent.exists()
    assert not direct_target.exists()

    # Symlink parent directory rejected
    real_parent = tmp_path / 'real_pub'
    real_parent.mkdir()
    sym_parent = tmp_path / 'sym_pub'
    sym_parent.symlink_to(real_parent)
    with pytest.raises(dpv.AttestationCollision, match='symlink'):
        dpv._publish_verified_attestation(
            sym_parent / 'au.verification.json', raw, domain='au', attestation=att,
            control_root=ctx['ctl'], allowed_roots=(ctx['data_root'],),
        )

    # Concurrent identical writers with pre-existing dir: exactly one publishes, rest see exists_identical
    def _publish_verified(_):
        return dpv._publish_verified_attestation(
            direct_target, raw, domain='au', attestation=att,
            control_root=ctx['ctl'], allowed_roots=(ctx['data_root'],),
        )

    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        states = list(pool.map(_publish_verified, range(6)))
    assert states.count('published') == 1
    assert states.count('exists_identical') == 5
    assert direct_target.is_file() and not os.access(direct_target, os.W_OK)

    # Mid-write crash leaves no target and cleans up tmp
    target2 = tmp_path / 'packs2' / 'au.verification.json'
    target2.parent.mkdir()

    def boom(label):
        if label == 'after_tmp_fsync':
            raise RuntimeError('simulated crash')

    monkeypatch.setattr(dpv, '_crash_point', boom)
    with pytest.raises(RuntimeError, match='simulated crash'):
        dpv._publish_verified_attestation(
            target2, raw, domain='au', attestation=att,
            control_root=ctx['ctl'], allowed_roots=(ctx['data_root'],),
        )
    assert not target2.exists()
    assert not list(target2.parent.glob('.*.tmp.*'))

    # Recovery retry succeeds cleanly
    monkeypatch.setattr(dpv, '_crash_point', lambda label: None)
    state = dpv._publish_verified_attestation(
        target2, raw, domain='au', attestation=att,
        control_root=ctx['ctl'], allowed_roots=(ctx['data_root'],),
    )
    assert state == 'published' and target2.is_file()

@pytest.mark.parametrize('model,accepted', [
    ('gpt-6.2-sol', True), ('gpt-6.2-astra', True),
    ('gpt-5-terra', False), ('gemini-helium', False), ('gemini-hydrogen', False),
])
def test_signoff_review_model_allowlist(tmp_path, model, accepted):
    att = {'producer': PRODUCER, 'verifier': VERIFIER}
    signoff = _make_signoff(tmp_path, att, model=model)
    ok, reason, _ = dpv.verify_signoff(tmp_path, att, signoff)
    assert ok is accepted
    if not accepted:
        assert reason == 'signoff_provenance_invalid'


def test_attestation_rejects_stale_policy():
    att = {'attestation_version': dpv.ATTESTATION_VERSION,
           'verifier_version': dpv.VERIFIER_VERSION, 'policy_sha256': '0' * 64}
    assert dpv.policy_sha256() != att['policy_sha256']
    ok, reason, _ = dpv.verify_attestation_fields(att, domain='au')
    assert not ok and reason == 'policy_sha256_mismatch'


def test_attack_signoff_reused_after_unsupported_to_verified(tmp_path):
    """Attack 1: signoff over a blocked/unsupported audit must become invalid if flipped to verified."""
    ctx = _setup_au_pack(tmp_path)
    unsup_report = dpv.audit_pack(
        'au',
        pack_path=ctx['pack_path'],
        allowed_dates_path=ctx['dates_path'],
        census_path=ctx['census_path'],
        census_result_path=ctx['census_result_path'],
        pit_result_path=ctx['pit_result_path'],
        control_root=ctx['ctl'],
        verifier=VERIFIER,
        sources=ctx['sources'],
        evidence=ctx['evidence'],
        allowed_roots=(ctx['data_root'],),
    )
    assert unsup_report['status'] == 'blocked'
    unsup_sig = _make_signoff(ctx['ctl'], unsup_report, thread_id='thread-unsup-1', ts_offset=10.0)

    # Flip top-level fields only without updating sealed audit_result
    forged_top = dict(
        unsup_report,
        status='verified',
        race_completeness='verified',
        pit_provenance='verified',
        blockers=[],
        census_result={'domain': 'au', 'result_type': 'census_result', 'status': 'verified', 'verified': True, 'reason': None, 'pack_sha256': ctx['pack_sha']},
        pit_result={'domain': 'au', 'result_type': 'pit_result', 'status': 'verified', 'verified': True, 'reason': None, 'pack_sha256': ctx['pack_sha']},
        signoff=unsup_sig,
    )
    ok, reason, _ = dpv.verify_signoff(ctx['ctl'], forged_top, allow_signoff_blockers=False)
    assert not ok and reason == 'audit_result_mismatch'
    with pytest.raises(dpv.AttestationRefused):
        dpv.issue_attestation(ctx['ctl'], 'au', forged_top, allowed_roots=(ctx['data_root'],))

    # Flip both top-level AND sealed audit_result + recompute audit_result_sha256
    forged_both = dict(forged_top)
    forged_both['audit_result'] = dpv.audit_result_body(forged_both)
    forged_both['audit_result_sha256'] = dpv.audit_result_sha256(forged_both['audit_result'])
    ok2, reason2, _ = dpv.verify_signoff(ctx['ctl'], forged_both, allow_signoff_blockers=False)
    assert not ok2 and reason2 == 'signoff_provenance_invalid'
    with pytest.raises(dpv.AttestationRefused):
        dpv.issue_attestation(ctx['ctl'], 'au', forged_both, allowed_roots=(ctx['data_root'],))

    # Reusing the blocked signoff on a genuinely verified audit_pack run must still fail
    reused = dpv.audit_pack(
        'au',
        pack_path=ctx['pack_path'],
        allowed_dates_path=ctx['dates_path'],
        census_path=ctx['census_path'],
        census_result_path=ctx['census_result_path'],
        pit_result_path=ctx['pit_result_path'],
        control_root=ctx['ctl'],
        verifier=VERIFIER,
        signoff=unsup_sig,
        sources=ctx['sources'],
        evidence=ctx['evidence'],
        census_builder=lambda domain, idx, src: ctx['expected_census'],
        pit_checker=lambda domain, pack: {'status': 'verified', 'verified': True},
        allowed_roots=(ctx['data_root'],),
    )
    assert reused['status'] == 'blocked'
    assert 'signoff_provenance_invalid' in {b['reason'] for b in reused['blockers']}


def test_attack_symlink_root_and_alias_rejected(tmp_path):
    """Attack 3: symlinked root, symlink parent alias, and symlink pointing to root must be rejected."""
    outside = tmp_path / 'outside'
    outside.mkdir()
    secret = outside / 'secret.json'
    secret.write_text('{}')

    root_link = tmp_path / 'root_link'
    root_link.symlink_to(outside)

    # Path through symlinked root
    ok, reason = dpv.validate_allowed_path(str(root_link / 'secret.json'), allowed_roots=(root_link,))
    assert not ok and reason == 'evidence_symlink_rejected'

    # Direct path to outside when only symlinked root is whitelisted
    ok, reason = dpv.validate_allowed_path(str(secret), allowed_roots=(root_link,))
    assert not ok and reason == 'evidence_symlink_rejected'

    # Evidence entry through symlinked root
    ok, reason, _ = dpv.validate_evidence_entry(
        {'type': 'census', 'path': str(root_link / 'secret.json'), 'sha256': _sha_file(secret)},
        allowed_roots=(root_link,),
    )
    assert not ok and reason == 'evidence_symlink_rejected'

    # Symlinked parent alias pointing at real parent of allowed root
    real_parent = tmp_path / 'real_parent'
    data_dir = real_parent / 'data'
    data_dir.mkdir(parents=True)
    good = data_dir / 'census.json'
    good.write_text('{}')
    evil_parent = tmp_path / 'evil_parent'
    evil_parent.symlink_to(real_parent)
    ok, reason = dpv.validate_allowed_path(str(evil_parent / 'data' / 'census.json'), allowed_roots=(data_dir,))
    assert not ok and reason == 'evidence_symlink_rejected'

    # Symlink inside root pointing back to root itself
    self_link = data_dir / 'self_link'
    self_link.symlink_to(data_dir)
    ok, reason = dpv.validate_allowed_path(str(self_link / 'census.json'), allowed_roots=(data_dir,))
    assert not ok and reason == 'evidence_symlink_rejected'

    # Real non-symlink file under real root still succeeds
    ok, reason = dpv.validate_allowed_path(str(good), allowed_roots=(data_dir,))
    assert ok and reason is None


def test_issue_attestation_blocked_for_unimplemented_and_unsigned_domains(tmp_path, monkeypatch):
    """PR2c diagnostic-only: SUPPORTED_* are empty; DIAGNOSTIC_DOMAINS = {'au', 'hkjc'}; signing ALWAYS blocked."""
    assert dpv.dev_pack_census.SUPPORTED_DOMAINS == ()
    assert dpv.dev_pack_pit.SUPPORTED_PIT_DOMAINS == ()
    assert dpv.dev_pack_census.DIAGNOSTIC_DOMAINS == frozenset({'au', 'hkjc'})
    assert dpv.dev_pack_pit.DIAGNOSTIC_PIT_DOMAINS == frozenset({'au'})

    ctx = _setup_au_pack(tmp_path)
    verified_report = _build_verified_au_report(ctx)
    assert verified_report['status'] == 'diagnostic_pass'  # 只診斷：未開放簽署唔准報 verified

    # ALL domains (including 'au') MUST be refused unconditionally
    for domain in ('au', 'hkjc', 'nba', 'tennis', 'unknown'):
        rep = dict(verified_report, domain=domain)
        with pytest.raises(dpv.AttestationRefused, match='blocked'):
            dpv.issue_attestation(ctx['ctl'], domain, rep, allowed_roots=(ctx['data_root'],))
        assert not (ctx['ctl'] / 'learning' / 'v2' / 'packs' / f'{domain}.verification.json').exists()
    assert not (ctx['ctl'] / 'learning' / 'v2' / 'packs').exists()

    # Even if SUPPORTED_* were monkeypatched open, PR2b diagnostic-only issue_attestation still refuses
    monkeypatch.setattr(dpv.dev_pack_census, 'SUPPORTED_DOMAINS', ('au',))
    monkeypatch.setattr(dpv.dev_pack_pit, 'SUPPORTED_PIT_DOMAINS', ('au',))
    with pytest.raises(dpv.AttestationRefused, match='blocked'):
        dpv.issue_attestation(ctx['ctl'], 'au', verified_report, allowed_roots=(ctx['data_root'],))
    assert not (ctx['ctl'] / 'learning' / 'v2' / 'packs').exists()


def test_attack_symlink_root_and_subdir_listed_together(tmp_path):
    """Astra attack: whitelisting a symlink root alongside its subdirectory must fail closed."""
    outside = tmp_path / 'outside'
    sub = outside / 'sub'
    sub.mkdir(parents=True)
    secret = sub / 'secret.json'
    secret.write_text('{}')

    good_dir = tmp_path / 'good'
    good_sub = good_dir / 'sub'
    good_sub.mkdir(parents=True)
    good_file = good_sub / 'ok.json'
    good_file.write_text('{}')

    root_link = tmp_path / 'root_link'
    root_link.symlink_to(outside)

    # Whitelist lists both symlink root and its subdirectory
    ok, reason = dpv.validate_allowed_path(
        str(root_link / 'sub' / 'secret.json'),
        allowed_roots=(root_link, root_link / 'sub'),
    )
    assert not ok and reason == 'evidence_symlink_rejected'

    # Direct real path under target is also rejected while symlink root + subdir are listed
    ok, reason = dpv.validate_allowed_path(
        str(secret),
        allowed_roots=(root_link, root_link / 'sub'),
    )
    assert not ok and reason == 'evidence_symlink_rejected'

    # Evidence entry via symlink root + subdir rejected
    ok, reason, _ = dpv.validate_evidence_entry(
        {'type': 'census', 'path': str(root_link / 'sub' / 'secret.json'), 'sha256': _sha_file(secret)},
        allowed_roots=(root_link, root_link / 'sub'),
    )
    assert not ok and reason == 'evidence_symlink_rejected'

    # Symlink subdirectory listed alone
    ok, reason = dpv.validate_allowed_path(
        str(root_link / 'sub' / 'secret.json'),
        allowed_roots=(root_link / 'sub',),
    )
    assert not ok and reason == 'evidence_symlink_rejected'

    # Real root + symlink subdir overlapping after realpath
    ok, reason = dpv.validate_allowed_path(
        str(secret),
        allowed_roots=(outside, root_link / 'sub'),
    )
    assert not ok and reason == 'evidence_symlink_rejected'

    # Unrelated real root is also rejected if any whitelisted root is a symlink
    ok, reason = dpv.validate_allowed_path(
        str(good_file),
        allowed_roots=(good_dir, root_link),
    )
    assert not ok and reason == 'evidence_symlink_rejected'

    # Real non-symlink parent + child roots (like DATA_ROOT + TENNIS_ANALYSIS) remain valid
    ok, reason = dpv.validate_allowed_path(
        str(good_file),
        allowed_roots=(good_dir, good_sub),
    )
    assert ok and reason is None


def test_result_artifact_pack_sha_binding_and_missing_file_refused(tmp_path):
    """PR2b fixes: result files must exist, match result_type, and bind to pack_sha256."""
    ctx = _setup_au_pack(tmp_path)
    inv_cases = _au_future_invariance_cases(ctx['data_root'] / 'prod_inv')

    # 1. Missing real result files: verify_result_artifact(require_file=True) rejects; issue_attestation refused
    no_file_pre = dpv.audit_pack(
        'au',
        pack_path=ctx['pack_path'],
        allowed_dates_path=ctx['dates_path'],
        census_path=ctx['census_path'],
        control_root=ctx['ctl'],
        verifier=VERIFIER,
        sources=ctx['sources'],
        evidence=ctx['evidence'],
        census_builder=lambda domain, idx, src: ctx['expected_census'],
        pit_checker=lambda domain, pack: {'status': 'verified', 'verified': True},
        future_invariance_cases=inv_cases,
        allowed_roots=(ctx['data_root'],),
    )
    ok_nf, reason_nf, _ = dpv.verify_result_artifact(
        no_file_pre, 'census_result', 'census', domain='au', allowed_roots=(ctx['data_root'],), require_file=True,
    )
    assert not ok_nf and reason_nf == 'census_result_path_missing'
    with pytest.raises(dpv.AttestationRefused, match='blocked'):
        dpv.issue_attestation(ctx['ctl'], 'au', no_file_pre, allowed_roots=(ctx['data_root'],))
    assert not (ctx['ctl'] / 'learning' / 'v2' / 'packs' / 'au.verification.json').exists()

    # 2. Cross-pack reuse: census_result.json bound to another pack_sha256 MUST fail
    other_census_res = ctx['data_root'] / 'other_census_result.json'
    other_census_res.write_text(json.dumps({
        'domain': 'au', 'result_type': 'census_result', 'status': 'verified', 'verified': True, 'pack_sha256': '9' * 64,
    }))
    ev_other = [
        ctx['evidence'][0],
        {'type': 'census', 'path': str(other_census_res), 'sha256': _sha_file(other_census_res)},
        ctx['evidence'][2],
    ]
    cross_rep = dpv.audit_pack(
        'au',
        pack_path=ctx['pack_path'],
        allowed_dates_path=ctx['dates_path'],
        census_path=ctx['census_path'],
        census_result_path=other_census_res,
        pit_result_path=ctx['pit_result_path'],
        control_root=ctx['ctl'],
        verifier=VERIFIER,
        sources=ctx['sources'],
        evidence=ev_other,
        census_builder=lambda domain, idx, src: ctx['expected_census'],
        pit_checker=lambda domain, pack: {'status': 'verified', 'verified': True},
        future_invariance_cases=inv_cases,
        allowed_roots=(ctx['data_root'],),
    )
    assert cross_rep['status'] == 'blocked'
    assert 'census_result_pack_sha_mismatch' in {b['reason'] for b in cross_rep['blockers']}

    # 3. Same JSON CANNOT impersonate both census_result and pit_result (result_type check)
    impersonate_att = {
        'pack_sha256': ctx['pack_sha'],
        'pit_result': {
            'domain': 'au', 'result_type': 'pit_result', 'status': 'verified', 'verified': True,
            'pack_sha256': ctx['pack_sha'],
            'path': str(ctx['census_result_path']),
            'sha256': _sha_file(ctx['census_result_path']),
        },
        'evidence': [{'type': 'pit_lineage', 'path': str(ctx['census_result_path']), 'sha256': _sha_file(ctx['census_result_path'])}],
    }
    ok_imp, reason_imp, _ = dpv.verify_result_artifact(
        impersonate_att, 'pit_result', 'pit_lineage', domain='au', allowed_roots=(ctx['data_root'],), require_file=True,
    )
    assert not ok_imp and reason_imp == 'pit_result_type_mismatch'

    imp_rep = dpv.audit_pack(
        'au',
        pack_path=ctx['pack_path'],
        allowed_dates_path=ctx['dates_path'],
        census_path=ctx['census_path'],
        census_result_path=ctx['census_result_path'],
        pit_result_path=ctx['census_result_path'],
        control_root=ctx['ctl'],
        verifier=VERIFIER,
        sources=ctx['sources'],
        evidence=[
            ctx['evidence'][0],
            ctx['evidence'][1],
            {'type': 'pit_lineage', 'path': str(ctx['census_result_path']), 'sha256': _sha_file(ctx['census_result_path'])},
        ],
        census_builder=lambda domain, idx, src: ctx['expected_census'],
        pit_checker=lambda domain, pack: {'status': 'verified', 'verified': True},
        future_invariance_cases=inv_cases,
        allowed_roots=(ctx['data_root'],),
    )
    assert imp_rep['status'] == 'blocked'
    assert 'pit_result_type_mismatch' in {b['reason'] for b in imp_rep['blockers']}

    # 4. Direct verify_result_artifact() rejects missing result_type and missing pack_sha256
    no_type_res = ctx['data_root'] / 'no_type_result.json'
    no_type_res.write_text(json.dumps({'domain': 'au', 'status': 'verified', 'verified': True, 'pack_sha256': ctx['pack_sha']}))
    no_type_att = {
        'pack_sha256': ctx['pack_sha'],
        'census_result': {
            'domain': 'au', 'result_type': 'census_result', 'status': 'verified', 'verified': True,
            'pack_sha256': ctx['pack_sha'], 'path': str(no_type_res), 'sha256': _sha_file(no_type_res),
        },
        'evidence': [{'type': 'census', 'path': str(no_type_res), 'sha256': _sha_file(no_type_res)}],
    }
    ok_nt, reason_nt, _ = dpv.verify_result_artifact(
        no_type_att, 'census_result', 'census', domain='au', allowed_roots=(ctx['data_root'],), require_file=True,
    )
    assert not ok_nt and reason_nt == 'census_result_type_mismatch'

    no_sha_res = ctx['data_root'] / 'no_sha_result.json'
    no_sha_res.write_text(json.dumps({'domain': 'au', 'result_type': 'census_result', 'status': 'verified', 'verified': True}))
    fake_att = {
        'pack_sha256': ctx['pack_sha'],
        'census_result': {
            'domain': 'au', 'result_type': 'census_result', 'status': 'verified', 'verified': True,
            'pack_sha256': ctx['pack_sha'], 'path': str(no_sha_res), 'sha256': _sha_file(no_sha_res),
        },
        'evidence': [{'type': 'census', 'path': str(no_sha_res), 'sha256': _sha_file(no_sha_res)}],
    }
    ok, reason, _ = dpv.verify_result_artifact(
        fake_att, 'census_result', 'census', domain='au', allowed_roots=(ctx['data_root'],), require_file=True,
    )
    assert not ok and reason == 'census_result_pack_sha_mismatch'


def test_open_regular_nofollow_rejects_symlink_parent(tmp_path):
    """PR2b TOCTOU fix: dir_fd + O_NOFOLLOW traversal rejects symlinked parent directories."""
    import errno

    real_dir = tmp_path / 'real'
    real_dir.mkdir()
    secret = real_dir / 'file.json'
    secret.write_text('{}')
    allowed_root = tmp_path / 'root'
    allowed_root.mkdir()
    link_parent = allowed_root / 'sub'
    link_parent.symlink_to(real_dir)

    with pytest.raises(OSError) as exc_info:
        dpv._open_regular_nofollow(link_parent / 'file.json', root=allowed_root)
    assert exc_info.value.errno in (errno.ELOOP, errno.ENOTDIR)  # macOS O_DIRECTORY|O_NOFOLLOW 報 ENOTDIR


    # Symlink parent directory on census reader MUST fail closed
    real_sub = tmp_path / 'real_census_sub'
    real_sub.mkdir()
    target_f = real_sub / 'data.bin'
    target_f.write_bytes(b'secret')
    link_sub = tmp_path / 'link_census_sub'
    link_sub.symlink_to(real_sub)
    with pytest.raises(OSError):
        dev_pack_census._read_regular_bytes(link_sub / 'data.bin')


def _build_au_offline_sources(tmp_path: Path, *, csv_rows: str | None = None,
                              pred_horses: list[str] | None = None,
                              excluded_races: list[dict] | None = None,
                              extra_result_html: str = ''):
    cal_dir = tmp_path / 'ra_cal'
    cal_dir.mkdir(parents=True, exist_ok=True)
    states = ('NSW', 'VIC', 'QLD', 'WA', 'SA', 'TAS', 'ACT', 'NT')
    ra_calendars = {}
    for st in states:
        p = cal_dir / f'{st}.html'
        if st == 'NSW':
            p.write_text(
                '<html><body>'
                '<a href="/FreeFields/Acceptances.aspx?Key=2026Aug05,NSW,Royal%20Randwick">Royal Randwick</a>'
                '</body></html>',
                encoding='utf-8',
            )
        else:
            p.write_text('<html><body>no meetings</body></html>', encoding='utf-8')
        ra_calendars[st] = str(p)

    acc_path = tmp_path / 'acceptances.html'
    acc_path.write_text(
        '<html><body><table>'
        '<tr><td colspan="4">Race 1 - 12:30PM Maiden Plate</td></tr>'
        '<tr><th>No</th><th>Horse</th><th>Barrier</th><th>Hcp Rating</th></tr>'
        '<tr><td>1</td><td>Alpha Star</td><td>1</td><td>65</td></tr>'
        '<tr><td>2</td><td>Beta Moon</td><td>2</td><td>62</td></tr>'
        '</table></body></html>',
        encoding='utf-8',
    )

    res_path = tmp_path / 'results.html'
    res_path.write_text(
        '<html><head><title>Racing Australia - Results</title></head><body>'
        '<h1>Royal Randwick 05 August 2026</h1>'
        '<table>'
        '<tr><td colspan="4">Race 1 - 12:30PM Maiden Plate</td></tr>'
        '<tr><td><span class="Finish">1</span></td><td>0.5L</td><td>1</td><td class="horse">Alpha Star</td></tr>'
        '<tr><td><span class="Finish">2</span></td><td>1.0L</td><td>2</td><td class="horse">Beta Moon</td></tr>'
        f'{extra_result_html}'
        '</table></body></html>',
        encoding='utf-8',
    )

    csv_path = tmp_path / 'AU_Historical_Raw_Race_Results.csv'
    default_csv = (
        'Date,Track,Race,Distance,Condition,Pos,Horse,Barrier,Weight,Jockey,Trainer,Margin,SP,Time,Time_Source\n'
        '2026-08-05,Randwick,1,1200,Good 4,1,Alpha Star,1,58,J1,T1,0,3.0,70.0,official\n'
        '2026-08-05,Randwick,1,1200,Good 4,2,Beta Moon,2,57,J2,T2,0.5,4.0,70.1,official\n'
    )
    csv_path.write_text(csv_rows if csv_rows is not None else default_csv, encoding='utf-8')

    pred_path = tmp_path / '2026-08-05_sealed_pred.json'
    pred_path.write_text(json.dumps({
        'date': '2026-08-05',
        'venue': 'Randwick',
        'races': [{'race': 1, 'horses': pred_horses if pred_horses is not None else ['Alpha Star', 'Beta Moon']}],
    }), encoding='utf-8')
    manifest_path = tmp_path / '2026-08-05_manifest.json'
    manifest_path.write_text(json.dumps({
        'meeting_date': '2026-08-05',
        'files': [{'path': pred_path.name, 'sha256': _sha_file(pred_path)}],
    }), encoding='utf-8')

    sources = {
        'ra_calendars': ra_calendars,
        'ra_acceptances': [{'date': '2026-08-05', 'venue': 'Randwick', 'path': str(acc_path)}],
        'ra_results': [{'date': '2026-08-05', 'venue': 'Randwick', 'path': str(res_path)}],
        'historical_results_csv': str(csv_path),
        'sealed_predictions': [{
            'date': '2026-08-05',
            'venue': 'Randwick',
            'path': str(pred_path),
            'manifest_path': str(manifest_path),
        }],
    }
    if excluded_races is not None:
        sources['excluded_races'] = excluded_races
    return sources


def test_au_expected_census_offline_sources_and_diagnostics(tmp_path, monkeypatch):
    """PR2b/PR2c AU census: requires independent pre-day calendar witness; catches missing days, out-of-dev & pack JSON."""
    wit_log = tmp_path / 'witness_chain.jsonl'
    wit_log.write_text('witness\n', encoding='utf-8')
    wit_sha = _sha_file(wit_log)
    cal_witness = lambda _st, _d, _sha: {
        'observed_at': '2026-08-04T23:00:00+00:00',
        'source_path': str(wit_log),
        'source_sha256': wit_sha,
        'witness_id': 'snapshot-observer',
    }

    # Complete matching offline fixture WITH independent pre-day calendar witness
    sources = _build_au_offline_sources(tmp_path / 'ok')
    sources_witnessed = dict(sources, ra_calendar_witness=cal_witness)
    res = dev_pack_census.build_expected_census('au', {'dates': ['2026-08-05']}, sources_witnessed)
    assert res['status'] == 'verified' and res['verified'] is True
    assert res['result_type'] == 'census_result'
    assert res['ra_calendar_provenance'] == 'witnessed'
    assert res['races'] == [['2026-08-05', 'Royal Randwick', '1']]
    assert res['allowed_dates'] == ['2026-08-05']
    assert res['missing_days'] == []
    assert res['participants'] == {'2026-08-05|Royal Randwick|1': ['alphastar', 'betamoon']}
    assert res['per_day']['2026-08-05']['counts']['ra_results'] == 1

    # Without witness (even with self-declared ra_calendar_is_live=False), MUST stay blocked
    unwitnessed = dict(sources, ra_calendar_is_live=False)
    res_unw = dev_pack_census.build_expected_census('au', {'dates': ['2026-08-05']}, unwitnessed)
    assert not res_unw['verified'] and 'ra_calendar_provenance_unverified' in res_unw['blockers']
    assert res_unw['ra_calendar_provenance'] == 'unverified_no_independent_witness'
    # Diagnostics are still populated
    assert res_unw['per_day']['2026-08-05']['counts']['ra_results'] == 1

    # Post-day calendar witness blocked
    late_cal_src = dict(sources, ra_calendar_witness=lambda _st, _d, _sha: {
        'observed_at': '2026-08-06T00:00:00+00:00',
        'source_path': str(wit_log),
        'source_sha256': wit_sha,
    })
    res_late_cal = dev_pack_census.build_expected_census('au', {'dates': ['2026-08-05']}, late_cal_src)
    assert not res_late_cal['verified'] and 'ra_calendar_provenance_unverified' in res_late_cal['blockers']

    # Same-day calendar witness MUST also be blocked (strictly < racing day)
    same_day_src = dict(sources, ra_calendar_witness=lambda _st, _d, _sha: {
        'observed_at': '2026-08-05T00:00:00+00:00',
        'source_path': str(wit_log),
        'source_sha256': wit_sha,
    })
    res_same_day = dev_pack_census.build_expected_census('au', {'dates': ['2026-08-05']}, same_day_src)
    assert not res_same_day['verified'] and 'ra_calendar_provenance_unverified' in res_same_day['blockers']
    assert any(c.get('kind') == 'ra_calendar_observed_not_before_day' for c in res_same_day['conflicts'])

    # Missing source blocks
    incomplete = dict(sources_witnessed)
    del incomplete['historical_results_csv']
    res_inc = dev_pack_census.build_expected_census('au', {'dates': ['2026-08-05']}, incomplete)
    assert not res_inc['verified'] and res_inc['reason'] == 'au_sources_incomplete'
    assert 'historical_results_csv' in res_inc['missing_sources']

    # Rolling live calendar rejected
    live_src = dict(sources_witnessed, ra_calendar_is_live=True)
    res_live = dev_pack_census.build_expected_census('au', {'dates': ['2026-08-05']}, live_src)
    assert not res_live['verified'] and res_live['reason'] == 'ra_live_calendar_insufficient'

    # Date outside AU dev bounds rejected (never reads holdout dates)
    res_oos = dev_pack_census.build_expected_census('au', {'dates': ['2026-12-01']}, sources_witnessed)
    assert not res_oos['verified'] and res_oos['reason'] == 'dev_dates_outside_au_dev'

    # Astra C582-590 counterexample: omitting an entire day (0 meetings + 0 races) MUST block with missing_day
    res_miss_day = dev_pack_census.build_expected_census(
        'au', {'dates': ['2026-08-05', '2026-08-06']}, sources_witnessed,
    )
    assert not res_miss_day['verified'] and res_miss_day['status'] == 'blocked'
    assert res_miss_day['missing_days'] == ['2026-08-06']
    assert 'missing_day' in res_miss_day['blockers']
    assert res_miss_day['per_day']['2026-08-06']['missing_day'] is True

    # Missing race in CSV triggers source_conflict with per-day diagnostic
    header_only_csv = (
        'Date,Track,Race,Distance,Condition,Pos,Horse,Barrier,Weight,Jockey,Trainer,Margin,SP,Time,Time_Source\n'
    )
    src_miss = _build_au_offline_sources(tmp_path / 'miss_csv', csv_rows=header_only_csv)
    src_miss['ra_calendar_witness'] = cal_witness
    res_miss = dev_pack_census.build_expected_census('au', {'dates': ['2026-08-05']}, src_miss)
    assert not res_miss['verified'] and res_miss['reason'] == 'source_conflict'
    assert res_miss['per_day']['2026-08-05']['missing_in_source']['historical_results_csv'] == [
        ['2026-08-05', 'Royal Randwick', '1'],
    ]

    # Astra C424-437: out-of-dev CSV row (2026-12-01) is skipped before parsing trailing columns
    csv_with_holdout = (
        'Date,Track,Race,Distance,Condition,Pos,Horse,Barrier,Weight,Jockey,Trainer,Margin,SP,Time,Time_Source\n'
        '2026-08-05,Randwick,1,1200,Good 4,1,Alpha Star,1,58,J1,T1,0,3.0,70.0,official\n'
        '2026-08-05,Randwick,1,1200,Good 4,2,Beta Moon,2,57,J2,T2,0.5,4.0,70.1,official\n'
        '2026-12-01,\xff\xfeCORRUPT_HOLDOUT_BYTES\n'
    )
    csv_holdout_path = tmp_path / 'ok' / 'holdout_mixed.csv'
    csv_holdout_path.write_bytes(csv_with_holdout.encode('latin-1'))
    src_csv_h = dict(sources_witnessed, historical_results_csv=str(csv_holdout_path))
    res_csv_h = dev_pack_census.build_expected_census('au', {'dates': ['2026-08-05']}, src_csv_h)
    assert res_csv_h['verified'] is True
    csv_dig = next(s for s in res_csv_h['sources'] if s['kind'] == 'historical_results_csv_dev_slice')
    assert csv_dig['skipped_outside_dev_rows'] == 1

    # Astra C471-500: out-of-dev sealed_predictions file is NEVER opened
    missing_holdout_pred = tmp_path / 'never_read_2026-12-01.json'
    src_pred_h = dict(
        sources_witnessed,
        sealed_predictions=list(sources_witnessed['sealed_predictions']) + [
            {'date': '2026-12-01', 'venue': 'Randwick', 'path': str(missing_holdout_pred)},
        ],
    )
    res_pred_h = dev_pack_census.build_expected_census('au', {'dates': ['2026-08-05']}, src_pred_h)
    assert not res_pred_h['verified']
    assert any(c.get('kind') == 'date_outside_au_dev' and c.get('date') == '2026-12-01' for c in res_pred_h['conflicts'])
    assert not any(e.get('path') == str(missing_holdout_pred) for e in res_pred_h['source_errors'])

    # Astra C471-500: sealed_predictions JSON containing pack 'records' is rejected (circular self-cert)
    fake_pack_pred = tmp_path / '2026-08-05_fake_pack_pred.json'
    fake_pack_pred.write_text(json.dumps({
        'domain': 'au',
        'date': '2026-08-05',
        'records': [{'date': '2026-08-05', 'meeting': 'Randwick', 'race': 1, 'rows': []}],
    }), encoding='utf-8')
    src_circ = dict(
        sources_witnessed,
        sealed_predictions=[{'date': '2026-08-05', 'venue': 'Randwick', 'path': str(fake_pack_pred)}],
    )
    res_circ = dev_pack_census.build_expected_census('au', {'dates': ['2026-08-05']}, src_circ)
    assert not res_circ['verified'] and 'circular_pack_input_rejected' in res_circ['blockers']

    # Duplicate CSV row triggers duplicate_race
    dup_csv = (
        'Date,Track,Race,Distance,Condition,Pos,Horse,Barrier,Weight,Jockey,Trainer,Margin,SP,Time,Time_Source\n'
        '2026-08-05,Randwick,1,1200,Good 4,1,Alpha Star,1,58,J1,T1,0,3.0,70.0,official\n'
        '2026-08-05,Randwick,1,1200,Good 4,1,Alpha Star,1,58,J1,T1,0,3.0,70.0,official\n'
        '2026-08-05,Randwick,1,1200,Good 4,2,Beta Moon,2,57,J2,T2,0.5,4.0,70.1,official\n'
    )
    src_dup = _build_au_offline_sources(tmp_path / 'dup_csv', csv_rows=dup_csv)
    src_dup['ra_calendar_witness'] = cal_witness
    res_dup = dev_pack_census.build_expected_census('au', {'dates': ['2026-08-05']}, src_dup)
    assert not res_dup['verified'] and 'duplicate_race' in res_dup['blockers']

    # Invalid official race recorded as exclusion
    bad_race_html = (
        '<tr><td colspan="4">Race 2 - 1:05PM Abandoned</td></tr>'
        '<tr><td><span class="Finish">FF</span></td><td>-</td><td>1</td><td class="horse">Gamma</td></tr>'
    )
    src_excl = _build_au_offline_sources(tmp_path / 'excl', extra_result_html=bad_race_html)
    src_excl['ra_calendar_witness'] = cal_witness
    res_excl = dev_pack_census.build_expected_census('au', {'dates': ['2026-08-05']}, src_excl)
    assert res_excl['verified'] is True
    assert any(e['reason'] == 'ra_result_invalid' and e['race'] == '2' for e in res_excl['exclusions'])

    # External archive volume offline blocks cleanly
    fake_vol = tmp_path / 'offline_vol'
    monkeypatch.setattr(dev_pack_census, 'EXTERNAL_VOLUME', fake_vol)
    off_src = dict(sources_witnessed, historical_results_csv=str(fake_vol / 'WongChoi-Archive/AU_Historical_Raw_Race_Results.csv'))
    res_off = dev_pack_census.build_expected_census('au', {'dates': ['2026-08-05']}, off_src)
    assert not res_off['verified'] and 'external_volume_not_mounted' in res_off['blockers']


def test_audit_pack_accepts_mapping_sources_and_integrates_future_invariance(tmp_path):
    """Astra 3 & 5: audit_pack accepts Mapping sources without false sources_missing and runs 4 AU leak checks."""
    ctx = _setup_au_pack(tmp_path)
    src_map = _build_au_offline_sources(tmp_path / 'src')
    src_map['excluded_races'] = []  # optional empty list must not cause sources_missing

    # Without future_invariance_cases -> blocked with missing_au_leak_check, NOT sources_missing
    rep_no_inv = dpv.audit_pack(
        'au',
        pack_path=ctx['pack_path'],
        allowed_dates_path=ctx['dates_path'],
        census_path=ctx['census_path'],
        census_result_path=ctx['census_result_path'],
        pit_result_path=ctx['pit_result_path'],
        control_root=ctx['ctl'],
        verifier=VERIFIER,
        sources=src_map,
        evidence=ctx['evidence'],
        census_builder=lambda domain, idx, src: ctx['expected_census'],
        pit_checker=lambda domain, pack: {'status': 'verified', 'verified': True},
        allowed_roots=(ctx['data_root'],),
    )
    blocker_reasons = {b['reason'] for b in rep_no_inv['blockers']}
    assert 'sources_missing' not in blocker_reasons
    assert 'missing_au_leak_check' in blocker_reasons
    assert rep_no_inv['future_invariance']['status'] == 'blocked'
    source_names = {s['name'] for s in rep_no_inv['sources']}
    assert set(dev_pack_census.AU_REQUIRED_SOURCES).issubset(source_names)

    # With all 4 real production future_invariance_cases + leak probes -> verified inside audit report
    rep_with_inv = dpv.audit_pack(
        'au',
        pack_path=ctx['pack_path'],
        allowed_dates_path=ctx['dates_path'],
        census_path=ctx['census_path'],
        census_result_path=ctx['census_result_path'],
        pit_result_path=ctx['pit_result_path'],
        control_root=ctx['ctl'],
        verifier=VERIFIER,
        sources=src_map,
        evidence=ctx['evidence'],
        census_builder=lambda domain, idx, src: ctx['expected_census'],
        pit_checker=lambda domain, pack: {'status': 'verified', 'verified': True},
        future_invariance_cases=_au_future_invariance_cases(tmp_path / 'prod_inv'),
        allowed_roots=(ctx['data_root'],),
    )
    assert rep_with_inv['future_invariance']['verified'] is True
    assert 'sources_missing' not in {b['reason'] for b in rep_with_inv['blockers']}
    assert 'missing_au_leak_check' not in {b['reason'] for b in rep_with_inv['blockers']}

    # Synthetic lambda builders MUST be rejected by audit_pack (allow_synthetic=False)
    syn_cases = {
        name: {
            'builder': lambda x: {'H1': {'v': 1}},
            'leak_probe_builder': lambda x: {'H1': {'v': 2}},
            'base_inputs': {'a': 1},
            'future_inputs': {'a': 2},
            'control_inputs': {'a': 3},
        }
        for name in dpv.dev_pack_pit.KNOWN_LEAK_CHECKS['au']
    }
    rep_syn = dpv.audit_pack(
        'au',
        pack_path=ctx['pack_path'],
        allowed_dates_path=ctx['dates_path'],
        census_path=ctx['census_path'],
        census_result_path=ctx['census_result_path'],
        pit_result_path=ctx['pit_result_path'],
        control_root=ctx['ctl'],
        verifier=VERIFIER,
        sources=src_map,
        evidence=ctx['evidence'],
        census_builder=lambda domain, idx, src: ctx['expected_census'],
        pit_checker=lambda domain, pack: {'status': 'verified', 'verified': True},
        future_invariance_cases=syn_cases,
        allowed_roots=(ctx['data_root'],),
    )
    assert rep_syn['status'] == 'blocked'
    assert rep_syn['future_invariance']['reason'] == 'synthetic_builder_rejected'


def test_pr2c_csv_date_not_col0_and_uncorroborated_prediction(tmp_path):
    """PR2c counterexamples: Date not column 0 skips corrupt holdout bytes; uncorroborated pred rejected."""
    wit_log = tmp_path / 'wit.jsonl'
    wit_log.write_text('w\n', encoding='utf-8')
    wit_sha = _sha_file(wit_log)
    cal_witness = lambda _st, _d, _sha: {
        'observed_at': '2026-08-04T20:00:00+00:00',
        'source_path': str(wit_log),
        'source_sha256': wit_sha,
    }
    sources = _build_au_offline_sources(tmp_path / 'src')
    sources['ra_calendar_witness'] = cal_witness

    # Date at column 3 with invalid UTF-8 bytes in BOTH earlier and later columns of out-of-dev row
    mixed_csv = tmp_path / 'reordered.csv'
    mixed_csv.write_bytes(
        b'Track,Race,Horse,Date,Pos\n'
        b'Randwick,1,Alpha Star,2026-08-05,1\n'
        b'Randwick,1,Beta Moon,2026-08-05,2\n'
        b'\xff\xfeBAD,1,\xff\xfeHORSE,2026-12-01,\xff\xfePOS\n'
    )
    res_ok = dev_pack_census.build_expected_census(
        'au', {'dates': ['2026-08-05']}, dict(sources, historical_results_csv=str(mixed_csv)),
    )
    assert res_ok['verified'] is True
    csv_dig = next(s for s in res_ok['sources'] if s['kind'] == 'historical_results_csv_dev_slice')
    assert csv_dig['skipped_outside_dev_rows'] == 1

    # Self-reported prediction date with neither dated path nor manifest MUST be rejected
    undated_pred = tmp_path / 'undated_pred.json'
    undated_pred.write_text(json.dumps({
        'date': '2026-08-05', 'venue': 'Randwick',
        'races': [{'race': 1, 'horses': ['Alpha Star', 'Beta Moon']}],
    }), encoding='utf-8')
    res_uncorr = dev_pack_census.build_expected_census(
        'au', {'dates': ['2026-08-05']},
        dict(sources, sealed_predictions=[{'date': '2026-08-05', 'venue': 'Randwick', 'path': str(undated_pred)}]),
    )
    assert not res_uncorr['verified']
    assert any(c.get('kind') == 'prediction_date_uncorroborated' for c in res_uncorr['conflicts'])

    # Manifest date mismatch MUST be rejected
    bad_manifest = tmp_path / '2026-08-05_bad_manifest.json'
    dated_pred = tmp_path / '2026-08-05_pred.json'
    dated_pred.write_text(json.dumps({
        'date': '2026-08-05', 'venue': 'Randwick',
        'races': [{'race': 1, 'horses': ['Alpha Star', 'Beta Moon']}],
    }), encoding='utf-8')
    bad_manifest.write_text(json.dumps({
        'meeting_date': '2026-08-06',
        'files': [{'path': dated_pred.name, 'sha256': _sha_file(dated_pred)}],
    }), encoding='utf-8')
    res_mm = dev_pack_census.build_expected_census(
        'au', {'dates': ['2026-08-05']},
        dict(sources, sealed_predictions=[{
            'date': '2026-08-05', 'venue': 'Randwick',
            'path': str(dated_pred), 'manifest_path': str(bad_manifest),
        }]),
    )
    assert not res_mm['verified']
    assert any(c.get('kind') == 'prediction_manifest_date_mismatch' for c in res_mm['conflicts'])


def test_pr2c_deep_circular_pack_and_non_independent_witness(tmp_path):
    """PR2c counterexamples: deep nested pack (>depth 8) & cyclic ref detected; non-independent witness rejected."""
    # Deeply nested forbidden pack key at depth 25 (previously missed past depth 8)
    deep: dict = {'records': []}
    for _ in range(25):
        deep = {'nested': deep}
    with pytest.raises(ValueError, match='pack'):
        dev_pack_census.build_expected_census('au', {}, deep)
    assert dev_pack_census._find_pack_keys(deep) == ['records']

    # Cyclic container must terminate safely
    cyc: dict = {}
    cyc['self'] = cyc
    cyc['child'] = {'pack_records': []}
    assert dev_pack_census._find_pack_keys(cyc) == ['pack_records']
    with pytest.raises(ValueError, match='pack'):
        dev_pack_census.build_expected_census('au', {}, cyc)

    # Non-independent RA calendar witness (plain string, same path as calendar, or same SHA as producer)
    sources = _build_au_offline_sources(tmp_path / 'src')
    # 1. Plain timestamp string lacks source_path / source_sha256
    res_str = dev_pack_census.build_expected_census(
        'au', {'dates': ['2026-08-05']},
        dict(sources, ra_calendar_witness=lambda _st, _d, _sha: '2026-08-04T23:00:00+00:00'),
    )
    assert not res_str['verified'] and 'ra_calendar_provenance_unverified' in res_str['blockers']

    # 2. Same path as RA calendar file itself
    nsw_cal_path = sources['ra_calendars']['NSW']
    res_same_cal = dev_pack_census.build_expected_census(
        'au', {'dates': ['2026-08-05']},
        dict(sources, ra_calendar_witness=lambda _st, _d, _sha: {
            'observed_at': '2026-08-04T23:00:00+00:00',
            'source_path': nsw_cal_path,
            'source_sha256': '1' * 64,
        }),
    )
    assert not res_same_cal['verified']
    assert any(c.get('kind') == 'ra_calendar_witness_not_independent' for c in res_same_cal['conflicts'])

    # 3. Same SHA as producer source
    wit_log = tmp_path / 'wit.jsonl'
    wit_log.write_text('w\n', encoding='utf-8')
    wit_sha = _sha_file(wit_log)
    res_same_prod = dev_pack_census.build_expected_census(
        'au', {'dates': ['2026-08-05']},
        dict(
            sources,
            producer={'id': 'prod-1', 'source_sha256': wit_sha},
            ra_calendar_witness=lambda _st, _d, _sha: {
                'observed_at': '2026-08-04T23:00:00+00:00',
                'source_path': str(wit_log),
                'source_sha256': wit_sha,
            },
        ),
    )
    assert not res_same_prod['verified']
    assert any(c.get('kind') == 'ra_calendar_witness_not_independent' for c in res_same_prod['conflicts'])


def test_pr2c_hkjc_four_season_diagnostic_census(tmp_path):
    """PR2c Part B: HKJC 4-season diagnostic census cross-checks raw results + sectionals and never opens holdout."""
    import gzip

    res_dir = tmp_path / 'raw' / 'results'
    sec_dir = tmp_path / 'raw' / 'sectional'
    res_dir.mkdir(parents=True)
    sec_dir.mkdir(parents=True)

    days = [
        ('2020-09-06', '沙田', 'ShaTin', 1),
        ('2021-09-05', '沙田', 'ShaTin', 1),
        ('2022-09-11', '跑馬地', 'HappyValley', 1),
        ('2023-09-10', '沙田', 'ShaTin', 1),
    ]
    calendar = []
    for day, venue_cn, venue_en, race_no in days:
        dmy = f'{day[8:10]}/{day[5:7]}/{day[0:4]}'
        calendar.append({'date': day, 'venue': venue_cn, 'race': race_no})
        res_html = (
            f'<html><body>'
            f'<div class="raceMeeting_select">賽事日期: {dmy} {venue_cn}</div>'
            f'<div class="race_tab">第 {race_no} 場</div>'
            f'<table><tr><th>名次</th><th>馬號</th><th>檔位</th></tr>'
            f'<tr><td>1</td><td>1</td><td>3</td></tr>'
            f'<tr><td>2</td><td>2</td><td>5</td></tr></table></body></html>'
        )
        sec_html = (
            f'<html><body>賽事日期: {dmy} 第 {race_no} 場 {venue_cn}'
            f'<table class="race_table">'
            f'<tr><td>1</td><td>1</td><td><a href="?horseid=HK_2020_A001">A</a></td></tr>'
            f'<tr><td>2</td><td>2</td><td><a href="?horseid=HK_2020_A002">B</a></td></tr>'
            f'</table></body></html>'
        )
        (res_dir / f'{day}_{race_no}.html.gz').write_bytes(gzip.compress(res_html.encode('utf-8')))
        yr_dir = sec_dir / day[:4]
        yr_dir.mkdir(parents=True, exist_ok=True)
        (yr_dir / f'{day}_R{race_no:02d}.html.gz').write_bytes(gzip.compress(sec_html.encode('utf-8')))

    # Plant a corrupt holdout file (2024-10-01) — census MUST NEVER open it
    (res_dir / '2024-10-01_1.html.gz').write_bytes(b'NOT_GZIP_HOLDOUT_MUST_NOT_OPEN')

    sources = {
        'official_calendar': calendar,
        'raw_results_dir': str(res_dir),
        'raw_sectionals_dir': str(sec_dir),
    }
    ok_res = dev_pack_census.build_expected_census('hkjc', {'seasons': list(dev_pack_census.HKJC_DEV_SEASONS)}, sources)
    assert ok_res['status'] == 'verified' and ok_res['verified'] is True
    assert set(ok_res['per_season'].keys()) == set(dev_pack_census.HKJC_DEV_SEASONS)
    assert len(ok_res['races']) == 4

    # Missing one day's raw result file MUST block with missing_day
    (res_dir / '2022-09-11_1.html.gz').unlink()
    miss_res = dev_pack_census.build_expected_census('hkjc', {'seasons': list(dev_pack_census.HKJC_DEV_SEASONS)}, sources)
    assert miss_res['status'] == 'blocked' and miss_res['verified'] is False
    assert '2022-09-11' in miss_res['missing_days']
    assert 'missing_day' in miss_res['blockers']
    assert '2022-23' in miss_res['missing_seasons']

    # ds_SD.jsonl / replay denominator MUST be rejected
    bad_replay = dev_pack_census.build_expected_census(
        'hkjc', {'seasons': list(dev_pack_census.HKJC_DEV_SEASONS)},
        dict(sources, official_calendar='/Volumes/Kelvin Hardisk 1/WongChoi-Archive/hkjc-history/analysis/replay_all/v3/ds_SD.jsonl'),
    )
    assert not bad_replay['verified'] and bad_replay['reason'] == 'hkjc_forbidden_replay_denominator'

    # Holdout date in dev_index (>= 2024-09) MUST be rejected before opening files
    bad_holdout = dev_pack_census.build_expected_census(
        'hkjc', {'dates': ['2024-10-01']}, sources,
    )
    assert not bad_holdout['verified'] and bad_holdout['reason'] == 'dev_dates_outside_hkjc_dev'


def test_pr2d_csv_multiline_quotes_no_leak_and_malformed_fails_closed(tmp_path):
    """PR2d #1: logical CSV parsing prevents multiline-quote row leakage and fails closed on bad syntax."""
    wit_log = tmp_path / 'wit.jsonl'
    wit_log.write_text('w\n', encoding='utf-8')
    wit_sha = _sha_file(wit_log)
    cal_witness = lambda _st, _d, _sha: {
        'observed_at': '2026-08-04T20:00:00+00:00',
        'source_path': str(wit_log),
        'source_sha256': wit_sha,
    }
    sources = _build_au_offline_sources(tmp_path / 'src')
    sources['ra_calendar_witness'] = cal_witness

    # 1. Out-of-dev row with quoted newline containing a fake dev-date row MUST be skipped whole.
    multiline_holdout = tmp_path / 'multiline_holdout.csv'
    multiline_holdout.write_bytes(
        b'Date,Track,Race,Horse,Note\n'
        b'2026-08-05,Randwick,1,Alpha Star,"ok\n2026-08-05,Randwick,2,Ghost Horse"\n'
        b'2026-08-05,Randwick,1,Beta Moon,ok\n'
        b'2026-12-01,Randwick,1,"\xff\xfeHOLDOUT\n2026-08-05,Randwick,2,Leaked Horse"\n'
    )
    res_ok = dev_pack_census.build_expected_census(
        'au', {'dates': ['2026-08-05']}, dict(sources, historical_results_csv=str(multiline_holdout)),
    )
    assert res_ok['verified'] is True
    assert res_ok['races'] == [['2026-08-05', 'Royal Randwick', '1']]
    assert res_ok['participants'] == {'2026-08-05|Royal Randwick|1': ['alphastar', 'betamoon']}
    csv_dig = next(s for s in res_ok['sources'] if s['kind'] == 'historical_results_csv_dev_slice')
    assert csv_dig['skipped_outside_dev_rows'] == 1

    # 2. Unclosed quote at EOF MUST fail closed (never skip silently).
    unclosed_csv = tmp_path / 'unclosed.csv'
    unclosed_csv.write_bytes(
        b'Date,Track,Race,Horse,Note\n'
        b'2026-08-05,Randwick,1,Alpha Star,ok\n'
        b'2026-12-01,Randwick,1,"unclosed\n'
        b'2026-08-05,Randwick,1,Beta Moon,ok\n'
    )
    res_unclosed = dev_pack_census.build_expected_census(
        'au', {'dates': ['2026-08-05']}, dict(sources, historical_results_csv=str(unclosed_csv)),
    )
    assert not res_unclosed['verified']
    assert 'au_source_unreadable' in res_unclosed['blockers']
    assert any(e.get('source') == 'historical_results_csv' for e in res_unclosed['source_errors'])

    # 3. Malformed unescaped quote inside unquoted field MUST fail closed.
    bad_quote_csv = tmp_path / 'bad_quote.csv'
    bad_quote_csv.write_bytes(
        b'Date,Track,Race,Horse\n'
        b'2026-08-05,Rand"wick,1,Alpha Star\n'
        b'2026-08-05,Randwick,1,Beta Moon\n'
    )
    res_badq = dev_pack_census.build_expected_census(
        'au', {'dates': ['2026-08-05']}, dict(sources, historical_results_csv=str(bad_quote_csv)),
    )
    assert not res_badq['verified']
    assert 'au_source_unreadable' in res_badq['blockers']
    assert any(e.get('source') == 'historical_results_csv' for e in res_badq['source_errors'])


def test_pr2d_sealed_predictions_manifest_checked_before_read(tmp_path, monkeypatch):
    """PR2d #2: sealed prediction file is never read before manifest checks pass (and parsed only after SHA match)."""
    wit_log = tmp_path / 'wit.jsonl'
    wit_log.write_text('w\n', encoding='utf-8')
    wit_sha = _sha_file(wit_log)
    cal_witness = lambda _st, _d, _sha: {
        'observed_at': '2026-08-04T20:00:00+00:00',
        'source_path': str(wit_log),
        'source_sha256': wit_sha,
    }
    sources = _build_au_offline_sources(tmp_path / 'src')
    sources['ra_calendar_witness'] = cal_witness

    pred_path = Path(sources['sealed_predictions'][0]['path'])
    manifest_path = Path(sources['sealed_predictions'][0]['manifest_path'])
    real_read = dev_pack_census._read_regular_bytes
    real_loads = json.loads

    def _run_with_spy(src_override):
        read_paths: list[str] = []
        loaded_texts: list[str] = []

        def _spy_read(raw_path, *, root=None):
            read_paths.append(str(raw_path))
            return real_read(raw_path, root=root)

        def _spy_loads(text, *args, **kwargs):
            loaded_texts.append(text)
            return real_loads(text, *args, **kwargs)

        monkeypatch.setattr(dev_pack_census, '_read_regular_bytes', _spy_read)
        monkeypatch.setattr(dev_pack_census.json, 'loads', _spy_loads)
        res = dev_pack_census.build_expected_census('au', {'dates': ['2026-08-05']}, src_override)
        return res, read_paths, loaded_texts

    # 1. Manifest date mismatch -> pred file MUST NOT be read.
    bad_date_m = tmp_path / 'src' / '2026-08-05_bad_date_manifest.json'
    bad_date_m.write_text(json.dumps({
        'meeting_date': '2026-08-06',
        'files': [{'path': pred_path.name, 'sha256': _sha_file(pred_path)}],
    }), encoding='utf-8')
    res, reads, _ = _run_with_spy(dict(
        sources, sealed_predictions=[{
            'date': '2026-08-05', 'venue': 'Randwick',
            'path': str(pred_path), 'manifest_path': str(bad_date_m),
        }],
    ))
    assert not res['verified']
    assert str(pred_path) not in reads
    assert any(c.get('kind') == 'prediction_manifest_date_mismatch' for c in res['conflicts'])

    # 2. Missing manifest -> pred file MUST NOT be read.
    missing_m = tmp_path / 'src' / '2026-08-05_missing_manifest.json'
    res, reads, _ = _run_with_spy(dict(
        sources, sealed_predictions=[{
            'date': '2026-08-05', 'venue': 'Randwick',
            'path': str(pred_path), 'manifest_path': str(missing_m),
        }],
    ))
    assert not res['verified']
    assert str(pred_path) not in reads

    # 3. Manifest missing prediction entry -> pred file MUST NOT be read.
    empty_m = tmp_path / '2026-08-05_empty_manifest.json'
    empty_m.write_text(json.dumps({'meeting_date': '2026-08-05', 'files': []}), encoding='utf-8')
    res, reads, _ = _run_with_spy(dict(
        sources, sealed_predictions=[{
            'date': '2026-08-05', 'venue': 'Randwick',
            'path': str(pred_path), 'manifest_path': str(empty_m),
        }],
    ))
    assert not res['verified']
    assert str(pred_path) not in reads
    assert any(c.get('kind') == 'prediction_not_in_manifest' for c in res['conflicts'])

    # 4. Manifest with unsafe '..' path or prediction outside manifest dir -> pred file MUST NOT be read.
    other_dir = tmp_path / 'other_dir'
    other_dir.mkdir()
    outside_m = other_dir / '2026-08-05_outside_manifest.json'
    outside_m.write_text(json.dumps({
        'meeting_date': '2026-08-05',
        'files': [{'path': pred_path.name, 'sha256': _sha_file(pred_path)}],
    }), encoding='utf-8')
    res, reads, _ = _run_with_spy(dict(
        sources, sealed_predictions=[{
            'date': '2026-08-05', 'venue': 'Randwick',
            'path': str(pred_path), 'manifest_path': str(outside_m),
        }],
    ))
    assert not res['verified']
    assert str(pred_path) not in reads
    assert any(c.get('kind') == 'prediction_manifest_path_unsafe' for c in res['conflicts'])

    # 5. Manifest invalid SHA -> pred file MUST NOT be read.
    bad_sha_m = tmp_path / 'src' / '2026-08-05_bad_sha_manifest.json'
    bad_sha_m.write_text(json.dumps({
        'meeting_date': '2026-08-05',
        'files': [{'path': pred_path.name, 'sha256': 'not-a-sha'}],
    }), encoding='utf-8')
    res, reads, _ = _run_with_spy(dict(
        sources, sealed_predictions=[{
            'date': '2026-08-05', 'venue': 'Randwick',
            'path': str(pred_path), 'manifest_path': str(bad_sha_m),
        }],
    ))
    assert not res['verified']
    assert str(pred_path) not in reads
    assert any(c.get('kind') == 'prediction_manifest_sha_invalid' for c in res['conflicts'])

    # 6. Manifest SHA valid format but pred content tampered -> pred bytes MUST NOT be JSON-parsed.
    tampered_pred = tmp_path / 'src' / '2026-08-05_tampered_pred.json'
    tampered_text = '{"date":"2026-08-05","SENTINEL_UNTRUSTED":true}'
    tampered_pred.write_text(tampered_text, encoding='utf-8')
    mismatch_m = tmp_path / 'src' / '2026-08-05_mismatch_manifest.json'
    mismatch_m.write_text(json.dumps({
        'meeting_date': '2026-08-05',
        'files': [{'path': tampered_pred.name, 'sha256': '0' * 64}],
    }), encoding='utf-8')
    res, reads, loads = _run_with_spy(dict(
        sources, sealed_predictions=[{
            'date': '2026-08-05', 'venue': 'Randwick',
            'path': str(tampered_pred), 'manifest_path': str(mismatch_m),
        }],
    ))
    assert not res['verified']
    assert any(c.get('kind') == 'prediction_manifest_sha_mismatch' for c in res['conflicts'])
    assert not any('SENTINEL_UNTRUSTED' in txt for txt in loads)

    # 7. Valid manifest + pred still passes; verify KNOWN_DIAGNOSTIC_LIMITS pruned properly & signing closed.
    res_ok, reads_ok, _ = _run_with_spy(sources)
    assert res_ok['verified'] is True
    assert reads_ok.index(str(manifest_path)) < reads_ok.index(str(pred_path))
    assert dpv.KNOWN_DIAGNOSTIC_LIMITS == (
        'census_ra_witness_path_sha_not_bound_to_real_file_or_identity',
        'au_future_invariance_production_probe_only_toggles_flag_not_real_future_rows',
    )
    assert dev_pack_census.SUPPORTED_DOMAINS == ()


def test_pr2d_csv_unquoted_quotes_and_trailing_chars_fail_closed(tmp_path):
    """PR2d fix #1: unquoted quotes (e.g. a\"b\"c) and chars after closing quote fail closed."""
    wit_log = tmp_path / 'wit.jsonl'
    wit_log.write_text('w\n', encoding='utf-8')
    wit_sha = _sha_file(wit_log)
    cal_witness = lambda _st, _d, _sha: {
        'observed_at': '2026-08-04T20:00:00+00:00',
        'source_path': str(wit_log),
        'source_sha256': wit_sha,
    }
    sources = _build_au_offline_sources(tmp_path / 'src')
    sources['ra_calendar_witness'] = cal_witness

    cases = [
        ('abc_quote.csv', b'Date,Track,Race,Horse\n2026-08-05,a"b"c,1,Alpha Star\n'),
        ('abc_quote_out_of_dev.csv', b'Date,Track,Race,Horse\n2026-12-01,a"b"c,1,Alpha Star\n'),
        ('trailing_after_quote.csv', b'Date,Track,Race,Horse\n2026-08-05,"Randwick"x,1,Alpha Star\n'),
        ('trailing_space_after_quote.csv', b'Date,Track,Race,Horse\n2026-08-05,"Randwick" ,1,Alpha Star\n'),
        ('escaped_quote_trailing.csv', b'Date,Track,Race,Horse\n2026-08-05,"a"""b,1,Alpha Star\n'),
        ('header_abc_quote.csv', b'Date,Track,Race,a"b"c\n2026-08-05,Randwick,1,Alpha Star\n'),
    ]
    for name, payload in cases:
        bad_csv = tmp_path / name
        bad_csv.write_bytes(payload)
        res = dev_pack_census.build_expected_census(
            'au', {'dates': ['2026-08-05']}, dict(sources, historical_results_csv=str(bad_csv)),
        )
        assert not res['verified'], name
        assert 'au_source_unreadable' in res['blockers'], name
        assert any(e.get('source') == 'historical_results_csv' for e in res['source_errors']), name

    # Valid escaped quote inside a properly quoted field MUST still pass.
    ok_csv = tmp_path / 'valid_escaped_quote.csv'
    ok_csv.write_bytes(
        b'Date,Track,Race,Horse,Note\n'
        b'2026-08-05,Randwick,1,Alpha Star,"said ""ok"""\n'
        b'2026-08-05,Randwick,1,Beta Moon,"ok"\n'
    )
    res_ok = dev_pack_census.build_expected_census(
        'au', {'dates': ['2026-08-05']}, dict(sources, historical_results_csv=str(ok_csv)),
    )
    assert res_ok['verified'] is True


def test_pr2d_sealed_predictions_manifest_alias_rejected_before_read(tmp_path, monkeypatch):
    """PR2d fix #2: manifest aliasing any prediction file (same path, symlink, hardlink, cross-entry) fails closed before read."""
    import os

    wit_log = tmp_path / 'wit.jsonl'
    wit_log.write_text('w\n', encoding='utf-8')
    wit_sha = _sha_file(wit_log)
    cal_witness = lambda _st, _d, _sha: {
        'observed_at': '2026-08-04T20:00:00+00:00',
        'source_path': str(wit_log),
        'source_sha256': wit_sha,
    }
    sources = _build_au_offline_sources(tmp_path / 'src')
    sources['ra_calendar_witness'] = cal_witness

    pred_path = Path(sources['sealed_predictions'][0]['path'])
    manifest_path = Path(sources['sealed_predictions'][0]['manifest_path'])
    real_read = dev_pack_census._read_regular_bytes

    def _run_with_spy(src_override):
        read_paths: list[str] = []

        def _spy_read(raw_path, *, root=None):
            read_paths.append(str(raw_path))
            return real_read(raw_path, root=root)

        monkeypatch.setattr(dev_pack_census, '_read_regular_bytes', _spy_read)
        res = dev_pack_census.build_expected_census('au', {'dates': ['2026-08-05']}, src_override)
        return res, read_paths

    # 1. Exact same path for manifest_path and pred_path.
    res, reads = _run_with_spy(dict(
        sources, sealed_predictions=[{
            'date': '2026-08-05', 'venue': 'Randwick',
            'path': str(pred_path), 'manifest_path': str(pred_path),
        }],
    ))
    assert not res['verified']
    assert any(c.get('kind') == 'prediction_manifest_aliases_prediction' for c in res['conflicts'])
    assert str(pred_path) not in reads

    # 2. Normalized alias path (../) resolving to pred_path.
    dotdot_alias = pred_path.parent / '..' / pred_path.parent.name / pred_path.name
    res, reads = _run_with_spy(dict(
        sources, sealed_predictions=[{
            'date': '2026-08-05', 'venue': 'Randwick',
            'path': str(pred_path), 'manifest_path': str(dotdot_alias),
        }],
    ))
    assert not res['verified']
    assert any(c.get('kind') == 'prediction_manifest_aliases_prediction' for c in res['conflicts'])
    assert str(dotdot_alias) not in reads
    assert str(pred_path) not in reads

    # 3. Symlink manifest pointing to pred_path.
    sym_m = tmp_path / 'src' / '2026-08-05_sym_manifest.json'
    sym_m.symlink_to(pred_path)
    res, reads = _run_with_spy(dict(
        sources, sealed_predictions=[{
            'date': '2026-08-05', 'venue': 'Randwick',
            'path': str(pred_path), 'manifest_path': str(sym_m),
        }],
    ))
    assert not res['verified']
    assert any(c.get('kind') == 'prediction_manifest_aliases_prediction' for c in res['conflicts'])
    assert str(sym_m) not in reads
    assert str(pred_path) not in reads

    # 4. Hardlink manifest sharing the same inode as pred_path.
    hard_m = tmp_path / 'src' / '2026-08-05_hard_manifest.json'
    os.link(pred_path, hard_m)
    res, reads = _run_with_spy(dict(
        sources, sealed_predictions=[{
            'date': '2026-08-05', 'venue': 'Randwick',
            'path': str(pred_path), 'manifest_path': str(hard_m),
        }],
    ))
    assert not res['verified']
    assert any(c.get('kind') == 'prediction_manifest_aliases_prediction' for c in res['conflicts'])
    assert str(hard_m) not in reads
    assert str(pred_path) not in reads

    # 5. Cross-entry alias: entry 0's manifest_path is entry 1's pred_path.
    other_pred = tmp_path / 'src' / '2026-08-05_other_pred.json'
    other_pred.write_text('{"date":"2026-08-05","races":[]}', encoding='utf-8')
    res, reads = _run_with_spy(dict(
        sources, sealed_predictions=[
            {
                'date': '2026-08-05', 'venue': 'Randwick',
                'path': str(pred_path), 'manifest_path': str(other_pred),
            },
            {
                'date': '2026-08-05', 'venue': 'Randwick',
                'path': str(other_pred), 'manifest_path': str(manifest_path),
            },
        ],
    ))
    assert not res['verified']
    assert any(c.get('kind') == 'prediction_manifest_aliases_prediction' for c in res['conflicts'])
    assert str(other_pred) not in reads
    assert str(pred_path) not in reads


def test_pr2d_sealed_predictions_nul_path_fails_closed_without_crash(tmp_path, monkeypatch):
    """Astra PR2d round 2: a NUL in a prediction or manifest path must be a source error, not a crash."""
    wit_log = tmp_path / 'wit.jsonl'
    wit_log.write_text('w\n', encoding='utf-8')
    wit_sha = _sha_file(wit_log)
    sources = _build_au_offline_sources(tmp_path / 'src')
    sources['ra_calendar_witness'] = lambda _st, _d, _sha: {
        'observed_at': '2026-08-04T20:00:00+00:00',
        'source_path': str(wit_log),
        'source_sha256': wit_sha,
    }
    good = sources['sealed_predictions'][0]
    reads: list[str] = []
    real_read = dev_pack_census._read_regular_bytes

    def _spy_read(raw_path, *, root=None):
        reads.append(str(raw_path))
        return real_read(raw_path, root=root)

    monkeypatch.setattr(dev_pack_census, '_read_regular_bytes', _spy_read)
    for bad in (dict(good, path=str(good['path']) + '\x00x'),
                dict(good, manifest_path=str(good['manifest_path']) + '\x00x')):
        reads.clear()
        res = dev_pack_census.build_expected_census('au', {'dates': ['2026-08-05']},
                                                    dict(sources, sealed_predictions=[bad]))
        assert not res['verified']
        assert any(e.get('source') == 'sealed_predictions' and 'invalid' in e.get('error', '')
                   for e in res.get('source_errors', []))
        assert str(good['path']) not in reads


def _build_hkjc_fixture(root: Path, days: list[tuple[str, str, int]], *, sec_header_fn=None) -> dict:
    import gzip

    res_dir = root / 'raw' / 'results'
    sec_dir = root / 'raw' / 'sectional'
    res_dir.mkdir(parents=True, exist_ok=True)
    sec_dir.mkdir(parents=True, exist_ok=True)
    calendar = []
    for day, venue_cn, race_no in days:
        dmy = f'{day[8:10]}/{day[5:7]}/{day[0:4]}'
        calendar.append({'date': day, 'venue': venue_cn, 'race': race_no})
        res_html = (
            f'<html><body>'
            f'<div class="raceMeeting_select">賽事日期: {dmy} {venue_cn}</div>'
            f'<div class="race_tab">第 {race_no} 場</div>'
            f'<table><tr><th>名次</th><th>馬號</th><th>檔位</th></tr>'
            f'<tr><td>1</td><td>1</td><td>3</td></tr>'
            f'<tr><td>2</td><td>2</td><td>5</td></tr></table></body></html>'
        )
        hdr = sec_header_fn(day, dmy, venue_cn, race_no) if sec_header_fn else f'賽事日期: {dmy} 第 {race_no} 場 {venue_cn}'
        sec_html = (
            f'<html><body>{hdr}'
            f'<table class="race_table">'
            f'<tr><td>1</td><td>1</td><td><a href="?horseid=HK_2020_A001">A</a></td></tr>'
            f'<tr><td>2</td><td>2</td><td><a href="?horseid=HK_2020_A002">B</a></td></tr>'
            f'</table></body></html>'
        )
        (res_dir / f'{day}_{race_no}.html.gz').write_bytes(gzip.compress(res_html.encode('utf-8')))
        yr_dir = sec_dir / day[:4]
        yr_dir.mkdir(parents=True, exist_ok=True)
        (yr_dir / f'{day}_R{race_no:02d}.html.gz').write_bytes(gzip.compress(sec_html.encode('utf-8')))
    return {
        'official_calendar': calendar,
        'raw_results_dir': str(res_dir),
        'raw_sectionals_dir': str(sec_dir),
    }


def test_pr2d2_hkjc_missing_day_and_misdated_sectional(tmp_path):
    """PR2d2 (A): HKJC census blocks missing race days and misdated/undated/misplaced sectionals."""
    import gzip

    days = [
        ('2020-09-06', '沙田', 1),
        ('2021-09-05', '沙田', 1),
        ('2022-09-11', '跑馬地', 1),
        ('2023-09-10', '沙田', 1),
    ]
    seasons = list(dev_pack_census.HKJC_DEV_SEASONS)

    # Positive: matching dates across all 4 seasons (including next-meeting date in .raceMeeting_select)
    src_ok = _build_hkjc_fixture(
        tmp_path / 'ok',
        days,
        sec_header_fn=lambda day, dmy, venue_cn, race_no: (
            f'<div class="raceMeeting_select">賽事日期: {dmy} {venue_cn} 09/09/2020</div>第 {race_no} 場 {venue_cn}'
        ),
    )
    ok_res = dev_pack_census.build_expected_census('hkjc', {'seasons': seasons}, src_ok)
    assert ok_res['status'] == 'verified' and ok_res['verified'] is True
    assert ok_res['missing_days'] == []

    # Counterexample 1: official_calendar omits a dev racing day present in raw_results/raw_sectionals
    src_drop_cal = _build_hkjc_fixture(tmp_path / 'drop_cal', days + [('2020-09-09', '跑馬地', 1)])
    src_drop_cal['official_calendar'] = [
        e for e in src_drop_cal['official_calendar'] if e['date'] != '2020-09-09'
    ]
    drop_res = dev_pack_census.build_expected_census('hkjc', {'seasons': seasons}, src_drop_cal)
    assert drop_res['status'] == 'blocked' and drop_res['verified'] is False
    assert '2020-09-09' in drop_res['missing_days']
    assert 'missing_day' in drop_res['blockers']
    assert any(c.get('kind') == 'missing_day_in_calendar' and c.get('date') == '2020-09-09' for c in drop_res['conflicts'])

    # Counterexample 2: dev_index.dates includes a day missing from official_calendar
    src_miss_cal = _build_hkjc_fixture(tmp_path / 'miss_cal', days)
    src_miss_cal['official_calendar'] = [
        e for e in src_miss_cal['official_calendar'] if e['date'] != '2022-09-11'
    ]
    miss_cal_res = dev_pack_census.build_expected_census(
        'hkjc', {'dates': [d[0] for d in days]}, src_miss_cal,
    )
    assert miss_cal_res['status'] == 'blocked' and miss_cal_res['verified'] is False
    assert '2022-09-11' in miss_cal_res['missing_days']
    assert 'missing_day' in miss_cal_res['blockers']
    assert '2022-23' in miss_cal_res['missing_seasons']

    # Counterexample 3: sectional HTML date mismatches filename date
    src_misdated = _build_hkjc_fixture(tmp_path / 'misdated', days)
    bad_sec = Path(src_misdated['raw_sectionals_dir']) / '2020' / '2020-09-06_R01.html.gz'
    bad_sec.write_bytes(gzip.compress(
        (
            '<html><body>賽事日期: 07/09/2020 第 1 場 沙田'
            '<table class="race_table">'
            '<tr><td>1</td><td>1</td><td><a href="?horseid=HK_2020_A001">A</a></td></tr>'
            '<tr><td>2</td><td>2</td><td><a href="?horseid=HK_2020_A002">B</a></td></tr>'
            '</table></body></html>'
        ).encode('utf-8')
    ))
    misdated_res = dev_pack_census.build_expected_census('hkjc', {'seasons': seasons}, src_misdated)
    assert misdated_res['status'] == 'blocked' and misdated_res['verified'] is False
    assert any(e.get('error') == 'sectional_date_mismatch' for e in misdated_res['source_errors'])

    # Counterexample 4: sectional HTML omits race date (fail closed)
    src_nodate = _build_hkjc_fixture(tmp_path / 'nodate', days)
    nodate_sec = Path(src_nodate['raw_sectionals_dir']) / '2020' / '2020-09-06_R01.html.gz'
    nodate_sec.write_bytes(gzip.compress(
        (
            '<html><body>第 1 場 沙田'
            '<table class="race_table">'
            '<tr><td>1</td><td>1</td><td><a href="?horseid=HK_2020_A001">A</a></td></tr>'
            '<tr><td>2</td><td>2</td><td><a href="?horseid=HK_2020_A002">B</a></td></tr>'
            '</table></body></html>'
        ).encode('utf-8')
    ))
    nodate_res = dev_pack_census.build_expected_census('hkjc', {'seasons': seasons}, src_nodate)
    assert nodate_res['status'] == 'blocked' and nodate_res['verified'] is False
    assert any(e.get('error') == 'sectional_date_missing' for e in nodate_res['source_errors'])

    # Counterexample 5: sectional file placed inside wrong year subdirectory
    src_wrong_yr = _build_hkjc_fixture(tmp_path / 'wrong_yr', days)
    orig_sec = Path(src_wrong_yr['raw_sectionals_dir']) / '2020' / '2020-09-06_R01.html.gz'
    wrong_yr_sec = Path(src_wrong_yr['raw_sectionals_dir']) / '2021' / '2020-09-06_R01.html.gz'
    wrong_yr_sec.write_bytes(orig_sec.read_bytes())
    orig_sec.unlink()
    wrong_yr_res = dev_pack_census.build_expected_census('hkjc', {'seasons': seasons}, src_wrong_yr)
    assert wrong_yr_res['status'] == 'blocked' and wrong_yr_res['verified'] is False
    assert any(e.get('error') == 'sectional_year_dir_mismatch' for e in wrong_yr_res['source_errors'])

    # Counterexample 6: compare_census blocks expected census reporting missing_days
    cmp_res = dpv.compare_census(
        {'domain': 'hkjc', 'status': 'verified', 'verified': True, 'missing_days': ['2022-09-11'], 'races': []},
        {'domain': 'hkjc', 'races': []},
    )
    assert not cmp_res['verified'] and cmp_res['reason'] == 'missing_day'


def test_pr2d2_r2_hkjc_both_omit_day_and_no_independent_source(tmp_path):
    """PR2d2 r2 (1): HKJC blocks when dev_index.dates and calendar both omit 2020-09-09, or raw dirs lack independence."""
    days = [
        ('2020-09-06', '沙田', 1),
        ('2021-09-05', '沙田', 1),
        ('2022-09-11', '跑馬地', 1),
        ('2023-09-10', '沙田', 1),
    ]
    seasons = list(dev_pack_census.HKJC_DEV_SEASONS)

    # Both dev_index.dates and official_calendar omit 2020-09-09 while raw dirs still hold it
    src_both_omit = _build_hkjc_fixture(tmp_path / 'both_omit', days + [('2020-09-09', '跑馬地', 1)])
    src_both_omit['official_calendar'] = [
        e for e in src_both_omit['official_calendar'] if e['date'] != '2020-09-09'
    ]
    res_both = dev_pack_census.build_expected_census(
        'hkjc', {'dates': [d[0] for d in days]}, src_both_omit,
    )
    assert res_both['status'] == 'blocked' and res_both['verified'] is False
    assert '2020-09-09' in res_both['missing_days']
    assert 'missing_day' in res_both['blockers']
    assert any(c.get('kind') == 'missing_day_in_calendar' and c.get('date') == '2020-09-09' for c in res_both['conflicts'])
    assert any(c.get('kind') == 'missing_day_in_dev_index' and c.get('date') == '2020-09-09' for c in res_both['conflicts'])

    # Same directory passed for both raw sources -> unverifiable
    src_same_dir = _build_hkjc_fixture(tmp_path / 'same_dir', days)
    src_same_dir['raw_sectionals_dir'] = src_same_dir['raw_results_dir']
    res_same = dev_pack_census.build_expected_census('hkjc', {'seasons': seasons}, src_same_dir)
    assert res_same['status'] == 'blocked' and res_same['verified'] is False
    assert res_same['reason'] == 'unverifiable'

    # Empty raw results directory (no independent raw race dates) -> unverifiable
    src_empty_raw = _build_hkjc_fixture(tmp_path / 'empty_raw', days)
    empty_res = tmp_path / 'empty_results'
    empty_res.mkdir()
    src_empty_raw['raw_results_dir'] = str(empty_res)
    res_empty = dev_pack_census.build_expected_census('hkjc', {'seasons': seasons}, src_empty_raw)
    assert res_empty['status'] == 'blocked' and res_empty['verified'] is False
    assert res_empty['reason'] == 'unverifiable'


def test_pr2d2_r2_hkjc_sectional_form_header_and_footer_only(tmp_path):
    """PR2d2 r2 (2): form right + header wrong, footer update-date-only, and form-only all fail closed."""
    import gzip

    days = [
        ('2020-09-06', '沙田', 1),
        ('2021-09-05', '沙田', 1),
        ('2022-09-11', '跑馬地', 1),
        ('2023-09-10', '沙田', 1),
    ]
    seasons = list(dev_pack_census.HKJC_DEV_SEASONS)
    table_html = (
        '<table class="race_table">'
        '<tr><td>1</td><td>1</td><td><a href="?horseid=HK_2020_A001">A</a></td></tr>'
        '<tr><td>2</td><td>2</td><td><a href="?horseid=HK_2020_A002">B</a></td></tr>'
        '</table>'
    )

    def _run_with_sec(tag: str, sec_body: str) -> dict:
        src = _build_hkjc_fixture(tmp_path / tag, days)
        sec_path = Path(src['raw_sectionals_dir']) / '2020' / '2020-09-06_R01.html.gz'
        sec_path.write_bytes(gzip.compress(f'<html><body>{sec_body}{table_html}</body></html>'.encode('utf-8')))
        return dev_pack_census.build_expected_census('hkjc', {'seasons': seasons}, src)

    # Form date right (06/09/2020) but header date wrong (07/09/2020)
    res_hdr_wrong = _run_with_sec(
        'hdr_wrong',
        '<form action="/sectional?RaceDate=06/09/2020"></form>'
        '<div class="race_head">07/09/2020 第 1 場 沙田</div>',
    )
    assert res_hdr_wrong['status'] == 'blocked' and res_hdr_wrong['verified'] is False
    assert any(e.get('error') == 'sectional_date_mismatch' for e in res_hdr_wrong['source_errors'])

    # Footer 更新日期 only (no race-date header)
    res_footer_only = _run_with_sec(
        'footer_only',
        '第 1 場 沙田<footer>更新日期: 06/09/2020</footer>',
    )
    assert res_footer_only['status'] == 'blocked' and res_footer_only['verified'] is False
    assert any(e.get('error') == 'sectional_date_missing' for e in res_footer_only['source_errors'])

    # Astra r2：頁首只有「最後更新於」＋表單同日 —— 冇賽日標記，唔准過。
    res_hdr_update_only = _run_with_sec(
        'hdr_update_only',
        '<form action="/sectional?RaceDate=06/09/2020"></form>'
        '<div class="race_head">最後更新於 06/09/2020 第 1 場 沙田</div>',
    )
    assert res_hdr_update_only['status'] == 'blocked' and res_hdr_update_only['verified'] is False
    assert any(e.get('error') == 'sectional_date_missing' for e in res_hdr_update_only['source_errors'])

    # Plain <p>更新日期 only (no <footer> tag)
    res_p_update_only = _run_with_sec(
        'p_update_only',
        '第 1 場 沙田<p>更新日期: 06/09/2020</p>',
    )
    assert res_p_update_only['status'] == 'blocked' and res_p_update_only['verified'] is False
    assert any(e.get('error') == 'sectional_date_missing' for e in res_p_update_only['source_errors'])

    # Form date right + footer 更新日期 only (missing header race date)
    res_form_footer = _run_with_sec(
        'form_footer',
        '<form action="/sectional?RaceDate=06/09/2020"></form>第 1 場 沙田<footer>更新日期: 06/09/2020</footer>',
    )
    assert res_form_footer['status'] == 'blocked' and res_form_footer['verified'] is False
    assert any(e.get('error') == 'sectional_date_missing' for e in res_form_footer['source_errors'])

    # Positive: header race date + form date + year dir all agree (ignoring footer 更新日期)
    res_agree = _run_with_sec(
        'agree_all',
        '<form action="/sectional?RaceDate=06/09/2020"></form>'
        '<div class="raceMeeting_select">賽事日期: 06/09/2020 沙田 09/09/2020</div>'
        '第 1 場 沙田<footer>更新日期: 08/09/2020</footer>',
    )
    assert res_agree['status'] == 'verified' and res_agree['verified'] is True


def test_pr2d2_r2_compare_census_missing_days_hkjc_only():
    """PR2d2 r2 (3): missing_days gate in compare_census applies only to HKJC, leaving NBA unchanged."""
    nba_res = dpv.compare_census(
        {'domain': 'nba', 'status': 'verified', 'verified': True, 'missing_days': ['2026-10-25'], 'ids': ['401']},
        {'domain': 'nba', 'ids': ['401']},
    )
    assert nba_res['verified'] is True and nba_res['status'] == 'verified'

    hkjc_res = dpv.compare_census(
        {'domain': 'hkjc', 'status': 'verified', 'verified': True, 'missing_days': ['2020-09-09'], 'races': []},
        {'domain': 'hkjc', 'races': []},
    )
    assert hkjc_res['verified'] is False and hkjc_res['reason'] == 'missing_day'


def test_pr2d2_domain_gate_and_no_obtainable_publisher_token(tmp_path, monkeypatch):
    """PR2d2 (B): verify_attestation_fields enforces domain gates and no publisher token is obtainable."""
    assert not hasattr(dpv, '_PUBLISH_TOKENS')
    assert not hasattr(dpv, '_build_atomic_publisher')
    assert dpv.dev_pack_census.SUPPORTED_DOMAINS == ()
    assert dpv.dev_pack_pit.SUPPORTED_PIT_DOMAINS == ()

    ctx, att, raw = _make_signed_verified_au_attestation(tmp_path / 'ctx')

    # Counterexample 1: unknown domain and closed SUPPORTED_DOMAINS both fail
    ok, reason, _ = dpv.verify_attestation_fields(att, domain='unknown', control_root=ctx['ctl'], allowed_roots=(ctx['data_root'],))
    assert not ok and reason == 'unknown_domain'

    ok, reason, _ = dpv.verify_attestation_fields(att, domain='au', control_root=ctx['ctl'], allowed_roots=(ctx['data_root'],))
    assert not ok and reason == 'au_census_builder_unsupported'

    # Counterexample 2: domain mismatch between caller, attestation, pack_domain, and audit_result
    monkeypatch.setattr(dpv.dev_pack_census, 'SUPPORTED_DOMAINS', ('au', 'hkjc'))
    monkeypatch.setattr(dpv.dev_pack_pit, 'SUPPORTED_PIT_DOMAINS', ('au', 'hkjc'))

    ok, reason, _ = dpv.verify_attestation_fields(att, domain='hkjc', control_root=ctx['ctl'], allowed_roots=(ctx['data_root'],))
    assert not ok and reason == 'attestation_domain_mismatch'

    ok, reason, _ = dpv.verify_attestation_fields(att, domain='au', pack_domain='hkjc', control_root=ctx['ctl'], allowed_roots=(ctx['data_root'],))
    assert not ok and reason == 'pack_domain_mismatch'

    ok, reason, _ = dpv.verify_attestation_fields(dict(att, pack_domain='hkjc'), domain='au', control_root=ctx['ctl'], allowed_roots=(ctx['data_root'],))
    assert not ok and reason == 'pack_domain_mismatch'

    bad_ar = dict(att, audit_result=dict(att['audit_result'], domain='hkjc'))
    bad_ar['audit_result_sha256'] = dpv.audit_result_sha256(bad_ar['audit_result'])
    ok, reason, _ = dpv.verify_attestation_fields(bad_ar, domain='au', control_root=ctx['ctl'], allowed_roots=(ctx['data_root'],))
    assert not ok and reason == 'attestation_domain_mismatch'

    # Counterexample 3: verified publisher entry rejects domain/filename/payload mismatch & issue_attestation stays blocked
    pub_dir = tmp_path / 'pub'
    pub_dir.mkdir()
    with pytest.raises(dpv.AttestationRefused):
        dpv._publish_verified_attestation(
            pub_dir / 'hkjc.verification.json', raw, domain='hkjc', attestation=att,
            control_root=ctx['ctl'], allowed_roots=(ctx['data_root'],),
        )
    with pytest.raises(dpv.AttestationRefused):
        dpv._publish_verified_attestation(
            pub_dir / 'hkjc.verification.json', raw, domain='au', attestation=att,
            control_root=ctx['ctl'], allowed_roots=(ctx['data_root'],),
        )
    with pytest.raises(dpv.AttestationRefused):
        dpv._publish_verified_attestation(
            pub_dir / 'au.verification.json', raw + b' ', domain='au', attestation=att,
            control_root=ctx['ctl'], allowed_roots=(ctx['data_root'],),
        )
    with pytest.raises(dpv.AttestationRefused, match='blocked'):
        dpv.issue_attestation(ctx['ctl'], 'au', att, allowed_roots=(ctx['data_root'],))

    # Positive: matching domain & signed verified attestation passes and publishes without exposing any token
    ok, reason, _ = dpv.verify_attestation_fields(
        att, domain='au', pack_domain='au', control_root=ctx['ctl'], allowed_roots=(ctx['data_root'],),
    )
    assert ok is True and reason is None
    target = pub_dir / 'au.verification.json'
    state = dpv._publish_verified_attestation(
        target, raw, domain='au', pack_domain='au', attestation=att,
        control_root=ctx['ctl'], allowed_roots=(ctx['data_root'],),
    )
    assert state == 'published'
    assert target.read_bytes() == raw


def test_pr2d3_ra_witness_real_file_sha_inode_and_limits(tmp_path):
    """PR2d3: RA calendar witness binds source_path/sha256 to a real non-symlink distinct file; limits stay honest."""
    import os

    sources = _build_au_offline_sources(tmp_path / 'src')
    wit_log = tmp_path / 'wit.jsonl'
    wit_log.write_text('observed\n', encoding='utf-8')
    wit_sha = _sha_file(wit_log)

    # 1. Missing witness file MUST fail closed.
    missing_wit = tmp_path / 'does_not_exist.jsonl'
    res_miss = dev_pack_census.build_expected_census(
        'au', {'dates': ['2026-08-05']},
        dict(sources, ra_calendar_witness=lambda _st, _d, _sha: {
            'observed_at': '2026-08-04T20:00:00+00:00',
            'source_path': str(missing_wit),
            'source_sha256': 'a' * 64,
        }),
    )
    assert not res_miss['verified']
    assert any('ra_calendar_witness_file_invalid' in str(e.get('error', '')) for e in res_miss['source_errors'])

    # 2. Real file with mismatched SHA MUST fail closed.
    res_bad_sha = dev_pack_census.build_expected_census(
        'au', {'dates': ['2026-08-05']},
        dict(sources, ra_calendar_witness=lambda _st, _d, _sha: {
            'observed_at': '2026-08-04T20:00:00+00:00',
            'source_path': str(wit_log),
            'source_sha256': 'b' * 64,
        }),
    )
    assert not res_bad_sha['verified']
    assert any(e.get('error') == 'ra_calendar_witness_sha_mismatch' for e in res_bad_sha['source_errors'])

    # 3. Symlink witness file MUST fail closed.
    sym_wit = tmp_path / 'sym_wit.jsonl'
    sym_wit.symlink_to(wit_log)
    res_sym = dev_pack_census.build_expected_census(
        'au', {'dates': ['2026-08-05']},
        dict(sources, ra_calendar_witness=lambda _st, _d, _sha: {
            'observed_at': '2026-08-04T20:00:00+00:00',
            'source_path': str(sym_wit),
            'source_sha256': wit_sha,
        }),
    )
    assert not res_sym['verified']
    assert any('ra_calendar_witness_file_invalid' in str(e.get('error', '')) for e in res_sym['source_errors'])

    # 4. Hardlink to RA calendar file (even with forged SHA) MUST fail independence check via inode.
    nsw_cal_path = Path(sources['ra_calendars']['NSW'])
    hard_wit = tmp_path / 'hard_cal_wit.jsonl'
    os.link(nsw_cal_path, hard_wit)
    res_hard = dev_pack_census.build_expected_census(
        'au', {'dates': ['2026-08-05']},
        dict(sources, ra_calendar_witness=lambda _st, _d, _sha: {
            'observed_at': '2026-08-04T20:00:00+00:00',
            'source_path': str(hard_wit),
            'source_sha256': 'c' * 64,
        }),
    )
    assert not res_hard['verified']
    assert any(c.get('kind') == 'ra_calendar_witness_not_independent' for c in res_hard['conflicts'])

    # 5. Path containing NUL or '..' MUST fail closed without crashing.
    for bad_path in (str(wit_log) + '\x00x', str(tmp_path / 'a' / '..' / 'wit.jsonl')):
        res_bad_p = dev_pack_census.build_expected_census(
            'au', {'dates': ['2026-08-05']},
            dict(sources, ra_calendar_witness=lambda _st, _d, _sha, p=bad_path: {
                'observed_at': '2026-08-04T20:00:00+00:00',
                'source_path': p,
                'source_sha256': wit_sha,
            }),
        )
        assert not res_bad_p['verified']
        assert any(e.get('error') == 'ra_calendar_witness_independence_unproven' for e in res_bad_p['source_errors'])

    # 6. Valid real witness file passes; signing stays closed and unresolved limits remain listed.
    res_ok = dev_pack_census.build_expected_census(
        'au', {'dates': ['2026-08-05']},
        dict(sources, ra_calendar_witness=lambda _st, _d, _sha: {
            'observed_at': '2026-08-04T20:00:00+00:00',
            'source_path': str(wit_log),
            'source_sha256': wit_sha,
            'witness_id': 'snapshot-observer',
        }),
    )
    assert res_ok['verified'] is True
    assert dpv.KNOWN_DIAGNOSTIC_LIMITS == (
        'census_ra_witness_path_sha_not_bound_to_real_file_or_identity',
        'au_future_invariance_production_probe_only_toggles_flag_not_real_future_rows',
    )
    assert dev_pack_census.SUPPORTED_DOMAINS == ()
    assert dpv.dev_pack_pit.SUPPORTED_PIT_DOMAINS == ()


def test_lock_creation_survives_the_macos_race_but_not_a_removed_directory(tmp_path):
    flags = os.O_CREAT | os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW
    folder = tmp_path / 'locks'
    folder.mkdir()
    fd = os.open(folder, os.O_RDONLY)
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            for i in range(200):
                jobs = [pool.submit(dpv._open_lock_at, f'{i}.lock', flags, fd) for _ in range(6)]
                concurrent.futures.wait(jobs)
                for job in jobs:
                    if job.exception() is None:
                        os.close(job.result())
                assert [job.exception() for job in jobs] == [None] * 6
        for path in folder.iterdir():
            path.unlink()
        folder.rmdir()
        with pytest.raises(FileNotFoundError):
            dpv._open_lock_at('gone.lock', flags, fd)
    finally:
        os.close(fd)


def _fake_open(monkeypatch, errors, match=lambda name: True):
    """頭 len(errors) 次開鎖檔拋假錯誤，之後照開；唔使靠 macOS 真撞車。回傳每次開鎖嘅名。"""
    real, calls, left = os.open, [], list(errors)

    def fake(name, flags, mode=0o777, *, dir_fd=None):
        if dir_fd is None or not match(name):
            return real(name, flags, mode, dir_fd=dir_fd)
        calls.append(name)
        if left:
            raise left.pop(0)
        return real(name, flags, mode, dir_fd=dir_fd)

    monkeypatch.setattr(dpv.os, 'open', fake)
    monkeypatch.setattr(dpv.time, 'sleep', lambda _seconds: None)
    return calls


@pytest.mark.parametrize('error,times,calls_wanted,raises', [
    (errno.ENOENT, 0, 1, None),
    (errno.ENOENT, 3, 4, None),
    (errno.ENOENT, 49, 50, None),                  # 最後一次先成功
    (errno.ENOENT, 80, 50, FileNotFoundError),     # 資料夾真係冇咗：有限次之後照拋
    (errno.ELOOP, 80, 1, OSError),                 # symlink 鎖檔即刻拒絕，唔准重試
    (errno.EACCES, 80, 1, PermissionError),
])
def test_lock_open_retries_only_a_missing_file(tmp_path, monkeypatch, error, times, calls_wanted, raises):
    fd = os.open(tmp_path, os.O_RDONLY)
    try:
        calls = _fake_open(monkeypatch, [OSError(error, 'fake') for _ in range(times)])
        flags = os.O_CREAT | os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW
        if raises:
            with pytest.raises(raises) as caught:
                dpv._open_lock_at('x.lock', flags, fd)
            assert caught.value.errno == error
        else:
            os.close(dpv._open_lock_at('x.lock', flags, fd))
        assert len(calls) == calls_wanted
    finally:
        os.close(fd)


@pytest.mark.parametrize('own_lock', [False, True])
def test_publish_survives_the_lock_race_and_still_refuses_a_symlink_lock(tmp_path, monkeypatch, own_lock):
    ctx, att, raw = _make_signed_verified_au_attestation(tmp_path / 'att_ctx')
    monkeypatch.setattr(dpv.dev_pack_census, 'SUPPORTED_DOMAINS', ('au',))
    monkeypatch.setattr(dpv.dev_pack_pit, 'SUPPORTED_PIT_DOMAINS', ('au',))
    target = tmp_path / 'packs' / 'au.verification.json'
    target.parent.mkdir()
    lock = tmp_path / 'locks' / 'au.lock' if own_lock else target.parent / f'.{target.name}.lock'
    lock.parent.mkdir(exist_ok=True)

    def publish():
        return dpv._publish_verified_attestation(
            target, raw, domain='au', attestation=att, control_root=ctx['ctl'],
            allowed_roots=(ctx['data_root'],), lock_path=lock if own_lock else None,
        )

    lock.symlink_to(tmp_path / 'elsewhere')
    with pytest.raises(dpv.AttestationCollision, match='symlink lock file'):
        publish()
    assert not target.exists() and not (tmp_path / 'elsewhere').exists()
    lock.unlink()
    calls = _fake_open(monkeypatch, [FileNotFoundError(errno.ENOENT, 'fake')] * 2, lambda name: name == lock.name)
    assert publish() == 'published' and len(calls) == 3
