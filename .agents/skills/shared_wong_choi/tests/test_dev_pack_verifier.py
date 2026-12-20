"""Synthetic tests for dev_pack_census.py and dev_pack_verifier.py (PR2a)."""
from __future__ import annotations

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
    pack_records = [{'date': d, 'meeting': m, 'race': int(r), 'rows': []} for d, m, r in races]
    pack_path.write_text(json.dumps({'domain': 'au', 'producer': producer, 'records': pack_records, 'participants': participants}))
    dates_path.write_text(json.dumps(allowed))
    census_path.write_text(json.dumps({'domain': 'au', 'races': races, 'participants': participants}))
    inv = dev_inventory.build(
        'au', [{'id': d} for d in allowed], allowed,
        as_of=datetime.now(timezone.utc).date(),
        source_sha256=_sha_file(census_path),
        au_date_index=allowed,
    )
    dev_inventory.freeze(ctl, inv)
    evidence = [{'type': 'census', 'path': str(census_path), 'sha256': _sha_file(census_path)}]
    expected_census = {'domain': 'au', 'status': 'verified', 'verified': True, 'races': races, 'participants': participants}
    return {
        'data_root': data_root,
        'ctl': ctl,
        'pack_path': pack_path,
        'dates_path': dates_path,
        'census_path': census_path,
        'inv': inv,
        'evidence': evidence,
        'expected_census': expected_census,
        'sources': [{'kind': 'synthetic_official_calendar', 'sha256': 'a' * 64}],
    }


def test_build_expected_census_always_unsupported_and_rejects_pack():
    for domain in ('au', 'hkjc', 'nba', 'tennis'):
        res = dev_pack_census.build_expected_census(domain, {'dates': ['2026-08-05']}, {'kind': 'official'})
        assert res['status'] == 'unsupported' and res['verified'] is False
    with pytest.raises(ValueError, match='pack'):
        dev_pack_census.build_expected_census('au', {}, {'pack': []})
    with pytest.raises(ValueError, match='pack'):
        dev_pack_census.build_expected_census('au', {}, {'pack_path': '/tmp/p.json'})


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


def test_audit_pack_defaults_diagnostic_and_unsupported_in_pr2a(tmp_path):
    ctx = _setup_au_pack(tmp_path)
    report = dpv.audit_pack(
        'au',
        pack_path=ctx['pack_path'],
        allowed_dates_path=ctx['dates_path'],
        census_path=ctx['census_path'],
        control_root=ctx['ctl'],
        verifier=VERIFIER,
        sources=ctx['sources'],
        evidence=ctx['evidence'],
        allowed_roots=(ctx['data_root'],),
    )
    assert report['status'] == 'unsupported'
    assert report['race_completeness'] == 'unsupported'
    assert report['pit_provenance'] == 'unsupported'
    assert not (ctx['ctl'] / 'learning/v2/packs/au.verification.json').exists()
    with pytest.raises(dpv.AttestationRefused):
        dpv.issue_attestation(ctx['ctl'], 'au', report, allowed_roots=(ctx['data_root'],))

    # Sports remain pending_pack
    sports_rep = dpv.audit_pack('nba')
    assert sports_rep['status'] == 'pending_pack'
    assert not (ctx['ctl'] / 'learning/v2/packs/nba.verification.json').exists()


def test_issue_attestation_and_self_certification_blocked(tmp_path, monkeypatch):
    ctx = _setup_au_pack(tmp_path)
    # PR2a leaves SUPPORTED_*_DOMAINS empty; opt in locally for synthetic publisher tests only.
    monkeypatch.setattr(dpv.dev_pack_census, 'SUPPORTED_DOMAINS', ('au',))
    monkeypatch.setattr(dpv.dev_pack_pit, 'SUPPORTED_PIT_DOMAINS', ('au',))
    # Valid synthetic run
    pre_report = dpv.audit_pack(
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
        allowed_roots=(ctx['data_root'],),
    )
    assert pre_report['status'] == 'blocked'  # signoff still missing
    signoff = _make_signoff(ctx['ctl'], pre_report)
    verified_report = dpv.audit_pack(
        'au',
        pack_path=ctx['pack_path'],
        allowed_dates_path=ctx['dates_path'],
        census_path=ctx['census_path'],
        control_root=ctx['ctl'],
        verifier=VERIFIER,
        signoff=signoff,
        sources=ctx['sources'],
        evidence=ctx['evidence'],
        census_builder=lambda domain, idx, src: ctx['expected_census'],
        pit_checker=lambda domain, pack: {'status': 'verified', 'verified': True},
        allowed_roots=(ctx['data_root'],),
    )
    assert verified_report['status'] == 'verified'
    target, state = dpv.issue_attestation(ctx['ctl'], 'au', verified_report, allowed_roots=(ctx['data_root'],))
    assert state == 'published' and target.is_file() and not os.access(target, os.W_OK)

    # Idempotent retry with identical content
    target2, state2 = dpv.issue_attestation(ctx['ctl'], 'au', verified_report, allowed_roots=(ctx['data_root'],))
    assert target2 == target and state2 == 'exists_identical'

    # Different content refused (never overwrites)
    alt = dict(verified_report, sources=[{'kind': 'other', 'sha256': 'b' * 64}])
    alt['audit_result'] = dpv.audit_result_body(alt)
    alt['audit_result_sha256'] = dpv.audit_result_sha256(alt['audit_result'])
    alt_signoff = _make_signoff(ctx['ctl'], alt, thread_id='thread-sign-2', ts_offset=5.0)
    alt['signoff'] = alt_signoff
    with pytest.raises(dpv.AttestationCollision):
        dpv.issue_attestation(ctx['ctl'], 'au', alt, allowed_roots=(ctx['data_root'],))

    # Same producer & verifier identity blocked
    self_rep = dpv.audit_pack(
        'au',
        pack_path=ctx['pack_path'],
        allowed_dates_path=ctx['dates_path'],
        census_path=ctx['census_path'],
        control_root=ctx['ctl'],
        verifier=PRODUCER,
        signoff=signoff,
        sources=ctx['sources'],
        evidence=ctx['evidence'],
        census_builder=lambda domain, idx, src: ctx['expected_census'],
        pit_checker=lambda domain, pack: {'status': 'verified', 'verified': True},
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


def test_publish_atomic_concurrent_and_crash(tmp_path, monkeypatch):
    target = tmp_path / 'packs' / 'au.verification.json'
    raw = (canonical({'ok': True, 'n': 1}) + '\n').encode('utf-8')

    # Concurrent identical writers: exactly one publishes, rest see exists_identical
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda _: dpv.publish_atomic_exclusive(target, raw), range(6)))
    assert results.count('published') == 1
    assert results.count('exists_identical') == 5
    assert target.read_bytes() == raw

    # Mid-write crash leaves no target and cleans up tmp
    target2 = tmp_path / 'packs' / 'hkjc.verification.json'

    def boom(label):
        if label == 'after_tmp_fsync':
            raise RuntimeError('simulated crash')

    monkeypatch.setattr(dpv, '_crash_point', boom)
    with pytest.raises(RuntimeError, match='simulated crash'):
        dpv.publish_atomic_exclusive(target2, raw)
    assert not target2.exists()
    assert not list(target2.parent.glob('.*.tmp.*'))

    # Recovery retry succeeds cleanly
    monkeypatch.setattr(dpv, '_crash_point', lambda label: None)
    assert dpv.publish_atomic_exclusive(target2, raw) == 'published'
    assert target2.read_bytes() == raw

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
    """Attack 1: signoff over an unsupported audit must become invalid if flipped to verified."""
    ctx = _setup_au_pack(tmp_path)
    unsup_report = dpv.audit_pack(
        'au',
        pack_path=ctx['pack_path'],
        allowed_dates_path=ctx['dates_path'],
        census_path=ctx['census_path'],
        control_root=ctx['ctl'],
        verifier=VERIFIER,
        sources=ctx['sources'],
        evidence=ctx['evidence'],
        allowed_roots=(ctx['data_root'],),
    )
    assert unsup_report['status'] == 'unsupported'
    unsup_sig = _make_signoff(ctx['ctl'], unsup_report, thread_id='thread-unsup-1', ts_offset=10.0)

    # Flip top-level fields only without updating sealed audit_result
    forged_top = dict(
        unsup_report,
        status='verified',
        race_completeness='verified',
        pit_provenance='verified',
        blockers=[],
        census_result={'domain': 'au', 'status': 'verified', 'verified': True, 'reason': None},
        pit_result={'domain': 'au', 'status': 'verified', 'verified': True, 'reason': None},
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

    # Reusing the unsupported signoff on a genuinely verified audit_pack run must still fail
    reused = dpv.audit_pack(
        'au',
        pack_path=ctx['pack_path'],
        allowed_dates_path=ctx['dates_path'],
        census_path=ctx['census_path'],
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


def test_issue_attestation_blocked_for_all_domains_without_creating_path(tmp_path, monkeypatch):
    """PR2a: no domain can issue an attestation or occupy learning/v2/packs/ while SUPPORTED_* are empty."""
    assert dpv.dev_pack_census.SUPPORTED_DOMAINS == ()
    assert dpv.dev_pack_pit.SUPPORTED_PIT_DOMAINS == ()

    ctx = _setup_au_pack(tmp_path)
    pre_report = dpv.audit_pack(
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
        allowed_roots=(ctx['data_root'],),
    )
    signoff = _make_signoff(ctx['ctl'], pre_report)
    verified_report = dpv.audit_pack(
        'au',
        pack_path=ctx['pack_path'],
        allowed_dates_path=ctx['dates_path'],
        census_path=ctx['census_path'],
        control_root=ctx['ctl'],
        verifier=VERIFIER,
        signoff=signoff,
        sources=ctx['sources'],
        evidence=ctx['evidence'],
        census_builder=lambda domain, idx, src: ctx['expected_census'],
        pit_checker=lambda domain, pack: {'status': 'verified', 'verified': True},
        allowed_roots=(ctx['data_root'],),
    )
    assert verified_report['status'] == 'verified'

    # Even with a verified synthetic report + valid signoff, every domain is refused immediately
    for domain in ('au', 'hkjc', 'nba', 'tennis', 'unknown'):
        rep = verified_report if domain == 'au' else dict(verified_report, domain=domain)
        with pytest.raises(dpv.AttestationRefused, match='blocked'):
            dpv.issue_attestation(ctx['ctl'], domain, rep, allowed_roots=(ctx['data_root'],))
        assert not (ctx['ctl'] / 'learning' / 'v2' / 'packs' / f'{domain}.verification.json').exists()
    assert not (ctx['ctl'] / 'learning' / 'v2' / 'packs').exists()  # 簽署 fixture 可能已建 learning/

    # Partial opt-in (only census OR only PIT) must still block and leave no path behind
    monkeypatch.setattr(dpv.dev_pack_census, 'SUPPORTED_DOMAINS', ('au',))
    with pytest.raises(dpv.AttestationRefused, match='blocked'):
        dpv.issue_attestation(ctx['ctl'], 'au', verified_report, allowed_roots=(ctx['data_root'],))
    assert not (ctx['ctl'] / 'learning' / 'v2' / 'packs').exists()  # 簽署 fixture 可能已建 learning/

    monkeypatch.setattr(dpv.dev_pack_census, 'SUPPORTED_DOMAINS', ())
    monkeypatch.setattr(dpv.dev_pack_pit, 'SUPPORTED_PIT_DOMAINS', ('au',))
    with pytest.raises(dpv.AttestationRefused, match='blocked'):
        dpv.issue_attestation(ctx['ctl'], 'au', verified_report, allowed_roots=(ctx['data_root'],))
    assert not (ctx['ctl'] / 'learning' / 'v2' / 'packs').exists()  # 簽署 fixture 可能已建 learning/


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
