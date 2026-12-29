"""Pack a pinned dev roster and retrospective features locally. Never reads target results."""

import argparse
from collections import Counter, defaultdict
import csv
from datetime import date, datetime
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import re
import tempfile

import sectionals as s
from au_mobile_sectionals import own_l600
from au_lpos_common import formguide_runs
from au_sectional_split_quality import examine
from au_venue_state import venue_state_exact
from ft_rerun_b2 import FROM, THROUGH, form_records, going

SCRATCH = Path("/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch")
OUT = SCRATCH / "au-sec-20261229"
OFFICIAL = SCRATCH / "au-mix-rejudge-20261224/full"
DEV_CARDS = SCRATCH / "au-colab-dev/pack/corpus/au_dev_racing"
PINS = {
    "features": "ba51b267d9a91d609ac60da70ba114ed771c8873e1ebdae87b2a8b2d728663a9",
    "components": "26556de2252f93f412bb0f35a84589bd412c2c9f9b163d163b5517df3d05462a",
}
D11_SHA = "0a75992c3a1ab8880f5987a6a8f0fec2e8929366d5776dec076a7d73d1261b80"
COMPARISON_SINCE = "2025-10-01"


def official(name):
    payload = (OFFICIAL / (name + ".csv.gz")).read_bytes()
    if hashlib.sha256(payload).hexdigest() != PINS[name]:
        raise ValueError("official replay identity mismatch")
    with gzip.GzipFile(fileobj=io.BytesIO(payload)) as f:
        yield from csv.DictReader(io.TextIOWrapper(f, encoding="utf-8"))


def roster():
    fields, components = {}, Counter()
    selected = {}
    for row in official("features"):
        day, meeting, number = row["race_id"].split("|")
        venue = re.fullmatch(r"(\d{4}-\d\d-\d\d) (.+) Race 1-\d+", meeting)
        if not venue or day != venue[1] or row["date"] != day or not FROM <= day <= THROUGH:
            raise ValueError("invalid development identity")
        k = (day, s.venue_key(venue[2]), int(number))
        race = fields.setdefault(k, dict(id=row["race_id"], meeting=meeting, venue=venue[2], horses={}))
        no = int(row["horse_no"])
        dist = int(row["distance_m"]) if row["distance_m"] else None
        if race["id"] != row["race_id"] or no in race["horses"]:
            raise ValueError("duplicate roster key")
        race["horses"][no] = (s._norm(row["horse"]), dist)
        selected[row["race_id"], no] = True
    for row in official("components"):
        del selected[row["race_id"], int(row["horse_no"])]
        components["runners"] += 1
        components["wts_ok"] += row["wts_status"] == "ok"
        components["s2_detail_present"] += row["s2_ok"] == "1"
        components["nonzero_lpos_adj"] += float(row["lpos_adj"]) != 0
        components["lpos_status_provided"] += bool(row.get("lpos_status"))
    if selected:
        raise ValueError("components incomplete")
    return fields, components


def d11_inventory(fields):
    from wongchoi_paths import control_state_root

    p = control_state_root() / "colab_queue/results/au-mix-rejudge-20261224/attempt-1/pred.csv"
    payload = p.read_bytes()
    if hashlib.sha256(payload).hexdigest() != D11_SHA:
        raise ValueError("unexpected D11 fold file")
    roster = {r["id"]: set(r["horses"]) for r in fields.values()}
    groups = defaultdict(list)
    for row in csv.DictReader(io.StringIO(payload.decode())):
        if row["fold"] != "0":
            groups[row["race_id"]].append(int(row["horse_no"]))
    if any(len(ns) != len(set(ns)) or set(ns) != roster.get(k) for k, ns in groups.items()):
        raise ValueError("D11 roster mismatch")
    return dict(
        post_calibration_input_races=len(groups),
        runners=sum(map(len, groups.values())),
        days=len({k[:10] for k in groups}),
        sha256=D11_SHA,
    )


def bind(row, matches, fg):
    if len(matches) != 1:
        return None, None
    track, race, dist, pos, n, cond, _, _ = matches[0]
    if (
        track != s.venue_key(row["track"])
        or dist != row["distance"]
        or str(pos) != row["pos"]
        or n != row["starters"]
        or cond not in ("Good/Firm", "Soft", "Heavy", "Synthetic")
        or cond != going(row["condition"])
    ):
        return None, None
    if not fg or fg.get("starters") != n or not 1 <= (fg.get("pos800") or 0) <= n:
        fg = None
    return race, fg


def quality(rows):
    seen, conflicts = s.unique(rows, "2026-11-24")
    variants = defaultdict(list)
    for row in rows:
        key = s.identity(row)
        if key in conflicts:
            variants[key].append(row)
    conflict_fields = Counter()
    for group in variants.values():
        conflict_fields.update(k for k, v in group[0].items() if any(r.get(k) != v for r in group[1:]))
    stats = Counter()
    by = {k: defaultdict(Counter) for k in ("by_state", "by_track", "by_distance", "by_state_distance")}
    ranges = {}
    for row in seen.values():
        q = examine(row)
        stats.update(q)
        vals = s.cells(row)
        for label, v in zip(s.COLS, vals):
            if v is None:
                continue
            t = row["split"][label]
            limits = ranges.setdefault(label, dict(min_seconds=t, max_seconds=t, min_kmh=v, max_kmh=v))
            for name, obs in (("seconds", t), ("kmh", v)):
                limits["min_" + name] = min(limits["min_" + name], obs)
                limits["max_" + name] = max(limits["max_" + name], obs)
        measures = dict(
            rows=1,
            last600=int(all(v is not None for v in vals[-3:])),
            four=int(all(v is not None for v in vals[-4:])),
            six=int(all(v is not None for v in vals)),
        )
        measures.update({label: int(v is not None) for label, v in zip(s.COLS, vals)})
        for group, key in (
            ("by_state", venue_state_exact(row["track"])),
            ("by_track", row["track"]),
            ("by_distance", str(row["distance"])),
            ("by_state_distance", f"{venue_state_exact(row['track'])}/{row['distance']}"),
        ):
            by[group][key].update(measures)
    return dict(
        references=len(rows),
        unique_horse_dates=len(seen),
        conflicting_horse_dates=len(conflicts),
        conflict_fields=conflict_fields,
        cell_counts=stats,
        ranges=ranges,
        **by,
    )


def card(folder, no, manifest):
    guides = list(folder.glob(f"*Race {no} Formguide.md"))
    if len(guides) != 1:
        return {}, {}, None
    raw = guides[0].read_bytes()
    manifest[folder.name + "/" + guides[0].name] = hashlib.sha256(raw).hexdigest()
    text = raw.decode("utf-8-sig")
    logic = folder / f"Race_{no}_Logic.json"
    going = None
    if logic.is_file():
        raw = logic.read_bytes()
        manifest[folder.name + "/" + logic.name] = hashlib.sha256(raw).hexdigest()
        going = json.loads(raw)["race_analysis"].get("going")
    return form_records(text), formguide_runs(text), s.condition_key(going) if going else None


PAGE_START, PAGE_END = "2026-11-17", "2026-12-29"
RUN_KEYS = ("date", "track", "distance", "condition", "time", "split", "kmh", "pos", "starters")


def project(page, day, event):
    yield from project_through(page, day, event, THROUGH)


def project_through(page, day, event, limit):
    """Return historical facts only. Nothing about out-of-window starts survives this boundary."""
    if page.get("day") != day or type(page.get("event_id")) is not int or page["event_id"] != event:
        raise ValueError("page identity mismatch")
    eligible = []
    for h in page["runners"]:
        records = []
        for r in h.get("runs", []):
            d = r.get("date")
            if not isinstance(d, str) or d > limit or d >= day:
                continue
            try:
                if date.fromisoformat(d).isoformat() != d:
                    continue
            except ValueError:
                continue
            record = {k: r.get(k) for k in RUN_KEYS}
            for k in ("split", "kmh"):
                if isinstance(record[k], dict):
                    record[k] = {col: record[k].get(col) for col in s.COLS}
                elif record[k] is not None:
                    record[k] = []  # retain invalid-map status without copying unrelated payload
            records.append(record)
        if records:
            eligible.append((s._norm(h.get("name")), h.get("number"), records))
    names = Counter(name for name, _, _ in eligible)
    numbers = Counter(no for _, no, _ in eligible)
    for name, no, records in eligible:
        if name and names[name] == 1 and type(no) is int and no > 0 and numbers[no] == 1:
            for r in records:
                yield dict(r, name=name)


def archive_history(root):
    rows, first, manifest, clocks = [], {}, {}, Counter()
    events = {}
    for folder in (root, root / "_prerace"):
        if not folder.is_dir():
            continue
        for day in sorted(folder.iterdir()):
            if not PAGE_START <= day.name <= PAGE_END or not day.is_dir():
                continue
            for path in sorted(day.glob("[0-9]*.json.gz")):
                if path.resolve().parent != day:
                    raise ValueError("unexpected page path")
                with gzip.open(path, "rt") as f:
                    page = json.load(f)
                event = int(path.name.split(".")[0])
                if event in events and events[event] != day.name:
                    raise ValueError("event identifier reused for different card days")
                events[event] = day.name
                facts = list(project(page, day.name, event))
                stamp = datetime.fromisoformat(page["fetched_at"])
                del page
                # Previous calendar day is conservative for local naive Sydney clocks.
                if stamp.utcoffset() is not None:
                    from au_mobile_sectionals import SYDNEY

                    stamp = stamp.astimezone(SYDNEY)
                captured = stamp.date().isoformat()
                if captured > PAGE_END:
                    continue
                if captured <= THROUGH and facts:
                    clocks["aware" if stamp.utcoffset() is not None else "naive"] += 1
                digest = hashlib.sha256()
                for row in facts:
                    if row["date"] > captured:
                        raise ValueError("historical fact after capture")
                    key = s.identity(row)
                    first[key] = min(first.get(key, captured), captured)
                    digest.update(json.dumps(row, sort_keys=True, separators=(",", ":")).encode() + b"\n")
                # A later page contributes only its projected in-window facts. No late
                # card identity, fetch clock or raw bytes enter the package.
                if facts:
                    manifest["projection-" + str(len(manifest))] = [
                        captured if captured <= THROUGH else None,
                        digest.hexdigest(),
                    ]
                rows.extend(facts)
    return rows, first, manifest, clocks


def heat_index(fields):
    starts = defaultdict(set)
    for (day, venue, heat), field in fields.items():
        for horse, dist in field["horses"].values():
            starts[horse, day, venue, dist].add(heat)
    return starts


def day_tracks(source):
    tracks = defaultdict(list)
    for r in source.values():
        tracks[r["date"], s.venue_key(r["track"])].append(r)
    return tracks


def set_heats(source, profiles, witnesses, tracks):
    dirty = set()
    for key, options in witnesses.items():
        row = source[key]
        heat = next(iter(options)) if len(options) == 1 else None
        if row.get("race") != heat:
            row["race"] = heat
            dirty.add((row["date"], s.venue_key(row["track"])))
    for group in dirty:
        for arm in s.ARMS:
            s.heat_context(tracks[group], profiles[arm], arm)


def build(mobile, corpus):
    fields, components = roster()
    rows, first, manifest, clocks = archive_history(mobile)
    if not rows:
        raise ValueError("no development history")
    counts = Counter(races=len(fields), days=len({k[0] for k in fields}), runners=components["runners"])
    raw, conflicts = s.unique(rows, "2026-11-24")
    audit = quality([r for r in rows if r["date"] >= COMPARISON_SINCE])
    counts.update(source_pages=len(manifest), references=len(rows), unique=len(raw), conflicts=len(conflicts))
    del rows

    def load_card(key, field):
        return card(corpus / field["meeting"], key[2], manifest)

    packed = feature_rows(raw, first, fields, heat_index(fields), "2026-11-24", load_card)
    return dict(
        schema="au-sectional-replay-v2",
        source_sha256=PINS,
        counts=counts,
        d11=d11_inventory(fields),
        official_components=components,
        quality=audit,
        dev_capture_clocks=clocks,
        columns={arm: s.feature_names(arm) for arm in s.ARMS},
        input_manifest=manifest,
        rows=packed,
    )


def position_residuals(observations):
    """Prior-day least squares for the historical L600 advantage vs normalized 800m position."""
    days = defaultdict(list)
    for key, samples in observations.items():
        if len(samples) == 1:
            x, y = next(iter(samples))
            days[key[1]].append((key, x, y))
    n = sx = sy = sxx = sxy = 0.0
    residuals = {}
    for day in sorted(days):
        rows = days[day]
        xx = sxx - sx * sx / n if n else 0.0
        if n >= 5 and xx > 1e-8:
            slope = (sxy - sx * sy / n) / xx
            intercept = (sy - slope * sx) / n
            for key, x, y in rows:
                residuals[key] = y - (intercept + slope * x)
        for _, x, y in rows:
            n += 1
            sx += x
            sy += y
            sxx += x * x
            sxy += x * y
    return residuals


def feature_rows(raw, first, fields, starts, exclusive_end, load_card, *, earlier_witnesses=None):
    by, known = defaultdict(list), defaultdict(set)
    for key, r in raw.items():
        heats = starts.get((*key, s.venue_key(r["track"]), r["distance"]), set())
        known[key].update(heats)
        r["_speeds"] = dict(zip(s.COLS, s.cells(r)))
        r["race"] = next(iter(heats)) if len(heats) == 1 else None
        by[key[0]].append(r)
    profiles = {arm: s.profiles(raw.values(), exclusive_end, arm) for arm in s.ARMS}
    packed = []
    prior_guides = earlier_witnesses if earlier_witnesses is not None else defaultdict(set)
    tracks = day_tracks(raw)
    by_day = defaultdict(list)
    for key, field in sorted(fields.items()):
        by_day[key[0]].append((key, field))
    for day, daily in sorted(by_day.items()):
        cards, touched = {}, {}
        for key, field in daily:
            guides, positions, cond = cards[key] = load_card(key, field)
            for number, (name, dist) in field["horses"].items():
                for r in s.history_at(by.get(name, []), day):
                    heat, fg = bind(
                        r, guides.get((name, number), {}).get(r["date"], []), positions.get(name, {}).get(r["date"])
                    )
                    if heat is not None:
                        ident = s.identity(r)
                        known[ident].add(heat)
                        touched[ident] = known[ident]
                        if fg and fg.get("race_l600") is not None and fg["starters"] > 1:
                            prior_guides[ident].add((heat, fg["pos800"], fg["starters"], fg["race_l600"]))
        # Revalidate earlier guide receipts against today's visible raw version, including
        # after a corrected page becomes available in a prospective batch.
        observations = defaultdict(set)
        for ident, receipts in prior_guides.items():
            row = raw.get(ident)
            if row is None or len(receipts) != 1 or not all(row["_speeds"][k] is not None for k in s.COLS[-3:]):
                continue
            heat, pos, starters, l600 = next(iter(receipts))
            if starters != row.get("starters") or len(known[ident] | {heat}) != 1:
                continue
            known[ident].add(heat)
            touched[ident] = known[ident]
            own = own_l600(row)
            if own is not None:
                observations[ident].add(((pos - 1) / (starters - 1), l600 - own))
        correction = position_residuals(observations)
        set_heats(raw, profiles, touched, tracks)
        for key, field in daily:
            guides, positions, cond = cards[key]
            for number, (name, dist) in field["horses"].items():
                priors = []
                own_profiles = {arm: {} for arm in s.ARMS}
                for r in s.history_at(by.get(name, []), day):
                    heat, fg = bind(
                        r, guides.get((name, number), {}).get(r["date"], []), positions.get(name, {}).get(r["date"])
                    )
                    if heat is None or heat != r["race"]:
                        continue
                    key = s.identity(r)
                    priors.append(r)
                    for arm in s.ARMS:
                        f = dict(profiles[arm][key])
                        if fg:
                            f["position"] = correction.get(key)
                        own_profiles[arm][key] = f
                    if len(priors) == 7:
                        break
                rec = dict(
                    race_id=field["id"],
                    horse_no=number,
                    priors=[r["date"] for r in priors],
                    preday=any(
                        first[s.identity(r)] < day and any(v is not None for v in r["_speeds"].values())
                        for r in priors[:6]
                    ),
                )
                for arm in s.ARMS:
                    for suffix, history in (("", priors[:6]), ("_older", priors[1:])):
                        f = s.recent(history, own_profiles[arm], name, day, dist, cond, arm)
                        rec[arm + suffix] = [f[k] for k in s.feature_names(arm)]
                packed.append(rec)
    return packed


def main():
    root = Path((s.REPO / ".wongchoi_au_data_root").read_text().strip())
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--mobile", type=Path, default=root / "AU_Mobile_Sectionals")
    p.add_argument("--corpus", type=Path, default=DEV_CARDS)
    a = p.parse_args()
    if not SCRATCH.parents[1].is_mount():
        p.error("archive volume is offline")
    data = build(a.mobile.resolve(strict=True), a.corpus.resolve(strict=True))
    OUT.mkdir(exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=OUT, delete=False) as tmp:
        path = Path(tmp.name)
    try:
        with (
            path.open("wb") as raw,
            gzip.GzipFile(filename="", fileobj=raw, mode="wb", mtime=0, compresslevel=4) as stream,
        ):
            with io.TextIOWrapper(stream, encoding="utf-8") as dest:
                json.dump(data, dest, sort_keys=True, allow_nan=False, separators=(",", ":"))
        os.replace(path, OUT / "dev-replay.json.gz")
    finally:
        path.unlink(missing_ok=True)
    print(json.dumps(data["counts"]))


if __name__ == "__main__":
    main()
