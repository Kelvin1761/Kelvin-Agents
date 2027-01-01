"""Bounded I578 design smoke. BO3 set spreads only, official development data, no fit."""
from collections import Counter, defaultdict
from contextlib import closing
import json
import math
from pathlib import Path
from statistics import NormalDist
import sys

PATCHES = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PATCHES))
from tennis_event_reuse_20261230.incumbent import MODEL, REFREEZE, gate, sha
from tennis_serve_qa.audit import parse_score
from tennis_wc.model import sets
from tennis_wc.sources.name_matching import normalise_player_name

START, BREAK, END = "2023-04-01", "2023-07-01", "2023-10-01"
NORM = NormalDist()


def smoke_inputs():
    walk, mask = MODEL / "walk_forward_pred.csv", REFREEZE / "before/table.csv"
    manifest = json.loads((PATCHES / "tennis_event_reuse_20261230/incumbent.json").read_text())
    if sha(walk) != manifest["prediction_sha256"] or sha(mask) != manifest["pre_repair_table_sha256"]:
        raise ValueError("sealed A predictions or historical identities changed")
    by_day = defaultdict(list)
    for row in gate.csv_rows([walk]):
        if START <= row["date"] < END:
            by_day[row["date"]].append((int(row["match_id"]), float(row["z_walk_forward"])))
    selected = {}
    for day, games in by_day.items():
        for mid, z in sorted(games)[:8]:
            if mid in selected or not math.isfinite(z):
                raise ValueError("duplicate or invalid A prediction")
            selected[mid] = (day, z)
    identities = {}
    for row in gate.csv_rows([mask]):
        mid = int(row["match_id"])
        if mid in selected:
            if mid in identities or row["date"] != selected[mid][0]:
                raise ValueError("conflicting frozen identity")
            identities[mid] = int(row["subject_id"]), int(row["other_id"]), row["tour"], float(row["y"])
    if identities.keys() != selected.keys():
        raise ValueError("incomplete frozen identities")
    return selected, identities


def annual_scores(db, raw_id, tour):
    if tour not in ("ATP", "WTA"):
        return {}
    suffix = "/" + tour.lower() + "_matches_2023.csv"
    # Single indexed public annual source. Never load a mixed-period response.
    row = db.execute("""SELECT response_json FROM raw_api_responses
        WHERE id=? AND substr(endpoint, -length(?))=? AND length(response_json)<=5000000""",
                     (raw_id, suffix, suffix)).fetchone()
    result = {}
    if row:
        for game in json.loads(row[0]):
            ref = (str(game["tourney_id"]), str(game["match_num"]))
            result[ref] = game if ref not in result else None
    return result


def terms(z, set_margin):
    p = 1 / (1 + math.exp(-z))
    shift = 0.2 if p >= 0.5 else -0.2
    pmf = sets.outcome_distribution(p)
    ideal = residual = 0.0
    for handicap in (-1.5, 1.5):
        q, _ = sets.set_handicap_cover(handicap, pmf)
        r = q / (q + (1 - q) * math.exp(-shift))
        ideal += r * math.log(r / q) + (1 - r) * math.log((1 - r) / (1 - q))
        if set_margin is not None:
            residual += shift * ((set_margin + handicap > 0) - q)
    return ideal / 2, residual / 2 if set_margin is not None else None


def collect(db, selected, identities):
    sources, exclusions = {}, Counter()
    early, late = defaultdict(list), defaultdict(list)
    for mid, (day, z) in selected.items():
        if not START <= day < END:
            raise ValueError("date outside pilot period")
        first, second, tour, sealed_win = identities[mid]
        rec = db.execute("""SELECT h.player_id,h.opponent_id,h.won,h.format,h.raw_response_id,
               h.provider_match_id,h.tournament_external_id,h.round,p.name,o.name
            FROM player_match_history h JOIN players p ON p.id=h.player_id
            JOIN players o ON o.id=h.opponent_id WHERE h.id=? AND h.match_date=?
            AND h.tour=? AND h.history_status='ACTIVE'""", (mid, day, tour)).fetchone()
        if not rec or gate.match_sides(mid, rec[0], rec[1]) != (first, second):
            exclusions["identity"] += 1
            continue
        subject, opponent, won, fmt, raw_id, ref, event, stage, name, other = rec
        if fmt != "BO3" or not ref.startswith(f"{tour}-{event}-") or won not in (0, 1):
            exclusions["format_or_reference"] += 1
            continue
        part = ref[len(f"{tour}-{event}-"):].split("-")
        if len(part) != 2 or part[1] != ("winner" if won else "loser"):
            exclusions["source_reference"] += 1
            continue
        winner = subject if won else opponent
        if int(first == winner) != sealed_win:
            exclusions["source_conflict"] += 1
            continue
        if (raw_id, tour) not in sources:
            sources[raw_id, tour] = annual_scores(db, raw_id, tour)
        game = sources[raw_id, tour].get((event, part[0]))
        if not game:
            exclusions["missing_or_ambiguous_annual_source"] += 1
            continue
        names = (name, other) if won else (other, name)
        if (game["tourney_date"] != day.replace("-", "") or str(game["best_of"]) != "3"
                or stage != game["round"] or
                tuple(map(normalise_player_name, names)) !=
                tuple(normalise_player_name(game[k]) for k in ("winner_name", "loser_name"))):
            exclusions["source_conflict"] += 1
            continue
        score = parse_score(game["score"], game["best_of"])
        if score is None:
            exclusions["nonstandard_or_unfinished"] += 1
            continue
        if day < BREAK:
            margin = sum(1 if a > b else -1 for a, b in score)
            if first != winner:
                margin = -margin
            early[day].append(terms(z, margin)[1])
        else:
            late[day].append(terms(z, None)[0])
    return early, late, exclusions


def design(early, late):
    def sizes(groups):
        n = sum(map(len, groups.values()))
        if len(groups) < 2 or any(not v for v in groups.values()):
            raise ValueError("need multiple nonempty dates in each period")
        return n, n * n / sum(len(v) ** 2 for v in groups.values())

    n0, d0 = sizes(early)
    n1, d1 = sizes(late)
    mean = sum(map(sum, early.values())) / n0
    sums = [sum(v) - len(v) * mean for v in early.values()]
    se0 = math.sqrt(len(sums) / (len(sums) - 1) * sum(x*x for x in sums)) / n0
    se = se0 * max(math.sqrt(n0/n1), math.sqrt(d0/d1))
    if se <= 0:
        raise ValueError("missing historical variance")
    effect = sum(map(sum, late.values())) / n1
    return dict(early_matches=n0, early_dates=len(early), late_matches=n1, late_dates=len(late),
                ideal_improvement=effect, historical_se=se0, projected_se=se,
                pilot_power=NORM.cdf(effect / se - NORM.inv_cdf(1 - 0.05 / 8)))


if __name__ == "__main__":
    games, sides = smoke_inputs()
    with closing(gate.readonly(gate.DB)) as conn:
        conn.execute("PRAGMA query_only=ON")
        conn.execute("BEGIN")
        early, late, omitted = collect(conn, games, sides)
    print(json.dumps(dict(selected=len(games), excluded=omitted, **design(early, late)), indent=2))
