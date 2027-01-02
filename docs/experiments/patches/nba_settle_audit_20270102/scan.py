#!/usr/bin/env python3
"""I622：NBA 大細／里程碑帳本 settlement 行 對 ESPN box 快取（只讀，純標準庫）。

賽果來源（由 code 追到）：
  settlement 行係 nba_market_ledger.settle() 寫，讀嘅係 Results_Brief_<美國日>.json
  （fetch_nba_results.py 即時抓 ESPN summary 砌出嚟，唔係讀 espn_box 快取）。
  帳本淨係記 results_path 個「檔名」同 results_sha256，冇記資料夾：
  個檔可能喺 live `<repo>/<悉尼日> NBA Analysis/`、歸檔 `<NBA_ANALYSIS>/<悉尼日> NBA Analysis*/`，
  或者已被覆寫、淨係留喺 `_results_brief_versions/<sha>.json`。所以要俾晒幾個 --analysis-root。
  espn_box 快取（nba_espn_league）係另一條獨立抓取，啱啱好做對照。

只核 2026-11-30 或之前嘅悉尼日；12 月同保留賽日一律跳過；唔計任何模型表現。
唔寫任何檔／資料庫，結果印去 stdout（JSON）。

用法：
  python3 -I scan.py --skill <repo>/.agents/skills/nba \
      --ledger ~/WongChoiData/NBA_Market_Eval/ledger \
      --box ~/.cache/wongchoi/espn_box \
      --analysis-root <NBA_ANALYSIS> --analysis-root <repo>  [--limit 50]
"""
import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path

CUTOFF = "2026-11-30"
RESERVED = {"2026-10-29", "2026-11-01", "2026-11-02", "2026-11-03"}
SETTLE = '"row_type": "settlement"'          # sort_keys 寫法；唔會撞 sgm_value_settlement
LEG_ROWS = ('"row_type": "model_obs"', '"row_type": "ou_model_obs"')
COMBO_ROWS = ('"row_type": "sgm_obs"', '"row_type": "sgm_value_obs"')
# 淨係用嚟跳過重複快照行（同一組值就唔再 json.loads），唔會用嚟攞數
HINT = re.compile(r'"(?:game_tag|player|team|roster_name|player_id)": ("(?:[^"\\]|\\.)*"|null|\d+)')
BOX_STAT = {"pts": "PTS", "reb": "REB", "ast": "AST", "fg3m": "FG3M"}


def in_scope(day):
    return day <= CUTOFF and day not in RESERVED


def us_day(sydney):
    return (date.fromisoformat(sydney) - timedelta(days=1)).isoformat()


def read_day(path):
    """攞 settlement 行，同埋每個 (場, 球員) 喺帳本腳入面記低嘅隊伍／身份。"""
    settles, legs, seen, bad = [], defaultdict(lambda: {"teams": set(), "id": {}}), set(), 0
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            is_leg = any(k in line for k in LEG_ROWS)
            is_combo = not is_leg and any(k in line for k in COMBO_ROWS)
            if SETTLE not in line and not (is_leg or is_combo):
                continue
            if is_leg or is_combo:
                hint = (is_leg, tuple(HINT.findall(line)))
                if hint in seen:
                    continue
                seen.add(hint)
            try:
                row = json.loads(line)
            except ValueError:
                bad += 1          # 半行：正式 code 都係咁跳過（非 strict）
                continue
            if row.get("row_type") == "settlement":
                settles.append(row)
                continue
            items = [row] if is_leg else [{**leg, "game_tag": row.get("game_tag")} for leg in row.get("legs") or []]
            for leg in items:
                info = legs[(leg.get("game_tag"), leg.get("player"))]
                if leg.get("team"):
                    info["teams"].add(leg["team"])
                if leg.get("roster_name") or leg.get("player_id"):
                    info["id"] = {"roster_name": leg.get("roster_name"), "player_id": leg.get("player_id")}
    return settles, legs, bad


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--skill", required=True, type=Path, help=".agents/skills/nba")
    ap.add_argument("--ledger", required=True, type=Path, help="NBA_Market_Eval/ledger")
    ap.add_argument("--box", required=True, type=Path, help="~/.cache/wongchoi/espn_box")
    ap.add_argument("--analysis-root", action="append", default=[], type=Path)
    ap.add_argument("--limit", type=int, default=50)
    args = ap.parse_args()
    sys.path[:0] = [str(args.skill), str(args.skill / "nba_daily_auto")]
    from nba_espn_league import _read, valid_game
    from nba_identity import SUFFIXES, player_name_key
    from nba_market_ledger import _match_game
    from nba_reflector.scripts.verify_props_hits import compute_actual_value, get_leg_player_actual
    from nba_reflector.scripts.verify_props_hits import parse_minutes
    from nba_results_brief import results_brief_bytes_by_sha
    from nba_schedule import canonical_team_abbr as canon

    def surname(name):
        parts = player_name_key(name or "").split()
        while len(parts) > 1 and parts[-1].strip(".") in SUFFIXES:
            parts.pop()
        return parts[-1] if parts else ""

    counts, lists = Counter(), defaultdict(list)
    briefs, event_ids, boxes, boards = {}, {}, {}, {}
    missing_box, brief_missing_days = {}, Counter()
    used_events = set()

    def note(kind, item):
        counts[kind] += 1
        if len(lists[kind]) < args.limit:
            lists[kind].append(item)

    def brief_for(day, sha):
        """用 sha 搵返當時結算用嗰份 brief（現行檔或者版本庫）。"""
        if (day, sha) not in briefs:
            found = None
            for root in args.analysis_root:
                for folder in sorted(root.glob(f"{day} NBA Analysis*")):
                    try:
                        hit = results_brief_bytes_by_sha(folder, sha)
                    except OSError:
                        hit = None
                    if hit:
                        kind = "版本庫" if hit[0].parent.name == "_results_brief_versions" else "現行檔"
                        found = (kind, str(hit[0]), json.loads(hit[1]))
                        break
                if found:
                    break
            briefs[(day, sha)] = found
        return briefs[(day, sha)]

    def box_game(eid):
        if eid not in boxes:
            path = args.box / "games" / f"{eid}.json"
            game = _read(path)
            boxes[eid] = ("ok", game) if game is not None and valid_game(game) else \
                ("快取唔完整" if game is not None else "冇快取檔", None)
        return boxes[eid]

    def find_event(day, tag, sha):
        """先用 brief 入面嘅 ESPN event id；冇就喺 scoreboard 快取用兩隊配。"""
        if (day, tag, sha) in event_ids:
            return event_ids[(day, tag, sha)]
        eid, via = None, None
        found = brief_for(day, sha) if sha else None
        if found:
            game = _match_game(tag, found[2].get("games") or []) or {}
            # 舊 brief 嘅 game_id 係 NBA 官方編號（00226…），唔係 ESPN；淨數字嘅 game_id 唔信，改用 scoreboard 配
            gid = str(game.get("espn_event_id") or "")
            if not gid and str(game.get("game_id") or "").startswith("espn:"):
                gid = str(game["game_id"])
            if gid.removeprefix("espn:").isdigit():
                eid, via = gid.removeprefix("espn:"), "brief"
        if eid is None:
            us = us_day(day)
            if us not in boards:
                boards[us] = _read(args.box / "scoreboard" / f"{us}.json") or []
            teams = {canon(t) for t in tag.split("_")}
            for event in boards[us]:
                status, game = box_game(str(event.get("id")))
                if game and set(game["teams"]) == teams:
                    eid, via = str(event["id"]), "scoreboard"
                    break
        event_ids[(day, tag, sha)] = (eid, via)
        return eid, via

    days = []
    for path in sorted(args.ledger.glob("*.jsonl")):
        try:
            date.fromisoformat(path.stem)
        except ValueError:
            continue
        if not in_scope(path.stem):
            counts["跳過日（12月／保留日）"] += 1
            continue
        days.append(path.stem)
        settles, legs, bad = read_day(path)
        counts["半行略過"] += bad
        first = {}
        for s in settles:
            counts["settlement 行"] += 1
            tag, player, market, line = s.get("game_tag"), s.get("player"), s.get("market"), s.get("line")
            side = s.get("side") or "over"
            key = (tag, player, market, line, side)
            if key in first:
                note("重複結算（後寫無效）", {"day": path.stem, "key": key, "same_y": first[key] == s.get("y")})
                continue
            first[key] = s.get("y")
            where = {"day": path.stem, "game": tag, "player": player, "market": market, "line": line, "side": side}
            # 賽果檔出處
            sha = s.get("results_sha256")
            found = brief_for(path.stem, sha) if sha else None
            counts[f"brief 出處：{found[0] if found else '搵唔到'}"] += 1
            if not found:
                brief_missing_days[path.stem] += 1
            if s.get("results_path") != f"Results_Brief_{us_day(path.stem)}.json":
                note("賽果檔名同帳本日唔夾", {**where, "results_path": s.get("results_path")})
            if s.get("outcome") == "void" and s.get("verify_status") == "↩️ VOID_GAME":
                counts["作廢場（唔核）"] += 1
                continue
            eid, via = find_event(path.stem, tag, sha)
            status, game = box_game(eid) if eid else ("scoreboard 配唔到", None)
            if game is None:
                counts["搵唔到 box（行）"] += 1
                missing_box.setdefault((path.stem, tag), {"day": path.stem, "us_day": us_day(path.stem),
                                                          "game": tag, "event_id": eid, "reason": status, "rows": 0})
                missing_box[(path.stem, tag)]["rows"] += 1
                continue
            used_events.add(eid)
            players = [{"name": p["name"], "team": p["team"], "minutes": p["MIN"], "player_id": p["espn_id"],
                        **{k: p[v] for k, v in BOX_STAT.items()}} for p in game["players"]]
            # 同場同姓多人（唔論配唔配到都報）
            namesakes = [p["name"] for p in players if surname(p["name"]) == surname(player)]
            if len(namesakes) > 1:
                note("同場同姓多人", {**where, "box": namesakes})
            info = legs.get((tag, player)) or {"teams": set(), "id": {}}
            teams = {canon(t) for t in info["teams"]}
            leg = {"player": player, "team": next(iter(info["teams"])) if len(teams) == 1 else None, **info["id"]}
            hit = get_leg_player_actual(players, leg)
            void = s.get("outcome") == "void"
            if hit is None:
                # box 快取唔收 DNP：作廢行配唔到好常見，但核實唔到，唔當對得上
                note("作廢、box 無此人（未能核實）" if void else "box 搵唔到球員", {**where, "outcome": s.get("outcome")})
                continue
            tag_teams = {canon(t) for t in str(tag).split("_")}
            if canon(hit["team"]) not in tag_teams or (teams and canon(hit["team"]) not in teams) or len(teams) > 1:
                note("球員隊伍唔同", {**where, "ledger_team": sorted(teams), "box": [hit["name"], hit["team"]]})
                continue
            if void:
                if float(hit["minutes"]) > 0:
                    note("數值唔同", {**where, "why": "作廢但 box 有上場", "box_min": hit["minutes"]})
                else:
                    note("對得上", where)
                continue
            actual = compute_actual_value(hit, market)
            cleared = actual is not None and actual >= float(line)
            want_y = int(cleared if side != "under" else not cleared)
            minutes = parse_minutes(s.get("minutes"))
            why = [w for w, bad_ in (
                ("actual", actual is None or s.get("actual") is None or float(s["actual"]) != float(actual)),
                ("minutes", minutes is None or abs(minutes - float(hit["minutes"])) > 0.5),
                ("y", s.get("y") != want_y)) if bad_]
            if why:
                note("數值唔同", {**where, "why": why, "ledger": [s.get("actual"), s.get("minutes"), s.get("y")],
                                 "box": [actual, hit["minutes"], want_y], "event_via": via})
            else:
                note("對得上", where)

    # final=False 但已寫入永久快取嘅 scoreboard（nba_espn_league._scoreboard_events 唔理 final 照寫）
    final_false = []
    for path in sorted((args.box / "scoreboard").glob("*.json")):
        try:
            sydney = (date.fromisoformat(path.stem) + timedelta(days=1)).isoformat()
        except ValueError:
            continue
        if not in_scope(sydney):
            continue
        for event in _read(path) or []:
            if not event.get("final"):
                _, game = box_game(str(event.get("id")))
                final_false.append({"us_day": path.stem, "sydney_day": sydney, "event_id": event.get("id"),
                                    "teams": sorted(game["teams"]) if game else None,
                                    "used_by_ledger": str(event.get("id")) in used_events})

    print(json.dumps({
        "scope": {"until": CUTOFF, "reserved_skipped": sorted(RESERVED), "ledger_days": days},
        "counts": dict(sorted(counts.items())),
        "brief_missing_by_day": dict(sorted(brief_missing_days.items())),
        "missing_box_games": sorted(missing_box.values(), key=lambda g: (g["day"], g["game"])),
        "final_false_cached": final_false,
        "examples": lists,
    }, ensure_ascii=False, indent=1, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
