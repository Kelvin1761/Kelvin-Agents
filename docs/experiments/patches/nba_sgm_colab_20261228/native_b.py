"""Read local immutable NBA market records inside the registered calendar, including the shared opening."""

import argparse
import os
import tempfile
import csv
from collections import Counter, defaultdict
from datetime import date, timedelta
import json
from pathlib import Path
import sys

import local_b as B
from nba_daily_auto.nba_market_ledger import _leg_key
from nba_sgm_quote import legs_identity, quote_legs, quote_valid, request_identity
from nba_daily_auto.nba_market_ledger import sgm_price_request

sys.path.insert(0, str(B.prepare.NBA.parents[2] / "Horse_Racing_Dashboard/backend"))
from services.nba_tracking import _verified_settlement

STAT = {market: stat for stat, market in B.MARKET.items()}


def paths(root, window):
    start, end = ("2026-10-21", "2026-11-30") if window == "dev" else B.CONFIRM
    current, end = date.fromisoformat(start), date.fromisoformat(end)
    days = {}
    while current <= end:
        day = current.isoformat()
        if day not in B.D.HOLDOUT:
            days[day] = root / (day + ".jsonl")
        current += timedelta(days=1)
    return days


def ticket_name(legs):
    legs = quote_legs(legs)
    if not 2 <= len(legs) <= 4 or any(l["market"] not in STAT or l["side"] != "over" for l in legs):
        return None
    keys = []
    for l in legs:
        if not l["player"] or l["line"] is None or not l["line"].is_integer() or l["line"] <= 0:
            raise ValueError("incomplete milestone quote identity")
        keys.append((l["player"], STAT[l["market"]], l["line"]))
    if len(set(keys)) != len(keys):
        raise ValueError("duplicate leg in quoted ticket")
    return B.S.ticket_id(keys)


def quote_rows(rows, shots):
    identities, quotes, audit = {}, [], Counter()
    for r in rows:
        if r["row_type"] != "sgm_obs":
            continue
        key = r["game_tag"], r["snapshot_id"], r["combo_id"]
        name = ticket_name(r["legs"])
        if key in identities and identities[key] != name:
            raise ValueError("conflicting recorded ticket identity")
        identities[key] = name
    for r in rows:
        kind, tag = r["row_type"], r.get("game_tag")
        if tag not in shots or kind not in ("sgm_obs", "sgm_price_obs", "sgm_value_obs", "banker_shadow_obs"):
            continue
        decision, book, _ = shots[tag]
        if not r.get("tip_off") or r.get("tip_unknown") or r.get("post_tip") or r.get("late_write"):
            audit["timing_unverified"] += 1
            continue
        if B.D.stamp(r["tip_off"], "ledger tip") != B.D.stamp(book["event_start_time"], "snapshot tip"):
            raise ValueError("recorded ticket belongs to different start time")
        if kind == "sgm_price_obs":
            name = identities.get((tag, r["snapshot_id"], r["combo_id"]))
            if name is None:
                audit["no_leg_identity"] += 1
                continue
            if len(name.split("|")) != r["legs"]:
                raise ValueError("identity/count disagreement")
            at = r["captured_at"]
            if B.D.stamp(r["requested_at"], "request") > B.D.stamp(at, "capture"):
                raise ValueError("response before request")
            status, price = r["status"], r.get("sportsbet_sgm_price")
        elif kind == "sgm_value_obs":
            legs = r.get("legs") or []
            name = ticket_name(legs)
            at = r.get("quoted_at")
            if not name or not at:
                audit["no_bound_quote"] += 1
                continue
            body, _ = sgm_price_request(book, quote_legs(legs))
            ok = (
                not r.get("failure_reason")
                and r.get("quote_id")
                and body
                and r.get("event_id") == (book.get("sgm_pricing") or {}).get("event_external_id")
                and r.get("pair_id") == legs_identity(legs)
                and r.get("request_sha256") == request_identity(body)
            )
            status, price = ("ok" if ok else "unverified"), r.get("quote_odds")
        else:
            legs = r.get("legs") or []
            name = ticket_name(legs)
            q = r.get("sgm_quote") or {}
            if not name or not q.get("captured_at"):
                audit["no_bound_quote"] += 1
                continue
            at = q["captured_at"]
            status = "ok" if quote_valid(q, book, legs, now=decision) else "unverified"
            price = q.get("decimal_odds")
            if status == "ok" and r.get("sportsbet_sgm_price") not in (None, price):
                raise ValueError("reported and bound price disagree")
        quotes.append(
            dict(
                date=r["target_date"],
                game=tag,
                legs=name,
                quoted_at=at,
                tip_at=r["tip_off"],
                status=status,
                sgm_price=price if status == "ok" else None,
            )
        )
    return quotes, audit


def recover_fields(published, rebuilt):
    idx = {(l.player, l.team, B.MARKET[l.stat], l.line, l.price): l for l in rebuilt}
    if len(idx) != len(rebuilt):
        raise ValueError("ambiguous reconstructed milestone")
    output = []
    for original in published:
        row = dict(original)
        leg = idx.get((row["player"], row["team"], row["market"], row["line"], row["price"]))
        if leg is not None:
            for field in ("player_id", "p_s4", "p_ms4"):
                if row.get(field) in ("", None):
                    row[field] = getattr(leg, field)
        output.append(row)
    return output


def native_legs(rows, shots, day):
    settlements = {}
    for r in rows:
        if (
            r["row_type"] != "settlement"
            or r.get("outcome") not in ("void", "hit", "miss")
            or not _verified_settlement(r)
        ):
            continue
        key = _leg_key(r)
        state = r["outcome"]
        if (
            state != "void"
            and ((r["actual"] >= r["line"]) != (state == "hit"))
            and (r.get("side") or "over") == "over"
        ):
            raise ValueError("verified outcome conflicts with actual")
        if key in settlements and (state, r.get("actual")) != (
            settlements[key]["outcome"],
            settlements[key].get("actual"),
        ):
            raise ValueError("conflicting settlements")
        if key not in settlements or B.D.stamp(r["settled_at"], "settlement") < B.D.stamp(
            settlements[key]["settled_at"], "settlement"
        ):
            settlements[key] = r
    for tag, (at, book, sidecar) in shots.items():
        captured = B._aware(sidecar.get("odds_extraction_time"), naive_tz=B.D.SYDNEY)
        if not captured or captured >= at:
            raise ValueError("missing or late single capture")
        for l in sidecar["legs"]:
            if l.get("market") not in STAT or l.get("side", "over") != "over":
                raise ValueError("unexpected sidecar milestone")
            result = settlements.get(_leg_key(dict(l, target_date=day, game_tag=tag)), {})
            p4 = l.get("p_ms4")
            if p4 is None and l.get("p_s4") is not None:
                p4 = B.model.ms2_prob(STAT[l["market"]], l["price"], l["p_s4"])
            known = l.get("p_s4") is not None and p4 is not None and bool(l.get("player_id"))
            yield dict(
                date=day,
                game=tag,
                player=l["player"],
                player_id=l.get("player_id"),
                stat=STAT[l["market"]],
                line=l["line"],
                team=l["team"],
                price=l["price"],
                p_s4=l.get("p_s4"),
                p_ms4=p4 if known else None,
                decision_at=at.isoformat(),
                inputs_asof=captured.isoformat(),
                tip_at=book["event_start_time"],
                settled_at=result.get("settled_at"),
                outcome=result.get("outcome"),
                why="" if known else "no_archived_m3_or_id",
            )


def project(files, analysis, window, legs_path, quotes_path):
    B.guard_window(window)
    if legs_path.resolve() == quotes_path.resolve():
        raise ValueError("overlapping projections")
    with (
        tempfile.TemporaryDirectory(dir=legs_path.parent) as a,
        tempfile.TemporaryDirectory(dir=quotes_path.parent) as b,
    ):
        pending = {legs_path: Path(a) / "legs.csv", quotes_path: Path(b) / "quotes.csv"}
        counts = _write_projection(files, analysis, window, pending[legs_path], pending[quotes_path])
        for final, temp in pending.items():
            if final.exists() and B.sha(final) != B.sha(temp):
                raise ValueError("existing projection differs")
        for final, temp in pending.items():
            try:
                os.link(temp, final)
            except FileExistsError:
                if B.sha(final) != B.sha(temp):
                    raise ValueError("conflicting concurrent projection")
        return counts


def _write_projection(files, analysis, window, legs_path, quotes_path):
    expected = B.published_sheets(analysis, window)
    byday = defaultdict(dict)
    for (day, tag), sheet in expected.items():
        byday[day][tag] = sheet
    if set(byday) - set(files):
        raise ValueError("missing day in ledger registration")
    counts = Counter()
    with legs_path.open("x", newline="") as legs, quotes_path.open("x", newline="") as quotes:
        lw = csv.DictWriter(legs, B.MARKET_FIELDS)
        qw = csv.DictWriter(quotes, B.D.QUOTES)
        lw.writeheader()
        qw.writeheader()
        for day, slate in sorted(byday.items()):
            with files[day].open() as f:
                rows = [json.loads(line) for line in f]
            if any(r.get("target_date") != day for r in rows):
                raise ValueError("ledger calendar contamination")
            shots = {}
            for tag, (snap, manifest, at) in slate.items():
                entries = {e["name"]: e for e in manifest["files"]}
                book = B._sealed(snap, entries, f"Sportsbet_Odds_{tag}.json")
                sidecar = B._sealed(snap, entries, f"Game_{tag}_Full_Analysis.md{B.SIDECAR_SUFFIX}")
                if any(
                    any(l.get(f) in (None, "") for f in ("player_id", "p_s4", "p_ms4"))
                    for l in sidecar["legs"]
                ):
                    package = B._sealed(snap, entries, f"nba_game_data_{tag}.json")
                    rebuilt, _ = B.build_legs(book, package)
                    sidecar = {**sidecar, "legs": recover_fields(sidecar["legs"], rebuilt)}
                shots[tag] = (at, book, sidecar)
            priced, audit = quote_rows(rows, shots)
            counts.update(audit)
            qw.writerows(priced)
            lw.writerows(native_legs(rows, shots, day))
    return dict(counts)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(
        description="Development dates only. Offline local quote/leg CSV projection."
    )
    for k in ("ledger", "analysis", "legs", "quotes"):
        ap.add_argument("--" + k, required=True, type=Path)
    args, _ = ap.parse_known_args()
    print(json.dumps(project(paths(args.ledger, "dev"), args.analysis, "dev", args.legs, args.quotes)))
