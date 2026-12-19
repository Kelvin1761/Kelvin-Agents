"""Reconcile public RQ profile links with scoped RQ sectional evidence.

This is descriptive, not an official forecast witness. Never use today's results
to link a field. A result is only a historical identity check for a later day.
"""
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo
import hashlib
import json
import math
import re

from rq_split_quality import sources, verified_events, START, END, BUDGET
from rq_split_history import relative_field
from au_racing_engine.full_time_speed import norm, normalize_venue_name

ORIGIN = 'https://www.racingqueensland.com.au'
TRACK = 'Ladbrokes Cannon Park'
ZONE = ZoneInfo("Australia/Brisbane")
TODAY = '2026-12-20'
TRACK_CODE = 'crns'
FORM = "Details\tBarrier\tWgt\tCareer"
HISTORY = "Details\tBarrier\tWgt\tMargin\tTime"
PROFILES = ORIGIN + "/racing/profiles/thoroughbred-horse/"
MEETINGS = ORIGIN + "/racing/full-calendar/thoroughbred/meeting/"


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()


def clock(value):
    t = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if t.utcoffset() is None:
        raise ValueError("naive timestamp")
    return t


def date_label(day):
    d = date.fromisoformat(day)
    return "{} {:02d} {}".format("Mon Tue Wed Thu Fri Sat Sun".split()[d.weekday()], d.day,
                                  "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()[d.month-1])


def unique_profile_links(links):
    out = {}
    numbers = set()
    for link in links:
        m = re.fullmatch(re.escape(PROFILES) + r"[A-Za-z0-9-]+-([1-9]\d*)/?", link["href"])
        name = norm(link["text"])
        if not m or not name or name in out or m[1] in numbers:
            raise ValueError("ambiguous profile")
        out[name] = (link["text"].strip(), m[1])
        numbers.add(m[1])
    if not out:
        raise ValueError("no links")
    return out


def read_card(body, *, day, race, previous, now):
    if type(race) is not int or not 1 <= race <= 20:
        raise ValueError("invalid race number")
    if (previous and not START <= day <= END) or (not previous and day != TODAY):
        raise ValueError("date outside scope")
    expected = f"{MEETINGS}{TRACK_CODE}/{day.replace('-', '')}/race/{race}"
    if (body["url"] != expected or body["sha256"] != digest({k:v for k,v in body.items() if k != "sha256"})):
        raise ValueError("scope or content changed")
    when = clock(body['observed_at'])
    if (when > now or (previous and when.astimezone(ZONE).date() < date.fromisoformat(day))):
        raise ValueError("invalid fetch time")
    text = body["visible"]
    marker = HISTORY if previous else FORM
    if text.count(marker) != 1 or (FORM if previous else HISTORY) in text:
        raise ValueError("wrong or ambiguous table type")
    head, tail = text.split(marker)
    lines = [line.strip() for line in head.splitlines() if line.strip()]
    header = f"{TRACK} {date_label(day)}"
    if header not in lines[:5] or lines.count(header) != 1:
        raise ValueError("wrong track or date")
    prefix = f"{TRACK} | Cairns Jockey Club | "
    idx, = [i for i, line in enumerate(lines) if line.startswith(prefix)]
    if idx < 1 or idx + 1 >= len(lines) or lines[idx-1] != str(race):
        raise ValueError("wrong race")
    hour = re.fullmatch(r"(\d{1,2})\.(\d\d)(am|pm)(?: IN .*)?", lines[idx][len(prefix):], re.I)
    if not hour or not 1 <= int(hour[1]) <= 12:
        raise ValueError("invalid local time")
    start = datetime.combine(date.fromisoformat(day), datetime.min.time(), ZONE).replace(
        hour=int(hour[1]) % 12 + 12 * (hour[3].lower() == "pm"), minute=int(hour[2]))
    if (when < start) == previous:
        raise ValueError("wrong side of start")
    distance, = re.findall(r"\b(\d{3,4})m\b", lines[idx+1])
    names = unique_profile_links(body["links"])
    lines = [line.strip() for line in tail.splitlines() if line.strip()]
    blocks = []
    for name, (original, profile) in names.items():
        i, = [i for i, line in enumerate(lines) if line == original]
        blocks.append((i, name, profile))
    entries = {}
    reserves = 0
    blocks.sort()
    for j, (i, name, profile) in enumerate(blocks):
        if not previous and i and re.fullmatch(r"[1-9]\d?E", lines[i-1]):
            reserves += 1
            continue
        if not i or not re.fullmatch(r"[1-9]\d?", lines[i-1]):
            continue
        number = int(lines[i-1])
        end = blocks[j+1][0] if j+1 < len(blocks) else len(lines)
        details = lines[i+1:end]
        stats = [line.split("\t") for line in details if re.match(r"^\d+\t[\d.]+kg\t", line)]
        if len(stats) != 1 or len(stats[0]) < 4 or 'T:' not in details:
            continue  # No populated row. Do not infer an official withdrawal.
        if number in entries:
            raise ValueError("ambiguous number or finish")
        item = {"profile": profile, "name": name}
        if previous:
            m = re.fullmatch(r"(\d+)-([0-5]\d\.\d{2})", stats[0][3])
            if not m:
                continue
            item["seconds"] = int(m[1])*60 + float(m[2])
        entries[number] = item
    if not entries:
        raise ValueError("no populated rows")
    return dict(day=day, race=race, distance=int(distance), track=normalize_venue_name(TRACK),
                previous=previous, observed=when, start=start, total=len(blocks), reserves=reserves, entries=entries,
                receipt=body["sha256"])


def align_old(card, event, xml):
    """Check position, name and finish time. Result-page positions are not saddle numbers."""
    if not card["previous"] or tuple(event["key"]) != (
            card["track"], card["day"], card["race"], card["distance"]):
        raise ValueError("different historical event")
    horses = xml.findall("./Horses/HorseSummary")
    names = Counter(norm(h.attrib.get("Name")) for h in horses)
    codes = Counter(h.attrib.get("HorseCode") for h in horses)
    ranks = Counter(h.attrib.get("FinalRank") for h in horses)
    rows = defaultdict(list)
    for r in event["rows"]:
        rows[r['horse_code']].append(r)
    speeds = {code: values for _, code, values in relative_field(horses)}
    for h in horses:
        a = h.attrib
        name, code, pos = norm(a.get("Name")), a.get("HorseCode"), a.get("FinalRank")
        if (not re.fullmatch(r"[1-9]\d*", code or "") or not re.fullmatch(r"[1-9]\d?", pos or "")
                or names[name] != 1 or codes[code] != 1 or ranks[pos] != 1 or len(rows[code]) != 1
                or a.get('IsFinishTimeOfficial', '').lower() != 'true'):
            continue
        item, row = card["entries"].get(int(pos)), rows[code][0]
        if (not item or name != item["name"] or name != row["horse"]
                or not math.isclose(item["seconds"], row["time"], abs_tol=1e-6, rel_tol=0)):
            continue
        # Use the common quality checks and same-race reference, never the target result.
        yield dict(profile=item["profile"], code=code, name=name,
                   day=card["day"], observed=card["observed"], receipt=card["receipt"],
                   distance=card["distance"], race=card["race"], valid_splits=code in speeds,
                   relative=speeds.get(code), source_row=h if code in speeds else None)


def link(fields, records, *, now):
    return resolved(fields, records, now=now)[0]


def resolved(fields, records, *, now):
    linked = {}
    by_profile = defaultdict(list)
    owners = defaultdict(set)
    for r in records:
        by_profile[r["profile"]].append(r)
        owners[r["code"]].add(r["profile"])
    targets = [item for card in fields for item in card["entries"].values()]
    occurrences = Counter(item["profile"] for item in targets)
    names = Counter(item["name"] for item in targets)
    if len({x["race"] for x in fields}) != len(fields):
        raise ValueError("repeated current race")
    c = Counter(appearing=sum(x["total"] for x in fields), populated=len(targets),
                reserves=sum(x["reserves"] for x in fields))
    c["incomplete"] = c["appearing"] - c["populated"] - c["reserves"]
    for field in fields:
        if field["previous"] or field["day"] != TODAY or not field["observed"] <= now < field["start"]:
            raise ValueError("not a pre-race card")
        for number, item in field["entries"].items():
            key = item["profile"]
            if occurrences[key] != 1 or names[item["name"]] != 1:
                c["ambiguous_current"] += 1
                continue
            matches = by_profile[key]
            if not matches:
                c["unmatched"] += 1
                continue
            if (len({m["code"] for m in matches}) != 1 or len(owners[matches[0]["code"]]) != 1
                    or any(m["name"] != item["name"] or not START <= m["day"] <= END
                           or not m["observed"] <= now < field["start"] for m in matches)):
                c["conflicting_identity_or_clock"] += 1
                continue
            c["candidate"] += 1
            valid = [m for m in matches if m["valid_splits"]]
            if valid:
                linked[field["race"], number] = valid
                c["valid_splits"] += 1
                if any(m["distance"] == field["distance"] for m in valid):
                    c["same_distance"] += 1
    return dict(sorted(c.items())), linked


def load_page(base, day, race, previous, now):
    name = f"public-visible-{TRACK_CODE}-{day.replace('-', '')}-race-{race}.json"
    path = base/name
    if path.is_symlink() or path.stat().st_size > 2_000_000:
        raise ValueError("invalid card location or size")
    return read_card(json.loads(path.read_bytes()), day=day, race=race, previous=previous, now=now)


def scoped_archives(root, selected):
    meta = root / 'latest.json'
    used = meta.stat().st_size
    seen = set()
    if used > BUDGET:
        raise ValueError("oversized metadata")
    for rec in sources(meta):
        url, filename = rec.get('url',''), rec.get('file','')
        m = re.fullmatch(r'https://www\.racingqueensland\.com\.au/RacingFile\.ashx\?path=/Sectional/(\d{8})_[^/]+\.zip',url)
        if not m:
            continue
        d = m[1][:4]+'-'+m[1][4:6]+'-'+m[1][6:]
        if not START <= d <= END or d not in selected:
            continue
        p = root / filename
        if (Path(filename).name != filename or p.is_symlink() or not p.is_file()
                or not re.fullmatch(r'[a-f0-9]{64}',rec.get('sha256',''))):
            raise ValueError("unverified archive")
        if url in seen:
            raise ValueError("duplicate metadata")
        seen.add(url)
        used += p.stat().st_size
        if used > BUDGET:
            raise ValueError("budget")
        raw = p.read_bytes()
        if hashlib.sha256(raw).hexdigest() != rec["sha256"]:
            raise ValueError("archive digest changed")
        yield raw, url, d, rec["sha256"], rec.get("captured_at")


def audit(base, root, races, *, now=None):
    return evidence(base, root, races, now=now)[0]


def evidence(base, root, races, *, now=None):
    """Load today's seven pages and the scoped development pages. No network."""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None or now > datetime.now(timezone.utc):
        raise ValueError("invalid check time")
    base, root = Path(base), Path(root)
    if (len(set(races)) != len(races) or any(not START <= d <= END or type(n) is not int
                                            or not 1 <= n <= 20 for d, n in races)):
        raise ValueError("invalid development scope")
    cards = [load_page(base, TODAY, n, False, now) for n in range(1, 8)]
    evidence = {x["receipt"] for x in cards}
    old, traces, c = {}, defaultdict(list), Counter(requested=len(races))
    for d, n in races:
        try:
            card = load_page(base, d, n, True, now)
        except FileNotFoundError:
            c["missing"] += 1
            continue
        except (ValueError, KeyError, TypeError, OSError, IndexError):
            c["inconsistent"] += 1
            continue
        old[(d,n)] = card
        evidence.add(card["receipt"])
        c["cards"] += 1
    for raw, url, d, sha, captured in scoped_archives(root, {k[0] for k in old}):
        for event, tree in verified_events(raw, url, d, c):
            venue, day, number, distance = event["key"]
            key = day, number
            if venue != normalize_venue_name(TRACK) or key not in old:
                continue
            evidence.add(sha)
            traces[key].append((event, tree, captured, sha))
    records = []
    for key, card in old.items():
        if len(traces[key]) != 1:
            c["no_unique_event"] += 1
            continue
        event, tree, captured, sha = traces[key][0]
        if event["key"][3] != card["distance"]:
            c["different_distance"] += 1
            continue
        rows = list(align_old(card, event, tree))
        c["races_with_entries"] += bool(rows)
        c["legacy_matched_rows"] += len(rows)
        c["legacy_total_rows"] += len(card["entries"])
        records.extend(dict(r, captured=captured, archive_sha=sha) for r in rows)
    totals, linked = resolved(cards, records, now=now)
    return {"scope": "current_before_start_diagnostic", "scoring": False,
            "as_of": now.isoformat(), "evidence_set": digest(sorted(evidence)),
            "historic": dict(sorted(c.items())), "current": totals}, cards, linked


SAMPLE = [("2026-08-22", 4),
          ("2026-08-28", 6),
          ("2026-08-29", 1),
          ("2026-08-29", 3),
          ("2026-08-29", 4),
          ("2026-08-29", 5),
          ("2026-08-29", 8),
          ("2026-10-11", 1),
          ("2026-10-11", 5),
          ("2026-11-12", 2),
          ("2026-11-12", 3),
          ("2026-11-12", 4),
          ("2026-11-12", 6),
          ("2026-11-12", 8),
          ("2026-11-22", 2),
          ("2026-11-22", 3),
          ("2026-11-22", 5),
          ("2026-11-22", 6),
          ("2026-11-22", 7),
          ("2026-11-22", 8)]


if __name__ == "__main__":
    import argparse
    cli = argparse.ArgumentParser()
    cli.add_argument("--race-dir", type=Path, required=True)
    cli.add_argument("--xml-dir", type=Path, required=True)
    args = cli.parse_args()
    print(json.dumps(audit(args.race_dir, args.xml_dir, SAMPLE), sort_keys=True))
