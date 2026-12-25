"""Independent dev-pack verifier and atomic attestation publisher (PR2a/PR2b/PR2c).

Default and PR2c mode is **diagnostic-only**: ``audit_pack()`` never writes files, and
``issue_attestation()`` unconditionally raises ``AttestationRefused('blocked: ...')``
for every domain because ``dev_pack_census.SUPPORTED_DOMAINS`` and
``dev_pack_pit.SUPPORTED_PIT_DOMAINS`` remain empty pending formal signing review.

PR2c/PR2d2 hardening applied:
- Removed writable module global ``_PUBLISH_TOKENS`` and module-level token-returning
  ``_build_atomic_publisher()``; atomic publish capability is now created and consumed
  strictly inside ``_publish_verified_attestation()`` (gated on domain allowlist,
  ``SUPPORTED_DOMAINS`` / ``SUPPORTED_PIT_DOMAINS``, full ``verify_attestation_fields()``,
  target filename, and exact canonical payload match), and direct
  ``publish_atomic_exclusive()`` calls always raise ``AttestationRefused``.
- Hardened remaining TOCTOU file reads in ``dev_pack_census.py``, ``dev_pack_pit.py``,
  and ``learning_v2_run.py`` via ``_open_dir_nofollow`` / ``_open_regular_nofollow``.
- ``dev_pack_census.py`` filters CSV rows at byte level by header-located ``Date`` column
  without decoding other columns on out-of-range rows, cross-checks sealed prediction
  dates against snapshot manifest / path, removes circular-pack depth limits via iterative
  walk, and enforces RA calendar witness independence (path/SHA distinct from calendar &
  producer; ``observed_at`` strictly before racing day).
- ``dev_pack_pit.check_au_future_invariance()`` defaults to ``allow_synthetic=False`` and
  requires the real production builders (rejecting synthetic lambdas/stubs).
- Diagnostic-only domains (AU, HKJC census) report ``diagnostic_pass`` (never ``verified``)
  when every diagnostic check passes.

Remaining limits (honest status):
- HKJC PIT lineage adapter (``dev_pack_pit.py``) and NBA/Tennis census+PIT remain
  ``unsupported``.
- ``issue_attestation()`` stays unconditionally disabled until formal signing permissions
  and full historical original coverage are approved.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
import errno
import fcntl
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import stat
import sys
import threading
import time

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
from learning_chain import canonical, verify_chain  # noqa: E402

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

EXPECTED_RESULT_TYPES = {
    'census_result': 'census_result',
    'pit_result': 'pit_result',
}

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


def _cloexec_flag() -> int:
    return getattr(os, 'O_CLOEXEC', 0)


def _open_lock_at(name: str, flags: int, dir_fd: int) -> int:
    """macOS 幾條線同一刻用 dir_fd 建立同一個檔，輸咗嗰條會誤報 ENOENT（I238）。

    只再試有限次；資料夾真係刪咗就每次都 ENOENT，最後照樣拋出，唔會當成功。
    """
    for attempt in range(50):
        try:
            return os.open(name, flags, 0o600, dir_fd=dir_fd)
        except FileNotFoundError:
            if attempt == 49:
                raise
            time.sleep(0.002)
    raise AssertionError('unreachable')


def _open_dir_nofollow(path: Path) -> int:
    """Open an absolute directory step-by-step using ``O_DIRECTORY | O_NOFOLLOW``.

    Only stock macOS top-level system symlinks (``/var``, ``/tmp``, ``/etc -> private/*``)
    are traversed via ``private/<name>``; every other symlink raises ``OSError(ELOOP)``.
    """
    norm = Path(os.path.normpath(str(path)))
    if not norm.is_absolute() or '..' in norm.parts:
        raise ValueError(f'directory path must be absolute without ..: {path}')
    parts = norm.parts[1:]
    dir_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | _cloexec_flag()
    cur_fd = os.open('/', os.O_RDONLY | os.O_DIRECTORY | _cloexec_flag())
    try:
        for i, part in enumerate(parts):
            if i == 0 and _is_macos_system_symlink(Path('/') / part):
                priv_fd = os.open('private', dir_flags, dir_fd=cur_fd)
                os.close(cur_fd)
                cur_fd = priv_fd
                nxt_fd = os.open(part, dir_flags, dir_fd=cur_fd)
            else:
                nxt_fd = os.open(part, dir_flags, dir_fd=cur_fd)
            os.close(cur_fd)
            cur_fd = nxt_fd
        return cur_fd
    except Exception:
        os.close(cur_fd)
        raise


def _open_regular_nofollow(path: Path, *, root: Path | None = None) -> int:
    """Open a regular file without following symlinks in any directory component."""
    norm = Path(os.path.normpath(str(path)))
    if not norm.is_absolute() or '..' in norm.parts:
        raise ValueError(f'file path must be absolute without ..: {path}')
    if root is not None:
        norm = _norm_with_macos_root(norm)
        norm_root = _norm_with_macos_root(Path(root))
        if not norm_root.is_absolute() or '..' in norm_root.parts:
            raise ValueError(f'root path must be absolute without ..: {root}')
        rel_parts = norm.relative_to(norm_root).parts
        if not rel_parts:
            raise ValueError(f'not a regular file: {path}')
        dir_fd = _open_dir_nofollow(norm_root)
        dir_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | _cloexec_flag()
        try:
            for part in rel_parts[:-1]:
                nxt_fd = os.open(part, dir_flags, dir_fd=dir_fd)
                os.close(dir_fd)
                dir_fd = nxt_fd
            leaf = rel_parts[-1]
            fd = os.open(leaf, os.O_RDONLY | os.O_NOFOLLOW | _cloexec_flag(), dir_fd=dir_fd)
        finally:
            os.close(dir_fd)
    else:
        dir_fd = _open_dir_nofollow(norm.parent)
        try:
            fd = os.open(norm.name, os.O_RDONLY | os.O_NOFOLLOW | _cloexec_flag(), dir_fd=dir_fd)
        finally:
            os.close(dir_fd)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise ValueError(f'not a regular file: {path}')
        return fd
    except Exception:
        os.close(fd)
        raise


def _sha256_fd(fd: int) -> str:
    digest = hashlib.sha256()
    with os.fdopen(fd, 'rb') as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def _read_fd_bytes(fd: int) -> bytes:
    with os.fdopen(fd, 'rb') as fh:
        return fh.read()


def _sha256_regular_file(path: Path, *, root: Path | None = None) -> str:
    fd = _open_regular_nofollow(Path(path), root=root)
    return _sha256_fd(fd)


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


def _norm_with_macos_root(path: Path) -> Path:
    """Resolve only stock macOS ``/var``, ``/tmp``, ``/etc -> /private/*`` root aliases."""
    norm = Path(os.path.normpath(str(path)))
    if len(norm.parts) >= 2 and _is_macos_system_symlink(Path('/') / norm.parts[1]):
        return Path('/private', *norm.parts[1:])
    return norm


def _match_allowed_root(raw_path, *, allowed_roots=None) -> tuple[bool, str | None, Path | None]:
    """Validate allowed path and return ``(ok, reason, matched_norm_root)``."""
    if not isinstance(raw_path, str) or not raw_path.strip():
        return False, 'evidence_path_invalid', None
    path = Path(raw_path)
    if not path.is_absolute() or '..' in path.parts:
        return False, 'evidence_path_not_allowed', None
    if str(path).startswith(str(EXTERNAL_VOLUME) + '/') and not os.path.ismount(EXTERNAL_VOLUME):
        return False, 'external_volume_not_mounted', None
    roots = tuple(Path(r) for r in (allowed_roots if allowed_roots is not None else allowed_evidence_roots()))
    try:
        resolved = Path(os.path.realpath(path))
    except OSError:
        return False, 'evidence_path_not_allowed', None
    if str(resolved).startswith(str(EXTERNAL_VOLUME) + '/') and not os.path.ismount(EXTERNAL_VOLUME):
        return False, 'external_volume_not_mounted', None
    validated_roots, roots_err = _validate_allowed_roots(roots)
    if roots_err is not None or validated_roots is None:
        return False, roots_err or 'evidence_path_not_allowed', None
    norm_path = Path(os.path.normpath(str(path)))
    if _has_symlink_component(norm_path):
        return False, 'evidence_symlink_rejected', None
    sys_norm_path = _norm_with_macos_root(norm_path)
    matched_norm_root = None
    for norm_root, root_real in validated_roots:
        sys_norm_root = _norm_with_macos_root(norm_root)
        try:
            resolved.relative_to(root_real)
            sys_norm_path.relative_to(sys_norm_root)
        except ValueError:
            continue
        matched_norm_root = sys_norm_root
        break
    if matched_norm_root is None:
        return False, 'evidence_path_not_allowed', None
    return True, None, matched_norm_root


def validate_allowed_path(raw_path, *, allowed_roots=None) -> tuple[bool, str | None]:
    """Validate that a file path is absolute, inside allowed roots, regular, and non-symlink."""
    ok, reason, _ = _match_allowed_root(raw_path, allowed_roots=allowed_roots)
    return ok, reason


def validate_evidence_entry(entry, *, allowed_roots=None) -> tuple[bool, str | None, dict]:
    """Validate one ``evidence`` entry: allowed type, whitelisted non-symlink path, SHA256.

    Opens the file once via step-by-step ``dir_fd`` + ``O_NOFOLLOW`` from its matched
    allowed root so parent-directory symlink swaps cannot race past validation.
    """
    if not isinstance(entry, Mapping):
        return False, 'evidence_entry_invalid', {'entry': str(entry)}
    ev_type = entry.get('type')
    if ev_type not in ALLOWED_EVIDENCE_TYPES:
        return False, 'evidence_type_invalid', {'type': ev_type}
    raw_path = entry.get('path')
    expected_sha = entry.get('sha256')
    if not isinstance(expected_sha, str) or not _HEX64.fullmatch(expected_sha):
        return False, 'evidence_sha_invalid', {'path': raw_path}
    path_ok, path_reason, matched_root = _match_allowed_root(raw_path, allowed_roots=allowed_roots)
    if not path_ok or matched_root is None:
        return False, path_reason or 'evidence_path_not_allowed', {'path': raw_path}
    try:
        fd = _open_regular_nofollow(Path(raw_path), root=matched_root)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            return False, 'evidence_symlink_rejected', {'path': raw_path}
        if exc.errno == errno.ENOTDIR:
            return False, 'evidence_not_regular_file', {'path': raw_path}
        return False, 'evidence_missing', {'path': raw_path}
    except ValueError:
        return False, 'evidence_not_regular_file', {'path': raw_path}
    actual_sha = _sha256_fd(fd)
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


def _normalize_sources(sources) -> list:
    """Normalize ``list`` or ``Mapping`` sources into a JSON-safe list preserving source names."""
    if isinstance(sources, list):
        return list(sources)
    if isinstance(sources, Mapping):
        out = []
        for k, v in sorted(sources.items()):
            if isinstance(v, (Mapping, list)):
                out.append({'name': str(k), 'present': bool(v), 'count': len(v)})
            elif callable(v):
                out.append({'name': str(k), 'present': True, 'kind': 'callable'})
            else:
                out.append({'name': str(k), 'present': v not in (None, '', False)})
        return out
    return []


def _has_usable_sources(sources) -> bool:
    if isinstance(sources, list):
        return bool(sources)
    if isinstance(sources, Mapping):
        if not sources:
            return False
        return any(
            v.get('present') is True
            for v in _normalize_sources(sources)
            if isinstance(v, Mapping)
        )
    return False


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
        'future_invariance': doc.get('future_invariance'),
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
                if expected_body['status'] in ('verified', 'diagnostic_pass') and actual_body['status'] != 'blocked':
                    return False, 'audit_result_mismatch'
                if expected_body['status'] not in ('verified', 'diagnostic_pass') and actual_body['status'] != expected_body['status']:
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
    expected_pack_sha256: str | None = None,
) -> tuple[bool, str | None, dict]:
    """Verify ``census_result`` or ``pit_result`` type, status, ``pack_sha256`` binding, and file SHA."""
    expected_result_type = EXPECTED_RESULT_TYPES.get(field_name)
    if expected_result_type is None:
        return False, f'{field_name}_type_invalid', {'field': field_name}
    res = att.get(field_name)
    if not isinstance(res, Mapping):
        return False, f'{field_name}_missing', {'field': field_name}
    if res.get('result_type') != expected_result_type:
        return False, f'{field_name}_type_mismatch', {
            'field': field_name,
            'expected': expected_result_type,
            'actual': res.get('result_type'),
        }
    if res.get('domain') != domain:
        return False, f'{field_name}_domain_mismatch', {'field': field_name, 'actual': res.get('domain')}
    if res.get('status') != 'verified' or res.get('verified') is not True:
        return False, f'{field_name}_not_verified', {'field': field_name, 'status': res.get('status')}
    expected_pack_sha = expected_pack_sha256 if expected_pack_sha256 is not None else att.get('pack_sha256')
    if not isinstance(expected_pack_sha, str) or not _HEX64.fullmatch(expected_pack_sha):
        return False, f'{field_name}_pack_sha_invalid', {'field': field_name}
    meta_pack_sha = res.get('pack_sha256')
    if meta_pack_sha != expected_pack_sha:
        return False, f'{field_name}_pack_sha_mismatch', {
            'field': field_name,
            'expected': expected_pack_sha,
            'actual': meta_pack_sha,
        }
    raw_path = res.get('path')
    expected_sha = res.get('sha256')
    if not require_file and raw_path is None and expected_sha is None:
        return True, None, {'field': field_name, 'status': 'verified', 'pack_sha256': expected_pack_sha}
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
    path_ok, path_reason, matched_root = _match_allowed_root(raw_path, allowed_roots=allowed_roots)
    if not path_ok or matched_root is None:
        return False, path_reason or 'evidence_path_not_allowed', {'path': raw_path}
    try:
        fd = _open_regular_nofollow(Path(raw_path), root=matched_root)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            return False, 'evidence_symlink_rejected', {'path': raw_path}
        if exc.errno == errno.ENOTDIR:
            return False, 'evidence_not_regular_file', {'path': raw_path}
        return False, f'{field_name}_file_invalid', {'field': field_name, 'path': raw_path, 'error': str(exc)}
    except ValueError as exc:
        return False, 'evidence_not_regular_file', {'field': field_name, 'path': raw_path, 'error': str(exc)}
    try:
        raw = _read_fd_bytes(fd)
        parsed = json.loads(raw.decode('utf-8'))
    except (OSError, ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return False, f'{field_name}_file_invalid', {'field': field_name, 'path': raw_path, 'error': str(exc)}
    if _sha256_bytes(raw) != expected_sha:
        return False, f'{field_name}_sha_mismatch', {'field': field_name, 'path': raw_path}
    if not isinstance(parsed, Mapping) or parsed.get('result_type') != expected_result_type:
        return False, f'{field_name}_type_mismatch', {
            'field': field_name,
            'path': raw_path,
            'expected': expected_result_type,
            'actual': parsed.get('result_type') if isinstance(parsed, Mapping) else None,
        }
    if (
        parsed.get('domain') != domain
        or parsed.get('status') != 'verified'
        or parsed.get('verified') is not True
    ):
        return False, f'{field_name}_not_verified', {
            'field': field_name,
            'path': raw_path,
            'file_status': parsed.get('status') if isinstance(parsed, Mapping) else None,
            'file_verified': parsed.get('verified') if isinstance(parsed, Mapping) else None,
        }
    if parsed.get('pack_sha256') != expected_pack_sha:
        return False, f'{field_name}_pack_sha_mismatch', {
            'field': field_name,
            'path': raw_path,
            'expected': expected_pack_sha,
            'actual': parsed.get('pack_sha256'),
        }
    return True, None, {'field': field_name, 'path': raw_path, 'sha256': expected_sha, 'pack_sha256': expected_pack_sha}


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
    pack_domain: str | None = None,
) -> tuple[bool, str | None, dict]:
    """Validate PR2a attestation metadata, domain gate, audit result SHA, evidence allowlist, independence, and signoff."""
    if not isinstance(att, Mapping):
        return False, 'invalid_verification_evidence', {}
    if not isinstance(domain, str) or domain not in dev_pack_census.ALL_DOMAINS:
        return False, 'unknown_domain', {'domain': domain}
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
    if att.get('domain') != domain:
        return False, 'attestation_domain_mismatch', {'expected': domain, 'actual': att.get('domain')}
    if pack_domain is not None and pack_domain != domain:
        return False, 'pack_domain_mismatch', {'expected': domain, 'actual': pack_domain}
    if 'pack_domain' in att and att.get('pack_domain') != domain:
        return False, 'pack_domain_mismatch', {'expected': domain, 'actual': att.get('pack_domain')}
    if domain not in dev_pack_census.SUPPORTED_DOMAINS:
        return False, f'{domain}_census_builder_unsupported', {'domain': domain}
    if domain not in dev_pack_pit.SUPPORTED_PIT_DOMAINS:
        return False, f'{domain}_pit_lineage_unsupported', {'domain': domain}
    sources = att.get('sources')
    if not _has_usable_sources(sources):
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
    if att['audit_result'].get('domain') != domain:
        return False, 'attestation_domain_mismatch', {
            'field': 'audit_result.domain',
            'expected': domain,
            'actual': att['audit_result'].get('domain'),
        }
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
            att,
            field_name,
            ev_type,
            domain=domain,
            allowed_roots=allowed_roots,
            require_file=True,
            expected_pack_sha256=att.get('pack_sha256'),
        )
        if not res_ok:
            return False, res_reason, res_detail
    if control_root is None:
        return False, 'signoff_control_root_missing', {}
    sig_ok, sig_reason, sig_detail = verify_signoff(Path(control_root), att, allow_signoff_blockers=False)
    if not sig_ok:
        return False, sig_reason, sig_detail
    return True, None, {'signoff': sig_detail}


def _read_existing_regular_at(dir_fd: int, name: str, target: Path) -> bytes | None:
    """Read existing regular file relative to ``dir_fd`` without following symlinks."""
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | _cloexec_flag(), dir_fd=dir_fd)
    except FileNotFoundError:
        return None
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise AttestationCollision(f'refusing symlink target: {target}') from exc
        raise
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise AttestationCollision(f'refusing non-regular target: {target}')
    except Exception:
        os.close(fd)
        raise
    return _read_fd_bytes(fd)


def _create_temp_at(dir_fd: int, prefix: str) -> tuple[int, str]:
    """Create a unique temp file exclusively inside ``dir_fd`` without following symlinks."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | _cloexec_flag()
    for _ in range(64):
        name = f'{prefix}{secrets.token_hex(8)}'
        try:
            fd = os.open(name, flags, 0o600, dir_fd=dir_fd)
            return fd, name
        except FileExistsError:
            continue
    raise RuntimeError('unable to allocate unique temporary attestation file')


def _publish_verified_attestation(
    target: Path,
    raw: bytes,
    *,
    domain: str,
    attestation: Mapping,
    control_root: Path,
    allowed_roots=None,
    lock_path: Path | None = None,
    pack_domain: str | None = None,
) -> str:
    """Verify domain/attestation gates and publish atomically with an ephemeral in-frame capability.

    No module-level token factory or reusable token exists: the single-use
    ``secrets.token_hex(32)`` capability is created, verified, consumed, and discarded
    strictly inside this frame, only after ``SUPPORTED_DOMAINS``,
    ``SUPPORTED_PIT_DOMAINS``, ``verify_attestation_fields()``, target filename, and
    canonical payload match all pass.
    """
    if not isinstance(domain, str) or domain not in dev_pack_census.ALL_DOMAINS:
        raise AttestationRefused(f'blocked: unknown domain {domain!r}')
    if domain not in dev_pack_census.SUPPORTED_DOMAINS:
        raise AttestationRefused(f'blocked: domain {domain!r} not in SUPPORTED_DOMAINS')
    if domain not in dev_pack_pit.SUPPORTED_PIT_DOMAINS:
        raise AttestationRefused(f'blocked: domain {domain!r} not in SUPPORTED_PIT_DOMAINS')
    target_path = Path(target)
    if target_path.name != f'{domain}.verification.json':
        raise AttestationRefused(
            f'blocked: target filename {target_path.name!r} does not match domain {domain!r}'
        )
    ok, reason, _ = verify_attestation_fields(
        attestation,
        domain=domain,
        control_root=control_root,
        allowed_roots=allowed_roots,
        pack_domain=pack_domain,
    )
    if not ok:
        raise AttestationRefused(f'blocked: {reason}')
    raw_bytes = bytes(raw)
    expected_raw = (canonical(attestation) + '\n').encode('utf-8')
    if not hmac.compare_digest(raw_bytes, expected_raw):
        raise AttestationRefused('blocked: publish payload does not match verified attestation')

    norm_target = os.path.normpath(str(target_path))
    raw_sha = _sha256_bytes(raw_bytes)
    capability_token = secrets.token_hex(32)
    bound_domain = domain
    consumed = False
    cap_lock = threading.Lock()

    def _publish_once(token: str) -> str:
        nonlocal consumed
        if not isinstance(token, str) or not hmac.compare_digest(token, capability_token):
            raise AttestationRefused('invalid or forged atomic publish capability token')
        with cap_lock:
            if consumed:
                raise AttestationRefused('atomic publish capability token already consumed')
            consumed = True

        try:
            dir_fd = _open_dir_nofollow(target_path.parent)
        except FileNotFoundError as exc:
            raise AttestationRefused(f'blocked: target directory missing (no mkdir): {target_path.parent}') from exc
        except OSError as exc:
            if exc.errno in (errno.ELOOP, errno.ENOTDIR):
                raise AttestationCollision(f'refusing symlink parent directory: {target_path.parent}') from exc
            raise
        lock_dir_fd = -1
        lock_fd = -1
        try:
            lock_flags = os.O_CREAT | os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW | _cloexec_flag()
            if lock_path is None:
                lock_name = f'.{target_path.name}.lock'
                try:
                    lock_fd = _open_lock_at(lock_name, lock_flags, dir_fd)
                except OSError as exc:
                    if exc.errno == errno.ELOOP:
                        raise AttestationCollision(
                            f'refusing symlink lock file: {target_path.parent / lock_name}'
                        ) from exc
                    raise
            else:
                lp = Path(lock_path)
                try:
                    lock_dir_fd = _open_dir_nofollow(lp.parent)
                except FileNotFoundError as exc:
                    raise AttestationRefused(f'blocked: lock directory missing (no mkdir): {lp.parent}') from exc
                except OSError as exc:
                    if exc.errno in (errno.ELOOP, errno.ENOTDIR):
                        raise AttestationCollision(f'refusing symlink lock parent directory: {lp.parent}') from exc
                    raise
                try:
                    lock_fd = _open_lock_at(lp.name, lock_flags, lock_dir_fd)
                except OSError as exc:
                    if exc.errno == errno.ELOOP:
                        raise AttestationCollision(f'refusing symlink lock file: {lp}') from exc
                    raise
            fcntl.flock(lock_fd, fcntl.LOCK_EX)
            try:
                if (
                    bound_domain != domain
                    or os.path.normpath(str(target_path)) != norm_target
                    or _sha256_bytes(raw_bytes) != raw_sha
                ):
                    raise AttestationRefused('publish target, domain, or payload mismatch')
                existing = _read_existing_regular_at(dir_fd, target_path.name, target_path)
                if existing is not None:
                    if existing == raw_bytes:
                        return 'exists_identical'
                    raise AttestationCollision(f'attestation already exists with different content: {target_path}')
                tmp_fd, tmp_name = _create_temp_at(dir_fd, f'.{target_path.name}.tmp.')
                try:
                    with os.fdopen(tmp_fd, 'wb') as fh:
                        tmp_fd = -1
                        fh.write(raw_bytes)
                        fh.flush()
                        os.fsync(fh.fileno())
                        _crash_point('after_tmp_fsync')
                        os.fchmod(fh.fileno(), 0o444)
                    try:
                        os.link(tmp_name, target_path.name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
                    except FileExistsError:
                        existing_after = _read_existing_regular_at(dir_fd, target_path.name, target_path)
                        if existing_after == raw_bytes:
                            return 'exists_identical'
                        raise AttestationCollision(f'attestation collision at link: {target_path}')
                    _crash_point('after_link')
                finally:
                    if tmp_fd != -1:
                        os.close(tmp_fd)
                    try:
                        os.unlink(tmp_name, dir_fd=dir_fd)
                    except FileNotFoundError:
                        pass
                os.fsync(dir_fd)
                return 'published'
            finally:
                fcntl.flock(lock_fd, fcntl.LOCK_UN)
        finally:
            if lock_fd != -1:
                os.close(lock_fd)
            if lock_dir_fd != -1:
                os.close(lock_dir_fd)
            os.close(dir_fd)

    return _publish_once(capability_token)


def publish_atomic_exclusive(
    target: Path,
    raw: bytes,
    *,
    lock_path: Path | None = None,
    _issue_token: str | None = None,
) -> str:
    """Direct publish entry point is disabled (no global or obtainable token).

    PR2c/PR2d2 removed ``_PUBLISH_TOKENS`` and module-level token-returning
    ``_build_atomic_publisher()`` so same-process callers cannot obtain or forge a
    publish token. Attestation writes may only proceed through verified gating inside
    ``_publish_verified_attestation()`` (called from ``issue_attestation()``, which
    remains disabled in diagnostic-only mode).
    """
    raise AttestationRefused(
        'direct publish_atomic_exclusive disabled: no global or obtainable token; '
        'use verified publisher entry only'
    )


def _read_regular_json(path: Path, *, root: Path | None = None) -> tuple[bytes, object]:
    p = Path(path)
    if str(p).startswith(str(EXTERNAL_VOLUME) + '/') and not os.path.ismount(EXTERNAL_VOLUME):
        raise OSError('external_volume_not_mounted')
    fd = _open_regular_nofollow(p, root=root)
    raw = _read_fd_bytes(fd)
    return raw, json.loads(raw.decode('utf-8'))


# Astra PR2c review (2026-12-21): diagnostic results below are NOT proof. Every report carries
# these so nobody reads diagnostic_pass / sub-field "verified" as evidence. Fix each before any
# domain joins SUPPORTED_DOMAINS (PR2d).
KNOWN_DIAGNOSTIC_LIMITS: tuple[str, ...] = (
    'census_ra_witness_path_sha_not_bound_to_real_file_or_identity',
    'au_future_invariance_production_probe_only_toggles_flag_not_real_future_rows',
)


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
    pit_lineage=None,
    formguide_db_path: Path | str | None = None,
    snapshot_meeting_dirs: Mapping[str, Path | str] | None = None,
    archive_root: Path | None = None,
    witness_root: Path | None = None,
    observer: Callable | None = None,
    future_invariance_cases: Mapping[str, Mapping] | None = None,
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
        'sources': _normalize_sources(sources),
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

    # 6. PIT verification (PR2b enables AU diagnostic adapter; other domains stay unsupported).
    if pit_checker is not None:
        pit_res = pit_checker(domain, pack)
    else:
        pit_res = dev_pack_pit.verify_feature_lineage(
            pit_lineage,
            domain=domain,
            allow_generic=False,
            formguide_db_path=formguide_db_path,
            snapshot_meeting_dirs=snapshot_meeting_dirs,
            archive_root=archive_root,
            witness_root=witness_root,
            observer=observer,
        )
    if pit_res.get('status') == 'unsupported':
        report['pit_provenance'] = 'unsupported'
        block(pit_res.get('reason', f'{domain}_pit_lineage_unsupported'), pit_res.get('detail'))
    elif pit_res.get('verified'):
        report['pit_provenance'] = 'verified'
    else:
        report['pit_provenance'] = 'blocked'
        block(pit_res.get('reason', 'pit_verification_failed'), pit_res.get('errors'))

    # 6b. Integrate all 4 AU future-invariance checks into the audit report (production builders only).
    if domain == 'au':
        inv_res = dev_pack_pit.check_au_future_invariance(future_invariance_cases, allow_synthetic=False)
        report['future_invariance'] = inv_res
        if not inv_res.get('verified'):
            report['pit_provenance'] = 'blocked'
            block(
                inv_res.get('reason') or 'future_invariance_failed',
                {
                    'missing_checks': inv_res.get('missing_checks'),
                    'failed_checks': inv_res.get('failed_checks'),
                },
            )

    # 7. Bind full audit result (including census/PIT status, pack SHA, diffs, blockers) before signoff.
    if not _has_usable_sources(sources):
        block('sources_missing')
    report['census_result'] = {
        'domain': domain,
        'result_type': EXPECTED_RESULT_TYPES['census_result'],
        'status': report['race_completeness'],
        'verified': report['race_completeness'] == 'verified',
        'reason': expected_census.get('reason') if report['race_completeness'] != 'verified' else None,
        'pack_sha256': pack_sha,
    }
    report['pit_result'] = {
        'domain': domain,
        'result_type': EXPECTED_RESULT_TYPES['pit_result'],
        'status': report['pit_provenance'],
        'verified': report['pit_provenance'] == 'verified',
        'reason': pit_res.get('reason') if report['pit_provenance'] != 'verified' else None,
        'pack_sha256': pack_sha,
    }
    for field_name, res_path, ev_type in (
        ('census_result', census_result_path, 'census'),
        ('pit_result', pit_result_path, 'pit_lineage'),
    ):
        if res_path is None:
            continue
        expected_result_type = EXPECTED_RESULT_TYPES[field_name]
        path_ok, path_reason, matched_root = _match_allowed_root(str(res_path), allowed_roots=allowed_roots)
        if not path_ok or matched_root is None:
            block(path_reason or 'evidence_path_not_allowed', {'field': field_name, 'path': str(res_path)})
            continue
        try:
            res_raw, res_parsed = _read_regular_json(Path(res_path), root=matched_root)
        except OSError as exc:
            reason = 'evidence_symlink_rejected' if exc.errno == errno.ELOOP else f'{field_name}_file_invalid'
            block(reason, {'path': str(res_path), 'error': str(exc)})
            continue
        except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            block(f'{field_name}_file_invalid', {'path': str(res_path), 'error': str(exc)})
            continue
        res_sha = _sha256_bytes(res_raw)
        report[field_name]['path'] = str(res_path)
        report[field_name]['sha256'] = res_sha
        if not isinstance(res_parsed, Mapping) or res_parsed.get('result_type') != expected_result_type:
            block(f'{field_name}_type_mismatch', {
                'path': str(res_path),
                'expected': expected_result_type,
                'actual': res_parsed.get('result_type') if isinstance(res_parsed, Mapping) else None,
            })
            continue
        if (
            res_parsed.get('domain') != domain
            or res_parsed.get('status') != 'verified'
            or res_parsed.get('verified') is not True
        ):
            block(f'{field_name}_not_verified', {'path': str(res_path)})
            continue
        if not isinstance(pack_sha, str) or not _HEX64.fullmatch(pack_sha):
            block(f'{field_name}_pack_sha_invalid', {'path': str(res_path)})
            continue
        if res_parsed.get('pack_sha256') != pack_sha:
            block(f'{field_name}_pack_sha_mismatch', {
                'path': str(res_path),
                'expected': pack_sha,
                'actual': res_parsed.get('pack_sha256'),
            })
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
        # 只診斷模式（PR2b）：未開放簽署嘅 domain 唔准喺報告寫 verified，避免誤讀成已驗證（Astra 12-21）。
        report['status'] = 'verified' if domain in dev_pack_census.SUPPORTED_DOMAINS else 'diagnostic_pass'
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
        # 只診斷模式（PR2b）：未開放簽署嘅 domain 唔准喺報告寫 verified，避免誤讀成已驗證（Astra 12-21）。
        report['status'] = 'verified' if domain in dev_pack_census.SUPPORTED_DOMAINS else 'diagnostic_pass'
    elif report['race_completeness'] == 'unsupported' or report['pit_provenance'] == 'unsupported':
        report['status'] = 'unsupported'
    else:
        report['status'] = 'blocked'
    report['known_diagnostic_limits'] = list(KNOWN_DIAGNOSTIC_LIMITS)
    return report


def issue_attestation(
    control_root: Path,
    domain: str,
    audit_report: Mapping,
    *,
    signoff: Mapping | None = None,
    allowed_roots=None,
) -> tuple[Path, str]:
    """Disabled in PR2c diagnostic-only mode; always raises ``AttestationRefused``.

    Formal signing remains closed until ``SUPPORTED_DOMAINS`` / ``SUPPORTED_PIT_DOMAINS``
    are populated and independent signing permissions are approved. When re-enabled,
    publishing will exclusively proceed through ``_publish_verified_attestation()``,
    which creates and consumes an ephemeral in-frame capability only after domain and
    attestation verification pass.
    """
    raise AttestationRefused(
        f'blocked: attestation issuance disabled in PR2c diagnostic-only mode for domain {domain!r}'
    )
