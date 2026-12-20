"""Independent dev-pack verifier and atomic attestation publisher (PR2a).

Default mode is diagnostic-only (``audit_pack()`` never writes files).
``issue_attestation()`` writes ``learning/v2/packs/<domain>.verification.json`` ONLY when
every check passes, producer and verifier identities are independent, and a verified
signoff provenance record exists.

Signoff provenance requires an Astra or Sol review delegation with matching hashes.

PR2a safety gate & PR2b prerequisites (DO NOT open any domain before fixing):
``issue_attestation()`` refuses every domain not listed in both
``dev_pack_census.SUPPORTED_DOMAINS`` and ``dev_pack_pit.SUPPORTED_PIT_DOMAINS``
(both empty in PR2a). Before enabling any domain in PR2b, both Astra findings below
MUST be fixed (original Astra review line numbers):
- 結果檔綁 pack SHA（Astra 覆核 dev_pack_verifier.py:395）：
  ``verify_result_artifact()`` currently checks only domain/status/verified and does
  not bind result artifacts to ``pack_sha256``, allowing reuse across packs.
- 缺結果實檔唔准簽（Astra 覆核 dev_pack_verifier.py:532、930）：
  ``verify_attestation_fields()`` calls ``verify_result_artifact(..., require_file=False)``,
  and ``issue_attestation()`` delegates to it, allowing issuance without real
  census/PIT result files and occupying the non-overwritable attestation path.
- 內部寫檔函數可被直接呼叫（Astra 第三輪 dev_pack_verifier.py:610–640）：
  ``publish_atomic_exclusive()`` 本身唔檢查 domain；開放前要令佢只可以經
  ``issue_attestation()`` 用（例如要求帶 issue_attestation 內部產生嘅一次性 token）。
  PR2a 期間安全，因為 ``learning_v2_run.verify_pack()`` 對所有 domain 一律阻塞。
- 檢查後至開檔前嘅父目錄替換競態（Astra 第三輪 :293–304）：開放前改用
  ``os.open(dir_fd=...)`` 逐層 O_NOFOLLOW 開目錄再開檔，消除 TOCTOU。
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
import tempfile

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
for _p in (str(HERE), str(REPO)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import dev_inventory  # noqa: E402
import dev_pack_census  # noqa: E402
import dev_pack_pit  # noqa: E402
import learning_signoff  # noqa: E402
import wongchoi_paths  # noqa: E402
from learning_chain import canonical, fsync_dir, verify_chain  # noqa: E402

PACK_SCHEMA = 'learning-v2-pack-verification/v1'
ATTESTATION_VERSION = 2
VERIFIER_VERSION = 'dev-pack-verifier/v1'
RACING_DOMAINS = ('au', 'hkjc')
SPORTS_DOMAINS = ('nba', 'tennis')
DEV_BOUNDS = {'au': ('2026-08-05', dev_inventory.AU_REPLAY_END.isoformat()),
              'hkjc': ('2020-09-01', '2024-07-31')}
MIN_DEV_DAYS = {'au': 80, 'hkjc': 300}

EXTERNAL_VOLUME = Path('/Volumes/Kelvin Hardisk 1')
EXTERNAL_ARCHIVE_ROOT = EXTERNAL_VOLUME / 'WongChoi-Archive'

POLICY_FILES = ('dev_pack_census.py', 'dev_pack_pit.py', 'dev_pack_verifier.py')

ALLOWED_EVIDENCE_TYPES = frozenset({
    'census',
    'source_manifest',
    'pit_lineage',
    'snapshot_manifest',
    'invariance_report',
    'official_calendar',
    'official_results',
    'racecard_snapshot',
})

SIGNOFF_LIMITATION = (
    'learning_signoff.find_provenance() 淨係接受 codex_delegations.jsonl 入面 '
    'role=review／review_sol、ok=True 同 Astra／Sol 模型；其他模型及人手簽署不接受'
)

_HEX64 = re.compile(r'^[0-9a-f]{64}$')
compare_census = dev_pack_census.compare_census


class AttestationRefused(RuntimeError):
    """Raised when issue_attestation refuses to write an unverified attestation."""


class AttestationCollision(RuntimeError):
    """Raised when an attestation target already exists with different bytes or symlink."""


def _crash_point(name: str) -> None:
    """Test-only crash injection hook; no-op in production."""


def _sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _sha256_regular_file(path: Path) -> str:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise ValueError(f'not a regular file: {path}')
        digest = hashlib.sha256()
        with os.fdopen(fd, 'rb') as fh:
            fd = -1
            for chunk in iter(lambda: fh.read(1024 * 1024), b''):
                digest.update(chunk)
        return digest.hexdigest()
    finally:
        if fd != -1:
            os.close(fd)


def policy_sha256() -> str:
    """Digest of the verifier policy implementation files."""
    digests = {name: _sha256_regular_file(HERE / name) for name in POLICY_FILES}
    return _sha256_bytes(canonical(digests).encode('utf-8'))


def allowed_evidence_roots(extra_roots=()) -> tuple[Path, ...]:
    """Whitelisted roots for evidence files: data root + external archive research dir."""
    candidates = (
        wongchoi_paths.DATA_ROOT,
        wongchoi_paths.AU_RACING,
        wongchoi_paths.HK_RACING,
        wongchoi_paths.NBA_ANALYSIS,
        wongchoi_paths.TENNIS_ANALYSIS,
        wongchoi_paths.SNAPSHOT_ARCHIVE_ROOT,
        EXTERNAL_ARCHIVE_ROOT,
        *extra_roots,
    )
    seen, out = set(), []
    for root in candidates:
        if root is None:
            continue
        p = Path(root)
        key = os.path.normpath(str(p))
        if key not in seen:
            seen.add(key)
            out.append(p)
    return tuple(out)


def _has_symlink_within(root: Path, target: Path) -> bool:
    """Return True if target, root, or any parent between target and root is a symlink."""
    try:
        root_real = os.path.realpath(root)
    except OSError:
        return True
    try:
        if stat.S_ISLNK(os.lstat(root).st_mode):
            return True
    except FileNotFoundError:
        pass
    except OSError:
        return True
    try:
        Path(os.path.normpath(str(target))).relative_to(Path(os.path.normpath(str(root))))
    except ValueError:
        return True
    cur = target
    while True:
        try:
            if stat.S_ISLNK(os.lstat(cur).st_mode):
                return True
        except FileNotFoundError:
            pass
        except OSError:
            return True
        try:
            cur_real = os.path.realpath(cur)
        except OSError:
            return True
        if cur_real == root_real or cur.parent == cur:
            return False
        cur = cur.parent


def _is_macos_system_symlink(path: Path) -> bool:
    """Return True only for stock macOS root symlinks (/var, /tmp, /etc -> private/*)."""
    if sys.platform != 'darwin':
        return False
    key = str(path)
    if key not in ('/var', '/tmp', '/etc'):
        return False
    try:
        return os.readlink(path) == f'private{key}'
    except OSError:
        return False


def _has_symlink_component(path: Path) -> bool:
    """Return True if path or any ancestor component is a symlink (fail-closed on OSError)."""
    cur = Path(os.path.normpath(str(path)))
    while True:
        try:
            if stat.S_ISLNK(os.lstat(cur).st_mode) and not _is_macos_system_symlink(cur):
                return True
        except FileNotFoundError:
            pass
        except OSError:
            return True
        if cur.parent == cur:
            return False
        cur = cur.parent


def _paths_overlap(a: Path, b: Path) -> bool:
    """Return True if either path is equal to or nested under the other."""
    try:
        a.relative_to(b)
        return True
    except ValueError:
        pass
    try:
        b.relative_to(a)
        return True
    except ValueError:
        return False


def _validate_allowed_roots(roots: tuple[Path, ...]) -> tuple[list[tuple[Path, Path]] | None, str | None]:
    """Validate all whitelisted roots upfront; reject entire whitelist on symlink or alias overlap."""
    resolved_roots: list[tuple[Path, Path]] = []
    for root in roots:
        if not root.is_absolute() or '..' in root.parts:
            return None, 'evidence_path_not_allowed'
        norm_root = Path(os.path.normpath(str(root)))
        if _has_symlink_component(norm_root):
            return None, 'evidence_symlink_rejected'
        try:
            root_real = Path(os.path.realpath(norm_root))
        except OSError:
            return None, 'evidence_symlink_rejected'
        resolved_roots.append((norm_root, root_real))
    for i in range(len(resolved_roots)):
        norm_i, real_i = resolved_roots[i]
        for j in range(i + 1, len(resolved_roots)):
            norm_j, real_j = resolved_roots[j]
            if _paths_overlap(real_i, real_j) and not _paths_overlap(norm_i, norm_j):
                return None, 'evidence_symlink_rejected'
    return resolved_roots, None


def validate_allowed_path(raw_path, *, allowed_roots=None) -> tuple[bool, str | None]:
    """Validate that a file path is absolute, inside allowed roots, regular, and non-symlink."""
    if not isinstance(raw_path, str) or not raw_path.strip():
        return False, 'evidence_path_invalid'
    path = Path(raw_path)
    if not path.is_absolute() or '..' in path.parts:
        return False, 'evidence_path_not_allowed'
    if str(path).startswith(str(EXTERNAL_VOLUME) + '/') and not os.path.ismount(EXTERNAL_VOLUME):
        return False, 'external_volume_not_mounted'
    roots = tuple(Path(r) for r in (allowed_roots if allowed_roots is not None else allowed_evidence_roots()))
    try:
        resolved = Path(os.path.realpath(path))
    except OSError:
        return False, 'evidence_path_not_allowed'
    if str(resolved).startswith(str(EXTERNAL_VOLUME) + '/') and not os.path.ismount(EXTERNAL_VOLUME):
        return False, 'external_volume_not_mounted'
    validated_roots, roots_err = _validate_allowed_roots(roots)
    if roots_err is not None or validated_roots is None:
        return False, roots_err or 'evidence_path_not_allowed'
    norm_path = Path(os.path.normpath(str(path)))
    if _has_symlink_component(norm_path):
        return False, 'evidence_symlink_rejected'
    matched_root_real = None
    for _norm_root, root_real in validated_roots:
        try:
            resolved.relative_to(root_real)
        except ValueError:
            continue
        matched_root_real = root_real
        break
    if matched_root_real is None:
        return False, 'evidence_path_not_allowed'
    return True, None


def validate_evidence_entry(entry, *, allowed_roots=None) -> tuple[bool, str | None, dict]:
    """Validate one ``evidence`` entry: allowed type, whitelisted non-symlink path, SHA256."""
    if not isinstance(entry, Mapping):
        return False, 'evidence_entry_invalid', {'entry': str(entry)}
    ev_type = entry.get('type')
    if ev_type not in ALLOWED_EVIDENCE_TYPES:
        return False, 'evidence_type_invalid', {'type': ev_type}
    raw_path = entry.get('path')
    expected_sha = entry.get('sha256')
    if not isinstance(expected_sha, str) or not _HEX64.fullmatch(expected_sha):
        return False, 'evidence_sha_invalid', {'path': raw_path}
    path_ok, path_reason = validate_allowed_path(raw_path, allowed_roots=allowed_roots)
    if not path_ok:
        return False, path_reason, {'path': raw_path}
    path = Path(raw_path)
    try:
        st = os.lstat(path)
    except OSError:
        return False, 'evidence_missing', {'path': raw_path}
    if not stat.S_ISREG(st.st_mode):
        return False, 'evidence_not_regular_file', {'path': raw_path}
    try:
        actual_sha = _sha256_regular_file(path)
    except (OSError, ValueError):
        return False, 'evidence_missing', {'path': raw_path}
    if actual_sha != expected_sha:
        return False, 'evidence_sha_mismatch', {'path': raw_path}
    return True, None, {'type': ev_type, 'path': raw_path, 'sha256': expected_sha}


def _valid_identity(identity) -> bool:
    return (
        isinstance(identity, Mapping)
        and isinstance(identity.get('id'), str)
        and bool(identity['id'].strip())
    )


def check_independence(producer, verifier) -> tuple[bool, str | None]:
    """Ensure pack producer and verifier are present and distinct identities."""
    if not _valid_identity(producer):
        return False, 'producer_identity_missing'
    if not _valid_identity(verifier):
        return False, 'verifier_identity_missing'
    if producer['id'].strip() == verifier['id'].strip():
        return False, 'non_independent_verifier'
    p_thread = producer.get('thread_id')
    v_thread = verifier.get('thread_id')
    if p_thread and v_thread and str(p_thread).strip() == str(v_thread).strip():
        return False, 'non_independent_verifier'
    return True, None


def audit_result_body(doc: Mapping) -> dict:
    """Canonical audit result body hashed into ``audit_result_sha256`` and bound by signoff."""
    evidence = doc.get('evidence') if isinstance(doc.get('evidence'), list) else []
    norm_ev = sorted(
        [{'type': e.get('type'), 'path': e.get('path'), 'sha256': e.get('sha256')}
         for e in evidence if isinstance(e, Mapping)],
        key=lambda x: (str(x.get('type')), str(x.get('path')), str(x.get('sha256'))),
    )
    return {
        'schema': doc.get('schema'),
        'attestation_version': doc.get('attestation_version'),
        'verifier_version': doc.get('verifier_version'),
        'policy_sha256': doc.get('policy_sha256'),
        'domain': doc.get('domain'),
        'status': doc.get('status'),
        'race_completeness': doc.get('race_completeness'),
        'pit_provenance': doc.get('pit_provenance'),
        'blockers': list(doc.get('blockers')) if isinstance(doc.get('blockers'), list) else [],
        'diffs': dict(doc.get('diffs')) if isinstance(doc.get('diffs'), Mapping) else {},
        'census_result': doc.get('census_result'),
        'pit_result': doc.get('pit_result'),
        'pack_path': doc.get('pack_path'),
        'pack_sha256': doc.get('pack_sha256'),
        'allowed_dates_path': doc.get('allowed_dates_path'),
        'allowed_dates_sha256': doc.get('allowed_dates_sha256'),
        'census_path': doc.get('census_path'),
        'census_sha256': doc.get('census_sha256'),
        'inventory_sha256': doc.get('inventory_sha256'),
        'producer': doc.get('producer'),
        'verifier': doc.get('verifier'),
        'evidence': norm_ev,
        'sources': doc.get('sources'),
    }


def audit_result_sha256(doc: Mapping) -> str:
    """SHA-256 of the canonical audit result body (full audit output excluding signoff)."""
    return _sha256_bytes(canonical(audit_result_body(doc)).encode('utf-8'))


def _audit_result_consistent(att: Mapping, *, allow_signoff_blockers: bool = False) -> tuple[bool, str | None]:
    """Ensure top-level attestation/report fields match its sealed ``audit_result`` and SHA."""
    if 'audit_result' in att:
        sealed = att.get('audit_result')
        if not isinstance(sealed, Mapping):
            return False, 'audit_result_invalid'
        expected_body = audit_result_body(sealed)
        expected_sha = _sha256_bytes(canonical(expected_body).encode('utf-8'))
        if 'audit_result_sha256' in att and att.get('audit_result_sha256') != expected_sha:
            return False, 'audit_result_sha256_mismatch'
        actual_body = audit_result_body(att)
        for key in expected_body:
            if key in ('status', 'blockers'):
                continue
            if actual_body[key] != expected_body[key]:
                return False, 'audit_result_mismatch'
        if not allow_signoff_blockers:
            if actual_body['status'] != expected_body['status'] or actual_body['blockers'] != expected_body['blockers']:
                return False, 'audit_result_mismatch'
        else:
            exp_blockers = expected_body['blockers']
            act_blockers = actual_body['blockers']
            if act_blockers[:len(exp_blockers)] != exp_blockers:
                return False, 'audit_result_mismatch'
            extra = act_blockers[len(exp_blockers):]
            if not all(isinstance(b, Mapping) and str(b.get('reason', '')).startswith('signoff_') for b in extra):
                return False, 'audit_result_mismatch'
            if extra:
                if expected_body['status'] == 'verified' and actual_body['status'] != 'blocked':
                    return False, 'audit_result_mismatch'
                if expected_body['status'] != 'verified' and actual_body['status'] != expected_body['status']:
                    return False, 'audit_result_mismatch'
            elif actual_body['status'] != expected_body['status']:
                return False, 'audit_result_mismatch'
    elif 'audit_result_sha256' in att:
        if att.get('audit_result_sha256') != audit_result_sha256(att):
            return False, 'audit_result_sha256_mismatch'
    return True, None


def verify_result_artifact(
    att: Mapping,
    field_name: str,
    ev_type: str,
    *,
    domain: str,
    allowed_roots=None,
    require_file: bool = False,
) -> tuple[bool, str | None, dict]:
    """Verify ``census_result`` or ``pit_result`` status and (when present/required) file SHA."""
    res = att.get(field_name)
    if not isinstance(res, Mapping):
        return False, f'{field_name}_missing', {'field': field_name}
    if res.get('domain') != domain:
        return False, f'{field_name}_domain_mismatch', {'field': field_name, 'actual': res.get('domain')}
    if res.get('status') != 'verified' or res.get('verified') is not True:
        return False, f'{field_name}_not_verified', {'field': field_name, 'status': res.get('status')}
    raw_path = res.get('path')
    expected_sha = res.get('sha256')
    if not require_file and raw_path is None and expected_sha is None:
        return True, None, {'field': field_name, 'status': 'verified'}
    if not isinstance(raw_path, str) or not raw_path.strip():
        return False, f'{field_name}_path_missing', {'field': field_name}
    if not isinstance(expected_sha, str) or not _HEX64.fullmatch(expected_sha):
        return False, f'{field_name}_sha_invalid', {'field': field_name}
    evidence = att.get('evidence')
    if not isinstance(evidence, list) or not any(
        isinstance(e, Mapping)
        and e.get('type') == ev_type
        and e.get('path') == raw_path
        and e.get('sha256') == expected_sha
        for e in evidence
    ):
        return False, f'{field_name}_not_in_evidence', {'field': field_name, 'path': raw_path, 'type': ev_type}
    ev_ok, ev_reason, ev_detail = validate_evidence_entry(
        {'type': ev_type, 'path': raw_path, 'sha256': expected_sha},
        allowed_roots=allowed_roots,
    )
    if not ev_ok:
        return False, ev_reason, ev_detail
    try:
        raw, parsed = _read_regular_json(Path(raw_path))
    except (OSError, ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return False, f'{field_name}_file_invalid', {'field': field_name, 'path': raw_path, 'error': str(exc)}
    if _sha256_bytes(raw) != expected_sha:
        return False, f'{field_name}_sha_mismatch', {'field': field_name, 'path': raw_path}
    if (
        not isinstance(parsed, Mapping)
        or parsed.get('domain') != domain
        or parsed.get('status') != 'verified'
        or parsed.get('verified') is not True
    ):
        return False, f'{field_name}_not_verified', {
            'field': field_name,
            'path': raw_path,
            'file_status': parsed.get('status') if isinstance(parsed, Mapping) else None,
            'file_verified': parsed.get('verified') if isinstance(parsed, Mapping) else None,
        }
    return True, None, {'field': field_name, 'path': raw_path, 'sha256': expected_sha}


def signoff_payload(att: Mapping) -> dict:
    """Canonical payload bound by a verification signoff prompt (full audit result + SHA)."""
    base = att.get('audit_result') if isinstance(att.get('audit_result'), Mapping) else att
    body = audit_result_body(base)
    body['audit_result_sha256'] = _sha256_bytes(canonical(body).encode('utf-8'))
    return body


def make_signoff_prompt(att: Mapping) -> str:
    """Build the deterministic review brief hashed by ``learning_signoff.find_provenance()``."""
    return (
        'Review dev-pack verification attestation only; no model change or promotion. '
        'Finish with exactly one line VERDICT: SHIP or VERDICT: FIX.\n'
        + canonical(signoff_payload(att))
    )


def verify_signoff(
    control_root: Path,
    att: Mapping,
    signoff: Mapping | None = None,
    *,
    allow_signoff_blockers: bool = True,
) -> tuple[bool, str | None, dict]:
    """Verify attestation signoff using ``learning_signoff.find_provenance()``."""
    ar_ok, ar_reason = _audit_result_consistent(att, allow_signoff_blockers=allow_signoff_blockers)
    if not ar_ok:
        return False, ar_reason, {'limitation': SIGNOFF_LIMITATION}
    record = signoff if signoff is not None else att.get('signoff')
    if not isinstance(record, Mapping):
        return False, 'signoff_missing', {'limitation': SIGNOFF_LIMITATION}
    review = record.get('review')
    model = record.get('reviewer_model')
    review_sha = record.get('review_sha256')
    signed_at = record.get('signed_at')
    claimed_prov = record.get('provenance')
    if (
        record.get('verdict') != 'SHIP'
        or not isinstance(review, str)
        or learning_signoff.verdict(review) != 'SHIP'
        or not isinstance(model, str)
        or not isinstance(review_sha, str)
        or not _HEX64.fullmatch(review_sha)
        or _sha256_bytes(review.encode('utf-8')) != review_sha
        or not isinstance(signed_at, str)
        or not isinstance(claimed_prov, Mapping)
    ):
        return False, 'signoff_invalid', {'limitation': SIGNOFF_LIMITATION}
    prompt_sha = _sha256_bytes(make_signoff_prompt(att).encode('utf-8'))
    try:
        provenance = learning_signoff.find_provenance(
            Path(control_root), model, review_sha, signed_at, prompt_sha
        )
    except Exception as exc:
        return False, 'signoff_provenance_invalid', {
            'error': f'{type(exc).__name__}: {exc}',
            'limitation': SIGNOFF_LIMITATION,
        }
    if provenance != dict(claimed_prov):
        return False, 'signoff_provenance_mismatch', {'limitation': SIGNOFF_LIMITATION}
    producer = att.get('producer')
    if isinstance(producer, Mapping) and producer.get('thread_id'):
        if str(provenance.get('thread_id')).strip() == str(producer['thread_id']).strip():
            return False, 'signoff_same_as_producer', {'limitation': SIGNOFF_LIMITATION}
    return True, None, {'provenance': provenance, 'reviewer_model': model, 'prompt_sha256': prompt_sha}


def verify_attestation_fields(
    att: Mapping,
    *,
    domain: str,
    control_root: Path | None = None,
    allowed_roots=None,
    expected_verifier_version: str = VERIFIER_VERSION,
) -> tuple[bool, str | None, dict]:
    """Validate PR2a attestation metadata, audit result SHA, evidence allowlist, independence, and signoff."""
    if not isinstance(att, Mapping):
        return False, 'invalid_verification_evidence', {}
    if att.get('attestation_version') != ATTESTATION_VERSION:
        return False, 'legacy_attestation_unverified', {
            'detail': '舊證明格式缺少 PR2a verifier 版本、政策 SHA、來源清單或簽署，一律當未驗證'
        }
    if att.get('verifier_version') != expected_verifier_version:
        return False, 'verifier_version_mismatch', {
            'expected': expected_verifier_version,
            'actual': att.get('verifier_version'),
        }
    p_sha = att.get('policy_sha256')
    if not isinstance(p_sha, str) or not _HEX64.fullmatch(p_sha):
        return False, 'attestation_metadata_invalid', {'field': 'policy_sha256'}
    if p_sha != policy_sha256():
        return False, 'policy_sha256_mismatch', {'field': 'policy_sha256'}
    sources = att.get('sources')
    if not isinstance(sources, list) or not sources:
        return False, 'attestation_metadata_invalid', {'field': 'sources'}
    ind_ok, ind_reason = check_independence(att.get('producer'), att.get('verifier'))
    if not ind_ok:
        return False, ind_reason, {}
    if (
        att.get('status') != 'verified'
        or att.get('race_completeness') != 'verified'
        or att.get('pit_provenance') != 'verified'
        or att.get('blockers') != []
    ):
        return False, 'verification_incomplete', {}
    if not isinstance(att.get('audit_result'), Mapping):
        return False, 'audit_result_missing', {}
    ar_sha = att.get('audit_result_sha256')
    if not isinstance(ar_sha, str) or not _HEX64.fullmatch(ar_sha):
        return False, 'audit_result_sha256_invalid', {}
    ar_ok, ar_reason = _audit_result_consistent(att, allow_signoff_blockers=False)
    if not ar_ok:
        return False, ar_reason, {}
    evidence = att.get('evidence')
    if not isinstance(evidence, list) or not evidence:
        return False, 'verification_evidence_missing', {}
    for entry in evidence:
        ev_ok, ev_reason, ev_detail = validate_evidence_entry(entry, allowed_roots=allowed_roots)
        if not ev_ok:
            return False, ev_reason, ev_detail
    for field_name, ev_type in (('census_result', 'census'), ('pit_result', 'pit_lineage')):
        res_ok, res_reason, res_detail = verify_result_artifact(
            att, field_name, ev_type, domain=domain, allowed_roots=allowed_roots, require_file=False,
        )
        if not res_ok:
            return False, res_reason, res_detail
    if control_root is None:
        return False, 'signoff_control_root_missing', {}
    sig_ok, sig_reason, sig_detail = verify_signoff(Path(control_root), att, allow_signoff_blockers=False)
    if not sig_ok:
        return False, sig_reason, sig_detail
    return True, None, {'signoff': sig_detail}


def publish_atomic_exclusive(target: Path, raw: bytes, *, lock_path: Path | None = None) -> str:
    """Atomically publish ``raw`` to ``target`` without overwriting.

    Sequence: ``flock`` -> same-dir temp -> write + ``fsync`` -> ``chmod 0o444`` ->
    ``os.link(tmp, target)`` (exclusive) -> unlink tmp -> ``fsync_dir()``.
    Identical bytes retry is idempotent; differing bytes or symlinks raise ``AttestationCollision``.
    """
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    lock_file = Path(lock_path) if lock_path is not None else target.parent / f'.{target.name}.lock'
    with lock_file.open('a') as lock_fh:
        fcntl.flock(lock_fh, fcntl.LOCK_EX)
        try:
            if target.exists() or target.is_symlink():
                if target.is_symlink():
                    raise AttestationCollision(f'refusing symlink target: {target}')
                existing = target.read_bytes()
                if existing == raw:
                    return 'exists_identical'
                raise AttestationCollision(f'attestation already exists with different content: {target}')
            fd, tmp_name = tempfile.mkstemp(dir=target.parent, prefix=f'.{target.name}.tmp.')
            tmp = Path(tmp_name)
            try:
                with os.fdopen(fd, 'wb') as fh:
                    fh.write(raw)
                    fh.flush()
                    os.fsync(fh.fileno())
                _crash_point('after_tmp_fsync')
                os.chmod(tmp, 0o444)
                try:
                    os.link(tmp, target)
                except FileExistsError:
                    if target.is_symlink():
                        raise AttestationCollision(f'refusing symlink target: {target}')
                    if target.read_bytes() == raw:
                        return 'exists_identical'
                    raise AttestationCollision(f'attestation collision at link: {target}')
                _crash_point('after_link')
            finally:
                tmp.unlink(missing_ok=True)
            fsync_dir(target.parent)
            return 'published'
        finally:
            fcntl.flock(lock_fh, fcntl.LOCK_UN)


def _read_regular_json(path: Path) -> tuple[bytes, object]:
    p = Path(path)
    if str(p).startswith(str(EXTERNAL_VOLUME) + '/') and not os.path.ismount(EXTERNAL_VOLUME):
        raise OSError('external_volume_not_mounted')
    fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise ValueError('not_regular_file')
        with os.fdopen(fd, 'rb') as fh:
            fd = -1
            raw = fh.read()
    finally:
        if fd != -1:
            os.close(fd)
    return raw, json.loads(raw.decode('utf-8'))


def audit_pack(
    domain: str,
    *,
    pack_path: Path | None = None,
    allowed_dates_path: Path | None = None,
    census_path: Path | None = None,
    census_result_path: Path | None = None,
    pit_result_path: Path | None = None,
    dev_index=None,
    sources=None,
    control_root: Path | None = None,
    verifier: Mapping | None = None,
    signoff: Mapping | None = None,
    evidence: list[dict] | None = None,
    census_builder: Callable | None = None,
    pit_checker: Callable | None = None,
    allowed_roots=None,
) -> dict:
    """Diagnostic-only audit of a dev pack. Never writes verification.json."""
    report = {
        'schema': PACK_SCHEMA,
        'attestation_version': ATTESTATION_VERSION,
        'verifier_version': VERIFIER_VERSION,
        'policy_sha256': policy_sha256(),
        'domain': domain,
        'status': 'blocked',
        'race_completeness': 'blocked',
        'pit_provenance': 'blocked',
        'blockers': [],
        'diffs': {},
        'evidence': [],
        'sources': list(sources) if isinstance(sources, list) else [],
        'producer': None,
        'verifier': dict(verifier) if isinstance(verifier, Mapping) else None,
        'signoff': dict(signoff) if isinstance(signoff, Mapping) else None,
        'signoff_limitation': SIGNOFF_LIMITATION,
    }
    if domain in SPORTS_DOMAINS:
        report['status'] = 'pending_pack'
        report['race_completeness'] = 'unsupported'
        report['pit_provenance'] = 'unsupported'
        report['blockers'].append({
            'reason': 'pending_pack',
            'detail': 'full historical dev pack builder unavailable（球類唔套賽馬三元組）',
        })
        return report
    if domain not in RACING_DOMAINS:
        report['blockers'].append({'reason': 'unknown_domain', 'detail': f'未知 domain：{domain!r}'})
        return report

    def block(reason: str, detail=None):
        entry = {'reason': reason}
        if detail is not None:
            entry['detail'] = detail
        report['blockers'].append(entry)

    # 1. Independent expected census (never passed pack).
    builder = census_builder or dev_pack_census.build_expected_census
    expected_census = builder(domain, dev_index, sources)
    if expected_census.get('status') == 'unsupported':
        report['race_completeness'] = 'unsupported'
        block(expected_census.get('reason', f'{domain}_census_builder_unsupported'), expected_census.get('detail'))
    elif not expected_census.get('verified'):
        block(expected_census.get('reason', 'expected_census_not_verified'), expected_census.get('detail'))

    # 2. Load pack, dates, census.
    pack = allowed = census_doc = None
    pack_sha = dates_sha = census_sha = None
    if pack_path is None or allowed_dates_path is None or census_path is None:
        block('pack_inputs_missing')
    else:
        report['pack_path'] = str(pack_path)
        report['allowed_dates_path'] = str(allowed_dates_path)
        report['census_path'] = str(census_path)
        for key, p in (('pack', pack_path), ('dates', allowed_dates_path), ('census', census_path)):
            try:
                raw, parsed = _read_regular_json(Path(p))
            except OSError as exc:
                reason = 'external_volume_not_mounted' if 'external_volume_not_mounted' in str(exc) else f'{key}_missing'
                block(reason, str(exc))
                continue
            except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
                block(f'{key}_invalid', str(exc))
                continue
            if key == 'pack':
                pack_sha, pack = _sha256_bytes(raw), parsed
                report['pack_sha256'] = pack_sha
            elif key == 'dates':
                dates_sha, allowed = _sha256_bytes(raw), parsed
                report['allowed_dates_sha256'] = dates_sha
            else:
                census_sha, census_doc = _sha256_bytes(raw), parsed
                report['census_sha256'] = census_sha

    if isinstance(pack, Mapping):
        report['producer'] = pack.get('producer')
        ind_ok, ind_reason = check_independence(report['producer'], report['verifier'])
        if not ind_ok:
            block(ind_reason)
    elif pack is not None:
        block('pack_invalid')

    if allowed is not None:
        low, high = DEV_BOUNDS[domain]
        if (not isinstance(allowed, list) or not allowed or len(set(allowed)) != len(allowed)
                or any(not isinstance(d, str) or not low <= d <= high for d in allowed)):
            block('allowed_dates_outside_dev')
        elif len(allowed) < MIN_DEV_DAYS[domain]:
            block('too_few_dev_days', f'{len(allowed)} 日 < {MIN_DEV_DAYS[domain]}')

    # 3. Compare census vs pack (only meaningful once expected census is verified).
    if expected_census.get('verified') and isinstance(pack, Mapping):
        cmp_res = compare_census(expected_census, pack, domain=domain, allowed_dates=allowed)
        report['diffs']['census_vs_pack'] = cmp_res.get('diffs', {})
        if cmp_res.get('verified'):
            report['race_completeness'] = 'verified'
        else:
            block(cmp_res.get('reason') or 'census_mismatch', cmp_res.get('diffs'))
        if isinstance(census_doc, Mapping):
            doc_cmp = compare_census(expected_census, census_doc, domain=domain, allowed_dates=allowed)
            report['diffs']['census_vs_file'] = doc_cmp.get('diffs', {})
            if not doc_cmp.get('verified'):
                report['race_completeness'] = 'blocked'
                block('census_file_mismatch', doc_cmp.get('diffs'))

    # 4. Frozen dev_inventory chain binding.
    if control_root is None:
        block('control_root_missing')
    else:
        try:
            frozen = [r['inventory'] for r in verify_chain(Path(control_root), 'dev_inventories') if r.get('domain') == domain]
        except (OSError, ValueError, KeyError) as exc:
            block('inventory_chain_invalid', str(exc))
            frozen = []
        if len(frozen) != 1:
            block('no_frozen_inventory')
        else:
            inv = frozen[0]
            report['inventory_sha256'] = inv.get('sha256')
            if census_sha and inv.get('source_sha256') != census_sha:
                block('census_not_bound_to_inventory')
            if isinstance(allowed, list):
                expected_ids = sorted(allowed) if domain == 'au' else dev_inventory.hkjc_seasons()
                if [e.get('id') for e in inv.get('entries', [])] != expected_ids:
                    block('inventory_ids_mismatch')

    # 5. Evidence allowlist & SHA verification.
    ev_list = evidence if evidence is not None else []
    if not ev_list:
        block('verification_evidence_missing')
    else:
        validated_ev = []
        for entry in ev_list:
            ev_ok, ev_reason, ev_detail = validate_evidence_entry(entry, allowed_roots=allowed_roots)
            if not ev_ok:
                block(ev_reason, ev_detail)
            else:
                validated_ev.append(ev_detail)
        report['evidence'] = validated_ev

    # 6. PIT verification (default PR2a returns unsupported).
    if pit_checker is not None:
        pit_res = pit_checker(domain, pack)
    else:
        pit_res = dev_pack_pit.verify_feature_lineage(None, domain=domain, allow_generic=False)
    if pit_res.get('status') == 'unsupported':
        report['pit_provenance'] = 'unsupported'
        block(pit_res.get('reason', f'{domain}_pit_lineage_unsupported'), pit_res.get('detail'))
    elif pit_res.get('verified'):
        report['pit_provenance'] = 'verified'
    else:
        report['pit_provenance'] = 'blocked'
        block(pit_res.get('reason', 'pit_verification_failed'), pit_res.get('errors'))

    # 7. Bind full audit result (including census/PIT status, diffs, blockers) before signoff.
    if not report['sources']:
        block('sources_missing')
    report['census_result'] = {
        'domain': domain,
        'status': report['race_completeness'],
        'verified': report['race_completeness'] == 'verified',
        'reason': expected_census.get('reason') if report['race_completeness'] != 'verified' else None,
    }
    report['pit_result'] = {
        'domain': domain,
        'status': report['pit_provenance'],
        'verified': report['pit_provenance'] == 'verified',
        'reason': pit_res.get('reason') if report['pit_provenance'] != 'verified' else None,
    }
    for field_name, res_path, ev_type in (
        ('census_result', census_result_path, 'census'),
        ('pit_result', pit_result_path, 'pit_lineage'),
    ):
        if res_path is None:
            continue
        path_ok, path_reason = validate_allowed_path(str(res_path), allowed_roots=allowed_roots)
        if not path_ok:
            block(path_reason, {'field': field_name, 'path': str(res_path)})
            continue
        try:
            res_raw, res_parsed = _read_regular_json(Path(res_path))
        except (OSError, ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            block(f'{field_name}_file_invalid', {'path': str(res_path), 'error': str(exc)})
            continue
        res_sha = _sha256_bytes(res_raw)
        report[field_name]['path'] = str(res_path)
        report[field_name]['sha256'] = res_sha
        if (
            not isinstance(res_parsed, Mapping)
            or res_parsed.get('domain') != domain
            or res_parsed.get('status') != 'verified'
            or res_parsed.get('verified') is not True
        ):
            block(f'{field_name}_not_verified', {'path': str(res_path)})
            continue
        if not any(
            e.get('type') == ev_type and e.get('path') == str(res_path) and e.get('sha256') == res_sha
            for e in report['evidence']
        ):
            block(f'{field_name}_not_in_evidence', {'path': str(res_path), 'type': ev_type})

    if (
        not report['blockers']
        and report['race_completeness'] == 'verified'
        and report['pit_provenance'] == 'verified'
    ):
        report['status'] = 'verified'
    elif report['race_completeness'] == 'unsupported' or report['pit_provenance'] == 'unsupported':
        report['status'] = 'unsupported'
    else:
        report['status'] = 'blocked'
    sealed_body = audit_result_body(report)
    report['audit_result'] = sealed_body
    report['audit_result_sha256'] = _sha256_bytes(canonical(sealed_body).encode('utf-8'))

    # 8. Signoff provenance (required for attestation; audited diagnostically here).
    if control_root is not None and signoff is not None:
        sig_ok, sig_reason, sig_detail = verify_signoff(
            Path(control_root), report, signoff=signoff, allow_signoff_blockers=False,
        )
        if not sig_ok:
            block(sig_reason, sig_detail)
    else:
        block('signoff_missing', SIGNOFF_LIMITATION)

    if (
        not report['blockers']
        and report['race_completeness'] == 'verified'
        and report['pit_provenance'] == 'verified'
    ):
        report['status'] = 'verified'
    elif report['race_completeness'] == 'unsupported' or report['pit_provenance'] == 'unsupported':
        report['status'] = 'unsupported'
    else:
        report['status'] = 'blocked'
    return report


def issue_attestation(
    control_root: Path,
    domain: str,
    audit_report: Mapping,
    *,
    signoff: Mapping | None = None,
    allowed_roots=None,
) -> tuple[Path, str]:
    """Publish ``learning/v2/packs/<domain>.verification.json`` atomically iff fully verified."""
    if domain not in dev_pack_census.SUPPORTED_DOMAINS:
        raise AttestationRefused(
            f'blocked: domain {domain!r} not in dev_pack_census.SUPPORTED_DOMAINS'
        )
    if domain not in dev_pack_pit.SUPPORTED_PIT_DOMAINS:
        raise AttestationRefused(
            f'blocked: domain {domain!r} not in dev_pack_pit.SUPPORTED_PIT_DOMAINS'
        )
    if domain not in RACING_DOMAINS:
        raise AttestationRefused(f'domain {domain!r} not eligible for racing pack attestation')
    if not isinstance(audit_report, Mapping) or audit_report.get('domain') != domain:
        raise AttestationRefused('audit_report domain mismatch')
    if (
        audit_report.get('status') != 'verified'
        or audit_report.get('race_completeness') != 'verified'
        or audit_report.get('pit_provenance') != 'verified'
        or audit_report.get('blockers')
    ):
        raise AttestationRefused(f"audit_report not verified: {audit_report.get('blockers')}")
    if not isinstance(audit_report.get('audit_result'), Mapping) or not isinstance(audit_report.get('audit_result_sha256'), str):
        raise AttestationRefused('audit_report missing sealed audit_result or audit_result_sha256')
    ar_ok, ar_reason = _audit_result_consistent(audit_report, allow_signoff_blockers=False)
    if not ar_ok:
        raise AttestationRefused(f'audit_report tampered: {ar_reason}')

    required_keys = (
        'pack_path', 'pack_sha256', 'allowed_dates_path', 'allowed_dates_sha256',
        'census_path', 'census_sha256', 'inventory_sha256', 'policy_sha256',
        'verifier_version', 'sources', 'producer', 'verifier', 'evidence',
        'census_result', 'pit_result', 'audit_result', 'audit_result_sha256',
    )
    missing = [k for k in required_keys if not audit_report.get(k)]
    if missing:
        raise AttestationRefused(f'audit_report missing required fields: {missing}')

    att = {
        'schema': PACK_SCHEMA,
        'attestation_version': ATTESTATION_VERSION,
        'verifier_version': audit_report['verifier_version'],
        'policy_sha256': audit_report['policy_sha256'],
        'domain': domain,
        'status': 'verified',
        'blockers': [],
        'diffs': dict(audit_report.get('diffs')) if isinstance(audit_report.get('diffs'), Mapping) else {},
        'pack_path': audit_report['pack_path'],
        'pack_sha256': audit_report['pack_sha256'],
        'allowed_dates_path': audit_report['allowed_dates_path'],
        'allowed_dates_sha256': audit_report['allowed_dates_sha256'],
        'census_path': audit_report['census_path'],
        'census_sha256': audit_report['census_sha256'],
        'inventory_sha256': audit_report['inventory_sha256'],
        'race_completeness': 'verified',
        'pit_provenance': 'verified',
        'census_result': audit_report['census_result'],
        'pit_result': audit_report['pit_result'],
        'audit_result': audit_report['audit_result'],
        'audit_result_sha256': audit_report['audit_result_sha256'],
        'sources': audit_report['sources'],
        'producer': audit_report['producer'],
        'verifier': audit_report['verifier'],
        'evidence': audit_report['evidence'],
        'signoff': dict(signoff) if signoff is not None else audit_report.get('signoff'),
    }
    ok, reason, detail = verify_attestation_fields(
        att,
        domain=domain,
        control_root=Path(control_root),
        allowed_roots=allowed_roots,
        expected_verifier_version=VERIFIER_VERSION,
    )
    if not ok:
        raise AttestationRefused(f'{reason}: {detail}')

    raw = (canonical(att) + '\n').encode('utf-8')
    target = Path(control_root) / 'learning' / 'v2' / 'packs' / f'{domain}.verification.json'
    state = publish_atomic_exclusive(target, raw)
    return target, state
