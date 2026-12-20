"""EXP-20261220-114. Historical measurement audit only. No target outcomes or scoring."""
from collections import Counter, defaultdict
from datetime import date
import gzip
import json

from ft_rerun_b2 import dev_roster, _norm, venue_key, valid_prerace_snapshot
from au_result_identity import normalize_venue_name
from leading_window import Observation
from mobile_official_clock import compare_seconds, differences, intervals
from prior_outcomes import collect
from rq_identity import TRACK, TODAY
from rq_split_quality import START, END, safe_seconds

CAPTURE = '4005f23453ae3af21a5c9205fe1f1da207abe5f9ff9f3ca013f20fac61ca331b'
SOURCES = '6cdb5eb21072f6e3780ec6c4eb41f04477a3d4ede8517c3e3e7f8902ef707fd4'


def _track(name):
    key = normalize_venue_name(name)
    # EXP-23 binds this RQ course to Cairns. No inferred sponsor stripping.
    return normalize_venue_name(TRACK) if key == "cairns" else key


def gather(index, counts, target, runners, roster, *, numbers=None):
    names = Counter(_norm(h["name"]) for h in runners)
    for horse in runners:
        name = _norm(horse["name"])
        if not name or name not in roster or names[name] != 1:
            counts["not_on_unique_roster"] += 1
            continue
        if numbers is not None and (type(horse.get('number')) is not int
                                    or numbers.get(horse["number"]) != name):
            counts["number_mismatch"] += 1
            continue
        counts["page_runners"] += 1
        dates = Counter(x['date'] for x in horse['runs'])
        for r in horse["runs"]:
            day = r["date"]
            if not START <= day < target or day > END or date.fromisoformat(day).isoformat() != day:
                counts['out_of_scope'] += 1
                continue
            key = day, name
            if dates[day] != 1:
                counts['duplicate_date'] += 1
                index[key].add(None)
                continue
            values = {k: r[k] for k in ("date", "distance", "pos", "track", "kmh", "split", "time")}
            index[key].add(json.dumps(values, sort_keys=True, allow_nan=False))
            counts["references"] += 1


def historical(dev, folder):
    roster = dev_roster(dev)
    days = sorted({k[0] for k in roster})
    index = defaultdict(set)
    counts = Counter(days=len(days), scheduled=len(roster))
    for day in days:
        pages_seen = set()
        for path in sorted((folder/day).glob("*.json.gz")):
            if path.is_symlink() or path.resolve().parent != folder.resolve()/day:
                raise ValueError("unexpected path")
            with gzip.open(path, 'rb') as stream:
                body = stream.read(4*1024**2+1)
            if len(body) > 4*1024**2:
                raise ValueError("oversized page")
            p = json.loads(body)
            key = (day, venue_key(p["venue"]), p["race"])
            if p["day"] != day or key in pages_seen:
                raise ValueError("ambiguous page")
            pages_seen.add(key)
            counts['pages'] += 1
            if key not in roster:
                counts['outside_roster'] += 1
                continue
            gather(index, counts, day, p['runners'], roster[key])
        counts['days_with_pages'] += int(bool(pages_seen))
    return index, counts


def current(targets, pages, now):
    index, counts = defaultdict(set), Counter()
    refs = defaultdict(list)
    for p in pages:
        refs[venue_key(p["venue"]), p["race"]].append(p)
    ids = set()
    for t in targets:
        k = venue_key(t['venue']), t['race']
        event_id = t['event_id']
        if (type(event_id) is not int or event_id <= 0 or event_id in ids
                or t['date'] != TODAY or not t['completed'] <= now < t['jump']):
            raise ValueError("invalid target window")
        ids.add(event_id)
        candidates = refs.pop(k, [])
        if len(candidates) != 1 or not valid_prerace_snapshot(
                candidates[0], event_id=event_id, race_day=TODAY, scored_at=now, jump_at=t['jump']):
            raise ValueError('missing or ambiguous pre-race page')
        p = candidates[0]
        numbers = {h['n']: _norm(h['name']) for h in t['rows']}
        if (len(t['rows']) != len(numbers) or len(set(numbers.values())) != len(numbers)
                or len(set(h['number'] for h in p['runners'])) != len(p['runners'])):
            raise ValueError("duplicate target")
        counts['pages'] += 1
        gather(index, counts, TODAY, p['runners'], set(numbers.values()), numbers=numbers)
    return index, counts


def official(root, wanted):
    matches = defaultdict(list)
    codes = defaultdict(set)
    events = Counter()

    def take(event, tree, capture):
        venue, day, number, d = event['key']
        for h in tree.findall('./Horses/HorseSummary'):
            name = _norm(h.get('Name', ''))
            code = h.get('HorseCode', '').strip()
            codes[name].add(code)
            events[day, code] += 1
            if (day, name) in wanted:
                matches[day, name].append((venue, number, int(d), code, h))

    cmp = collect(root/'latest.json', root, take, expect_capture_sha256=CAPTURE)
    if cmp["source_selection_sha256"] != SOURCES or cmp["counts"]["accepted_events"] != 883:
        raise ValueError('different source scope')
    return matches, codes, events


def report(index, verified, *, observe=None):
    matched, codes, events = verified
    obs = Observation()
    counts = Counter(keys=len(index))
    spans = Counter()
    differences_by_label = defaultdict(list)
    for (day, name), candidates in sorted(index.items()):
        if len(candidates) != 1 or None in candidates:
            counts['conflicting_mobile'] += 1
            continue
        row = json.loads(next(iter(candidates)))
        rows = matched.get((day, name), ())
        if not rows:
            counts['absent'] += 1
            continue
        if len(rows) != 1 or len(codes[name]) != 1:
            counts['ambiguous_name'] += 1
            continue
        venue, number, d, code, horse = rows[0]
        if not code or events[day, code] != 1:
            counts['ambiguous_code'] += 1
            continue
        if not venue or not row["track"] or _track(row["track"]) != venue:
            counts['course'] += 1
            continue
        if (row['distance'] != d or not str(row['pos']).isdigit() or int(row['pos']) <= 0
                or str(row['pos']) != horse.get("FinalRank") or horse.get('IsFinishTimeOfficial') != 'true'):
            counts['distance_rank_or_clock'] += 1
            continue
        try:
            parts = intervals(horse)
            finish = safe_seconds(horse.find('FinishTime').attrib['Time'])
            errors = compare_seconds(row, parts, finish)
        except (ValueError, KeyError, AttributeError, TypeError, OverflowError):
            counts['invalid_splits'] += 1
            continue
        for label, values in errors.items():
            differences_by_label[label].extend(values)
        record = dict(day=day, race=number, code=code, distance=d,
                      archive_sha=(SOURCES, venue))
        obs.add(record, row, parts)
        if observe is not None:
            observe(day, venue, number, code, row, parts)
        counts["paired"] += 1
        spans[venue] += 1
    if sum(counts.values()) != 2*len(index):
        raise ValueError('denominator')
    return {"counts": dict(counts), "courses": len(spans), "windows": obs.report(),
            "errors": {k: differences(v) for k, v in differences_by_label.items()}}, obs


def combine(*sets):
    out = defaultdict(set)
    for block in sets:
        for key, values in block.items():
            out[key].update(values)
    return out
