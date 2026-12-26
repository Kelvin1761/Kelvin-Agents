#!/usr/bin/env python3
"""AU Betfair 市場走勢記錄器（EXP-20261106-02 修訂：用 API 自己記錄，Basic 歷史數據資料檢查唔過）。**唔落注**。

    au_betfair_logger.py snapshot            # launchd 每 60 秒：未來 75 分鐘開跑嘅 AU 純種馬 WIN＋PLACE 市場，最佳買／賣價＋LTP
    au_betfair_logger.py settle [--date D]   # 每晚：配結果（WINNER／LOSER）同 BSP
    au_betfair_logger.py status --output F   # forward tracker 讀：有齊 T−60、T−5 快照兼已結算嘅場數

資料：`/Volumes/Kelvin Hardisk 1/WongChoi-Archive/betfair-market-log/<悉尼日期>/{catalogue,snapshots,settle}.jsonl`
（外置碟；冇掛載就停手唔寫，結束碼 3，每晚結算時推 Telegram）。
delayed key：價延遲 1–180 秒（每行記 `delayed`），冇成交量。harness（Pace／Trot）剔走。
"""
from __future__ import annotations

import fcntl
import argparse
import http.client
import json
import math
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import betfair_client as bf  # noqa: E402

SYDNEY = ZoneInfo("Australia/Sydney")
# 用戶 2026-11-06：數據放外置碟（Mac 內置碟位唔多）。⚠️ 唔用 symlink（AGENTS.md：拔碟 = 靜靜讀空）；
# 寫之前確認碟有掛載，冇就停手、唔寫入內置碟（否則 /Volumes/... 會靜靜變成本機資料夾）。
LOG_ROOT = Path(os.environ.get("WONGCHOI_BETFAIR_LOG_ROOT",
                               "/Volumes/Kelvin Hardisk 1/WongChoi-Archive/betfair-market-log"))
STATE_DIR = HERE.parent / "au_daily_auto" / "work"


class DiskOffline(RuntimeError):
    pass


def ensure_log_root(root: Path | None = None) -> Path:
    """外置碟路徑（/Volumes/<碟>/...）一定要個碟真係掛載咗；其他路徑（測試）照用。"""
    root = root or LOG_ROOT
    parts = root.parts
    if len(parts) > 2 and parts[1] == "Volumes" and not os.path.ismount(os.path.join("/", parts[1], parts[2])):
        raise DiskOffline(f"外置碟 {parts[2]} 冇掛載")
    root.mkdir(parents=True, exist_ok=True)
    return root
HARNESS = re.compile(r"\b(Pace|Trot|Pacers?|Trotters?)\b", re.I)
AHEAD_MIN, BEHIND_MIN = 75, 10
QUIET_HOURS = range(1, 9)        # 悉尼 01:00–08:59 冇 AU 賽事，唔 call API
BOOK_CHUNK = 40                  # EX_BEST_OFFERS weight 5 × 40 = 200（Betfair 上限）
SETTLE_CHUNK = 25                # 用 40 會 TOO_MUCH_DATA（2026-11-07..16 每晚結算都失敗）；SP_AVAILABLE weight 3 × 25 = 75
# ⚠️ 一定要 SP_AVAILABLE：淨係 SP_TRADED 嘅話 Betfair 唔會回 `sp` 欄（冇 actualSP），
# 11-06 → 11-24 每晚結算咗 1.6 萬匹，bsp 全部 null 而冇人知（EXP-20261124-91，真 API 驗證）。
SETTLE_PRICE_DATA = ["SP_AVAILABLE"]
SETTLE_LOOKBACK_DAYS = 7         # 每晚補返之前 7 日未結算嘅市場：一晚失敗唔會永久冇咗賽果
TARGET_RACES = 2000             # 只計 WIN（預先登記嘅分析）；PLACE 只係記錄，分析要另開協議
MARKET_TYPES = ("WIN", "PLACE")  # 用戶 2026-11-06：「can we track place as well」
WINDOWS = {"t60": (70, 60), "t15": (18, 15), "t5": (8, 5)}   # 開跑前 [早, 遲] 分鐘內最後一張未開跑快照


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def day_dir(when: datetime) -> Path:
    path = ensure_log_root() / when.astimezone(SYDNEY).strftime("%Y-%m-%d")
    path.mkdir(parents=True, exist_ok=True)
    return path


def append(path: Path, rows: list[dict]) -> None:
    """追加；上次寫到一半（最尾冇換行）先補換行，唔會將新行黐落舊行（A7）。壞行照留，由 read() 嚴格報錯。"""
    if rows:
        with path.open("ab+") as fh:
            fcntl.flock(fh, fcntl.LOCK_EX)
            if fh.seek(0, 2):
                fh.seek(-1, 2)
                if fh.read(1) != b"\n":
                    fh.write(b"\n")
            for row in rows:
                fh.write((json.dumps(row, ensure_ascii=False) + "\n").encode("utf-8"))


def read(path: Path, *, skip_bad_lines: bool = False) -> list[dict]:
    try:
        lines = path.read_bytes().splitlines()
    except FileNotFoundError:
        return []
    rows = []
    for number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except (ValueError, UnicodeDecodeError):
            if not skip_bad_lines:
                raise
            print(f"警告：{path} 第 {number} 行損壞，收價暫時略過；原檔保留", file=sys.stderr)
    if any(not isinstance(row, dict) for row in rows):
        raise ValueError(f"{path}: 紀錄唔係物件")
    for row in rows:
        if not row.get("market"):
            raise ValueError(f"{path}: 缺市場身份")
        if path.name == "settle.jsonl" and (not isinstance(row.get("runners"), list)
                or any(not isinstance(r, dict) for r in row["runners"])):
            raise ValueError(f"{path}: 結算名單壞")
        if path.name == "snapshots.jsonl" and not isinstance(row.get("ts"), (int, float)):
            raise ValueError(f"{path}: 快照缺時間")
    return rows


def quarantine_tail(path: Path) -> None:
    """只隔離未寫完嘅尾行；中間壞行照由嚴格讀取報錯。"""
    import tempfile
    try:
        with path.open("r+b") as source:
            fcntl.flock(source, fcntl.LOCK_EX)
            data = source.read()
            if not data or data.endswith(b"\n"):
                return
            last = data.rsplit(b"\n", 1)[-1]
            try:
                json.loads(last)
                return
            except (ValueError, UnicodeDecodeError):
                pass
            with tempfile.NamedTemporaryFile(prefix=path.name + ".corrupt.", dir=path.parent, delete=False) as backup:
                backup.write(last)
                backup.flush()
                os.fsync(backup.fileno())
            source.truncate(len(data) - len(last))
            print(f"警告：{path} 尾行不完整，已隔離", file=sys.stderr)
    except FileNotFoundError:
        return


def is_thoroughbred(market: dict) -> bool:
    return not HARNESS.search(market.get("marketName") or "")


def catalogue(now: datetime, rpc=bf.rpc) -> list[dict]:
    flt = {"eventTypeIds": ["7"], "marketCountries": ["AU"], "marketTypeCodes": list(MARKET_TYPES),
           "marketStartTime": {"from": iso(now - timedelta(minutes=BEHIND_MIN)),
                               "to": iso(now + timedelta(minutes=AHEAD_MIN))}}
    out = rpc("listMarketCatalogue", {"filter": flt, "maxResults": 200,
                                      "marketProjection": ["MARKET_START_TIME", "RUNNER_DESCRIPTION", "EVENT",
                                                           "MARKET_DESCRIPTION"]})
    markets = out or []
    kind = lambda m: (m.get("description") or {}).get("marketType")  # noqa: E731
    key = lambda m: ((m.get("event") or {}).get("id"), m.get("marketStartTime"))  # noqa: E731
    wins = [m for m in markets if kind(m) in ("WIN", None) and is_thoroughbred(m)]
    # PLACE 市場名係「To Be Placed」，冇 Pace／Trot 字眼 —— 一定要跟返同 event 同開跑時間嘅純種馬 WIN 市場先收
    win_keys = {key(m) for m in wins}
    return wins + [m for m in markets if kind(m) == "PLACE" and key(m) in win_keys]


def book_rows(markets: list[dict], now_ms: int, rpc=bf.rpc) -> list[dict]:
    starts = {m["marketId"]: m.get("marketStartTime") for m in markets}
    rows = []
    ids = list(starts)
    for i in range(0, len(ids), BOOK_CHUNK):
        books = rpc("listMarketBook", {"marketIds": ids[i:i + BOOK_CHUNK], "priceProjection": {
            "priceData": ["EX_BEST_OFFERS"], "exBestOffersOverrides": {"bestPricesDepth": 1}}}) or []
        for book in books:
            runners = []
            for r in book.get("runners") or []:
                ex = r.get("ex") or {}
                back = (ex.get("availableToBack") or [{}])[0]
                lay = (ex.get("availableToLay") or [{}])[0]
                runners.append({"id": r.get("selectionId"), "status": r.get("status"), "ltp": r.get("lastPriceTraded"),
                                "back": back.get("price"), "back_size": back.get("size"),
                                "lay": lay.get("price"), "lay_size": lay.get("size")})
            rows.append({"ts": now_ms,
                         "market": book.get("marketId"), "start": starts.get(book.get("marketId")),
                         "status": book.get("status"), "inplay": book.get("inplay"), "winners": book.get("numberOfWinners"),
                         "delayed": book.get("isMarketDataDelayed"), "runners": runners})
    return rows


def cmd_snapshot(now: datetime | None = None, rpc=bf.rpc) -> int:
    now = now or datetime.now(timezone.utc)
    if now.astimezone(SYDNEY).hour in QUIET_HOURS:
        return 0
    markets = catalogue(now, rpc)
    if not markets:
        return 0
    folder = day_dir(now)
    catalogue_path = folder / "catalogue.jsonl"
    quarantine_tail(catalogue_path)
    quarantine_tail(folder / "snapshots.jsonl")
    seen = {m["market"] for m in read(catalogue_path, skip_bad_lines=True)}
    append(folder / "catalogue.jsonl", [{
        "market": m["marketId"], "type": (m.get("description") or {}).get("marketType"),
        "event_id": (m.get("event") or {}).get("id"), "name": m.get("marketName"), "start": m.get("marketStartTime"),
        "event": (m.get("event") or {}).get("name"), "venue": (m.get("event") or {}).get("venue"),
        # 佣金率（%，市場底率）：VIC 8、NSW 10 …… 唔係 5；計 ROI 一定要用呢個（2026-11-16 查實）
        "mbr": (m.get("description") or {}).get("marketBaseRate"),
        "runners": [{"id": r.get("selectionId"), "name": r.get("runnerName")} for r in m.get("runners") or []],
    } for m in markets if m["marketId"] not in seen])
    rows = book_rows(markets, int(now.timestamp() * 1000), rpc)
    append(folder / "snapshots.jsonl", rows)
    return len(rows)


def actual_sp(runner: dict) -> float | None:
    """Betfair `sp.actualSP` → float；退出馬係字串 "NaN"、未有就 None。"""
    try:
        v = float((runner.get("sp") or {}).get("actualSP"))
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) and v > 1 else None


def bsp_missing(row: dict) -> bool:
    """結算咗但係有跑嘅馬全部冇 BSP（11-24 之前嘅舊行）→ 要重新結算。"""
    runners = [r for r in row.get("runners") or [] if r.get("status") not in {"REMOVED", "REMOVED_VACANT"}]
    return not row.get("runners") or (bool(runners) and all(actual_sp({"sp": {"actualSP": r.get("bsp")}}) is None for r in runners))


def market_settlement_evidence(row: dict) -> dict:
    """只供「冇 BSP 要出聲」用：全退出（取消）同有冇 BSP。唔改 forward 場數。"""
    runners = row.get("runners") or []
    active = [r for r in runners if r.get("status") not in {"REMOVED", "REMOVED_VACANT"}]
    cancelled = row.get("status") == "CLOSED" and bool(runners) and not active
    has_bsp = any(actual_sp({"sp": {"actualSP": r.get("bsp")}}) is not None for r in active)
    return {"cancelled": cancelled, "has_bsp": has_bsp}


def latest_settle(folder: Path) -> dict[str, dict]:
    """→ {market: 最後一行 CLOSED 結算}。重新結算會 append 新行，讀嘅時候一定要攞最後一行。"""
    out = {}
    for s in read(folder / "settle.jsonl"):
        if s.get("status") == "CLOSED":
            if not s.get("market"):
                raise ValueError(f"{folder}: 結算缺市場身份")
            out[s["market"]] = s
    return out


def cmd_settle(date_str: str, rpc=bf.rpc) -> int:
    folder = ensure_log_root() / date_str
    ids = sorted({m["market"] for m in read(folder / "catalogue.jsonl")})
    quarantine_tail(folder / "settle.jsonl")
    done = {m for m, s in latest_settle(folder).items() if not bsp_missing(s)}
    todo = [i for i in ids if i not in done]
    rows = []
    for i in range(0, len(todo), SETTLE_CHUNK):
        books = rpc("listMarketBook", {"marketIds": todo[i:i + SETTLE_CHUNK],
                                       "priceProjection": {"priceData": SETTLE_PRICE_DATA}}) or []
        for book in books:
            if book.get("status") != "CLOSED":
                continue
            rows.append({"market": book.get("marketId"), "status": "CLOSED", "runners": [
                {"id": r.get("selectionId"), "status": r.get("status"),
                 "bsp": actual_sp(r)} for r in book.get("runners") or []]})
    append(folder / "settle.jsonl", rows)
    return len(rows)


def settle_days(days: list[str], rpc=bf.rpc) -> list[str]:
    """逐日結算；某日檔案壞（ValueError／OSError）只記低，繼續其他日。→ 失敗日清單。
    Betfair 錯誤同外置碟離線照舊即刻拋（全部日都一樣會失敗）。"""
    failed = []
    for d in days:
        try:
            print(f"settle {d}: {cmd_settle(d, rpc)} markets")
        except (ValueError, OSError, TypeError, AttributeError, bf.BetfairError, http.client.HTTPException) as exc:
            print(f"settle {d}: 結算失敗 {type(exc).__name__}: {exc}", file=sys.stderr)
            failed.append(f"{d} {type(exc).__name__}" + (f": {exc}" if isinstance(exc, bf.BetfairError) else ""))
    return failed


def usable_race(snaps: list[dict], start_iso: str) -> dict | None:
    """有齊 T−60／T−15／T−5（各自窗口內最後一張未開跑快照）→ {window: snapshot}；否則 None。"""
    t0 = datetime.strptime(start_iso.replace("Z", "+0000")[:19] + "+0000", "%Y-%m-%dT%H:%M:%S%z").timestamp() * 1000
    picked = {}
    for key, (early, late) in WINDOWS.items():
        lo, hi = t0 - early * 60000, t0 - late * 60000
        cands = [s for s in snaps if lo <= s["ts"] <= hi and not s.get("inplay") and s.get("status") == "OPEN"]
        if not cands:
            return None
        picked[key] = max(cands, key=lambda s: s["ts"])
    return picked


def market_type(row: dict) -> str:
    return row.get("type") or "WIN"      # 2026-11-06 加 PLACE 之前嘅目錄冇 type，嗰陣只記 WIN


def collect_counts(root: Path = LOG_ROOT) -> dict:
    """正式場數照舊計法。壞日（讀唔到／壞行）隔離唔計、列入 `unreadable_days`，其他日照計（A7）。"""
    races = days = place = with_bsp = closed = 0
    bad = []
    for folder in sorted(p for p in root.glob("20*") if p.is_dir()):
        try:
            cat = {m["market"]: m for m in read(folder / "catalogue.jsonl")}
            settled = latest_settle(folder)
            snaps = {}
            for s in read(folder / "snapshots.jsonl"):
                snaps.setdefault(s["market"], []).append(s)
            ok = [m for mid, m in cat.items() if mid in settled and m.get("start") and usable_race(snaps.get(mid, []), m["start"])]
        except (ValueError, OSError, KeyError, TypeError, AttributeError) as exc:
            bad.append(f"{folder.name}: {type(exc).__name__}")
            continue
        closed += len(settled)
        for settlement in settled.values():
            try:
                with_bsp += market_settlement_evidence(settlement)["has_bsp"]
            except (ValueError, TypeError, AttributeError, KeyError) as exc:
                bad.append(f"{folder.name}: BSP 分類 {type(exc).__name__}")
        n = sum(market_type(m) == "WIN" for m in ok)
        races += n
        place += sum(market_type(m) == "PLACE" for m in ok)
        days += bool(n)
    return {"races": races, "days": days, "place_markets": place, "settled_markets": closed,
            "settled_markets_with_bsp": with_bsp, "unreadable_days": bad}


def cmd_status(output: Path) -> dict:
    counts = collect_counts(ensure_log_root())
    status = {"experiment": "EXP-20261106-02", "kind": "betfair_market_log", "target_races": TARGET_RACES,
              "races_collected": counts["races"], "race_days": counts["days"],
              "place_markets_collected": counts["place_markets"],
              "settled_markets": counts["settled_markets"],
              "settled_markets_with_bsp": counts["settled_markets_with_bsp"],
              "unreadable_days": counts["unreadable_days"],
              "outcomes_visible": False, "state": "collecting",
              "generated_at": datetime.now(timezone.utc).isoformat()}
    output.write_text(json.dumps(status, ensure_ascii=False, indent=1), encoding="utf-8")
    return status


def notify_offline(reason: str) -> None:
    """外置碟冇掛載 → 推 Telegram（primary，淨係 Kelvin）；失敗唔影響結束碼。"""
    try:
        sys.path.insert(0, str(HERE.parent / "au_daily_auto"))
        import au_notify
        au_notify.push(f"⚠️ Betfair 市場走勢記錄停咗：{reason}。插返外置碟就會自動繼續（今日嘅快照冇咗）。",
                       title="🏇 AU Betfair 記錄", audience="primary")
    except Exception as exc:  # noqa: BLE001
        print(f"Telegram 推送失敗：{type(exc).__name__}", file=sys.stderr)


def notify_settle_failed(reason: str) -> None:
    """結算失敗 → 推 Telegram（primary）；之後 7 日內任何一晚成功都會自動補返。失敗唔影響結束碼。"""
    try:
        sys.path.insert(0, str(HERE.parent / "au_daily_auto"))
        import au_notify
        au_notify.push(f"⚠️ Betfair 市場走勢記錄：部分或全部結算失敗（{reason}）。"
                       f"受影響日子見上方；其他日子可能已結算，{SETTLE_LOOKBACK_DAYS} 日內修好會自動補返。",
                       title="🏇 AU Betfair 記錄", audience="primary")
    except Exception as exc:  # noqa: BLE001
        print(f"Telegram 推送失敗：{type(exc).__name__}", file=sys.stderr)


def check_bsp_present(date_str: str) -> bool:
    """今晚結算咗嘅市場冇一個有 BSP = 同 11-06 → 11-24 一樣靜靜壞咗 → 推 primary。"""
    settled = latest_settle(ensure_log_root() / date_str)
    if (not settled or all(market_settlement_evidence(s)["cancelled"] for s in settled.values())
            or any(market_settlement_evidence(s)["has_bsp"] for s in settled.values())):
        return True
    try:
        sys.path.insert(0, str(HERE.parent / "au_daily_auto"))
        import au_notify
        au_notify.push(f"⚠️ Betfair 記錄：{date_str} 結算咗 {len(settled)} 個市場但冇一個有 BSP。"
                       "市場尺 BSP 版同 BSP 研究會冇數據，要查 au_betfair_logger.py settle。",
                       title="🏇 AU Betfair 記錄", audience="primary")
    except Exception as exc:  # noqa: BLE001
        print(f"Telegram 推送失敗：{type(exc).__name__}", file=sys.stderr)
    return False


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("snapshot")
    s = sub.add_parser("settle")
    s.add_argument("--date", help="悉尼日期 YYYY-MM-DD（預設：今日同昨日）")
    st = sub.add_parser("status")
    st.add_argument("--output", required=True)
    args = ap.parse_args()
    try:
        if args.cmd == "snapshot":
            count = cmd_snapshot()
            print(f"snapshot rows {count}")
            if count:
                try:
                    preview = HERE.parent / 'au_wong_choi_auto' / 'scripts' / 'au_benter_preview.py'
                    subprocess.Popen([sys.executable, str(preview), '--worker'],
                                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL, start_new_session=True)
                except Exception as exc:  # Preview must never interrupt price logging.
                    print(f"Benter preview warning: {type(exc).__name__}: {exc}", file=sys.stderr)
                try:
                    exotic = HERE.parent / 'au_daily_auto' / 'au_exotic_shadow.py'
                    subprocess.Popen([sys.executable, str(exotic)], stdin=subprocess.DEVNULL,
                                     stdout=subprocess.DEVNULL, start_new_session=True)
                except Exception as exc:  # Shadow must never interrupt price logging.
                    print(f"AU exotic shadow warning: {type(exc).__name__}: {exc}", file=sys.stderr)
                try:
                    refund = HERE.parent / 'au_daily_auto' / 'au_refund_pick.py'
                    subprocess.Popen([sys.executable, str(refund)], stdin=subprocess.DEVNULL,
                                     stdout=subprocess.DEVNULL, start_new_session=True)
                except Exception as exc:  # 紙上記錄唔可以阻住記價
                    print(f"AU refund pick warning: {type(exc).__name__}: {exc}", file=sys.stderr)
        elif args.cmd == "settle":
            today = datetime.now(SYDNEY).date()
            days = [str(today - timedelta(days=k)) for k in range(SETTLE_LOOKBACK_DAYS, -1, -1)]
            failed = settle_days([args.date] if args.date else days)
            try:
                check_bsp_present(days[-1] if not args.date else args.date)
            except (ValueError, OSError, TypeError, AttributeError) as exc:
                failed.append(f"BSP 檢查: {type(exc).__name__}")
            if failed:            # 壞日只隔離嗰日，其他日已經結算；最後先彙報
                notify_settle_failed("；".join(failed))
                return 4
        else:
            print(json.dumps(cmd_status(Path(args.output)), ensure_ascii=False))
    except bf.BetfairError as exc:
        print(f"Betfair error: {exc}", file=sys.stderr)
        if args.cmd == "settle":            # 結算失敗 = 前向測試靜靜停咗（2026-11-07..16 冇人知），一定要推
            notify_settle_failed(str(exc))
        return 2
    except DiskOffline as exc:
        print(f"停手（冇寫入內置碟）：{exc}", file=sys.stderr)
        if args.cmd != "snapshot":          # 每晚結算時推一次 Telegram（快照每分鐘一次，唔推）
            notify_offline(str(exc))
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
