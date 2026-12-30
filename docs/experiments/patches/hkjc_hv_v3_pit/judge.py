"""Local-only, fixed-direction I499 adjudication. Prices never enter replay or blending."""

import argparse
import csv
import hashlib
import json
import math
import os
from pathlib import Path
import sys
import tempfile
from collections import Counter

import pandas as pd

HERE = Path(__file__).resolve().parent
REPO = Path(os.environ.get("WC_REPO_ROOT") or HERE.parents[3])
sys.path.insert(0, str(REPO / "docs/experiments/patches/hkjc_hv_v3_pit"))
import replay

replay.paths(REPO)
sys.path.insert(0, str(REPO / ".agents/skills/shared_racing/scripts"))
import colab_replay
import market_ruler
from hkjc_racing_engine import model_blend
from hkjc_racing_engine.venue_names import canonical_venue
from hkjc_replay_compare_v5 import season

# The two frozen dev-only files include the complete roster and strictly causal
# F2 test probabilities joined to meeting/race/number by EXP-20261228-02.
PARTS = (
    "5f13ffcc43011a6942dfa70a736e12f39fce474e1ca7173b7e1505d675773e17",
    "642a421b090906464fd4d0a6824157733781d66c6136efdb16d7f17006bbdf14",
)


def read_reference(directory):
    races = {}
    for i, sha in enumerate(PARTS):
        path = directory / f"hkjc_refit_{i}.csv"
        if hashlib.sha256(path.read_bytes()).hexdigest() != sha:
            raise ValueError(f"frozen roster/F2 digest mismatch: {path}")
        with path.open() as src:
            for r in csv.DictReader(src):
                day = replay.dev(r["date"])
                key = (r["meeting"], int(r["race"]))
                if day != key[0][:10]:
                    raise ValueError(f"reference date mismatch: {key}")
                field = races.setdefault(key, {})
                n = int(r["n"])
                if n in field:
                    raise ValueError(f"duplicate reference runner: {key} #{n}")
                pos = int(r["pos"])
                field[n] = (None if pos == 99 else pos, float(r["tabicl_p"]) if r["tabicl_p"] else None)
    return races


def pair(row, field, params):
    day = replay.dev(row["date"])
    hs = row["horses"]
    nums = [h["n"] for h in hs]
    if (
        day != row["meeting"][:10]
        or row["venue"] != canonical_venue(row["meeting"][11:])
        or len(set(nums)) != len(nums)
        or set(nums) != set(field)
        or any(h["pos"] != field[h["n"]][0] for h in hs)
    ):
        raise ValueError(f"date, venue, runner or placing mismatch: {row['meeting']} R{row['race']}")
    blended = season(day) > 2020
    prob = {n: field[n][1] for n in nums}
    if blended and any(p is None or not math.isfinite(p) or not 0 <= p <= 1 for p in prob.values()):
        raise ValueError("missing or invalid F2 test probability")
    output = {}
    for profile in ("v3", "legacy"):
        raw = {h["n"]: h[profile] for h in hs}
        pre_trial = {h["n"]: raw[h["n"]] - h["trial"] for h in hs}
        if not all(math.isfinite(v) for v in [*raw.values(), *pre_trial.values()]):
            raise ValueError("invalid replay score")
        delta = model_blend.deltas(pre_trial, prob, params) if blended else {}
        for base in ("engine", "blend"):
            scores = {n: round(v + round(delta[n], 4), 4) if base == "blend" and blended else v for n, v in raw.items()}
            output[base, profile] = dict(
                date=day,
                meeting=row["meeting"],
                race=row["race"],
                venue=row["venue"],
                engine=row["engine"],
                picks=sorted(nums, key=lambda n: (-scores[n], n)),
                horses=[dict(n=n, raw=scores[n], pos=field[n][0]) for n in nums],
            )
    return output


PRECISION_LOSS = "due to precision loss"
# 官方賽果 WXNR，冇賽前退出時間證據（I531）：兩臂、所有尺都唔計，見結果之前寫低。
EXCLUDED = {("2021-10-20_HappyValley", 3), ("2022-02-12_ShaTin", 5)}


def routes(rank, market):
    pair = market["paired"]
    gap = pair["gap_change"]["dll_per_race"]
    # 精度警告（BFGS precision loss）同正式市場尺一樣只作提示、照列入報告；其他不收斂照停。
    if gap is None or not math.isfinite(gap) or market["mismatched_races"] or any(PRECISION_LOSS not in str(m) for m in market["fit_failures"]):
        raise ValueError("incomplete market comparison")
    return dict(
        catch_market=rank["verdict"] == "PASS" and gap <= 0,
        beat_market=pair["verdict"] == "PASS" and rank["dlogloss"][1] <= 0 and rank["guardrails"]["passed"],
    )


def prepare(scores, reference, counts, stamp, outputs):
    seen = set()
    movement, trial_moved = Counter(), Counter()
    observed_surface = 0
    resource = model_blend.FROZEN_PATH.relative_to(REPO).as_posix()
    params = json.loads(colab_replay.colab_job.git(REPO, "show", f"{replay.ENGINE_COMMIT}:{resource}"))
    for line in scores:
        row = json.loads(line)
        key = row["meeting"], row["race"]
        if (
            key in seen
            or key not in reference
            or row["engine"] != stamp
            or row["pit"] != replay.PRIORS_SHA
            or not counts.get(row["date"])
            or row["prior_rows"] != counts[row["date"]]
        ):
            raise ValueError(f"duplicate, unexpected or unverified replay: {key}")
        seen.add(key)
        count = row["surface_observed"]
        if type(count) is not int or not 0 <= count <= len(row["horses"]) or (count and row["venue"] != "跑馬地"):
            raise ValueError(f"invalid V3 surface coverage: {key}")
        arms = pair(row, reference[key], params)
        for base in ("engine", "blend"):
            a, b = (arms[base, p] for p in ("v3", "legacy"))
            changed = sum(x["raw"] != y["raw"] for x, y in zip(a["horses"], b["horses"]))
            if changed and row["venue"] != "跑馬地":
                raise ValueError(f"unexpected change outside Happy Valley: {key}")
            if season(row["date"]) > 2020 and changed and key not in EXCLUDED:
                movement[base] += changed
        if key in EXCLUDED:  # identity and completeness still checked above; no evidence taken from it
            continue
        if season(row["date"]) > 2020:
            observed_surface += count
        trial_moved[season(row["date"])] += sum(h["trial"] != 0 for h in row["horses"])
        for name, arm in arms.items():
            outputs[name].write(json.dumps(arm, ensure_ascii=False, allow_nan=False) + "\n")
    if seen != set(reference) or not observed_surface or not all(movement[b] for b in ("engine", "blend")):
        raise ValueError("incomplete four-season roster or no score change in test seasons")
    if any(not trial_moved[y] for y in {season(meeting[:10]) for meeting, _ in reference}):
        raise ValueError("no trial score in a season: replay did not use the complete trial table")
    return dict(movement)


def judge(scores, frozen, pit_path):
    reference = read_reference(frozen)
    if hashlib.sha256(pit_path.read_bytes()).hexdigest() != replay.PIT_SHA:
        raise ValueError("wrong local dev result source")
    pit = pd.read_csv(pit_path, usecols=["Date", "Venue", "RaceNo", "Rank", "Odds"])
    odds = market_ruler.index_hkjc_odds(pit)
    days = {mt[:10] for mt, rn in reference}
    counts = {d: int((pit.Date < d).sum()) for d in days}
    from contextlib import ExitStack

    with tempfile.TemporaryDirectory() as temp:
        paths = {(base, p): Path(temp) / f"{base}-{p}.jsonl" for base in ("engine", "blend") for p in ("v3", "legacy")}
        with ExitStack() as ctx, scores.open() as stream:
            opened = {key: ctx.enter_context(path.open("w")) for key, path in paths.items()}
            movement = prepare(stream, reference, counts, replay.TRANSPORT_ENGINE, opened)
        report = dict(changed_scored_runners=movement, races=len(set(reference) - EXCLUDED), excluded=len(set(reference) & EXCLUDED), days=len(days))
        for base in ("blend", "engine"):
            a, b = paths[base, "v3"], paths[base, "legacy"]
            rank = colab_replay.evaluate_dev_ruler(a, b, platform="hkjc", dev_dates=days, nnull=200)
            market = market_ruler.evaluate(
                market_ruler.load_hkjc(a, odds=odds),
                market_ruler.load_hkjc(b, odds=odds),
                score_window=market_ruler.HKJC_WINDOWS["dev"],
            )
            report[base] = dict(ranking=rank, market=market, routes=routes(rank, market))
    return report


def verdict(passed, warned):
    if passed and warned:  # 登記寫明：有警告兼過關，未用另一起點重擬核對之前唔准出正面判決
        return "判決：暫未有結論（待重擬核對）"
    return "判決：" + ("值得再驗（回退 V2）" if passed else "REJECT（dev 證據唔支持回退 V2）")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("scores", "frozen", "pit"):
        p.add_argument(name, type=Path)
    args = p.parse_args()
    result = judge(args.scores, args.frozen, args.pit)
    print(json.dumps(result, ensure_ascii=False, allow_nan=False))
    warned = sum(len(result[b]["market"]["fit_failures"]) for b in ("blend", "engine"))
    print(f"市場尺數值精度警告：{warned} 次")
    print(verdict(any(result["blend"]["routes"].values()), warned))
