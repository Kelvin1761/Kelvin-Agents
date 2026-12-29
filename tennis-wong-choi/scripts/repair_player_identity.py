#!/usr/bin/env python3
"""Audit or repair the December 2026 tennis identity incidents. Default is read-only."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "src"))

from tennis_wc.model.elo_builder import rebuild_all_ratings
from tennis_wc.model.features.big_match import calculate_big_match_stats
from tennis_wc.model.features.bo_format import calculate_bo_format_stats
from tennis_wc.model.features.opponent_rank_buckets import calculate_player_rank_bucket_stats
from tennis_wc.model.features.round_labels import normalise_round
from tennis_wc.model.features.round_performance import calculate_round_stats
from tennis_wc.model.features.tournament_level import calculate_tournament_level_stats
from tennis_wc.sources import official_identity as official
from tennis_wc.sources.entity_mapping import PlayerIdentityConflict
from tennis_wc.sources.identity import merge_holds, terminal_canonical_id
from tennis_wc.sources.fixture_versions import upsert_fixture
from tennis_wc.sources.ingest_odds import _row_start_time_utc
from tennis_wc.sources.ingest_rankings import ranking_holds, ranking_target, write_ranking_row
from tennis_wc.sources.name_matching import normalise_player_name as norm
from tennis_wc.sources.ranking_dates import normalise_ranking_date
from tennis_wc.sources.raw_response_store import utc_now
from tennis_wc.store.history_observations import PUBLIC, history_event_key
from tennis_wc.store.payload_archive import read_payload
from tennis_wc.store.ranking_reads import RankingReader, has_newer_official_rank

# The ids are incident selectors. A different snapshot must prove both names,
# the old merge receipt and a separate entry for each on the same official list.
SPLITS = [(1180, "Toby Samuel", 18527, "Stefan Kozlov", "Stefan Kozlov"),
          (471, "Joao Lucas Reis Da Silva", 1662, "Joao Silva", "Joao Lucas Reis Da Silva")]


def connect(path, mode):
    conn = sqlite3.connect(path.resolve().as_uri() + "?mode=" + mode, uri=True, timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


def payload(conn, rid):
    row = conn.execute("SELECT response_json FROM raw_api_responses WHERE id=?", (rid,)).fetchone()
    body = read_payload(conn, "raw_response", rid, row[0]) if row else ""
    return json.loads(body) if body else None


def publications(conn, reader, today):
    """Latest verified official publication per tour (provider fallback receipts are skipped)."""
    return {tour: book for tour in ("ATP", "WTA")
            if (book := official.latest_publication(conn, reader, tour, today))}


def split_plan(conn, pubs):
    splits, held, entries = [], [], defaultdict(list)
    if "ATP" in pubs:
        provider, rid, rows = pubs["ATP"]
        source_keys = Counter(row.get("player_id") for row in rows)
        for row in rows:
            if official.authority(row) == official.ATP:
                entries[norm(row["player_name"])].append(row)
    for pid, name, child, short, logged_name in SPLITS:
        a, b = [conn.execute("SELECT * FROM players WHERE id=?", (i,)).fetchone() for i in (pid, child)]
        if not a and not b:
            continue
        log = conn.execute("""SELECT * FROM player_merge_log WHERE duplicate_id=? ORDER BY id DESC LIMIT 1""",
                           (child,)).fetchone()
        if not (a and b and log and log["canonical_player_id"] == pid and log["merged_at"]
                and norm(log["canonical_name"]) == norm(logged_name) and norm(log["duplicate_name"]) == norm(short)
                and norm(a["name"]) == norm(name) and norm(b["name"]) == norm(short)
                and a["tour"] == b["tour"] == "ATP" and a["canonical_player_id"] is None
                and b["canonical_player_id"] in (None, pid)
                and len(entries[norm(name)]) == len(entries[norm(short)]) == 1):
            held.append({"id": pid, "reason": "split requires original receipt and both official entries"})
            continue
        pair = [entries[norm(n)][0] for n in (name, short)]
        bindings = [conn.execute("""SELECT internal_entity_id,entity_name FROM provider_entities
                    WHERE provider_name=? AND entity_type='player' AND provider_entity_id=?""",
                    (provider, row["player_id"])).fetchone() for row in pair]
        if any(source_keys[row["player_id"]] != 1 or binding and
               (binding[0] not in (pid, child) or norm(binding[1]) != norm(row["player_name"]))
               for binding, row in zip(bindings, pair)):
            held.append({"id": pid, "reason": "shared or contradictory official key"})
            continue
        alias = conn.execute("SELECT * FROM player_aliases WHERE alias_norm=?", (norm(short),)).fetchone()
        if alias and alias["canonical_player_id"] not in (pid, child):
            held.append({"id": pid, "reason": "alias belongs to another player"})
            continue
        splits.append(dict(parent=pid, child=child, name=name, child_name=short, unmerge=b["canonical_player_id"] == pid,
                           alias_change=not alias or alias["canonical_player_id"] != child, raw_id=rid,
                           provider=provider, keys=[r["player_id"] for r in pair], log=log["id"]))
    return splits, held


def source_sides(item, provider, tour):
    if provider in PUBLIC:
        event = item.get("tourney_id")
        day = normalise_ranking_date(item.get("tourney_date"))
        for win, side, opp in [(1, "winner", "loser"), (0, "loser", "winner")]:
            ref = f"{tour}-{event}-{item.get('match_num')}-{side}"
            yield ref, day, event, win, item.get(side+"_name"), item.get(opp+"_name"), item.get(side+"_id"), item.get(opp+"_id")
    elif item.get("tour") == tour and item.get("won") in (True, False):
        yield (str(item.get("id")), item.get("match_date"), item.get("tournament_id"), int(item["won"]),
               item.get("player_name"), item.get("opponent_name"), item.get("player_id"), item.get("opponent_id"))


def history_plan(conn, splits, pubs):
    """Index only the wanted source references, reading one retained response at a time."""
    names = {r[0]: norm(r[1]) for r in conn.execute("SELECT id,name FROM players")}
    owners = {s["parent"]: {norm(s["name"]): s["parent"], norm(s["child_name"]): s["child"]} for s in splits}
    related = conn.execute("SELECT name,tour,canonical_player_id FROM players WHERE id=1167").fetchone()
    if 1180 in owners and related and norm(related[0]) == names[1180] and related[1:] == ("ATP", None):
        owners[1167] = {names[1167]: 1167}
    published = {}
    if "ATP" in pubs:
        provider, _, rows = pubs["ATP"]
        for row in rows:
            if official.authority(row) != official.ATP:
                continue
            name = norm(row["player_name"])
            key = row["player_id"]
            link = conn.execute("""SELECT internal_entity_id FROM provider_entities WHERE provider_name=?
                AND entity_type='player' AND provider_entity_id=?""", (provider, key)).fetchone()
            if link:
                pid = terminal_canonical_id(conn, link[0])
                if names.get(pid) == name:
                    published[name] = pid if name not in published else None
    wanted = {}
    by_raw = defaultdict(list)
    for parent in owners:
        for rec in conn.execute("SELECT * FROM player_match_history WHERE player_id=? OR opponent_id=?", (parent, parent)):
            row = dict(rec)
            if row["id"] in wanted:
                continue
            ref = row["source_match_ref"] or row["provider_match_id"].split("::retired::")[0]
            row["ref"] = ref
            wanted[row["id"]] = row
            by_raw[row["raw_response_id"]].append(row)
    votes = defaultdict(set)
    evidence = {}
    fallback = defaultdict(list)

    def collect(rid, rows, items):
        index = defaultdict(list)
        for h in rows:
            index[(h["ref"], h["match_date"], h["tournament_external_id"], h["won"])].append(h)
        for item in items:
            if not isinstance(item, dict):
                continue
            for ref, day, event, win, player, opponent, source_id, other_id in source_sides(item, rows[0]["source_provider"], "ATP"):
                for h in index.get((ref, day, event, win), ()):
                    if normalise_round(item.get("round")) != normalise_round(h["round"]):
                        continue
                    fact = ((norm(player), str(source_id or "")), (norm(opponent), str(other_id or "")))
                    votes[h["id"]].add(fact)
                    evidence[h["id"], fact] = rid

    for rid, rows in by_raw.items():
        raw = conn.execute("SELECT provider_name,endpoint FROM raw_api_responses WHERE id=? AND status_code=200", (rid,)).fetchone()
        if not raw:
            continue
        rows = [h for h in rows if h["source_provider"] == raw[0] and h["tour"] == "ATP"]
        if not rows:
            continue
        items = payload(conn, rid)
        if isinstance(items, list):
            collect(rid, rows, items)
        elif items is None:
            fallback[tuple(raw)].extend(rows)
    # A destructively pruned receipt is never treated as an empty season.
    # Revisions must agree on the same ref, date, event, round, side AND opponent.
    for (provider, endpoint), rows in fallback.items():
        for (rid,) in conn.execute("SELECT id FROM raw_api_responses WHERE provider_name=? AND endpoint=? AND status_code=200",
                                   (provider, endpoint)):
            items = payload(conn, rid)
            if isinstance(items, list):
                collect(rid, rows, items)

    # ESPN normalises both feeds from the same competition id and the same
    # competitors[0:2]. A fixture receipt can prove the side of a pruned result.
    for h in wanted.values():
        if votes[h["id"]] or h["source_provider"] != "composite" or not h["ref"].endswith(("-1", "-2")):
            continue
        event, pos = h["ref"].rsplit("-", 1)
        for (rid,) in conn.execute("""SELECT r.id FROM matches m JOIN raw_api_responses r ON r.id=m.raw_response_id
                WHERE m.source_provider=? AND m.provider_match_id=? AND m.match_date=?
                AND r.provider_name=m.source_provider AND r.status_code=200 AND r.endpoint='/mock/upcoming-matches'""",
                (h["source_provider"], event, h["match_date"])):
            for item in payload(conn, rid) or []:
                if (str(item.get("id")) != event or item.get("match_date") != h["match_date"]
                        or item.get("tour") != h["tour"] or item.get("tournament_id") != h["tournament_external_id"]
                        or normalise_round(item.get("round")) != normalise_round(h["round"])):
                    continue
                side, opp = ("a", "b") if pos == "1" else ("b", "a")
                fact = tuple((norm(item.get(f"player_{x}_name")), str(item.get(f"player_{x}_id") or "")) for x in (side, opp))
                votes[h["id"]].add(fact)
                evidence[h["id"], fact] = rid

    decisions = []
    for hid, h in wanted.items():
        facts = votes[hid]
        for side, opposite in (("player_id", "opponent_id"), ("opponent_id", "player_id")):
            pid, other = h[side], h[opposite]
            if pid not in owners:
                continue
            d = dict(id=hid, side=side, old=pid, other=other, day=h["match_date"], status=h["history_status"], won=h["won"],
                     ref=h["ref"], original_raw=h["raw_response_id"], provider=h["source_provider"])
            decisions.append(d)
            if len(facts) != 1:
                d["reason"] = "source conflict" if facts else "no matching source row"
                continue
            fact, = facts
            (own, key), (opp, _) = fact if side == "player_id" else fact[::-1]
            d.update(raw_id=evidence[hid, fact], source_name=own, source_key=key, source_opponent=opp)
            if not opp or opp != names.get(other) and opp not in owners.get(other, {}):
                d["reason"] = "source opponent disagrees"
                continue
            if own in owners[pid]:
                d["to"] = owners[pid][own]
                continue
            # A third person on a polluted row needs a separately identified
            # target AND either their source key or a reciprocal named record.
            target = published.get(own)
            if target and other not in owners and target != other:
                mapped = conn.execute("""SELECT internal_entity_id,entity_name FROM provider_entities WHERE
                    provider_name=? AND entity_type='player' AND provider_entity_id=?""", (d["provider"], key)).fetchone()
                mirror = conn.execute("""SELECT id FROM player_match_history WHERE player_id=? AND opponent_id=?
                    AND match_date=? AND source_provider=? AND tournament_external_id=? AND won<>?
                    AND history_status='ACTIVE' AND coalesce(source_match_ref,provider_match_id)=? LIMIT 1""",
                    (other if side=="player_id" else target, target if side=="player_id" else other,
                     h["match_date"], d["provider"], h["tournament_external_id"], h["won"],
                     opposite_ref(d["ref"]))).fetchone()
                if (mapped and terminal_canonical_id(conn, mapped[0]) == target and norm(mapped[1]) == own) or mirror:
                    d["to"] = target
                    d["corroboration"] = f"mirror {mirror[0]}" if mirror else f"provider key {key}"
                    continue
            d["reason"] = "third-party identity lacks independent match or key"
    # A second Toby row contains both older editions of his matches and unrelated
    # source rows. Transfer an individual occurrence only on a corroborated actor key.
    anchors = {(d["provider"], d["source_key"]): d["raw_id"] for d in decisions
               if d["old"] == d.get("to") == 1180 and d["source_key"]}
    for d in decisions:
        if d["old"] == d.get("to") == 1167:
            anchor = anchors.get((d["provider"], d["source_key"]))
            if anchor is not None:
                d.update(to=1180, corroborating_raw=anchor)
            else:
                d["separate_id_reason"] = "no matching source actor key on the officially identified Toby"
    reconcile_history(conn, decisions, wanted, names)
    return decisions


def opposite_ref(ref):
    if ref.endswith("-winner"):
        return ref[:-7] + "-loser"
    if ref.endswith("-loser"):
        return ref[:-6] + "-winner"
    if ref.endswith(("-1", "-2")):
        return ref[:-1] + ("2" if ref.endswith("-1") else "1")
    return None


def reconcile_history(conn, decisions, wanted, names):
    by_id = defaultdict(list)
    for d in decisions:
        by_id[d["id"]].append(d)
    # Hold both perspectives where their evidence names different owners.
    groups = defaultdict(list)
    for d in decisions:
        ref = d["ref"]
        key = min(ref, opposite_ref(ref) or ref)
        groups[(d["provider"], d["day"], d["old"], d["other"], key, d["status"],
                d["side"] if d["old"] == d["other"] else "")].append(d)
    for group in groups.values():
        if len({d.get("to") for d in group}) > 1:
            for d in group:
                d.pop("to", None)
                d["reason"] = "paired perspectives disagree"

    for hid, sides in by_id.items():
        row = dict(wanted[hid])
        if any("to" not in d for d in sides):
            for d in sides:
                d.pop("to", None)
                d.setdefault("reason", "unresolved opposite side")
            continue
        if all(d["old"] == d["to"] for d in sides):
            continue
        for d in sides:
            row[d["side"]] = d["to"]
        if row["player_id"] == row["opponent_id"]:
            for d in sides:
                d.pop("to", None)
                d["reason"] = "repair would create a self-match"
            continue
        event = history_event_key(row, row["ref"])
        peers = conn.execute("""SELECT * FROM player_match_history WHERE player_id=? AND opponent_id=? AND source_provider=?
            AND tournament_external_id=? AND tour=? AND id<>? AND history_status='ACTIVE'""",
            (row["player_id"], row["opponent_id"], row["source_provider"], row["tournament_external_id"],
             row["tour"], hid))
        duplicates, conflicts = [], []
        for peer in peers:
            if any(d.get("to", d["old"]) != d["old"] for d in by_id.get(peer["id"], [])):
                continue  # This peer is moving elsewhere in the same transaction.
            reference = peer["source_match_ref"] or peer["provider_match_id"]
            peer_event = peer["canonical_event_key"] or history_event_key(dict(peer), reference)
            if peer_event != event and reference != row["ref"]:
                continue
            same = (peer["won"] == row["won"] and normalise_round(peer["round"]) == normalise_round(row["round"])
                    and (peer_event == event or peer["match_date"] == row["match_date"]))
            (duplicates if same else conflicts).append(peer["id"])
        if row["history_status"] == "ACTIVE":
            for d in sides:
                if conflicts:
                    d.pop("to", None)
                    d["reason"] = "existing event conflicts with split"
                elif duplicates:
                    d["superseded_by"] = duplicates

    # A formerly invalid self-match can be a third copy of a real match:
    # preserve the existing two-sided match, never add a second Elo win.
    for hid, sides in by_id.items():
        original = wanted[hid]
        if original["player_id"] != original["opponent_id"] or any("to" not in d for d in sides):
            continue
        target_names = {d["side"]: d["source_name"] for d in sides}
        for other_id, other_sides in by_id.items():
            peer = wanted[other_id]
            if (other_id == hid or peer["history_status"] != "ACTIVE" or peer["player_id"] == peer["opponent_id"]
                    or any("to" not in d for d in other_sides)
                    or any(original[k] != peer[k] for k in ("source_provider","match_date",
                                                            "tournament_external_id","ref","won"))):
                continue
            pair = {key: names.get(peer[key]) for key in ("player_id","opponent_id")}
            pair.update({d["side"]: d["source_name"] for d in other_sides})
            if pair == target_names:
                for d in sides:
                    d["superseded_by"] = [other_id]
                break


def ranking_plan(conn, pubs, reader, splits):
    changes, held = [], []
    split_names = {norm(s[k]) for s in splits for k in ("name", "child_name")}
    books = {t: {norm(r.get("player_name")) for r in rows if official.authority(r)}
             for t, (_, _, rows) in pubs.items()}
    for tour, (provider, rid, rows) in pubs.items():
        rejected = ranking_holds(conn, provider, rows, reader, rid)
        for i, row in enumerate(rows):
            name = row.get("player_name")
            if norm(name) in split_names:
                continue
            base = dict(provider=provider, key=row.get("player_id"), raw_id=rid, published=row["ranking_date"],
                        published_name=name)
            if i in rejected:
                held.append(dict(base, reason=rejected[i]))
                continue
            _, change = ranking_target(conn, provider, row, reader, rid)
            if change:
                if norm(name) in books.get("ATP" if tour == "WTA" else "WTA", set()):
                    held.append(dict(base, reason="both official tours publish this full name"))
                else:
                    changes.append(dict(base, **asdict(change)))
    return changes, held


def cross_tour_plan(conn, reader, changes):
    """Audit both ends of every ATP/WTA pointer, including players off the current list."""
    links = conn.execute("""SELECT d.id,d.name,d.tour,p.id,p.name,p.tour FROM players d
        JOIN players p ON p.id=d.canonical_player_id
        WHERE d.tour IN ('ATP','WTA') AND p.tour IN ('ATP','WTA') AND d.tour<>p.tour""").fetchall()
    names = {norm(r[4]) for r in links}
    evidence = defaultdict(dict)
    seen_blobs = set()
    today = utc_now()[:10]
    if links:
        for provider, rid in conn.execute("""SELECT provider_name,id FROM raw_api_responses WHERE endpoint='/rankings'
                AND status_code=200 AND entity_external_id IN ('ATP','WTA') ORDER BY id DESC"""):
            # Archived repeated publications share their verified bytes.
            if conn.execute("SELECT 1 FROM sqlite_master WHERE name='retained_payload_refs'").fetchone():
                ref = conn.execute("SELECT sha256 FROM retained_payload_refs WHERE kind='raw_response' AND row_id=?", (rid,)).fetchone()
                if ref and ref[0] in seen_blobs:
                    continue
                if ref:
                    seen_blobs.add(ref[0])
            rows = payload(conn, rid)
            if not isinstance(rows, list) or not rows:
                continue
            source = (rows[0].get("raw") or {}).get("source")
            day = normalise_ranking_date(rows[0].get("ranking_date"))
            if source not in (official.ATP, official.WTA) or not day or day > today or reader.receipt_issue(rid, source, day):
                continue
            counts = Counter(norm(r.get("player_name")) for r in rows)
            keys = Counter(r.get("player_id") for r in rows)
            for row in rows:
                name = norm(row.get("player_name"))
                if name in names and official.authority(row) == source:
                    key = (row["tour"], row["player_id"])
                    if counts[name] > 1 or keys[row["player_id"]] > 1:
                        evidence[name]["collision"] = None
                    evidence[name].setdefault(key, (provider, rid, row))
    handled = {r["player_id"] for r in changes if r["tour"] != r["old_tour"]}
    result, held = {}, []
    for child, spelling, child_tour, parent, canonical, parent_tour in links:
        facts = evidence[norm(canonical)]
        try:
            if len(facts) != 1 or "collision" in facts or norm(spelling) != norm(canonical):
                raise PlayerIdentityConflict("missing, ambiguous or conflicting official full name")
            provider, rid, row = next(iter(facts.values()))
            change = official.correction(conn, provider, row, reader, rid)
            if not change or change.player_id != parent or parent != terminal_canonical_id(conn, parent):
                raise PlayerIdentityConflict("official entry identifies another target")
            official.verify_merge_path(conn, child, parent, {norm(canonical)})
            pid, old = (child, child_tour) if row["tour"] == parent_tour else (parent, parent_tour)
            if pid not in handled:
                result[pid] = dict(player_id=pid, name=canonical, old_tour=old, tour=row["tour"],
                                   key=row["player_id"], raw_id=rid, published=row["ranking_date"])
        except PlayerIdentityConflict as exc:
            held.append(dict(child=child, target=parent, name=canonical, reason=str(exc)))
    return list(result.values()), held, len(links)


def mapping_plan(conn, splits):
    moves, held = [], []
    for s in splits:
        for p, k, label, old in conn.execute("""SELECT provider_name,provider_entity_id,entity_name,internal_entity_id
                FROM provider_entities WHERE entity_type='player' AND internal_entity_id IN (?,?)""", (s["parent"], s["child"])):
            owners = {norm(s["name"]): s["parent"], norm(s["child_name"]): s["child"]}
            target = owners.get(norm(label))
            if target is None:
                held.append(dict(provider=p, key=k, old=old, name=label, reason="provider label outside split"))
            elif old != target:
                moves.append(dict(provider=p, key=k, old=old, name=label, to=target))
        for key, target, name in zip(s["keys"], [s["parent"], s["child"]], [s["name"], s["child_name"]]):
            existing = conn.execute("SELECT internal_entity_id,entity_name FROM provider_entities WHERE provider_name=? "
                                    "AND entity_type='player' AND provider_entity_id=?", (s["provider"], key)).fetchone()
            if not existing:
                moves.append(dict(provider=s["provider"], key=key, old=None, name=name, to=target))
    # Correct a stale label without changing its owner only when every retained
    # season-file occurrence agrees with the official target across tournaments.
    keys = {m["key"] for m in held if m["provider"] == "tennismylife_history"}
    claims = {key: defaultdict(dict) for key in keys}
    if keys:
        seen = set()
        for (rid,) in conn.execute("""SELECT id FROM raw_api_responses WHERE provider_name='tennismylife_history'
                AND entity_type='match_history' AND status_code=200 ORDER BY id"""):
            stored = conn.execute("SELECT response_json FROM raw_api_responses WHERE id=?", (rid,)).fetchone()[0]
            body = read_payload(conn, "raw_response", rid, stored)
            if not body:
                continue
            digest = hashlib.sha256(body.encode()).digest()
            if digest in seen:
                continue
            seen.add(digest)
            for item in json.loads(body):
                for side in ("winner", "loser"):
                    key = str(item.get(side+"_id"))
                    if key in claims and item.get("tourney_id"):
                        claims[key][norm(item.get(side+"_name"))].setdefault(item["tourney_id"], rid)
    for m in held[:]:
        facts = claims.get(m["key"], {})
        m["source_names"] = {name: len(events) for name, events in facts.items()}
        target_name = next((s["name"] for s in splits if s["parent"] == m["old"]), None)
        events = facts.get(norm(target_name), {})
        if len(facts) == 1 and len(events) >= 2:
            held.remove(m)
            moves.append({**m, "old_name": m["name"], "name": target_name, "to": m["old"],
                          "evidence": events, "reason": "source key consistently names the existing official target"})
    return moves, held


def fixture_plan(conn, splits):
    """Use the original fixture receipt; retain priced versions and their child evidence."""
    changes, held = [], []
    for s in splits:
        owners = {norm(s["name"]):s["parent"], norm(s["child_name"]):s["child"]}
        for m in conn.execute("""SELECT m.*,a.name a_name,b.name b_name FROM matches m JOIN players a ON a.id=m.player_a_id
                JOIN players b ON b.id=m.player_b_id WHERE (m.player_a_id=? OR m.player_b_id=?) AND m.fixture_status='ACTIVE'""",
                (s["parent"], s["parent"])):
            rid = m["raw_response_id"]
            raw = conn.execute("SELECT * FROM raw_api_responses WHERE id=? AND provider_name=? AND status_code=200",
                               (rid, m["source_provider"])).fetchone()
            sides = set()
            items = payload(conn, rid) if raw else None
            for item in items or []:
                if raw["endpoint"] == "/mock/odds":
                    if (m["provider_match_id"] != f"sportsbet-{item.get('event_id')}"
                            or json.loads(raw["request_params_json"]).get("date") != m["match_date"]
                            or not m["start_time_utc"] or m["start_time_utc"] != _row_start_time_utc(item)):
                        continue
                elif raw["endpoint"] == "/mock/upcoming-matches":
                    if (str(item.get("id")) != m["provider_match_id"] or item.get("match_date") != m["match_date"]
                            or item.get("tour") != m["tour"]):
                        continue
                else:
                    continue
                a, b = norm(item.get("player_a_name")), norm(item.get("player_b_name"))
                for src_a, src_b in ((a,b),(b,a)):
                    if m["player_a_id"] == s["parent"] and src_a in owners and src_b == norm(m["b_name"]):
                        sides.add(("player_a_id",owners[src_a]))
                    if m["player_b_id"] == s["parent"] and src_b in owners and src_a == norm(m["a_name"]):
                        sides.add(("player_b_id",owners[src_b]))
            d = dict(match_id=m["id"], old=s["parent"], raw_id=rid)
            if len(sides) != 1:
                held.append(dict(d, reason="fixture source time or participants unverified"))
                continue
            side, target = sides.pop()
            if target == s["parent"]:
                continue
            if conn.execute("SELECT 1 FROM match_results WHERE match_id=? LIMIT 1", (m["id"],)).fetchone():
                held.append(dict(d, side=side, to=target, reason="settled fixture needs independent result attribution"))
            else:
                changes.append(dict(d, side=side, to=target))
    return changes, held


def historical_ranks(conn, splits, history):
    """Identify a stored ranking by exact source, publication date, rank and available points."""
    by_raw = defaultdict(list)
    owners = {}
    for s in splits:
        pid = s["parent"]
        owners[pid] = {norm(s["name"]): pid, norm(s["child_name"]): s["child"]}
        for row in conn.execute("SELECT * FROM rankings_history WHERE player_id=?", (pid,)):
            by_raw[row["raw_response_id"]].append(dict(row))
    for h in history:
        if h["old"] in owners and h.get("corroboration") and "to" in h:
            owners[h["old"]][h["source_name"]] = h["to"]
    moves, held = [], []
    for rid, rows in by_raw.items():
        raw = conn.execute("SELECT provider_name,endpoint FROM raw_api_responses WHERE id=?", (rid,)).fetchone()
        wanted = {normalise_ranking_date(r["ranking_date"]) for r in rows}
        facts = defaultdict(set)
        for item in payload(conn, rid) or []:
            if not isinstance(item, dict):
                continue
            if raw["provider_name"] in PUBLIC:
                day = normalise_ranking_date(item.get("tourney_date"))
                if day not in wanted:
                    continue
                sides = [(item.get(k+"_rank"), item.get(k+"_rank_points"), item.get(k+"_name"), raw["provider_name"])
                         for k in ("winner","loser")]
            elif raw["endpoint"] in ("/rankings", "/mock/rankings") and item.get("tour") == "ATP":
                day = normalise_ranking_date(item.get("ranking_date"))
                if day not in wanted:
                    continue
                sides = [(item.get("rank"), item.get("ranking_points"), item.get("player_name"),
                          (item.get("raw") or {}).get("source"))]
            else:
                continue
            for rank, points, name, source in sides:
                if str(rank).isdigit():
                    facts[day, int(rank)].add((norm(name), str(points or ""), source))
        for row in rows:
            names = {name for name, points, source in facts[normalise_ranking_date(row["ranking_date"]),row["rank"]]
                     if (row["ranking_points"] is None or str(row["ranking_points"] or "") == points)
                     and (row["source_provider"] in (raw["provider_name"], source) if raw else False)}
            name = next(iter(names)) if len(names)==1 else None
            pid = owners[row["player_id"]].get(name)
            result = dict(id=row["id"], old=row["player_id"], raw_id=rid, day=row["ranking_date"], source_name=name)
            if not pid or row["tour"] != "ATP":
                held.append(dict(result, reason="no unique dated ranking fact"))
            elif pid != row["player_id"]:
                collision = conn.execute("""SELECT 1 FROM rankings_history WHERE player_id=? AND tour=?
                    AND ranking_date=? AND source_provider=?""", (pid, row["tour"], row["ranking_date"], row["source_provider"])).fetchone()
                if collision:
                    held.append(dict(result, reason="destination already has a ranking for that publication"))
                else:
                    moves.append(dict(result, to=pid))
    return moves, held


def ranking_replays(conn, pubs, splits, changes):
    """Only restore the affected players' published ranks, from the exact original rows."""
    targets = {r["key"]: r["player_id"] for r in changes}
    for s in splits:
        targets.update(zip(s["keys"], (s["parent"], s["child"])))
    out = []
    for tour, (provider, rid, rows) in pubs.items():
        for row in rows:
            pid = targets.get(row["player_id"])
            if pid is None:
                continue
            saved = conn.execute("""SELECT rank,raw_response_id FROM rankings_history WHERE player_id=?
                AND tour=? AND ranking_date=? AND source_provider=?""",
                (pid, tour, row["ranking_date"], official.authority(row))).fetchone()
            current = conn.execute("SELECT current_rank FROM players WHERE id=?", (pid,)).fetchone()[0]
            if saved and tuple(saved) == (row["rank"], rid) and current == row["rank"]:
                continue
            if has_newer_official_rank(conn, pid, row["tour"], row["ranking_date"]):
                continue
            out.append(dict(player_id=pid, provider=provider, raw_id=rid, row=row))
    return out


def plan(conn):
    reader = RankingReader(conn)
    pubs = publications(conn, reader, utc_now()[:10])
    splits, held = split_plan(conn, pubs)
    history = history_plan(conn, splits, pubs)
    fixtures, fixture_held = fixture_plan(conn, splits)
    old_ranks, old_rank_held = historical_ranks(conn, splits, history)
    changes, ranking_held = ranking_plan(conn, pubs, reader, splits)
    tours, tour_held, n_links = cross_tour_plan(conn, reader, changes)
    mappings, mapping_held = mapping_plan(conn, splits)
    replays = ranking_replays(conn, pubs, splits, changes)
    stay = [d for d in history if d["side"] == "player_id" and d.get("to", d["old"]) == 1180]
    confirmed = [d for d in stay if d.get("to") == 1180]
    active_confirmed = [d for d in confirmed if d["status"] == "ACTIVE" and not d.get("superseded_by")]

    def count_dates(rows):
        return dict(rows=len(rows), earliest=min((r["day"] for r in rows), default=None))
    related = []
    for pid, expected in ((1167, "Toby Samuel"), (6936, "Kozlov S.")):
        row = conn.execute("SELECT name,canonical_player_id FROM players WHERE id=?", (pid,)).fetchone()
        if not row or norm(row[0]) != norm(expected):
            continue
        n, first = conn.execute("SELECT count(*),min(match_date) FROM player_match_history WHERE player_id=? AND history_status='ACTIVE'",
                                (pid,)).fetchone()
        report = dict(id=pid, name=row[0], canonical_player_id=row[1], active=n, earliest=first)
        if pid == 1167:
            checked = [d for d in history if d["old"] == pid and d["side"] == "player_id" and d["status"] == "ACTIVE"]
            report["transferred"] = count_dates([d for d in checked if d.get("to") == 1180])
            report["unproven"] = [d["id"] for d in checked if d.get("to") != 1180]
        else:
            report["unproven"] = [r[0] for r in conn.execute(
                "SELECT id FROM player_match_history WHERE player_id=? AND history_status='ACTIVE' ORDER BY id", (pid,))]
            report["reason"] = "scoreboard surname and initial alone cannot authorize a merge"
        related.append(report)
    existing_holds = merge_holds(conn)
    holds = [r["id"] for r in related if r["unproven"] and r["id"] not in existing_holds
             and any(s["parent"] == 1180 for s in splits)]
    summary = dict(merge_holds=len(holds), fixture_versions=len(fixtures), fixtures_held=len(fixture_held), restored_ranks=len(replays), historical_ranks_moved=len(old_ranks),
                   historical_ranks_unproven=len(old_rank_held), history_moves=len({d["id"] for d in history if d["old"] != d.get("to", d["old"])}),
                   history_unproven=len({d["id"] for d in history if "to" not in d}),
                   duplicates_retired=len({d["id"] for d in history if d.get("superseded_by")}),
                   tour_corrections=dict(Counter(f"{c['old_tour']}->{c['tour']}" for c in [*changes, *tours] if c["tour"] != c["old_tour"])),
                   renames=sum(c["old_name"] != c["name"] for c in changes), rankings_held=len(ranking_held),
                   cross_tour_links=n_links, cross_tour_unproven=len(tour_held),
                   unmerge=sum(s["unmerge"] for s in splits), aliases=sum(s["alias_change"] for s in splits),
                   mappings=len(mappings), mappings_held=len(mapping_held),
                   toby_retained=count_dates(stay), toby_confirmed=count_dates(confirmed),
                   toby_active_retained=count_dates([d for d in stay if d["status"] == "ACTIVE" and not d.get("superseded_by")]),
                   toby_active_confirmed=count_dates(active_confirmed),
                   toby_distinct_date_opponent_result=len({(d["day"], d["source_opponent"], d["won"]) for d in active_confirmed}))
    return dict(as_of_utc=utc_now(), summary=summary, merge_holds=holds, fixtures=fixtures, fixture_held=fixture_held, related=related, replays=replays, historical_ranks=old_ranks, historical_rank_held=old_rank_held, splits=splits, split_held=held, history=history, rankings=changes,
                tours=tours, tour_held=tour_held, ranking_held=ranking_held, mappings=mappings, mapping_held=mapping_held)


def rebuild_stats(conn, players, day):
    reader = RankingReader(conn)
    result = {}
    for table, dimensions, calculate in (
        ("player_opponent_rank_bucket_stats", (), calculate_player_rank_bucket_stats),
        ("player_big_match_stats", (), calculate_big_match_stats),
        ("player_bo_format_stats", ("format",), calculate_bo_format_stats),
        ("player_tournament_level_stats", ("tournament_level",), calculate_tournament_level_stats),
        ("player_round_stats", ("round", "tournament_level"), calculate_round_stats),
    ):
        total = 0
        cols = ",".join((*dimensions, "surface", "time_window"))
        for pid in sorted(players):
            scopes = {tuple(r) for r in conn.execute(f"SELECT DISTINCT {cols} FROM {table} WHERE player_id=?", (pid,))}
            if dimensions:
                for row in conn.execute(f"SELECT DISTINCT {','.join(dimensions)} FROM player_match_history "
                                        "WHERE player_id=? AND history_status='ACTIVE' AND match_date<?", (pid, day.isoformat())):
                    scopes.add((*row, None, "CAREER"))
            else:
                scopes.add((None, "CAREER"))
            conn.execute(f"DELETE FROM {table} WHERE player_id=?", (pid,))
            for scope in sorted(scopes, key=repr):
                *fields, surface, window = scope
                kwargs = {"ranking_reader": reader} if calculate is calculate_player_rank_bucket_stats else {"rank_at": reader.historical_rank}
                calculate(pid, *fields, surface, day, window, connection=conn, **kwargs)
                total += 1
        result[table] = total
    return result


def apply_plan(conn, out):
    now = utc_now()
    affected = set()
    if out["merge_holds"]:
        conn.execute("CREATE TABLE IF NOT EXISTS player_merge_holds(player_id INTEGER PRIMARY KEY, reason TEXT NOT NULL)")
        conn.executemany("INSERT INTO player_merge_holds VALUES (?, 'Unresolved source history in identity repair')",
                         [(pid,) for pid in out["merge_holds"]])
    for s in out["splits"]:
        if s["unmerge"]:
            conn.execute("UPDATE players SET canonical_player_id=NULL,updated_at=? WHERE id=?", (now, s["child"]))
            affected.update((s["child"], s["parent"]))
        if s["alias_change"]:
            conn.execute("""INSERT INTO player_aliases(alias_norm,canonical_player_id,source,created_at)
                VALUES (?,?,'official_ranking',?) ON CONFLICT(alias_norm) DO UPDATE SET
                canonical_player_id=excluded.canonical_player_id,source=excluded.source""", (norm(s["child_name"]), s["child"], now))
    for m in out["mappings"]:
        conn.execute("""INSERT INTO provider_entities(provider_name,entity_type,provider_entity_id,internal_entity_id,
            entity_name,confidence_score,created_at,updated_at) VALUES (?,'player',?,?,?,1,?,?)
            ON CONFLICT(provider_name,entity_type,provider_entity_id) DO UPDATE SET
            internal_entity_id=excluded.internal_entity_id,entity_name=excluded.entity_name,updated_at=excluded.updated_at""",
                     (m["provider"], m["key"], m["to"], m["name"], now, now))
    for row in out["tours"]:
        conn.execute("UPDATE players SET tour=?,updated_at=? WHERE id=?", (row["tour"], now, row["player_id"]))
        affected.add(row["player_id"])
    for r in out["rankings"]:
        change = official.Correction(**{k: r[k] for k in official.Correction.__dataclass_fields__})
        official.apply_correction(conn, change, r["provider"], r["key"], now)
        affected.add(change.player_id)
    for f in out["fixtures"]:
        data = dict(conn.execute("SELECT * FROM matches WHERE id=?", (f["match_id"],)).fetchone())
        data[f["side"]] = f["to"]
        if upsert_fixture(conn, data, now) == f["match_id"]:
            raise ValueError("fixture split must create a separate version")
    for row in out["historical_ranks"]:
        conn.execute("UPDATE rankings_history SET player_id=? WHERE id=?", (row["to"], row["id"]))
        affected.update((row["old"], row["to"]))
    reader = RankingReader(conn)
    publications_to_replay = {(r["provider"], r["raw_id"]) for r in out["replays"]}
    for provider, rid in publications_to_replay:
        rows = payload(conn, rid)
        held = ranking_holds(conn, provider, rows, reader, rid)
        replay_keys = {r["row"]["player_id"] for r in out["replays"] if r["raw_id"] == rid}
        if any(rows[i]["player_id"] in replay_keys for i in held):
            raise PlayerIdentityConflict("ranking replay conflicts after splitting identities")
    for r in out["replays"]:
        pid = write_ranking_row(conn, r["provider"], r["row"], r["raw_id"], now, reader)
        if pid != r["player_id"]:
            raise ValueError("ranking replay resolved a different player")
        affected.add(pid)
    by_row = defaultdict(list)
    for h in out["history"]:
        if h.get("to", h["old"]) != h["old"]:
            by_row[h["id"]].append(h)
    for hid, sides in sorted(by_row.items(), key=lambda item: not item[1][0].get("superseded_by")):
        row = dict(conn.execute("SELECT * FROM player_match_history WHERE id=?", (hid,)).fetchone())
        for h in sides:
            row[h["side"]] = h["to"]
            affected.update((h["old"], h["to"], h["other"]))
        h = sides[0]
        event, key, status = row["canonical_event_key"], row["provider_match_id"], row["history_status"]
        if event:
            event = history_event_key(row, h["ref"])
            key = event + ("-winner" if row["won"] else "-loser")
        if h.get("superseded_by"):
            status = "SUPERSEDED"
        if status != "ACTIVE" and (event or h.get("superseded_by")):
            key += f"::retired::{hid}"
        conn.execute("""UPDATE player_match_history SET player_id=?,opponent_id=?,canonical_event_key=?,
                     provider_match_id=?,history_status=?,opponent_elo=CASE WHEN opponent_id=? THEN opponent_elo END WHERE id=?""",
                     (row["player_id"], row["opponent_id"], event, key, status, row["opponent_id"], hid))
    if not affected:
        return {}
    previously_rated = {pid for pid in affected if conn.execute(
        "SELECT 1 FROM player_elo_history WHERE player_id=? LIMIT 1", (pid,)).fetchone()}
    rebuilt = rebuild_all_ratings(conn)
    for pid in previously_rated:
        if not conn.execute("SELECT 1 FROM player_elo_history_v2 WHERE player_id=? LIMIT 1", (pid,)).fetchone():
            conn.execute("UPDATE players SET overall_elo=NULL,surface_elo_json=NULL WHERE id=?", (pid,))
    rebuilt["statistics"] = rebuild_stats(conn, affected, datetime.now(timezone.utc).date())
    return rebuilt


def file_hash(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def fingerprint(conn):
    """Full logical digest. Detect later edits even when row counts and ids agree."""
    digest = hashlib.sha256()
    tables = []
    for row in conn.execute("SELECT type,name,sql FROM sqlite_master ORDER BY type,name"):
        digest.update(repr(tuple(row)).encode() + b"\n")
        if row[0] == "table":
            tables.append(row[1])
    for table in tables:
        quoted = '"' + table.replace('"', '""') + '"'
        digest.update(quoted.encode())
        for row in conn.execute(f"SELECT * FROM {quoted} NOT INDEXED"):
            digest.update(repr(tuple(row)).encode() + b"\n")
    return digest.hexdigest()


def exclusive(conn):
    # Retain the SQLite write lock between checking the state and using
    # sqlite3_backup (its destination must be outside a transaction).
    conn.execute("PRAGMA locking_mode=EXCLUSIVE")
    conn.execute("BEGIN EXCLUSIVE")
    conn.commit()


def run(db, *, apply=False, receipt=None):
    with closing(connect(db, "rw" if apply else "ro")) as conn:
        if not apply:
            conn.execute("BEGIN")
            return dict(mode="dry_run", db=str(db.resolve()), **plan(conn))
        if receipt is None:
            raise ValueError("apply needs a receipt path")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("BEGIN IMMEDIATE")
        backup = Path(str(receipt) + ".sqlite3")
        with receipt.open("x", encoding="utf-8") as record:
            meta = dict(mode="apply", db=str(db.resolve()), backup=str(backup.resolve()))
            try:
                with backup.open("xb"):
                    pass
                with closing(connect(db, "ro")) as source, closing(sqlite3.connect(backup)) as dest:
                    source.backup(dest)
                    if dest.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                        raise ValueError("backup failed verification")
                meta["backup_sha256"] = file_hash(backup)
                out = plan(conn)
                out["rebuilt"] = apply_plan(conn, out)
                out.update(meta, expected_state=fingerprint(conn))
                json.dump(out, record, ensure_ascii=False, indent=1)
                record.flush()
                os.fsync(record.fileno())
                conn.commit()
                return out
            except Exception as exc:
                conn.rollback()
                record.seek(0)
                record.truncate()
                json.dump(dict(meta, status="failed", error=str(exc)), record, ensure_ascii=False)
                raise


def rollback(db, receipt):
    record = json.loads(receipt.read_text(encoding="utf-8"))
    if "expected_state" not in record:
        raise ValueError("rollback requires a completed apply receipt")
    backup = Path(record["backup"])
    if record["db"] != str(db.resolve()) or db.samefile(backup) or file_hash(backup) != record["backup_sha256"]:
        raise ValueError("receipt or backup changed")
    with closing(connect(backup, "ro")) as saved, closing(connect(db, "rw")) as live:
        exclusive(live)
        if fingerprint(live) != record["expected_state"]:
            raise ValueError("database changed since repair; refusing to overwrite later work")
        saved.backup(live)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True, type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true")
    mode.add_argument("--rollback", type=Path, metavar="RECEIPT")
    parser.add_argument("--receipt", type=Path, help="new JSON path; the SQLite backup is stored beside it")
    args = parser.parse_args()
    if args.rollback:
        rollback(args.db, args.rollback)
        print("Rolled back")
        return
    if args.apply and args.receipt is None:
        parser.error("--apply requires --receipt")
    out = run(args.db, apply=args.apply, receipt=args.receipt)
    if not args.apply and args.receipt:
        with args.receipt.open("x", encoding="utf-8") as record:
            json.dump(out, record, ensure_ascii=False, indent=1)
    print(json.dumps(out["summary"] if args.receipt else out, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
