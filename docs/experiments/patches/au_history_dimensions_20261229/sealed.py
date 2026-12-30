"""Read registered pre-race snapshots for the frozen dev roster. No outcomes or fallback scores."""

import argparse
from collections import Counter, defaultdict
from datetime import datetime
import hashlib
import re
from concurrent.futures import ThreadPoolExecutor
import csv
import gzip
import io
import json
from pathlib import Path

from history import CLEAN_SINCE, MEETING_NAME, SYDNEY, card_runners, normalize_horse_name, normalize_venue_name
from au_racing_engine import draw, track_going
from au_racing_engine.engine_core import RacingEngine
from panel import read_frozen
from corpus_paths import corpus_roots
from model_probability import _core
from sealed_snapshot import SealedSnapshot


REBUILT = ("track_score", "distance_score", "rating_score", "pace_map_score", "trial_speed_score")


def archived_inputs(horse, context):
    """Recompute only observed branches for which the sealed Logic supplies the inputs."""
    eng = RacingEngine(dict(horse), context)
    data, field = eng.data, eng._field_summary()
    rebuilt = {}
    if track_going.same_distance(data.get("track_stats_line"))["complete"]:
        rebuilt["distance_score"] = eng._distance_score()[0]
    if eng._today_going() and all(r["complete"] for r in eng._track_records().values()):
        rebuilt["track_score"] = eng._track_score()[0]
    if (
        eng._horse_rating() is not None
        and field.get("rated_count", 0) >= 2
        and field.get("avg_rating") is not None
        and field.get("rating_stdev") is not None
    ):
        rebuilt["rating_score"] = eng._rating_score()[0]
    if (
        horse.get("barrier")
        and field.get("barriers")
        and all(field["barriers"])
        and context.get("distance")
        and (
            (context.get("meeting_intelligence") or {}).get("venue")
            or (context.get("track_profile") or {}).get("venue")
        )
    ):
        rebuilt["pace_map_score"] = eng._pace_map_score()[0]
    if field.get("trial_speed_field_count", 0) >= 3 and (data.get("pf_metrics") or {}).get("pf_runs"):
        score, _ = eng._merged_trial_speed()
        if "z" in eng.trial_speed_detail:
            rebuilt["trial_speed_score"] = score
    return rebuilt


def collect(root, frozen, out):
    core = _core()
    meetings = defaultdict(dict)
    roots = corpus_roots(root)
    prefix = "" if frozen is not None else "predev_"
    if frozen is None:
        for base in roots:
            for folder in base.iterdir():
                if folder.name[:10] < CLEAN_SINCE and MEETING_NAME.match(folder.name) and folder.is_dir():
                    meetings[folder.name] = None
    else:
        for key, row in read_frozen(frozen):
            meetings[row["race_id"].split("|")[1]][key.race, int(row["horse_no"])] = key.horse
    qc = Counter()
    columns = [
        "race_id",
        "horse_no",
        "manifest_sha256",
        "ability_score",
        "form_quality_score",
        "track_score",
        "distance_score",
        "pace_map_score",
        "preparation_score",
        "trial_speed_score",
        "rating_score",
        "class_score",
        "formline_score",
        "sectional_score",
        "pace_figure_score",
        "jockey_score",
        "trainer_score",
        "jockey_horse_fit_score",
        "form_score",
        "consistency_score",
    ]
    originals = columns[3:]
    if frozen is None:
        columns.append("horse")
    columns.extend("archived_input_" + k for k in REBUILT)

    def read_meeting(item):
        meeting, roster = item
        counts, result = Counter(), []
        folders = [base / meeting for base in roots if (base / meeting).is_dir()]
        if len(folders) != 1:
            counts["missing_or_duplicate_meeting"] += 1
            return counts, result
        snap, created, post = core.select_prerace_snapshot(folders[0], "au")
        if snap is None or not created or not post or created >= post:
            counts["no_prerace_snapshot"] += 1
            return counts, result
        sealed = SealedSnapshot(snap)
        if not sealed.verified:
            counts["legacy_no_hash"] += 1
            return counts, result
        counts["verified_meetings"] += 1
        logic_names = set(sealed.names("Race_*_Logic.json"))
        for file in sealed.names("Race_*_Auto_Scoring.csv"):
            race = int(file.split("_")[1])
            logic_name = f"Race_{race}_Logic.json"
            logic = json.loads(sealed.read(logic_name)) if logic_name in logic_names else {}
            rows = list(csv.DictReader(io.StringIO(sealed.read(file).decode("utf-8-sig"))))
            numbers = Counter(r["horse_number"] for r in rows)
            names = Counter(normalize_horse_name(r["horse_name"]) for r in rows)
            for r in rows:
                no = int(r["horse_number"])
                name = normalize_horse_name(r["horse_name"])
                horse = (logic.get("horses") or {}).get(str(no)) or {}
                expected = (
                    roster.get((race, no)) if roster is not None else normalize_horse_name(horse.get("horse_name"))
                )
                if not name or numbers[r["horse_number"]] != 1 or names[name] != 1 or name != expected:
                    counts["runner_unmatched"] += 1
                    continue
                vals = {c: r.get(c) for c in originals}
                if frozen is None:
                    vals["horse"] = name
                if normalize_horse_name(horse.get("horse_name")) == name:
                    vals.update(
                        {
                            "archived_input_" + k: v
                            for k, v in archived_inputs(horse, logic.get("race_analysis") or {}).items()
                        }
                    )
                result.append(
                    dict(
                        race_id=f"{meeting[:10]}|{meeting}|{race}",
                        horse_no=no,
                        manifest_sha256=sealed.manifest_sha256,
                        **vals,
                    )
                )
                counts["verified_rows"] += 1
        return counts, result

    out.mkdir(parents=True, exist_ok=True)
    with (
        gzip.open(out / (prefix + "sealed.csv.gz.tmp"), "wt", newline="") as f,
        ThreadPoolExecutor(max_workers=1) as readers,
    ):
        w = csv.DictWriter(f, fieldnames=columns)
        w.writeheader()
        for i, (counts, records) in enumerate(readers.map(read_meeting, sorted(meetings.items())), 1):
            qc.update(counts)
            w.writerows(records)
            if i % 25 == 0:
                print(i, "of", len(meetings), dict(qc), flush=True)
    (out / (prefix + "sealed.csv.gz.tmp")).replace(out / (prefix + "sealed.csv.gz"))
    if frozen is None:
        import pandas as pd
        from parity import stats

        results = pd.read_csv(out / (prefix + "sealed.csv.gz"))
        qc["meetings"] = len(meetings)
        qc["archive_inputs_vs_sealed"] = {
            col: stats(results["archived_input_" + col], results[col], 0.005) for col in REBUILT
        }
    (out / (prefix + "sealed_audit.json")).write_text(json.dumps(qc, indent=2) + "\n")


def card_draw(lines, venue, race):
    """Rebuild the card's advertised field only, with the live barrier formula."""
    header = re.match(r"RACE\s+(\d+)\s*[—-]\s*(\d+)m\b", lines[0], re.I) if lines else None
    if not header or int(header[1]) != race or int(header[2]) <= 0 or not venue:
        return []
    runners = [(n, h, b) for n, h, b, _ in card_runners(lines)]
    barriers = [b for _, _, b in runners]
    straight = draw.is_straight(venue, int(header[2]))
    return [(n, h, 60 + draw.horse_adjustment(b, barriers, straight)) for n, h, b in runners]


def predev_cards(root, out):
    """Separate unsealed, previous-day inputs from certified published scores."""
    sources = defaultdict(list)
    for base in corpus_roots(root):
        for meeting in base.iterdir():
            if not MEETING_NAME.match(meeting.name) or meeting.name[:10] >= CLEAN_SINCE or not meeting.is_dir():
                continue
            for pattern, kind, regex in (
                ("*Racecard.md", "card", r"(?:\d{2}-\d{2} )?Race (\d+) Racecard\.md"),
                ("Race_*_Logic.json", "logic", r"Race_(\d+)_Logic\.json"),
            ):
                for f in meeting.glob(pattern):
                    m = re.fullmatch(regex, f.name)
                    if m:
                        sources[meeting.name, int(m[1]), kind].append(f)
    with gzip.open(out / "predev_sealed.csv.gz", "rt") as fh:
        seals = {(r["race_id"], int(r["horse_no"]), r["horse"]): r for r in csv.DictReader(fh)}
    counts, features = Counter(), defaultdict(Counter)
    dest = out / "predev_cards.csv.gz"
    with gzip.open(dest.with_suffix(".tmp"), "wt", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["race_id", "horse_no", "horse", "source", "sha256", "feature", "rebuilt", "sealed"])
        for (meeting, race, kind), files in sorted(sources.items()):
            day = meeting[:10]
            if len(files) != 1:
                counts[kind + "_duplicate_file"] += 1
                continue
            f = files[0]
            if datetime.fromtimestamp(f.stat().st_mtime, SYDNEY).date().isoformat() >= day:
                counts[kind + "_same_day_or_later"] += 1
                continue
            body = f.read_bytes()
            checksum = hashlib.sha256(body).hexdigest()
            race_id = f"{day}|{meeting}|{race}"
            if kind == "card":
                rows = [
                    (n, h, {"pace_map_score": v})
                    for n, h, v in card_draw(body.decode("utf-8-sig").splitlines(), normalize_venue_name(meeting), race)
                ]
            else:
                logic = json.loads(body)
                ctx = logic.get("race_analysis") or {}
                horses = logic.get("horses") or {}
                rows = []
                if str(ctx.get("race_number")) == str(race):
                    for n, h in horses.items():
                        name = normalize_horse_name(h.get("horse_name"))
                        if str(n).isdigit() and name:
                            rows.append((int(n), name, archived_inputs(h, ctx)))
                if len(rows) != len(horses) or len({r[1] for r in rows}) != len(rows):
                    rows = []
            if not any(r[2] for r in rows):
                counts[kind + "_no_eligible_field"] += 1
                continue
            counts[kind + "_rebuilt_races"] += 1
            for n, h, vals in rows:
                for col, v in vals.items():
                    original = seals.get((race_id, n, h), {}).get(col)
                    qc = features[kind + "/" + col]
                    qc["rebuilt"] += 1
                    qc["nonneutral"] += int(abs(v - 60) > 0.005)
                    if original not in (None, ""):
                        qc["compared"] += 1
                        qc["within_tolerance"] += int(abs(float(original) - v) <= 0.0050000001)
                    w.writerow([race_id, n, h, kind, checksum, col, v, original])
    dest.with_suffix(".tmp").replace(dest)
    from history import Key, card_claims

    example = Key("2026-06-27", "rosehillgardens", 6, False, "blackrun")
    proof = card_claims(root).get(example)
    summary = dict(files=counts, features=features)
    if proof:
        summary["black_run_claim_card"] = dict(
            key=list(example), jockey=proof[0], barrier=proof[1], allocated=proof[2], carried=proof[3]
        )
    (out / "predev_cards_audit.json").write_text(json.dumps(summary, indent=2) + "\n")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    for x in ("root", "features", "out"):
        ap.add_argument(x, type=Path)
    a = ap.parse_args()
    collect(a.root, a.features, a.out)
