"""Bounded page-level ITF visible-snapshot diagnostic, not a result parser.

Snapshot text and anchors are flattened independently: they cannot establish a
match pair, attach a round or status to a player, identify a winner, or settle.
No athlete names or scores are returned. Input capture time is a local claim.
"""

from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
import re
from urllib.parse import urlsplit, parse_qs

ROOT = Path("/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/wc-itf-visible-20261220")
EVENTS = {
    "m-itf-chi-2026-008": ("m15-santiago/chi/2026", "M15 Santiago"),
    "w-itf-tha-2026-013": ("w15-hua-hin/tha/2026", "W15 Hua Hin"),
    "w-itf-nzl-2026-003": ("w50-tauranga/nzl/2026", "W50 Tauranga"),
}
WEEK = "14 Dec - 20 Dec 2026"
PLAYER_PATH = re.compile(r"^/en/players/[^/]+/(\d{5,12})/")
DATE = re.compile(r"^(Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday) (\d{1,2}) December 2026$")
CLOCK = re.compile(r"^(Starting at|Not Before|After Rest, Not Before) (\d{1,2}):(\d{2})$")
ROUNDS = {"Final", "Semi-final", "Quarter-final", "Round 1", "Round 2", "Round 3", "Round 4"}
FORMATS = {"Men's Singles", "Women's Singles", "Men's Doubles", "Women's Doubles"}
STATUSES = {"TO BE PLAYED", "RETIRED", "WALKOVER"}


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def read_snapshot(path):
    path = Path(path)
    if path.is_symlink() or not path.is_file():
        raise ValueError("unsafe snapshot")
    with path.open("rb") as stream:
        raw = stream.read(200_001)
    if len(raw) > 200_000:
        raise ValueError("snapshot byte budget")
    return json.loads(raw, object_pairs_hook=_pairs)


def parse_snapshot(data):
    if not isinstance(data, dict) or set(data) != {"url", "observed", "text", "anchors"}:
        raise ValueError("snapshot schema")
    try:
        stamp = datetime.fromisoformat(data["observed"].replace("Z", "+00:00"))
        if stamp.tzinfo is None or stamp.utcoffset() is None:
            raise ValueError("naive observation")
        stamp = stamp.astimezone(timezone.utc)
    except (AttributeError, TypeError, ValueError) as exc:
        raise ValueError("invalid observation") from exc
    if not isinstance(data["url"], str):
        raise ValueError("invalid URL")
    url = urlsplit(data["url"])
    if url.scheme != "https" or url.netloc != "www.world.tennis" or url.query or url.fragment:
        raise ValueError("untrusted URL")
    selected = None
    for key, (prefix, title) in EVENTS.items():
        for mode in ("draws-and-results", "order-of-play"):
            if url.path == f"/en/tournament/{prefix}/{key}/{mode}/":
                selected = (key, title, mode)
    if selected is None:
        raise ValueError("unregistered event")
    key, title, mode = selected
    text = data["text"]
    anchors = data["anchors"]
    if (
        not isinstance(text, str)
        or len(text.encode("utf-8")) > 100_000
        or not isinstance(anchors, list)
        or len(anchors) > 1000
    ):
        raise ValueError("content budget or schema")
    lines = [line.strip() for line in text.splitlines()]
    if sum(x.casefold() == title.casefold() for x in lines) != 1 or lines.count(WEEK) != 1:
        raise ValueError("event title or week mismatch")
    # These are page-level markers only. In particular, the official W50 order
    # page can include a concurrent men's competition: format/round markers do
    # not establish which event or player any row belongs to.
    start = next(i for i, x in enumerate(lines) if x.casefold() == title.casefold())
    body = lines[start:]
    status = Counter(x.upper() for x in body if x.upper() in STATUSES)
    rounds = Counter(x for x in body if x in ROUNDS)
    formats = Counter(x for x in body if x in FORMATS)
    dates = Counter()
    clocks = Counter()
    for x in body:
        date_match = DATE.fullmatch(x)
        if date_match:
            try:
                dt = datetime.strptime(x, "%A %d %B %Y").date()
                if dt.month == 12 and 14 <= dt.day <= 20 and dt.strftime("%A") == date_match[1]:
                    dates[dt.isoformat()] += 1
            except ValueError:
                pass
        clock = CLOCK.fullmatch(x)
        if clock and int(clock[2]) <= 23 and int(clock[3]) <= 59:
            clocks[f"{clock[1]} {int(clock[2]):02d}:{clock[3]}"] += 1
    ids = set()
    player_navigation = 0
    for anchor in anchors:
        if not isinstance(anchor, dict) or not isinstance(anchor.get("href"), str):
            raise ValueError("invalid anchor")
        href = urlsplit(anchor["href"])
        if "/players/" not in href.path:
            continue
        if href.scheme != "https" or href.netloc != "www.world.tennis":
            raise ValueError("untrusted player URL")
        found = PLAYER_PATH.match(href.path)
        if found:
            ids.add(found.group(1))
        else:
            player_navigation += 1
    return {
        "event_key": key,
        "page_type": mode,
        "week": WEEK,
        "observed_utc": stamp.isoformat(),
        "public_player_ids": sorted(ids),
        "player_link_nonmatching": player_navigation,
        "page_round_markers": dict(sorted(rounds.items())),
        "page_format_markers": dict(sorted(formats.items())),
        "page_explicit_status_markers": dict(sorted(status.items())),
        "page_date_markers": dict(sorted(dates.items())),
        "page_clock_markers": dict(sorted(clocks.items())),
        "clock_timezone": None,
        "match_pairs_verified": False,
        "winner_verified": False,
        "settlement_authorized": False,
        "limitations": [
            "flat_text_and_anchors_not_joined",
            "markers_not_bound_to_match_or_player",
            "concurrent_competitions_possible",
            "capture_time_not_independently_attested",
            "local_clock_timezone_unknown",
        ],
    }


DRAW_IDS = {"m-itf-chi-2026-008": "1100205699", "w-itf-tha-2026-013": "1100205417", "w-itf-nzl-2026-003": "1100205449"}


def parse_draw_blocks(data):
    """Candidate boxes only: explicit winner marker cannot be bound to a player.

    Snapshot `parts` have no DOM parent information. We refuse to associate a
    winner class to a player by flattened ordering, even with two wrappers.
    """
    if not isinstance(data, dict) or set(data) != {"url", "observed", "text", "anchors", "boxes", "printed"}:
        raise ValueError("block snapshot schema")
    page = parse_snapshot({k: data[k] for k in ("url", "observed", "text", "anchors")})
    if page["page_type"] != "draws-and-results":
        raise ValueError("not a draw page")
    text_lines = [x.strip() for x in data["text"].splitlines()]
    if "SINGLES" not in text_lines or "MAIN DRAW" not in text_lines:
        raise ValueError("draw context not visible")
    printed = data["printed"]
    if not isinstance(printed, list) or len(printed) != 1 or not isinstance(printed[0], str):
        raise ValueError("ambiguous print context")
    url = urlsplit(printed[0])
    query = parse_qs(url.query, strict_parsing=True)
    if (
        url.scheme != "https"
        or url.netloc != "www.world.tennis"
        or url.path != "/en/tournament/draws-and-results/print/"
        or url.fragment
        or query
        != {
            "tournamentId": [DRAW_IDS[page["event_key"]]],
            "tourType": ["N"],
            "matchTypeCode": ["S"],
            "eventClassificationCode": ["M"],
        }
    ):
        raise ValueError("unverified print context")
    boxes = data["boxes"]
    if not isinstance(boxes, list) or len(boxes) > 128:
        raise ValueError("block budget")
    counts = Counter()
    candidates = []
    for box in boxes:
        counts["boxes"] += 1
        if not isinstance(box, dict) or set(box) != {"body", "outer", "parts"}:
            counts["invalid_block"] += 1
            continue
        outer = box["outer"]
        parts = box["parts"]
        if (
            not isinstance(outer, list)
            or "drawsheet-widget S" not in outer
            or not any(isinstance(x, str) and x.split()[:1] == ["drawsheet-round-container"] for x in outer)
            or not isinstance(parts, list)
            or len(parts) > 200
        ):
            counts["invalid_block"] += 1
            continue
        ids = []
        winners = []
        wrappers = Counter()
        statuses = []
        invalid = False
        for part in parts:
            if (
                not isinstance(part, dict)
                or set(part) != {"aria", "cls", "link", "text", "title"}
                or not isinstance(part["cls"], str)
            ):
                invalid = True
                break
            classes = set(part["cls"].split())
            if "drawsheet-widget__team-info-wrapper" in classes:
                for n in (1, 2):
                    if f"team-{n}" in classes and "S" in classes:
                        wrappers[n] += 1
            if "drawsheet-widget__team-info" in classes and "is-winner" in classes:
                teams = [n for n in (1, 2) if f"drawsheet-widget__team-info--team-{n}" in classes]
                if len(teams) != 1:
                    invalid = True
                    break
                winners.append(teams[0])
            if "drawsheet-widget__winner-status-desc" in classes:
                v = part["text"]
                if not isinstance(v, str) or v.strip().upper() not in ("RETIRED", "WALKOVER", "W/O"):
                    invalid = True
                    break
                statuses.append(v.strip().upper())
            link = part["link"]
            if link:
                if not isinstance(link, str):
                    invalid = True
                    break
                u = urlsplit(link)
                if "/players/" in u.path:
                    found = PLAYER_PATH.match(u.path)
                    if u.scheme != "https" or u.netloc != "www.world.tennis" or not found:
                        invalid = True
                        break
                    ids.append(found.group(1))
        if invalid or wrappers != {1: 1, 2: 1} or len(ids) != 2 or len(set(ids)) != 2 or len(winners) != 1:
            counts["invalid_or_ambiguous_block"] += 1
            continue
        counts["two_ids_one_explicit_winner_marker"] += 1
        if statuses:
            counts["explicit_special_status_blocks"] += 1
        if any("is-first-round" in x.split() for x in outer if isinstance(x, str)):
            counts["visible_first_round_container"] += 1
        candidates.append(
            {
                "public_player_ids": sorted(ids),
                "winner_player_id": None,
                "winner_marker_present": True,
                "explicit_special_statuses": sorted(statuses),
                "match_id": None,
                "round": None,
                "status_binding_verified": False,
            }
        )
    return {
        "event_key": page["event_key"],
        "observed_utc": page["observed_utc"],
        "source_tournament_id": DRAW_IDS[page["event_key"]],
        "observed_match_type_code": "S",
        "counts": dict(sorted(counts.items())),
        "candidates": candidates,
        "winner_binding_verified": False,
        "settlement_authorized": False,
        "limitations": [
            "flattened_parts_have_no_parent_binding",
            "no_match_id_or_round_binding",
            "scores_not_read_or_interpreted",
            "capture_clock_not_attested",
        ],
    }


def _node_status(nodes):
    if not isinstance(nodes, list) or len(nodes) > 4:
        raise ValueError("status schema")
    result = []
    for node in nodes:
        if not isinstance(node, dict) or set(node) != {"cls", "label", "text", "title"}:
            raise ValueError("status node schema")
        if "drawsheet-widget__winner-status-desc" not in str(node["cls"]).split():
            raise ValueError("status class")
        text = node["text"]
        if not isinstance(text, str) or text.strip().upper() not in ("RETIRED", "WALKOVER", "W/O"):
            raise ValueError("unknown special status")
        result.append(text.strip().upper())
    return result


def parse_team_snapshot(data):
    """Official-marked DOM team candidates; no score parsing or settlement.

    The source snapshot's team-local `players`/`cls` binding is a capture claim,
    not independent evidence or a stable match identity. Round/date aren't
    associated unless explicitly supplied and validated, never from list order.
    """
    if not isinstance(data, dict) or set(data) != {"url", "observed", "text", "anchors", "boxes", "printed"}:
        raise ValueError("team snapshot schema")
    context = parse_draw_blocks({**data, "boxes": []})
    page = parse_snapshot({k: data[k] for k in ("url", "observed", "text", "anchors")})
    allowed = set(page["public_player_ids"])
    boxes = data["boxes"]
    if not isinstance(boxes, list) or len(boxes) > 128:
        raise ValueError("block budget")
    counts = Counter()
    candidates = []
    for box in boxes:
        counts["boxes"] += 1
        try:
            if not isinstance(box, dict) or set(box) != {"outer", "round", "state", "teams", "titles"}:
                raise ValueError("box schema")
            if box["outer"] != "drawsheet-widget S" or not isinstance(box["round"], str):
                raise ValueError("draw container")
            if box["round"] not in ("drawsheet-round-container", "drawsheet-round-container is-first-round"):
                raise ValueError("unknown round container")
            if not isinstance(box["titles"], list) or not isinstance(box["teams"], list) or len(box["teams"]) != 2:
                raise ValueError("team schema")
            teams = {}
            statuses = []
            for team in box["teams"]:
                if not isinstance(team, dict) or set(team) != {"cls", "players", "scores", "tick", "status"}:
                    raise ValueError("team node schema")
                if not isinstance(team["cls"], str):
                    raise ValueError("team class")
                classes = set(team["cls"].split())
                nums = [n for n in (1, 2) if f"drawsheet-widget__team-info--team-{n}" in classes]
                if "drawsheet-widget__team-info" not in classes or len(nums) != 1 or nums[0] in teams:
                    raise ValueError("team identity")
                players = team["players"]
                if not isinstance(players, list) or len(players) != 1 or not isinstance(players[0], str):
                    raise ValueError("single player required")
                u = urlsplit(players[0])
                match = PLAYER_PATH.match(u.path)
                if u.scheme != "https" or u.netloc != "www.world.tennis" or not match or match.group(1) not in allowed:
                    raise ValueError("player link")
                scores = team["scores"]
                ticks = team["tick"]
                if (
                    not isinstance(scores, list)
                    or not scores
                    or len(scores) > 5
                    or any(
                        not isinstance(x, dict) or "drawsheet-widget__score" not in str(x.get("cls", "")).split()
                        for x in scores
                    )
                    or not isinstance(ticks, list)
                    or len(ticks) > 1
                    or any(
                        not isinstance(x, dict) or "drawsheet-widget__winner-tick" not in str(x.get("cls", "")).split()
                        for x in ticks
                    )
                ):
                    raise ValueError("score/tick structure")
                statuses.extend(_node_status(team["status"]))
                teams[nums[0]] = {"id": match.group(1), "is_winner": "is-winner" in classes, "tick": len(ticks)}
            if len({v["id"] for v in teams.values()}) != 2:
                raise ValueError("same participant")
            winners = [v for v in teams.values() if v["is_winner"]]
            if (
                len(winners) != 1
                or winners[0]["tick"] != 1
                or any(v["tick"] for v in teams.values() if not v["is_winner"])
            ):
                raise ValueError("winner marker ambiguous")
            if Counter(statuses) != Counter(_node_status(box["state"])):
                raise ValueError("special status mismatch")
            counts["team_bound_explicit_winner_marker"] += 1
            if statuses:
                counts["explicit_special_status_blocks"] += 1
            if "is-first-round" in box["round"].split():
                counts["visible_first_round_container"] += 1
            candidates.append(
                {
                    "public_player_ids": sorted(v["id"] for v in teams.values()),
                    "official_marked_winner_player_id": winners[0]["id"],
                    "explicit_special_statuses": sorted(statuses),
                    "match_id": None,
                    "round": None,
                    "match_date": None,
                    "independent_identity_verified": False,
                }
            )
        except (ValueError, TypeError, KeyError, AttributeError):
            counts["invalid_or_ambiguous_block"] += 1
    return {
        "event_key": context["event_key"],
        "source_tournament_id": context["source_tournament_id"],
        "observed_utc": context["observed_utc"],
        "counts": dict(sorted(counts.items())),
        "candidates": candidates,
        "winner_binding_is_snapshot_claim": True,
        "settlement_authorized": False,
        "limitations": [
            "capture_not_independently_attested",
            "no_stable_match_id_or_match_date",
            "round_unbound",
            "scores_not_read_or_interpreted",
            "external_identity_unlinked",
        ],
    }


def public_summary(parsed):
    return {
        **{k: v for k, v in parsed.items() if k != "public_player_ids"},
        "public_player_id_count": len(parsed["public_player_ids"]),
    }


def main():
    files = sorted(ROOT.glob("assets-*.json"))
    results = []
    for path in files:
        try:
            results.append(public_summary(parse_snapshot(read_snapshot(path))))
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            results.append({"status": "invalid_snapshot"})
    blocks = []
    for path in sorted(ROOT.glob("blocks-*.json")):
        try:
            parsed = parse_draw_blocks(read_snapshot(path))
            blocks.append({k: v for k, v in parsed.items() if k != "candidates"})
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            blocks.append({"status": "invalid_snapshot"})
    teams = []
    for path in sorted(ROOT.glob("teams-*.json")):
        try:
            parsed = parse_team_snapshot(read_snapshot(path))
            teams.append({k: v for k, v in parsed.items() if k != "candidates"})
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            teams.append({"status": "invalid_snapshot"})
    print(json.dumps({"snapshots": results, "blocks": blocks, "team_snapshots": teams}, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
