"""EXP-207. Attribute existing O/U forecasts and directions. Counts only, never a selector."""
from collections import Counter, defaultdict
from datetime import date, timedelta
import json
import math
from pathlib import Path
import sys

import paired_ou as pairs
from paired_ou import number, probability, require, timepoint
from nba_engine.slips.probability import milestone
from nba_engine.slips.selection import featured_game
from nba_engine.slips.policies import policy
from nba_daily_auto import nba_market_ledger as ledger

SIDES = ("over", "under")


def earlier(x, horizon):
    at = timepoint(x["snapshot_created_at"])
    return (ledger._pre_tip(x) and at.hour == 21
            and at.date() == date.fromisoformat(x["target_date"]) - timedelta(days=1)
            and timepoint(x["odds_captured_at"]) <= at < timepoint(x["tip_off"])
            and at <= timepoint(x["recorded_at"]) < timepoint(x["tip_off"]) < horizon)


def settle(key, finals, at):
    over, under = (finals.get((*key, side)) for side in SIDES)
    if not over or not under:
        return "unknown"
    require(over["results_sha256"] == under["results_sha256"] and over["actual"] == under["actual"])
    require(all(timepoint(x["settled_at"]) >= at for x in (over, under)))
    if over["outcome"] == under["outcome"] == "void":
        return "void"
    require({over["outcome"], under["outcome"]} == {"hit", "miss"})
    actual = number(over["actual"])
    require(actual >= 0 and actual % 1 == 0 and (actual > key[-1]) == (over["outcome"] == "hit"))
    return "under" if actual < key[-1] else "over"


def validate_pair(key, both, ref):
    require(set(both) == set(SIDES) and number(key[-1]) % 1 == .5)
    over, under = map(both.get, SIDES)
    require(all(ledger._leg_key(both[side]) == (*key, side) for side in SIDES))
    for x in (under, ref):
        require(all(x[k] == over[k] for k in ("game_tag", "market", "player", "target_date", "snapshot_id",
                                              "snapshot_created_at", "tip_off", "odds_captured_at")))
    require(ref["line"] == milestone(key[-1]) and ref["side"] == "over")
    require(probability(ref["p_final"]) == probability(over["p_final"]) and
            math.isclose(over["p_final"] + probability(under["p_final"]), 1., abs_tol=1e-6))
    require(all(number(x["price_at_model"]) >= 1.01 for x in (over, under)))
    output = {}
    for x, other in ((over, under), (under, over)):
        fair = ledger.devig_two_way_proportional(x["price_at_model"], other["price_at_model"])
        output[x["side"]] = dict(player=x["player"], market=x["market"], game_tag=x["game_tag"],
                                 ou_line=key[-1], side=x["side"], price=x["price_at_model"],
                                 edge=round(x["p_final"] - fair, 4), model=x["p_final"], market_p=fair)
    return output


def collect(day, rows, published, limit, totals):
    blocked = ledger.no_prediction_exclusions(rows)
    posts, finals, refs, games = defaultdict(dict), {}, {}, defaultdict(list)
    for x in rows:
        if ledger._excluded(x, blocked):
            continue
        require(x["target_date"] == day)
        kind = x["row_type"]
        if kind == "settlement":
            if number(x["line"]) % 1 != .5 or timepoint(x["settled_at"]) > limit:
                continue
            key = ledger._leg_key(x)
            require(key not in finals)
            finals[key] = x
        elif x.get("snapshot_role") == "production":
            if kind == "sgm_value_obs":
                totals["observations"] += 1
                for leg in x.get("legs") or []:
                    totals["combo_legs"] += 1
                    if leg["side"] == "under" or number(leg["line"]) % 1 != 0:
                        totals["possible_ou"] += 1
            if kind not in {"ou_model_obs", "model_obs"}:
                continue
            if not earlier(x, limit):
                totals["excluded_time_" + kind] += 1
                continue
            key = ledger._leg_key(x)
            if kind == "model_obs":
                code = x["snapshot_id"], key
                require(code not in refs)
                refs[code] = x
            else:
                require(key[-1] not in posts[key[:-1]])
                posts[key[:-1]][key[-1]] = x
    config = policy("featured_ou")
    for key, both in posts.items():
        row = both["over"]
        reference = refs[(row["snapshot_id"], (*key[:-1], milestone(key[-1]), "over"))]
        sides = validate_pair(key, both, reference)
        state = settle(key, finals, timepoint(row["tip_off"]))
        game = day, row["game_tag"]
        for side, candidate in sides.items():
            pick = published.get(game)
            chosen = bool(pick and all(pick["legs"][0][k] == candidate[k]
                                       for k in ("player", "market", "ou_line", "side")))
            final = state
            if chosen:
                require(pick["snapshot_id"] == row["snapshot_id"]
                        and timepoint(pick["published_at"]) == timepoint(row["snapshot_created_at"])
                        and row["tip_source"] == "official_schedule"
                        and timepoint(pick["start_time_utc"]).date() == timepoint(row["tip_off"]).date()
                        and timepoint(row["recorded_at"]) < timepoint(pick["start_time_utc"])
                        and pick["odds"] == candidate["price"]
                        and pick["p_model"] == candidate["model"]
                        and abs(pick["edge"] - candidate["edge"]) < .00011)
                # Board uses the book event clock, the ledger uses the official schedule.
                delta = (timepoint(pick["start_time_utc"]) - timepoint(row["tip_off"])).total_seconds()
                totals["book_minus_official_seconds_" + str(delta)] += 1
                if pick["state"] not in pairs.CLOSED:
                    final = pick["state"]
                    state = final
                else:
                    require(state in SIDES and (pick["state"] == "won") == (state == side))
            candidate.update(chosen=chosen, eligible=bool(featured_game([candidate], config)),
                             result=final, day=day, p_c=reference.get("p_c"))
        # A withdrawn line stays out of both directional denominators.
        for candidate in sides.values():
            candidate["result"] = state
        games[game].append(sides)
    for game, lines in games.items():
        require(all(line["under"]["player"] for line in lines))
        candidates = [c for line in lines for c in line.values()]
        winner = featured_game(candidates, config)
        selected = [c for c in candidates if c["chosen"]]
        require(len(selected) == int(game in published))
        if selected:
            require(selected[0] is winner)
    return games


def summarize(items):
    ok = [x for x in items if x["result"] in SIDES]
    if not ok:
        return dict(n=len(items), settled=0)
    def mean(seq):
        return round(math.fsum(seq) / len(ok), 7)

    def actual(x):
        return int(x["side"] == x["result"])

    paired = [x for x in ok if x["p_c"] is not None]
    per_game = defaultdict(list)
    for x in ok:
        per_game[x["day"], x["game_tag"]].append(x["model"] - actual(x))
    bias = [math.fsum(g) / len(g) for g in per_game.values()]
    return dict(n=len(items), settled=len(ok), game_mean_gap=round(math.fsum(bias) / len(bias), 7), days=len({x["day"] for x in ok}),
                games=len({(x["day"], x["game_tag"]) for x in ok}),
                player_games=len({(x["day"], x["game_tag"], x["player"]) for x in ok}),
                statuses=dict(Counter(x["result"] for x in items)), won=sum(map(actual, ok)),
                mean_model=mean(x["model"] for x in ok), mean_market=mean(x["market_p"] for x in ok),
                model_brier=mean((x["model"] - actual(x)) ** 2 for x in ok),
                market_brier=mean((x["market_p"] - actual(x)) ** 2 for x in ok),
                mean_c=(round(math.fsum(probability(x["p_c"]) if x["side"] == "over"
                        else 1 - probability(x["p_c"]) for x in paired) / len(paired), 7) if paired else None),
                c_coverage=len(paired))


def paired_gap(games):
    counts, days = Counter(), []
    for (day, _), lines in games.items():
        chosen = [line["under"] for line in lines if line["under"]["chosen"]]
        if not chosen:
            continue
        require(len(chosen) == 1)
        selected = chosen[0]
        require(selected["eligible"])
        rivals = [line["under"] for line in lines if line["under"]["eligible"] and not line["under"]["chosen"]]
        if selected["result"] not in SIDES:
            counts["selected_unsettled"] += 1
            continue
        if not rivals:
            counts["no_other_eligible"] += 1
            continue
        other = [x for x in rivals if x["result"] in SIDES]
        if not other:
            counts["no_other_settled"] += 1
            continue
        if len(other) < len(rivals):
            counts["some_other_unsettled"] += 1
        counts["comparison_lines"] += len(other)
        counts["games"] += 1
        picked = selected["model"]
        win = int(selected["result"] == "under")
        alt = math.fsum(x["model"] for x in other) / len(other)
        hits = sum(x["result"] == "under" for x in other) / len(other)
        shift = (picked - win) - (alt - hits)
        counts["tie" if abs(shift) < 1e-9 else "higher" if shift > 0 else "lower"] += 1
        days.append((day, (picked, win, alt, hits, shift)))
    if not days:
        return {"counts": dict(counts)}
    labels = ("model", "actual", "others_model", "others_actual", "gap_difference")
    def means(rows):
        return {key: round(math.fsum(row[i] for day, row in rows) / len(rows), 7)
                for i, key in enumerate(labels)}
    dates = sorted(set(d for d, _ in days))
    omissions = [means([r for r in days if r[0] != d])["gap_difference"] for d in dates] if len(dates) > 1 else []
    return dict(counts=dict(counts), days=len(dates), **means(days),
                omit_one_day_range=[min(omissions), max(omissions)] if omissions else None)


def run(root, board):
    selections = pairs.group(board["featured_records"], "featured_records")
    games, totals = {}, Counter()
    for i in range(2, 20):
        day = date(2026, 12, i).isoformat()
        rows = ledger._iter_rows(root, day, strict=True)
        subset = collect(day, list(rows), selections, timepoint(board["generated_at"]), totals)
        games.update(subset)
    require(set(selections) <= set(games))
    pool = [line for lines in games.values() for line in lines]
    totals["games"] = len(games)
    totals["pairs"] = len(pool)
    totals["under_higher"] = sum(x["under"]["edge"] > 0 for x in pool)
    result = {"totals": dict(totals), "promotion": False, "within_under": paired_gap(games)}
    for side in SIDES:
        items = [x[side] for x in pool]
        result[side] = dict(all=summarize(items), eligible=summarize([x for x in items if x["eligible"]]),
                            chosen=summarize([x for x in items if x["chosen"]]))
    return result


if __name__ == "__main__":
    print(json.dumps(run(Path(sys.argv[1]), pairs.read_snapshot(Path(sys.argv[2]), sys.argv[3])),
                     sort_keys=True, allow_nan=False))
