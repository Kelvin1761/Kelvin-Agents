"""EXP-205. One public paper-board snapshot. No odds estimation for an unquoted SGM."""
from collections import Counter
from datetime import date, datetime, timedelta
import hashlib
import json
import math
from pathlib import Path
import sys
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / ".agents/skills/nba"))
from nba_identity import player_name_key
sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "Horse_Racing_Dashboard/backend"))
from services.nba_tracking import settle_sgm

SYD = ZoneInfo("Australia/Sydney")
CLOSED = {"won", "lost"}
RULES = {"records": "banker-c-ms2-v1", "featured_records": "nba-featured-ou-v1"}


def require(ok):
    if not ok:
        raise ValueError("inconsistent paper records")


def timepoint(raw):
    dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    require(dt.utcoffset() is not None)
    return dt.astimezone(SYD)


def number(v):
    require(type(v) in (int, float) and math.isfinite(v))
    return v


def probability(v):
    require(0 < number(v) < 1)
    return v


def group(rows, label):
    seen, events, found = set(), set(), {}
    for row in rows:
        day = date.fromisoformat(row["day"])
        if not date(2026, 12, 2) <= day <= date(2026, 12, 19):
            continue
        key = row["day"], row["game_tag"]
        event = row["sportsbet_event_id"]
        require(type(event) is int and event > 0 and event not in events and key not in seen)
        seen.add(key)
        events.add(event)
        start, issued = timepoint(row["start_time_utc"]), timepoint(row["published_at"])
        require(start.date() == day and issued.date() == day - timedelta(days=1)
                and issued.hour == 21 and issued < start and row["snapshot_id"])
        require(row["rule"] == RULES[label] and not row.get("morning_update")
                and number(row["odds"]) > 1 and number(row["stake"]) == 1)
        legs = row["legs"]
        states = [leg["state"] for leg in legs]
        require(set(states) <= (CLOSED | {"pending", "void"}))
        state, traced = settle_sgm(row["odds"], states)
        require(row["state"] == state)
        if state in CLOSED:
            expected = number(traced)
            require(math.isclose(number(row["profit"]), expected, abs_tol=1e-6))
            require(timepoint(row["settled_at"]) >= start)
        if label == "records":
            require(2 <= len(legs) <= 4 and row["odds"] >= 2)
            probability(row["model_probability"])
            for leg in legs:
                probability(leg["metrics"]["model_probability"])
                require(player_name_key(leg["player"]))
        else:
            require(len(legs) == 1 and legs[0]["side"] in ("over", "under") and player_name_key(legs[0]["player"]))
            require(abs(probability(row["p_model"]) - probability(row["p_fair"]) - number(row["edge"])) <= .000151)
            require(number(legs[0]["price"]) == row["odds"] and number(legs[0]["ou_line"]) % 1 == .5)
            if state in CLOSED:
                gap = number(legs[0]["actual"]) - legs[0]["ou_line"]
                require(gap != 0 and (state == "won") == (gap > 0 if legs[0]["side"] == "over" else gap < 0))
        found[key] = row
    return found


def same_release(a, b):
    return (all(a[k] == b[k] for k in ("day", "game_tag", "sportsbet_event_id", "snapshot_id"))
            and all(timepoint(a[k]) == timepoint(b[k]) for k in ("published_at", "start_time_utc")))


def other(multi, single):
    exclude = player_name_key(single["legs"][0]["player"])
    return max((leg for leg in multi["legs"] if player_name_key(leg["player"]) != exclude),
               key=lambda leg: leg["metrics"]["model_probability"], default=None)


def describe(rows):
    active = [r for r in rows if r["state"] in CLOSED]
    if not active:
        return {"n": 0}
    def mean(value):
        return round(math.fsum(value(row) for row in active) / len(active), 7)
    def prob(r):
        return r["p_model"] if "p_model" in r else r["model_probability"]
    return dict(n=len(active), days=len({r["day"] for r in active}),
                won=sum(r["state"] == "won" for r in active), price=mean(lambda r: r["odds"]),
                predicted=mean(prob), ev=mean(lambda r: prob(r) * r["odds"] - 1),
                net=mean(lambda r: r["profit"]), breakeven=mean(lambda r: 1 / r["odds"]),
                net_units=round(math.fsum(r["profit"] for r in active), 6))


def evaluate(board):
    a, b = [group(board[key], key) for key in RULES]
    matched = sorted(a.keys() & b.keys())
    same = [k for k in matched if same_release(a[k], b[k])]
    paid = [k for k in same if a[k]["state"] in CLOSED and b[k]["state"] in CLOSED]
    bets = [b[k] for k in paid]
    partners = [other(a[k], b[k]) for k in paid]
    counts = Counter()
    pairs = Counter()
    for (k, leg) in zip(paid, partners):
        pairs[(b[k]["state"], a[k]["state"])] += 1
        if leg is None or leg["state"] not in CLOSED:
            counts["missing_partner"] += 1
            continue
        counts["n"] += 1
        counts["single_won"] += b[k]["state"] == "won"
        counts["partner_won"] += leg["state"] == "won"
        counts["both_won"] += b[k]["state"] == leg["state"] == "won"
    return dict(start="2026-12-02", end="2026-12-19", promotion=False, mixed_ev=None, mixed_roi=None,
                calendar={k: dict(Counter(r["state"] for r in src.values())) for k, src in zip(RULES, (a, b))},
                all_sgm=describe(list(a.values())), all_ou=describe(list(b.values())),
                matched=len(matched), same=len(same), jointly_valid=len(paid),
                paired_sgm=describe([a[k] for k in paid]), paired_ou=describe(bets),
                paired_by_side={x: describe([r for r in bets if r["legs"][0]["side"] == x])
                                for x in ("under", "over")},
                paired_positive_ou=describe([r for r in bets if r["p_model"] * r["odds"] > 1]),
                mixed=dict(counts), outcomes={"ou_%s_sgm_%s" % k: v for k, v in pairs.items()})


def read_snapshot(path, sha256):
    raw = path.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == sha256)
    token = "const DASHBOARD_DATA = "
    text = raw.decode("utf8")
    board = json.JSONDecoder().raw_decode(text, text.index(token) + len(token))[0]
    return board["sports_feed"]["sports"]["nba"]["tracking"]


def read_public(path, sha256):
    return evaluate(read_snapshot(path, sha256))


if __name__ == "__main__":
    print(json.dumps(read_public(Path(sys.argv[1]), sys.argv[2]), allow_nan=False, sort_keys=True))
