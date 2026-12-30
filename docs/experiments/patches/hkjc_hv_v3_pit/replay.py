"""Paired dev replay, using the production scorer and the same daily PIT on both calls."""

import argparse
import contextlib
import gzip
import hashlib
import io
import json
import math
import os
from pathlib import Path
import shutil
import sys
import tempfile
from unittest.mock import patch

ENGINE_COMMIT = "2f6a2f7b5753f4c4172a67ad13823894b19bb4b9"
TRANSPORT_ENGINE = "68e858e949d4"  # pinned Colab bundle after static comment removal
START, END = "2020-09-01", "2024-07-31"
PIT_COLUMNS = ["Date", "SeasonTag", "RaceNo", "Horse", "HorseID", "Jockey", "Trainer", "Distance", "Win", "Place"]
PIT_SHA = "6a0fe4cb867e494968dd9f88022230c2db4deaca29b4aa9af0551ea8646e28da"


PRIORS_SHA = "62448cee6fcac6cddf58ba6f3e77ddc04dae3ebe62bf347caade38625467ef86"
TRIALS_SHA = "f555eee686dee8d0cd8f0757dd25e212002d362af4e840f360c4a4ad023071e0"  # dev trial cards with finishing order
HORSE_PARTS = {
    "horses.part00.jsonl": "141b0143b6cdd85fa999cfe5db499f75b2b85ef45d5a6c422bc33994d381c05b",
    "horses.part01.jsonl": "bbe1c5fe29fe735b5f40cacc901b9ea07fff60965eec3c8d64627532d77c4893",
    "horses.part02.jsonl": "823c2b650b50c284bf80edf0d72b15e8123bf51dbe450a82c7d866acf4afa991",
}


def dev(day):
    from datetime import date

    if date.fromisoformat(day).isoformat() != day or not START <= day <= END:
        raise ValueError(f"race date outside dev: {day}")
    return day


def paths(repo):
    hk = repo / ".agents/skills/hkjc_racing"
    sys.path[:0] = [
        str(repo),
        str(repo / ".agents/scripts"),
        str(hk / "hkjc_reflector/scripts"),
        str(hk / "hkjc_wong_choi_auto/scripts"),
        str(repo / ".agents/skills/shared_racing"),
    ]


@contextlib.contextmanager
def legacy_arm():
    from hkjc_racing_engine._leaves import LeafScores

    current = LeafScores._race_shape_context_score

    def legacy(engine, features):
        # Only the V3 branch in this leaf checks HV. Preserve the real venue for
        # every other component, including distance suitability and whole-field caps.
        with patch.object(engine, "_is_happy_valley_context", lambda: False):
            return current(engine, features)

    with patch.object(LeafScores, "_race_shape_context_score", legacy):
        yield


def score(orch, file, logic):
    with contextlib.redirect_stdout(io.StringIO()):
        scored = orch.score_logic_data(file, logic)
    if not scored or scored["horses"].keys() != logic["horses"].keys():
        raise ValueError(f"incomplete scoring: {file}")
    return {int(n): h["python_auto"] for n, h in scored["horses"].items()}


def require_history(hk, dates):
    # The production performance-figure and guest-jockey leaves also read these
    # result files directly. A PIT frame alone does not reconstruct those leaves.
    actual = {f.stem for f in (hk / "_research_old_season_results").glob("*.json")}
    expected = set(dates)
    if actual != expected or not expected:
        raise ValueError(
            f"daily result files disagree with PIT history: {len(expected - actual)} missing, "
            f"{len(actual - expected)} unexpected"
        )


def install_trials(path):
    """Serve the complete trial table without touching the shared corpus copy (old six-column rows)."""
    from hkjc_racing_engine import barrier_trial

    if hashlib.sha256(path.read_bytes()).hexdigest() != TRIALS_SHA:
        raise ValueError("unverified trial table")
    table = barrier_trial.load_table(path)
    if not table or any(r[0] > END for rows in table["trials"].values() for r in rows):
        raise ValueError("unusable trial table")
    barrier_trial.load_table = lambda path=None: table


def run(repo, corpus, pit_file, horses, output, since, until, race_no=None, trials=None):
    import pandas as pd

    if dev(since) > dev(until) or (race_no is not None and (race_no < 1 or since != until)):
        raise ValueError("invalid dev range")
    paths(repo)
    hk = corpus / "hk_dev_racing"
    os.environ.update(
        WONGCHOI_DATA_ROOT=str(corpus),
        WONGCHOI_HK_DATA_ROOT=str(hk),
        WC_HKJC_STATS_ROOT=str(hk / "HKJC_Race_Results_Database/comprehensive_stats"),
        WC_HKJC_LIVE_CARD="0",
        WC_HKJC_MODEL_BLEND="0",
        WC_DISABLE_POST_SUCCESS_DEPLOY="1",
        WC_DISABLE_HKJC_PROFILE_ENRICH="1",
    )
    import hkjc_eval_harness as harness
    import engine_fingerprint
    import hkjc_history_replay_profile as profiles
    import hkjc_history_replay_pit as historical
    import pit_backtest
    import rescore_backtest as results
    from hkjc_auto_orchestrator import HKJCAutoOrchestrator
    from hkjc_racing_engine.venue_names import canonical_venue

    install_trials(trials or pit_file.with_name("trials.json"))
    if hashlib.sha256(pit_file.read_bytes()).hexdigest() != PRIORS_SHA:
        raise ValueError("unverified daily PIT input")
    pit = pd.read_csv(pit_file, usecols=PIT_COLUMNS)
    if pit.empty or pit.Date.min() < "2019-09-01" or pit.Date.max() > END or pit.Date.min() >= START:
        raise ValueError("invalid PIT history or missing warm-up")
    require_history(hk, pit.Date)
    if pit.duplicated(["Date", "RaceNo", "Horse"]).any():
        raise ValueError("duplicate PIT runner")
    profiles.ARCHIVE = horses
    historical.load_all_rows_extended = lambda: pit
    profiles.install()
    stamp = dict(engine=engine_fingerprint.local(repo), pit=PRIORS_SHA)
    if stamp["engine"] != TRANSPORT_ENGINE:
        raise ValueError("wrong engine bundle for registered replay")
    meetings = harness.discover_meetings(corpus / "replay", since, until)
    with tempfile.TemporaryDirectory(dir=output.parent) as stage, pit_backtest.preserved_priors():
        target = Path(stage) / "scores.jsonl"
        count = 0
        with target.open("w", encoding="utf-8") as out:
            for md in meetings:
                day, venue = md.name.split("_")
                before = pit_backtest.inject_as_of(pit, day)
                pit_backtest.require_point_in_time_priors(day)
                actual = results.load_results(results.find_results_json(md))
                for fp in sorted(md.glob("Race_*_Logic.json"), key=results.race_num_from_path):
                    rn = results.race_num_from_path(fp)
                    if race_no and rn != race_no:
                        continue
                    if rn not in actual:
                        raise ValueError(f"missing result: {fp}")
                    logic = json.loads(fp.read_text())
                    ctx = results.resolve_meeting_context(logic, md)
                    if int(ctx["race_number"]) != rn:
                        raise ValueError(f"conflicting card identity: {fp}")
                    orch = HKJCAutoOrchestrator(
                        md, trust_legacy_formline_facts=day < harness.FORMLINE_CUTOFF_PROOF_SINCE
                    )
                    current = score(orch, fp, logic)
                    with legacy_arm():
                        legacy = score(orch, fp, logic)
                    if not set(actual[rn]) <= set(current):
                        raise ValueError(f"result has unknown runner: {fp}")
                    field = []
                    observed_surface = 0
                    for n, on in current.items():
                        off = legacy[n]
                        detail = on.get("race_shape_detail") or {}
                        if detail.get("live_profile") == "v3_surface":
                            if (off.get("race_shape_detail") or {}).get("live_profile") != "legacy_v2":
                                raise ValueError(f"legacy leaf did not run: {fp} #{n}")
                            surface = detail["surface_performance"]
                            if surface["effective_n"] > 0 and surface["score"] != 60:
                                observed_surface += 1
                        raw, old = (float(a["ability_score_raw"]) for a in (on, off))
                        trial, old_trial = (float(a.get("trial_score_delta") or 0) for a in (on, off))
                        if trial != old_trial or not all(map(math.isfinite, (raw, old, trial))):
                            raise ValueError(f"invalid score: {fp} #{n}")
                        if venue == "ShaTin" and raw != old:
                            raise ValueError(f"unexpected Sha Tin change: {fp} #{n}")
                        field.append(dict(n=n, pos=actual[rn].get(n), v3=raw, legacy=old, trial=trial))
                    out.write(
                        json.dumps(
                            dict(
                                **stamp,
                                date=day,
                                meeting=md.name,
                                race=rn,
                                prior_rows=before,
                                venue=canonical_venue(venue),
                                surface_observed=observed_surface,
                                horses=field,
                            ),
                            allow_nan=False,
                        )
                        + "\n"
                    )
                    count += 1
                print(f"{md.name}: {before} prior rows, {count} paired races", flush=True)
        if not count:
            raise ValueError("no paired races")
        os.replace(target, output)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--content", type=Path, default=Path("/content"))
    p.add_argument("--repo", type=Path)
    p.add_argument("--corpus", type=Path)
    p.add_argument("--out", type=Path)
    p.add_argument("--since", default=START)
    p.add_argument("--until", default=END)
    p.add_argument("--race", type=int)
    p.add_argument("-f", help=argparse.SUPPRESS)  # Jupyter kernel file
    a = p.parse_args()
    root = a.content.resolve()
    with tempfile.TemporaryDirectory(dir=root) as temp:
        horses = Path(temp) / "horses.jsonl.gz"
        with gzip.open(horses, "wb") as out:
            for part, expected in HORSE_PARTS.items():
                if hashlib.sha256((root / part).read_bytes()).hexdigest() != expected:
                    raise ValueError(f"profile part mismatch: {part}")
                with (root / part).open("rb") as src:
                    shutil.copyfileobj(src, out)
        os.environ["WONGCHOI_CONTROL_STATE_ROOT"] = temp
        run(
            a.repo or root / "repo",
            a.corpus or root / "corpus",
            root / "priors.csv",
            horses,
            a.out or root / "hv-paired.jsonl",
            a.since,
            a.until,
            a.race,
        )


if __name__ == "__main__":
    main()
