"""Independent dev-pack census interface, AU & HKJC offline builders, and comparison (PR2a/PR2b/PR2c).

Implements offline, diagnostic-only expected-census builders for:
- AU: archived Racing Australia state calendars (with independent pre-day witness),
  Acceptances, official results, historical results CSV (byte-level header-located
  Date filter), and sealed prediction records (cross-checked against manifest/path).
- HKJC: official calendar + ``hkjc-history/raw/results/*.html.gz`` cross-checked against
  ``hkjc-history/raw/sectional/<YYYY>/*.html.gz`` across dev seasons 2020-21..2023-24
  (forbids ``ds_SD.jsonl`` / replay dirs as sole denominator; never opens holdout).

``SUPPORTED_DOMAINS`` remains empty so attestation/verify_pack stay blocked;
``DIAGNOSTIC_DOMAINS = frozenset({'au', 'hkjc'})`` enables diagnostic census reports only.
NBA and tennis remain ``status='unsupported'`` pending PR2d-e.

PR2c hardening applied:
- ``_open_regular_fd()`` delegates to ``dev_pack_verifier._open_regular_nofollow()``
  for step-by-step ``dir_fd`` + ``O_NOFOLLOW`` traversal.
- Circular-pack detection (``_find_pack_keys`` / ``_reject_pack_input``) uses iterative
  traversal with cycle protection and no depth limit.
- CSV filtering extracts only the header-located ``Date`` column at byte level before
  decoding any other columns.
- Sealed predictions cross-check dates against snapshot manifest / path.
- RA calendar witness requires independent ``source_path``/``source_sha256`` and
  ``observed_at`` strictly earlier than the racing day.
"""
from __future__ import annotations

from collections.abc import Mapping
import csv
from datetime import date
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import re
import sys
from urllib.parse import unquote

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
for _p in (str(HERE), str(REPO)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import dev_inventory  # noqa: E402

RACING_DOMAINS = ('au', 'hkjc')
SPORTS_DOMAINS = ('nba', 'tennis')
ALL_DOMAINS = RACING_DOMAINS + SPORTS_DOMAINS
HKJC_DEV_SEASONS = ('2020-21', '2021-22', '2022-23', '2023-24')
HKJC_DEV_START = '2020-09-01'
HKJC_DEV_END = '2024-07-31'
AU_DEV_START = '2026-08-05'
AU_DEV_END = dev_inventory.AU_REPLAY_END.isoformat()
EXTERNAL_VOLUME = Path('/Volumes/Kelvin Hardisk 1')
# Formal attestation/verify_pack support stays EMPTY in PR2c (diagnostic-only).
SUPPORTED_DOMAINS: tuple[str, ...] = ()
DIAGNOSTIC_DOMAINS: frozenset[str] = frozenset({'au', 'hkjc'})

AU_REQUIRED_SOURCES = (
    'ra_calendars',
    'ra_acceptances',
    'ra_results',
    'historical_results_csv',
    'sealed_predictions',
)

HKJC_REQUIRED_SOURCES = (
    'official_calendar',
    'raw_results_dir',
    'raw_sectionals_dir',
)

_ISO_DATE = re.compile(r'^\d{4}-\d{2}-\d{2}$')
_ISO_DATE_IN_NAME = re.compile(r'(?<!\d)(\d{4}-\d{2}-\d{2})(?!\d)')
_HEX64 = re.compile(r'^[0-9a-f]{64}$')
_FORBIDDEN_SOURCE_KEYS = frozenset({'pack', 'pack_path', 'pack_records', 'records'})
_HKJC_RESULT_FILE_RE = re.compile(r'^(\d{4}-\d{2}-\d{2})_(\d+)\.html\.gz$')
_HKJC_SECT_FILE_RE = re.compile(r'^(\d{4}-\d{2}-\d{2})_R(\d+)\.html\.gz$')
_HKJC_FORBIDDEN_REPLAY_MARKERS = ('ds_sd.jsonl', 'replay_all', '/replay/')


def hkjc_season(day: str) -> str | None:
    """HKJC racing season: Sep-Jul; August off-season returns None."""
    if not isinstance(day, str) or not _ISO_DATE.fullmatch(day):
        return None
    year, month = int(day[:4]), int(day[5:7])
    if month >= 9:
        return f'{year}-{str(year + 1)[2:]}'
    if month <= 7:
        return f'{year - 1}-{str(year)[2:]}'
    return None


def _find_pack_keys(value) -> list[str]:
    """Iteratively detect forbidden pack keys at arbitrary depth (cycle-safe)."""
    found: set[str] = set()
    visited: set[int] = set()
    stack: list = [value]
    while stack:
        cur = stack.pop()
        if not isinstance(cur, (Mapping, list, tuple)):
            continue
        oid = id(cur)
        if oid in visited:
            continue
        visited.add(oid)
        if isinstance(cur, Mapping):
            found.update(_FORBIDDEN_SOURCE_KEYS & set(cur.keys()))
            for v in cur.values():
                if isinstance(v, (Mapping, list, tuple)):
                    stack.append(v)
        else:
            for item in cur:
                if isinstance(item, (Mapping, list, tuple)):
                    stack.append(item)
    return sorted(found)


def _extract_single_iso_date(name: str) -> str | None:
    matches = _ISO_DATE_IN_NAME.findall(name)
    if len(matches) == 1:
        return matches[0]
    return None


def _extract_all_iso_dates(text: str) -> list[str]:
    return sorted(set(_ISO_DATE_IN_NAME.findall(str(text or ''))))


def _reject_pack_input(value, label: str) -> None:
    """Iteratively reject forbidden pack keys at arbitrary depth (cycle-safe)."""
    visited: set[int] = set()
    stack: list[tuple[object, str]] = [(value, label)]
    while stack:
        cur, cur_label = stack.pop()
        if not isinstance(cur, (Mapping, list, tuple)):
            continue
        oid = id(cur)
        if oid in visited:
            continue
        visited.add(oid)
        if isinstance(cur, Mapping):
            bad = sorted(_FORBIDDEN_SOURCE_KEYS & set(cur.keys()))
            if bad:
                raise ValueError(f'{cur_label} must not pass pack data to build_expected_census: {bad}')
            for k, v in cur.items():
                if isinstance(v, (Mapping, list, tuple)):
                    stack.append((v, f'{cur_label}.{k}'))
        else:
            for idx, item in enumerate(cur):
                if isinstance(item, (Mapping, list, tuple)):
                    stack.append((item, f'{cur_label}[{idx}]'))


def _open_regular_fd(raw_path: str | Path, *, root: Path | None = None) -> int:
    p = Path(raw_path)
    if str(p).startswith(str(EXTERNAL_VOLUME) + '/') and not os.path.ismount(EXTERNAL_VOLUME):
        raise OSError('external_volume_not_mounted')
    import dev_pack_verifier
    return dev_pack_verifier._open_regular_nofollow(p, root=root)


def _read_regular_bytes(raw_path: str | Path, *, root: Path | None = None) -> tuple[bytes, str]:
    fd = _open_regular_fd(raw_path, root=root)
    with os.fdopen(fd, 'rb') as fh:
        data = fh.read()
    return data, hashlib.sha256(data).hexdigest()


def _validate_csv_record_bytes(raw_rec: bytes, row_line: int, *, is_header: bool = False) -> None:
    """Strictly validate RFC-4180 CSV quoting at byte level (fail closed on malformed quotes)."""
    if b'"' not in raw_rec:
        return
    # States: 0 = FIELD_START, 1 = IN_UNQUOTED, 2 = IN_QUOTED, 3 = AFTER_QUOTE
    state = 0
    i = 0
    n = len(raw_rec)
    label = 'CSV header' if is_header else f'CSV field at line {row_line}'
    while i < n:
        ch = raw_rec[i]
        if state == 0:  # FIELD_START
            if ch == 0x22:  # '"'
                state = 2
            elif ch == 0x2C:  # ','
                state = 0
            elif ch in (0x0A, 0x0D):  # '\n' or '\r'
                if ch == 0x0D and i + 1 < n and raw_rec[i + 1] == 0x0A:
                    i += 2
                else:
                    i += 1
                if i != n:
                    raise csv.Error(f'unexpected trailing bytes in {label}')
                return
            else:
                state = 1
        elif state == 1:  # IN_UNQUOTED
            if ch == 0x22:  # '"'
                raise csv.Error(f'unexpected quote in unquoted {label}')
            elif ch == 0x2C:  # ','
                state = 0
            elif ch in (0x0A, 0x0D):
                if ch == 0x0D and i + 1 < n and raw_rec[i + 1] == 0x0A:
                    i += 2
                else:
                    i += 1
                if i != n:
                    raise csv.Error(f'unexpected trailing bytes in {label}')
                return
        elif state == 2:  # IN_QUOTED
            if ch == 0x22:  # '"'
                state = 3
        else:  # state == 3, AFTER_QUOTE
            if ch == 0x22:  # escaped '""'
                state = 2
            elif ch == 0x2C:  # ','
                state = 0
            elif ch in (0x0A, 0x0D):
                if ch == 0x0D and i + 1 < n and raw_rec[i + 1] == 0x0A:
                    i += 2
                else:
                    i += 1
                if i != n:
                    raise csv.Error(f'unexpected trailing bytes in {label}')
                return
            else:
                raise csv.Error(f'unexpected character after closing quote in {label}')
        i += 1
    if state == 2:
        raise csv.Error(f'unclosed quoted {label}')


def _path_and_inode_identity(raw_path: str | Path) -> tuple[str, str, tuple[int, int] | None]:
    """Return ``(norm_path, real_path, (st_dev, st_ino) | None)`` without opening or reading bytes."""
    import dev_pack_verifier
    raw_s = str(raw_path)
    norm_p = str(dev_pack_verifier._norm_with_macos_root(Path(raw_s)))
    if raw_s.startswith(str(EXTERNAL_VOLUME) + '/') and not os.path.ismount(EXTERNAL_VOLUME):
        return norm_p, norm_p, None
    try:
        real_p = os.path.realpath(raw_s)
    except OSError:
        return norm_p, norm_p, None
    try:
        st = os.stat(real_p)
        inode_id: tuple[int, int] | None = (st.st_dev, st.st_ino)
    except OSError:
        inode_id = None
    return norm_p, real_p, inode_id


def _load_au_parsers():
    au_root = REPO / '.agents' / 'skills' / 'au_racing'
    au_daily = au_root / 'au_daily_auto'
    au_scripts = au_root / 'au_wong_choi_auto' / 'scripts'
    for p in (au_root, au_daily, au_scripts):
        sp = str(p)
        if sp not in sys.path:
            sys.path.insert(0, sp)
    import au_exotic_recovery  # noqa: E402
    from au_benter_stage2 import normalise_name  # noqa: E402
    from au_result_identity import normalize_venue_name  # noqa: E402
    import ra_fields  # noqa: E402
    return ra_fields, au_exotic_recovery, normalize_venue_name, normalise_name


class _OfflineRaFetcher:
    """Serve ``ra_fields`` exclusively from caller-supplied local archived HTML files."""

    def __init__(self, url_to_path: Mapping[str, str | Path]):
        self._url_map: dict[str, Path] = {}
        self._key_map: dict[tuple[str, str], Path] = {}
        self.digests: list[dict] = []
        self.missing_urls: list[str] = []
        self.errors: list[dict] = []
        self._seen_digests: set[tuple[str, str]] = set()
        for url, path in url_to_path.items():
            p = Path(path)
            self._url_map[url] = p
            if 'Key=' in url and '/FreeFields/' in url:
                page = url.split('/FreeFields/', 1)[1].split('.aspx', 1)[0]
                key = unquote(url.split('Key=', 1)[1]).strip()
                self._key_map[(page, key)] = p

    def get(self, url: str, force: bool = False, max_age: float | None = None) -> str | None:
        path = self._url_map.get(url)
        if path is None and 'Key=' in url and '/FreeFields/' in url:
            page = url.split('/FreeFields/', 1)[1].split('.aspx', 1)[0]
            key = unquote(url.split('Key=', 1)[1]).strip()
            path = self._key_map.get((page, key))
        if path is None:
            self.missing_urls.append(url)
            return None
        try:
            raw, digest = _read_regular_bytes(path)
            text = raw.decode('utf-8')
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            self.errors.append({'source': 'ra_offline', 'url': url, 'path': str(path), 'error': str(exc)})
            return None
        rec_key = (str(path), digest)
        if rec_key not in self._seen_digests:
            self._seen_digests.add(rec_key)
            self.digests.append({'kind': 'ra_archived_html', 'path': str(path), 'sha256': digest})
        return text


def _extract_au_dev_dates(dev_index) -> tuple[list[str] | None, str | None, str | None]:
    raw_dates = dev_index.get('dates') if isinstance(dev_index, Mapping) else dev_index
    if not isinstance(raw_dates, list) or not raw_dates:
        return None, 'dev_index_missing', 'dev_index 必須提供非空日期清單（dates）'
    seen: set[str] = set()
    dups: list[str] = []
    for item in raw_dates:
        if not isinstance(item, str) or not _ISO_DATE.fullmatch(item):
            return None, 'dev_index_invalid', f'無效日期：{item!r}'
        try:
            if date.fromisoformat(item).isoformat() != item:
                return None, 'dev_index_invalid', f'無效日曆日期：{item!r}'
        except ValueError:
            return None, 'dev_index_invalid', f'無效日曆日期：{item!r}'
        if item in seen:
            dups.append(item)
        seen.add(item)
    if dups:
        return None, 'dev_index_duplicate_dates', f'重複日期：{sorted(set(dups))}'
    outside = [d for d in sorted(seen) if not (AU_DEV_START <= d <= AU_DEV_END)]
    if outside:
        return None, 'dev_dates_outside_au_dev', f'日期超出 AU dev 範圍（{AU_DEV_START}–{AU_DEV_END}）：{outside}'
    return sorted(seen), None, None


def _resolve_venue_label(
    day: str,
    venue: str,
    cal_venues_for_day: list[str],
    ra_fields,
    normalize_venue_name,
    conflicts: list[dict],
    source_name: str,
) -> str:
    norm = normalize_venue_name(venue)
    if not cal_venues_for_day:
        return str(venue).strip()
    exact = [v for v in cal_venues_for_day if normalize_venue_name(v) == norm]
    if len(exact) == 1:
        return exact[0]
    matched = [v for v in cal_venues_for_day if ra_fields.matches_venue(v, venue)]
    if len(matched) == 1:
        return matched[0]
    if len(matched) > 1:
        conflicts.append({
            'kind': 'ambiguous_venue_match',
            'source': source_name,
            'date': day,
            'venue': venue,
            'candidates': sorted(matched),
        })
    return str(venue).strip()


def _normalize_horse_set(names, normalise_name) -> tuple[set[str], list[str]]:
    seen: set[str] = set()
    dups: list[str] = []
    for name in names:
        tok = normalise_name(name)
        if not tok:
            continue
        if tok in seen:
            dups.append(tok)
        else:
            seen.add(tok)
    return seen, sorted(set(dups))


def _build_au_expected_census(dev_index, sources) -> dict:
    """Independently build AU dev expected census from local archived sources only."""
    base = {
        'domain': 'au',
        'result_type': 'census_result',
        'status': 'blocked',
        'verified': False,
        'races': None,
        'ids': None,
        'participants': None,
        'allowed_dates': None,
        'missing_days': [],
        'ra_calendar_provenance': 'unverified_no_independent_witness',
        'sources': [],
        'exclusions': [],
        'duplicates': [],
        'conflicts': [],
        'missing_sources': [],
        'source_errors': [],
        'per_day': {},
    }
    dev_dates, idx_err, idx_detail = _extract_au_dev_dates(dev_index)
    if idx_err is not None or dev_dates is None:
        return dict(base, reason=idx_err or 'dev_index_invalid', detail=idx_detail)

    if not isinstance(sources, Mapping):
        return dict(
            base,
            reason='au_sources_incomplete',
            detail='sources 必須提供獨立封存來源 dict',
            missing_sources=list(AU_REQUIRED_SOURCES),
        )
    if sources.get('ra_calendar_is_live') is True:
        return dict(
            base,
            reason='ra_live_calendar_insufficient',
            detail='RA 州曆會滾動，今日即時頁面唔能夠證明歷史齊全',
        )
    missing_sources = [k for k in AU_REQUIRED_SOURCES if not sources.get(k)]
    if missing_sources:
        return dict(
            base,
            reason='au_sources_incomplete',
            detail=f'欠缺獨立 AU 封存來源：{missing_sources}',
            missing_sources=missing_sources,
        )
    ra_cals = sources['ra_calendars']
    if isinstance(ra_cals, Mapping) and (
        ra_cals.get('is_live_calendar') is True
        or any(isinstance(v, Mapping) and v.get('is_live_calendar') is True for v in ra_cals.values())
    ):
        return dict(
            base,
            reason='ra_live_calendar_insufficient',
            detail='RA 州曆會滾動，今日即時頁面唔能夠證明歷史齊全',
        )

    ra_fields, au_exotic_recovery, normalize_venue_name, normalise_name = _load_au_parsers()

    source_digests: list[dict] = []
    source_errors: list[dict] = []
    duplicates: list[dict] = []
    conflicts: list[dict] = []
    exclusions: list[dict] = []
    missing_cal_states: list[str] = []
    circular_pack_rejected = False

    # Parse exclusion / cancellation rules explicitly frozen by caller.
    excluded_keys: dict[tuple[str, str, str], str] = {}
    raw_excl = sources.get('excluded_races') or ()
    if isinstance(raw_excl, list):
        for item in raw_excl:
            if isinstance(item, Mapping) and item.get('date') and item.get('venue') and item.get('race') is not None:
                key = (str(item['date']).strip(), normalize_venue_name(item['venue']), str(item['race']).strip())
                reason = str(item.get('reason') or 'pre_frozen_exclusion')
                excluded_keys[key] = reason
                exclusions.append({'date': key[0], 'venue': str(item['venue']).strip(), 'race': key[2], 'reason': reason})

    # 1. RA archived state calendars (per-day or single archived snapshot; never live/network).
    # Never trust self-declared ra_calendar_is_live=False / omission: require independent witness.
    cal_witness = sources.get('ra_calendar_witness')
    cal_witness_ok = True
    cal_witness_checked = 0
    if callable(cal_witness):
        ra_calendar_provenance = 'witnessed'
    else:
        cal_witness_ok = False
        ra_calendar_provenance = 'unverified_no_independent_witness'

    cal_meetings_by_day: dict[str, list[dict]] = {d: [] for d in dev_dates}
    cal_url_map: dict[str, Path] = {}
    per_day_cal = (
        isinstance(ra_cals, Mapping)
        and bool(ra_cals)
        and all(isinstance(k, str) and _ISO_DATE.fullmatch(k) for k in ra_cals.keys())
    )
    if not isinstance(ra_cals, Mapping):
        source_errors.append({'source': 'ra_calendars', 'error': 'must be a mapping'})
        cal_witness_ok = False
        ra_calendar_provenance = 'blocked'
    else:
        for d in dev_dates:
            state_map = ra_cals.get(d) if per_day_cal else ra_cals
            if not isinstance(state_map, Mapping):
                missing_cal_states.append(f'{d}:ALL')
                continue
            day_urls: dict[str, str | Path] = {}
            path_to_state: dict[str, str] = {}
            for st in ra_fields.STATES:
                p = state_map.get(st)
                if not p:
                    missing_cal_states.append(f'{d}:{st}')
                    continue
                url = f'{ra_fields.BASE}/FreeFields/Calendar.aspx?State={st}'
                day_urls[url] = p
                path_to_state[str(Path(p))] = st
                cal_url_map[f'{d}|{url}'] = Path(p)
            if not day_urls:
                continue
            fetcher = _OfflineRaFetcher(day_urls)
            meetings = ra_fields.meetings_for(d, fetcher=fetcher, states=tuple(s for s in ra_fields.STATES if s in state_map))
            source_digests.extend(fetcher.digests)
            source_errors.extend(fetcher.errors)
            if callable(cal_witness):
                import dev_pack_pit
                prod_paths: set[str] = set()
                prod_shas: set[str] = set()
                prod_ids: set[str] = set()
                prod_threads: set[str] = set()
                raw_prod = sources.get('producer')
                if isinstance(raw_prod, Mapping):
                    if raw_prod.get('id'):
                        prod_ids.add(str(raw_prod['id']).strip())
                    if raw_prod.get('thread_id'):
                        prod_threads.add(str(raw_prod['thread_id']).strip())
                    for p_key in ('source_path', 'path'):
                        if raw_prod.get(p_key):
                            prod_paths.add(os.path.normpath(str(raw_prod[p_key])))
                    for s_key in ('source_sha256', 'sha256'):
                        if raw_prod.get(s_key):
                            prod_shas.add(str(raw_prod[s_key]).strip().lower())
                for pp in (sources.get('producer_source_paths') or ()):
                    if pp:
                        prod_paths.add(os.path.normpath(str(pp)))
                for ps in (sources.get('producer_source_shas') or ()):
                    if ps:
                        prod_shas.add(str(ps).strip().lower())
                prod_real_paths: set[str] = set()
                prod_inodes: set[tuple[int, int]] = set()
                for pp in list(prod_paths):
                    if '\x00' in pp:
                        continue
                    pn, pr, pi = _path_and_inode_identity(pp)
                    prod_paths.add(pn)
                    prod_real_paths.add(pr)
                    if pi is not None:
                        prod_inodes.add(pi)
                cal_norm_paths: set[str] = set()
                cal_real_paths: set[str] = set()
                cal_inodes: set[tuple[int, int]] = set()
                cal_shas: set[str] = set()
                for c_dig in fetcher.digests:
                    c_norm = os.path.normpath(c_dig['path'])
                    cal_norm_paths.add(c_norm)
                    cal_shas.add(str(c_dig['sha256']).strip().lower())
                    cn, cr, ci = _path_and_inode_identity(c_norm)
                    cal_norm_paths.add(cn)
                    cal_real_paths.add(cr)
                    if ci is not None:
                        cal_inodes.add(ci)

                for dig in fetcher.digests:
                    st_name = path_to_state.get(dig['path'], 'UNKNOWN')
                    try:
                        observed = cal_witness(st_name, d, dig['sha256'])
                    except Exception as exc:
                        cal_witness_ok = False
                        ra_calendar_provenance = 'blocked'
                        source_errors.append({
                            'source': 'ra_calendars',
                            'date': d,
                            'state': st_name,
                            'error': f'ra_calendar_witness_failed: {type(exc).__name__}: {exc}',
                        })
                        continue
                    if observed is None:
                        cal_witness_ok = False
                        ra_calendar_provenance = 'blocked'
                        source_errors.append({
                            'source': 'ra_calendars',
                            'date': d,
                            'state': st_name,
                            'error': 'ra_calendar_witness_missing',
                        })
                        continue
                    if not isinstance(observed, Mapping):
                        cal_witness_ok = False
                        ra_calendar_provenance = 'blocked'
                        source_errors.append({
                            'source': 'ra_calendars',
                            'date': d,
                            'state': st_name,
                            'error': 'ra_calendar_witness_independence_unproven',
                        })
                        continue
                    obs_ts = observed.get('observed_at')
                    w_path = observed.get('source_path')
                    w_sha = observed.get('source_sha256')
                    raw_w_path = w_path.strip() if isinstance(w_path, str) else ''
                    if (
                        not obs_ts
                        or not isinstance(w_path, str)
                        or not raw_w_path
                        or '\x00' in raw_w_path
                        or not os.path.isabs(raw_w_path)
                        or '..' in Path(raw_w_path).parts
                        or not isinstance(w_sha, str)
                        or not _HEX64.fullmatch(w_sha.strip().lower())
                    ):
                        cal_witness_ok = False
                        ra_calendar_provenance = 'blocked'
                        source_errors.append({
                            'source': 'ra_calendars',
                            'date': d,
                            'state': st_name,
                            'error': 'ra_calendar_witness_independence_unproven',
                        })
                        continue
                    norm_w_path = os.path.normpath(raw_w_path)
                    norm_w_sha = w_sha.strip().lower()
                    w_norm_sys, real_w_path, _w_pre_inode = _path_and_inode_identity(norm_w_path)
                    w_id = str(observed.get('witness_id') or '').strip()
                    w_thread = str(observed.get('thread_id') or '').strip()
                    if (
                        norm_w_path in cal_norm_paths
                        or w_norm_sys in cal_norm_paths
                        or real_w_path in cal_real_paths
                        or norm_w_sha in cal_shas
                        or norm_w_path in prod_paths
                        or w_norm_sys in prod_paths
                        or real_w_path in prod_real_paths
                        or norm_w_sha in prod_shas
                        or (w_id and w_id in prod_ids)
                        or (w_thread and w_thread in prod_threads)
                    ):
                        cal_witness_ok = False
                        ra_calendar_provenance = 'blocked'
                        conflicts.append({
                            'kind': 'ra_calendar_witness_not_independent',
                            'date': d,
                            'state': st_name,
                            'witness_path': norm_w_path,
                            'witness_sha256': norm_w_sha,
                        })
                        continue
                    try:
                        w_fd = _open_regular_fd(norm_w_path)
                        with os.fdopen(w_fd, 'rb') as w_fh:
                            w_stat = os.fstat(w_fh.fileno())
                            w_inode = (w_stat.st_dev, w_stat.st_ino)
                            w_digest = hashlib.sha256()
                            for chunk in iter(lambda: w_fh.read(1024 * 1024), b''):
                                w_digest.update(chunk)
                            actual_w_sha = w_digest.hexdigest()
                    except (OSError, ValueError) as exc:
                        cal_witness_ok = False
                        ra_calendar_provenance = 'blocked'
                        err_code = (
                            'external_volume_not_mounted'
                            if 'external_volume_not_mounted' in str(exc)
                            else f'ra_calendar_witness_file_invalid: {type(exc).__name__}: {exc}'
                        )
                        source_errors.append({
                            'source': 'ra_calendars',
                            'date': d,
                            'state': st_name,
                            'error': err_code,
                        })
                        continue
                    if (
                        w_inode in cal_inodes
                        or w_inode in prod_inodes
                        or actual_w_sha in cal_shas
                        or actual_w_sha in prod_shas
                    ):
                        cal_witness_ok = False
                        ra_calendar_provenance = 'blocked'
                        conflicts.append({
                            'kind': 'ra_calendar_witness_not_independent',
                            'date': d,
                            'state': st_name,
                            'witness_path': norm_w_path,
                            'witness_sha256': actual_w_sha,
                        })
                        continue
                    if actual_w_sha != norm_w_sha:
                        cal_witness_ok = False
                        ra_calendar_provenance = 'blocked'
                        source_errors.append({
                            'source': 'ra_calendars',
                            'date': d,
                            'state': st_name,
                            'error': 'ra_calendar_witness_sha_mismatch',
                            'witness_path': norm_w_path,
                            'expected_sha256': norm_w_sha,
                            'actual_sha256': actual_w_sha,
                        })
                        continue
                    try:
                        obs_utc, _ = dev_pack_pit.parse_timestamp_utc(obs_ts)
                    except (ValueError, TypeError) as exc:
                        cal_witness_ok = False
                        ra_calendar_provenance = 'blocked'
                        source_errors.append({
                            'source': 'ra_calendars',
                            'date': d,
                            'state': st_name,
                            'error': f'ra_calendar_witness_invalid: {exc}',
                        })
                        continue
                    if obs_utc.date().isoformat() >= d:
                        cal_witness_ok = False
                        ra_calendar_provenance = 'blocked'
                        conflicts.append({
                            'kind': 'ra_calendar_observed_not_before_day',
                            'date': d,
                            'state': st_name,
                            'observed_at_utc': obs_utc.isoformat(),
                        })
                        continue
                    cal_witness_checked += 1
            cal_meetings_by_day[d] = meetings
        if callable(cal_witness) and cal_witness_checked == 0 and cal_witness_ok:
            cal_witness_ok = False
            ra_calendar_provenance = 'unverified_no_independent_witness'

    # Index calendar meetings per day (canonical venue name + key).
    cal_venues_by_day: dict[str, list[str]] = {}
    cal_key_by_day_venue: dict[tuple[str, str], str] = {}
    cal_race_meetings: dict[str, set[str]] = {d: set() for d in dev_dates}
    for d in dev_dates:
        venues = []
        seen_v: set[str] = set()
        for m in cal_meetings_by_day[d]:
            v = str(m['venue']).strip()
            if v in seen_v:
                duplicates.append({'source': 'ra_calendars', 'date': d, 'venue': v, 'race': None})
                continue
            seen_v.add(v)
            venues.append(v)
            cal_key_by_day_venue[(d, v)] = m['key']
            cal_race_meetings[d].add(v)
        cal_venues_by_day[d] = sorted(venues)

    # 2. RA Acceptances (offline via ra_fields.acceptances).
    acc_races: dict[tuple[str, str, str], set[str]] = {}
    raw_acc = sources['ra_acceptances']
    if not isinstance(raw_acc, list):
        source_errors.append({'source': 'ra_acceptances', 'error': 'must be a list'})
    else:
        for item in raw_acc:
            if not isinstance(item, Mapping) or not item.get('date') or not item.get('venue') or not item.get('path'):
                source_errors.append({'source': 'ra_acceptances', 'error': f'invalid entry: {item!r}'})
                continue
            d, venue, path = str(item['date']).strip(), str(item['venue']).strip(), item['path']
            if d not in cal_venues_by_day:
                conflicts.append({'kind': 'extra_date_in_source', 'source': 'ra_acceptances', 'date': d, 'venue': venue})
                continue
            canon_venue = _resolve_venue_label(d, venue, cal_venues_by_day[d], ra_fields, normalize_venue_name, conflicts, 'ra_acceptances')
            key = item.get('key') or cal_key_by_day_venue.get((d, canon_venue)) or f'{ra_fields.ra_date(d)},{item.get("state", "NSW")},{canon_venue}'
            url = ra_fields._page_url('Acceptances', key)
            fetcher = _OfflineRaFetcher({url: path})
            parsed = ra_fields.acceptances(key, fetcher=fetcher, force=True)
            source_digests.extend(fetcher.digests)
            source_errors.extend(fetcher.errors)
            if not parsed:
                source_errors.append({'source': 'ra_acceptances', 'date': d, 'venue': venue, 'path': str(path), 'error': 'no races parsed'})
                continue
            for rno, rinfo in parsed.items():
                rkey = (d, canon_venue, str(rno))
                if rkey in acc_races:
                    duplicates.append({'source': 'ra_acceptances', 'date': d, 'venue': canon_venue, 'race': str(rno)})
                    continue
                horses, h_dups = _normalize_horse_set([r.get('horse', '') for r in rinfo.get('runners', [])], normalise_name)
                if h_dups:
                    duplicates.append({'source': 'ra_acceptances', 'date': d, 'venue': canon_venue, 'race': str(rno), 'horses': h_dups})
                acc_races[rkey] = horses

    # 3. RA Official Results HTML (via au_exotic_recovery._ra_races).
    res_races: dict[tuple[str, str, str], set[str]] = {}
    raw_res = sources['ra_results']
    if not isinstance(raw_res, list):
        source_errors.append({'source': 'ra_results', 'error': 'must be a list'})
    else:
        for item in raw_res:
            if not isinstance(item, Mapping) or not item.get('date') or not item.get('venue') or not item.get('path'):
                source_errors.append({'source': 'ra_results', 'error': f'invalid entry: {item!r}'})
                continue
            d, venue, path = str(item['date']).strip(), str(item['venue']).strip(), item['path']
            if d not in cal_venues_by_day:
                conflicts.append({'kind': 'extra_date_in_source', 'source': 'ra_results', 'date': d, 'venue': venue})
                continue
            try:
                raw, digest = _read_regular_bytes(path)
                parsed = au_exotic_recovery._ra_races(raw, d, venue)
            except (OSError, ValueError, UnicodeDecodeError) as exc:
                err_code = 'external_volume_not_mounted' if 'external_volume_not_mounted' in str(exc) else str(exc)
                source_errors.append({'source': 'ra_results', 'date': d, 'venue': venue, 'path': str(path), 'error': err_code})
                continue
            source_digests.append({'kind': 'ra_official_results', 'path': str(path), 'sha256': digest})
            canon_venue = _resolve_venue_label(d, venue, cal_venues_by_day[d], ra_fields, normalize_venue_name, conflicts, 'ra_results')
            for rno, rinfo in parsed.items():
                rkey = (d, canon_venue, str(rno))
                excl_key = (d, normalize_venue_name(canon_venue), str(rno))
                if rinfo.get('invalid'):
                    exclusions.append({'date': d, 'venue': canon_venue, 'race': str(rno), 'reason': 'ra_result_invalid'})
                    continue
                if excl_key in excluded_keys:
                    continue
                if rkey in res_races:
                    duplicates.append({'source': 'ra_results', 'date': d, 'venue': canon_venue, 'race': str(rno)})
                    continue
                horses, h_dups = _normalize_horse_set([name for _pos, name in rinfo['rows'].values()], normalise_name)
                if h_dups:
                    duplicates.append({'source': 'ra_results', 'date': d, 'venue': canon_venue, 'race': str(rno), 'horses': h_dups})
                res_races[rkey] = horses

    # 4. Historical results CSV (AU_Historical_Raw_Race_Results.csv): stream & filter by dev date FIRST.
    csv_races: dict[tuple[str, str, str], set[str]] = {}
    csv_spec = sources['historical_results_csv']
    csv_path = csv_spec.get('path') if isinstance(csv_spec, Mapping) else csv_spec
    csv_declared_date = (
        str(csv_spec.get('date')).strip()
        if isinstance(csv_spec, Mapping) and csv_spec.get('date') not in (None, '')
        else None
    )
    if not csv_path:
        source_errors.append({'source': 'historical_results_csv', 'error': 'path missing'})
    else:
        pre_csv_date = csv_declared_date or _extract_single_iso_date(Path(csv_path).name)
        skip_csv_file = False
        if pre_csv_date is not None:
            if not _ISO_DATE.fullmatch(pre_csv_date):
                source_errors.append({'source': 'historical_results_csv', 'path': str(csv_path), 'error': f'bad date {pre_csv_date!r}'})
                skip_csv_file = True
            elif not (AU_DEV_START <= pre_csv_date <= AU_DEV_END):
                conflicts.append({'kind': 'date_outside_au_dev', 'source': 'historical_results_csv', 'date': pre_csv_date})
                skip_csv_file = True
            elif pre_csv_date not in cal_venues_by_day:
                conflicts.append({'kind': 'extra_date_in_source', 'source': 'historical_results_csv', 'date': pre_csv_date})
                skip_csv_file = True
        if not skip_csv_file:
            try:
                fd = _open_regular_fd(csv_path)
                digest = hashlib.sha256()
                skipped_outside_dev = 0
                skipped_unrequested = 0
                seen_csv_rows: set[tuple[str, str, str, str]] = set()
                with os.fdopen(fd, 'rb') as fh, io.TextIOWrapper(fh, encoding='latin-1', newline='') as text_fh:
                    raw_buf: list[bytes] = []
                    phys_line = 1

                    def _iter_csv_lines():
                        for line in text_fh:
                            raw_buf.append(line.encode('latin-1'))
                            yield line

                    reader = csv.reader(_iter_csv_lines(), strict=True)
                    raw_header_fields = next(reader, None)
                    raw_header_bytes = b''.join(raw_buf)
                    phys_line += len(raw_buf)
                    raw_buf.clear()
                    _validate_csv_record_bytes(raw_header_bytes, 1, is_header=True)
                    if raw_header_fields is None:
                        header_fields: list[str] = []
                    else:
                        raw_header_bytes.decode('utf-8')
                        header_fields = [col.encode('latin-1').decode('utf-8') for col in raw_header_fields]
                    required_cols = {'Date', 'Track', 'Race', 'Horse'}
                    if not header_fields or not required_cols.issubset(set(header_fields)):
                        raise ValueError(f'missing required CSV columns: {sorted(required_cols - set(header_fields or ()))}')
                    dup_cols = sorted(col for col in required_cols if header_fields.count(col) > 1)
                    if dup_cols:
                        raise ValueError(f'duplicate required CSV columns: {dup_cols}')
                    idx_date = header_fields.index('Date')
                    idx_track = header_fields.index('Track')
                    idx_race = header_fields.index('Race')
                    idx_horse = header_fields.index('Horse')
                    digest.update(raw_header_bytes)
                    for raw_row in reader:
                        row_line = phys_line
                        raw_rec_bytes = b''.join(raw_buf)
                        phys_line += len(raw_buf)
                        raw_buf.clear()
                        _validate_csv_record_bytes(raw_rec_bytes, row_line)
                        if not raw_rec_bytes.strip():
                            continue
                        if idx_date >= len(raw_row):
                            source_errors.append({'source': 'historical_results_csv', 'row': row_line, 'error': 'bad date missing_column'})
                            continue
                        d = raw_row[idx_date].encode('latin-1').strip().decode('ascii', errors='replace')
                        if not d or not _ISO_DATE.fullmatch(d):
                            source_errors.append({'source': 'historical_results_csv', 'row': row_line, 'error': f'bad date {d!r}'})
                            continue
                        if not (AU_DEV_START <= d <= AU_DEV_END):
                            skipped_outside_dev += 1
                            continue
                        if d not in cal_venues_by_day:
                            skipped_unrequested += 1
                            continue
                        raw_rec_bytes.decode('utf-8')
                        row = [cell.encode('latin-1').decode('utf-8') for cell in raw_row]
                        digest.update(raw_rec_bytes)
                        venue = str(row[idx_track] if idx_track < len(row) else '').strip()
                        race_no = str(row[idx_race] if idx_race < len(row) else '').strip()
                        horse = normalise_name(row[idx_horse] if idx_horse < len(row) else '')
                        if not venue or not race_no or not horse:
                            source_errors.append({'source': 'historical_results_csv', 'row': row_line, 'error': 'empty track/race/horse'})
                            continue
                        canon_venue = _resolve_venue_label(d, venue, cal_venues_by_day[d], ra_fields, normalize_venue_name, conflicts, 'historical_results_csv')
                        rkey = (d, canon_venue, race_no)
                        if (d, normalize_venue_name(canon_venue), race_no) in excluded_keys:
                            continue
                        row_sig = (d, canon_venue, race_no, horse)
                        if row_sig in seen_csv_rows:
                            duplicates.append({'source': 'historical_results_csv', 'date': d, 'venue': canon_venue, 'race': race_no, 'horse': horse})
                            continue
                        seen_csv_rows.add(row_sig)
                        csv_races.setdefault(rkey, set()).add(horse)
                source_digests.append({
                    'kind': 'historical_results_csv_dev_slice',
                    'path': str(csv_path),
                    'sha256': digest.hexdigest(),
                    'scope': 'dev_dates_only',
                    'skipped_outside_dev_rows': skipped_outside_dev,
                    'skipped_unrequested_rows': skipped_unrequested,
                })
            except (OSError, ValueError, UnicodeDecodeError, csv.Error) as exc:
                err_code = 'external_volume_not_mounted' if 'external_volume_not_mounted' in str(exc) else str(exc)
                source_errors.append({'source': 'historical_results_csv', 'path': str(csv_path), 'error': err_code})

    # 5. Sealed prediction records (independent of pack): check date BEFORE reading, reject pack JSON.
    pred_races: dict[tuple[str, str, str], set[str]] = {}
    raw_preds = sources['sealed_predictions']
    if not isinstance(raw_preds, list):
        source_errors.append({'source': 'sealed_predictions', 'error': 'must be a list'})
    else:
        all_pred_norm_paths: set[str] = set()
        all_pred_real_paths: set[str] = set()
        all_pred_inodes: set[tuple[int, int]] = set()
        identity_failed = False
        for pre_item in raw_preds:
            if isinstance(pre_item, Mapping) and pre_item.get('path'):
                try:
                    p_norm, p_real, p_ino = _path_and_inode_identity(str(pre_item['path']))
                except ValueError as exc:  # e.g. embedded NUL: fail closed, read nothing
                    source_errors.append({'source': 'sealed_predictions',
                                          'error': f'invalid prediction path: {exc}'})
                    identity_failed = True
                    continue
                all_pred_norm_paths.add(p_norm)
                all_pred_real_paths.add(p_real)
                if p_ino is not None:
                    all_pred_inodes.add(p_ino)
        for item in ([] if identity_failed else raw_preds):
            if not isinstance(item, Mapping):
                source_errors.append({'source': 'sealed_predictions', 'error': f'invalid entry: {item!r}'})
                continue
            entries: list[dict] = []
            if item.get('path'):
                pred_path_str = str(item['path'])
                path_dates = _extract_all_iso_dates(pred_path_str)
                declared_raw = str(item.get('date')).strip() if item.get('date') not in (None, '') else None
                manifest_path_str = str(item['manifest_path']).strip() if item.get('manifest_path') not in (None, '') else None
                if declared_raw is None:
                    if len(path_dates) == 1:
                        declared_date = path_dates[0]
                    else:
                        source_errors.append({'source': 'sealed_predictions', 'path': pred_path_str, 'error': 'date_required_before_read'})
                        continue
                else:
                    declared_date = declared_raw
                if not _ISO_DATE.fullmatch(declared_date):
                    source_errors.append({'source': 'sealed_predictions', 'path': pred_path_str, 'error': f'bad date {declared_date!r}'})
                    continue
                if not (AU_DEV_START <= declared_date <= AU_DEV_END):
                    conflicts.append({'kind': 'date_outside_au_dev', 'source': 'sealed_predictions', 'date': declared_date, 'venue': item.get('venue')})
                    continue
                if declared_date not in cal_venues_by_day:
                    conflicts.append({'kind': 'extra_date_in_source', 'source': 'sealed_predictions', 'date': declared_date, 'venue': item.get('venue')})
                    continue
                # Never trust self-declared date alone: require corroboration by dated path and/or snapshot manifest.
                if path_dates and (len(path_dates) != 1 or path_dates[0] != declared_date):
                    conflicts.append({
                        'kind': 'prediction_path_date_mismatch',
                        'source': 'sealed_predictions',
                        'declared_date': declared_date,
                        'path_dates': path_dates,
                        'path': pred_path_str,
                    })
                    continue
                if not path_dates and not manifest_path_str:
                    conflicts.append({
                        'kind': 'prediction_date_uncorroborated',
                        'source': 'sealed_predictions',
                        'declared_date': declared_date,
                        'path': pred_path_str,
                    })
                    continue
                expected_pred_sha: str | None = None
                verified_manifest_digest: dict | None = None
                if manifest_path_str:
                    try:
                        m_norm, m_real, m_ino = _path_and_inode_identity(manifest_path_str)
                    except ValueError as exc:
                        source_errors.append({'source': 'sealed_predictions',
                                              'error': f'invalid manifest path: {exc}'})
                        continue
                    if (
                        m_norm in all_pred_norm_paths
                        or m_real in all_pred_real_paths
                        or (m_ino is not None and m_ino in all_pred_inodes)
                    ):
                        conflicts.append({
                            'kind': 'prediction_manifest_aliases_prediction',
                            'source': 'sealed_predictions',
                            'path': pred_path_str,
                            'manifest_path': manifest_path_str,
                        })
                        continue
                    m_path_dates = _extract_all_iso_dates(manifest_path_str)
                    if m_path_dates and (len(m_path_dates) != 1 or m_path_dates[0] != declared_date):
                        conflicts.append({
                            'kind': 'prediction_manifest_date_mismatch',
                            'source': 'sealed_predictions',
                            'declared_date': declared_date,
                            'manifest_dates': m_path_dates,
                            'manifest_path': manifest_path_str,
                        })
                        continue
                    try:
                        raw_m, m_sha = _read_regular_bytes(manifest_path_str)
                        parsed_m = json.loads(raw_m.decode('utf-8'))
                    except (OSError, ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
                        err_code = 'external_volume_not_mounted' if 'external_volume_not_mounted' in str(exc) else str(exc)
                        source_errors.append({'source': 'sealed_predictions', 'path': manifest_path_str, 'error': f'manifest_unreadable: {err_code}'})
                        continue
                    if not isinstance(parsed_m, Mapping):
                        source_errors.append({'source': 'sealed_predictions', 'path': manifest_path_str, 'error': 'manifest_invalid'})
                        continue
                    m_dates: set[str] = set()
                    for dk in ('date', 'meeting_date'):
                        mv = parsed_m.get(dk)
                        if isinstance(mv, str) and _ISO_DATE.fullmatch(mv.strip()):
                            m_dates.add(mv.strip())
                    ev_start = parsed_m.get('event_start')
                    if isinstance(ev_start, str) and len(ev_start) >= 10 and _ISO_DATE.fullmatch(ev_start[:10]):
                        m_dates.add(ev_start[:10])
                    if not m_dates or m_dates != {declared_date}:
                        conflicts.append({
                            'kind': 'prediction_manifest_date_mismatch',
                            'source': 'sealed_predictions',
                            'declared_date': declared_date,
                            'manifest_dates': sorted(m_dates),
                            'manifest_path': manifest_path_str,
                        })
                        continue
                    import dev_pack_verifier
                    norm_manifest_dir = str(dev_pack_verifier._norm_with_macos_root(Path(manifest_path_str).parent))
                    norm_pred_path = str(dev_pack_verifier._norm_with_macos_root(Path(pred_path_str)))
                    try:
                        cand_rel = os.path.relpath(norm_pred_path, norm_manifest_dir)
                    except ValueError:
                        cand_rel = '..'
                    if not cand_rel or cand_rel == '.' or os.path.isabs(cand_rel) or '..' in Path(cand_rel).parts:
                        conflicts.append({
                            'kind': 'prediction_manifest_path_unsafe',
                            'source': 'sealed_predictions',
                            'path': pred_path_str,
                            'manifest_path': manifest_path_str,
                        })
                        continue
                    pred_rel = os.path.normpath(cand_rel)
                    m_files = parsed_m.get('files')
                    matched_shas: list[str] = []
                    unsafe_entry = False
                    if isinstance(m_files, list):
                        for mf in m_files:
                            if not isinstance(mf, Mapping):
                                continue
                            raw_ep = str(mf.get('path') or '').strip()
                            if not raw_ep:
                                continue
                            ep_clean = raw_ep.replace('\\', '/')
                            ep = Path(ep_clean)
                            if ep.is_absolute() or '..' in ep.parts or '\\' in raw_ep:
                                unsafe_entry = True
                                continue
                            if os.path.normpath(ep_clean) == pred_rel:
                                matched_shas.append(str(mf.get('sha256') or '').strip().lower())
                    elif isinstance(m_files, Mapping):
                        for rel_k, val in m_files.items():
                            raw_ep = str(rel_k or '').strip()
                            if not raw_ep:
                                continue
                            ep_clean = raw_ep.replace('\\', '/')
                            ep = Path(ep_clean)
                            if ep.is_absolute() or '..' in ep.parts or '\\' in raw_ep:
                                unsafe_entry = True
                                continue
                            if os.path.normpath(ep_clean) == pred_rel:
                                fsha = val.get('sha256') if isinstance(val, Mapping) else val
                                matched_shas.append(str(fsha or '').strip().lower())
                    else:
                        source_errors.append({'source': 'sealed_predictions', 'path': manifest_path_str, 'error': 'manifest_files_invalid'})
                        continue
                    if not matched_shas:
                        conflicts.append({
                            'kind': 'prediction_manifest_path_unsafe' if unsafe_entry else 'prediction_not_in_manifest',
                            'source': 'sealed_predictions',
                            'path': pred_path_str,
                            'manifest_path': manifest_path_str,
                        })
                        continue
                    if len(matched_shas) > 1:
                        conflicts.append({
                            'kind': 'prediction_manifest_ambiguous',
                            'source': 'sealed_predictions',
                            'path': pred_path_str,
                            'manifest_path': manifest_path_str,
                        })
                        continue
                    expected_pred_sha = matched_shas[0]
                    if not _HEX64.fullmatch(expected_pred_sha):
                        conflicts.append({
                            'kind': 'prediction_manifest_sha_invalid',
                            'source': 'sealed_predictions',
                            'path': pred_path_str,
                            'manifest_path': manifest_path_str,
                        })
                        continue
                    verified_manifest_digest = {'kind': 'sealed_prediction_manifest', 'path': manifest_path_str, 'sha256': m_sha}
                try:
                    raw_p, p_sha = _read_regular_bytes(pred_path_str)
                except (OSError, ValueError) as exc:
                    err_code = 'external_volume_not_mounted' if 'external_volume_not_mounted' in str(exc) else str(exc)
                    source_errors.append({'source': 'sealed_predictions', 'path': pred_path_str, 'error': err_code})
                    continue
                if expected_pred_sha is not None and p_sha != expected_pred_sha:
                    conflicts.append({
                        'kind': 'prediction_manifest_sha_mismatch',
                        'source': 'sealed_predictions',
                        'path': pred_path_str,
                        'manifest_path': manifest_path_str,
                    })
                    continue
                try:
                    parsed_p = json.loads(raw_p.decode('utf-8'))
                except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
                    source_errors.append({'source': 'sealed_predictions', 'path': pred_path_str, 'error': str(exc)})
                    continue
                if verified_manifest_digest is not None:
                    source_digests.append(verified_manifest_digest)
                bad_pack_keys = _find_pack_keys(parsed_p)
                if bad_pack_keys:
                    circular_pack_rejected = True
                    source_errors.append({
                        'source': 'sealed_predictions',
                        'path': pred_path_str,
                        'error': 'circular_pack_input_rejected',
                        'forbidden_keys': bad_pack_keys,
                    })
                    continue
                if isinstance(parsed_p, Mapping) and parsed_p.get('date') not in (None, ''):
                    file_date = str(parsed_p['date']).strip()
                    if file_date != declared_date:
                        conflicts.append({
                            'kind': 'prediction_date_mismatch',
                            'source': 'sealed_predictions',
                            'declared_date': declared_date,
                            'file_date': file_date,
                        })
                        continue
                source_digests.append({'kind': 'sealed_predictions', 'path': pred_path_str, 'sha256': p_sha})
                if isinstance(parsed_p, Mapping) and isinstance(parsed_p.get('races'), list):
                    for rr in parsed_p['races']:
                        if isinstance(rr, Mapping):
                            rr_date = rr.get('date')
                            if rr_date not in (None, '') and str(rr_date).strip() != declared_date:
                                conflicts.append({
                                    'kind': 'prediction_date_mismatch',
                                    'source': 'sealed_predictions',
                                    'declared_date': declared_date,
                                    'file_date': str(rr_date).strip(),
                                })
                                continue
                            entries.append({
                                'date': rr_date or parsed_p.get('date') or declared_date,
                                'venue': rr.get('venue') or parsed_p.get('venue') or item.get('venue'),
                                'race': rr.get('race'),
                                'horses': rr.get('horses') or [],
                            })
                else:
                    source_errors.append({'source': 'sealed_predictions', 'path': pred_path_str, 'error': 'invalid prediction JSON'})
                    continue
            else:
                bad_item_keys = _find_pack_keys(item)
                if bad_item_keys:
                    circular_pack_rejected = True
                    source_errors.append({'source': 'sealed_predictions', 'error': 'circular_pack_input_rejected', 'forbidden_keys': bad_item_keys})
                    continue
                conflicts.append({
                    'kind': 'prediction_date_uncorroborated',
                    'source': 'sealed_predictions',
                    'declared_date': item.get('date'),
                })
                continue
            for ent in entries:
                d = str(ent.get('date') or '').strip()
                venue = str(ent.get('venue') or '').strip()
                race_no = str(ent.get('race') or '').strip()
                if not d or not venue or not race_no:
                    source_errors.append({'source': 'sealed_predictions', 'error': f'incomplete entry: {ent!r}'})
                    continue
                if not _ISO_DATE.fullmatch(d):
                    source_errors.append({'source': 'sealed_predictions', 'error': f'bad date {d!r}'})
                    continue
                if not (AU_DEV_START <= d <= AU_DEV_END):
                    conflicts.append({'kind': 'date_outside_au_dev', 'source': 'sealed_predictions', 'date': d, 'venue': venue})
                    continue
                if d not in cal_venues_by_day:
                    conflicts.append({'kind': 'extra_date_in_source', 'source': 'sealed_predictions', 'date': d, 'venue': venue})
                    continue
                canon_venue = _resolve_venue_label(d, venue, cal_venues_by_day[d], ra_fields, normalize_venue_name, conflicts, 'sealed_predictions')
                rkey = (d, canon_venue, race_no)
                if (d, normalize_venue_name(canon_venue), race_no) in excluded_keys:
                    continue
                if rkey in pred_races:
                    duplicates.append({'source': 'sealed_predictions', 'date': d, 'venue': canon_venue, 'race': race_no})
                    continue
                horses, h_dups = _normalize_horse_set(ent.get('horses') or [], normalise_name)
                if h_dups:
                    duplicates.append({'source': 'sealed_predictions', 'date': d, 'venue': canon_venue, 'race': race_no, 'horses': h_dups})
                pred_races[rkey] = horses

    # Filter pre-frozen exclusions out of acceptances too.
    for rkey in list(acc_races.keys()):
        if (rkey[0], normalize_venue_name(rkey[1]), rkey[2]) in excluded_keys:
            acc_races.pop(rkey, None)

    # Cross-source reconciliation per day and per race.
    source_maps = {
        'ra_acceptances': acc_races,
        'ra_results': res_races,
        'historical_results_csv': csv_races,
        'sealed_predictions': pred_races,
    }
    all_keys = sorted(set().union(*(m.keys() for m in source_maps.values())))
    present_dates = {k[0] for k in all_keys}
    missing_days: list[str] = []
    extra_days = sorted(present_dates - set(dev_dates))
    per_day: dict[str, dict] = {}
    for d in dev_dates:
        cal_v = set(cal_venues_by_day.get(d, []))
        day_keys = [k for k in all_keys if k[0] == d]
        is_missing_day = not day_keys
        if is_missing_day:
            missing_days.append(d)
            conflicts.append({'kind': 'missing_day', 'date': d})
        day_src_keys = {name: {k for k in m if k[0] == d} for name, m in source_maps.items()}
        day_union = set(day_keys)
        # Calendar meeting coverage check
        seen_meetings = {k[1] for k in day_src_keys['ra_results']}
        missing_meetings = sorted(cal_v - seen_meetings)
        extra_meetings = sorted(seen_meetings - cal_v)
        for mv in missing_meetings:
            conflicts.append({'kind': 'calendar_meeting_missing_results', 'date': d, 'venue': mv})
        for ev in extra_meetings:
            conflicts.append({'kind': 'results_meeting_missing_calendar', 'date': d, 'venue': ev})
        missing_by_src = {
            name: [[k[0], k[1], k[2]] for k in sorted(day_union - sk)]
            for name, sk in day_src_keys.items()
        }
        for name, miss_list in missing_by_src.items():
            for mr in miss_list:
                conflicts.append({'kind': 'missing_race_in_source', 'source': name, 'race': mr})
        # Participant agreement check for races present in >=2 sources.
        participant_conflicts = []
        for k in day_keys:
            present = {name: m[k] for name, m in source_maps.items() if k in m}
            if len(present) >= 2:
                sets = list(present.values())
                if any(s != sets[0] for s in sets[1:]):
                    detail = {
                        'kind': 'participant_mismatch',
                        'race': [k[0], k[1], k[2]],
                        'by_source': {name: sorted(s) for name, s in present.items()},
                    }
                    participant_conflicts.append(detail)
                    conflicts.append(detail)
        per_day[d] = {
            'missing_day': is_missing_day,
            'ra_calendar_meetings': sorted(cal_v),
            'missing_calendar_meetings': missing_meetings,
            'extra_results_meetings': extra_meetings,
            'counts': {name: len(sk) for name, sk in day_src_keys.items()},
            'missing_in_source': missing_by_src,
            'participant_conflicts': participant_conflicts,
            'exclusions': [e for e in exclusions if e['date'] == d],
        }
    for ed in extra_days:
        conflicts.append({'kind': 'extra_day_not_in_dev_index', 'date': ed})

    # Decide status (strictly fail-closed, using dev_dates as denominator).
    blockers: list[str] = []
    if circular_pack_rejected:
        blockers.append('circular_pack_input_rejected')
    if missing_cal_states:
        blockers.append('au_sources_incomplete')
    if any(e.get('error') == 'external_volume_not_mounted' for e in source_errors):
        blockers.append('external_volume_not_mounted')
    if source_errors:
        blockers.append('au_source_unreadable')
    if duplicates:
        blockers.append('duplicate_race')
    if not all_keys:
        blockers.append('expected_census_empty')
    if missing_days:
        blockers.append('missing_day')
    if not cal_witness_ok:
        blockers.append('ra_calendar_provenance_unverified')
    if conflicts:
        blockers.append('source_conflict')

    verified = not blockers
    final_races = [[k[0], k[1], k[2]] for k in all_keys] if verified else None
    final_participants = {f'{k[0]}|{k[1]}|{k[2]}': sorted(res_races[k]) for k in all_keys} if verified else None
    final_dates = sorted(present_dates) if verified else None
    return {
        'domain': 'au',
        'result_type': 'census_result',
        'status': 'verified' if verified else 'blocked',
        'verified': verified,
        'reason': None if verified else blockers[0],
        'blockers': blockers,
        'detail': None if verified else f'AU 獨立 census 阻塞：{blockers}',
        'races': final_races,
        'ids': None,
        'participants': final_participants,
        'allowed_dates': final_dates,
        'missing_days': missing_days,
        'ra_calendar_provenance': ra_calendar_provenance,
        'sources': source_digests,
        'missing_sources': missing_cal_states,
        'source_errors': source_errors,
        'duplicates': duplicates,
        'conflicts': conflicts,
        'exclusions': exclusions,
        'per_day': per_day,
    }


def _hkjc_canon_venue(raw_venue) -> str | None:
    text = str(raw_venue or '').strip()
    low = text.casefold().replace(' ', '').replace('_', '')
    if text in ('沙田', 'ST') or low in ('shatin', 'st'):
        return 'ShaTin'
    if text in ('跑馬地', 'HV') or low in ('happyvalley', 'hv'):
        return 'HappyValley'
    return None


def _hkjc_path_has_forbidden_replay(raw_val) -> bool:
    if raw_val is None:
        return False
    text = str(raw_val).replace('\\', '/').casefold()
    return any(marker in text for marker in _HKJC_FORBIDDEN_REPLAY_MARKERS)


def _hkjc_parse_result_html(html: str, expected_day: str, expected_race: int) -> dict:
    """Parse HKJC official result HTML page (stdlib/bs4 only, no pandas/network)."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, 'html.parser')
    meeting = soup.select_one('.raceMeeting_select')
    card = soup.select_one('.race_tab')
    venue = None
    page_day = None
    page_race = None
    if meeting is not None:
        m = re.search(r'賽事日期\s*[:：]\s*(\d{2})/(\d{2})/(\d{4})\s*(沙田|跑馬地)', meeting.get_text(' ', strip=True))
        if m:
            page_day = f'{m.group(3)}-{m.group(2)}-{m.group(1)}'
            venue = _hkjc_canon_venue(m.group(4))
    if card is not None:
        nm = re.search(r'第\s*(\d+)\s*場', card.get_text(' ', strip=True))
        if nm:
            page_race = int(nm.group(1))
    if venue is None or page_day is None or page_race is None:
        return {'ok': False, 'error': 'result_page_identity_missing'}
    if page_day != expected_day or page_race != expected_race:
        return {
            'ok': False,
            'error': 'result_page_identity_mismatch',
            'page_day': page_day,
            'page_race': page_race,
        }
    perf_table = None
    for tbl in soup.find_all('table'):
        header_txt = ' '.join(c.get_text(' ', strip=True) for c in tbl.find_all(['th', 'td'], limit=20))
        if '馬號' in header_txt and ('名次' in header_txt or '檔位' in header_txt):
            perf_table = tbl
            break
    if perf_table is None:
        return {'ok': False, 'error': 'result_table_missing'}
    runners: set[str] = set()
    dup_runners: list[str] = []
    headers = [c.get_text(' ', strip=True) for c in perf_table.find('tr').find_all(['th', 'td'])] if perf_table.find('tr') else []
    idx_no = headers.index('馬號') if '馬號' in headers else 1
    for tr in perf_table.find_all('tr')[1:]:
        tds = tr.find_all('td')
        if len(tds) <= idx_no:
            continue
        horse_no = tds[idx_no].get_text(strip=True)
        if not horse_no.isdigit():
            continue
        if horse_no in runners:
            dup_runners.append(horse_no)
        runners.add(horse_no)
    if not runners:
        return {'ok': False, 'error': 'result_table_empty'}
    return {
        'ok': True,
        'date': page_day,
        'venue': venue,
        'race': str(page_race),
        'runners': runners,
        'dup_runners': sorted(set(dup_runners)),
    }


_HKJC_DATE_TOKEN_RE = re.compile(
    r'(?<!\d)(\d{4}-\d{2}-\d{2}|\d{4}/\d{2}/\d{2}|\d{2}/\d{2}/\d{4}|\d{4}年\d{1,2}月\d{1,2}日)(?!\d)'
)
_HKJC_DATE_LABEL_RE = re.compile(
    r'(?:賽事日期|Race\s*Date)\s*[:：]\s*'
    r'(\d{4}-\d{2}-\d{2}|\d{4}/\d{2}/\d{2}|\d{2}/\d{2}/\d{4}|\d{4}年\d{1,2}月\d{1,2}日)',
    re.IGNORECASE,
)
_HKJC_NON_RACE_DATE_CLAUSE_RE = re.compile(
    r'(?:最後)?(?:更新|修改|上載|上傳|發布|發佈|列印|建立|產生|下載|資料更新|記錄|核對)\s*(?:日期|時間)?\s*(?:於|于)?\s*[:：]?\s*'
    r'(?:\d{4}-\d{2}-\d{2}|\d{4}/\d{2}/\d{2}|\d{2}/\d{2}/\d{4}|\d{4}年\d{1,2}月\d{1,2}日)'
    r'|(?:last\s+updated|updated(?:\s+on|\s+date)?|modified(?:\s+date)?|printed(?:\s+date)?|published(?:\s+date)?)\s*[:：]?\s*'
    r'(?:\d{4}-\d{2}-\d{2}|\d{4}/\d{2}/\d{2}|\d{2}/\d{2}/\d{4}|\d{4}年\d{1,2}月\d{1,2}日)',
    re.IGNORECASE,
)
_HKJC_RACEDATE_PARAM_RE = re.compile(r'[?&]RaceDate=([^&#\s]+)', re.IGNORECASE)


def _hkjc_is_excluded_date_node(node) -> bool:
    if node.find_parent(['select', 'option', 'script', 'style', 'footer']) is not None:
        return True
    for parent in node.parents:
        if not getattr(parent, 'attrs', None):
            continue
        cls = parent.get('class') or []
        cls_str = ' '.join(cls) if isinstance(cls, list) else str(cls)
        ident = str(parent.get('id') or '')
        tag_meta = f'{cls_str} {ident}'.casefold()
        if any(tok in tag_meta for tok in ('footer', 'lastupdate', 'last_update', 'last-update')):
            return True
    return False


def _hkjc_normalize_date_token(raw_tok: str) -> str | None:
    tok = str(raw_tok or '').strip()
    if re.fullmatch(r'\d{4}-\d{2}-\d{2}', tok):
        iso = tok
    elif re.fullmatch(r'\d{4}/\d{2}/\d{2}', tok):
        iso = tok.replace('/', '-')
    elif re.fullmatch(r'\d{2}/\d{2}/\d{4}', tok):
        iso = f'{tok[6:10]}-{tok[3:5]}-{tok[0:2]}'
    else:
        ym = re.fullmatch(r'(\d{4})年(\d{1,2})月(\d{1,2})日', tok)
        if not ym:
            return None
        iso = f'{ym.group(1)}-{int(ym.group(2)):02d}-{int(ym.group(3)):02d}'
    try:
        if date.fromisoformat(iso).isoformat() != iso:
            return None
    except ValueError:
        return None
    return iso


def _hkjc_extract_sectional_date(soup) -> tuple[str | None, str | None]:
    """Extract a single verified ISO race date from HKJC sectional HTML.

    Cross-checks explicit race-date labels, header containers (excluding footer/update
    dates), and form/canonical/selected-option dates. Refuses update-date-only or
    form-only pages (no generic body-text fallback).
    """
    def _collect_tokens(tokens: list[str]) -> tuple[set[str], bool]:
        valid: set[str] = set()
        saw_invalid = False
        for tok in tokens:
            iso = _hkjc_normalize_date_token(tok)
            if iso is None:
                saw_invalid = True
            else:
                valid.add(iso)
        return valid, saw_invalid

    def _clean_text(el, *, skip_ancestors: set[int] | None = None) -> str:
        parts = []
        for node in el.find_all(string=True):
            if _hkjc_is_excluded_date_node(node):
                continue
            if skip_ancestors and any(id(p) in skip_ancestors for p in node.parents):
                continue
            txt = str(node).replace('\xa0', ' ').strip()
            if txt:
                parts.append(txt)
        return _HKJC_NON_RACE_DATE_CLAUSE_RE.sub(' ', ' '.join(parts))

    non_select_text = _clean_text(soup)

    # 1. Explicit race-date labels (never bare 更新日期 / footer update timestamps).
    label_tokens: list[str] = _HKJC_DATE_LABEL_RE.findall(non_select_text)
    label_dates, label_invalid = _collect_tokens(label_tokens)
    if label_invalid:
        return None, 'sectional_date_invalid'
    if len(label_dates) > 1:
        return None, 'sectional_date_ambiguous'

    # 2. Form / canonical URL / selected dropdown dates.
    form_tokens: list[str] = []
    for tag in soup.select('form[action], link[rel="canonical"]'):
        attr = tag.get('action') if tag.name == 'form' else tag.get('href')
        if not attr:
            continue
        for raw_param in _HKJC_RACEDATE_PARAM_RE.findall(str(attr)):
            decoded = unquote(raw_param).strip()
            if decoded:
                form_tokens.append(decoded)
    for opt in soup.select('select option[selected]'):
        opt_tokens = _HKJC_DATE_TOKEN_RE.findall(str(opt.get('value') or ''))
        if not opt_tokens:
            opt_tokens = _HKJC_DATE_TOKEN_RE.findall(opt.get_text(' ', strip=True))
        form_tokens.extend(opt_tokens)
    form_dates, form_invalid = _collect_tokens(form_tokens)
    if form_invalid:
        return None, 'sectional_date_invalid'
    if len(form_dates) > 1:
        return None, 'sectional_date_ambiguous'

    # 3. Header containers (exclude footer/update clauses; allow next-meeting bare
    # date inside .raceMeeting_select only when that element itself carries a race-date label).
    sub_hdr_ids = {id(el) for el in soup.select('.race_tab, .race_head, h1, h2')}
    labeled_meeting_selects = {
        id(el)
        for el in soup.select('.raceMeeting_select')
        if _HKJC_DATE_LABEL_RE.search(_clean_text(el, skip_ancestors=sub_hdr_ids))
    }
    hdr_tokens: list[str] = []
    for el in soup.select('.raceMeeting_select, .race_tab, .race_head, header, h1, h2'):
        if id(el) in labeled_meeting_selects:
            hdr_tokens.extend(_HKJC_DATE_LABEL_RE.findall(_clean_text(el, skip_ancestors=sub_hdr_ids)))
            continue
        skip = labeled_meeting_selects if el.name == 'header' else None
        hdr_tokens.extend(_HKJC_DATE_TOKEN_RE.findall(_clean_text(el, skip_ancestors=skip)))
    hdr_dates, hdr_invalid = _collect_tokens(hdr_tokens)
    if hdr_invalid:
        return None, 'sectional_date_invalid'
    if len(hdr_dates) > 1:
        return None, 'sectional_date_ambiguous'

    header_side = label_dates | hdr_dates
    if not header_side:
        return None, 'sectional_date_missing'
    if len(header_side) > 1:
        return None, 'sectional_date_ambiguous'
    if form_dates and form_dates != header_side:
        return None, 'sectional_date_mismatch'
    return next(iter(header_side)), None


def _hkjc_parse_sectional_html(
    html: str,
    expected_race: int,
    *,
    expected_day: str,
    expected_dir_year: str | None = None,
) -> dict:
    """Parse HKJC sectional HTML page for cross-checking race date, dir year, number, venue, and runners."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, 'html.parser')
    table = soup.find('table', class_='race_table')
    if table is None:
        return {'ok': False, 'error': 'sectional_table_missing'}
    page_day, date_err = _hkjc_extract_sectional_date(soup)
    if date_err is not None or page_day is None:
        return {'ok': False, 'error': date_err or 'sectional_date_missing'}
    if page_day != expected_day:
        return {
            'ok': False,
            'error': 'sectional_date_mismatch',
            'page_day': page_day,
            'expected_day': expected_day,
        }
    if expected_dir_year is not None and page_day[:4] != expected_dir_year:
        return {
            'ok': False,
            'error': 'sectional_year_dir_mismatch',
            'page_day': page_day,
            'dir_year': expected_dir_year,
        }
    page_text = soup.get_text(' ', strip=True).replace('\xa0', ' ')
    head = re.search(r'第\s*(\d+)\s*場', page_text)
    if head and int(head.group(1)) != expected_race:
        return {'ok': False, 'error': 'sectional_race_mismatch', 'page_race': int(head.group(1))}
    venue = None
    if '沙田' in page_text and '跑馬地' not in page_text:
        venue = 'ShaTin'
    elif '跑馬地' in page_text and '沙田' not in page_text:
        venue = 'HappyValley'
    runners: set[str] = set()
    dup_runners: list[str] = []
    for tr in table.find_all('tr'):
        tds = tr.find_all('td')
        if len(tds) < 3:
            continue
        horse_no = tds[1].get_text(strip=True)
        if not horse_no.isdigit():
            continue
        if horse_no in runners:
            dup_runners.append(horse_no)
        runners.add(horse_no)
    if not runners:
        return {'ok': False, 'error': 'sectional_table_empty'}
    return {'ok': True, 'date': page_day, 'venue': venue, 'runners': runners, 'dup_runners': sorted(set(dup_runners))}


def _hkjc_normalize_calendar(raw_calendar) -> tuple[dict[tuple[str, str], str] | None, list[str], list[dict], list[dict]]:
    """Normalize HKJC official calendar into ``{(date, race): venue}`` without reading replay/holdout."""
    errors: list[dict] = []
    conflicts: list[dict] = []
    entries: list = []
    if isinstance(raw_calendar, (str, Path)):
        cal_path = str(raw_calendar)
        if _hkjc_path_has_forbidden_replay(cal_path):
            return None, [], [{'source': 'official_calendar', 'path': cal_path, 'error': 'hkjc_forbidden_replay_denominator'}], conflicts
        try:
            raw_bytes, _sha = _read_regular_bytes(cal_path)
            parsed = json.loads(raw_bytes.decode('utf-8'))
        except (OSError, ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            return None, [], [{'source': 'official_calendar', 'path': cal_path, 'error': str(exc)}], conflicts
        entries = parsed.get('races') if isinstance(parsed, Mapping) and isinstance(parsed.get('races'), list) else parsed
    elif isinstance(raw_calendar, Mapping):
        if _hkjc_path_has_forbidden_replay(raw_calendar.get('source_path') or raw_calendar.get('path')):
            return None, [], [{'source': 'official_calendar', 'error': 'hkjc_forbidden_replay_denominator'}], conflicts
        if isinstance(raw_calendar.get('races'), list):
            entries = raw_calendar['races']
        else:
            # Support {date: {'venue': ..., 'races': [1, 2, ...]}}
            for day, info in sorted(raw_calendar.items()):
                if not isinstance(day, str) or not _ISO_DATE.fullmatch(day):
                    errors.append({'source': 'official_calendar', 'error': f'bad_date:{day!r}'})
                    continue
                if not isinstance(info, Mapping):
                    errors.append({'source': 'official_calendar', 'date': day, 'error': 'invalid_day_entry'})
                    continue
                venue = info.get('venue')
                race_nos = info.get('races')
                if not isinstance(race_nos, list) or not race_nos:
                    errors.append({'source': 'official_calendar', 'date': day, 'error': 'empty_races'})
                    continue
                for rno in race_nos:
                    entries.append({'date': day, 'venue': venue, 'race': rno})
    elif isinstance(raw_calendar, list):
        entries = raw_calendar
    else:
        return None, [], [{'source': 'official_calendar', 'error': 'must_be_mapping_list_or_path'}], conflicts

    if not isinstance(entries, list) or not entries:
        return None, [], [{'source': 'official_calendar', 'error': 'official_calendar_empty'}], conflicts

    cal_map: dict[tuple[str, str], str] = {}
    dates_seen: set[str] = set()
    for item in entries:
        if isinstance(item, (list, tuple)) and len(item) == 3:
            day_raw, venue_raw, race_raw = item[0], item[1], item[2]
        elif isinstance(item, Mapping):
            day_raw = item.get('date')
            venue_raw = item.get('venue') or item.get('meeting')
            race_raw = item.get('race') or item.get('race_no')
        else:
            errors.append({'source': 'official_calendar', 'error': f'invalid_entry:{item!r}'})
            continue
        day = str(day_raw or '').strip()
        if not _ISO_DATE.fullmatch(day):
            errors.append({'source': 'official_calendar', 'error': f'bad_date:{day!r}'})
            continue
        try:
            if date.fromisoformat(day).isoformat() != day:
                raise ValueError('bad calendar date')
        except ValueError:
            errors.append({'source': 'official_calendar', 'error': f'bad_date:{day!r}'})
            continue
        if not (HKJC_DEV_START <= day <= HKJC_DEV_END) or hkjc_season(day) not in HKJC_DEV_SEASONS:
            conflicts.append({'kind': 'dev_dates_outside_hkjc_dev', 'source': 'official_calendar', 'date': day})
            continue
        venue = _hkjc_canon_venue(venue_raw)
        if venue is None:
            errors.append({'source': 'official_calendar', 'date': day, 'error': f'unknown_venue:{venue_raw!r}'})
            continue
        try:
            race_int = int(str(race_raw).strip())
            if race_int < 1:
                raise ValueError('race < 1')
        except (ValueError, TypeError):
            errors.append({'source': 'official_calendar', 'date': day, 'error': f'bad_race:{race_raw!r}'})
            continue
        rkey = (day, str(race_int))
        if rkey in cal_map:
            conflicts.append({'kind': 'duplicate_race', 'source': 'official_calendar', 'date': day, 'race': str(race_int)})
            continue
        cal_map[rkey] = venue
        dates_seen.add(day)
    return cal_map, sorted(dates_seen), errors, conflicts


def _build_hkjc_expected_census(dev_index, sources) -> dict:
    """Independently build HKJC 4-season dev expected census from local official originals.

    Cross-checks official calendar, ``hkjc-history/raw/results/*.html.gz``, and
    ``hkjc-history/raw/sectional/<YYYY>/<YYYY-MM-DD>_R<NN>.html.gz``. Forbids using
    ``ds_SD.jsonl`` or replay directories as the sole denominator and never opens any
    file outside dev bounds (2020-09-01..2024-07-31; holdout starts 2024-09).
    """
    base = {
        'domain': 'hkjc',
        'result_type': 'census_result',
        'status': 'blocked',
        'verified': False,
        'races': None,
        'ids': None,
        'participants': None,
        'allowed_dates': None,
        'missing_days': [],
        'sources': [],
        'exclusions': [],
        'duplicates': [],
        'conflicts': [],
        'missing_sources': [],
        'source_errors': [],
        'per_season': {},
        'per_day': {},
    }
    if not isinstance(sources, Mapping):
        return dict(
            base,
            reason='hkjc_sources_incomplete',
            detail='sources 必須提供獨立封存來源 dict（official_calendar、raw_results_dir、raw_sectionals_dir）',
            missing_sources=list(HKJC_REQUIRED_SOURCES),
        )
    # Reject ds_SD.jsonl / replay directories as sole denominator or source.
    if (
        sources.get('sole_denominator') in ('ds_SD.jsonl', 'replay', 'replay_all')
        or any(_hkjc_path_has_forbidden_replay(sources.get(k)) for k in ('official_calendar', 'raw_results_dir', 'raw_sectionals_dir', 'calendar_path', 'results_path'))
    ):
        return dict(
            base,
            reason='hkjc_forbidden_replay_denominator',
            detail='禁止用 ds_SD.jsonl 或 replay 資料夾做唯一分母；須用官方賽程＋raw/results＋raw/sectional 原件',
        )
    missing_sources = [k for k in HKJC_REQUIRED_SOURCES if not sources.get(k)]
    if missing_sources:
        return dict(
            base,
            reason='hkjc_sources_incomplete',
            detail=f'欠缺獨立 HKJC 官方原件：{missing_sources}',
            missing_sources=missing_sources,
        )

    # Validate dev_index before touching any files.
    idx_dates: list[str] | None = None
    if isinstance(dev_index, Mapping) and 'dates' in dev_index:
        raw_dates = dev_index.get('dates')
        if not isinstance(raw_dates, list) or not raw_dates:
            return dict(base, reason='dev_index_missing', detail='dev_index.dates 不可為空')
        bad_dates = [
            d for d in raw_dates
            if not isinstance(d, str) or not _ISO_DATE.fullmatch(d)
            or not (HKJC_DEV_START <= d <= HKJC_DEV_END)
            or hkjc_season(d) not in HKJC_DEV_SEASONS
        ]
        if bad_dates:
            return dict(
                base,
                reason='dev_dates_outside_hkjc_dev',
                detail=f'日期超出 HKJC dev 季範圍（{HKJC_DEV_START}–{HKJC_DEV_END}，唔含 8 月及 2024-09 起 holdout）：{bad_dates[:5]}',
            )
        if len(set(raw_dates)) != len(raw_dates):
            return dict(base, reason='dev_index_duplicate_dates', detail='dev_index.dates 有重複日期')
        idx_dates = sorted(raw_dates)
    elif isinstance(dev_index, Mapping) and 'seasons' in dev_index:
        raw_seasons = dev_index.get('seasons')
        if not isinstance(raw_seasons, list) or sorted(raw_seasons) != sorted(HKJC_DEV_SEASONS):
            return dict(
                base,
                reason='hkjc_seasons_incomplete',
                detail=f'dev_index.seasons 必須齊晒四季：{list(HKJC_DEV_SEASONS)}',
            )

    cal_map, cal_dates, cal_errors, cal_conflicts = _hkjc_normalize_calendar(sources['official_calendar'])
    source_errors = list(cal_errors)
    conflicts = list(cal_conflicts)
    duplicates: list[dict] = []
    source_digests: list[dict] = []
    if cal_map is None:
        reason = 'hkjc_forbidden_replay_denominator' if any(
            e.get('error') == 'hkjc_forbidden_replay_denominator' for e in source_errors
        ) else 'hkjc_source_unreadable'
        return dict(base, reason=reason, source_errors=source_errors, conflicts=conflicts)

    expected_dates = sorted(set(idx_dates) | set(cal_dates)) if idx_dates is not None else cal_dates
    if idx_dates is not None:
        for d in sorted(set(cal_dates) - set(idx_dates)):
            conflicts.append({'kind': 'extra_day_not_in_dev_index', 'date': d})

    results_dir = Path(sources['raw_results_dir'])
    sectionals_dir = Path(sources['raw_sectionals_dir'])
    dir_ok = {}
    for label, dpath in (('raw_results_dir', results_dir), ('raw_sectionals_dir', sectionals_dir)):
        if str(dpath).startswith(str(EXTERNAL_VOLUME) + '/') and not os.path.ismount(EXTERNAL_VOLUME):
            return dict(
                base,
                reason='external_volume_not_mounted',
                detail=f'外置碟未掛載：{dpath}',
                source_errors=[{'source': label, 'path': str(dpath), 'error': 'external_volume_not_mounted'}],
            )
        import dev_pack_verifier
        try:
            dfd = dev_pack_verifier._open_dir_nofollow(dpath)
            os.close(dfd)
            dir_ok[label] = True
        except FileNotFoundError:
            dir_ok[label] = False
            source_errors.append({'source': label, 'path': str(dpath), 'error': 'directory_missing'})
        except (OSError, ValueError) as exc:
            dir_ok[label] = False
            source_errors.append({'source': label, 'path': str(dpath), 'error': f'directory_invalid:{exc}'})

    # Scan ONLY filenames whose date is strictly inside dev bounds (never open holdout!).
    results_parsed: dict[tuple[str, str], dict] = {}
    sectionals_parsed: dict[tuple[str, str], dict] = {}
    expected_date_set = set(expected_dates)
    extra_unlisted_days: set[str] = set()
    raw_results_seen_days: set[str] = set()
    raw_sectionals_seen_days: set[str] = set()
    same_raw_dir = False
    if dir_ok.get('raw_results_dir') and dir_ok.get('raw_sectionals_dir'):
        try:
            same_raw_dir = results_dir.resolve() == sectionals_dir.resolve()
        except OSError:
            same_raw_dir = str(results_dir) == str(sectionals_dir)

    if dir_ok.get('raw_results_dir'):
        with os.scandir(results_dir) as it:
            entries = sorted((Path(e.path) for e in it), key=lambda p: p.name)
        for entry in entries:
            m = _HKJC_RESULT_FILE_RE.fullmatch(entry.name)
            if not m:
                continue
            day, race_str = m.group(1), str(int(m.group(2)))
            if not (HKJC_DEV_START <= day <= HKJC_DEV_END) or hkjc_season(day) not in HKJC_DEV_SEASONS:
                continue
            raw_results_seen_days.add(day)
            if day not in expected_date_set:
                extra_unlisted_days.add(day)
                conflicts.append({
                    'kind': 'missing_day_in_calendar',
                    'source': 'raw_results_dir',
                    'date': day,
                    'race': race_str,
                })
                if idx_dates is not None:
                    conflicts.append({
                        'kind': 'missing_day_in_dev_index',
                        'source': 'raw_results_dir',
                        'date': day,
                        'race': race_str,
                    })
                continue
            try:
                raw_gz, digest = _read_regular_bytes(entry)
                html = gzip.decompress(raw_gz).decode('utf-8', errors='replace')
            except (OSError, ValueError, EOFError) as exc:
                err_code = 'external_volume_not_mounted' if 'external_volume_not_mounted' in str(exc) else str(exc)
                source_errors.append({'source': 'raw_results_dir', 'date': day, 'race': race_str, 'path': str(entry), 'error': err_code})
                continue
            parsed = _hkjc_parse_result_html(html, day, int(race_str))
            if not parsed['ok']:
                source_errors.append({'source': 'raw_results_dir', 'date': day, 'race': race_str, 'path': str(entry), 'error': parsed['error']})
                continue
            source_digests.append({'kind': 'hkjc_raw_result', 'path': str(entry), 'sha256': digest})
            rkey = (day, race_str)
            if rkey in results_parsed:
                duplicates.append({'source': 'raw_results_dir', 'date': day, 'race': race_str})
                continue
            if parsed['dup_runners']:
                duplicates.append({'source': 'raw_results_dir', 'date': day, 'race': race_str, 'horses': parsed['dup_runners']})
            results_parsed[rkey] = parsed

    if dir_ok.get('raw_sectionals_dir'):
        cand_files: list[Path] = []
        with os.scandir(sectionals_dir) as it:
            top_entries = sorted(list(it), key=lambda e: e.name)
        for de in top_entries:
            if de.is_symlink():
                if re.fullmatch(r'\d{4}', de.name) and '2020' <= de.name <= '2024':
                    source_errors.append({'source': 'raw_sectionals_dir', 'path': de.path, 'error': 'symlink_dir_rejected'})
                continue
            if de.is_dir(follow_symlinks=False) and re.fullmatch(r'\d{4}', de.name) and '2020' <= de.name <= '2024':
                with os.scandir(de.path) as sub_it:
                    cand_files.extend(sorted((Path(se.path) for se in sub_it), key=lambda p: p.name))
            elif de.is_file(follow_symlinks=False):
                cand_files.append(Path(de.path))
        for entry in cand_files:
            m = _HKJC_SECT_FILE_RE.fullmatch(entry.name)
            if not m:
                continue
            day, race_str = m.group(1), str(int(m.group(2)))
            if not (HKJC_DEV_START <= day <= HKJC_DEV_END) or hkjc_season(day) not in HKJC_DEV_SEASONS:
                continue
            raw_sectionals_seen_days.add(day)
            if entry.parent != sectionals_dir and entry.parent.name != day[:4]:
                source_errors.append({
                    'source': 'raw_sectionals_dir',
                    'date': day,
                    'race': race_str,
                    'path': str(entry),
                    'error': 'sectional_year_dir_mismatch',
                    'dir_year': entry.parent.name,
                })
                continue
            if day not in expected_date_set:
                extra_unlisted_days.add(day)
                conflicts.append({
                    'kind': 'missing_day_in_calendar',
                    'source': 'raw_sectionals_dir',
                    'date': day,
                    'race': race_str,
                })
                if idx_dates is not None:
                    conflicts.append({
                        'kind': 'missing_day_in_dev_index',
                        'source': 'raw_sectionals_dir',
                        'date': day,
                        'race': race_str,
                    })
                continue
            try:
                raw_gz, digest = _read_regular_bytes(entry)
                html = gzip.decompress(raw_gz).decode('utf-8', errors='replace')
            except (OSError, ValueError, EOFError) as exc:
                err_code = 'external_volume_not_mounted' if 'external_volume_not_mounted' in str(exc) else str(exc)
                source_errors.append({'source': 'raw_sectionals_dir', 'date': day, 'race': race_str, 'path': str(entry), 'error': err_code})
                continue
            dir_year = entry.parent.name if entry.parent != sectionals_dir else None
            parsed = _hkjc_parse_sectional_html(html, int(race_str), expected_day=day, expected_dir_year=dir_year)
            if not parsed['ok']:
                source_errors.append({'source': 'raw_sectionals_dir', 'date': day, 'race': race_str, 'path': str(entry), 'error': parsed['error']})
                continue
            source_digests.append({'kind': 'hkjc_raw_sectional', 'path': str(entry), 'sha256': digest})
            rkey = (day, race_str)
            if rkey in sectionals_parsed:
                duplicates.append({'source': 'raw_sectionals_dir', 'date': day, 'race': race_str})
                continue
            if parsed['dup_runners']:
                duplicates.append({'source': 'raw_sectionals_dir', 'date': day, 'race': race_str, 'horses': parsed['dup_runners']})
            sectionals_parsed[rkey] = parsed

    # Cross-source reconciliation.
    all_keys = sorted(set(cal_map.keys()) | set(results_parsed.keys()) | set(sectionals_parsed.keys()))
    reconcile_dates = sorted(set(expected_dates) | extra_unlisted_days)
    missing_days: list[str] = []
    per_day: dict[str, dict] = {}
    per_season: dict[str, dict] = {
        s: {'expected_days': 0, 'present_days': 0, 'missing_days': [], 'races': 0}
        for s in HKJC_DEV_SEASONS
    }
    final_races: list[list[str]] = []
    final_participants: dict[str, list[str]] = {}

    for d in reconcile_dates:
        season = hkjc_season(d)
        if season in per_season:
            per_season[season]['expected_days'] += 1
        day_cal = {k for k in cal_map if k[0] == d}
        day_res = {k for k in results_parsed if k[0] == d}
        day_sec = {k for k in sectionals_parsed if k[0] == d}
        day_union = sorted(day_cal | day_res | day_sec)
        is_missing_day = not day_cal or not day_res or not day_sec
        if is_missing_day:
            missing_days.append(d)
            conflicts.append({'kind': 'missing_day', 'date': d})
            if season in per_season:
                per_season[season]['missing_days'].append(d)
        elif season in per_season:
            per_season[season]['present_days'] += 1
            per_season[season]['races'] += len(day_cal)
        for rkey in day_union:
            if rkey not in day_cal:
                conflicts.append({'kind': 'extra_race_in_source', 'source': 'raw_results_or_sectionals', 'race': [rkey[0], rkey[1]]})
            if rkey not in day_res:
                conflicts.append({'kind': 'missing_race_in_source', 'source': 'raw_results_dir', 'race': [rkey[0], rkey[1]]})
            if rkey not in day_sec:
                conflicts.append({'kind': 'missing_race_in_source', 'source': 'raw_sectionals_dir', 'race': [rkey[0], rkey[1]]})
            if rkey in day_cal and rkey in day_res:
                if cal_map[rkey] != results_parsed[rkey]['venue']:
                    conflicts.append({
                        'kind': 'venue_mismatch',
                        'race': [rkey[0], rkey[1]],
                        'calendar_venue': cal_map[rkey],
                        'result_venue': results_parsed[rkey]['venue'],
                    })
            if rkey in day_res and rkey in day_sec:
                if sectionals_parsed[rkey]['venue'] and sectionals_parsed[rkey]['venue'] != results_parsed[rkey]['venue']:
                    conflicts.append({
                        'kind': 'venue_mismatch',
                        'race': [rkey[0], rkey[1]],
                        'result_venue': results_parsed[rkey]['venue'],
                        'sectional_venue': sectionals_parsed[rkey]['venue'],
                    })
                if results_parsed[rkey]['runners'] != sectionals_parsed[rkey]['runners']:
                    conflicts.append({
                        'kind': 'participant_mismatch',
                        'race': [rkey[0], results_parsed[rkey]['venue'], rkey[1]],
                        'results_runners': sorted(results_parsed[rkey]['runners']),
                        'sectional_runners': sorted(sectionals_parsed[rkey]['runners']),
                    })
            if rkey in day_res:
                final_races.append([rkey[0], results_parsed[rkey]['venue'], rkey[1]])
                final_participants[f"{rkey[0]}|{results_parsed[rkey]['venue']}|{rkey[1]}"] = sorted(results_parsed[rkey]['runners'])
        per_day[d] = {
            'season': season,
            'missing_day': is_missing_day,
            'counts': {'official_calendar': len(day_cal), 'raw_results_dir': len(day_res), 'raw_sectionals_dir': len(day_sec)},
        }

    present_seasons = {hkjc_season(d) for d in reconcile_dates if d not in missing_days}
    missing_seasons = sorted(set(HKJC_DEV_SEASONS) - {s for s in present_seasons if s})

    unverifiable_reason = None
    if same_raw_dir:
        unverifiable_reason = 'raw_dirs_not_independent'
    elif dir_ok.get('raw_results_dir') and dir_ok.get('raw_sectionals_dir') and (
        not raw_results_seen_days or not raw_sectionals_seen_days
    ):
        unverifiable_reason = 'independent_raw_dates_missing'
    if unverifiable_reason is not None:
        conflicts.append({'kind': 'unverifiable', 'error': unverifiable_reason})

    blockers: list[str] = []
    if unverifiable_reason is not None:
        blockers.append('unverifiable')
    if any(e.get('error') == 'external_volume_not_mounted' for e in source_errors):
        blockers.append('external_volume_not_mounted')
    if source_errors:
        blockers.append('hkjc_source_unreadable')
    if duplicates:
        blockers.append('duplicate_race')
    if not all_keys:
        blockers.append('expected_census_empty')
    if missing_days:
        blockers.append('missing_day')
    if missing_seasons:
        blockers.append('hkjc_seasons_incomplete')
    if conflicts:
        blockers.append('source_conflict')

    verified = not blockers
    return {
        'domain': 'hkjc',
        'result_type': 'census_result',
        'status': 'verified' if verified else 'blocked',
        'verified': verified,
        'reason': None if verified else blockers[0],
        'blockers': blockers,
        'detail': None if verified else f'HKJC 獨立四季 census 阻塞：{blockers}',
        'races': sorted(final_races) if verified else None,
        'ids': None,
        'participants': final_participants if verified else None,
        'allowed_dates': sorted(d for d in reconcile_dates if d not in missing_days) if verified else None,
        'missing_days': missing_days,
        'missing_seasons': missing_seasons,
        'sources': source_digests,
        'missing_sources': [],
        'source_errors': source_errors,
        'duplicates': duplicates,
        'conflicts': conflicts,
        'exclusions': [],
        'per_season': per_season,
        'per_day': per_day,
    }


def build_expected_census(domain, dev_index, sources):
    """Independently build the expected dev census for ``domain`` (never reads pack).

    PR2c implements offline diagnostic census builders for AU and HKJC via
    ``DIAGNOSTIC_DOMAINS``. ``SUPPORTED_DOMAINS`` stays empty; NBA and tennis still
    return ``status='unsupported'`` and ``verified=False`` (fail-closed).
    """
    _reject_pack_input(dev_index, 'dev_index')
    _reject_pack_input(sources, 'sources')
    if domain not in ALL_DOMAINS:
        return {
            'domain': domain,
            'result_type': 'census_result',
            'status': 'blocked',
            'verified': False,
            'reason': 'unknown_domain',
            'detail': f'未知 domain：{domain!r}',
            'races': None,
            'ids': None,
            'participants': None,
            'sources': [],
            'exclusions': [],
        }
    if domain not in SUPPORTED_DOMAINS and domain not in DIAGNOSTIC_DOMAINS:
        return {
            'domain': domain,
            'result_type': 'census_result',
            'status': 'unsupported',
            'verified': False,
            'reason': f'{domain}_census_builder_unsupported',
            'detail': f'未實作 {domain} 獨立 census builder；未核實前一律阻塞',
            'races': None,
            'ids': None,
            'participants': None,
            'sources': [],
            'exclusions': [],
        }
    if domain == 'au':
        return _build_au_expected_census(dev_index, sources)
    if domain == 'hkjc':
        return _build_hkjc_expected_census(dev_index, sources)
    raise NotImplementedError(f'census builder declared supported without implementation: {domain}')


def _valid_token(value) -> str | None:
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip()
    return text if text else None


def normalize_racing_races(items) -> tuple[list[tuple[str, str, str]], list[tuple[str, str, str]], list]:
    """Normalize ``[[date, meeting, race], ...]`` into (unique_sorted, duplicates, bad_rows)."""
    seen: set[tuple[str, str, str]] = set()
    duplicates: list[tuple[str, str, str]] = []
    bad_rows: list = []
    if not isinstance(items, list):
        return [], [], [items]
    for row in items:
        if isinstance(row, (list, tuple)) and len(row) == 3:
            day, meeting, race = row[0], _valid_token(row[1]), _valid_token(row[2])
            if not isinstance(day, str) or not _ISO_DATE.fullmatch(day) or meeting is None or race is None:
                bad_rows.append(row)
                continue
            key = (day, meeting, race)
        elif isinstance(row, Mapping):
            day, meeting, race = row.get('date'), _valid_token(row.get('meeting')), _valid_token(row.get('race'))
            if not isinstance(day, str) or not _ISO_DATE.fullmatch(day) or meeting is None or race is None:
                bad_rows.append(row)
                continue
            key = (day, meeting, race)
        else:
            bad_rows.append(row)
            continue
        if key in seen:
            duplicates.append(key)
        else:
            seen.add(key)
    return sorted(seen), sorted(set(duplicates)), bad_rows


def _normalize_ids(items) -> tuple[list[str], list[str], list]:
    seen: set[str] = set()
    duplicates: list[str] = []
    bad_rows: list = []
    if not isinstance(items, list):
        return [], [], [items]
    for item in items:
        token = _valid_token(item) if isinstance(item, (str, int)) and not isinstance(item, bool) else None
        if token is None:
            bad_rows.append(item)
            continue
        if token in seen:
            duplicates.append(token)
        else:
            seen.add(token)
    return sorted(seen), sorted(set(duplicates)), bad_rows


def _normalize_participants(mapping) -> tuple[dict[tuple[str, str, str], set[str]], dict[tuple[str, str, str], list[str]], list]:
    """Normalize ``{(date, meeting, race): [participant_id, ...]}`` or ``{'date|meeting|race': [...]}``."""
    out: dict[tuple[str, str, str], set[str]] = {}
    dups: dict[tuple[str, str, str], list[str]] = {}
    bad: list = []
    if not isinstance(mapping, Mapping):
        return out, dups, [mapping]
    for raw_key, members in mapping.items():
        if isinstance(raw_key, tuple) and len(raw_key) == 3:
            key = (str(raw_key[0]), str(raw_key[1]), str(raw_key[2]))
        elif isinstance(raw_key, str) and len(raw_key.split('|')) == 3:
            parts = raw_key.split('|')
            key = (parts[0], parts[1], parts[2])
        else:
            bad.append(raw_key)
            continue
        if not isinstance(members, list):
            bad.append({str(raw_key): members})
            continue
        seen: set[str] = set()
        dup: list[str] = []
        for member in members:
            tok = _valid_token(member)
            if tok is None:
                bad.append({str(raw_key): member})
                continue
            if tok in seen:
                dup.append(tok)
            else:
                seen.add(tok)
        out[key] = seen
        if dup:
            dups[key] = sorted(set(dup))
    return out, dups, bad


def _compare_racing(domain: str, expected: Mapping, actual: Mapping, allowed_dates, check_participants: bool) -> dict:
    exp_ids, exp_dups, exp_bad = normalize_racing_races(expected.get('races'))
    act_ids, act_dups, act_bad = normalize_racing_races(actual.get('races') if 'races' in actual else actual.get('records'))
    exp_set, act_set = set(exp_ids), set(act_ids)
    exp_dates = {d for d, _, _ in exp_set}
    act_dates = {d for d, _, _ in act_set}
    missing_races = sorted(exp_set - act_set)
    extra_races = sorted(act_set - exp_set)
    missing_dates = sorted(exp_dates - act_dates)
    extra_dates = sorted(act_dates - exp_dates)
    diffs: dict = {
        'missing_dates': missing_dates,
        'extra_dates': extra_dates,
        'missing_races': [list(x) for x in missing_races],
        'extra_races': [list(x) for x in extra_races],
        'expected_duplicates': [list(x) for x in exp_dups],
        'actual_duplicates': [list(x) for x in act_dups],
        'expected_bad_rows': len(exp_bad),
        'actual_bad_rows': len(act_bad),
    }
    blockers: list[str] = []
    if not exp_ids:
        blockers.append('expected_census_empty')
    if exp_bad or exp_dups:
        blockers.append('expected_census_invalid')
    if act_bad:
        blockers.append('actual_census_invalid')
    if act_dups:
        blockers.append('duplicate_race')
    if allowed_dates is not None:
        allowed_set = set(allowed_dates)
        diffs['allowed_dates_mismatch'] = {
            'missing_in_allowed': sorted(exp_dates - allowed_set),
            'extra_in_allowed': sorted(allowed_set - exp_dates),
        }
        if exp_dates != allowed_set:
            blockers.append('census_dates_mismatch')
    if missing_dates:
        blockers.append('missing_dates')
    if extra_dates:
        blockers.append('extra_dates')
    if missing_races:
        blockers.append('missing_races')
    if extra_races:
        blockers.append('extra_races')
    if domain == 'hkjc':
        exp_seasons = {hkjc_season(d) for d in exp_dates}
        act_seasons = {hkjc_season(d) for d in act_dates}
        expected_seasons = set(HKJC_DEV_SEASONS)
        missing_seasons = sorted(expected_seasons - {s for s in act_seasons if s})
        off_season_dates = sorted(d for d in act_dates if hkjc_season(d) is None)
        diffs['missing_seasons'] = missing_seasons
        diffs['off_season_dates'] = off_season_dates
        if None in exp_seasons or exp_seasons != expected_seasons or missing_seasons or off_season_dates:
            blockers.append('hkjc_seasons_incomplete')
    if check_participants or expected.get('participants') is not None:
        exp_p, exp_p_dups, exp_p_bad = _normalize_participants(expected.get('participants'))
        act_p, act_p_dups, act_p_bad = _normalize_participants(actual.get('participants'))
        missing_p, extra_p = {}, {}
        for race_key in sorted(exp_set & act_set):
            ek = f'{race_key[0]}|{race_key[1]}|{race_key[2]}'
            e_members = exp_p.get(race_key, set())
            a_members = act_p.get(race_key, set())
            if e_members - a_members:
                missing_p[ek] = sorted(e_members - a_members)
            if a_members - e_members:
                extra_p[ek] = sorted(a_members - e_members)
        diffs['participants'] = {
            'missing': missing_p,
            'extra': extra_p,
            'expected_duplicates': {f'{k[0]}|{k[1]}|{k[2]}': v for k, v in exp_p_dups.items()},
            'actual_duplicates': {f'{k[0]}|{k[1]}|{k[2]}': v for k, v in act_p_dups.items()},
            'expected_bad': len(exp_p_bad),
            'actual_bad': len(act_p_bad),
        }
        if exp_p_bad or exp_p_dups:
            blockers.append('expected_participants_invalid')
        if act_p_bad or act_p_dups:
            blockers.append('actual_participants_invalid')
        if missing_p:
            blockers.append('missing_participants')
        if extra_p:
            blockers.append('extra_participants')
    verified = not blockers
    return {
        'domain': domain,
        'status': 'verified' if verified else 'blocked',
        'verified': verified,
        'reason': None if verified else blockers[0],
        'blockers': blockers,
        'diffs': diffs,
        'counts': {
            'expected_dates': len(exp_dates),
            'actual_dates': len(act_dates),
            'expected_races': len(exp_set),
            'actual_races': len(act_set),
        },
    }


def _compare_sports(domain: str, expected: Mapping, actual: Mapping) -> dict:
    exp_ids, exp_dups, exp_bad = _normalize_ids(expected.get('ids'))
    act_ids, act_dups, act_bad = _normalize_ids(actual.get('ids'))
    exp_set, act_set = set(exp_ids), set(act_ids)
    missing_ids = sorted(exp_set - act_set)
    extra_ids = sorted(act_set - exp_set)
    blockers: list[str] = []
    if not exp_ids:
        blockers.append('expected_census_empty')
    if exp_bad or exp_dups:
        blockers.append('expected_census_invalid')
    if act_bad:
        blockers.append('actual_census_invalid')
    if act_dups:
        blockers.append('duplicate_id')
    if missing_ids:
        blockers.append('missing_ids')
    if extra_ids:
        blockers.append('extra_ids')
    verified = not blockers
    return {
        'domain': domain,
        'status': 'verified' if verified else 'blocked',
        'verified': verified,
        'reason': None if verified else blockers[0],
        'blockers': blockers,
        'diffs': {
            'missing_ids': missing_ids,
            'extra_ids': extra_ids,
            'expected_duplicates': exp_dups,
            'actual_duplicates': act_dups,
            'expected_bad_rows': len(exp_bad),
            'actual_bad_rows': len(act_bad),
        },
        'counts': {'expected_ids': len(exp_set), 'actual_ids': len(act_set)},
    }


def compare_census(expected, actual, *, domain=None, allowed_dates=None, check_participants=False) -> dict:
    """Compare an independently built expected census against an actual census/pack."""
    resolved_domain = domain or (expected.get('domain') if isinstance(expected, Mapping) else None)
    base = {'domain': resolved_domain, 'verified': False, 'diffs': {}, 'counts': {}}
    if resolved_domain not in ALL_DOMAINS:
        return dict(base, status='blocked', reason='unknown_domain', blockers=['unknown_domain'])
    if not isinstance(expected, Mapping):
        return dict(base, status='blocked', reason='expected_census_invalid', blockers=['expected_census_invalid'])
    if expected.get('status') == 'unsupported':
        reason = expected.get('reason') or f'{resolved_domain}_census_builder_unsupported'
        return dict(base, status='unsupported', reason=reason, blockers=[reason])
    if expected.get('verified') is False or expected.get('status') not in (None, 'verified', 'ok'):
        reason = expected.get('reason') or 'expected_census_not_verified'
        return dict(base, status='blocked', reason=reason, blockers=[reason])
    if resolved_domain == 'hkjc' and expected.get('missing_days'):
        return dict(base, status='blocked', reason='missing_day', blockers=['missing_day'],
                    diffs={'missing_days': list(expected['missing_days'])})
    if expected.get('conflicts'):
        return dict(base, status='blocked', reason='source_conflict', blockers=['source_conflict'],
                    diffs={'conflicts': expected['conflicts']})
    if expected.get('domain') != resolved_domain:
        return dict(base, status='blocked', reason='census_domain_mismatch', blockers=['census_domain_mismatch'])
    if not isinstance(actual, Mapping):
        return dict(base, status='blocked', reason='actual_census_invalid', blockers=['actual_census_invalid'])
    if actual.get('domain') != resolved_domain:
        return dict(base, status='blocked', reason='pack_domain_mismatch', blockers=['pack_domain_mismatch'])
    if resolved_domain in RACING_DOMAINS:
        return _compare_racing(resolved_domain, expected, actual, allowed_dates, check_participants)
    return _compare_sports(resolved_domain, expected, actual)
