"""落注價封存（I429／K244，全部紙上）：四旺財正式出單嗰刻，封低實際落注價、來源、報價時間。

點解：收市價追蹤（`closing_value.py`）要知「我哋真係用咩價、幾時攞、喺邊度攞」先比得。各旺財
本身已經有自己嘅出單記錄（AU `AU_Bet_Slip.seal`、NBA 首次發佈 sidecar、網球 `featured_picks`），
但格式各自唔同；呢度只係出單嗰刻抄一份統一格式，**唔改揀注、唔改結算、唔回流評分**。

規矩：
  * 一注只封一次（`bet_id` 第一次寫入為準）；之後同一注再出單（更新卡、補發）一律唔覆蓋。
  * 決策當刻一併封：同線第二莊報價（冇就寫原因）、模型版本、機率、全部候選。
  * 停盤或改線用 `note()` 另寫一行，原因必填；唔會改原本封存。
  * 呼叫者一定要 try/except：封存失敗只可以出聲，唔准阻出單。

檔案：`<WongChoiControl>/bet_price_seals/<domain>/<day>.jsonl`（一行一注或一個事件）。
"""
from __future__ import annotations

import json
import math
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

_SHARED = str(Path(__file__).resolve().parents[1] / "shared_racing" / "scripts")
if _SHARED not in sys.path:
    sys.path.append(_SHARED)            # 放最尾：唔好遮住呼叫者自己同名嘅模組
from ledger_io import locked, read_jsonl  # noqa: E402

SCHEMA = "bet-price-seal/v1"
DOMAINS = ("au", "hkjc", "nba", "tennis")
NOTE_KINDS = ("withdrawn", "line_moved")
SUPPLEMENT_KIND = "second_quote"      # 第二莊補價（只限封存時標 pending 嘅 missing，只准一次）


def seal_root(root: Path | None = None) -> Path:
    if root is not None:
        return Path(root)
    if os.environ.get("WC_BET_PRICE_SEAL_ROOT"):
        return Path(os.environ["WC_BET_PRICE_SEAL_ROOT"])
    if "PYTEST_CURRENT_TEST" in os.environ:
        # 舊測試行到出單路徑都唔可以寫入真資料根（同 forward_board 一樣）
        return Path(tempfile.gettempdir()) / f"wc-bet-price-seal-pytest-{os.getpid()}"
    base = os.environ.get("WONGCHOI_CONTROL_STATE_ROOT") or (Path.home() / "WongChoiData" / "WongChoiControl")
    return Path(base) / "bet_price_seals"


def _path(domain: str, day: str, root: Path | None) -> Path:
    if domain not in DOMAINS:
        raise ValueError(f"unknown domain {domain!r}")
    datetime.strptime(day, "%Y-%m-%d")
    return seal_root(root) / domain / f"{day}.jsonl"


def _aware(value, field: str) -> str:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field} 唔係時間：{value!r}") from exc
    if parsed.utcoffset() is None:
        raise ValueError(f"{field} 冇時區：{value!r}")
    return parsed.isoformat()


def _price(value, field: str) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{field} 唔係價：{value!r}")
    price = float(value)
    if not math.isfinite(price) or price <= 1:
        raise ValueError(f"{field} 唔係有效價：{value!r}")
    return price


def _second(value) -> dict:
    """同線第二莊報價：{source, price, quoted_at[, line]}；冇就要 {"missing": 原因}。"""
    if not isinstance(value, dict):
        raise ValueError("second_quote 要係 dict（冇報價就寫 missing 原因）")
    if "missing" in value:
        if not str(value["missing"]).strip():
            raise ValueError("second_quote 冇報價要寫原因")
        out = {"missing": str(value["missing"])}
        if value.get("pending"):
            out["pending"] = True        # 第二莊檔未齊：之後准 `supplement_second` 補一次
        return out
    if not str(value.get("source") or "").strip():
        raise ValueError("second_quote 冇來源")
    out = {"source": str(value["source"]), "price": _price(value.get("price"), "second_quote.price"),
           "quoted_at": _aware(value.get("quoted_at"), "second_quote.quoted_at")}
    if value.get("line") is not None:
        out["line"] = float(value["line"])
    return out


def _bet_row(domain: str, day: str, bet: dict, sealed_at: str) -> dict:
    bet_id = bet.get("bet_id")
    if not isinstance(bet_id, str) or not bet_id:
        raise ValueError("bet_id 要係非空字串")
    if not str(bet.get("source") or "").strip():
        raise ValueError(f"{bet_id}：冇價來源")
    if not str(bet.get("model_version") or "").strip():
        raise ValueError(f"{bet_id}：冇模型版本")
    if not isinstance(bet.get("candidates"), list):
        raise ValueError(f"{bet_id}：候選要係 list")
    prob = bet.get("prob")
    if prob is not None and (isinstance(prob, bool) or not 0 <= float(prob) <= 1):
        raise ValueError(f"{bet_id}：機率唔喺 0–1")
    row = {"schema": SCHEMA, "kind": "bet", "domain": domain, "day": day, "bet_id": bet_id,
           "sealed_at": sealed_at, "price": _price(bet.get("price"), f"{bet_id}.price"),
           "source": str(bet["source"]), "quoted_at": _aware(bet.get("quoted_at"), f"{bet_id}.quoted_at"),
           "start": None if bet.get("start") is None else _aware(bet["start"], f"{bet_id}.start"),
           "line": None if bet.get("line") is None else float(bet["line"]),
           "side": bet.get("side"), "selection": bet.get("selection"), "ref": bet.get("ref") or {},
           "model_version": str(bet["model_version"]), "prob": None if prob is None else float(prob),
           "second_quote": _second(bet.get("second_quote")), "candidates": bet["candidates"]}
    json.dumps(row, allow_nan=False)        # 候選入面有 NaN／唔係 JSON 嘅嘢就拒收
    return row


def seal(domain: str, day: str, bets: list[dict], *, sealed_at=None, root: Path | None = None) -> dict:
    """封存出單嗰刻嘅價。任何一注唔合格 → 成批唔寫（拋 ValueError）；已封過嘅注唔覆蓋。"""
    at = _aware(sealed_at or datetime.now(timezone.utc), "sealed_at")
    rows = [_bet_row(domain, day, bet, at) for bet in bets]
    path = _path(domain, day, root)
    written = kept = 0
    with locked(path):
        seen = {r.get("bet_id") for r in read_jsonl(path) if isinstance(r, dict) and r.get("kind") == "bet"}
        fresh = []
        for row in rows:
            if row["bet_id"] in seen:
                kept += 1
                continue
            seen.add(row["bet_id"])
            fresh.append(row)
        if fresh:
            with open(path, "a", encoding="utf-8") as handle:
                for row in fresh:
                    handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
                handle.flush()
                os.fsync(handle.fileno())
            written = len(fresh)
    return {"written": written, "kept": kept, "path": str(path)}


def note(domain: str, day: str, bet_id: str, kind: str, reason: str, *, at=None,
         root: Path | None = None) -> None:
    """停盤（withdrawn）或改線（line_moved）：另寫一行事件，原因必填；原封存唔郁。"""
    if kind not in NOTE_KINDS:
        raise ValueError(f"unknown note kind {kind!r}")
    if not isinstance(bet_id, str) or not bet_id or not str(reason or "").strip():
        raise ValueError("停盤／改線要有 bet_id 同原因")
    row = {"schema": SCHEMA, "kind": kind, "domain": domain, "day": day, "bet_id": bet_id,
           "at": _aware(at or datetime.now(timezone.utc), "at"), "reason": str(reason)}
    path = _path(domain, day, root)
    with locked(path):
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
            handle.flush()
            os.fsync(handle.fileno())


def supplement_second(domain: str, day: str, bet_id: str, quote: dict, *, at=None,
                      root: Path | None = None) -> bool:
    """出單嗰刻第二莊檔未齊（封存 second_quote = {"missing", "pending": True}）先准補**一次**。
    已有價、唔係 pending、或者已經補過 → 唔寫，回 False。原封存行唔郁（另寫一行事件，`load` 合併）。"""
    second = _second(quote)
    second.pop("pending", None)          # 補嗰次就係最終
    row = {"schema": SCHEMA, "kind": SUPPLEMENT_KIND, "domain": domain, "day": day, "bet_id": bet_id,
           "at": _aware(at or datetime.now(timezone.utc), "at"), "second_quote": second}
    path = _path(domain, day, root)
    with locked(path):
        mine = [r for r in read_jsonl(path) if isinstance(r, dict) and r.get("schema") == SCHEMA
                and r.get("bet_id") == bet_id]
        sealed = next((r for r in mine if r.get("kind") == "bet"), None)
        if sealed is None or not (sealed.get("second_quote") or {}).get("pending"):
            return False
        if any(r.get("kind") == SUPPLEMENT_KIND for r in mine):
            return False
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
    return True


def load(domain: str, day: str, *, root: Path | None = None, bad: list[str] | None = None) -> tuple[dict, list]:
    """→ ({bet_id: 封存行}, [停盤／改線事件])。只讀。第二莊補價只會填 pending 嘅 missing，永遠唔覆寫已有價。"""
    seals, notes, supplements = {}, [], {}
    for row in read_jsonl(_path(domain, day, root), bad):
        if not isinstance(row, dict) or row.get("schema") != SCHEMA:
            continue
        if row.get("kind") == "bet":
            seals.setdefault(row.get("bet_id"), row)
        elif row.get("kind") in NOTE_KINDS:
            notes.append(row)
        elif row.get("kind") == SUPPLEMENT_KIND:
            supplements.setdefault(row.get("bet_id"), row)
    for bet_id, sup in supplements.items():
        sealed = seals.get(bet_id)
        if sealed is not None and (sealed.get("second_quote") or {}).get("pending"):
            seals[bet_id] = {**sealed, "second_quote": sup["second_quote"], "second_quote_at": sup.get("at")}
    return seals, notes
