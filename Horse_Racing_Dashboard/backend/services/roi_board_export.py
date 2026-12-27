"""Unified Wong Choi ROI board -> dashboard snapshot (Portfolio page).

The board (`<WongChoiControl>/roi_board.json`, written by
`shared_racing/scripts/wongchoi_roi.py`) is the one ROI ruler Kelvin set on
2026-11-05: each 旺財 writes its own settled numbers per day after settling
(AU `au_betting` 位注策略, NBA dashboard tracking, tennis 精選 paper bets).
This module only copies those numbers into the snapshot; it never recomputes
them, so the Portfolio page cannot disagree with the Telegram board.

HKJC is not on the board (no betting definition yet). The Portfolio page takes
HKJC from the D1 ledger via `/api/portfolio` instead and labels it as such.
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

_SHARED = str(Path(__file__).resolve().parents[3] / ".agents" / "skills" / "shared_racing" / "scripts")
if _SHARED not in sys.path:
    sys.path.insert(0, _SHARED)
import wongchoi_roi  # noqa: E402  —— 舊帳更正（D23）同 Telegram 板共用 corrected_cumulative

SCHEMA_VERSION = 1
LEDGER_NAME = "roi_board.json"

# Display order + where each number comes from (shown under each card).
DOMAINS = (
    ("au", f"AU 賽馬（{wongchoi_roi.AU_PAPER_LABEL}）", "au_betting 位注策略紙上盤（平注 1u；2026-11-24 起唔建議落真錢）｜"
            "市場尺：現行模型對收市 SP 冇額外資訊（EXP-20261124-90）"),
    ("nba", "NBA SGM", "dashboard tracking（21:00 穩膽 $1）"),
    ("nba_featured", "NBA 大細盤精選", "大細盤精選紙上盤（平注 1u，2026-11-11 起）"),
    ("tennis", "網球", "精選紙上盤（平注 1u）"),
)
FIELDS = ("bets", "hits", "stake", "pnl")


def ledger_path() -> Path:
    root = os.environ.get("WONGCHOI_CONTROL_STATE_ROOT") or (
        Path.home() / "WongChoiData" / "WongChoiControl")
    return Path(root) / LEDGER_NAME


def _row(raw) -> dict:
    raw = raw if isinstance(raw, dict) else {}
    bets = int(raw.get("bets") or 0)
    stake = raw.get("stake")
    return {
        "bets": bets,
        "hits": int(raw.get("hits") or 0),
        "stake": round(float(bets if stake is None else stake or 0.0), 4),
        "pnl": round(float(raw.get("pnl") or 0.0), 4),
    }


def _corrections(fix: dict) -> dict:
    return {
        "count": len(fix["applied"]),
        "total": fix["total"],
        "raw_cumulative": fix["raw"],
        "items": [{k: c[k] for k in ("date", "venue", "race", "horse", "reason",
                                     "d_bets", "d_hits", "d_stake", "d_pnl")} for c in fix["applied"]],
        "warnings": fix["warnings"],
        "lines": wongchoi_roi.correction_lines(fix),
    }


def export_roi_board(path: Path | None = None, *, corrections_path: Path | None = None) -> dict:
    """Snapshot-ready copy of the board. Raises if the ledger cannot be read.

    `cumulative` = 原帳累計 + 舊帳更正（同 Telegram 板同一個 `corrected_cumulative`）；`days` 照抄原帳。"""
    path = Path(path or ledger_path())
    data = json.loads(path.read_text(encoding="utf-8"))
    raw_domains = data.get("domains") if isinstance(data, dict) else None
    if not isinstance(raw_domains, dict):
        raise ValueError(f"{path} has no domains")
    domains = {}
    for key, label, source in DOMAINS:
        entry = raw_domains.get(key) or {}
        days = {str(day): _row(row) for day, row in sorted((entry.get("days") or {}).items())}
        fix = wongchoi_roi.corrected_cumulative(key, entry, corrections_path=corrections_path)
        domains[key] = {
            "label": label,
            "track_only": key in wongchoi_roi.TRACK_ONLY,   # 照列但唔計入合計
            "source": source,
            "since": entry.get("since"),
            "day": entry.get("day"),
            "updated_at": entry.get("updated_at"),
            "cumulative": fix["cumulative"],
            "corrections": _corrections(fix),
            "days": days,
            # A domain that only ever wrote its cumulative row cannot be split by
            # period; the page says so instead of inventing a daily series.
            "has_days": bool(days),
        }
    return {
        "schema_version": SCHEMA_VERSION,
        "status": "valid",
        "exported_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "domains": domains,
    }
