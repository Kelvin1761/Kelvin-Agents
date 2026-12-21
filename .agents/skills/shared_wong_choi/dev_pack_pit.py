"""Point-in-time (PIT) verification primitives and AU adapter for dev packs (PR2a/PR2b).

Enforces ``available_at <= decision_at < start_at`` in UTC while preserving original
timezone labels. PR2b implements the diagnostic-only AU PIT adapter using
``au_first_seen_query.target_formguide_version()`` and
``wongchoi_paths.prediction_snapshot_dir()``, plus the 4-check AU future-append
invariance runner with post-decision injection leak probes. ``SUPPORTED_PIT_DOMAINS``
remains empty so attestation/verify_pack stay blocked; ``DIAGNOSTIC_PIT_DOMAINS =
frozenset({'au'})`` enables diagnostic PIT reports only. HKJC, NBA, and tennis remain
``status='unsupported'`` pending PR2c-e.

PR2c TODO (deferred while attestation issuance is closed):
- Line 109 ``_sha256_file()`` and line 559 ``manifest_path.read_bytes()`` do not use
  step-by-step ``dir_fd`` + ``O_NOFOLLOW`` traversal; harden against parent-dir TOCTOU
  before enabling formal attestation/signing in PR2c.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
for _p in (str(HERE), str(REPO)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import wongchoi_paths  # noqa: E402
from learning_chain import canonical  # noqa: E402

_HEX64 = re.compile(r'^[0-9a-f]{64}$')
_MISSING = object()

REQUIRED_LINEAGE_KEYS = (
    'race_id',
    'participant_id',
    'field',
    'source_sha256',
    'source_version',
    'available_at',
    'decision_at',
    'start_at',
    'transform_sha256',
    'value_digest',
)

INSUFFICIENT_AVAILABILITY_BASES = frozenset({'mtime', 'post_hoc_seal', 'date_only', 'unknown'})

DEFAULT_FORBIDDEN_FIELDS = frozenset({
    'pos',
    'finish_pos',
    'margin',
    'sp',
    'starting_price',
    'win_dividend',
    'place_dividend',
    'current_odds',
    'odds_now',
    'in_play_odds',
    'bsp',
    'result_time',
})

KNOWN_LEAK_CHECKS = {
    'au': (
        'au_whole_page_cumulative',
        'au_ly_latest_cache',
        'au_full_history_draw_matrix',
        'au_undated_jockey_trainer_tier',
    ),
    'hkjc': (
        'hkjc_formguide_untruncated_date',
        'hkjc_current_tier_small_sample_prior',
        'hkjc_missing_date_allows_current_master',
    ),
}

# Formal attestation/verify_pack support stays EMPTY in PR2b (diagnostic-only).
SUPPORTED_PIT_DOMAINS: tuple[str, ...] = ()
DIAGNOSTIC_PIT_DOMAINS: frozenset[str] = frozenset({'au'})
_ISO_DATE = re.compile(r'^\d{4}-\d{2}-\d{2}$')


def _load_au_first_seen_query():
    au_root = str(REPO / '.agents' / 'skills' / 'au_racing')
    if au_root not in sys.path:
        sys.path.insert(0, au_root)
    import au_first_seen_query  # noqa: E402
    return au_first_seen_query


def _parse_au_race_identity(entry: Mapping) -> tuple[str, str, str] | None:
    """Extract ``(meeting_date, venue, race_number)`` from entry fields or ``race_id``."""
    m_date = entry.get('meeting_date')
    venue = entry.get('venue')
    race_no = entry.get('race_number')
    if m_date and venue and race_no not in (None, ''):
        ds, vs, rs = str(m_date).strip(), str(venue).strip(), str(race_no).strip()
        if _ISO_DATE.fullmatch(ds) and vs and rs:
            return ds, vs, rs
    parts = str(entry.get('race_id') or '').split('|')
    if len(parts) == 3:
        ds, vs, rs = parts[0].strip(), parts[1].strip(), parts[2].strip()
        if _ISO_DATE.fullmatch(ds) and vs and rs:
            return ds, vs, rs
    return None


def _sha256_file(path: Path) -> str:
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


def _validate_dst_roundtrip(dt: datetime, tz_label: str) -> datetime:
    """Reject nonexistent or ambiguous DST wall times via tzinfo round-trip."""
    zone = dt.tzinfo
    naive = dt.replace(tzinfo=None)
    dt0 = naive.replace(tzinfo=zone, fold=0)
    dt1 = naive.replace(tzinfo=zone, fold=1)
    u0, u1 = dt0.astimezone(timezone.utc), dt1.astimezone(timezone.utc)
    if u0.astimezone(zone).replace(tzinfo=None) != naive or u1.astimezone(zone).replace(tzinfo=None) != naive:
        raise ValueError(f'nonexistent DST local time: {naive.isoformat()} {tz_label}')
    if u0 != u1:
        raise ValueError(f'ambiguous DST local time: {naive.isoformat()} {tz_label}')
    return u0


def parse_timestamp_utc(value) -> tuple[datetime, str]:
    """Parse an ISO-8601 string or aware datetime into ``(utc_dt, original_tz)``."""
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            raise ValueError('empty timestamp')
        original = raw
        if raw.endswith('Z'):
            dt = datetime.fromisoformat(raw[:-1] + '+00:00')
            tz_label = 'Z'
        else:
            dt = datetime.fromisoformat(raw)
            tz_label = dt.tzname() or original
    elif isinstance(value, datetime):
        dt = value
        tz_label = getattr(dt.tzinfo, 'key', None) or dt.tzname() or (str(dt.tzinfo) if dt.tzinfo is not None else '')
    else:
        raise ValueError(f'invalid timestamp type: {type(value).__name__}')
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError('timezone required')
    return _validate_dst_roundtrip(dt, tz_label), tz_label


def parse_local_timestamp_utc(local_value: str, tz_name: str) -> tuple[datetime, str]:
    """Parse a naive local wall time under an explicit IANA zone, rejecting DST gaps/folds."""
    if not isinstance(local_value, str) or not isinstance(tz_name, str) or not tz_name.strip():
        raise ValueError('local timestamp and timezone name required')
    dt = datetime.fromisoformat(local_value.strip())
    if dt.tzinfo is not None:
        raise ValueError('expected naive local time with explicit tz_name')
    zone = ZoneInfo(tz_name)
    return _validate_dst_roundtrip(dt.replace(tzinfo=zone), tz_name), tz_name


def check_pit_order(available_at, decision_at, start_at) -> tuple[bool, str | None, dict]:
    """Enforce ``available_at <= decision_at < start_at`` in UTC."""
    try:
        avail_utc, avail_tz = parse_timestamp_utc(available_at)
        dec_utc, dec_tz = parse_timestamp_utc(decision_at)
        start_utc, start_tz = parse_timestamp_utc(start_at)
    except (ValueError, TypeError, OverflowError) as exc:
        return False, 'invalid_or_unknown_timestamp', {'error': str(exc)}
    info = {
        'available_at_utc': avail_utc.isoformat(),
        'available_tz': avail_tz,
        'decision_at_utc': dec_utc.isoformat(),
        'decision_tz': dec_tz,
        'start_at_utc': start_utc.isoformat(),
        'start_tz': start_tz,
    }
    if avail_utc > dec_utc:
        return False, 'available_after_decision', info
    if dec_utc >= start_utc:
        return False, 'decision_not_before_start', info
    return True, None, info


def _verify_au_pit_sources(
    entries_with_raw: list[tuple[int, Mapping, dict]],
    *,
    formguide_db_path: Path | str | None,
    snapshot_meeting_dirs: Mapping[str, Path | str] | None,
    archive_root: Path | None,
    witness_root: Path | None,
    observer: Callable | None,
) -> tuple[list[dict], dict]:
    """Verify AU Formguide First-Seen SHA/history SHA and prediction snapshots."""
    errors: list[dict] = []
    fg_stats = {'checked': 0, 'matched': 0, 'missing': 0, 'mismatches': 0}
    snap_stats = {'checked': 0, 'verified': 0, 'blocked': 0, 'details': {}}

    # 1. Verify Formguide versions via au_first_seen_query.target_formguide_version().
    db_path = Path(formguide_db_path) if formguide_db_path is not None else None
    db_ready = False
    if db_path is None:
        errors.append({'reason': 'au_formguide_db_missing', 'detail': 'formguide_db_path required for AU PIT verification'})
    else:
        try:
            st = os.lstat(db_path)
            if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
                errors.append({'reason': 'au_formguide_db_invalid', 'path': str(db_path)})
            else:
                db_ready = True
        except OSError as exc:
            errors.append({'reason': 'au_formguide_db_missing', 'path': str(db_path), 'error': str(exc)})

    fg_mod = _load_au_first_seen_query() if db_ready else None
    fg_cache: dict[tuple[str, str, str, str], dict | None] = {}
    meeting_windows: dict[tuple[str, str], dict] = {}

    for idx, raw_entry, norm in entries_with_raw:
        ident = _parse_au_race_identity(raw_entry)
        if ident is None:
            errors.append({'index': idx, 'race_id': norm['race_id'], 'reason': 'au_race_identity_invalid'})
            continue
        m_date, venue, race_no = ident
        dec_utc, _ = parse_timestamp_utc(norm['decision_at_utc'])
        start_utc, _ = parse_timestamp_utc(norm['start_at_utc'])
        m_key = (m_date, venue)
        win = meeting_windows.setdefault(m_key, {'start_utc': start_utc, 'decision_utc': dec_utc})
        if start_utc < win['start_utc']:
            win['start_utc'] = start_utc
        if dec_utc > win['decision_utc']:
            win['decision_utc'] = dec_utc

        if not db_ready or fg_mod is None:
            continue
        cache_key = (m_date, venue, race_no, norm['decision_at_utc'])
        if cache_key not in fg_cache:
            try:
                fg_cache[cache_key] = fg_mod.target_formguide_version(db_path, m_date, venue, race_no, dec_utc)
            except Exception as exc:
                fg_cache[cache_key] = None
                errors.append({
                    'index': idx,
                    'race_id': norm['race_id'],
                    'reason': 'au_formguide_query_failed',
                    'error': f'{type(exc).__name__}: {exc}',
                })
                fg_stats['checked'] += 1
                fg_stats['mismatches'] += 1
                continue
        ver = fg_cache[cache_key]
        fg_stats['checked'] += 1
        if ver is None:
            fg_stats['missing'] += 1
            errors.append({
                'index': idx,
                'race_id': norm['race_id'],
                'participant_id': norm['participant_id'],
                'field': norm['field'],
                'reason': 'au_formguide_version_not_visible_at_cutoff',
            })
            continue
        entry_ok = True
        try:
            obs_utc, _ = parse_timestamp_utc(ver['observed_at_utc'])
        except (KeyError, ValueError, TypeError) as exc:
            entry_ok = False
            errors.append({
                'index': idx,
                'race_id': norm['race_id'],
                'reason': 'au_formguide_observed_at_invalid',
                'error': str(exc),
            })
            obs_utc = None
        if obs_utc is not None and obs_utc > dec_utc:
            entry_ok = False
            errors.append({
                'index': idx,
                'race_id': norm['race_id'],
                'reason': 'au_formguide_observed_after_decision',
                'observed_at_utc': obs_utc.isoformat(),
                'decision_at_utc': dec_utc.isoformat(),
            })
        if obs_utc is not None and dec_utc >= start_utc:
            entry_ok = False
            errors.append({
                'index': idx,
                'race_id': norm['race_id'],
                'reason': 'decision_not_before_start',
            })
        if norm['source_sha256'] != ver.get('sha256'):
            entry_ok = False
            errors.append({
                'index': idx,
                'race_id': norm['race_id'],
                'participant_id': norm['participant_id'],
                'field': norm['field'],
                'reason': 'au_formguide_source_sha_mismatch',
                'expected': ver.get('sha256'),
                'actual': norm['source_sha256'],
            })
        claimed_hist = raw_entry.get('history_sha256')
        expected_hist = ver.get('history_sha256')
        if not isinstance(claimed_hist, str) or not _HEX64.fullmatch(claimed_hist):
            entry_ok = False
            errors.append({
                'index': idx,
                'race_id': norm['race_id'],
                'participant_id': norm['participant_id'],
                'field': norm['field'],
                'reason': 'au_formguide_history_sha_missing',
            })
        elif claimed_hist != expected_hist:
            entry_ok = False
            errors.append({
                'index': idx,
                'race_id': norm['race_id'],
                'participant_id': norm['participant_id'],
                'field': norm['field'],
                'reason': 'au_formguide_history_sha_mismatch',
                'expected': expected_hist,
                'actual': claimed_hist,
            })
        if entry_ok:
            fg_stats['matched'] += 1
        else:
            fg_stats['mismatches'] += 1

    # 2. Verify prediction snapshot bundles via wongchoi_paths.prediction_snapshot_dir().
    for (m_date, venue), win in sorted(meeting_windows.items()):
        snap_label = f'{m_date}|{venue}'
        snap_stats['checked'] += 1
        meeting_dir = None
        if isinstance(snapshot_meeting_dirs, Mapping):
            for candidate_key in (f'{m_date}|{venue}', f'{m_date} {venue}', venue):
                if candidate_key in snapshot_meeting_dirs:
                    meeting_dir = snapshot_meeting_dirs[candidate_key]
                    break
        if meeting_dir is None:
            snap_stats['blocked'] += 1
            snap_stats['details'][snap_label] = {'status': 'blocked', 'reason': 'au_snapshot_dir_missing'}
            errors.append({'meeting': snap_label, 'reason': 'au_snapshot_dir_missing'})
            continue
        snap_res = verify_snapshot_bundle(
            Path(meeting_dir),
            domain='au',
            event_start=win['start_utc'],
            decision_at=win['decision_utc'],
            archive_root=archive_root,
            witness_root=witness_root,
            observer=observer,
        )
        snap_stats['details'][snap_label] = snap_res
        if snap_res.get('verified'):
            snap_stats['verified'] += 1
        else:
            snap_stats['blocked'] += 1
            errors.append({
                'meeting': snap_label,
                'reason': snap_res.get('reason') or 'au_snapshot_unverified',
                'detail': snap_res.get('detail'),
            })

    return errors, {'formguide_first_seen': fg_stats, 'snapshots': snap_stats}


def verify_feature_lineage(
    lineage,
    *,
    domain: str,
    allow_generic: bool = False,
    forbidden_fields: frozenset[str] = DEFAULT_FORBIDDEN_FIELDS,
    required_fields: set[str] | frozenset[str] | None = None,
    formguide_db_path: Path | str | None = None,
    snapshot_meeting_dirs: Mapping[str, Path | str] | None = None,
    archive_root: Path | None = None,
    witness_root: Path | None = None,
    observer: Callable | None = None,
) -> dict:
    """Validate per-race, per-participant, per-field PIT lineage records.

    PR2b implements the AU adapter (when ``domain='au'`` and ``allow_generic=False``),
    verifying ``au_first_seen_query.target_formguide_version()`` source/history SHA
    and prediction snapshot bundles via ``wongchoi_paths.prediction_snapshot_dir()``.
    Other domains remain ``status='unsupported'`` unless ``allow_generic=True``.
    """
    base = {'domain': domain, 'result_type': 'pit_result', 'verified': False, 'errors': [], 'checked': 0}
    if not allow_generic and domain not in SUPPORTED_PIT_DOMAINS and domain not in DIAGNOSTIC_PIT_DOMAINS:
        return dict(
            base,
            status='unsupported',
            reason=f'{domain}_pit_lineage_unsupported',
            detail=f'未實作 {domain} 賽前來源 adapter；未核實前一律阻塞',
        )
    if not isinstance(lineage, list) or not lineage:
        return dict(base, status='blocked', reason='lineage_empty', errors=[{'reason': 'lineage_empty'}])
    errors: list[dict] = []
    seen_keys: set[tuple[str, str, str]] = set()
    seen_fields: set[str] = set()
    normalized: list[dict] = []
    entries_with_raw: list[tuple[int, Mapping, dict]] = []
    for idx, entry in enumerate(lineage):
        if not isinstance(entry, Mapping):
            errors.append({'index': idx, 'reason': 'invalid_lineage_entry'})
            continue
        missing = [k for k in REQUIRED_LINEAGE_KEYS if entry.get(k) in (None, '')]
        if missing:
            errors.append({'index': idx, 'reason': 'missing_lineage_fields', 'fields': missing})
            continue
        race_id = str(entry['race_id']).strip()
        participant_id = str(entry['participant_id']).strip()
        field = str(entry['field']).strip()
        if not race_id or not participant_id or not field:
            errors.append({'index': idx, 'reason': 'empty_lineage_identity'})
            continue
        if field in forbidden_fields:
            errors.append({'index': idx, 'race_id': race_id, 'field': field, 'reason': 'forbidden_result_field'})
            continue
        basis = entry.get('source_basis')
        if basis in INSUFFICIENT_AVAILABILITY_BASES:
            errors.append({'index': idx, 'race_id': race_id, 'field': field, 'reason': 'insufficient_availability_proof'})
            continue
        bad_hashes = [k for k in ('source_sha256', 'transform_sha256', 'value_digest')
                      if not isinstance(entry[k], str) or not _HEX64.fullmatch(entry[k])]
        if bad_hashes:
            errors.append({'index': idx, 'race_id': race_id, 'field': field, 'reason': 'invalid_sha256', 'keys': bad_hashes})
            continue
        key = (race_id, participant_id, field)
        if key in seen_keys:
            errors.append({'index': idx, 'race_id': race_id, 'participant_id': participant_id,
                           'field': field, 'reason': 'duplicate_lineage_entry'})
            continue
        seen_keys.add(key)
        seen_fields.add(field)
        ok, pit_reason, pit_info = check_pit_order(entry['available_at'], entry['decision_at'], entry['start_at'])
        if not ok:
            errors.append({'index': idx, 'race_id': race_id, 'participant_id': participant_id,
                           'field': field, 'reason': pit_reason, 'detail': pit_info})
            continue
        norm = {
            'race_id': race_id,
            'participant_id': participant_id,
            'field': field,
            'source_sha256': entry['source_sha256'],
            'source_version': entry['source_version'],
            'transform_sha256': entry['transform_sha256'],
            'value_digest': entry['value_digest'],
            'original_timezone': entry.get('original_timezone') or pit_info['available_tz'],
            **pit_info,
        }
        normalized.append(norm)
        entries_with_raw.append((idx, entry, norm))
    if required_fields:
        missing_required = sorted(set(required_fields) - seen_fields)
        if missing_required:
            errors.append({'reason': 'missing_required_fields', 'fields': missing_required})
    au_diagnostics = None
    if domain == 'au' and not allow_generic:
        au_errors, au_diagnostics = _verify_au_pit_sources(
            entries_with_raw,
            formguide_db_path=formguide_db_path,
            snapshot_meeting_dirs=snapshot_meeting_dirs,
            archive_root=archive_root,
            witness_root=witness_root,
            observer=observer,
        )
        errors.extend(au_errors)
    verified = not errors
    out = {
        'domain': domain,
        'result_type': 'pit_result',
        'status': 'verified' if verified else 'blocked',
        'verified': verified,
        'reason': None if verified else errors[0]['reason'],
        'checked': len(lineage),
        'valid_entries': len(normalized),
        'errors': errors,
    }
    if au_diagnostics is not None:
        out['au_diagnostics'] = au_diagnostics
    return out


def _manifest_file_items(manifest: Mapping) -> list[tuple[str, str]] | None:
    files = manifest.get('files')
    out: list[tuple[str, str]] = []
    if isinstance(files, list):
        for item in files:
            if not isinstance(item, Mapping):
                return None
            rel, sha = item.get('path'), item.get('sha256')
            if not isinstance(rel, str) or not isinstance(sha, str):
                return None
            out.append((rel, sha))
        return out
    if isinstance(files, Mapping):
        for rel, val in files.items():
            if not isinstance(rel, str):
                return None
            if isinstance(val, str):
                out.append((rel, val))
            elif isinstance(val, Mapping) and isinstance(val.get('sha256'), str):
                out.append((rel, val['sha256']))
            else:
                return None
        return out
    return None


def verify_snapshot_bundle(
    meeting_dir: Path,
    *,
    domain: str,
    event_start=None,
    decision_at=None,
    snapshot_name: str = '_prediction_snapshots',
    archive_root: Path | None = None,
    witness_root: Path | None = None,
    observer: Callable | None = None,
) -> dict:
    """Verify a prediction snapshot bundle via ``prediction_snapshot_dir`` and independent witness."""
    base = {'domain': domain, 'verified': False, 'meeting_dir': str(meeting_dir)}
    try:
        if domain == 'hkjc':
            snap_dir = wongchoi_paths.hkjc_prediction_snapshot_dir(Path(meeting_dir), archive_root=archive_root)
        else:
            snap_dir = wongchoi_paths.prediction_snapshot_dir(Path(meeting_dir), snapshot_name, archive_root=archive_root)
    except wongchoi_paths.SnapshotArchiveOffline as exc:
        return dict(base, status='blocked', reason='snapshot_archive_offline', detail=str(exc))
    except (OSError, ValueError) as exc:
        return dict(base, status='blocked', reason='snapshot_dir_invalid', detail=str(exc))

    try:
        st = os.lstat(snap_dir)
    except FileNotFoundError:
        return dict(base, status='blocked', reason='snapshot_dir_missing', snapshot_dir=str(snap_dir))
    except OSError as exc:
        return dict(base, status='blocked', reason='snapshot_dir_unreadable', detail=str(exc))
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
        return dict(base, status='blocked', reason='snapshot_dir_invalid', snapshot_dir=str(snap_dir))

    manifest_path = snap_dir / 'manifest.json'
    try:
        mst = os.lstat(manifest_path)
    except FileNotFoundError:
        return dict(base, status='blocked', reason='snapshot_manifest_missing', snapshot_dir=str(snap_dir))
    if stat.S_ISLNK(mst.st_mode) or not stat.S_ISREG(mst.st_mode):
        return dict(base, status='blocked', reason='snapshot_manifest_invalid', snapshot_dir=str(snap_dir))
    try:
        manifest_raw = manifest_path.read_bytes()
        manifest_sha = hashlib.sha256(manifest_raw).hexdigest()
        manifest = json.loads(manifest_raw.decode('utf-8'))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return dict(base, status='blocked', reason='snapshot_manifest_invalid', detail=str(exc))
    if not isinstance(manifest, Mapping):
        return dict(base, status='blocked', reason='snapshot_manifest_invalid')
    if manifest.get('availability_basis') in INSUFFICIENT_AVAILABILITY_BASES:
        return dict(base, status='blocked', reason='insufficient_availability_proof',
                    detail='mtime／事後封印／單靠日期唔足以證明賽前可見')

    items = _manifest_file_items(manifest)
    if items is None or not items:
        return dict(base, status='blocked', reason='snapshot_manifest_files_invalid')
    snap_root = snap_dir.resolve()
    for rel, expected_sha in items:
        if not _HEX64.fullmatch(expected_sha):
            return dict(base, status='blocked', reason='snapshot_file_sha_invalid', file=rel)
        rel_path = Path(rel)
        if rel_path.is_absolute() or '..' in rel_path.parts or not rel_path.parts:
            return dict(base, status='blocked', reason='snapshot_file_path_unsafe', file=rel)
        target = snap_dir / rel_path
        try:
            fst = os.lstat(target)
        except OSError:
            return dict(base, status='blocked', reason='snapshot_file_missing', file=rel)
        if stat.S_ISLNK(fst.st_mode) or not stat.S_ISREG(fst.st_mode):
            return dict(base, status='blocked', reason='snapshot_file_invalid', file=rel)
        try:
            target.resolve().relative_to(snap_root)
        except ValueError:
            return dict(base, status='blocked', reason='snapshot_file_path_unsafe', file=rel)
        actual_sha = _sha256_file(target)
        if actual_sha != expected_sha:
            return dict(base, status='blocked', reason='snapshot_file_sha_mismatch', file=rel)

    start_val = event_start if event_start is not None else manifest.get('event_start')
    dec_val = decision_at if decision_at is not None else manifest.get('decision_at')
    if start_val is None:
        return dict(base, status='blocked', reason='event_start_missing')
    try:
        start_utc, _ = parse_timestamp_utc(start_val)
        dec_utc = parse_timestamp_utc(dec_val)[0] if dec_val is not None else None
    except (ValueError, TypeError) as exc:
        return dict(base, status='blocked', reason='invalid_or_unknown_timestamp', detail=str(exc))
    if dec_utc is not None and dec_utc >= start_utc:
        return dict(base, status='blocked', reason='decision_not_before_start')

    if observer is None:
        import learning_snapshot_observer
        observer = learning_snapshot_observer.first_observation
    try:
        observed = observer(domain, manifest_sha, start_utc, decision_at=dec_utc, root=witness_root)
    except Exception as exc:
        return dict(base, status='blocked', reason='witness_unavailable', detail=f'{type(exc).__name__}: {exc}')
    if observed is None:
        return dict(base, status='blocked', reason='missing_independent_witness', manifest_sha256=manifest_sha)
    try:
        obs_utc, _ = parse_timestamp_utc(observed)
    except (ValueError, TypeError) as exc:
        return dict(base, status='blocked', reason='invalid_witness_timestamp', detail=str(exc))
    if dec_utc is not None and obs_utc > dec_utc:
        return dict(base, status='blocked', reason='witness_after_decision', manifest_sha256=manifest_sha)
    if obs_utc >= start_utc:
        return dict(base, status='blocked', reason='witness_not_before_start', manifest_sha256=manifest_sha)

    return {
        'domain': domain,
        'status': 'verified',
        'verified': True,
        'reason': None,
        'snapshot_dir': str(snap_dir),
        'manifest_sha256': manifest_sha,
        'file_count': len(items),
        'observed_at': obs_utc.isoformat(),
    }


def _strip_ignored(value, ignore_fields: frozenset[str]):
    if isinstance(value, Mapping):
        return {k: _strip_ignored(v, ignore_fields) for k, v in value.items() if k not in ignore_fields}
    if isinstance(value, list):
        return [_strip_ignored(v, ignore_fields) for v in value]
    return value


def _to_keyed_map(output, key_fn: Callable | None, ignore_fields: frozenset[str]) -> dict:
    if isinstance(output, Mapping):
        return {str(k): _strip_ignored(v, ignore_fields) for k, v in output.items()}
    if isinstance(output, list):
        if key_fn is None:
            raise ValueError('key_fn required for list output')
        out = {}
        for item in output:
            key = str(key_fn(item))
            if key in out:
                raise ValueError(f'duplicate key in builder output: {key}')
            out[key] = _strip_ignored(item, ignore_fields)
        return out
    raise ValueError(f'unsupported builder output type: {type(output).__name__}')


def _dict_diffs(before, after, path: str = '') -> list[dict]:
    diffs: list[dict] = []
    if isinstance(before, Mapping) and isinstance(after, Mapping):
        keys = sorted(set(before.keys()) | set(after.keys()))
        for key in keys:
            sub = f'{path}.{key}' if path else str(key)
            bv = before.get(key, _MISSING)
            av = after.get(key, _MISSING)
            if bv is _MISSING:
                diffs.append({'path': sub, 'kind': 'added_key', 'after': av})
            elif av is _MISSING:
                diffs.append({'path': sub, 'kind': 'missing_key', 'before': bv})
            else:
                diffs.extend(_dict_diffs(bv, av, sub))
        return diffs
    if type(before) is not type(after) or before != after:
        diffs.append({'path': path, 'kind': 'value_changed', 'before': before, 'after': after})
    return diffs


def check_future_invariance(
    builder: Callable,
    base_inputs,
    future_inputs,
    *,
    control_inputs=None,
    key_fn: Callable | None = None,
    ignore_fields=(),
    label: str | None = None,
) -> dict:
    """Verify appending future / post-cutoff data leaves historical outputs identical.

    Preserves missing-key vs explicit-``None`` distinctions and supports a positive
    control (modified eligible historical input MUST change the output).
    """
    ignored = frozenset(ignore_fields)
    base_map = _to_keyed_map(builder(base_inputs), key_fn, ignored)
    future_map = _to_keyed_map(builder(future_inputs), key_fn, ignored)
    if not base_map:
        return {
            'status': 'blocked',
            'verified': False,
            'label': label,
            'reason': 'empty_base_output',
            'diffs': [],
            'positive_control_ok': None,
        }
    diffs: list[dict] = []
    for key in sorted(base_map.keys()):
        if key not in future_map:
            diffs.append({'path': key, 'kind': 'missing_entry_after_future_append'})
            continue
        diffs.extend(_dict_diffs(base_map[key], future_map[key], key))
    extra_keys = sorted(set(future_map.keys()) - set(base_map.keys()))
    base_digest = hashlib.sha256(canonical(base_map).encode()).hexdigest()
    future_subset_digest = hashlib.sha256(
        canonical({k: future_map[k] for k in base_map if k in future_map}).encode()
    ).hexdigest()

    positive_control_ok = None
    if control_inputs is not None:
        control_map = _to_keyed_map(builder(control_inputs), key_fn, ignored)
        # Positive control MUST mutate or drop an existing base_map entry;
        # merely adding an unrelated extra key does NOT prove sensitivity.
        positive_control_ok = any(
            (k not in control_map) or canonical(base_map[k]) != canonical(control_map[k])
            for k in base_map
        )

    if diffs:
        reason = 'future_leak_detected'
        verified = False
    elif positive_control_ok is False:
        reason = 'positive_control_failed'
        verified = False
    else:
        reason = None
        verified = True

    return {
        'status': 'verified' if verified else 'blocked',
        'verified': verified,
        'label': label,
        'reason': reason,
        'diffs': diffs,
        'extra_future_keys': extra_keys,
        'base_digest': base_digest,
        'future_subset_digest': future_subset_digest,
        'positive_control_ok': positive_control_ok,
    }


def check_au_future_invariance(
    cases: Mapping[str, Mapping],
    *,
    require_positive_control: bool = True,
) -> dict:
    """Run ``check_future_invariance()`` across all four known AU future-append leaks.

    Required keys (``KNOWN_LEAK_CHECKS['au']``):
    - ``au_whole_page_cumulative``
    - ``au_ly_latest_cache``
    - ``au_full_history_draw_matrix``
    - ``au_undated_jockey_trainer_tier``

    Fails closed if any required check is missing, lacks a positive control, leaks
    on future append, or fails its positive control.
    """
    required = KNOWN_LEAK_CHECKS['au']
    if not isinstance(cases, Mapping):
        return {
            'domain': 'au',
            'status': 'blocked',
            'verified': False,
            'reason': 'missing_au_leak_check',
            'checks': {},
            'missing_checks': list(required),
            'failed_checks': [],
        }
    missing = [name for name in required if name not in cases or not isinstance(cases.get(name), Mapping)]
    results: dict[str, dict] = {}
    failed: list[str] = []
    first_reason: str | None = 'missing_au_leak_check' if missing else None

    for name in required:
        if name in missing:
            continue
        spec = cases[name]
        builder = spec.get('builder')
        if not callable(builder):
            results[name] = {
                'status': 'blocked',
                'verified': False,
                'label': name,
                'reason': 'invalid_builder',
                'diffs': [],
                'positive_control_ok': None,
            }
            failed.append(name)
            first_reason = first_reason or 'invalid_builder'
            continue
        if 'base_inputs' not in spec or 'future_inputs' not in spec:
            results[name] = {
                'status': 'blocked',
                'verified': False,
                'label': name,
                'reason': 'missing_case_inputs',
                'diffs': [],
                'positive_control_ok': None,
            }
            failed.append(name)
            first_reason = first_reason or 'missing_case_inputs'
            continue
        control = spec.get('control_inputs')
        if require_positive_control and control is None:
            results[name] = {
                'status': 'blocked',
                'verified': False,
                'label': name,
                'reason': 'positive_control_missing',
                'diffs': [],
                'positive_control_ok': False,
            }
            failed.append(name)
            first_reason = first_reason or 'positive_control_missing'
            continue
        leak_probe_builder = spec.get('leak_probe_builder')
        if require_positive_control and not callable(leak_probe_builder):
            results[name] = {
                'status': 'blocked',
                'verified': False,
                'label': name,
                'reason': 'leak_probe_missing',
                'diffs': [],
                'positive_control_ok': False,
            }
            failed.append(name)
            first_reason = first_reason or 'leak_probe_missing'
            continue
        res = check_future_invariance(
            builder,
            spec['base_inputs'],
            spec['future_inputs'],
            control_inputs=control,
            key_fn=spec.get('key_fn'),
            ignore_fields=spec.get('ignore_fields', ()),
            label=name,
        )
        if require_positive_control:
            probe_res = check_future_invariance(
                leak_probe_builder,
                spec['base_inputs'],
                spec['future_inputs'],
                key_fn=spec.get('key_fn'),
                ignore_fields=spec.get('ignore_fields', ()),
                label=f'{name}:leak_probe',
            )
            probe_caught = (
                probe_res.get('verified') is False
                and probe_res.get('reason') == 'future_leak_detected'
                and bool(probe_res.get('diffs'))
            )
            res['leak_probe'] = {
                'caught': probe_caught,
                'reason': probe_res.get('reason'),
                'diff_count': len(probe_res.get('diffs') or ()),
            }
            if not probe_caught:
                res['verified'] = False
                res['status'] = 'blocked'
                res['positive_control_ok'] = False
                if res.get('reason') is None:
                    res['reason'] = 'positive_control_leak_not_detected'
        results[name] = res
        if not res['verified']:
            failed.append(name)
            first_reason = first_reason or res['reason']

    verified = not missing and not failed
    return {
        'domain': 'au',
        'status': 'verified' if verified else 'blocked',
        'verified': verified,
        'reason': None if verified else first_reason,
        'checks': results,
        'missing_checks': missing,
        'failed_checks': failed,
    }
