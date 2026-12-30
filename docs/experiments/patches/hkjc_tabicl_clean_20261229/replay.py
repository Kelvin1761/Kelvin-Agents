"""Replay the registered dev universe with the real scorer, on isolated dev-only dependencies."""

import argparse
import contextlib
import io
import json
import os
import re
import shutil
import tempfile
from pathlib import Path

BASE_SHA = "72c74c745ffd8963f0970226d22b0171c77cddaeb5399b053bf8918e740c6ec6"

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--corpus", type=Path, required=True, help="verified pack2 corpus")
    p.add_argument("--history", type=Path, required=True, help="rebuild.py history products")
    p.add_argument("--original-pit", type=Path, help="original dev PIT for the registered control")
    p.add_argument("--base", type=Path, required=True, help="registered dev base.jsonl")
    p.add_argument("--since", default="2020-09-01")
    p.add_argument("--until", default="2024-07-31")
    p.add_argument("--race", type=int, help="single-day smoke test only")
    p.add_argument("--out", type=Path, required=True)
    p.add_argument(
        "--pit-only-control", action="store_true", help="use original PIT, same corrected market and engine"
    )
    a = p.parse_args()
    # Bind paths BEFORE importing engine code; several dependencies capture roots on import.
    root = a.corpus.resolve() / "hk_dev_racing"
    for flag in ("WC_HKJC_FREEZE_STATS_TO", "WC_HKJC_SHADOW"):
        if os.environ.get(flag):
            raise ValueError(f"unexpected live environment: {flag}")
    os.environ.update(
        WONGCHOI_HK_DATA_ROOT=str(root),
        WONGCHOI_DATA_ROOT=str(a.corpus.resolve()),
        WC_HKJC_STATS_ROOT=str(root / "HKJC_Race_Results_Database/comprehensive_stats"),
        WONGCHOI_CONTROL_STATE_ROOT=str(a.history.resolve()),
        WC_HKJC_LIVE_CARD="0",
        WC_DISABLE_POST_SUCCESS_DEPLOY="1",
        WC_HKJC_MODEL_BLEND="0",
        WC_DISABLE_HKJC_PROFILE_ENRICH="1",
    )
    from rebuild import (
        CLEAN_VERSION,
        DATA,
        FROZEN,
        dev,
        digest,
        result_labels,
        no_duplicates,
        _parse_racecard_meta,
    )
    from shared_wong_choi.learning_racing_time import hkjc_card_identity
    from hkjc_tabicl_features import engine_values
    from hkjc_racing_engine import market_history, draw_style
    from engine_fingerprint import local
    import hkjc_auto_orchestrator as orch
    import hkjc_history_replay_profile as profiles
    import hkjc_history_replay_pit as rp
    import hkjc_eval_harness as harness
    import pit_backtest
    import pandas as pd

    columns = json.loads(FROZEN.read_text())["training_columns"]
    if dev(a.since) > dev(a.until) or (a.race and a.since != a.until):
        raise ValueError("invalid dev range")
    with (a.corpus.parent / "manifest.json").open() as stream:
        manifest = json.load(stream)
    if (manifest["platform"], manifest["dev_start"], manifest["dev_end"]) != (
        "hkjc",
        "2020-09-01",
        "2024-07-31",
    ):
        raise ValueError("not the HKJC dev pack")
    pit_path = (
        (a.original_pit or DATA / "pit_rows_dev.csv.gz")
        if a.pit_only_control
        else a.history / "pit_rows_dev.csv.gz"
    )
    pit = pd.read_csv(pit_path)
    if pit.Date.max() > "2024-07-31":
        raise ValueError("PIT dates outside dev")
    market_path = a.history / "market_complete.json"
    table = market_history.load_table(market_path)
    if table["version"] != 2 or table["last_date"] > "2024-07-31":
        raise ValueError("incorrect market source")
    style_path = (root / "HKJC_Sections/run_style.json" if a.pit_only_control
                  else a.history.parent / "auxiliary/run_style_complete.json")
    style = draw_style.load_table(style_path)
    style_days = set() if a.pit_only_control else rp.GAP_DAYS
    if not style or set(style.get("recovered_days", [])) != style_days:
        raise ValueError("incorrect run style source")
    profiles.ARCHIVE = root / "parsed/horses.jsonl.gz"
    rp.load_all_rows_extended = lambda: pit
    profiles.install()
    stamp = {
        "engine": local(),
        "feature_version": CLEAN_VERSION,
        "market": digest(market_path),
        "run_style": digest(style_path),
        "pit": digest(pit_path),
        "base": digest(a.base),
    }
    if stamp["base"] != BASE_SHA:
        raise ValueError("base is not the registered dev replay")
    last = None
    count = 0
    with tempfile.TemporaryDirectory(dir=a.out.parent) as stage:
        temp = Path(stage)
        with (temp / "replay.jsonl").open("x") as out, a.base.open() as base:
            for race in map(json.loads, base):
                day = dev(race["date"])
                rn = race["race"]
                if not (a.since <= day <= a.until) or a.race and a.race != rn:
                    continue
                if sum(0 < (h["pos"] or 99) <= 3 for h in race["horses"]) < 3:
                    continue
                meeting = race["meeting"]
                if not re.fullmatch(re.escape(day) + "_(HappyValley|ShaTin)", meeting):
                    raise ValueError("meeting identity mismatch")
                if day != last:
                    pit_backtest.inject_as_of(pit, day)
                    pit_backtest.require_point_in_time_priors(day)
                    last = day
                    print("verified PIT priors", day, flush=True)
                    print(day, flush=True)
                    official = json.loads(
                        (root / "_research_old_season_results" / (day + ".json")).read_text(),
                        object_pairs_hook=no_duplicates,
                    )
                src = a.corpus / "replay" / meeting
                md = temp / meeting
                md.mkdir(exist_ok=True)
                fp = md / f"Race_{rn}_Logic.json"
                for name in [
                    fp.name,
                    *(f"{day[5:]} Race {rn} {s}.md" for s in ("排位表", "賽績", "Facts")),
                ]:
                    shutil.copyfile(src / name, md / name)
                card_path = md / f"{day[5:]} Race {rn} 排位表.md"
                card_sha = digest(card_path)
                _, text = hkjc_card_identity(card_path.read_bytes(), meeting, rn)
                _, entries = _parse_racecard_meta(text)
                card = {int(k): row for k, row in entries.items() if k.isdigit()}
                labels = result_labels(official[str(rn)], card, race)
                starters = {str(n) for n, row in labels.items() if row[1]}
                logic = json.loads(fp.read_text())
                analysis = logic["race_analysis"]
                if analysis.get("race_date") not in (None, "", day):
                    raise ValueError("conflicting Logic date")
                analysis["race_date"] = day
                if {int(n) for n in logic["horses"]} != set(labels):
                    raise ValueError("unexpected replay roster")
                if len(starters) != len(labels):
                    logic["horses"] = {n: h for n, h in logic["horses"].items() if n in starters}
                    blocks = re.split(r"(?=^馬號: )", text, flags=re.M)
                    card_path.write_text(
                        blocks[0]
                        + "".join(b for b in blocks[1:] if b.splitlines()[0][4:].strip() in starters)
                    )
                instance = orch.HKJCAutoOrchestrator(
                    md, trust_legacy_formline_facts=day < harness.FORMLINE_CUTOFF_PROOF_SINCE
                )
                with contextlib.redirect_stdout(io.StringIO()):
                    scored = instance.score_logic_data(fp, logic)
                if not scored or set(scored["horses"]) != starters:
                    raise ValueError(f"failed scoring {meeting} R{rn}")
                proof = scored.get("clean_tabicl_source", {})
                if (
                    proof.get("engine") != stamp["engine"]
                    or proof.get("market_version") != 2
                    or set(proof.get("recovered_days", [])) != rp.GAP_DAYS
                    or set(proof.get("style_recovered_days", [])) != style_days
                ):
                    raise ValueError(
                        f"engine and replay provenance disagree: expected {stamp['engine']} / v2 / {sorted(rp.GAP_DAYS)}, saw {proof}"
                    )
                if a.race:
                    print("verified scorer", meeting, rn, flush=True)
                horses = []
                for n, h in scored["horses"].items():
                    hid = card[int(n)]["hkjc_horse_id"]
                    if h.get("hkjc_horse_id") != hid:
                        raise ValueError(f"wrong engine identity {meeting} R{rn} #{n}")
                    auto = h["python_auto"]
                    values = engine_values(auto, columns, clean=True)
                    # Blend fits use the pre-trial engine score; trial is applied at full strength.
                    horses.append(
                        dict(
                            n=int(n),
                            id=hid,
                            **values,
                            blend_raw=auto["ability_score_raw"] - float(auto.get("trial_score_delta") or 0),
                            pos=labels[int(n)][0],
                        )
                    )
                out.write(
                    json.dumps(
                        dict(
                            **stamp,
                            date=day,
                            meeting=meeting,
                            number=rn,
                            card_sha256=card_sha,
                            horses=horses,
                        ),
                        ensure_ascii=False,
                        allow_nan=False,
                    )
                    + "\n"
                )
                count += 1
                shutil.rmtree(md)
                if a.race:
                    break
        if not count:
            raise ValueError("no eligible dev race")
        if a.out.exists():
            if digest(a.out) != digest(temp / "replay.jsonl"):
                raise ValueError("replay differs from existing output")
        else:
            os.link(temp / "replay.jsonl", a.out)
    print(count, "races", stamp, flush=True)


if __name__ == "__main__":
    main()
