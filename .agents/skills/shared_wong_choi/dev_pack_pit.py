"""Generic point-in-time (PIT) verification primitives for dev packs (PR2a).

Enforces ``available_at <= decision_at < start_at`` in UTC while preserving original
timezone labels. Domain-specific PIT adapters (AU / HKJC / NBA / tennis) are NOT
implemented yet in PR2a: ``verify_feature_lineage()`` fails closed with
``status='unsupported'`` unless ``allow_generic=True`` is explicitly passed (for
synthetic unit tests or future PR2b-e domain adapters).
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

SUPPORTED_PIT_DOMAINS: tuple[str, ...] = ()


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


def verify_feature_lineage(
    lineage,
    *,
    domain: str,
    allow_generic: bool = False,
    forbidden_fields: frozenset[str] = DEFAULT_FORBIDDEN_FIELDS,
    required_fields: set[str] | frozenset[str] | None = None,
) -> dict:
    """Validate per-race, per-participant, per-field PIT lineage records.

    By default in PR2a (``allow_generic=False``), unimplemented domains return
    ``status='unsupported'`` so no pack can pass without its domain adapter.
    """
    base = {'domain': domain, 'verified': False, 'errors': [], 'checked': 0}
    if not allow_generic and domain not in SUPPORTED_PIT_DOMAINS:
        return dict(
            base,
            status='unsupported',
            reason=f'{domain}_pit_lineage_unsupported',
            detail=f'PR2a 未實作 {domain} 賽前來源 adapter；未核實前一律阻塞',
        )
    if not isinstance(lineage, list) or not lineage:
        return dict(base, status='blocked', reason='lineage_empty', errors=[{'reason': 'lineage_empty'}])
    errors: list[dict] = []
    seen_keys: set[tuple[str, str, str]] = set()
    seen_fields: set[str] = set()
    normalized: list[dict] = []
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
        normalized.append({
            'race_id': race_id,
            'participant_id': participant_id,
            'field': field,
            'source_sha256': entry['source_sha256'],
            'source_version': entry['source_version'],
            'transform_sha256': entry['transform_sha256'],
            'value_digest': entry['value_digest'],
            'original_timezone': entry.get('original_timezone') or pit_info['available_tz'],
            **pit_info,
        })
    if required_fields:
        missing_required = sorted(set(required_fields) - seen_fields)
        if missing_required:
            errors.append({'reason': 'missing_required_fields', 'fields': missing_required})
    verified = not errors
    return {
        'domain': domain,
        'status': 'verified' if verified else 'blocked',
        'verified': verified,
        'reason': None if verified else errors[0]['reason'],
        'checked': len(lineage),
        'valid_entries': len(normalized),
        'errors': errors,
    }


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
        control_subset = {k: control_map[k] for k in base_map if k in control_map}
        positive_control_ok = (
            set(base_map.keys()) != set(control_map.keys())
            or canonical(base_map) != canonical(control_subset)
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
