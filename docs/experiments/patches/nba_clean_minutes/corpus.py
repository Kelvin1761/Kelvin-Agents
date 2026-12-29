"""Read-only inputs for EXP-20261229-09. Date selection precedes opening any result."""

from __future__ import annotations

import copy
import csv
import json
import os
import sys
from collections import Counter
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
NBA = REPO / ".agents/skills/nba"
sys.path[:0] = list(
    map(
        str,
        (
            HERE.parent / "nba_m3_study",
            HERE.parent / "nba_minutes_m2",
            HERE.parent / "nba_mix_20261226",
            NBA,
            NBA / "nba_daily_auto",
            REPO / ".agents/skills/shared_wong_choi",
            REPO / ".agents/scripts",
            REPO,
        ),
    )
)
import fit_m3
import min_corpus_m2 as original
import nba_espn_http
from dev_inventory import CUTOFF, NBA_HOLDOUT_DAYS
from wongchoi_paths import cold_file, prediction_snapshot_dir
from season_b import SCHEDULER

S = fit_m3.S
SYD = ZoneInfo("Australia/Sydney")
START = date(2026, 10, 21)
ARCHIVE = Path("/Volumes/Kelvin Hardisk 1/WongChoi-Archive")
OUT = ARCHIVE / "scratch/nba-m3-clean-20261229"
PUBLIC_FEATURES = ARCHIVE / "scratch/nba-model-20261224/season27/feat.2027.csv"
ANALYSIS = Path.home() / "WongChoiData/Wong Choi NBA Analysis"
LEDGER = Path.home() / "WongChoiData/NBA_Market_Eval/ledger"


def result_files():
    names = (
        "games.jsonl",
        "paired.jsonl",
        "fits.jsonl",
        "alias-paired.csv",
        "coverage.csv",
        "old-dev.csv",
        "minute-pairs.csv",
        "leg-pairs.csv",
        "card-pairs.jsonl",
        "minutes-dev.csv",
    )
    return [*sorted(HERE.glob("*.py")), *(OUT / n for n in names)]


def snapshot_roots(day):
    return [prediction_snapshot_dir(root / f"{day} NBA Analysis") for root in (ANALYSIS, SCHEDULER)]


def dev(day):
    return START <= day < CUTOFF and day.isoformat() not in NBA_HOLDOUT_DAYS


@contextmanager
def output(name):
    if not ARCHIVE.parent.is_mount():
        raise RuntimeError("archive disk unavailable")
    OUT.mkdir(exist_ok=True)
    target = OUT / name
    tmp = target.with_suffix(f".{os.getpid()}.tmp")
    try:
        with tmp.open("w", encoding="utf-8", newline="") as file:
            yield file
        tmp.replace(target)
    finally:
        tmp.unlink(missing_ok=True)


def summary(eid):
    payload = nba_espn_http.cached(S.URL + eid, datetime(1970, 1, 1, tzinfo=timezone.utc))
    if not payload or str(payload["header"]["id"]) != eid:
        raise ValueError(f"missing or mismatched cached summary {eid}")
    return payload


def proxy_game(eid):
    local = nba_espn_http._cache_path(S.URL + eid)
    with patch.object(S, "RESPONSES", cold_file(local, "espn_http").parent):
        game = S.load_game(eid)
    if game is None:
        raise ValueError(f"missing final box {eid}")
    return game


def dated_features(blob, game):
    # Read only rows with BOTH approved game id and US date; this is the feature-only
    # table. No label table, other row's feature vector, or mixed prediction array is read.
    day = date.fromisoformat(game["date"])
    if not dev(day) or not game["game_id"].isdigit():
        raise ValueError("invalid feature lookup")
    header = blob[: blob.find(b"\n")].decode().strip().split(",")
    if header[:3] != ["game_id", "date", "player_id"]:
        raise ValueError("unexpected feature index")
    prefix = f"\n{game['game_id']},{day - timedelta(days=1)},".encode()
    found, pos = {}, 0
    while (i := blob.find(prefix, pos)) >= 0:
        end = blob.find(b"\n", i + 1)
        if end < 0:
            end = len(blob)
        values = blob[i + 1 : end].decode().strip().split(",")
        if len(values) != len(header) or values[2] in found:
            raise ValueError("duplicate or incomplete feature row")
        vals = dict(zip(header, values))
        found[values[2]] = {
            c: (int(v) if c == "z_minutes_career" else float(v))
            for c, v in vals.items()
            if c.startswith("z_")
        }
        pos = end
    return found


def original_features(timeline, team, game, pid):
    x = fit_m3.features(timeline, team, game, pid, True, "starter_minority_last5")
    return [x[i] for i in (0, 2, 4, 5)]


def historical():
    events = S.list_games(S.in_dev)
    games, boxes = [], []
    for day, eid in events:
        g = json.loads((S.BOX / "games" / f"{eid}.json").read_bytes())
        if g["date"] != day.isoformat():
            raise ValueError(f"box date mismatch: {eid}")
        boxes.append(dict(g, event_id=eid))
        games.append((day, proxy_game(eid)))
    with (
        patch.object(original.L, "season_games", return_value=boxes),
        patch.object(original.U, "fetch_summary", side_effect=lambda eid, day: summary(eid)),
    ):
        corpus = fit_m3.R.corpus_index(original.build("2025-26", "02/08/2026"))
    with patch.object(S.Timeline, "_fill_unlisted", lambda *args: None):
        stripped = S.Timeline(copy.deepcopy(games))
    timeline = S.Timeline(games)
    _, coef = fit_m3.R.NM.load_m3_coefficients()
    covered_days = {g["day"] + timedelta(days=1) for series in timeline.teams.values() for g in series}
    if any(any(path.glob("*/manifest.json")) for d in covered_days for path in snapshot_roots(d)):
        raise ValueError("legacy decision snapshots found; inspect before exclusion")
    tally = Counter(games=len(games))
    with output("old-dev.csv") as file:
        w = csv.writer(file)
        w.writerow(
            [
                "date_us",
                "game_id",
                "player_id",
                "pool_persist",
                "proxy_m3",
                "no_future_m3",
                "fixed_delta_minutes",
                "clean_minutes",
                "reason",
            ]
        )
        for team, series in sorted(timeline.teams.items()):
            for g in series:
                for pid in sorted(g["players"]):
                    r = corpus.get((g["eid"], pid))
                    if not r:
                        continue
                    x = original_features(timeline, team, g, pid)
                    z = original_features(stripped, team, stripped.teams[team][g["k"]], pid)
                    delta = sum(b * (a - v) for b, a, v in zip(coef, x, z))
                    # The legacy period has no production folders; never fill from final boxes.
                    w.writerow(
                        [g["day"], g["eid"], pid, r["pool_persist"], x, z, delta, "", "no_decision_snapshot"]
                    )
                    tally.update(rows=1, m2_nonzero=int(r["pool_persist"] > 0), m3_changed=int(x != z))
        if not tally["rows"] or tally["rows"] != len(corpus):
            raise ValueError("incomplete old corpus join")
    print(dict(tally), flush=True)
    return dict(tally)


if __name__ == "__main__":
    historical()
