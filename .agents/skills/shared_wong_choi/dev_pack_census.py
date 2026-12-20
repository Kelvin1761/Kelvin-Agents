"""Independent dev-pack census interface and comparison (PR2a).

PR2a ships the shared interface, normalization rules, and blocking comparator only.
Domain-specific census builders (AU / HKJC / NBA / tennis) are NOT implemented yet:
``build_expected_census()`` always returns ``status='unsupported'`` so no domain can
claim verified completeness before its independent source builder lands in PR2b-e.
"""
from __future__ import annotations

from collections.abc import Mapping
import re

RACING_DOMAINS = ('au', 'hkjc')
SPORTS_DOMAINS = ('nba', 'tennis')
ALL_DOMAINS = RACING_DOMAINS + SPORTS_DOMAINS
HKJC_DEV_SEASONS = ('2020-21', '2021-22', '2022-23', '2023-24')
SUPPORTED_DOMAINS: tuple[str, ...] = ()

_ISO_DATE = re.compile(r'^\d{4}-\d{2}-\d{2}$')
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


def _reject_pack_input(value, label: str) -> None:
    if isinstance(value, Mapping):
        bad = sorted(_FORBIDDEN_SOURCE_KEYS & set(value.keys()))
        if bad:
            raise ValueError(f'{label} must not pass pack data to build_expected_census: {bad}')


def build_expected_census(domain, dev_index, sources):
    """Independently build the expected dev census for ``domain`` (never reads pack).

    In PR2a no domain-specific builder is implemented; every valid domain returns
    ``status='unsupported'`` and ``verified=False`` (fail-closed).
    """
    _reject_pack_input(dev_index, 'dev_index')
    _reject_pack_input(sources, 'sources')
    if domain not in ALL_DOMAINS:
        return {
            'domain': domain,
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
    if domain not in SUPPORTED_DOMAINS:
        return {
            'domain': domain,
            'status': 'unsupported',
            'verified': False,
            'reason': f'{domain}_census_builder_unsupported',
            'detail': f'PR2a 未實作 {domain} 獨立 census builder；未核實前一律阻塞',
            'races': None,
            'ids': None,
            'participants': None,
            'sources': [],
            'exclusions': [],
        }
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
