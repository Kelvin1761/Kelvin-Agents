"""EXP-20261208-02: frozen snapshots, as-of calibration and one-time verdict."""
from collections import defaultdict
import argparse
import json
import math
import os
import sys
import tempfile
import re
from datetime import datetime
from pathlib import Path

import numpy as np

START = "2026-12-09"
TARGET_HORSES = 2100
TARGET_DAYS = 60
# A day whose data is still incomplete within this many days of "today" (Sydney) holds every later
# day (results may still arrive). Older incomplete days are excluded and counted, not held forever:
# 30-day dry run (2026-12-08) found ~1 permanently incomplete meeting every few days.
HOLD_DAYS = 3


def evaluate(rows, *, draws=10000, seed=20261208):
    """Analyse the first complete day reaching both thresholds, or return None.

    Rows require date, tagged (bool), p_top3, p_win, position. The caller must
    supply only verified, unique pre-race predictions and completed race days.
    """
    if draws < 1:
        raise ValueError("draws must be positive")
    days = defaultdict(list)
    for row in rows:
        if row["date"] < START:
            continue
        if type(row["tagged"]) is not bool:
            raise ValueError("missing tag status")
        if (type(row["position"]) is not int or row["position"] < 1
                or any(not isinstance(row[k], (int, float)) or not math.isfinite(row[k])
                       or not 0 <= row[k] <= 1 for k in ("p_top3", "p_win"))):
            raise ValueError("invalid prediction or result")
        days[row["date"]].append(row)
    count = 0
    chosen = []
    for day in sorted(days):
        chosen.append(day)
        count += sum(r["tagged"] for r in days[day])
        if len(chosen) >= TARGET_DAYS and count >= TARGET_HORSES:
            break
    else:
        return None
    rng = np.random.default_rng(seed)
    result = {"cutoff": chosen[-1], "days": len(chosen), "tagged_horses": count, "groups": {}}
    for name, tagged in (("tagged", True), ("control", False)):
        group = [[r for r in days[d] if r["tagged"] is tagged] for d in chosen]
        if not any(group):
            raise ValueError(f"empty {name} group")
        outcomes = {}
        for label, threshold, key in (("top3", 3, "p_top3"), ("win", 1, "p_win")):
            nums = np.array([sum((r["position"] <= threshold) - r[key] for r in rs) for rs in group])
            den = np.array([len(rs) for rs in group])
            indices = rng.integers(0, len(chosen), size=(draws, len(chosen)))
            totals = den[indices].sum(axis=1)
            if np.any(totals == 0):
                raise ValueError(f"bootstrap has empty {name} samples")
            ci = np.quantile(nums[indices].sum(axis=1) / totals, [0.025, 0.975]).tolist()
            flat = [r for rs in group for r in rs]
            outcomes[label] = {"n": len(flat), "actual": sum(r["position"] <= threshold for r in flat) / len(flat),
                               "model": sum(r[key] for r in flat) / len(flat),
                               "residual": float(nums.sum() / den.sum()), "ci95": ci}
        result["groups"][name] = outcomes
    lo, hi = result["groups"]["tagged"]["top3"]["ci95"]
    result["verdict"] = "supported" if hi < 0 else "rejected" if lo > 0 else "undecided"
    return result


EXPERIMENT = "EXP-20261208-02"
HERE = Path(__file__).resolve().parent
SKILLS = HERE.parents[2]
REPO = SKILLS.parents[1]
for path in (HERE, SKILLS / "shared_racing", SKILLS / "shared_racing/scripts", REPO):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))


def tag_value(horse):
    from au_racing_engine.tags import _FIT_TAGS
    tags = (horse.get("python_auto") or {}).get("tags")
    if not isinstance(tags, dict) or "_error" in tags:
        return None
    if any(not isinstance(tags.get(t), list) for t in ("good", "bad", "note")):
        return None
    entries = [x for t in ("good", "bad", "note") for x in tags[t]]
    if any(not isinstance(x, dict) or not isinstance(x.get("key"), str) for x in entries):
        return None
    keys = {"fit:" + k for k, v in _FIT_TAGS.items() if v.startswith("人馬合拍")}
    return any(x["key"] in keys for x in entries)


def probability_rows(races, snapshots):
    """Map frozen scores with the shared strictly prior-day walk-forward fit."""
    import model_probability as M
    from au_racing_engine.market_reference import harville_top_k
    from engine_score import engine_races
    rows, counts, bad = [], defaultdict(int), set()
    clean = []
    for race in engine_races(races):
        if any(not isinstance(x.get("ability"), (int, float)) or not math.isfinite(x["ability"])
               for x in race["rows"]):
            # Validate before the fit so a bad score never trains later days' mapping.
            counts["invalid_ability_races"] += 1
            if race["date"] >= START:
                bad.add((race["date"], race["meeting"]))
            continue
        clean.append(race)
    output_days = len({r["date"] for r in M.eligible(clean, "au") if r["date"] >= START})
    # Keep all earlier races as training input; skip only unused fit outputs.
    wf = M.walk_forward(clean, "au", output_days=output_days) if output_days else M.walk_forward(clean, "au")
    for race in clean:
        day = race["date"]
        if day < START:
            continue
        if day not in wf:
            counts["missing_mapping_races"] += 1
            bad.add((day, race["meeting"]))
            continue
        path = snapshots[race["meeting"]] / f"Race_{race['race']}_Logic.json"
        try:
            horses = json.loads(path.read_text(encoding="utf-8"))["horses"]
            if not isinstance(horses, dict):
                raise ValueError("horses")
            lookup = {}
            for k, horse in horses.items():
                n = int(float(horse.get("horse_number") or k))
                if n in lookup:
                    raise ValueError("duplicate horse")
                lookup[n] = horse
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            counts["missing_tags_horses"] += len(race["rows"])
            bad.add((day, race["meeting"]))
            continue
        abilities = [x["ability"] for x in race["rows"]]
        win = M.win_probs(abilities, wf[day]["beta_win"])
        top3, _ = harville_top_k(win.tolist())
        for x, p3, pw in zip(race["rows"], top3, win):
            tagged = tag_value(lookup.get(x["n"], {}))
            if tagged is None:
                counts["missing_tags_horses"] += 1
                continue
            rows.append({"date": day, "meeting": race["meeting"], "tagged": tagged, "p_top3": float(p3),
                         "p_win": float(pw), "position": x["pos"]})
    return rows, dict(counts), bad


def collect(root, today=None, frozen=None):
    import model_probability as M
    core = M._core()
    meetings = M.meeting_list("au", root)
    races, snapshots, blocked, counts = [], {}, set(), defaultdict(int)
    if today is None:
        from zoneinfo import ZoneInfo
        today = os.environ.get("WC_AU_RUN_DAY") or datetime.now(ZoneInfo("Australia/Sydney")).date().isoformat()   # 夜間 run 跨午夜都用開工嗰日
    from datetime import date, timedelta
    hold_from = (date.fromisoformat(today) - timedelta(days=HOLD_DAYS)).isoformat()

    frozen = set() if frozen is None else frozen

    def hold(day, meeting_name):
        """Incomplete forward meeting: hold this and later days while recent; once past the hold
        window, exclude that meeting for good (added to ``frozen`` so later data cannot re-admit it)."""
        if day < START:
            return
        if day >= hold_from:
            blocked.add(day)
        else:
            counts["stale_incomplete_meetings"] += 1
            frozen.add(meeting_name)
    for meeting in meetings:
        day = meeting.name[:10]
        if meeting.name in frozen:
            counts["frozen_excluded_meetings"] += 1
            continue
        try:
            status = json.loads((meeting / "AU_Settlement_Status.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            status = {}
        if str(status.get("settlement_state", "")).lower() == "void":
            counts["void_meetings"] += 1
            continue
        got, source = M.collect_meeting("au", meeting, core)
        if source != "snapshot":
            if source != "excluded":
                hold(day, meeting.name)
            counts[source] += 1
            continue
        snapshot, created, cutoff = core.select_prerace_snapshot(meeting, "au")
        if not snapshot or not created or not cutoff or created >= cutoff:
            hold(day, meeting.name)
            counts["unverified_snapshot"] += 1
            continue
        result_file = core.find_existing_results_file("au", meeting)
        results = core.load_structured_results("au", Path(result_file))
        predictions = core.load_prediction_rows(snapshot, "au")
        try:
            timetable = json.loads((meeting / "Race_Start_Times.json").read_text(encoding="utf-8"))
            starts = timetable.get("races") or {}
            events = timetable.get("events") or {}
            abandoned = {int(n) for n in timetable.get("abandoned") or []}
        except (OSError, ValueError, TypeError):
            starts, events, abandoned = {}, {}, set()
        cards = {int(m.group(1)) for p in meeting.glob("* Race * Racecard.md")
                 if (m := re.search(r"Race (\d+) Racecard\.md$", p.name))}
        advertised = {int(k) for k in list(starts) + list(events) if str(k).isdigit()}
        # Union: a race that is advertised/carded but never predicted must block the day.
        expected = cards | advertised | set(predictions)
        # Every advertised race needs a result; all result runners need a placing.
        incomplete = not expected or bool((expected - abandoned) - set(results))
        missing_field = {}
        for rn in expected - abandoned:
            result = results.get(rn, {})
            scratches = set(result.get("scratched_horse_numbers") or [])
            rr = [x for x in result.get("results") or [] if x.get("horse_no") not in scratches]
            predicted = {x.get("horse_no") for x in predictions.get(rn, [])}
            actual = {x.get("horse_no") for x in rr}
            try:
                horses = json.loads((Path(snapshot) / f"Race_{rn}_Logic.json").read_text(encoding="utf-8"))["horses"]
                if not isinstance(horses, dict) or not horses:
                    raise ValueError("missing field")
                field = {int(float(h.get("horse_number") or key)) for key, h in horses.items()}
                if len(field) != len(horses) or any(n <= 0 for n in field):
                    raise ValueError("invalid field")
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                field = set()
            missing_field[rn] = field
            if not rr or any(not x.get("horse_no") or not str(x.get("placing") or "").isdigit()
                             or not 0 < int(x["placing"]) < 90 for x in rr):
                incomplete = True
            # Results never carry scratchings (0/1,252 races, 2026-11-08..12-07), and ~24% of races
            # lose late scratchings after the snapshot. Starters = result runners: every starter must be
            # in the frozen field and predicted; field horses absent from results count as scratched.
            try:
                places = sorted(int(x["placing"]) for x in rr)
            except (TypeError, ValueError, KeyError):
                places = []
            # Standard competition ranking (dead heat 1,1,3): each place is its position or a tie.
            ranks_ok = len(places) >= 2 and all(
                p == i + 1 or (i and p == places[i - 1]) for i, p in enumerate(places))
            if not field or not ranks_ok or actual - field or not predicted or actual - predicted:
                incomplete = True
        for rn, ps in predictions.items():
            if len({p.get("horse_no") for p in ps}) != len(ps):
                incomplete = True
        for rn, result in results.items():
            numbers = [x.get("horse_no") for x in result.get("results") or []]
            if len(set(numbers)) != len(numbers):
                incomplete = True
        if incomplete:
            hold(day, meeting.name)
            counts["incomplete_meetings"] += 1
            continue
        try:
            quotes = json.loads((meeting / "Odds.json").read_text(encoding="utf-8")).get("snapshots") or []
        except (OSError, ValueError, AttributeError):
            quotes = []
        verified = set()
        for rn in expected - abandoned:
            try:
                start = float(starts[str(rn)])
                if not math.isfinite(start) or start <= 0 or created.tzinfo is None or created.timestamp() >= start:
                    raise ValueError("unverified start")
            except (KeyError, TypeError, ValueError, OverflowError):
                counts["unverified_start_races"] += 1
                continue
            # Results carry no scratchings and are sometimes truncated (e.g. 18-runner race with 1 row).
            # A field horse missing from results must be unpriced at the last pre-start Sportsbet quote;
            # otherwise the whole race is dropped (never only its tail), so selection is not by placing.
            best_ts, priced = None, set()
            for q in quotes:
                try:
                    ts = datetime.fromisoformat(q["captured_at"]).timestamp()
                    race_q = (q.get("races") or {}).get(str(rn)) or {}
                    win = {int(n) for n, v in race_q.items() if str(n).isdigit() and isinstance(v, dict)
                           and isinstance(v.get("Sportsbet-FixedWin"), (int, float))
                           and math.isfinite(v["Sportsbet-FixedWin"]) and v["Sportsbet-FixedWin"] > 1}
                except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
                    continue
                # Latest pre-start quote (by timestamp, not array order) with at least one valid win price.
                if ts < start and win and (best_ts is None or ts > best_ts):
                    best_ts, priced = ts, win
            if best_ts is None:
                counts["no_prestart_quote_races"] += 1
                continue
            runners = {x.get("horse_no") for x in results.get(rn, {}).get("results") or []}
            if missing_field.get(rn, set()) - runners & priced:
                counts["priced_runner_missing_races"] += 1
                continue
            verified.add(rn)
        got = [r for r in got if r["race"] in verified]
        if {r["race"] for r in got} != verified:
            # A verified race the shared collector dropped (e.g. no valid score) must not be skipped silently.
            hold(day, meeting.name)
            counts["collector_dropped_meetings"] += 1
            continue
        snapshots[meeting.name] = Path(snapshot)
        counts["skipped_races"] += len(results) - len(got)
        races.extend(got)
    rows, excluded, bad_days = probability_rows(races, snapshots)
    for d, name in sorted(bad_days):
        hold(d, name)
    if any(r["meeting"] in frozen for r in races):
        # A meeting that just went stale must not train the mapping either: refit without it.
        races = [r for r in races if r["meeting"] not in frozen]
        rows, excluded, bad_days = probability_rows(races, snapshots)
        for d, name in sorted(bad_days):
            hold(d, name)
        if any(r["meeting"] in frozen for r in races):
            raise RuntimeError("stale exclusions did not converge")
    counts.update(excluded)
    # No later complete date may be used while an earlier date lacks results.
    first_blocked = min(blocked) if blocked else None
    rows = [r for r in rows if first_blocked is None or r["date"] < first_blocked]
    return rows, dict(counts), sorted(blocked)


def run(root, work_dir):
    from wongchoi_paths import AU_RACING, DATA_ROOT
    if Path(root).resolve() == Path(AU_RACING).resolve():
        verdict_path = Path(DATA_ROOT) / "WongChoiControl/forward_verdicts" / (EXPERIMENT + ".json")
    else:
        # Non-canonical roots (tests, research copies) must never seal the official verdict.
        verdict_path = Path(work_dir) / (EXPERIMENT + ".nonofficial-verdict.json")
    status_path = Path(work_dir) / "au-fit-calibration-forward-status.json"
    if verdict_path.exists():
        payload = json.loads(verdict_path.read_text(encoding="utf-8"))
    else:
        frozen_path = verdict_path.with_name(EXPERIMENT + ".frozen-exclusions.json")
        try:
            loaded = json.loads(frozen_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            loaded = []
        # Any other read/format error must stop the run: an empty list would re-admit frozen meetings.
        if not isinstance(loaded, list) or not all(isinstance(x, str) for x in loaded):
            raise ValueError(f"{frozen_path.name}: not a list of meeting names")
        frozen = set(loaded)
        before = set(frozen)
        rows, counts, blocked = collect(Path(root), frozen=frozen)
        if frozen != before:
            frozen_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = frozen_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(sorted(frozen), ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(tmp, frozen_path)
        days = sorted({r["date"] for r in rows})
        n = sum(r["tagged"] for r in rows)
        ready = len(days) >= TARGET_DAYS and n >= TARGET_HORSES
        payload = {"experiment": EXPERIMENT, "races_collected": n, "race_days": len(days),
                   "target_races": TARGET_HORSES, "ready": False, "excluded": counts,
                   "blocked_days": blocked, "state": "collecting"}
        if ready:
            evaluation = evaluate(rows)
            payload.update(ready=True, state="evaluated", evaluation=evaluation)
            verdict_path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=verdict_path.parent, prefix=".fit-verdict-")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    json.dump(payload, fh, ensure_ascii=False, indent=1)
                    fh.flush()
                    os.fsync(fh.fileno())
                try:
                    os.link(tmp, verdict_path)
                except FileExistsError:
                    payload = json.loads(verdict_path.read_text(encoding="utf-8"))
            finally:
                os.unlink(tmp)
    status_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=status_path.parent, prefix=".fit-status-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=1)
        os.replace(tmp, status_path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    return payload


def main():
    from wongchoi_paths import AU_RACING
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", default=str(AU_RACING))
    ap.add_argument("--work-dir", required=True)
    args = ap.parse_args()
    result = run(Path(args.data_root), Path(args.work_dir))
    print(json.dumps({k: v for k, v in result.items() if k != "evaluation"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
