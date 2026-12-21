"""Independent dev-pack census interface, AU offline builder, and comparison (PR2a/PR2b).

PR2b implements the offline, diagnostic-only AU expected-census builder using archived
Racing Australia state calendars, Acceptances, official results, historical results
CSV, and sealed prediction records (never reading ``pack`` and never fetching the
network). ``SUPPORTED_DOMAINS`` remains empty so attestation/verify_pack stay blocked;
``DIAGNOSTIC_DOMAINS = frozenset({'au'})`` enables diagnostic census reports only.
HKJC, NBA, and tennis remain ``status='unsupported'`` pending PR2c-e.

PR2c TODO (deferred while attestation issuance is closed):
- Line 84 ``_read_regular_bytes()`` uses single-shot ``os.open(..., O_NOFOLLOW)`` rather
  than step-by-step ``dir_fd`` + ``O_NOFOLLOW`` traversal; harden against parent-dir
  TOCTOU before enabling formal attestation/signing in PR2c.
"""
from __future__ import annotations

from collections.abc import Mapping
import csv
from datetime import date
import hashlib
import json
import os
from pathlib import Path
import re
import stat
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
AU_DEV_START = '2026-08-05'
AU_DEV_END = dev_inventory.AU_REPLAY_END.isoformat()
EXTERNAL_VOLUME = Path('/Volumes/Kelvin Hardisk 1')
# Formal attestation/verify_pack support stays EMPTY in PR2b (diagnostic-only).
SUPPORTED_DOMAINS: tuple[str, ...] = ()
DIAGNOSTIC_DOMAINS: frozenset[str] = frozenset({'au'})

AU_REQUIRED_SOURCES = (
    'ra_calendars',
    'ra_acceptances',
    'ra_results',
    'historical_results_csv',
    'sealed_predictions',
)

_ISO_DATE = re.compile(r'^\d{4}-\d{2}-\d{2}$')
_ISO_DATE_IN_NAME = re.compile(r'(?<!\d)(\d{4}-\d{2}-\d{2})(?!\d)')
_FORBIDDEN_SOURCE_KEYS = frozenset({'pack', 'pack_path', 'pack_records', 'records'})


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


def _find_pack_keys(value, *, _depth: int = 0) -> list[str]:
    if _depth > 8:
        return []
    found: list[str] = []
    if isinstance(value, Mapping):
        bad = sorted(_FORBIDDEN_SOURCE_KEYS & set(value.keys()))
        found.extend(bad)
        for v in value.values():
            if isinstance(v, (Mapping, list)):
                found.extend(_find_pack_keys(v, _depth=_depth + 1))
    elif isinstance(value, list):
        for item in value:
            if isinstance(item, (Mapping, list)):
                found.extend(_find_pack_keys(item, _depth=_depth + 1))
    return sorted(set(found))


def _extract_single_iso_date(name: str) -> str | None:
    matches = _ISO_DATE_IN_NAME.findall(name)
    if len(matches) == 1:
        return matches[0]
    return None


def _reject_pack_input(value, label: str, *, _depth: int = 0) -> None:
    if _depth > 4:
        return
    if isinstance(value, Mapping):
        bad = sorted(_FORBIDDEN_SOURCE_KEYS & set(value.keys()))
        if bad:
            raise ValueError(f'{label} must not pass pack data to build_expected_census: {bad}')
        for k, v in value.items():
            if isinstance(v, (Mapping, list)):
                _reject_pack_input(v, f'{label}.{k}', _depth=_depth + 1)
    elif isinstance(value, list):
        for idx, item in enumerate(value):
            if isinstance(item, (Mapping, list)):
                _reject_pack_input(item, f'{label}[{idx}]', _depth=_depth + 1)


def _open_regular_fd(raw_path: str | Path) -> int:
    p = Path(raw_path)
    if str(p).startswith(str(EXTERNAL_VOLUME) + '/') and not os.path.ismount(EXTERNAL_VOLUME):
        raise OSError('external_volume_not_mounted')
    fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise ValueError(f'not a regular file: {p}')
        return fd
    except Exception:
        os.close(fd)
        raise


def _read_regular_bytes(raw_path: str | Path) -> tuple[bytes, str]:
    fd = _open_regular_fd(raw_path)
    with os.fdopen(fd, 'rb') as fh:
        data = fh.read()
    return data, hashlib.sha256(data).hexdigest()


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
                    try:
                        obs_utc, _ = dev_pack_pit.parse_timestamp_utc(observed)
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
                    if obs_utc.date().isoformat() > d:
                        cal_witness_ok = False
                        ra_calendar_provenance = 'blocked'
                        conflicts.append({
                            'kind': 'ra_calendar_observed_after_day',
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
                with os.fdopen(fd, 'rb') as fh:
                    raw_header = fh.readline()
                    header_fields = next(csv.reader([raw_header.decode('utf-8')]), [])
                    required_cols = {'Date', 'Track', 'Race', 'Horse'}
                    if not header_fields or not required_cols.issubset(set(header_fields)):
                        raise ValueError(f'missing required CSV columns: {sorted(required_cols - set(header_fields or ()))}')
                    idx_date = header_fields.index('Date')
                    idx_track = header_fields.index('Track')
                    idx_race = header_fields.index('Race')
                    idx_horse = header_fields.index('Horse')
                    digest.update(raw_header)
                    for row_idx, raw_line in enumerate(fh, start=2):
                        if not raw_line.strip():
                            continue
                        if idx_date == 0:
                            raw_date = raw_line.split(b',', 1)[0].strip().strip(b'"')
                            d = raw_date.decode('ascii', errors='replace')
                            if not d or not _ISO_DATE.fullmatch(d):
                                source_errors.append({'source': 'historical_results_csv', 'row': row_idx, 'error': f'bad date {d!r}'})
                                continue
                            if not (AU_DEV_START <= d <= AU_DEV_END):
                                skipped_outside_dev += 1
                                continue
                            if d not in cal_venues_by_day:
                                skipped_unrequested += 1
                                continue
                            row = next(csv.reader([raw_line.decode('utf-8')]), [])
                        else:
                            row = next(csv.reader([raw_line.decode('utf-8')]), [])
                            d = str(row[idx_date] if idx_date < len(row) else '').strip()
                            if not d or not _ISO_DATE.fullmatch(d):
                                source_errors.append({'source': 'historical_results_csv', 'row': row_idx, 'error': f'bad date {d!r}'})
                                continue
                            if not (AU_DEV_START <= d <= AU_DEV_END):
                                skipped_outside_dev += 1
                                continue
                            if d not in cal_venues_by_day:
                                skipped_unrequested += 1
                                continue
                        digest.update(raw_line)
                        venue = str(row[idx_track] if idx_track < len(row) else '').strip()
                        race_no = str(row[idx_race] if idx_race < len(row) else '').strip()
                        horse = normalise_name(row[idx_horse] if idx_horse < len(row) else '')
                        if not venue or not race_no or not horse:
                            source_errors.append({'source': 'historical_results_csv', 'row': row_idx, 'error': 'empty track/race/horse'})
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
            except (OSError, ValueError, UnicodeDecodeError) as exc:
                err_code = 'external_volume_not_mounted' if 'external_volume_not_mounted' in str(exc) else str(exc)
                source_errors.append({'source': 'historical_results_csv', 'path': str(csv_path), 'error': err_code})

    # 5. Sealed prediction records (independent of pack): check date BEFORE reading, reject pack JSON.
    pred_races: dict[tuple[str, str, str], set[str]] = {}
    raw_preds = sources['sealed_predictions']
    if not isinstance(raw_preds, list):
        source_errors.append({'source': 'sealed_predictions', 'error': 'must be a list'})
    else:
        for item in raw_preds:
            if not isinstance(item, Mapping):
                source_errors.append({'source': 'sealed_predictions', 'error': f'invalid entry: {item!r}'})
                continue
            entries: list[dict] = []
            if item.get('path'):
                declared_date = (
                    str(item.get('date')).strip()
                    if item.get('date') not in (None, '')
                    else _extract_single_iso_date(Path(item['path']).name)
                )
                if not declared_date:
                    source_errors.append({'source': 'sealed_predictions', 'path': str(item['path']), 'error': 'date_required_before_read'})
                    continue
                if not _ISO_DATE.fullmatch(declared_date):
                    source_errors.append({'source': 'sealed_predictions', 'path': str(item['path']), 'error': f'bad date {declared_date!r}'})
                    continue
                if not (AU_DEV_START <= declared_date <= AU_DEV_END):
                    conflicts.append({'kind': 'date_outside_au_dev', 'source': 'sealed_predictions', 'date': declared_date, 'venue': item.get('venue')})
                    continue
                if declared_date not in cal_venues_by_day:
                    conflicts.append({'kind': 'extra_date_in_source', 'source': 'sealed_predictions', 'date': declared_date, 'venue': item.get('venue')})
                    continue
                try:
                    raw_p, p_sha = _read_regular_bytes(item['path'])
                    parsed_p = json.loads(raw_p.decode('utf-8'))
                except (OSError, ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
                    err_code = 'external_volume_not_mounted' if 'external_volume_not_mounted' in str(exc) else str(exc)
                    source_errors.append({'source': 'sealed_predictions', 'path': str(item['path']), 'error': err_code})
                    continue
                bad_pack_keys = _find_pack_keys(parsed_p)
                if bad_pack_keys:
                    circular_pack_rejected = True
                    source_errors.append({
                        'source': 'sealed_predictions',
                        'path': str(item['path']),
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
                source_digests.append({'kind': 'sealed_predictions', 'path': str(item['path']), 'sha256': p_sha})
                if isinstance(parsed_p, Mapping) and isinstance(parsed_p.get('races'), list):
                    for rr in parsed_p['races']:
                        if isinstance(rr, Mapping):
                            entries.append({
                                'date': rr.get('date') or parsed_p.get('date') or declared_date,
                                'venue': rr.get('venue') or parsed_p.get('venue') or item.get('venue'),
                                'race': rr.get('race'),
                                'horses': rr.get('horses') or [],
                            })
                else:
                    source_errors.append({'source': 'sealed_predictions', 'path': str(item['path']), 'error': 'invalid prediction JSON'})
                    continue
            else:
                bad_item_keys = _find_pack_keys(item)
                if bad_item_keys:
                    circular_pack_rejected = True
                    source_errors.append({'source': 'sealed_predictions', 'error': 'circular_pack_input_rejected', 'forbidden_keys': bad_item_keys})
                    continue
                entries.append(dict(item))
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


def build_expected_census(domain, dev_index, sources):
    """Independently build the expected dev census for ``domain`` (never reads pack).

    PR2b implements the offline AU diagnostic census builder via ``DIAGNOSTIC_DOMAINS``.
    ``SUPPORTED_DOMAINS`` stays empty; HKJC, NBA, and tennis still return
    ``status='unsupported'`` and ``verified=False`` (fail-closed).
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
