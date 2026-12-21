"""Point-in-time (PIT) verification primitives and AU adapter for dev packs (PR2a/PR2b/PR2c).

Enforces ``available_at <= decision_at < start_at`` in UTC while preserving original
timezone labels. Implements the diagnostic-only AU PIT adapter using
``au_first_seen_query.target_formguide_version()`` and
``wongchoi_paths.prediction_snapshot_dir()``, plus the 4-check AU future-append
invariance runner bound to the real production builders (``allow_synthetic=False`` by
default; synthetic lambdas/stubs are rejected). ``SUPPORTED_PIT_DOMAINS`` remains empty
so attestation/verify_pack stay blocked; ``DIAGNOSTIC_PIT_DOMAINS = frozenset({'au'})``
enables diagnostic PIT reports only. HKJC, NBA, and tennis remain ``status='unsupported'``.

PR2c hardening applied:
- All file reads (``_sha256_file``, Formguide DB check, and ``verify_snapshot_bundle``
  manifest + referenced files) use step-by-step ``dir_fd`` + ``O_NOFOLLOW`` traversal.
- ``check_au_future_invariance()`` requires real production builders by default and
  provides ``build_au_production_invariance_cases()`` for isolated offline fixtures.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import date, datetime, timezone
import errno
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import sys
from unittest import mock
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


def _sha256_file(path: Path, *, root: Path | None = None) -> str:
    import dev_pack_verifier
    return dev_pack_verifier._sha256_regular_file(Path(path), root=root)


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


_MAX_INMEMORY_SQLITE_BYTES = 256 * 1024 * 1024
_SQLITE_HEADER = b'SQLite format 3\x00'


def _check_sqlite_sidecars(db_path: Path) -> None:
    """Reject non-empty or non-regular/symlink SQLite ``-wal`` / ``-journal`` sidecars."""
    import dev_pack_verifier
    norm = Path(os.path.normpath(str(db_path)))
    if not norm.is_absolute() or '..' in norm.parts:
        raise ValueError(f'file path must be absolute without ..: {db_path}')
    dir_fd = dev_pack_verifier._open_dir_nofollow(norm.parent)
    try:
        for suffix in ('-wal', '-journal'):
            sidecar_name = norm.name + suffix
            try:
                st = os.lstat(sidecar_name, dir_fd=dir_fd)
            except FileNotFoundError:
                continue
            if not stat.S_ISREG(st.st_mode):
                raise ValueError(f'wal_present: non-regular sqlite sidecar {sidecar_name}')
            if st.st_size > 0:
                raise ValueError(f'wal_present: non-empty sqlite sidecar {sidecar_name} ({st.st_size} bytes)')
    finally:
        os.close(dir_fd)


def _open_verified_sqlite_from_fd(db_fd: int, db_label: str) -> tuple[sqlite3.Connection, dict]:
    """Open a read-only SQLite connection bound exclusively to an already-opened regular fd.

    Reads and hashes bytes directly from ``db_fd`` without reopening by path. Rejects
    WAL-mode databases (SQLite header bytes 18/19 == 2) so sidecar changes are never
    silently ignored. Uses ``sqlite3.Connection.deserialize`` for DBs <= 256 MiB
    (eliminating any sidecar or path-swap exposure), falling back to
    ``file:/dev/fd/<fd>?mode=ro&immutable=1`` for larger DBs or older Python builds
    while keeping ``db_fd`` open for the caller.
    """
    st_before = os.fstat(db_fd)
    if not stat.S_ISREG(st_before.st_mode):
        raise ValueError(f'not a regular file: {db_label}')
    if st_before.st_size < 20:
        raise ValueError(f'invalid sqlite header: {db_label}')
    use_deserialize = (
        st_before.st_size <= _MAX_INMEMORY_SQLITE_BYTES
        and hasattr(sqlite3.Connection, 'deserialize')
    )
    os.lseek(db_fd, 0, os.SEEK_SET)
    digest = hashlib.sha256()
    chunks: list[bytes] = []
    header_buf = bytearray()
    header_checked = False
    while True:
        chunk = os.read(db_fd, 1024 * 1024)
        if not chunk:
            break
        if not header_checked:
            header_buf.extend(chunk[:20 - len(header_buf)])
            if len(header_buf) >= 20:
                if not header_buf.startswith(_SQLITE_HEADER):
                    raise ValueError(f'invalid sqlite header: {db_label}')
                if header_buf[18] == 2 or header_buf[19] == 2:
                    raise ValueError(
                        f'wal_present: sqlite WAL mode header (write={header_buf[18]}, read={header_buf[19]}): {db_label}'
                    )
                header_checked = True
        digest.update(chunk)
        if use_deserialize:
            chunks.append(chunk)
    if not header_checked:
        raise ValueError(f'invalid sqlite header: {db_label}')
    st_after = os.fstat(db_fd)
    if st_after.st_size != st_before.st_size or st_after.st_mtime_ns != st_before.st_mtime_ns:
        raise ValueError(f'formguide db modified while reading: {db_label}')
    db_meta = {
        'db_sha256': digest.hexdigest(),
        'db_dev': st_before.st_dev,
        'db_ino': st_before.st_ino,
        'db_size': st_before.st_size,
        'mode': 'deserialize' if use_deserialize else 'dev_fd_immutable',
    }
    if use_deserialize:
        conn = sqlite3.connect(':memory:')
        try:
            conn.deserialize(b''.join(chunks))
            conn.execute('PRAGMA query_only = ON')
            return conn, db_meta
        except Exception:
            conn.close()
            raise
    os.lseek(db_fd, 0, os.SEEK_SET)
    conn = sqlite3.connect(f'file:/dev/fd/{db_fd}?mode=ro&immutable=1', uri=True)
    try:
        conn.execute('PRAGMA query_only = ON')
        return conn, db_meta
    except Exception:
        conn.close()
        raise


def _query_formguide_version_conn(
    db_conn: sqlite3.Connection,
    db_label: str,
    meeting_date: str,
    venue: str,
    race_number: str,
    cutoff_utc: datetime,
) -> dict | None:
    """Query latest committed version visible at cutoff on an already-verified connection.

    Mirrors ``au_first_seen_query.target_formguide_version()`` without reopening by path.
    """
    date.fromisoformat(meeting_date)
    if cutoff_utc.tzinfo is None or cutoff_utc.utcoffset() is None:
        raise ValueError('cutoff must be timezone-aware')
    cutoff = cutoff_utc.astimezone(timezone.utc)
    db_conn.row_factory = sqlite3.Row
    rows = db_conn.execute(
        'SELECT * FROM formguide_versions WHERE meeting_date = ? AND venue = ? AND race_number = ?',
        (meeting_date, venue, str(race_number)),
    )
    visible = []
    for row in rows:
        observed = datetime.fromisoformat(row['observed_at_utc'])
        if observed.tzinfo is None or observed.utcoffset() is None:
            raise ValueError('stored timestamp must be timezone-aware')
        observed = observed.astimezone(timezone.utc)
        if observed <= cutoff:
            visible.append((observed, row['id'], dict(row)))
    if not visible:
        return None
    _, _, result = max(visible, key=lambda item: (item[0], item[1]))
    result['cache_key'] = (
        db_label,
        meeting_date,
        venue,
        str(race_number),
        cutoff.isoformat(timespec='microseconds'),
        result['id'],
        result['sha256'],
        result.get('history_sha256'),
    )
    return result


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
    fg_stats: dict = {'checked': 0, 'matched': 0, 'missing': 0, 'mismatches': 0}
    snap_stats = {'checked': 0, 'verified': 0, 'blocked': 0, 'details': {}}

    # 1. Open & verify Formguide DB once via dir_fd + O_NOFOLLOW; never reopen by path.
    db_path = Path(formguide_db_path) if formguide_db_path is not None else None
    db_fd = -1
    db_conn: sqlite3.Connection | None = None
    db_label = ''
    db_ready = False
    try:
        if db_path is None:
            errors.append({'reason': 'au_formguide_db_missing', 'detail': 'formguide_db_path required for AU PIT verification'})
        else:
            import dev_pack_verifier
            db_label = str(db_path)
            try:
                db_fd = dev_pack_verifier._open_regular_nofollow(db_path)
                _check_sqlite_sidecars(db_path)
                db_conn, db_meta = _open_verified_sqlite_from_fd(db_fd, db_label)
                fg_stats.update(db_meta)
                db_ready = True
            except FileNotFoundError as exc:
                errors.append({'reason': 'au_formguide_db_missing', 'path': str(db_path), 'error': str(exc)})
            except (OSError, ValueError, sqlite3.Error) as exc:
                err_msg = str(exc)
                reason = 'wal_present' if 'wal_present' in err_msg else 'au_formguide_db_invalid'
                errors.append({'reason': reason, 'path': str(db_path), 'error': err_msg})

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

            if not db_ready or db_conn is None:
                continue
            cache_key = (m_date, venue, race_no, norm['decision_at_utc'])
            if cache_key not in fg_cache:
                try:
                    fg_cache[cache_key] = _query_formguide_version_conn(
                        db_conn, db_label, m_date, venue, race_no, dec_utc,
                    )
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
    finally:
        if db_conn is not None:
            try:
                db_conn.close()
            except sqlite3.Error:
                pass
        if db_fd != -1:
            try:
                os.close(db_fd)
            except OSError:
                pass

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

    import dev_pack_verifier
    cloexec = dev_pack_verifier._cloexec_flag()
    try:
        snap_dir_fd = dev_pack_verifier._open_dir_nofollow(snap_dir)
    except FileNotFoundError:
        return dict(base, status='blocked', reason='snapshot_dir_missing', snapshot_dir=str(snap_dir))
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.ENOTDIR):
            return dict(base, status='blocked', reason='snapshot_dir_invalid', snapshot_dir=str(snap_dir), detail=str(exc))
        return dict(base, status='blocked', reason='snapshot_dir_unreadable', detail=str(exc))
    except ValueError as exc:
        return dict(base, status='blocked', reason='snapshot_dir_invalid', snapshot_dir=str(snap_dir), detail=str(exc))

    try:
        try:
            mfd = os.open('manifest.json', os.O_RDONLY | os.O_NOFOLLOW | cloexec, dir_fd=snap_dir_fd)
        except FileNotFoundError:
            return dict(base, status='blocked', reason='snapshot_manifest_missing', snapshot_dir=str(snap_dir))
        except OSError as exc:
            return dict(base, status='blocked', reason='snapshot_manifest_invalid', snapshot_dir=str(snap_dir), detail=str(exc))
        try:
            mst = os.fstat(mfd)
            if not stat.S_ISREG(mst.st_mode):
                os.close(mfd)
                return dict(base, status='blocked', reason='snapshot_manifest_invalid', snapshot_dir=str(snap_dir))
            manifest_raw = dev_pack_verifier._read_fd_bytes(mfd)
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
        dir_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | cloexec
        for rel, expected_sha in items:
            if not _HEX64.fullmatch(expected_sha):
                return dict(base, status='blocked', reason='snapshot_file_sha_invalid', file=rel)
            rel_path = Path(rel)
            if rel_path.is_absolute() or '..' in rel_path.parts or not rel_path.parts:
                return dict(base, status='blocked', reason='snapshot_file_path_unsafe', file=rel)
            cur_fd = os.dup(snap_dir_fd)
            try:
                for part in rel_path.parts[:-1]:
                    try:
                        nxt_fd = os.open(part, dir_flags, dir_fd=cur_fd)
                    except FileNotFoundError:
                        return dict(base, status='blocked', reason='snapshot_file_missing', file=rel)
                    except OSError as exc:
                        if exc.errno in (errno.ELOOP, errno.ENOTDIR):
                            return dict(base, status='blocked', reason='snapshot_file_invalid', file=rel)
                        return dict(base, status='blocked', reason='snapshot_file_missing', file=rel)
                    os.close(cur_fd)
                    cur_fd = nxt_fd
                leaf = rel_path.parts[-1]
                try:
                    ffd = os.open(leaf, os.O_RDONLY | os.O_NOFOLLOW | cloexec, dir_fd=cur_fd)
                except FileNotFoundError:
                    return dict(base, status='blocked', reason='snapshot_file_missing', file=rel)
                except OSError as exc:
                    if exc.errno in (errno.ELOOP, errno.ENOTDIR):
                        return dict(base, status='blocked', reason='snapshot_file_invalid', file=rel)
                    return dict(base, status='blocked', reason='snapshot_file_missing', file=rel)
                try:
                    fst = os.fstat(ffd)
                    if not stat.S_ISREG(fst.st_mode):
                        os.close(ffd)
                        return dict(base, status='blocked', reason='snapshot_file_invalid', file=rel)
                    actual_sha = dev_pack_verifier._sha256_fd(ffd)
                except OSError as exc:
                    return dict(base, status='blocked', reason='snapshot_file_invalid', file=rel, detail=str(exc))
                if actual_sha != expected_sha:
                    return dict(base, status='blocked', reason='snapshot_file_sha_mismatch', file=rel)
            finally:
                os.close(cur_fd)
    finally:
        os.close(snap_dir_fd)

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


AU_PRODUCTION_BUILDERS: dict[str, tuple[str, str]] = {
    'au_whole_page_cumulative': ('claw_sportsbet_form', 'pit_runner_stats'),
    'au_ly_latest_cache': ('sb_people_stats', 'load_as_of'),
    'au_full_history_draw_matrix': ('au_racing_engine.draw', 'adjustments'),
    'au_undated_jockey_trainer_tier': ('au_racing_engine.engine_core', 'RacingEngine._rating_known_at_race'),
}


def resolve_au_production_builder(name: str) -> tuple[Callable | None, str | None, str | None]:
    """Resolve the real AU production builder callable (offline; fails closed on error)."""
    spec = AU_PRODUCTION_BUILDERS.get(name)
    if spec is None:
        return None, None, f'unknown_au_production_builder:{name}'
    mod_name, attr_path = spec
    au_root = REPO / '.agents' / 'skills' / 'au_racing'
    au_scripts = au_root / 'au_wong_choi_auto' / 'scripts'
    for p in (au_root, au_scripts):
        sp = str(p)
        if sp not in sys.path:
            sys.path.insert(0, sp)
    try:
        mod = __import__(mod_name, fromlist=['*'])
        obj = mod
        for part in attr_path.split('.'):
            obj = getattr(obj, part)
    except (ImportError, AttributeError, OSError, SystemExit, RuntimeError) as exc:
        return None, f'{mod_name}.{attr_path}', f'{type(exc).__name__}: {exc}'
    if not callable(obj):
        return None, f'{mod_name}.{attr_path}', 'resolved attribute is not callable'
    return obj, f'{mod_name}.{attr_path}', None


def _au_prod_whole_page_cumulative(inputs: Mapping) -> dict:
    """Adapter calling real ``claw_sportsbet_form.pit_runner_stats()`` offline."""
    fn, qual, err = resolve_au_production_builder('au_whole_page_cumulative')
    if fn is None:
        raise RuntimeError(f'production_builder_unavailable: {qual}: {err}')
    stats, overview = fn(
        inputs['runs'],
        inputs['date_str'],
        inputs['venue'],
        inputs['distance'],
        inputs['jockey'],
    )
    return {'H1': {'stats': stats, 'overview': overview}}


def _au_prod_ly_latest_cache(inputs: Mapping) -> dict:
    """Adapter calling real ``sb_people_stats.load_as_of()`` strictly offline."""
    fn, qual, err = resolve_au_production_builder('au_ly_latest_cache')
    if fn is None:
        raise RuntimeError(f'production_builder_unavailable: {qual}: {err}')
    snap_path = inputs.get('cache_path')
    if not snap_path:
        raise ValueError('cache_path required to isolate sb_people_stats.load_as_of from live data')
    import dev_pack_verifier
    snapshot = Path(snap_path).parent / 'AU_Sportsbet_People_Snapshots.jsonl'
    try:
        fd = dev_pack_verifier._open_regular_nofollow(snapshot)
    except FileNotFoundError:
        fd = None
    # load_as_of must read the very same securely opened file, not reopen its path.
    source = mock.Mock()
    source.exists.return_value = fd is not None
    if fd is not None:
        source.open.side_effect = lambda *args, **kwargs: os.fdopen(os.dup(fd), *args, **kwargs)
    try:
        with mock.patch.dict(fn.__globals__, {'snapshot_path': lambda _path: source}):
            res = fn(
                inputs['race_date'], keys=inputs.get('keys'),
                cache=inputs['cache'], path=Path(snap_path),
            )
    finally:
        if fd is not None:
            os.close(fd)
    return {
        str(k): {'ly': v.get('ly'), 'fetched_at': v.get('fetched_at')}
        for k, v in sorted(res.items())
    }


def _au_prod_full_history_draw_matrix(inputs: Mapping) -> dict:
    """Adapter calling real ``au_racing_engine.draw.adjustments()`` (draw matrix retired)."""
    fn, qual, err = resolve_au_production_builder('au_full_history_draw_matrix')
    if fn is None:
        raise RuntimeError(f'production_builder_unavailable: {qual}: {err}')
    adjs = fn(inputs['barriers'])
    return {f'b{i}': {'adj': round(float(v), 8)} for i, v in enumerate(adjs)}


def _au_prod_undated_jockey_trainer_tier(inputs: Mapping) -> dict:
    """Adapter calling real ``RacingEngine._rating_known_at_race()`` offline."""
    fn, qual, err = resolve_au_production_builder('au_undated_jockey_trainer_tier')
    if fn is None:
        raise RuntimeError(f'production_builder_unavailable: {qual}: {err}')
    import importlib
    engine_core = importlib.import_module('au_racing_engine.engine_core')
    engine = engine_core.RacingEngine.__new__(engine_core.RacingEngine)
    engine.race_context = {'meeting_intelligence': {'date': inputs['race_date']}}
    engine.facts_path = None
    out: dict[str, dict] = {}
    with mock.patch.dict(os.environ, {'WC_AU_PIT_TODAY': str(inputs['pit_today'])}):
        for rid, rating in sorted(inputs['ratings'].items()):
            known = fn(engine, rating)
            out[str(rid)] = {'known': known is not None, 'tier': known.get('tier') if isinstance(known, Mapping) else None}
    return out


_AU_PRODUCTION_ADAPTERS: dict[str, Callable] = {
    'au_whole_page_cumulative': _au_prod_whole_page_cumulative,
    'au_ly_latest_cache': _au_prod_ly_latest_cache,
    'au_full_history_draw_matrix': _au_prod_full_history_draw_matrix,
    'au_undated_jockey_trainer_tier': _au_prod_undated_jockey_trainer_tier,
}


def _au_probe_whole_page(inputs: Mapping) -> dict:
    """Reference leak probe: ignores run date cutoff and aggregates all rows (including future)."""
    all_rows = inputs['runs']
    return {'H1': {'stats': {'Career': f'{len(all_rows)}: {sum(1 for r in all_rows if r.get("pos") == "1")}-0-0'}}}


def _au_probe_ly_latest(inputs: Mapping) -> dict:
    """Reference leak probe: reads latest cache or snapshot JSONL row ignoring race_date cutoff."""
    import dev_pack_verifier
    fn, qual, err = resolve_au_production_builder('au_ly_latest_cache')
    if fn is None:
        raise RuntimeError(f'production_builder_unavailable: {qual}: {err}')
    ly_token = fn.__globals__['ly_token']
    wanted = set(inputs['keys']) if inputs.get('keys') is not None else None
    latest: dict[str, tuple[str, Mapping, str]] = {}
    for key, entry in (inputs.get('cache') or {}).items():
        if (wanted is None or key in wanted) and isinstance(entry, Mapping) and isinstance(entry.get('stats'), Mapping) and entry.get('stats'):
            ts = str(entry.get('fetched_at') or '')
            cur = latest.get(key)
            if cur is None or ts >= cur[0]:
                latest[key] = (ts, entry['stats'], ts)
    cache_path = inputs.get('cache_path')
    if cache_path:
        snap_path = Path(cache_path).parent / 'AU_Sportsbet_People_Snapshots.jsonl'
        try:
            snap_fd = dev_pack_verifier._open_regular_nofollow(snap_path)
        except FileNotFoundError:
            snap_fd = -1
        if snap_fd != -1:
            try:
                if not stat.S_ISREG(os.fstat(snap_fd).st_mode):
                    raise ValueError(f'snapshot path is not a regular file: {snap_path}')
                with os.fdopen(snap_fd, 'r', encoding='utf-8') as fh:
                    snap_fd = -1
                    for line in fh:
                        if not line.strip():
                            continue
                        rec = json.loads(line)
                        key = rec.get('key')
                        stats = rec.get('stats')
                        if key and (wanted is None or key in wanted) and isinstance(stats, Mapping) and stats:  # 同 production load_as_of 一樣略過空 stats
                            ts = str(rec.get('captured_at') or '')
                            cur = latest.get(key)
                            if cur is None or ts >= cur[0]:
                                latest[key] = (ts, stats, ts)
            finally:
                if snap_fd != -1:
                    os.close(snap_fd)
    out: dict[str, dict] = {}
    for key, (_ts, stats, fetched_at) in sorted(latest.items()):
        out[str(key)] = {
            'ly': ly_token(stats),
            'fetched_at': fetched_at,
        }
    return out


def _au_probe_draw_history(inputs: Mapping) -> dict:
    """Reference leak probe: computes win rate across all historical_results (including future)."""
    hist = inputs['historical_results']
    win_rate = sum(r['win'] for r in hist) / max(1, len(hist))
    return {f'b{i}': {'adj': round(win_rate, 8)} for i in range(len(inputs['barriers']))}


def _au_probe_undated_tier(inputs: Mapping) -> dict:
    """Reference leak probe: returns all ratings ignoring as_of < race_date cutoff."""
    return {
        str(rid): {'known': bool(rating), 'tier': rating.get('tier') if isinstance(rating, Mapping) else None}
        for rid, rating in sorted(inputs['ratings'].items())
    }


_AU_PRODUCTION_LEAK_PROBES: dict[str, Callable] = {
    'au_whole_page_cumulative': _au_probe_whole_page,
    'au_ly_latest_cache': _au_probe_ly_latest,
    'au_full_history_draw_matrix': _au_probe_draw_history,
    'au_undated_jockey_trainer_tier': _au_probe_undated_tier,
}


def build_au_production_invariance_cases(work_dir: Path) -> dict[str, dict]:
    """Build isolated offline fixture cases wired to the 4 real AU production builders."""
    root = Path(work_dir)
    root.mkdir(parents=True, exist_ok=True)
    race_date = '2026-08-05'
    pit_today = '2026-10-14'

    def _run_row(day: str, pos: str, track: str = 'Randwick', dist: str = '1200', jockey: str = 'J1'):
        y, m, d = day.split('-')
        return {
            'header': {'date': f'{d}/{m}/{y}', 'track': track, 'race': '1', 'dist': dist, 'going': 'Good 4', 'cls': 'BM78'},
            'pos': pos,
            'field': '10',
            'margin': '0' if pos == '1' else '1.0',
            'jockey': jockey,
            'barrier': '1',
            'weight': '58.0',
            'sp': '4.0',
            'is_trial': False,
        }

    # 1. au_whole_page_cumulative -> claw_sportsbet_form.pit_runner_stats
    base_runs = [_run_row('2026-07-20', '2'), _run_row('2026-07-05', '3')]
    future_runs = [_run_row('2026-08-10', '1')] + base_runs
    control_runs = [_run_row('2026-07-20', '1'), _run_row('2026-07-05', '1')]

    # 2. au_ly_latest_cache -> sb_people_stats.load_as_of
    base_dir = root / 'ly_base'
    fut_dir = root / 'ly_future'
    ctrl_dir = root / 'ly_control'
    for d in (base_dir, fut_dir, ctrl_dir):
        d.mkdir(parents=True, exist_ok=True)
    pre_stats = {'12 Months': {'starts': 100, '1st': 10, '2nd': 12, '3rd': 15}}
    post_stats = {'12 Months': {'starts': 101, '1st': 50, '2nd': 12, '3rd': 15}}
    ctrl_stats = {'12 Months': {'starts': 100, '1st': 25, '2nd': 12, '3rd': 15}}
    snap_line = lambda cap, st: json.dumps({
        'captured_at': cap, 'key': 'jockey|j1', 'name': 'J1', 'kind': 'jockey', 'id': 'j1', 'stats': st,
    }) + '\n'
    (base_dir / 'AU_Sportsbet_People_Snapshots.jsonl').write_text(
        snap_line('2026-08-04T00:00:00+00:00', pre_stats), encoding='utf-8',
    )
    (fut_dir / 'AU_Sportsbet_People_Snapshots.jsonl').write_text(
        snap_line('2026-08-04T00:00:00+00:00', pre_stats)
        + snap_line('2026-08-06T00:00:00+00:00', post_stats),
        encoding='utf-8',
    )
    (ctrl_dir / 'AU_Sportsbet_People_Snapshots.jsonl').write_text(
        snap_line('2026-08-04T00:00:00+00:00', ctrl_stats), encoding='utf-8',
    )

    # 3. au_full_history_draw_matrix -> au_racing_engine.draw.adjustments (matrix retired)
    base_barriers = [1, 2, 3, 4, 5, 6, 7, 8]
    ctrl_barriers = [8, 2, 3, 4, 5, 6, 7, 1]

    return {
        'au_whole_page_cumulative': {
            'builder': _au_prod_whole_page_cumulative,
            'leak_probe_builder': _au_probe_whole_page,
            'base_inputs': {'runs': base_runs, 'date_str': race_date, 'venue': 'Randwick', 'distance': 1200, 'jockey': 'J1'},
            'future_inputs': {'runs': future_runs, 'date_str': race_date, 'venue': 'Randwick', 'distance': 1200, 'jockey': 'J1'},
            'control_inputs': {'runs': control_runs, 'date_str': race_date, 'venue': 'Randwick', 'distance': 1200, 'jockey': 'J1'},
        },
        'au_ly_latest_cache': {
            'builder': _au_prod_ly_latest_cache,
            'leak_probe_builder': _au_probe_ly_latest,
            'base_inputs': {
                'race_date': race_date,
                'keys': ['jockey|j1'],
                'cache': {'jockey|j1': {'name': 'J1', 'id': 'j1', 'kind': 'jockey', 'stats': pre_stats, 'fetched_at': '2026-08-04T00:00:00+00:00'}},
                'cache_path': str(base_dir / 'cache.json'),
            },
            'future_inputs': {
                'race_date': race_date,
                'keys': ['jockey|j1'],
                'cache': {'jockey|j1': {'name': 'J1', 'id': 'j1', 'kind': 'jockey', 'stats': post_stats, 'fetched_at': '2026-08-06T00:00:00+00:00'}},
                'cache_path': str(fut_dir / 'cache.json'),
            },
            'control_inputs': {
                'race_date': race_date,
                'keys': ['jockey|j1'],
                'cache': {'jockey|j1': {'name': 'J1', 'id': 'j1', 'kind': 'jockey', 'stats': ctrl_stats, 'fetched_at': '2026-08-04T00:00:00+00:00'}},
                'cache_path': str(ctrl_dir / 'cache.json'),
            },
        },
        'au_full_history_draw_matrix': {
            'builder': _au_prod_full_history_draw_matrix,
            'leak_probe_builder': _au_probe_draw_history,
            'base_inputs': {'barriers': base_barriers, 'historical_results': [{'date': '2026-07-01', 'win': 1}]},
            'future_inputs': {'barriers': base_barriers, 'historical_results': [{'date': '2026-07-01', 'win': 1}, {'date': '2026-08-12', 'win': 0}]},
            'control_inputs': {'barriers': ctrl_barriers, 'historical_results': [{'date': '2026-07-01', 'win': 1}]},
        },
        'au_undated_jockey_trainer_tier': {
            'builder': _au_prod_undated_jockey_trainer_tier,
            'leak_probe_builder': _au_probe_undated_tier,
            'base_inputs': {
                'race_date': race_date,
                'pit_today': pit_today,
                'ratings': {
                    'j1': {'tier': 'T2', 'as_of': '2026-07-01'},
                    'j2': {'tier': 'T1', 'as_of': ''},
                    'j3': {'tier': 'T1', 'as_of': '2026-08-12'},
                },
            },
            'future_inputs': {
                'race_date': race_date,
                'pit_today': pit_today,
                'ratings': {
                    'j1': {'tier': 'T2', 'as_of': '2026-07-01'},
                    'j2': {'tier': 'T3', 'as_of': ''},
                    'j3': {'tier': 'T3', 'as_of': '2026-08-12'},
                },
            },
            'control_inputs': {
                'race_date': race_date,
                'pit_today': pit_today,
                'ratings': {
                    'j1': {'tier': 'T1', 'as_of': '2026-07-01'},
                    'j2': {'tier': 'T1', 'as_of': ''},
                    'j3': {'tier': 'T1', 'as_of': '2026-08-12'},
                },
            },
        },
    }


def check_au_future_invariance(
    cases: Mapping[str, Mapping],
    *,
    require_positive_control: bool = True,
    allow_synthetic: bool = False,
) -> dict:
    """Run ``check_future_invariance()`` across all four known AU future-append leaks.

    Required keys (``KNOWN_LEAK_CHECKS['au']``):
    - ``au_whole_page_cumulative`` -> ``claw_sportsbet_form.pit_runner_stats``
    - ``au_ly_latest_cache`` -> ``sb_people_stats.load_as_of``
    - ``au_full_history_draw_matrix`` -> ``au_racing_engine.draw.adjustments``
    - ``au_undated_jockey_trainer_tier`` -> ``RacingEngine._rating_known_at_race``

    By default (``allow_synthetic=False``), synthetic lambdas/stubs are rejected with
    ``synthetic_builder_rejected``, and unavailable production builders report
    ``production_builder_unavailable``.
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
            'synthetic': bool(allow_synthetic),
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
        prod_qual = None
        if not allow_synthetic:
            prod_fn, prod_qual, prod_err = resolve_au_production_builder(name)
            if prod_fn is None:
                results[name] = {
                    'status': 'blocked',
                    'verified': False,
                    'label': name,
                    'reason': 'production_builder_unavailable',
                    'production_builder': prod_qual,
                    'detail': prod_err,
                    'diffs': [],
                    'positive_control_ok': None,
                }
                failed.append(name)
                first_reason = first_reason or 'production_builder_unavailable'
                continue
            expected_adapter = _AU_PRODUCTION_ADAPTERS.get(name)
            if builder is not prod_fn and builder is not expected_adapter:
                results[name] = {
                    'status': 'blocked',
                    'verified': False,
                    'label': name,
                    'reason': 'synthetic_builder_rejected',
                    'production_builder': prod_qual,
                    'detail': f'要求真正生產 builder {prod_qual}，唔准用合成 builder 當過關',
                    'diffs': [],
                    'positive_control_ok': None,
                }
                failed.append(name)
                first_reason = first_reason or 'synthetic_builder_rejected'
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
        if not allow_synthetic and require_positive_control:
            expected_probe = _AU_PRODUCTION_LEAK_PROBES.get(name)
            if leak_probe_builder is not expected_probe:
                results[name] = {
                    'status': 'blocked',
                    'verified': False,
                    'label': name,
                    'reason': 'synthetic_leak_probe_rejected',
                    'production_builder': prod_qual,
                    'detail': '要求真正參考 leak probe，唔准用合成／切 flag 探針當過關',
                    'diffs': [],
                    'positive_control_ok': False,
                }
                failed.append(name)
                first_reason = first_reason or 'synthetic_leak_probe_rejected'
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
        if prod_qual is not None:
            res['production_builder'] = prod_qual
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
        'synthetic': bool(allow_synthetic),
    }
