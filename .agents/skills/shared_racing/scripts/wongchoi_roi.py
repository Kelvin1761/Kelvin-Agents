#!/usr/bin/env python3
"""旺財統一 ROI 板 —— 所有旺財用同一個格式報 ROI。

點解要有：之前 AU、NBA、網球各自有一個 ROI 訊息，格式、單位、時間窗全部唔同
（網球一條訊息印紙上盤、近 14 日、實盤、8 個市場、Brier、策略閘），Kelvin 同
Heison 冇辦法一眼比較。Kelvin 2026-11-05 定咗標準：

  * 每個旺財只報四樣嘢：落咗幾多注、中幾多注、ROI（單位）、ROI%。
  * 兩個時間窗：最近一次結算嗰日 + 累計。
  * 任何一個旺財結算完，就發成塊板（標明邊個啱啱更新），其他旺財照列。
  * 每朝另外發一條總結（`--summary`，由 launchd 叫）。
  * HKJC 暫時唔計 —— 佢未有落注定義。

做法：每個旺財結算之後將自己嘅數字寫入一個共用 ledger
（`<WongChoiControl>/roi_board.json`），再由 `render()` 讀 ledger 出訊息。
各旺財用返自己一直用開嘅來源（AU `au_betting`、NBA dashboard tracking、
網球正式推薦紙上盤），所以呢度唔會計出一個同 dashboard 唔同嘅數。

⚠️ ROI 訊息係內容，發俾 Kelvin + Heison（`audience="content"`）。
⚠️ 寫 ledger／發訊息失敗都唔可以令結算失敗 —— 呼叫者要自己 try/except。
"""
from __future__ import annotations

import argparse
import contextlib
import copy
import json
import logging
import math
import os
import sys
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping

try:  # pragma: no cover - fcntl always exists on macOS/Linux
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None

HERE = Path(__file__).resolve().parent

AU_PAPER_LABEL = "紙上對照"

# 顯示次序 = 呢個 tuple 嘅次序。加新旺財只要加一行。
DOMAINS: tuple[tuple[str, str], ...] = (
    ("au", f"🇦🇺 AU 賽馬位注（{AU_PAPER_LABEL}）"),
    ("nba", "🏀 NBA SGM"),
    ("nba_featured", "🏀 NBA 大細盤精選（紙上盤）"),
    ("tennis", "🎾 網球"),
)
DOMAIN_LABELS = dict(DOMAINS)
# 照記照列，但唔計入「合共累計」：NBA SGM 由 2026-11-16 起只係獨立追蹤，
# NBA 嘅 ROI 以大細盤精選為準（Kelvin 2026-11-16）。
# AU 位注 2026-12-27 起只做紙上對照（Kelvin「照改」，K243）；dashboard Portfolio 讀同一個名單。
TRACK_ONLY = frozenset({"nba", "au"})
LEDGER_NAME = "roi_board.json"


def ledger_path() -> Path:
    root = os.environ.get("WONGCHOI_CONTROL_STATE_ROOT") or (
        Path.home() / "WongChoiData" / "WongChoiControl")
    return Path(root) / LEDGER_NAME


# ── 數字 ────────────────────────────────────────────────────────────────

def make_row(bets: Any = 0, hits: Any = 0, stake: Any = None, pnl: Any = 0.0) -> dict:
    """一格數字。`stake` 冇俾就當平注（每注 1u）。"""
    for key, value in (("bets", bets), ("hits", hits), ("stake", stake), ("pnl", pnl)):
        if value is not None:
            try:
                number = float(value)
                if not math.isfinite(number) or (key in ("bets", "hits") and not number.is_integer()):
                    raise ValueError(f"invalid ROI {key}: {value}")
            except (TypeError, OverflowError) as exc:
                raise ValueError(f"invalid ROI {key}: {value}") from exc
    bets = int(bets or 0)
    return {
        "bets": bets,
        "hits": int(hits or 0),
        "stake": round(float(bets if stake is None else stake or 0.0), 4),
        "pnl": round(float(pnl or 0.0), 4),
    }


def add_rows(rows: Iterable[Mapping[str, Any]]) -> dict:
    total = make_row()
    for row in rows:
        row = make_row(**{k: row.get(k) for k in ("bets", "hits", "stake", "pnl")})
        total["bets"] += int(row.get("bets") or 0)
        total["hits"] += int(row.get("hits") or 0)
        total["stake"] = round(total["stake"] + float(row.get("stake") or 0.0), 4)
        total["pnl"] = round(total["pnl"] + float(row.get("pnl") or 0.0), 4)
    return total


# ── ledger ──────────────────────────────────────────────────────────────

def load_board(path: Path | None = None) -> dict:
    path = Path(path or ledger_path())
    try:
        before = path.stat()
    except FileNotFoundError as exc:
        if not path.is_symlink():
            return {"domains": {}}
        raise ValueError(f"ROI ledger {path}: {exc}") from exc
    except OSError as exc:
        raise ValueError(f"ROI ledger {path}: {exc}") from exc
    try:
        content = path.read_text(encoding="utf-8")
        after = path.stat()
        if (before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (
                after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns):
            raise ValueError(f"ROI ledger {path}: changed during read")
        def unique(pairs):
            result = {}
            for key, value in pairs:
                if key in result:
                    raise ValueError(f"duplicate key: {key}")
                result[key] = value
            return result
        data = json.loads(content, object_pairs_hook=unique)
    except (OSError, ValueError, UnicodeError) as exc:
        raise ValueError(f"ROI ledger {path}: {exc}") from exc
    _validate(data, path)
    if not data["domains"]:
        raise ValueError(f"ROI ledger {path}: empty domains")
    return data


# Backwards-compatible public name.
load = load_board


def _validate(data: dict, path: Path) -> None:
    def valid_row(row):
        return (isinstance(row, dict) and ("settled_bets" not in row or
                (isinstance(row["settled_bets"], list)
                 and all(isinstance(x, str) for x in row["settled_bets"])
                 and len(set(row["settled_bets"])) == len(row["settled_bets"])
                 and len(row["settled_bets"]) == row.get("bets"))) and all(k in row and isinstance(row[k], (int, float))
                                             and not isinstance(row[k], bool)
                                             and math.isfinite(row[k])
                                             and (k not in ("bets", "hits") or row[k] == int(row[k]))
                                             for k in ("bets", "hits", "stake", "pnl")))

    if not isinstance(data, dict) or not isinstance(data.get("domains"), dict):
        raise ValueError(f"ROI ledger {path}: missing or invalid domains")
    for domain, entry in data["domains"].items():
        if (not isinstance(entry, dict) or not isinstance(entry.get("day"), str)
                or not entry["day"] or "since" not in entry
                or not (entry["since"] is None or isinstance(entry["since"], str))
                or not isinstance(entry.get("updated_at"), str) or not entry["updated_at"]
                or not valid_row(entry.get("latest"))
                or not valid_row(entry.get("cumulative"))
                or ("days" in entry and (not isinstance(entry["days"], dict)
                    or any(not isinstance(k, str) or not valid_row(v)
                           for k, v in entry["days"].items())))):
            raise ValueError(f"ROI ledger {path}: missing or invalid fields for {domain}")
        try:
            _date(entry["day"], "day")
            if entry["since"] is not None:
                _date(entry["since"], "since")
            for day in entry.get("days", {}):
                _date(day, "day")
        except ValueError as exc:
            raise ValueError(f"ROI ledger {path}: {domain}: {exc}") from exc
        if "days" in entry:
            scoped = {d: row for d, row in entry["days"].items()
                      if (entry["since"] or "") <= d <= entry["day"]}
            if (entry["cumulative"] != add_rows(scoped.values())
                    or entry["latest"] != scoped.get(entry["day"], make_row())):
                raise ValueError(f"ROI ledger {path}: inconsistent {domain} history")


@contextlib.contextmanager
def _locked(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = path.with_suffix(path.suffix + ".lock")
    with open(lock, "a+") as handle:
        if fcntl is not None:
            fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            if fcntl is not None:
                fcntl.flock(handle, fcntl.LOCK_UN)


def _write(path: Path, data: dict, expected: dict) -> None:
    _validate(data, path)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".roi_board.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False)
        if load_board(path) != expected:
            raise ValueError(f"ROI ledger {path}: changed before write")
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def _date(value: str, name: str) -> str:
    try:
        if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
            raise ValueError()
    except ValueError as exc:
        raise ValueError(f"invalid ROI {name}: {value}") from exc
    return value


def _row(row: Mapping[str, Any], *, complete: bool = False) -> dict:
    fields = {"bets", "hits", "stake", "pnl", "settled_bets"}
    if (not isinstance(row, Mapping) or set(row) - fields
            or (complete and any(k not in row or row[k] is None for k in ("bets", "hits", "pnl")))):
        raise ValueError("invalid or incomplete ROI row")
    ids = row.get("settled_bets")
    if ids is not None and (not isinstance(ids, list) or any(not isinstance(x, str) for x in ids)
                            or len(ids) != len(set(ids)) or len(ids) != row.get("bets")):
        raise ValueError("invalid settled bet identities")
    result = make_row(**{k: v for k, v in row.items() if k != "settled_bets"})
    if ids is not None:
        result["settled_bets"] = sorted(ids)
    return result


def _days(days: Mapping[str, Mapping[str, Any]]) -> dict:
    if not isinstance(days, Mapping):
        raise ValueError("invalid ROI history")
    return {_date(day, "day"): _row(row, complete=True) for day, row in days.items()}


def write_row(path: Path, update):
    """One locked read-modify-write transaction for every board update."""
    with _locked(path):
        data = load_board(path)
        expected = copy.deepcopy(data)
        result, changed = update(data)
        if changed:
            _write(path, data, expected)
        return result


def record(domain: str, *, day: str, latest: Mapping[str, Any],
           cumulative: Mapping[str, Any], since: str | None = None,
           days: Mapping[str, Mapping[str, Any]] | None = None,
           path: Path | None = None, allow_history_change: bool = False) -> dict:
    path = Path(path or ledger_path())
    if domain not in DOMAIN_LABELS:
        raise ValueError(f"unknown ROI domain: {domain}")
    _date(day, "day")
    if since is not None:
        _date(since, "since")
    latest, cumulative = _row(latest), _row(cumulative)
    days = _days(days) if days is not None else None

    def update(data):
        old = data["domains"].get(domain, {})
        effective_since = since if since is not None else old.get("since")
        if old and day < old["day"] and not allow_history_change:
            raise ValueError(f"ROI ledger {path}: {domain} history would regress")
        if not allow_history_change:
            if days is not None and set(old.get("days", {})) - set(days):
                raise ValueError(f"ROI ledger {path}: {domain} history would lose days")
            if "days" not in old and old and cumulative["bets"] < old["cumulative"]["bets"]:
                raise ValueError(f"ROI ledger {path}: {domain} history would shrink")
        entry = {"day": day, "latest": latest, "cumulative": cumulative,
                 "since": effective_since, "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        if days is not None:
            entry["days"] = days
        elif "days" in old:
            entry["days"] = old["days"]
        if since is None and old.get("_since_inferred"):
            entry["_since_inferred"] = True
        data["domains"][domain] = entry
        return entry, True
    return write_row(path, update)


def record_days(domain: str, days: Mapping[str, Mapping[str, Any]], *, day: str,
                since: str | None = None, path: Path | None = None,
                merge: bool = False, allow_history_change: bool = False) -> dict:
    path = Path(path or ledger_path())
    if domain not in DOMAIN_LABELS:
        raise ValueError(f"unknown ROI domain: {domain}")
    _date(day, "day")
    if since is not None:
        _date(since, "since")
    days = _days(days)

    def update(data):
        entry = data["domains"].get(domain)
        if merge and entry is not None and "days" not in entry:
            raise ValueError(f"ROI ledger {path}: {domain} history unavailable")
        old = (entry or {}).get("days", {})
        if not merge and not allow_history_change and set(old) - set(days):
            raise ValueError(f"ROI ledger {path}: {domain} history would lose days")
        merged = {**old, **days} if merge else dict(days)
        final_day = max(day, entry["day"]) if entry else day
        inferred = since is None and (entry is None or entry.get("_since_inferred", False))
        start = since if since is not None else (None if inferred else (entry or {}).get("since"))
        upto = {k: v for k, v in merged.items() if (start or "") <= k <= final_day}
        cumulative = add_rows(upto.values())
        if (entry and "days" not in entry and not allow_history_change
                and cumulative["bets"] < entry["cumulative"]["bets"]):
            raise ValueError(f"ROI ledger {path}: {domain} history would shrink")
        result = {"day": final_day, "latest": upto.get(final_day, make_row()),
                  "cumulative": cumulative, "since": start or (min(upto) if upto else None),
                  "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                  "days": dict(sorted(merged.items()))}
        if inferred:
            result["_since_inferred"] = True
        data["domains"][domain] = result
        returned = result if day == final_day else {**result, "day": day, "latest": merged.get(day, make_row())}
        return returned, True
    return write_row(path, update)


def recover_missing_day(day: str, verified: Mapping[str, Mapping[str, Mapping[str, Any]]], *,
                        path: Path | None = None) -> list[str]:
    """Fill one verified gap atomically without replacing history."""
    path = Path(path or ledger_path())
    _date(day, "day")
    verified = {domain: _days(rows) for domain, rows in verified.items()}
    if any(domain not in DOMAIN_LABELS for domain in verified):
        raise ValueError("unknown ROI domain")

    def update(data):
        written = []
        for domain, raw in verified.items():
            old = data["domains"].get(domain)
            if not old or old["day"] > day:
                raise ValueError(f"unavailable or newer {domain} board")
            previous = old.get("days")
            if not isinstance(previous, dict) or any(d > old["day"] for d in previous):
                raise ValueError(f"unverified {domain} history")
            source = {d: row for d, row in raw.items() if (old.get("since") or "") <= d <= day}
            scoped = {d: row for d, row in previous.items() if d >= (old.get("since") or "")}
            if (old["cumulative"] != add_rows(scoped.values())
                    or old["latest"] != scoped.get(old["day"], make_row())
                    or scoped != {d: row for d, row in source.items() if d <= old["day"]}):
                raise ValueError(f"changed {domain} history")
            if old["day"] == day:
                continue
            if set(source) - set(previous) - {day}:
                raise ValueError(f"additional gaps in {domain} history")
            data["domains"][domain] = {**old, "day": day, "latest": source.get(day, make_row()),
                "days": {**previous, **source}, "since": old.get("since") or min(source, default=None),
                "cumulative": add_rows(source.values()),
                "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
            written.append(domain)
        return written, bool(written)
    return write_row(path, update)


def known_days(domain: str, path: Path | None = None) -> set[str]:
    entry = load_board(path)["domains"].get(domain)
    if entry is not None and "days" not in entry:
        raise ValueError(f"ROI ledger {path or ledger_path()}: {domain} history unavailable")
    return set((entry or {}).get("days", {}))


# ── 舊帳更正（D23）────────────────────────────────────────────────────────
# 唔改結算 code、唔改每日原帳：累計顯示 = 原帳累計 + 固定更正清單合計。
# ROI 板（render）同 dashboard Portfolio（roi_board_export）都只經 `corrected_cumulative`。
# 拎走清單入面嘅項目即還原；最近結算日（latest）永遠唔加更正。

CORRECTIONS_PATH = HERE.parent / "resources" / "roi_corrections.json"
CORRECTIONS_SCHEMA = "roi-corrections/v1"
_CORRECTION_TOTALS = {"A": (11, 4, -1.41), "B": (3, 0, -3.0)}
_C_CORRECTION_TOTAL = (25, 9.0789)
_CORRECTION_KEYS = ("domain", "group", "date", "venue", "race", "horse", "reason",
                    "d_bets", "d_hits", "d_stake", "d_pnl", "evidence")


def load_corrections(path: Path | None = None) -> list[dict]:
    """讀固定更正清單；任何格式問題一律 ValueError（呼叫者顯示原帳加警告）。"""
    path = Path(path or CORRECTIONS_PATH)
    try:
        def unique(pairs):
            result = {}
            for key, value in pairs:
                if key in result:
                    raise ValueError(f"duplicate key: {key}")
                result[key] = value
            return result
        data = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique)
    except FileNotFoundError:
        return []
    except (OSError, ValueError, UnicodeError) as exc:
        raise ValueError(f"更正清單 {path}：{exc}") from exc
    if (not isinstance(data, dict) or data.get("schema") != CORRECTIONS_SCHEMA
            or not isinstance(data.get("corrections"), list)):
        raise ValueError(f"更正清單 {path}：schema 或 corrections 無效")
    out, seen = [], set()
    for i, item in enumerate(data["corrections"]):
        where = f"更正清單 {path} 第 {i + 1} 項"
        if not isinstance(item, dict) or set(item) != set(_CORRECTION_KEYS):
            raise ValueError(f"{where}：欄位唔啱（要 {', '.join(_CORRECTION_KEYS)}）")
        if item["domain"] != "au":
            raise ValueError(f"{where}：未知旺財 {item['domain']}")
        _date(item["date"], "correction date")
        if item["group"] not in ("A", "B", "C"):
            raise ValueError(f"{where}：組別無效")
        if (not all(isinstance(item[k], str) and item[k].strip() for k in ("group", "venue", "horse", "reason", "evidence"))
                or isinstance(item["race"], bool) or not isinstance(item["race"], int)):
            raise ValueError(f"{where}：馬場／場／馬／原因／證據無效")
        if item["horse"].strip().casefold() in {"thurmond", "reddivo"} or "待核實" in item["evidence"]:
            raise ValueError(f"{where}：待核實項目唔可以入帳")
        for k in ("d_bets", "d_hits", "d_stake", "d_pnl"):
            if isinstance(item[k], bool) or not isinstance(item[k], (int, float)) or not math.isfinite(item[k]) \
                    or (k in ("d_bets", "d_hits") and not isinstance(item[k], int)):
                raise ValueError(f"{where}：{k} 無效")
        if item["group"] == "C":
            if (item["d_bets"] != 0 or item["d_stake"] != 0 or item["d_hits"] != 0
                    or item["d_pnl"] <= 0):
                raise ValueError(f"{where}：更正數字無效")
        elif (item["d_bets"] != 1 or item["d_stake"] != 1 or item["d_hits"] not in (0, 1)
                or (item["d_hits"] == 0 and item["d_pnl"] != -1)
                or (item["d_hits"] == 1 and item["d_pnl"] < 0.25)
                or (item["group"] == "B" and item["d_hits"] != 0)):
            raise ValueError(f"{where}：更正數字無效")
        key = (item["domain"], item["date"], item["venue"], item["race"], item["horse"])
        if key in seen:
            raise ValueError(f"{where}：同一注重複")
        seen.add(key)
        out.append(dict(item))
    if out:
        c_rows = [item for item in out if item["group"] == "C"]
        if c_rows and ((len(c_rows), round(math.fsum(item["d_pnl"] for item in c_rows), 4)) != _C_CORRECTION_TOTAL):
            raise ValueError(f"更正清單 {path}：C 組合計唔符已核實數字")
        for group, target in _CORRECTION_TOTALS.items():
            rows = [item for item in out if item["group"] == group]
            actual = (len(rows), sum(item["d_hits"] for item in rows),
                      round(math.fsum(item["d_pnl"] for item in rows), 2))
            if actual != target:
                raise ValueError(f"更正清單 {path}：{group} 組合計唔符已批准數字")
    return out


def corrected_cumulative(domain: str, entry: Mapping[str, Any] | None, *,
                         corrections_path: Path | None = None) -> dict:
    """唯一計更正累計嘅函數。回傳 raw（原帳累計）、cumulative（顯示用）、applied、total、warnings。

    清單壞 → cumulative = raw，warnings 講明；更正日期唔喺板上（冇呢日、或喺 since..day 之外）→ 唔計嗰項並警告。"""
    entry = entry if isinstance(entry, Mapping) else {}
    raw = make_row(**{k: (entry.get("cumulative") or {}).get(k) for k in ("bets", "hits", "stake", "pnl")})
    result = {"raw": raw, "cumulative": dict(raw), "applied": [], "total": make_row(), "warnings": []}
    if domain != "au":   # 清單只收澳洲舊帳；壞檔唔應該警告其他旺財
        return result
    try:
        items = [c for c in load_corrections(corrections_path) if c["domain"] == domain]
    except ValueError as exc:
        logging.getLogger(__name__).warning("更正清單讀取失敗：%s", exc)
        result["warnings"].append("更正清單讀唔到，顯示原帳")
        return result
    days = entry.get("days") if isinstance(entry.get("days"), Mapping) else {}
    since, last = entry.get("since") or "", entry.get("day") or ""
    for c in items:
        if c["date"] not in days or not (since <= c["date"] <= last):
            result["warnings"].append(
                f"更正 {c['date']} {c['venue']} R{c['race']} {c['horse']} 唔喺板上，唔計")
            continue
        result["applied"].append(c)
    if result["applied"]:
        total = result["total"]
        for c in result["applied"]:
            total["bets"] += int(c["d_bets"])
            total["hits"] += int(c["d_hits"])
            total["stake"] = round(total["stake"] + float(c["d_stake"]), 4)
            total["pnl"] = round(total["pnl"] + float(c["d_pnl"]), 4)
        result["cumulative"] = {"bets": raw["bets"] + total["bets"], "hits": raw["hits"] + total["hits"],
                                "stake": round(raw["stake"] + total["stake"], 4),
                                "pnl": round(raw["pnl"] + total["pnl"], 4)}
    return result


def correction_lines(fix: Mapping[str, Any]) -> list[str]:
    """板上「已更正 N 注，合計 ±X u」連逐注原因，同警告。"""
    lines = []
    if fix["applied"]:
        lines.append(f"  已更正 {len(fix['applied'])} 注，合計 {_money(fix['total']['pnl'])}"
                     f"（原帳累計 {_money(fix['raw']['pnl'])}）")
        lines += [f"    · {c['date'][5:]} {c['venue']} R{c['race']} {c['horse']}："
                  f"{c['reason']}（{_money(float(c['d_pnl']))}）" for c in fix["applied"]]
    lines += [f"  ⚠️ {w}" for w in fix["warnings"]]
    return lines


# ── 出訊息 ──────────────────────────────────────────────────────────────

def _money(value: float) -> str:
    text = f"{abs(value):.2f}u"
    return ("+" if value >= 0 else "−") + text


def _pct(row: Mapping[str, Any]) -> str:
    stake = float(row.get("stake") or 0.0)
    if not stake:
        return "—"
    pct = 100.0 * float(row.get("pnl") or 0.0) / stake
    return ("+" if pct >= 0 else "−") + f"{abs(pct):.1f}%"


def format_row(label: str, row: Mapping[str, Any]) -> str:
    bets = int(row.get("bets") or 0)
    if not bets:
        return f"  {label}：冇注"
    return (f"  {label}：{bets} 注｜中 {int(row.get('hits') or 0)}｜"
            f"ROI {_money(float(row.get('pnl') or 0.0))}｜{_pct(row)}")


def _short(day: str) -> str:
    return day[5:] if len(day) == 10 else day


def _day_word(day: str, today: str) -> str:
    if day == today:
        return "今日"
    try:
        if day == (date.fromisoformat(today) - timedelta(days=1)).isoformat():
            return "昨日"
    except ValueError:
        pass
    return "最近"


def render(*, updated: str | None = None, today: str | None = None,
           path: Path | None = None, title: str = "📊 旺財 ROI",
           corrections_path: Path | None = None) -> str:
    data = load_board(path)
    today = today or date.today().isoformat()
    lines = [f"{title}｜{today}"]
    if updated in DOMAIN_LABELS:
        lines.append(f"🆕 啱啱結算：{DOMAIN_LABELS[updated]}")
    totals, shown = [], set()
    ordered =[d for d in DOMAINS if d[0] not in TRACK_ONLY] + [d for d in DOMAINS if d[0] in TRACK_ONLY]
    for key, label in ordered:
        entry = data["domains"].get(key)
        lines.append("")
        if key in TRACK_ONLY:
            label = label[:-1] + "，唔計入合共）" if label.endswith("）") else label + "（只追蹤，唔計入合共）"
        lines.append(label + (" 🆕" if updated and (key == updated or (updated == "nba" and key == "nba_featured")) else ""))
        if not entry:
            lines.append("  未有紀錄")
            continue
        day = str(entry.get("day") or "")
        lines.append(format_row(f"{_day_word(day, today)}（{_short(day)}）",
                                entry.get("latest") or {}))
        since = entry.get("since")
        fix = corrected_cumulative(key, entry, corrections_path=corrections_path)
        lines.append(format_row(f"累計（{since} 起）" if since else "累計", fix["cumulative"]))
        # 逐注原因只喺 dashboard 列；每朝訊息淨係一行，唔好日日重複成張清單。
        for line in (x for x in correction_lines(fix) if not x.startswith("    · ")):
            if line not in shown:          # 壞檔警告每個旺財都一樣，只出一次
                shown.add(line)
                lines.append(line)
        if key not in TRACK_ONLY:
            totals.append(fix["cumulative"])
    if len(totals) > 1:
        lines.append("")
        lines.append(format_row("合共累計", add_rows(totals)).strip())
    lines.append("")
    lines.append("每注 1u 平注；ROI 係歷史結果，唔保證之後為正。")
    return "\n".join(lines)


def publish(updated: str | None = None, *, today: str | None = None,
            path: Path | None = None, dry_run: bool = False,
            title: str = "📊 旺財 ROI") -> dict:
    """出板並發俾 Kelvin + Heison。回傳 racing_telegram 嘅結果 dict。"""
    if str(HERE) not in sys.path:
        sys.path.insert(0, str(HERE))
    from racing_telegram import send_message  # noqa: PLC0415

    text = render(updated=updated, today=today, path=path, title=title)
    result = send_message(text, audience="content", dry_run=dry_run)
    result["text"] = text
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="旺財統一 ROI 板")
    parser.add_argument("--summary", action="store_true",
                        help="發每朝總結（Kelvin + Heison）")
    parser.add_argument("--date", help="訊息日期（預設今日）")
    parser.add_argument("--dry-run", action="store_true", help="只印，唔發")
    args = parser.parse_args(argv)
    if not args.summary:
        print(render(today=args.date))
        return 0
    result = publish(today=args.date, dry_run=args.dry_run, title="☀️ 旺財每日 ROI 總結")
    print(result.get("text", ""))
    print(f"Telegram: {result.get('status')}")
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
