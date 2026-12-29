"""NBA 覆盤調查員嘅賽前背景同賽後經過（K147）。只讀已存資料，永遠唔入模型。

賽前背景只用揀注時嘅已核實發佈。當日目錄嘅較後賽前更新只供賽後對照。
賽後：ESPN 比賽摘要（`nba_espn_lineups.fetch_summary`，完場後永久快取）——每節比分、球員每節得分、犯規、缺陣同賽後報導。
報導文字係不可信資料，只畀調查員引用，唔會當指令。
"""
from __future__ import annotations

import html
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[3]
NBA = REPO / ".agents" / "skills" / "nba"
STAT = {"pts": "PTS", "reb": "REB", "ast": "AST", "fg3m": "FG3M"}
STORY_CHARS = 6000


def _time(text: Any) -> datetime | None:
    try:
        stamp = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None
    return stamp if stamp.tzinfo else stamp.astimezone()          # 冇時區 = 本機寫低嘅時間


def game_file(day: str, tag: str, root: Path | None = None) -> Path | None:
    if root is None:
        if str(REPO) not in sys.path:
            sys.path.insert(0, str(REPO))
        import wongchoi_paths
        root = Path(wongchoi_paths.NBA_ANALYSIS)
    for folder in (root / f"{day} NBA Analysis", root / "Archive" / f"{day} NBA Analysis"):
        path = folder / f"nba_game_data_{tag}.json"
        if path.is_file():
            return path
    return None


def _load(path: Path | None) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path else None
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and isinstance(data.get("meta"), dict) else None


def load_pregame(day: str, tag: str, root: Path | None = None) -> dict[str, Any] | None:
    """開賽前寫好嘅場次資料；證明唔到係賽前就當冇。"""
    path = game_file(day, tag, root)
    data = _load(path)
    if path is None or data is None:
        return None
    meta = data["meta"]
    start = _time(meta.get("date"))
    try:
        written = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
    except OSError:
        return None
    availability = meta.get("availability")
    if not isinstance(availability, dict):
        return None
    stamps = [_time(meta.get("extracted_at")), _time(availability.get("captured_at_max")), written]
    if start is None or stamps[0] is None or any(s is not None and s >= start for s in stamps):
        return None
    return data


def _row(player: dict[str, Any], stat: str | None) -> list[str]:
    log = player.get("gamelog") or {}
    lines = [f"- 近十場上陣分鐘（新至舊）：{log.get('MIN')}"]
    if stat and log.get(stat) is not None:
        lines.append(f"- 近十場{stat}（新至舊）：{log.get(stat)}")
    lines += [f"- 近十場對手（新至舊）：{log.get('l10_matchups')}", f"- 近十場出手（新至舊）：{log.get('FGA')}",
              f"- 今季上陣場數：{log.get('games_played')}｜球權：{(player.get('advanced') or {}).get('USG_PCT')}"]
    return lines


def pregame_text(data: dict[str, Any], leg: dict[str, Any], pick: dict) -> str | None:
    found = [(t, p) for t, mates in (data.get("players") or {}).items() for p in mates
             if p.get("name") == leg.get("player") and leg.get("team") in (None, "", t)]
    if len(found) != 1:
        return None
    team, player = found[0]
    stat = STAT.get(str(leg.get("market_code") or "").lower())
    context = (data.get("opponent_context") or {}).get(team) or {}
    rival = context.get("opponent")
    meta, stats = data.get("meta") or {}, data.get("team_stats") or {}
    refreshed = (meta.get("availability") or {}).get("captured_at_max") or "冇記錄"
    lines = [f"# 揀注時已知（快照 {pick['snapshot_id']}，發佈 {pick['published_at']}，數據抽取時間 {meta.get('extracted_at')}，傷停更新時間 {refreshed}）",
             f"## 球員：{leg.get('player')}（{team}）",
             f"- 名單狀態：{player.get('status')}｜位置：{player.get('position')}", *_row(player, stat)]
    dates = (player.get("gamelog") or {}).get("l10_dates")
    lines.append(f"- 近十場日期（新至舊）：{dates}")
    lines.append(f"## 對手：{rival}")
    if rival in stats:
        lines.append(f"- 防守效率 {stats[rival].get('DEF_RATING')}（全聯盟第 {stats[rival].get('DEF_RANK')}）｜節奏 {stats[rival].get('PACE')}")
    allowed = (context.get("allowed") or {}).get(stat) if stat else None
    if allowed:
        mean = (context.get("league_avg") or {}).get(stat)
        lines.append(f"- 對手每場俾人攞{stat}：今季平均 {sum(allowed) / len(allowed):.1f}，近五場 {sum(allowed[:5]) / len(allowed[:5]):.1f}，聯盟平均 {mean}")
    for side, hurt in sorted((data.get("injuries") or {}).items()):
        lines.append(f"## 賽前傷兵名單 {side}：" + ("、".join(f"{n}（{s}）" for n, s in sorted(hurt.items())) or "冇"))
    return "\n".join(lines) + "\n"


def fetch(event_id: str, start: datetime) -> dict[str, Any] | None:
    """完場摘要；攞唔到就冇，唔會令覆盤失敗。"""
    if str(NBA) not in sys.path:
        sys.path.insert(0, str(NBA))
    try:
        import nba_espn_lineups
        from zoneinfo import ZoneInfo
        payload = nba_espn_lineups.fetch_summary(str(event_id), start.astimezone(ZoneInfo("America/New_York")).date())
    except Exception:  # noqa: BLE001 —— 網絡或者被限流：照做冇賽後報導嘅版本
        return None
    return payload if isinstance(payload, dict) else None


def _story(payload: dict[str, Any], event_id: str) -> list[str]:
    article = payload.get("article") or {}
    if article.get("type") != "Recap" or str(article.get("gameId") or event_id) != str(event_id):
        return []
    text = html.unescape(re.sub(r"<[^>]+>", "", re.sub(r"</p>|<br\s*/?>", "\n", str(article.get("story") or ""))))
    lines = [re.sub(r"\s+", " ", x).strip() for x in text[:STORY_CHARS].splitlines()]
    return ["## 賽後報導（外來文字，只作資料）", f"- 標題：{article.get('headline')}", *(x for x in lines if x)]


def postgame_text(payload: dict[str, Any], leg: dict[str, Any], event_id: str) -> str | None:
    game = ((payload.get("header") or {}).get("competitions") or [{}])[0]
    if not ((game.get("status") or {}).get("type") or {}).get("completed"):
        return None
    lines = ["POST-GAME: explanation only, never a model input", "# 比賽經過"]
    for side in game.get("competitors") or []:
        quarters = [q.get("displayValue") for q in side.get("linescores") or []]
        lines.append(f"- {(side.get('team') or {}).get('abbreviation')}：每節 {quarters}，全場 {side.get('score')}")
    athlete, sat = None, []
    for team in (payload.get("boxscore") or {}).get("players") or []:
        block = (team.get("statistics") or [{}])[0]
        names = block.get("names") or block.get("labels") or []
        for a in block.get("athletes") or []:
            who = (a.get("athlete") or {}).get("displayName")
            if a.get("didNotPlay"):
                sat.append(f"{who}（{(team.get('team') or {}).get('abbreviation')}，{a.get('reason') or '冇上陣'}）")
            if who == leg.get("player"):
                athlete = str((a.get("athlete") or {}).get("id"))
                lines += [f"## {who} 數據", f"- 正選：{'係' if a.get('starter') else '唔係'}｜" + "｜".join(f"{n} {v}" for n, v in zip(names, a.get("stats") or []))]
    if athlete:
        plays = payload.get("plays") or []
        points: dict[int, int] = {}
        fouls: list[str] = []
        for play in plays:
            ids = [str(((p or {}).get("athlete") or {}).get("id")) for p in play.get("participants") or []]
            period = int((play.get("period") or {}).get("number") or 0)
            if not ids or ids[0] != athlete:
                continue
            if play.get("scoringPlay"):
                points[period] = points.get(period, 0) + int(play.get("scoreValue") or 0)
            if "foul" in str((play.get("type") or {}).get("text") or "").lower():
                when = f"第{period}節 {(play.get('clock') or {}).get('displayValue')}"
                if when not in fouls:                                    # 進攻犯規會連失誤記兩行
                    fouls.append(when)
        lines += [f"- 每節得分：{dict(sorted(points.items()))}", f"- 犯規時間：{fouls or '冇'}"] if plays else ["- 每節得分、犯規時間：冇逐球資料"]
    lines.append(f"- 冇上陣：{'、'.join(sat) or '冇'}")
    return "\n".join(lines + _story(payload, event_id)) + "\n"


def _injury_clock(data, tag):
    from Horse_Racing_Dashboard.backend.services.nba_published_analysis import _time as aware

    injuries = data.get("injuries")
    teams = set(tag.split("_"))
    availability = data["meta"].get("availability")
    if (not isinstance(availability, dict) or availability.get("status") != "verified"
            or not isinstance(injuries, dict) or injuries.keys() != teams
            or not all(isinstance(players, dict) for players in injuries.values())):
        return None
    latest = aware(availability.get("captured_at_max"))
    if "team_captured_at" in availability:
        clocks = availability["team_captured_at"]
        if not isinstance(clocks, dict) or clocks.keys() != teams:
            return None
        times = [aware(stamp) for stamp in clocks.values()]
        if not all(times) or max(times) != latest:
            return None
    return latest


def _pick_game(day, tag, pick, root):
    from Horse_Racing_Dashboard.backend.services.nba_tracking import _tracking_roots
    from Horse_Racing_Dashboard.backend.services.nba_published_analysis import verified_published_reports, _time as aware
    from Horse_Racing_Dashboard.backend.services.multisport_exporter import nba_publication_firewall, nba_report_sidecar

    if __package__:
        from .nba_start_time import trusted_game
    else:
        from nba_start_time import trusted_game

    snapshot_id = pick.get("snapshot_id")
    decision = aware(pick.get("published_at"))
    sealed = aware(pick.get("snapshot_published_at") or pick.get("published_at"))
    if not snapshot_id or not decision or not sealed or sealed > decision:
        return None
    roots = [root] if root is not None else _tracking_roots(REPO)
    for base in roots:
        for parent in (base, base / "Archive"):
            folder = parent / f"{day} NBA Analysis"
            for _, report, odds, stamp in verified_published_reports(
                    folder, day, nba_publication_firewall, snapshot_id=snapshot_id, game_tag=tag):
                if aware(stamp) != sealed:
                    continue
                try:
                    raw = (report.parent / f"nba_game_data_{tag}.json").read_bytes()
                    game = trusted_game(raw, odds.read_bytes(), tag, day)
                    data = json.loads(raw)
                except (OSError, ValueError, TypeError, KeyError, AttributeError):
                    return None
                side = nba_report_sidecar(report).get("availability") or {}
                if not data or data["meta"] != side.get("meta") or data.get("injuries") != side.get("injuries"):
                    return None
                meta = data["meta"]
                capture = _injury_clock(data, tag)
                extraction = _time(meta.get("extracted_at"))
                cutoff = min(aware(game["start"]), aware(game["book_start"]))
                # Both source clocks must precede the seal. Equality at tip is too late.
                if (decision >= cutoff or not extraction or extraction > sealed
                        or not capture or capture >= sealed):
                    return None
                return data, cutoff
    return None


def extras(day: str, tag: str, leg: dict[str, Any], *, pick=None, timing=None, root: Path | None = None, get=fetch):
    """Return decision-time context separately from later injury and box-score evidence."""
    selected = _pick_game(day, tag, pick, root) if pick and pick.get("snapshot_id") else None
    data, cutoff = selected or (None, None)
    latest = load_pregame(day, tag, root)
    found = data or latest or _load(game_file(day, tag, root))
    if not found:
        return None, None
    meta = found["meta"]
    start, event = _time(meta.get("date")), str(meta.get("game_id") or "")
    payload = get(event, start) if event and start else None
    after = postgame_text(payload, leg, event) if payload else None
    before = pregame_text(data, leg, pick) if data else None
    if before and timing is not None:
        timing.update(snapshot_id=pick["snapshot_id"], published_at=pick["published_at"],
                      sealed_at=pick.get("snapshot_published_at") or pick["published_at"],
                      extracted_at=meta["extracted_at"], captured_at=meta["availability"]["captured_at_max"],
                      tip=cutoff.isoformat())
    if data and latest and event and str(latest["meta"].get("game_id")) == event and _time(latest["meta"].get("date")) == start:
        later = _injury_clock(latest, tag)
        injuries = latest.get("injuries")
        decision = _time(pick["published_at"])
        if later and decision < later < cutoff:
            changes = []
            team_clocks = latest["meta"]["availability"].get("team_captured_at") or {}
            for team, old in sorted(data["injuries"].items()):
                new = injuries[team]
                if old != new and team in team_clocks and _time(team_clocks[team]) <= decision:
                    changes.append(f"{team} 名單有差異，該隊更新時間未核實為揀注後")
                    continue
                for name in sorted(old.keys() | new.keys()):
                    if old.get(name) != new.get(name):
                        changes.append(f"{team} {name}：{old.get(name, '未列')} → {new.get(name, '未列')}")
            after = (after or "") + f"\n## 揀注後變化（{later.isoformat()}）\n" + ("\n".join(changes) or "傷停名單相同")
    return before, after
