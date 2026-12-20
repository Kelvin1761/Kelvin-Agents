"""EXP-20261220-01. Local schedule and snapshot coverage, never a dev verdict.

No requests, cache writes, activation or athlete-level output. The two caches
share ESPN as their source: agreement is not independent proof of completeness.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, timedelta
import hashlib
import json
from pathlib import Path
import re
import sys
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
for folder in (HERE, HERE.parent / "nba", HERE.parents[2]):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

import blindspot_probe as evidence
import dev_inventory
import learning_split
import nba_schedule
from wongchoi_paths import prediction_snapshot_dir

US = ZoneInfo("America/New_York")
ONE_DAY = timedelta(days=1)
WINDOWS = ((date(2025, 10, 2), date(2025, 12, 31)), (date(2026, 10, 16), date(2026, 11, 30)))
TAG = re.compile(r"[A-Z0-9]{2,4}_[A-Z0-9]{2,4}")
SUMMARY = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/summary?event="


def _hash(raw):
    return hashlib.sha256(raw).hexdigest()


def _dev(day):
    return (day < dev_inventory.CUTOFF and day.isoformat() not in dev_inventory.NBA_HOLDOUT_DAYS
            and any(start <= day <= end for start, end in WINDOWS))


def _dates(window):
    # A US calendar date can overlap two Sydney dates. Never open a scoreboard
    # straddling an excluded date. The first index starts one day earlier.
    start, end = window
    if window not in WINDOWS and window != (date(2026, 11, 12), date(2026, 11, 30)):
        raise ValueError("unregistered date window")
    day = start - ONE_DAY
    while day < end:
        if day.isoformat() not in dev_inventory.NBA_HOLDOUT_DAYS and _dev(day + ONE_DAY):
            yield day
        day += ONE_DAY


def _json(path, hashes, limit=4_000_000):
    if path.is_symlink():
        raise ValueError("symlink")
    with path.open("rb") as f:
        raw = f.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("oversize")
    hashes.append(_hash(raw))
    return json.loads(raw)


def _event(cache, day, identity, kind, hashes):
    url = SUMMARY + identity
    entry = _json(cache / "espn_http" / "responses" / (_hash(url.encode()) + ".json"), hashes)
    header = entry["payload"]["header"]
    comp, = header["competitions"]
    if (entry["url"] != url or header["id"] != identity or comp["id"] != identity
            or header["league"]["abbreviation"] != "NBA" or header["season"]["type"] != kind
            or comp["status"]["type"]["completed"] is not True):
        raise ValueError("conflicting ESPN event")
    start = nba_schedule.event_sydney_start(comp)
    if not start or start.astimezone(US).date() != day or not _dev(start.date()):
        raise ValueError("inconsistent start")
    teams = comp["competitors"]
    if len(teams) != 2 or {c["homeAway"] for c in teams} != {"home", "away"}:
        raise ValueError("ambiguous teams")
    event = {"date": comp["date"], "competitions": [comp]}
    tags = nba_schedule.tags_for_sydney_date({"events": [event]}, start.date().isoformat())
    tag, = tags
    if not TAG.fullmatch(tag) or len(set(tag.split("_"))) != 2:
        raise ValueError("invalid game tag")
    return (start.date(), tag), start


def _inventory(cache, window, counts, hashes):
    indexed = defaultdict(list)
    for day in _dates(window):
        try:
            data = _json(cache / "espn_box" / "scoreboard" / (day.isoformat() + ".json"), hashes)
            if not isinstance(data, list):
                raise ValueError("not a list")
        except (OSError, ValueError):
            counts["missing_or_invalid_scoreboard"] += 1
            continue
        counts["us_indexes"] += 1
        for row in data:
            if (not isinstance(row, dict) or not isinstance(row.get("id"), str)
                    or not re.fullmatch(r"[0-9]{1,15}", row["id"])
                    or type(row.get("season_type")) is not int or type(row.get("final")) is not bool):
                counts["invalid_index_row"] += 1
                continue
            indexed[row["id"]].append((day, row["season_type"], row["final"]))
    groups = defaultdict(list)
    for identity, records in sorted(indexed.items()):
        if len(records) != 1:
            counts["conflicting_id"] += 1
            continue
        day, kind, final = records[0]
        if not final:
            counts["not_final"] += 1
            continue
        counts["regular_indexed" if kind == 2 else "other_indexed"] += 1
        try:
            key, tip = _event(cache, day, identity, kind, hashes)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError):
            counts["unverified_summary"] += 1
            continue
        groups[key].append((identity, kind, tip))
    counts["ambiguous_fixtures"] = sum(len(v) for v in groups.values() if len(v) != 1)
    return {k: v[0] for k, v in groups.items() if len(v) == 1}


def _snapshots(analysis_root, day, counts, hashes):
    if not _dev(day):
        raise ValueError("non-dev snapshot day")
    base = prediction_snapshot_dir(analysis_root / (day.isoformat() + " NBA Analysis"))
    candidates = defaultdict(list)
    for path in sorted(base.glob("*/manifest.json")):
        try:
            if path.parent.is_symlink():
                raise ValueError("linked folder")
            obj = _json(path, hashes)
            if obj.get("snapshot_role") != "production":
                continue
            at = evidence._time(obj["created_at"])
            if not at or obj["target_date"] != day.isoformat() or obj["domain"] != "nba":
                raise ValueError("wrong day or zone")
            local = at.astimezone(nba_schedule.SYDNEY)
            if local.hour != 21 or local.date() != day - ONE_DAY:
                counts["other_time_manifests"] += 1
                continue
            tags = obj["game_tags"]
            if (not isinstance(tags, list) or len(set(tags)) != len(tags)
                    or not all(TAG.fullmatch(t) for t in tags)):
                raise ValueError("invalid tags")
            for tag in tags:
                candidates[tag].append((at, path.parent))
        except (AttributeError, KeyError, OSError, TypeError, ValueError):
            counts["invalid_manifest"] += 1
    for tag, rows in candidates.items():
        rows.sort()
        if len(rows) > 1 and rows[0][0] == rows[1][0]:
            counts["ambiguous_first_seal"] += 1
            continue
        yield tag, rows[0]


def _inspect(seal, tag, tip, hashes):
    at, folder = seal
    if at >= tip:
        return "late_seal"
    name = f"Game_{tag}_Full_Analysis.md"
    try:
        files = []
        for filename in (name, name + ".market_legs.json"):
            if (folder / filename).is_symlink():
                return "invalid_files"
            p = evidence.snapshot_file(folder, filename, at.isoformat())
            if not p:
                return "invalid_files"
            files.append(p)
        report, side = files
        data = _json(side, hashes)
        report_hash = _hash(report.read_bytes())
        hashes.append(report_hash)
        if data["report_sha256"] != report_hash:
            return "unbound_report"
        if nba_schedule.canonical_game_tag(f"{data['away']}_{data['home']}") != tag:
            return "wrong_fixture"
        scheduled, book = map(evidence._time, (data.get("game_date"), data.get("event_start_time")))
        if scheduled != tip or not book or at >= book or book.astimezone(nba_schedule.SYDNEY).date() != tip.date():
            return "unconfirmed_tip"
        if not isinstance(data["legs"], list) or not data["legs"]:
            return "no_legs"
        stamp = data.get("captured_at_utc") or data.get("odds_extraction_time")
        quoted = evidence._time(stamp)
        if quoted is None:
            return ("sealed_local_time" if not data.get("captured_at_utc")
                    and (local := evidence._odds_time(stamp)) and local <= at else "sealed_unknown_quote")
        return "sealed_zoned" if quoted <= at else "sealed_late_quote"
    except (AttributeError, KeyError, TypeError, OSError, ValueError):
        return "invalid_files"



def _quote_checks(seal, tag, tip, hashes):
    """Describe source/time evidence, never assert independently verified quotes."""
    at, folder = seal
    counts = Counter()
    side_name = f"Game_{tag}_Full_Analysis.md.market_legs.json"
    odds_name = f"Sportsbet_Odds_{tag}.json"
    try:
        side_path = evidence.snapshot_file(folder, side_name, at.isoformat())
        odds_path = evidence.snapshot_file(folder, odds_name, at.isoformat())
        if not side_path:
            counts['sidecar_missing_or_unsealed'] += 1
            return counts
        side = _json(side_path, hashes)
        if not isinstance(side, dict):
            raise ValueError('sidecar schema')
        if not odds_path:
            counts['odds_source_missing_or_unsealed'] += 1
            return counts
        odds = _json(odds_path, hashes)
        if not isinstance(odds, dict):
            raise ValueError('odds schema')
        counts['odds_source_sealed'] += 1
        if (odds.get('source') != 'Sportsbet_Extractor'
                or not odds.get('sportsbet_event_id')
                or str(odds.get('sportsbet_event_id')) != str(side.get('sportsbet_event_id'))
                or nba_schedule.canonical_game_tag(f"{odds.get('away_team')}_{odds.get('home_team')}") != tag
                or evidence._time(odds.get('event_start_time')) != evidence._time(side.get('event_start_time'))):
            counts['source_identity_mismatch_or_missing'] += 1
        else:
            counts['source_identity_matches'] += 1
        side_time = evidence._time(side.get('captured_at_utc'))
        odds_time = evidence._time(odds.get('captured_at_utc'))
        for label, data, value in (('sidecar', side, side_time), ('odds_source', odds, odds_time)):
            raw = data.get('captured_at_utc')
            fallback = data.get('odds_extraction_time' if label == 'sidecar' else 'extraction_time')
            if value is None:
                counts[label + ('_capture_invalid_or_naive' if raw else '_capture_missing')] += 1
                if fallback and evidence._time(fallback) is None:
                    counts[label + '_fallback_naive_or_invalid'] += 1
            elif value >= tip or value > at:
                counts[label + '_capture_after_cutoff'] += 1
            else:
                counts[label + '_capture_zoned_before_cutoff'] += 1
        if side_time and odds_time:
            counts['capture_times_match' if side_time == odds_time else 'capture_times_mismatch'] += 1
        # Both values originate in the same extractor; manifest hashes bind the
        # sidecar and odds bytes, not an independent capture clock or raw quote.
        counts['independent_capture_provenance_missing'] += 1
        counts['exact_quote_source_binding_unverified'] += 1
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        counts['source_invalid'] += 1
    return counts

def _featured(root):
    split = learning_split.read_split(root, "nba")
    keys = set()
    for identity in split["keys"]:
        prefix, label, tag, kind = identity.split(":")
        day = date.fromisoformat(label)
        if (prefix != "nba" or kind != "featured" or not _dev(day)
                or not TAG.fullmatch(tag) or label != day.isoformat()):
            raise ValueError("invalid featured identity")
        keys.add((day, nba_schedule.canonical_game_tag(tag)))
    if len(keys) != len(split["keys"]):
        raise ValueError("duplicate tags in split")
    return keys, split["manifest_sha256"]


def audit(cache, analysis_root, control_root):
    featured, split_hash = _featured(control_root)
    windows = {}
    for window in WINDOWS:
        counts, hashes = Counter(), []
        games = _inventory(Path(cache), window, counts, hashes)
        cohort = {k for k in featured if window[0] <= k[0] <= window[1]}
        counts["featured_unmatched"] = len(cohort - games.keys())
        counts["matched_featured"] = len(cohort & games.keys())
        by_kind = defaultdict(Counter)
        quote_checks = defaultdict(Counter)
        quote_verified_counts = Counter()
        seals = {}
        for day in sorted({k[0] for k in games}):
            for tag, seal in _snapshots(Path(analysis_root), day, counts, hashes):
                seals[day, tag] = seal
        counts["snapshot_unmatched"] = len(seals.keys() - games.keys())
        for key, (_, kind, start) in sorted(games.items()):
            status = _inspect(seals[key], key[1], start, hashes) if key in seals else "no_production_seal"
            group = by_kind["regular" if kind == 2 else "other"]
            group["schedule"] += 1
            quote_verified_counts["regular" if kind == 2 else "other"] += 0
            group[status] += 1
            if status.startswith("sealed_"):
                quote_checks["regular" if kind == 2 else "other"].update(_quote_checks(seals[key], key[1], start, hashes))
                group["bound_analysis"] += 1
                group["bound_without_featured"] += int(key not in cohort)
                if status == "sealed_zoned":
                    group["zoned_without_featured"] += int(key not in cohort)
        excluded = (window[1] - window[0]).days + 1 - len(list(_dates(window)))
        windows[str(window[0].year)] = {
            "excluded_us_indexes": excluded, "counts": dict(counts), "by_kind": dict(by_kind),
            "quote_checks": {k: dict(v) for k, v in quote_checks.items()},
            "exact_quote_independently_verified_games": dict(quote_verified_counts),
            "evidence_sha256": _hash("".join(hashes).encode()),
            "inventory_sha256": _hash(json.dumps(sorted((gid, day.isoformat(), tag, kind, tip.isoformat())
                                for (day, tag), (gid, kind, tip) in games.items())).encode())}
    return {"mode": "descriptive_only", "split_sha256": split_hash, "windows": windows,
            "full_dev_verified": False, "roi_evaluable": False, "verdict": None,
            "quote_checks_note": "Counts overlap; capture timestamps are extractor claims, not independent clocks; exact quotes are not verified."}
