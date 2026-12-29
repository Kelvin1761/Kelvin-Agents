"""Build the local paired replay. No live extractors, network, scheduler or queue."""

from __future__ import annotations

import csv
import json
import mmap
from collections import Counter, defaultdict
from dataclasses import asdict
from datetime import date, timedelta
from unittest.mock import patch

import corpus as C
import snapshot as B
import nba_minutes as M
from nba_engine import legs as L, model
from nba_identity import player_name_key, verified_roster_name
from nba_prop_training import at
from nba_schedule import canonical_team_abbr


def current_finals():
    games, started, appearances, prior_boxes = {}, {}, defaultdict(list), []
    # NBA scoreboards are US dated. Read only eligible Sydney regular-season dates,
    # and verify the cached event timestamp and home/away before joining to a decision.
    for us, eid in C.S.list_games(lambda d: C.dev(d + timedelta(days=1))):
        cache = C.cold_file(C.nba_espn_http._cache_path(C.S.URL + eid), "espn_http")
        envelope = json.loads(cache.read_bytes())
        q = envelope["payload"]
        if envelope["url"] != C.S.URL + eid or str(q["header"]["id"]) != eid:
            raise ValueError("cached ESPN event mismatch")
        fetched = at(envelope["fetched_at"])
        h = q["header"]["competitions"][0]
        tip = at(h["date"])
        day = tip.astimezone(C.SYD).date()
        if (
            day != us + timedelta(days=1)
            or not C.dev(day)
            or not fetched
            or fetched <= tip
            or not h["status"]["type"]["completed"]
        ):
            raise ValueError("invalid final event date or status")
        sides = {t["homeAway"]: canonical_team_abbr(t["team"]["abbreviation"]) for t in h["competitors"]}
        tag = sides["away"] + "_" + sides["home"]
        game = C.proxy_game(eid)
        with patch.object(C.original.U, "fetch_summary", return_value=q):
            _, dnp, *_ = C.original.extras(eid, str(us))
        parsed = json.loads((C.S.BOX / "games" / f"{eid}.json").read_bytes())
        if parsed.get("date") != str(us) or set(parsed["teams"]) != set(sides.values()):
            raise ValueError("history box identity mismatch")
        prior_boxes.append(dict(parsed, event_id=eid))
        teams = {}
        for side in game["teams"].values():
            team, players = canonical_team_abbr(side["abbr"]), side["players"]
            teams[team] = players
            started[str(us), team] = {
                pid: p["starter"] for pid, p in players.items() if p["status"] == "played"
            }
            for pid in started[str(us), team]:
                appearances[team, pid].append((day, fetched))
        if (day, tag) in games:
            raise ValueError("duplicate game identity")
        games[day, tag] = (eid, tip, teams, dnp, fetched)
    return games, started, appearances, prior_boxes


def frozen_comparison():
    refs = {}
    path = C.ARCHIVE / "scratch/nba-mix-20261226/dev.csv"
    with path.open() as fh:
        for r in csv.DictReader(fh):
            if not C.dev(date.fromisoformat(r["date"])):
                raise ValueError("reference contains non-dev row")
            key = (r["date"], r["game"], r["player"], r["stat"], float(r["line"]))
            if key in refs:
                raise ValueError("duplicate reference leg")
            refs[key] = r
    return refs


def proxy_inputs(mains, absent, actual, dnp, future, team, day):
    # Keep the decision-time history/roles identical in the fixed-coefficient experiment.
    # Only the evidence for today's absence / return changes. This is a counterfactual,
    # not the older fitter's spell-start minute average (reproduced separately in corpus.py).
    prior_pool = round(sum(m for pid, m in absent.items() if pid in dnp), 3)
    first = inferred = returning = 0.0
    confirmations = []
    for pid, h in mains.items():
        row = actual.get(pid)
        if h["missed"] == 0:
            if row and row["status"] in ("inj", "rest"):
                first += h["average"]
            elif not row:
                evidence = [stamp for d, stamp in future.get((team, pid), ()) if d > day]
                if evidence:
                    confirmations.append((h["average"], min(evidence)))
                    inferred += h["average"]
        if h["missed"] >= 3 and row and row["status"] == "played":
            returning += h["average"]
    return (prior_pool, first, inferred, returning), confirmations


def capture(odds, pkg, extras):
    """Observe the production feature vectors, including bench interactions and clip eligibility."""
    by_obj = {id(f): (t, pid) for t, ps in pkg["minutes_context"]["teams"].items() for pid, f in ps.items()}
    rows = {}
    cursor = None

    def m2(f, spread, fav, coef, pool):
        nonlocal cursor
        ratio = M.minutes_ratio_m2(f, spread, fav, coef, pool)
        cursor = by_obj[id(f)] if ratio is not None else None
        if cursor:
            op, *_ = extras[cursor[0]]
            rows[cursor] = {
                "base": f["m_hl"],
                "old2": M.feature_vector_m2(f, spread, fav, op),
                "clean2": M.feature_vector_m2(f, spread, fav, pool),
            }
        return ratio

    def m3(ratio, base, features):
        if cursor:
            # Observe the exact production role bit even if both clean pools equal zero.
            t, pid = cursor
            f = pkg["minutes_context"]["teams"][t][pid]
            known = f.get("m3_start_known", f.get("start_known", 5))
            bench = known >= 3 and f.get("m3_start_share", f.get("start_share", 1.0)) <= 0.5
            _, first, inferred, ret = extras[t]
            clean = [features[k] for k in M.M3_FEATURES]
            if clean != [clean[0], clean[0] * bench, clean[2], clean[2] * bench]:
                raise ValueError("bench role does not match engine")
            rows[cursor].update(
                clean3=clean,
                old3=[first + inferred, (first + inferred) * bench, ret, ret * bench],
                inferred=inferred,
            )
        return M.minutes_ratio_m3(ratio, base, features)

    with patch.object(L, "minutes_ratio_m2", m2), patch.object(L, "minutes_ratio_m3", m3):
        legs, _ = L.build_legs(odds, pkg)
    return rows, legs


def decision_ids(rosters, prior_boxes, us_day):
    """Legacy NBA.com and ESPN IDs occupy separate namespaces. Link full names only within team."""
    if all(p.get("player_id_source") == "espn" for ps in rosters.values() for p in ps):
        return rosters
    ids = defaultdict(set)
    for game in prior_boxes:
        if game["date"] < us_day.isoformat():
            for p in game["players"]:
                ids[p["team"], player_name_key(p["name"])].add(str(p["espn_id"]))
    result = {}
    for team, players in rosters.items():
        out = []
        for p in players:
            if p.get("player_id_source") == "espn":
                out.append(p)
                continue
            if p.get("player_id_source") not in (None, "nbacom"):
                raise ValueError("unknown_player_id_source")
            original = str(p["player_id"])
            matches = ids[team, player_name_key(p["name"])]
            pid = next(iter(matches)) if len(matches) == 1 else "nbacom/" + original
            out.append(dict(p, player_id=pid, archive_nbacom_id=original))
        if len({p["player_id"] for p in out}) != len(out):
            raise ValueError("conflicting_legacy_id_map")
        result[team] = out
    return result


def game_record(day, tag, pkg, odds, sid, hashes, info, final, box, started, appearances, refs, prior_boxes):
    eid, tip, teams, dnp, fetched = box
    if tip != info["tip"]:
        raise ValueError("ESPN tip mismatch")
    pkg = dict(pkg, players=decision_ids(pkg["players"], prior_boxes, B.game_day(pkg)))
    mc = {"teams": {}, "absent_prev": {}, "m3_history": {}}
    old, unresolved, confirmations = {}, {}, {}
    for team, actual in teams.items():
        if str(day) < min(C.NBA_HOLDOUT_DAYS):

            def prior_starters(game):
                return {pid for t in game["teams"] for pid, v in started[game["date"], t].items() if v}

            absent, mains = {}, {}
            f = M.team_features(prior_boxes, team, B.game_day(pkg), prior_starters, absent, mains)
        else:
            f, absent, mains, unresolved[team] = B.archived_history(pkg, team, started, prior_boxes)
        sealed = pkg.get("minutes_context") or {}
        absent = (sealed.get("absent_prev") or {}).get(team, absent)
        mains = (sealed.get("m3_history") or {}).get(team, mains)
        mc["teams"][team], mc["absent_prev"][team], mc["m3_history"][team] = f, absent, mains
        old[team], confirmations[team] = proxy_inputs(
            mains, absent, actual, dnp[team], appearances, team, day
        )
    pkg = dict(pkg, minutes_context=mc)
    rows, legs = capture(odds, pkg, old)
    # Minutes is its own population. Probe non-quoted scoreable roster players through
    # the same feature builder; these synthetic lines never enter probability or selection.
    if any(set(ps) - {p for t, p in rows if t == team} for team, ps in mc["teams"].items()):
        names = {
            p["name"]: {"lines": {}}
            for team, ps in pkg["players"].items()
            for p in ps
            if (team, str(p["player_id"])) not in rows
        }
        more, _ = capture(dict(odds, player_props={"points": names}), pkg, old)
        rows.update(more)
    # This timestamp certifies the exact Final box used for *all* labels, including
    # new alias legs. An older ledger settlement for a different player cannot do that.
    known_at = fetched.isoformat()
    settled = defaultdict(set)
    for r in final:
        if at(r["settled_at"]) > tip:
            settled[r["player"], r["market"], float(r["line"]), r.get("side") or "over"].add(r["outcome"])
    players = {}
    for (team, pid), r in rows.items():
        y = teams[team].get(pid)
        if pid in players:
            raise ValueError("conflicting_player_teams")
        players[pid] = {**r, "team": team, "y": y["min"] if y and y["status"] == "played" else None}
    # Calibration only: the historical feature table is indexed by players who
    # played. Its row presence must never enter minutes training, eligibility or picks.
    # Use two prior-role aggregates only on identified, settled legs, validating them
    # against the contemporaneous season history and the original dev probabilities.
    calibration = {}
    if any(unresolved.values()):
        with C.PUBLIC_FEATURES.open("rb") as fh, mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ) as blob:
            public = C.dated_features(blob, {"date": str(day), "game_id": eid})
        probe_teams = {t: dict(ps) for t, ps in mc["teams"].items()}
        for t, missing in unresolved.items():
            roster = {str(p["player_id"]): p for p in pkg["players"][t]}
            for pid, f in missing.items():
                v = public.get(pid)
                if (
                    not v
                    or pid not in roster
                    or v["z_minutes_games"] != f["games"]
                    or v["z_minutes_last"] != f["m_last"]
                ):
                    continue
                sl = roster[pid].get("gamelog", {}).get("season_log") or {}
                recent = [
                    tm
                    for tm, season in zip(sl.get("teams", []), sl.get("seasons", []))
                    if season == pkg["meta"]["roster_season"]
                ][:5]
                if recent != [t] * 5:
                    continue
                share, prev = v["z_minutes_start5"], v["z_minutes_start1"]
                if prev not in (0, 1) or not 0 <= share <= 1:
                    raise ValueError("invalid historical role aggregate")
                probe_teams[t][pid] = dict(
                    f,
                    started_prev=bool(prev),
                    start_share=share,
                    start_known=5,
                    m3_start_share=share,
                    m3_start_known=5,
                )
        extra, _ = L.build_legs(odds, dict(pkg, minutes_context=dict(mc, teams=probe_teams)))
        calibration = {(l.player, l.stat, l.line): l.p_s4 for l in extra}
    result = []
    for leg in legs:
        key = (str(day), tag, leg.player, leg.stat, leg.line)
        ref = refs.get(key, {})
        obs_key = leg.player, L.MARKET[leg.stat], leg.line
        alias = (
            bool(verified_roster_name(leg.player, leg.roster_name, leg.player_id))
            and obs_key not in info["legs"]
        )
        p = next(p for p in pkg["players"][leg.team] if str(p["player_id"]) == leg.player_id)
        fitted = model.season_mu(
            (p["gamelog"] or {}).get("season_log"),
            leg.stat,
            (pkg.get("opponent_context") or {}).get(leg.team),
            pkg["meta"]["roster_season"],
            leg.team,
        )
        y = teams[leg.team].get(leg.player_id)
        # Outcome-only crosswalk for a legacy player with no pre-tip ID. Never
        # feeds the feature builder, inference, eligibility or selection.
        unresolved_id = leg.player_id.startswith("nbacom/")
        if unresolved_id:
            matches = [
                row
                for row in teams[leg.team].values()
                if player_name_key(row["name"]) == player_name_key(leg.roster_name)
            ]
            y = matches[0] if len(matches) == 1 else None
        stat = leg.stat.lower()
        observed = int(y[stat] >= leg.line) if y and y["status"] == "played" else None
        issue = "unresolved_legacy_identity" if unresolved_id and y is None else None
        expected = settled.get((*obs_key, "over"), set()).copy()
        if ref.get("outcome") in ("hit", "miss", "void"):
            expected.add(ref["outcome"])
        if not issue and expected and expected != {{1: "hit", 0: "miss", None: "void"}[observed]}:
            issue = "ledger_espn_disagree"
            observed = None
        result.append(
            {
                "leg": asdict(leg),
                "mu": fitted[0] if fitted else None,
                "y": observed,
                "ledger": obs_key in info["legs"],
                "alias": alias,
                "label_issue": issue,
                "in_reference": bool(ref),
                "archive_nbacom_id": p.get("archive_nbacom_id"),
                "calib_s4": calibration.get((leg.player, leg.stat, leg.line))
                if leg.p_s4 is None
                else leg.p_s4,
                "ref_s4": float(ref["p_s4"]) if ref.get("p_s4") else None,
                "ref_p_ms4": float(ref["p_ms4"]) if ref.get("p_ms4") else None,
                "new": float(ref["p_new"]) if ref.get("p_new") else None,
            }
        )
    return dict(
        date=str(day),
        tag=tag,
        game_id=eid,
        snapshot=sid,
        sha256=hashes,
        decision=info["created"].isoformat(),
        final_at=known_at,
        phase=pkg["meta"]["season_phase"],
        players=players,
        legs=result,
        return_confirmations={
            team: [[v, t.isoformat()] for v, t in entries] for team, entries in confirmations.items()
        },
        ou=odds.get("player_props_two_way") or {},
    )


def main():
    finals, started, future, prior_boxes = current_finals()
    refs = frozen_comparison()
    counts = Counter()
    if model.minutes_mode() != "m3":
        raise ValueError("expected frozen M3 minutes mode")
    with C.output("games.jsonl") as out, C.output("coverage.csv") as audit:
        w = csv.writer(audit)
        w.writerow(["date", "game", "status", "details"])
        for offset in range((C.CUTOFF - C.START).days):
            day = C.START + timedelta(days=offset)
            if not C.dev(day):
                continue
            publications, final = B.publication_rows(day)
            tags = sorted(set(publications) | {t for d, t in finals if d == day})
            for tag in tags:
                try:
                    if tag not in publications:
                        raise ValueError("missing_decision_observation")
                    if (day, tag) not in finals:
                        raise ValueError("missing_dev_box")
                    pkg, odds, sid, hashes = B.decision(day, tag, publications[tag])
                    game = game_record(
                        day,
                        tag,
                        pkg,
                        odds,
                        sid,
                        hashes,
                        publications[tag][sid],
                        final[tag],
                        finals[day, tag],
                        started,
                        future,
                        refs,
                        prior_boxes,
                    )
                except (FileNotFoundError, ValueError, KeyError) as exc:
                    w.writerow([day, tag, "unavailable", str(exc)])
                    counts[str(exc)] += 1
                    continue
                out.write(json.dumps(game, allow_nan=False, separators=(",", ":")) + "\n")
                w.writerow([day, tag, "rebuilt", sid])
                counts["rebuilt"] += 1
            print(day, counts["rebuilt"], flush=True)
        if not counts["rebuilt"]:
            raise ValueError("no matched dev games")
    print(dict(counts), flush=True)


if __name__ == "__main__":
    main()
