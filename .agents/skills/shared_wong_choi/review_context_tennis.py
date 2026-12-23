"""網球覆盤調查員嘅賽前背景同賽後數據（K147）。只讀已存資料，永遠唔入模型。

賽前：定價證據指住嘅 `feature_snapshots`，編號、球員同建立時間要同證據一致而且唔遲過定價。
賽後：用正式結算同一套規則（`tennis_wc.settle.props`）合併各來源嘅比分、局數、ACE、雙發失誤同破發點；來源互相矛盾就唔列。
"""
from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

try:
    from .sqlite_payload_archive import PayloadArchiveError, read_payload
except ImportError:
    from sqlite_payload_archive import PayloadArchiveError, read_payload

TENNIS_SRC = Path(__file__).resolve().parents[3] / "tennis-wong-choi" / "src"

FACTS = (("世界排名", "current_rank"), ("整體 Elo", "overall_elo"), ("場地 Elo", "surface_elo"), ("距上仗日數", "fatigue.rest_days"),
         ("同場地近 52 週場數", "pressure_stats.sample_size"), ("同級賽事場數", "tournament_level_stats.sample_size"),
         ("同級賽事勝率（收縮後）", "tournament_level_stats.shrinked_win_rate"), ("同級保發率", "tournament_level_stats.hold_rate"),
         ("同級破發率", "tournament_level_stats.break_rate"), ("對世界前 100 場數", "opponent_rank_buckets.TOP_100.sample_size"),
         ("對世界前 100 勝率（收縮後）", "opponent_rank_buckets.TOP_100.shrinked_win_rate"), ("關鍵分得分", "pressure_stats.pressure_score"),
         ("對賽場數", "head_to_head.sample_size"), ("對賽勝率", "head_to_head.win_rate"))
RESULT = (("盤數", "sets"), ("局數", "games"), ("ACE", "aces"), ("雙發失誤", "double_faults"), ("面對破發點", "bp_faced"), ("救到破發點", "bp_saved"))


def _point(features: dict[str, Any], path: str) -> tuple[Any, list[str]]:
    node: Any = features
    for key in path.split("."):
        node = node.get(key) if isinstance(node, dict) else None
    if isinstance(node, dict) and "value" in node:
        return node["value"], list((node.get("provenance") or {}).get("warnings") or [])
    return (None if isinstance(node, (dict, list)) else node), []


def _show(value: Any) -> str:
    return "冇資料" if value is None else f"{value:.3f}" if isinstance(value, float) and not value.is_integer() else f"{value:g}" if isinstance(value, float) else str(value)


def pregame_text(con: sqlite3.Connection, match_id: int, features: list[dict[str, Any]], priced_at: str | None = None) -> str | None:
    """`features` = 定價證據（呼叫方已核實建立時間唔遲過定價）。兩位球員都對得上先出。"""
    lines, seen = ["# 賽前球員資料（定價當刻用嘅快照）"], set()
    for ref in features:
        row = con.execute("SELECT * FROM feature_snapshots WHERE id=? AND match_id=? AND player_id=? AND created_at=?",
                          (ref.get("id"), match_id, ref.get("player_id"), ref.get("created_at"))).fetchone()
        if row is None:
            return None
        try:
            data = json.loads(read_payload(con, "feature_snapshot", row["id"], row["features_json"]))    # 舊快照會壓縮歸檔
        except (TypeError, ValueError, PayloadArchiveError):
            return None
        seen.add(row["player_id"])
        lines += [f"## {data.get('name')}（數據質素分 {row['data_quality_score']}，快照時間 {row['created_at']}）"]
        for label, path in FACTS:
            value, warnings = _point(data, path)
            lines.append(f"- {label}：{_show(value)}" + (f"（警告：{'、'.join(warnings)}）" if warnings else ""))
    if len(seen) != 2:
        return None
    return "\n".join(lines + _elo_v2_lines(con, match_id, priced_at)) + "\n"


def _elo_v2_lines(con: sqlite3.Connection, match_id: int, priced_at: str | None) -> list[str]:
    """正式勝算用新版實力分嗰場，寫明定價嗰刻實際用嘅數；上面嗰兩個 Elo 係舊版讀法。"""
    try:
        row = con.execute("SELECT pricing_json FROM predictions WHERE match_id=? AND julianday(created_at)<=julianday(?) "
                          "ORDER BY id DESC LIMIT 1", (match_id, priced_at)).fetchone()
        payload = json.loads(row[0])
        if payload["pricing"]["model"].get("elo_version") != "v2":
            return []
        sides = payload["feature_snapshot"]["shadow_backbone"]
        rows = [f"- {label}：整體 {_show(sides[key]['overall'])}／場地 {_show(sides[key]['surface'])}"
                for label, key in (("球員 A", "player_a"), ("球員 B", "player_b"))]
    except (sqlite3.Error, KeyError, TypeError, ValueError):
        return []
    return ["## 正式勝算實際用嘅實力分（開波前最新；上面嘅 Elo 係舊版，只作對照）", *rows]


def postgame_lines(con: sqlite3.Connection, match_id: int) -> list[str]:
    match = con.execute("""SELECT a.name AS a, b.name AS b FROM matches m JOIN players a ON a.id=m.player_a_id
                           JOIN players b ON b.id=m.player_b_id WHERE m.id=?""", (match_id,)).fetchone()
    winner = con.execute("""SELECT w.name FROM match_results r JOIN players w ON w.id=r.winner_player_id
                            WHERE r.match_id=? ORDER BY r.id DESC LIMIT 1""", (match_id,)).fetchone()
    if match is None or winner is None:
        return []
    if str(TENNIS_SRC) not in sys.path:
        sys.path.insert(0, str(TENNIS_SRC))
    from tennis_wc.settle.props import _merged_score
    from tennis_wc.store.results import conflicting_result_matches
    if match_id in conflicting_result_matches(con):
        return ["賽果來源互相矛盾，唔列比分"]
    score = _merged_score(con, match_id) or {}
    lines = [f"贏方：{winner[0]}" + ("（對手中途退賽）" if score.get("retired") else "")]
    for label, key in RESULT:
        a, b = score.get(f"player_a_{key}"), score.get(f"player_b_{key}")
        if a is not None and b is not None:
            lines.append(f"{label}：{match['a']} {a}，{match['b']} {b}")
    sets = score.get("sets")
    if isinstance(sets, list) and sets and all(isinstance(x, dict) for x in sets):
        lines.append("比分：" + " ".join(f"{x.get('player_a_games')}-{x.get('player_b_games')}" for x in sets))
    return lines
