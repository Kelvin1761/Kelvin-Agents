"""Descriptive sealed-report input coverage; never evaluates outcomes or models."""
from collections import Counter
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import re
import sys

REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO / '.agents' / 'skills' / 'shared_wong_choi'))
import research_nba_schedule as policy

# Registered literal text witnesses, not proof that a usable value exists.
WITNESSES = {'injury_heading': re.compile(r'^#{1,6}[^\n]*傷病報告', re.M),
             'back_to_back_mention': re.compile(r'背靠背|\bB2B\b', re.I)}


def audit(root, as_of):
    if not isinstance(as_of, datetime) or as_of.tzinfo is None or as_of.utcoffset() is None:
        raise ValueError('as_of must be timezone-aware')
    cutoff = datetime.combine(policy.dev_inventory.CUTOFF, datetime.min.time(), policy.nba_schedule.SYDNEY)
    if as_of > min(cutoff, datetime.now(timezone.utc)):
        raise ValueError('as_of outside dev window')
    if not Path(root).is_dir() or Path(root).is_symlink():
        raise ValueError('invalid source directory')
    counts = Counter()
    manifests = []
    modules = (policy, policy.dev_inventory, policy.evidence, policy.nba_schedule)
    codepaths = [Path(__file__)] + [Path(m.__file__) for m in modules]
    def code():
        return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in codepaths}
    before = code()
    report_hashes = []
    for window in policy.WINDOWS:
        # Require both possible US dates to be permissible before touching the
        # Sydney day's snapshot directory. Deliberately conservative at edges.
        allowed_us = set(policy._dates(window))
        day = window[0]
        while day <= window[1]:
            if (not policy._dev(day) or day not in allowed_us or
                    day - timedelta(days=1) not in allowed_us or
                    day > as_of.astimezone(policy.nba_schedule.SYDNEY).date()):
                counts['excluded_or_after_as_of_days'] += 1
                day += timedelta(days=1)
                continue
            counts['eligible_days'] += 1
            sealed = list(policy._snapshots(Path(root), day, counts, manifests))
            counts['days_with_no_seal'] += int(not sealed)
            counts['candidate_reports'] += len(sealed)
            for tag, (at, folder) in sealed:
                if at > as_of:
                    counts['after_as_of_seals'] += 1
                    continue
                name = f'Game_{tag}_Full_Analysis.md'
                try:
                    if (folder / name).is_symlink() or (folder / (name + '.market_legs.json')).is_symlink():
                        raise ValueError('linked file')
                    if any((folder / f).stat().st_size > 4_000_000 for f in (name, name + '.market_legs.json')):
                        raise ValueError('oversize')
                    report = policy.evidence.snapshot_file(folder, name, at.isoformat())
                    side = policy.evidence.snapshot_file(folder, name + '.market_legs.json', at.isoformat())
                    if not report or not side:
                        raise ValueError('unsealed file')
                    manifest_path = folder / 'manifest.json'
                    if manifest_path.is_symlink() or manifest_path.stat().st_size > 4_000_000:
                        raise ValueError('invalid manifest')
                    manifest_raw = manifest_path.read_bytes()
                    manifest = json.loads(manifest_raw)
                    raw = report.read_bytes()
                    side_raw = side.read_bytes()
                    if (report.read_bytes() != raw or side.read_bytes() != side_raw
                            or manifest_path.read_bytes() != manifest_raw):
                        raise ValueError('changing files')
                    if (manifest.get('snapshot_role') != 'production' or manifest.get('domain') != 'nba'
                            or manifest.get('target_date') != day.isoformat()
                            or policy.evidence._time(manifest.get('created_at')) != at
                            or tag not in manifest.get('game_tags', [])):
                        raise ValueError('changed manifest identity')
                    for filename, contents in ((name, raw), (name + '.market_legs.json', side_raw)):
                        entries = [x for x in manifest.get('files', []) if isinstance(x, dict) and x.get('name') == filename]
                        if (len(entries) != 1 or entries[0].get('bytes') != len(contents)
                                or entries[0].get('sha256') != hashlib.sha256(contents).hexdigest()):
                            raise ValueError('changed seal bytes')
                    info = json.loads(side_raw)
                    tip = policy.evidence._time(info.get('game_date'))
                    book_tip = policy.evidence._time(info.get('event_start_time'))
                    if (not tip or not book_tip or at >= tip or at >= book_tip or tip >= as_of or book_tip >= as_of
                            or tip.astimezone(policy.nba_schedule.SYDNEY).date() != day
                            or tip.astimezone(policy.US).date() not in allowed_us
                            or book_tip.astimezone(policy.nba_schedule.SYDNEY).date() != day
                            or book_tip.astimezone(policy.US).date() not in allowed_us
                            or policy.nba_schedule.canonical_game_tag(f"{info.get('away')}_{info.get('home')}") != tag
                            or info.get('report_sha256') != hashlib.sha256(raw).hexdigest()):
                        raise ValueError('unverified identity, time or hash')
                    text = raw.decode('utf-8')
                    report_hashes.append(hashlib.sha256(raw).hexdigest() + hashlib.sha256(side_raw).hexdigest())
                    counts['verified_reports'] += 1
                    for label, pattern in WITNESSES.items():
                        counts[label] += bool(pattern.search(text))
                except (OSError, ValueError, TypeError, AttributeError, KeyError):
                    counts['invalid_or_unsealed_reports'] += 1
            day += timedelta(days=1)
    if code() != before or counts['candidate_reports'] != sum(
            counts[k] for k in ('after_as_of_seals', 'verified_reports', 'invalid_or_unsealed_reports')):
        raise ValueError('source code or count mismatch')
    return {'code_sha256': before, 'pit_verified': False, 'promotion_allowed': False,
            'manifests_sha256': hashlib.sha256(json.dumps(sorted(manifests)).encode()).hexdigest(),
            'mode': 'descriptive_only', 'incomplete': True, 'authorized_for_screening': False,
            'as_of': as_of.isoformat(), 'counts': dict(counts),
            'report_hashes_sha256': hashlib.sha256(''.join(sorted(report_hashes)).encode()).hexdigest(),
            'witness_note': 'Literal text presence only; neither feature value nor pregame source accuracy is established.'}


def schedule_coverage(cache, root, as_of):
    """Compare local cached schedule with production seal presence; no result fields used."""
    if not isinstance(as_of, datetime) or as_of.tzinfo is None or as_of.utcoffset() is None:
        raise ValueError('as_of must be timezone-aware')
    cutoff = datetime.combine(policy.dev_inventory.CUTOFF, datetime.min.time(), policy.nba_schedule.SYDNEY)
    if as_of > min(cutoff, datetime.now(timezone.utc)):
        raise ValueError('as_of outside dev window')
    cache, root = Path(cache), Path(root)
    if any(not p.is_dir() or p.is_symlink() for p in (cache, root)):
        raise ValueError('invalid source directory')
    counts, hashes, seasons = Counter(), [], {}

    def read(relative):
        path = cache
        for part in relative.parts:
            path = path / part
            if path.is_symlink():
                raise ValueError('linked cache path')
        if path.stat().st_size > 4_000_000:
            raise ValueError('oversize cache')
        raw = path.read_bytes()
        if len(raw) > 4_000_000 or path.read_bytes() != raw:
            raise ValueError('changing cache')
        obj = json.loads(raw)
        hashes.append(hashlib.sha256(raw).hexdigest())
        return obj

    for window in policy.WINDOWS:
        season = seasons[window[0].isoformat()] = Counter()
        allowed = set(policy._dates(window))
        days = []
        day = window[0]
        while day <= window[1]:
            if (policy._dev(day) and day in allowed and day - timedelta(days=1) in allowed
                    and datetime.combine(day + timedelta(days=1), datetime.min.time(), policy.nba_schedule.SYDNEY) <= as_of):
                days.append(day)
            day += timedelta(days=1)
        # Freeze this set before the first index open. Each index has been
        # cleared for both US and overlapping Sydney dates by _dates.
        needed = {d for day in days for d in (day - timedelta(days=1), day)}
        indexes, occurrences = {}, Counter()
        for us_day in sorted(needed):
            try:
                rows = read(Path('espn_box/scoreboard') / (us_day.isoformat() + '.json'))
                if not isinstance(rows, list) or any(not isinstance(r, dict) or
                        not isinstance(r.get('id'), str) or not re.fullmatch(r'[0-9]{1,15}', r['id'])
                        for r in rows):
                    raise ValueError('invalid index')
                indexes[us_day] = [r['id'] for r in rows]
                occurrences.update(indexes[us_day])
            except (OSError, ValueError, TypeError):
                indexes[us_day] = None
        verified = {}
        for us_day, ids in sorted(indexes.items()):
            if ids is None:
                continue
            for identity in ids:
                if occurrences[identity] != 1:
                    verified[us_day, identity] = None
                    continue
                try:
                    url = policy.SUMMARY + identity
                    entry = read(Path('espn_http/responses') / (hashlib.sha256(url.encode()).hexdigest() + '.json'))
                    header = entry['payload']['header']
                    comp, = header['competitions']
                    if (entry['url'] != url or header['id'] != identity or comp['id'] != identity
                            or header['league']['abbreviation'] != 'NBA'):
                        raise ValueError('identity mismatch')
                    tip = policy.nba_schedule.event_sydney_start(comp)
                    if not tip or tip.astimezone(policy.US).date() != us_day or not policy._dev(tip.date()):
                        raise ValueError('invalid date')
                    tag, = policy.nba_schedule.tags_for_sydney_date({'events': [{'date': comp['date'],
                                                'competitions': [comp]}]}, tip.date().isoformat())
                    if not policy.TAG.fullmatch(tag) or len(set(tag.split('_'))) != 2:
                        raise ValueError('invalid teams')
                    verified[us_day, identity] = tip.date()
                except (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError):
                    verified[us_day, identity] = None
        for day in days:
            required = (day - timedelta(days=1), day)
            known = any(verified.get((idx, identity)) == day
                        for idx in required for identity in (indexes[idx] or []))
            complete = all(indexes[idx] is not None and all(verified.get((idx, i)) is not None
                           for i in indexes[idx]) for idx in required)
            category = 'known_scheduled' if known else 'no_games_in_complete_cache' if complete else 'schedule_unknown'
            local = Counter()
            seals = list(policy._snapshots(root, day, local, []))
            # Invalid manifests mean absence is uncertain, not a confirmed lack.
            seal_state = ('has_seal' if any(at <= as_of for _, (at, _) in seals)
                          else 'seal_unknown' if local['invalid_manifest'] or local['ambiguous_first_seal']
                          else 'no_seal')
            counts[category + '_' + seal_state] += 1
            season[category + '_' + seal_state] += 1
            counts['eligible_days'] += 1
    return {'mode': 'descriptive_only', 'incomplete': True, 'authorized_for_screening': False,
            'as_of': as_of.isoformat(), 'counts': dict(counts),
            'by_window': {k: dict(v) for k, v in seasons.items()},
            'cache_hashes_sha256': hashlib.sha256(json.dumps(sorted(hashes)).encode()).hexdigest(),
            'note': 'Empty complete cache means no indexed games, not independently verified rest; cache completeness and capture times are unverified.'}
