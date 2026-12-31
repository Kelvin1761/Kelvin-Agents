"""K252 第九輪，量度前固定判決。2026-11-11 至 11-30，dev.csv 原比較嘅
20,847 條已結算線、18 個悉尼賽日。沿用 MS2，只換底，整場退舊照入分母。
賽前重砌 p_official 減 p_final 嘅 pooled log-loss ≤ −0.0003，而且至少一半
賽日係負先可試上線，否則開關維持 0。CI 按賽日重抽。唔擬合、唔揀日期。
"""
import argparse
from collections import Counter, defaultdict
from datetime import datetime, timedelta
import csv
import json
import os
from pathlib import Path
import sys

import numpy as np

REPO = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(REPO), str(REPO / ".agents/skills/nba"),
                str(Path(__file__).resolve().parents[1] / "nba_mix_20261226")]
import mix_data
from mix_blend import loss
from nba_daily_auto.nba_ou_sgm_ladbrokes import _sealed
from nba_engine import model, new_base
from nba_engine.legs import build_legs
import nba_new_base_features as features
from nba_schedule import history_cutoff_day
from wongchoi_paths import prediction_snapshot_dir

MAX_DELTA = -0.0003


def eligible(delta, daily):
    return len(daily) > 0 and delta <= MAX_DELTA and sum(d < 0 for d in daily) * 2 >= len(daily)


def snapshot(analysis, day, at):
    directory = prediction_snapshot_dir(analysis / f"{day} NBA Analysis")
    stamp = mix_data.stamp(at, "decision_at").astimezone(mix_data.SYDNEY)
    matches = []
    for path in directory.glob(stamp.strftime("%Y%m%d-") + "*"):
        if path.name > stamp.strftime("%Y%m%d-%H%M%S-%f"):
            continue
        manifest = json.loads((path / "manifest.json").read_bytes())
        if (manifest.get("target_date"), manifest.get("created_at"), manifest.get("snapshot_role")) == (day, at, "production"):
            matches.append((path, manifest))
    if len(matches) != 1:
        raise ValueError(f"{day} {at}: expected one sealed production snapshot, found {len(matches)}")
    return matches[0]


def score_game(path, manifest, tag, teams):
    entries = {f["name"]: f for f in manifest["files"]}
    if tag not in manifest["game_tags"] or len(entries) != len(manifest["files"]):
        raise ValueError(f"{path.name} invalid game or duplicate files")
    odds = _sealed(path, entries, f"Sportsbet_Odds_{tag}.json")
    package = _sealed(path, entries, f"nba_game_data_{tag}.json")
    mix_data._gate(manifest["target_date"], odds["event_start_time"], "dev", path)
    if mix_data.stamp(manifest["created_at"], "decision") >= mix_data.stamp(odds["event_start_time"], "tip"):
        raise ValueError(f"{tag}: decision at or after tip")
    meta = package["meta"]
    day = history_cutoff_day(meta["date"])
    cutoff = (day - timedelta(days=1)).strftime("%m/%d/%Y")
    if (meta.get("season_phase") not in ("REGULAR_SEASON", "EARLY_REGULAR") or
            meta.get("history_date_to") != cutoff or meta.get("roster_season") != "2026-27" or
            day != history_cutoff_day(odds["event_start_time"])):
        raise ValueError(f"{tag}: snapshot season/date mismatch")
    game = {"season": {"type": 2}, **{s: {"abbreviation": t, "id": teams[t]}
                                     for s, t in (("away", odds["away_team"]), ("home", odds["home_team"]))}}
    package["new_base"] = features.game_context("2026-27", cutoff, day, game, package["players"], offline=True)
    legs, _ = build_legs(odds, package, whole_game_base=True)
    if len({leg.p_new_base is not None for leg in legs}) != 1:
        raise ValueError(f"{tag}: missing or mixed game features")
    return {(leg.team, leg.player, leg.stat, leg.line): leg for leg in legs}


def dev_probability(leg, verified_legacy):
    """11 月舊 package 冇齊 M3 context；呢批線嘅 M3 資格同舊機率由 load_legs 核對。"""
    if leg.p_new_base is None:
        return verified_legacy, "legacy", leg.official_reason
    return model.ms2_prob(leg.stat, leg.price, leg.p_new_base), "new_base", None


def measure(path, analysis, out):
    if not new_base.enabled():
        raise ValueError("enable the trial for this offline process")
    data, counts = mix_data.load_legs([(path, "dev")])
    data = mix_data.take(data, (data["date"] >= "2026-11-11") & (data["outcome"] != "void"))
    days = sorted(set(data["date"]))
    if (len(data["date"]), len(days)) != (20847, 18):
        raise ValueError("dev cohort changed")
    _, _, teams, _ = features.load_prior()
    # load_legs 核對、排序後嘅逐線資料；同一場所有有計分盤口嘅人都喺 build_legs 做完整性檢查。
    p = np.empty(len(data["date"]))
    provenance = [None] * len(p)
    sources, games, reasons = Counter(), Counter(), Counter()
    by_game = defaultdict(list)
    for i, key in enumerate(zip(data["date"], data["decision_at"], data["game"])):
        by_game[key].append(i)
    for (day, decision, tag), indices in by_game.items():
        at = datetime.fromtimestamp(float(decision), mix_data.SYDNEY).isoformat()
        directory, manifest = snapshot(analysis, day, at)
        legs = score_game(directory, manifest, tag, teams)
        for i in indices:
            leg = legs[data["team"][i], data["player"][i], data["stat"][i], data["line"][i]]
            if abs(leg.price - data["price"][i]) > 1e-9:
                raise ValueError(f"{day} {tag}: archived price mismatch")
            p[i], source, reason = dev_probability(leg, data["p_ms4"][i])
            provenance[i] = (directory.name, source, reason)
            sources[source] += 1
            if reason:
                reasons[reason] += 1
        games[source] += 1
        print(day, tag, len(indices), source, flush=True)
    oracle = [model.ms2_prob(s, price, v) for s, price, v in zip(data["stat"], data["price"], data["p_new"])]
    curves = {k: loss(np.asarray(v), data["y"]) for k, v in
              (("legacy", data["p_ms4"]), ("pregame", p), ("original_inputs", oracle), ("market_raw", 1 / data["price"]))}
    delta = curves["pregame"] - curves["legacy"]
    daily = {d: float(np.mean(delta[data["date"] == d])) for d in days}
    comparisons = {f"{a}_minus_{b}": mix_data.boot(data["date"], curves[a] - curves[b])
                   for a, b in (("pregame", "legacy"), ("original_inputs", "legacy"), ("pregame", "market_raw"),
                                ("original_inputs", "market_raw"), ("legacy", "market_raw"))}
    result = {"input_sha256": mix_data.sha(path), "counts_full_dev": counts, "model": new_base.load_model().model_id,
              "n": len(p), "days": len(days), "source_lines": sources, "source_games": games, "fallback_reasons": reasons,
              "fallback_fraction": sources["legacy"] / len(p), "daily_delta": daily, "negative_days": sum(d < 0 for d in daily.values()),
              "mean_logloss": {k: float(v.mean()) for k, v in curves.items()}, "comparisons": comparisons,
              "eligible": eligible(comparisons["pregame_minus_legacy"]["delta"], daily.values())}
    with out.with_name(out.stem + "-lines.csv").open("w", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow([*mix_data.KEY, "snapshot", "source", "reason", "outcome", "price", "p_final", "p_official",
                         "p_original_inputs", "logloss_delta"])
        for i in range(len(p)):
            writer.writerow([*(data[k][i] for k in mix_data.KEY), *provenance[i], data["outcome"][i],
                             data["price"][i], data["p_ms4"][i], p[i], oracle[i], delta[i]])
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(out.read_text())


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("dev_csv", type=Path)
    ap.add_argument("analysis", type=Path)
    ap.add_argument("out", type=Path)
    a = ap.parse_args()
    os.environ[new_base.ENV] = "1"   # 只限呢個離線 process
    measure(a.dev_csv, a.analysis, a.out)
