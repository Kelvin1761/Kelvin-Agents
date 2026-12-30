#!/usr/bin/env python3
"""Kelvin 嘅落注策略 —— 選注、更新、結算。

規則（2026-08-12 Kelvin 定）：
  * 只考慮頭兩選。
  * 賠率細過 `MIN_ODDS` 嘅唔落（唔要短賠）。
  * 兩隻都合格嗰陣：其中一隻超過 `SPREAD_ODDS` 就兩隻都落；兩隻都喺
    `MIN_ODDS`–`SPREAD_ODDS` 之間就只落首選。
  * 一隻合格就落一隻，冇合格就唔落。

⚠️ **位注**（Kelvin 2026-08-12 確認）。門檻同分水都套落**位賠**，唔係贏賠。
Sportsbet 係固定賠率，所以落注嗰刻嘅位賠就係派彩價 —— 結算精確，唔使官方位置派彩。
入位嘅定義跟真實派彩：8 匹或以上派三位、5–7 匹派兩位、4 匹或以下淨係贏。

⚠️ 平注（每注 1 個單位）。呢個係刻意：注碼一變就唔係測「揀馬準唔準」，而係測
「注碼分配」，兩件事混埋一齊就分唔清邊個帶來收益。
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
_shared_scripts = str(Path(__file__).resolve().parents[2] / "shared_racing" / "scripts")
if _shared_scripts not in sys.path:
    sys.path.insert(0, _shared_scripts)
from wongchoi_roi import AU_PAPER_LABEL

MIN_ODDS = 2.0      # 位賠低過呢個唔落
SPREAD_ODDS = 3.0   # 兩隻都落嘅前提：至少一隻位賠高過呢個
STAKE = 1.0
MODE = "place"      # ⚠️ 位注。改成 "win" 就係贏注 —— 但實測位注好 9pp。
# 差少少就夠門檻嘅，列做「留意」。呢批係最有機會喺開跑前浮上 2.0 變成一注嘅，
# 所以晚更同早更兩張都要出 —— 唔出嘅話你要自己逐場翻賠率。
# 邊界同 MIN_ODDS 一樣取包含（1.85 本身算入），免得 1.85 呢個常見價位跌出兩邊。
WATCH_LOW = 1.85

RE_LABEL = re.compile(r"^## Race (\d+)\s*$\n- Performance label", re.M)
RE_TOP3 = re.compile(r"^- Model Top 3: (.+)$", re.M)
RE_HORSE = re.compile(r"#(\d+)\s+([^,#]+?)(?=,|$)")
RE_SP = re.compile(r"^(\d+)(?:st|nd|rd|th):\s*#(\d+)\s+.*?SP\$([\d.]+)", re.M)
# 完成名次唔可以靠 RE_SP：賽果檔有啲完成馬冇 SP（例：`9th: #8 Can't Touch This (7.03L)`），
# 以前因此當咗「遲退出」退注（08-12→11-23 有 2 注，兩注都跑輸，令 ROI 報好咗少少）。
RE_FINISH = re.compile(r"^(\d+)(?:st|nd|rd|th):\s*#(\d+)\b", re.M)
RE_RANK = re.compile(r"^\|\s*(\d+)\s*\|\s*(\d+)\s*\|\s*([^|]+?)\s*\|", re.M)


def watch(picks: list[tuple[int, str, float]]) -> list[tuple[int, str, float]]:
    """差少少就夠門檻 —— `WATCH_LOW` ≤ 賠率 < `MIN_ODDS`。

    ⚠️ 只睇頭兩選，同落注一樣。一隻第三選就算喺呢個區間都唔關事，因為佢無論
    賠率點都唔會變成一注。
    """
    return [p for p in picks[:2] if WATCH_LOW <= p[2] < MIN_ODDS]


def decide(picks: list[tuple[int, str, float]]) -> list[tuple[int, str, float]]:
    """[(馬號, 馬名, 賠率)]（已按排名排好）→ 應該落注嗰啲。"""
    ok = [p for p in picks[:2] if p[2] >= MIN_ODDS]
    if len(ok) < 2:
        return ok
    if max(p[2] for p in ok) > SPREAD_ODDS:
        return ok
    return ok[:1]          # 兩隻都係中短賠 —— 只落首選


def top_two(folder: Path, race_no: int) -> list[tuple[int, str]]:
    """由分析檔嘅排名表讀頭兩選。"""
    f = folder / f"Race_{race_no}_Auto_Analysis.md"
    if not f.exists():
        return []
    body = f.read_text(errors="replace")
    return parse_top_two(body)


def parse_top_two(body: str) -> list[tuple[int, str]]:
    """由分析內容讀頭兩選；封存快照可直接用核實過嘅內容。"""
    i = body.find("全場綜合戰力排名")
    if i < 0:
        return []
    rows = RE_RANK.findall(body[i:i + 4000])[:2]
    return [(int(n), nm.strip()) for _r, n, nm in rows]


def official_top_two(folder: Path, race_no: int) -> list[tuple[int, str]]:
    """正式排名頭兩選（落注用）：有效混合收據 → 收據名次；冇 → 照 `top_two`（分析檔，純引擎）。
    紙上／前向測試要純引擎，繼續叫 `top_two`。"""
    shared = str(Path(__file__).resolve().parents[2] / "shared_racing" / "scripts")
    if shared not in sys.path:
        sys.path.insert(0, shared)
    import blend_receipt  # noqa: PLC0415
    if not blend_receipt.has_receipts(folder):
        return top_two(folder, race_no)
    picks = blend_receipt.official_picks(folder, race_no, 2)
    return top_two(folder, race_no) if picks is None else [(n, name) for _r, n, name in picks]



def _published_top_two(folder: Path, race_no: int):
    """Return verified published picks, or None only when no pointer exists."""
    shared = str(Path(__file__).resolve().parents[2] / "shared_racing" / "scripts")
    if shared not in sys.path:
        sys.path.insert(0, shared)
    import au_race_versions as versions
    if not versions.INDEX_PATH.exists():
        return None
    index = versions.RaceVersions(versions.INDEX_PATH, readonly=True)
    pointer = index.get_published(folder.name, race_no)
    if pointer is None:
        return None
    snapshot = versions.resolve_snapshot(folder, pointer["snapshot_name"], pointer["manifest_sha"])
    from sealed_snapshot import SealedSnapshot
    import blend_receipt
    sealed = SealedSnapshot(snapshot)
    doc = json.loads((snapshot / "manifest.json").read_bytes())
    if (not sealed.verified or sealed.manifest_sha256 != pointer["manifest_sha"]
            or doc.get("event_id") != folder.name or doc.get("domain") != "au"
            or not doc.get("append_only")):
        raise ValueError("published snapshot identity invalid")
    analysis = f"Race_{race_no}_Auto_Analysis.md"
    receipt = blend_receipt.receipt_name(race_no)
    board = None
    if receipt in sealed.names(receipt):
        # 核對封存內容完整後，跟發佈端一樣：無效收據回落純引擎。
        sealed.read(receipt)
        sealed.read(f"Race_{race_no}_Logic.json")
        official = blend_receipt.official(snapshot, race_no, meeting=folder.name)
        if official is not None:
            board = blend_receipt.board(snapshot, race_no, official)
    if board is None:
        result = parse_top_two(sealed.read(analysis).decode("utf-8"))
    else:
        result = [(int(n), row["name"]) for n, row in sorted(board.items(), key=lambda item: item[1]["rank"])[:2]]
    if not result or index.get_published(folder.name, race_no) != pointer:
        raise ValueError("published ranking missing or changed")
    return result


def odds_at(folder: Path, race_no: int, which: str = "first", *, strict: bool = False, history=None) -> tuple[str, dict]:
    """`first` = 最早捕捉（晚更分析時）；`last` = 最新捕捉（早更）。"""
    try:
        hist = history if history is not None else json.loads((folder / "odds_history.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        if strict:
            raise
        return "", {}
    except (OSError, ValueError):
        if strict:
            raise
        return "", {}
    snaps = hist.get(str(race_no)) or {}
    if not snaps:
        return "", {}
    # ⚠️ 跳過馬號唔喺出賽名單嘅快照（入錯場嘅硬證據，odds_quality.outside_field）。
    # 2026-11-21：raceId 亂序令早更快照入錯場，張單印咗另一場嘅價、ROI 用錯價結算。
    from odds_quality import field_numbers, outside_field  # noqa: PLC0415
    field = field_numbers(folder, race_no)
    keys = [k for k in sorted(snaps) if not outside_field(snaps[k], field)]
    if not keys:
        return "", {}
    when = keys[0 if which == "first" else -1]
    return when, {int(k): v for k, v in snaps[when].items()}


def race_bets(folder: Path, race_no: int, which: str = "first"):
    """回 (捕捉時間, 頭兩選同其位賠, 應該落嗰啲)。

    ⚠️ 用**位賠**做篩選 —— 門檻 2.0 同分水 3.0 都係位賠。用贏賠篩會揀出完全
    唔同嘅一批馬（位賠 ≥2 大約等於贏賠 ≥5–6）。
    """
    when, _prices, picks = _race_quote(folder, race_no, which)
    return when, picks, decide(picks)


def _race_quote(folder: Path, race_no: int, which: str, *, strict: bool = False, history=None):
    """(捕捉時間, 成場價表, 頭兩選連位賠)：只讀一次價，封存嘅價表同揀馬用嘅一定係同一張快照。"""
    when, prices = odds_at(folder, race_no, which, strict=True, history=history) if strict else odds_at(folder, race_no, which)
    idx = 0 if MODE == "win" else 1
    picks = []
    published = _published_top_two(folder, race_no) if strict else None
    for num, name in (published if published is not None else official_top_two(folder, race_no)):
        p = prices.get(num)
        try:
            odds = float(p[idx]) if p else None
        except (TypeError, ValueError):
            odds = None
        if odds:
            picks.append((num, name, odds))
    return when, prices, picks


# 一個 snapshot key 係 `2026-09-04T10:12:25|morning-rebuild`。個 tag 就係當日
# 早更到底跑咗未嘅權威證據 —— 2026-08-27 至 08-29 三日，control plane 將 10:00
# 嗰程當 `duplicate_skipped` 靜靜跳過（`heal()` 霸咗個 slot，已修），於是「落注單
# （當朝定價）」出嘅其實係前一晚嘅價，而張單上面睇唔出。實測嗰三日 5.5% 注落咗
# 喺冇出賽嘅馬（有早更嘅日子只係 1.5%）。
MORNING_TAGS = ("morning-refresh", "morning-rebuild")


def snapshot_tag(when: str) -> str:
    return when.partition("|")[2] or "unknown"


def is_morning(when: str) -> bool:
    return snapshot_tag(when) in MORNING_TAGS


def meeting_bets(folder: Path, which: str = "first", *, strict: bool = False):
    out, when_seen, tags = [], set(), set()
    races = sorted(int(m.group(1)) for m in
                   (re.search(r"Race_(\d+)_", f.name)
                    for f in folder.glob("Race_*_Auto_Analysis.md")) if m)
    history = json.loads((folder / "odds_history.json").read_text(encoding="utf-8")) if strict and races else None
    for rno in races:
        when, prices, picks = _race_quote(folder, rno, which, strict=True, history=history) if strict else _race_quote(folder, rno, which)
        if when:
            when_seen.add(when.split("|")[0][:16].replace("T", " "))
            tags.add(snapshot_tag(when))
        # captured／prices 只係畀封存用；舊結算路唔讀
        out.append({"race": rno, "picks": picks, "bets": decide(picks),
                    "watch": watch(picks), "captured": when, "prices": prices})
    return out, sorted(when_seen), sorted(tags)


def _venue(name: str) -> str:
    return re.sub(r"\s+Race\s+[\d\-]+$", "", name[11:]).strip()


def _is_incomplete_meeting(folder: Path) -> bool:
    """失敗／未完成嘅場次（有 `.analysis_pending` 或少於 `Race 1-N` 評分檔）唔准出單。"""
    if (folder / ".analysis_pending").exists():
        return True
    match = re.search(r" Race 1-(\d+)$", folder.name)
    if match:
        expected = int(match.group(1))
        scored = {
            int(m.group(1))
            for f in folder.glob("Race_*_Auto_Analysis.md")
            if (m := re.search(r"Race_(\d+)_", f.name))
        }
        if len(scored) < expected:
            return True
    return False


def _folders(day: str, problems=None):
    from wongchoi_paths import AU_RACING  # noqa: PLC0415

    root = Path(AU_RACING)
    seen = {}
    for base in (root, root / "Archive"):
        try:
            entries = list(os.scandir(base))
        except FileNotFoundError:
            if base == root:
                raise
            continue
        for entry in entries:
            if not entry.name.startswith(f"{day} "):
                continue
            d = Path(entry.path)
            # 封存咗嘅場次之後先標 pending 都要留低：唔係結算會靜靜漏咗已出嘅注（AU-2）
            try:
                if d.is_dir() and (not (d / ".analysis_pending").exists() or (d / SLIP_NAME).exists()
                                   or (d / SLIP_ATTEMPT).exists()):
                    seen.setdefault(d.name, d)
            except OSError as exc:
                if problems is None:
                    raise
                problems.append(f"{d.name}：讀檔失敗（{exc}），呢場唔出單")
    return [seen[k] for k in sorted(seen)]


# ---------------------------------------------------------------- 注單封存（AU-2）
# 封存單位 = 一個場次（meeting folder）：早更 10:00 同午間補發都會出 `update` 單，
# 第一次出到某場就封嗰場；之後同日再出，嗰場一律用封存版出文字，唔換注。
# 副檔名唔用 .json：唔好俾發佈凍結（au_progressive_publish.COPY_SUFFIXES）抄去 dashboard。
SLIP_NAME = "AU_Bet_Slip.seal"
SLIP_ATTEMPT = "AU_Bet_Slip.attempt"
SEALED_SINCE = "2026-12-28"
SLIP_SCHEMA = "au-bet-slip/v1"
STRATEGY_VERSION = (f"au_betting/v1 top2-official {MODE} min={MIN_ODDS:g} "
                    f"spread={SPREAD_ODDS:g} watch={WATCH_LOW:g} stake={STAKE:g}")
RE_CARD_LINE = re.compile(r"^(\d+)\.\s+\S.*$", re.M)        # 同 odds_quality.field_numbers／starter_count
RE_RESULT_SCRATCH = re.compile(r"^.*?#(\d+)\b[^\n]*(?:scratched|退出)[^\n]*$", re.M | re.I)  # 同 au_exotic_settlement


def _shared_path() -> None:
    shared = str(Path(__file__).resolve().parents[2] / "shared_racing" / "scripts")
    if shared not in sys.path:
        sys.path.insert(0, shared)


def _seal_api():
    scripts = str(Path(__file__).resolve().parents[1] / "au_wong_choi_auto" / "scripts")
    if scripts not in sys.path:
        sys.path.append(scripts)          # 放最尾：唔好遮住 au_daily_auto 自己同名嘅模組
    import au_prerace_evidence  # noqa: PLC0415
    return au_prerace_evidence


def _racecard(folder: Path, race_no: int) -> tuple[list[int] | None, set[int]]:
    """Racecard → (出賽馬號, 標咗 status:Scratched 嘅馬號)；冇 Racecard → (None, 空)。"""
    files = sorted(folder.glob(f"* Race {race_no} Racecard.md"))
    if not files:
        return None, set()
    starters, scratched = [], set()
    for m in RE_CARD_LINE.finditer(files[0].read_text(encoding="utf-8", errors="replace")):
        if "status:scratched" in m.group(0).lower():
            scratched.add(int(m.group(1)))
        else:
            starters.append(int(m.group(1)))
    return sorted(starters) or None, scratched


def _timetable(folder: Path, *, strict: bool = False) -> dict:
    """`strict`（封存用）：讀唔到／格式唔啱就拋錯 —— 開跑時間未核實唔准當冇事照封（I398）。"""
    try:
        data = json.loads((folder / "Race_Start_Times.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        if strict:
            raise ValueError(f"時間表讀唔到，開跑時間未核實（{type(exc).__name__}: {exc}）") from exc
        return {}
    if strict and not isinstance(data, dict):
        raise ValueError("時間表格式唔啱，開跑時間未核實")
    return data if isinstance(data, dict) else {}


def _now():
    """而家（悉尼，有時區）。第一次封存用嚟判斷開咗跑未；測試會換走。"""
    from datetime import datetime  # noqa: PLC0415
    from zoneinfo import ZoneInfo  # noqa: PLC0415
    return datetime.now(ZoneInfo("Australia/Sydney"))


def meeting_slip(folder: Path, which: str = "first", *, strict: bool = False) -> dict:
    """一個場次嘅注單。出單文字同封存都由呢一份砌，唔准各自再揀一次。"""
    import au_reflect_notify as _R  # noqa: PLC0415
    rows, whens, tags = meeting_bets(folder, which, strict=True) if strict else meeting_bets(folder, which)
    starts = _timetable(folder, strict=strict).get("races") or {}
    races = []
    for r in rows:
        field, _gone = _racecard(folder, r["race"])
        if strict and r["bets"] and not field:
            raise ValueError(f"R{r['race']} 有注但冇出馬名單")
        start = starts.get(str(r["race"])) if isinstance(starts, dict) else None
        races.append({
            "race": r["race"],
            "picks": [list(p) for p in r["picks"]],
            "bets": [list(p) for p in r["bets"]],
            "watch": [list(p) for p in r["watch"]],
            "captured": r.get("captured") or "",
            "prices": {str(n): p for n, p in (r.get("prices") or {}).items()},   # 成場價表（扣減用）
            "field": field,
            "places": _R.places_paid(len(field) if field else _R.field_size(folder, r["race"])),
            "start": start if isinstance(start, (int, float, str)) and not isinstance(start, bool) else None,
        })
    return {"schema": SLIP_SCHEMA, "strategy": STRATEGY_VERSION, "day": folder.name[:10],
            "meeting": folder.name, "venue": _venue(folder.name), "which": which,
            "whens": whens, "tags": tags, "races": races}


def _official_slip(folder: Path, which: str, problems: list[str]) -> dict | None:
    """正式出單：已封存 → 用封存；未封存 → 砌一份、封存、用同一份出文字。
    封存失敗或讀唔到 → 呢場唔出單，錯誤寫入 problems。"""
    api = _seal_api()
    path = folder / SLIP_NAME
    if not path.exists():
        if (folder / SLIP_ATTEMPT).exists():
            problems.append(f"{folder.name}：封存檔遺失或上次封存失敗，唔准重新揀注")
            return None
        try:
            slip = meeting_slip(folder, which, strict=True)
        except Exception as exc:  # noqa: BLE001 —— 單一馬場壞資料唔阻其他馬場出單
            problems.append(f"{folder.name}：砌單失敗（{type(exc).__name__}: {exc}），呢場唔出單")
            return None
        if not any(r["prices"] for r in slip["races"]):
            return None
        from datetime import datetime
        from zoneinfo import ZoneInfo
        # I398：第一次封存一定要證明「封存嗰刻未開跑、價表喺開跑前攞」。開跑時間冇、讀唔到、
        # 時區不明一律當未核實，唔准封做賽前注單（2026-12-06 模擬 21 注有 14 注封存時已過開跑）。
        now = _now()
        for race in slip["races"]:
            if not (race["bets"] or race["watch"]):
                continue
            try:
                start = race["start"]
                if isinstance(start, (int, float)):
                    start = datetime.fromtimestamp(start, ZoneInfo("Australia/Sydney"))
                elif isinstance(start, str):
                    start = datetime.fromisoformat(start.replace("Z", "+00:00"))
                    if start.utcoffset() is None:
                        raise ValueError("開跑時間冇時區")
                else:
                    raise ValueError("開跑時間讀唔到")
                # 快照 key 一律係本機（悉尼）時間，冇時區照舊當悉尼
                captured = datetime.fromisoformat(race["captured"].split("|")[0])
                if captured.tzinfo is None:
                    captured = captured.replace(tzinfo=ZoneInfo("Australia/Sydney"))
                if captured >= start:
                    raise ValueError("價表喺開跑時或之後取得")
                if now >= start:
                    raise ValueError("封存時已經開跑")
            except (ValueError, TypeError, OverflowError, OSError) as exc:
                problems.append(f"{folder.name}：R{race['race']} 未能核實係賽前（{exc}），呢場唔出注")
                race["bets"] = []
                race["watch"] = []
                race["picks"] = []
        if not any(r["bets"] or r["watch"] or r["picks"] for r in slip["races"]):
            return None
        try:
            (folder / SLIP_ATTEMPT).touch(exist_ok=False)
            api.seal(path, slip)
            _seal_prices(folder, slip)        # 純診斷：失敗只寫 log，唔入 problems（唔可以擋 betting-seal／混合排名補算）
            return slip
        except api.AlreadySealed:
            pass                              # 同一刻另一個程序封咗：用佢嗰份
        except Exception as exc:  # noqa: BLE001
            problems.append(f"{folder.name}：封存失敗（{type(exc).__name__}: {exc}），呢場唔出單")
            return None
    try:
        return api.load(path)
    except Exception as exc:  # noqa: BLE001
        problems.append(f"{folder.name}：封存檔讀唔到（{type(exc).__name__}: {exc}），呢場唔出單、結算會掛住")
        return None


def _sydney_iso(value) -> str:
    """封存單入面嘅時間（快照 key 冇時區 = 悉尼；開跑時間可能係 epoch）→ 有時區 ISO。"""
    from datetime import datetime  # noqa: PLC0415
    from zoneinfo import ZoneInfo  # noqa: PLC0415
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return datetime.fromtimestamp(value, ZoneInfo("Australia/Sydney")).isoformat()
    parsed = datetime.fromisoformat(str(value).split("|")[0].replace("Z", "+00:00"))
    return (parsed if parsed.tzinfo else parsed.replace(tzinfo=ZoneInfo("Australia/Sydney"))).isoformat()


def _seal_prices(folder: Path, slip: dict) -> None:
    """I429：第一次正式封單嗰刻，將每注實際位賠抄入四旺財共用嘅落注價封存。只抄唔揀。
    失敗只寫 stderr log：唔可以入正式封單 `problems`，否則 `betting-seal: failed` 會擋混合排名補算。"""
    try:
        skills = str(Path(__file__).resolve().parents[2])
        if skills not in sys.path:
            sys.path.append(skills)
        from shared_wong_choi import bet_price_seal  # noqa: PLC0415
        bets = []
        for race in slip["races"]:
            candidates = [{"number": n, "name": name, "place_odds": odds, "role": role}
                          for role, rows in (("top2", race["picks"]), ("watch", race["watch"]))
                          for n, name, odds in rows]
            for num, name, odds in race["bets"]:
                bets.append({
                    "bet_id": f"{slip['meeting']}|R{race['race']}|#{num}", "price": odds,
                    "source": "sportsbet_place", "quoted_at": _sydney_iso(race["captured"]),
                    "start": None if race["start"] is None else _sydney_iso(race["start"]),
                    "selection": f"#{num} {name}", "side": "place",
                    "ref": {"meeting": slip["meeting"], "race": race["race"], "number": num,
                            "folder": str(folder), "snapshot": race["captured"]},
                    "model_version": slip["strategy"], "prob": None,
                    "second_quote": {"missing": "AU 出單只有 Sportsbet 位賠快照，冇同線第二莊報價"},
                    "candidates": candidates})
        if bets:
            bet_price_seal.seal("au", slip["day"], bets)
    except Exception as exc:  # noqa: BLE001 —— 診斷用，唔准阻出單
        try:
            print(f"[bet-price-seal] {folder.name}：落注價封存失敗（{type(exc).__name__}: {exc}），"
                  "注單照出、只影響收市價診斷", file=sys.stderr, flush=True)
        except OSError:
            pass


def bet_list(day: str, which: str = "first", *, exclude_meetings: set[str] | None = None,
             seal: bool = False, problems: list[str] | None = None,
             reuse_only: bool = False, included_meetings: list[str] | None = None) -> str | None:
    """落注單。`which='last'` = 早更更新版。

    `seal=True` 只准排程早更正式出單用（預覽、CLI、晚更觀察名單一律唔封）。
    封存出錯寫入 `problems`（由 caller 出聲），該場唔出單。"""
    if seal and day < SEALED_SINCE:
        seal = False
    if seal and which != "last":
        raise ValueError("只有早更正式單（which='last'）先封存")
    problems = [] if problems is None else problems
    excluded = {str(x).strip() for x in (exclude_meetings or ()) if x}
    excluded_venues = {
        re.sub(r"[^a-z0-9]", "", _venue(name).lower())
        for name in excluded
        if name.startswith(day)
    }
    blocks, n_bets, n_watch, when_all, tag_all = [], 0, 0, set(), set()
    for folder in _folders(day, problems):
        try:
            sealed = seal and (folder / SLIP_NAME).exists()
            if _is_incomplete_meeting(folder) and not sealed:
                continue
            venue_key = re.sub(r"[^a-z0-9]", "", _venue(folder.name).lower())
            if folder.name in excluded or venue_key in excluded_venues:
                continue
            if seal:
                if reuse_only and not sealed:
                    continue
                slip = _official_slip(folder, which, problems)
                if slip is None:
                    continue
                rows, whens, tags = slip["races"], slip["whens"], slip["tags"]
            else:
                rows, whens, tags = meeting_bets(folder, which)
        except OSError as exc:
            problems.append(f"{folder.name}：讀檔失敗（{exc}），呢場唔出單")
            continue
        when_all.update(whens)
        tag_all.update(tags)
        lines = []
        for r in rows:
            if not (r["bets"] or r["watch"]):
                continue
            for num, name, odds in r["bets"]:
                rank = "①" if (r["picks"] and r["picks"][0][0] == num) else "②"
                lines.append(f"R{r['race']} {rank}#{num} {name} @{odds:g}")
                n_bets += 1
            for num, name, odds in r["watch"]:
                rank = "①" if (r["picks"] and r["picks"][0][0] == num) else "②"
                n_watch += 1
                lines.append(f"R{r['race']} 👀{rank}#{num} {name} @{odds:g}"
                             f"（差 {MIN_ODDS - odds:.2f}）")
        # ⚠️ 有「留意」嘅賽事唔可以又出現喺「唔落」—— 同一場喺兩行出現會令人以為
        # 系統自己都唔清楚。
        skipped = [r["race"] for r in rows
                   if r["picks"] and not r["bets"] and not r["watch"]]
        head = f"━━ {_venue(folder.name)} ━━"
        body = lines or ["（今場冇符合條件）"]
        if skipped:
            body = body + [f"唔落：R{' R'.join(map(str, skipped))}（賠率太短）"]
        blocks.append("\n".join([head] + body))
        if included_meetings is not None:
            included_meetings.append(folder.name)
    if not n_bets and not n_watch and not blocks:
        return None
    # ⚠️ 晚更嗰張係**觀察名單**，唔係落注單。Kelvin 2026-08-12 決定當朝落 ——
    # 前一晚落注等於喺唔知最終出賽名單之下鎖死價格，而退出馬會改變成場賽事嘅
    # 形勢。所以晚更嗰張要明確講「唔好落」，唔可以睇落似一張可以照抄嘅單。
    # Kelvin 2026-11-24：轉做紙上盤（EXP-20261124-23）—— 08-12→11-23 2,379 注 ROI −22.3%，每個賠率段、
    # 每個月、metro／非 metro 實際入位率都低過價錢隱含 7–10pp。照揀照結算照上 ROI 板，但唔再叫人落真錢。
    tag = f"位注・{AU_PAPER_LABEL}（當朝定價）" if which == "last" else "觀察名單"
    # 張單自己要講得出啲價幾時捕捉 —— 「當朝定價」呢個標題喺早更冇跑到嗰陣係
    # 錯嘅，而張單上面本身睇唔出分別。
    stale = sorted(x for x in tag_all if x not in MORNING_TAGS)
    if which == "last" and stale:
        tag = f"位注・{AU_PAPER_LABEL}（⚠️ 用緊前一晚嘅價）"
    head = "\n".join([
        f"📝 {tag} {day}",
        f"{n_bets} 注 · 平注 · 只落{'贏' if MODE == 'win' else '位'}"
        + (f" · 👀 {n_watch} 隻差少少" if n_watch else ""),
        f"規則：頭兩選、{'贏' if MODE == 'win' else '位'}賠 ≥{MIN_ODDS:g}；"
        f"兩隻都合格但都低過 {SPREAD_ODDS:g} 就只落首選",
        ("⚠️ 呢張只係觀察 —— 唔好落，等當朝定價"
         if which == "first" else
         "⚠️ 紙上盤：實測 ROI 一直為負（揀中率低過價錢隱含），唔建議落真錢；成績睇 ROI 板"),
        f"👀 ＝ 位賠 {WATCH_LOW:g}–{MIN_ODDS:g}，浮上 {MIN_ODDS:g} 就變一注",
    ] + ([f"賠率取自 {sorted(when_all)[0]}"] if when_all else [])
      + ([f"⚠️ 早更未跑到（快照：{'、'.join(stale)}）—— 呢啲係前一晚嘅價，"
          "退出名單未更新；實測嗰啲日子 5.5% 注落咗喺冇出賽嘅馬"]
         if which == "last" and stale else []))
    return head + "\n\n" + "\n\n".join(blocks)


# 退出馬扣減（EXP-20261104-10 揸到）：落注之後先退出嘅馬，Sportsbet 定額注中咗要按佢扣減派彩。
# 真實扣減表冇喺 repo，用近似 = 退出馬隱含機率（位注：1/位賠 ÷ 派位數），上限 75%，
# 報告標明係估算。唔扣嘅話，有遲退出嘅場次 ROI 會報好過實際（研究入面令早價 value 注假 +18%）。
DEDUCTION_CAP = 0.75


def scratch_deduction(prices: dict, finished: dict, places: int) -> float:
    """落注嗰刻價表入面、但賽果冇嘅馬 = 遲退出 → 位注派彩扣減比例（0–DEDUCTION_CAP）。"""
    idx = 0 if MODE == "win" else 1
    total = 0.0
    for num, p in prices.items():
        if num in finished:
            continue
        try:
            odds = float(p[idx])
        except (TypeError, ValueError, IndexError):
            continue
        if odds > 1.0:
            total += 1.0 / odds
    return min(DEDUCTION_CAP, total / max(1, places))


def settle_data(day: str, *, folders=None) -> dict | None:
    # ⚠️ 用 `last`（當朝）嘅價結算 —— 因為落注時機係當朝。用晚更價結算會報一個
    # 你實際上冇落到嘅價。

    """結算數字（全日同逐個馬場）。⚠️ 用賽果檔嘅 SP，所以係精確嘅。冇注 = None。

    AU-2：當日有任何封存注單 → 只照封存結算（`_settle_sealed`）；冇封存嘅日子行下面舊路，一個數都唔變。"""
    folders = _folders(day) if folders is None else folders
    if day >= SEALED_SINCE or any((f / SLIP_NAME).exists() for f in folders):
        data = _settle_sealed(folders)
        if data is None and day >= SEALED_SINCE and folders and not any((f / SLIP_NAME).exists() for f in folders):
            return {"rows": [], "stake": 0.0, "ret": 0.0, "refunds": [], "unsettled": [],
                    "deducted": [], "stale_tags": set(), "hits": 0, "sealed": True,
                    "pending": [(day, None, "全日", "冇封存，未能確認出單狀態")]}
        return data
    rows, tot_stake, tot_ret = [], 0.0, 0.0
    refunds, unsettled, stale_tags, deducted = [], [], set(), []
    for folder in folders:
        res = folder / "Race_Results_Reflector.md"
        if not res.exists():
            continue
        body = res.read_text(errors="replace")
        parts = re.split(r"^## Race (\d+)\s*$", body, flags=re.M)
        sp, finish = {}, {}
        for i in range(1, len(parts), 2):
            rno = int(parts[i])
            sp[rno] = {int(n): float(p) for _pos, n, p in RE_SP.findall(parts[i + 1])}
            finish[rno] = {int(n): int(pos) for pos, n in RE_FINISH.findall(parts[i + 1])}
        m_stake = m_ret = 0.0
        hits, bets = [], []
        import au_reflect_notify as _R
        race_rows, _whens, tags = meeting_bets(folder, "last")
        stale_tags |= {x for x in tags if x not in MORNING_TAGS}
        for r in race_rows:
            pays = _R.places_paid(_R.field_size(folder, r["race"]))
            placings = finish.get(r["race"]) or {}
            ded = scratch_deduction(odds_at(folder, r["race"], "last")[1], placings, pays) \
                if placings and MODE != "win" else 0.0
            for num, name, odds in r["bets"]:
                # ⚠️ 賽果檔冇呢隻馬 ≠ 佢跑輸咗。兩個成因要分開，因為一個要退錢，
                # 另一個係我哋唔知結果：
                #   * 場次有賽果、但個號碼唔喺入面 = **遲退出**（早更之後先退）。
                #     Sportsbet 固定賠率遇退出係**退注**，唔可以當輸一個單位。
                #   * 場次根本冇賽果 = 抽取未到／斷咗，呢注仲未結得。
                # 2026-08-13→09-04 實測：452 注入面 11 注係退出馬，全部當咗輸，
                # 令個 ROI 報衰咗 2.0pp（−19.5% 其實係 −17.5%）。
                if not placings:
                    unsettled.append((r["race"], name))
                    continue
                fin = placings.get(num)
                if fin is None:
                    refunds.append((r["race"], name))
                    continue
                m_stake += STAKE
                bets.append((r["race"], name, odds))
                hit = (fin == 1) if MODE == "win" else 1 <= fin <= pays   # 名次 0 唔當上名
                if hit:
                    # ⚠️ 派彩用**落注嗰刻捕捉嘅位賠**（固定賠率），唔係 SP。
                    got = sp.get(r["race"], {}).get(num, odds) if MODE == "win" \
                        else 1.0 + (odds - 1.0) * (1.0 - ded)
                    if ded:
                        deducted.append((r["race"], name, ded))
                    m_ret += STAKE * got
                    hits.append((r["race"], name, got, fin))
        if not m_stake:
            continue
        tot_stake += m_stake
        tot_ret += m_ret
        rows.append({"venue": _venue(folder.name), "stake": m_stake,
                     "ret": m_ret, "hits": hits, "bets": bets})
    if not tot_stake:
        return None
    return {"rows": rows, "stake": tot_stake, "ret": tot_ret, "refunds": refunds,
            "unsettled": unsettled, "deducted": deducted, "stale_tags": stale_tags,
            "hits": sum(len(r["hits"]) for r in rows)}


def verified_result_races(folder: Path, text: str) -> dict:
    """共同核實賽果，歸檔同封存結算共用。"""
    from odds_quality import starter_count

    parts = re.split(r"^## Race (\d+)\s*$", text, flags=re.M)
    found, incomplete = set(), set()
    for i in range(1, len(parts), 2):
        race = int(parts[i])
        rows = RE_FINISH.findall(parts[i + 1])
        positions = sorted(int(pos) for pos, _ in rows)
        # 一個標題甚至只得第五名都唔等於已齊。容許平頭，例如 1,1,3。
        need = min(3, starter_count(folder, race) or 3)
        if (race in found or len({int(n) for _, n in rows}) != len(rows)
                or len(positions) < need
                or any(pos != rank and (rank == 1 or pos != positions[rank - 2])
                       for rank, pos in enumerate(positions[:need], 1))):
            incomplete.add(race)
        else:
            found.add(race)
    return {"ok": True, "races_with_results": sorted(found - incomplete),
            "incomplete_races": sorted(incomplete)}


def _meeting_state(folder: Path) -> str | None:
    """現有取消證據（`AU_Settlement_Status.json`，覆盤歸檔寫）：void／unverified；冇 = None；壞咗當 unverified。"""
    from au_research_evidence import SETTLEMENT_STATUS_NAME, SETTLEMENT_STATUS_SCHEMA  # noqa: PLC0415
    marker = folder / SETTLEMENT_STATUS_NAME
    try:
        doc = json.loads(marker.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    try:
        ok = doc.get("schema_version") == SETTLEMENT_STATUS_SCHEMA and doc.get("event_id") == folder.name
        return doc["settlement_state"] if ok and doc.get("settlement_state") in ("void", "unverified") else "unverified"
    except (ValueError, AttributeError, KeyError):
        return "unverified"


def _odds_scratched(folder: Path) -> dict[int, set[int]]:
    """`Odds.json` 每場最後一張有名單嘅快照標咗 scratched 嘅馬號（同 au_refund_pick._latest_scratched 同一個來源）。"""
    try:
        snaps = json.loads((folder / "Odds.json").read_text(encoding="utf-8")).get("snapshots") or []
    except FileNotFoundError:
        return {}
    out = {}
    for snap in snaps:
        for race, field in ((snap or {}).get("field") or {}).items():
            if isinstance(field, dict) and isinstance(field.get("scratched"), list) and str(race).isdigit():
                out[int(race)] = {int(n) for n in field["scratched"] if str(n).isdigit()}
    return out


def _settle_sealed(folders: list[Path]) -> dict | None:
    """只照封存注單逐注結算（AU-2／I379）。

    賽果搵唔到注嗰匹馬 ≠ 退注：要有正面退出證據（Racecard／Odds 標 Scratched、賽果明列退出）先退注同計扣減；
    冇證據、平頭 → 嗰注未結算（pending，記原因，下次再試）。其他馬漏咗唔阻結算（真賽果約 14% 場次有其他馬
    唔見），只有令派位數唔肯定、而呢注名次又啱啱喺界線先掛起。
    整場取消用現有證據：場次 void 標記（au_research_evidence）、逐場 `au_timetable_evidence.confirmed_abandoned`。"""
    import au_reflect_notify as _R  # noqa: PLC0415
    from datetime import datetime  # noqa: PLC0415
    _shared_path()
    from au_timetable_evidence import SYD, confirmed_abandoned  # noqa: PLC0415
    api = _seal_api()
    rows, refunds, deducted, pending, read_errors = [], [], [], [], []
    tot_stake = tot_ret = 0.0
    stale_tags = set()
    settled_bets = []
    for folder in folders:
        name = folder.name
        if not (folder / SLIP_NAME).exists():
            # 試過封存但檔案缺失，唔可以估係失敗定遺失。
            if (folder / SLIP_ATTEMPT).exists():
                pending.append((name, None, "全場", "封存失敗或封存檔遺失"))
                read_errors.append(pending[-1])
            continue
        try:
            slip = api.load(folder / SLIP_NAME)
        except Exception as exc:  # noqa: BLE001 —— 讀唔到封存一定要出聲
            pending.append((name, None, "全場", f"封存檔讀唔到：{type(exc).__name__}: {exc}"))
            read_errors.append(pending[-1])
            continue
        stale_tags |= {x for x in slip.get("tags", []) if x not in MORNING_TAGS}
        try:
            state = _meeting_state(folder)
            abandoned = confirmed_abandoned(folder, datetime.now(SYD), strict=True)
        except (OSError, ValueError) as exc:
            read_errors.append((name, None, "全場", f"取消證據讀唔到：{exc}"))
            continue
        res = folder / "Race_Results_Reflector.md"
        try:
            if not res.exists() and state != "void" and any(
                r["bets"] and int(r["race"]) not in abandoned for r in slip["races"]
            ):
                read_errors.append((name, None, "全場", "賽果檔缺失"))
            text = res.read_text(errors="replace") if res.exists() else ""
            parts = re.split(r"^## Race (\d+)\s*$", text, flags=re.M)
        except OSError as exc:
            pending.append((name, None, "全場", f"賽果或出馬表讀唔到：{exc}"))
            read_errors.append(pending[-1])
            continue
        if res.exists() and (len(parts) < 3 or not text.endswith("\n")):
            read_errors.append((name, None, "全場", "賽果檔空白、格式無效或末行未完成"))
            continue
        verified = set(verified_result_races(folder, text)["races_with_results"])
        from au_research_evidence import SETTLEMENT_STATUS_NAME
        marker = folder / SETTLEMENT_STATUS_NAME
        if marker.exists() and state == "unverified":
            try:
                status = json.loads(marker.read_text(encoding="utf-8"))
                listed = status.get("races_with_results")
                verified &= {int(n) for n in listed} if isinstance(listed, list) else set()
            except (OSError, ValueError, TypeError, AttributeError):
                verified.clear()
        sections = {int(parts[i]): parts[i + 1] for i in range(1, len(parts), 2)}
        try:
            odds_gone = _odds_scratched(folder)
            odds_error = None
            if any(r["bets"] for r in slip["races"]) and not (folder / "Odds.json").exists():
                odds_error = "退出賠率證據缺失"
                read_errors.append((name, None, "全場", odds_error))
        except (OSError, ValueError, AttributeError) as exc:
            odds_gone = {}
            odds_error = f"退出賠率證據讀唔到：{exc}"
            read_errors.append((name, None, "全場", odds_error))
        m_stake = m_ret = 0.0
        hits, bets = [], []
        for race in slip["races"]:
            rno = int(race["race"])
            if not race["bets"]:
                continue
            if state == "void" or rno in abandoned:                 # 整場／成個場次取消
                refunds.extend((rno, nm) for _n, nm, _o in race["bets"])
                continue
            if odds_error:
                pending.extend((name, rno, nm, odds_error) for _n, nm, _o in race["bets"])
                continue
            body = sections.get(rno)
            if body is not None and rno not in verified:
                reason = "賽果場號未經歸檔核實"
                pending.extend((name, rno, nm, reason) for _n, nm, _o in race["bets"])
                continue
            field = set(race.get("field") or ())
            # unverified 標記只講「有場冇賽果」：有賽果嗰幾場照結
            why = (("賽果逾期未核實" if state == "unverified" else "未有賽果") if body is None
                   else "封存冇出馬名單" if not field else None)
            if why is None:
                found = RE_FINISH.findall(body)
                finish = {int(n): int(pos) for pos, n in found}
                nonfinish = {int(n) for n in re.findall(
                    r"^(?:-\d+(?:st|nd|rd|th)|0(?:st|nd|rd|th)?|FF|PU|LR):\s*#(\d+)\b",
                    body, re.M | re.I)}
                try:
                    card, card_gone = _racecard(folder, rno)
                    if card is None:
                        raise OSError("出馬表缺失或冇名單")
                except OSError as exc:
                    pending.extend((name, rno, nm, f"出馬表讀唔到：{exc}") for _n, nm, _o in race["bets"])
                    read_errors.append((name, rno, "全場", f"出馬表讀唔到：{exc}"))
                    continue
                proven = (card_gone | odds_gone.get(rno, set())
                          | {int(n) for n in RE_RESULT_SCRATCH.findall(body)})
                conflict = (proven & (set(finish) | nonfinish)) | (set(finish) & nonfinish)
                gone = (proven - conflict) & field                       # 封存時仲喺出馬名單、之後證實退出
                # 賽果可能漏馬：派位數有上下限，名次喺中間先算未定
                low, places = sorted((_R.places_paid(len(set(finish) | nonfinish)), _R.places_paid(len(field) - len(gone))))
                if re.search(r"^\d+(?:st|nd|rd|th)=", body, re.M):
                    why = "有平頭馬，派彩規則未定"
                elif len(found) != len(finish):
                    why = "賽果同一匹馬出現兩次"
                # 派位數照檔頭現有規則按實際出賽匹數（扣已證實退出）計，同舊路 field_size 一樣
            if why:
                pending.extend((name, rno, nm, why) for _n, nm, _o in race["bets"])
                continue
            # 扣減：只計封存價表入面、封存時喺出馬名單、之後證實退出嘅馬（出單前已退出嘅唔會喺 field）
            ded = scratch_deduction({int(n): p for n, p in race["prices"].items() if int(n) in gone},
                                    {}, places) if gone and MODE != "win" else 0.0
            tied = {int(pos) for pos, _ in found if sum(p == pos for p, _ in found) > 1}
            for num, nm, odds in race["bets"]:
                if num in conflict:
                    pending.append((name, rno, nm, "正式名次同退出證據矛盾"))
                    continue
                if num in proven:                                 # 有正面退出證據先退注
                    refunds.append((rno, nm))
                    continue
                if num in nonfinish:
                    settled_bets.append(json.dumps([name, rno, num], ensure_ascii=False))
                    m_stake += STAKE
                    bets.append((rno, nm, odds))
                    continue
                fin = finish.get(num)
                if fin in tied and any(fin <= boundary < fin + sum(int(p) == fin for p, _ in found) - 1
                                       for boundary in (low, places)):
                    pending.append((name, rno, nm, "平頭影響派彩"))
                    continue
                if fin is None or (MODE != "win" and low < fin <= places):
                    pending.append((name, rno, nm, "唔喺賽果又冇退出證據（漏馬唔當退出）" if fin is None
                                    else f"跑第 {fin}，賽果漏馬令派位數未定（{low} 定 {places}）"))
                    continue
                settled_bets.append(json.dumps([name, rno, num], ensure_ascii=False))
                m_stake += STAKE
                bets.append((rno, nm, odds))
                if (fin == 1) if MODE == "win" else 1 <= fin <= places:
                    got = 1.0 + (odds - 1.0) * (1.0 - ded)        # 封存落注價（定額）
                    if ded:
                        deducted.append((rno, nm, ded))
                    m_ret += STAKE * got
                    hits.append((rno, nm, got, fin))
        if m_stake:
            tot_stake += m_stake
            tot_ret += m_ret
            rows.append({"venue": _venue(name), "stake": m_stake, "ret": m_ret, "hits": hits, "bets": bets})
    # 讀取故障一律當未結算：CLI、ROI 板都睇 pending；read_errors 另外留畀舊帳守衛
    pending += [e for e in read_errors if e not in pending]
    if not tot_stake and not pending:
        return None
    return {"rows": rows, "stake": tot_stake, "ret": tot_ret, "refunds": refunds,
            "unsettled": [(r, nm) for _m, r, nm, _w in pending], "deducted": deducted,
            "stale_tags": stale_tags, "hits": sum(len(r["hits"]) for r in rows),
            "pending": pending, "read_errors": read_errors, "sealed": True,
            "settled_bets": sorted(settled_bets)}


# 統一 ROI 板（wongchoi_roi）：AU 落注策略由 2026-08-12 開始（Kelvin 定規則嗰日）。
ROI_SINCE = "2026-08-12"
ROI_REFRESH_DAYS = 7  # 最近幾日每次都重算 —— 遲到嘅賽果會改到嗰日嘅數


def roi_row(day: str) -> dict:
    """一日嘅統一 ROI 格：注數、中、本金、盈虧（單位）。冇注 = 全 0。"""
    return _roi_of(settle_data(day))


def _roi_of(data: dict | None) -> dict:
    if not data:
        return {"bets": 0, "hits": 0, "stake": 0.0, "pnl": 0.0}
    return {"bets": int(round(data["stake"] / STAKE)), "hits": data["hits"],
            "stake": data["stake"], "pnl": data["ret"] - data["stake"]}


def record_roi(day: str, path=None) -> dict:
    """將 `day` 寫入統一 ROI ledger，順手補返 ledger 未有嘅舊日子。

    第一次跑會由 ROI_SINCE 補到 `day`（每日讀一次賽果檔，大約一分鐘內）；
    之後只重算最近 ROI_REFRESH_DAYS 日同未見過嘅日子。
    """
    shared = Path(__file__).resolve().parents[2] / "shared_racing" / "scripts"
    if str(shared) not in sys.path:
        sys.path.insert(0, str(shared))
    import wongchoi_roi  # noqa: PLC0415
    from datetime import date as _date, timedelta as _td  # noqa: PLC0415

    end = _date.fromisoformat(day)
    board = wongchoi_roi.load_board(path)
    old_days = board.get("domains", {}).get("au", {}).get("days", {})
    known = set(old_days)
    fresh = {(end - _td(days=i)).isoformat() for i in range(ROI_REFRESH_DAYS)}
    todo, pending, cur = {}, {}, _date.fromisoformat(ROI_SINCE)
    while cur <= end:
        key = cur.isoformat()
        try:
            # 逐日探測，舊日個別封存檔出錯唔影響其他日。
            folders = _folders(key)
            sealed = any((f / SLIP_NAME).exists() or (f / SLIP_ATTEMPT).exists()
                         for f in folders) if key in known and key not in fresh else False
            if key not in known or key in fresh or sealed:
                data = settle_data(key, folders=folders)
                if data and data.get("pending"):
                    pending[key] = data["pending"]
                errors = data.get("read_errors", []) if data else []
                old = old_days.get(key)
                ids = data.get("settled_bets") if data and data.get("sealed") else None
                previous = old.get("settled_bets") if old else None
                missing = (old is not None and key in pending and
                           (previous is None or ids is None or not set(previous) <= set(ids)))
                if missing and not errors:
                    pending[key].append((key, None, "全日", "無法確認舊有已結算注完整，保留舊帳"))
                if not (old is not None and (errors or missing)) and (key not in pending or data["stake"]):
                    todo[key] = _roi_of(data)
                    if ids is not None:
                        todo[key]["settled_bets"] = ids
        except (OSError, ValueError) as exc:
            pending[key] = [(key, None, "全日", f"結算資料讀唔到：{exc}")]
        cur += _td(days=1)
    # 目標日未結算：板上「最近結算日」唔准指住佢（會顯示成 0 注），指返最近一個已結算日
    upto = day if day not in pending or day in todo else max(
        (k for k in set(todo) | known if k <= day), default=day)
    entry = wongchoi_roi.record_days("au", todo, day=upto, since=ROI_SINCE,
                                     path=path, merge=True)
    return {**entry, "pending": pending, "target_written": day in todo}


def settle(day: str) -> str | None:
    """結算訊息（逐個馬場明細）。Telegram 而家發統一 ROI 板，呢個留畀 CLI／覆核用。"""
    data = settle_data(day)
    if not data:
        return None
    rows, tot_stake, tot_ret = data["rows"], data["stake"], data["ret"]
    refunds, unsettled = data["refunds"], data["unsettled"]
    deducted, stale_tags = data["deducted"], data["stale_tags"]

    def roi(r, s):
        return 100 * (r - s) / s if s else 0.0

    out = [f"📊 落注結算 {day}",
           f"{int(tot_stake)} 注 · 中 {sum(len(r['hits']) for r in rows)} · "
           f"回收 {tot_ret:.2f} 單位",
           (f"{'已結算部分' if data.get('pending') else '全日'} ROI {roi(tot_ret, tot_stake):+.1f}%"
            if tot_stake or not data.get("pending") else "未有已結算注，唔計 ROI")]
    if refunds:
        out.append(f"↩️ {len(refunds)} 注退回（賽前退出，唔計入 ROI）："
                   + "、".join(f"R{a} {b}" for a, b in refunds[:4])
                   + ("…" if len(refunds) > 4 else ""))
    if data.get("pending"):
        out.append(f"⏳ {len(data['pending'])} 項結算問題（未完成部分未入 ROI）："
                   + "；".join(f"{m[11:]} {f'R{r} ' if r else ''}{h}：{w}" for m, r, h, w in data["pending"][:4])
                   + ("…" if len(data["pending"]) > 4 else ""))
    elif unsettled:
        out.append(f"⏳ {len(unsettled)} 注仲未有賽果，未計入")
    if deducted:
        out.append(f"✂️ {len(deducted)} 注中咗但有遲退出馬，派彩已扣減（估算）："
                   + "、".join(f"R{a} {b} −{100 * c:.0f}%" for a, b, c in deducted[:4])
                   + ("…" if len(deducted) > 4 else ""))
    if stale_tags:
        out.append(f"⚠️ 部分場次用緊非早更快照（{'、'.join(sorted(stale_tags))}）"
                   " —— 即係話呢批注嘅價其實係前一晚嘅")
    out.append("")
    for r in sorted(rows, key=lambda x: -roi(x["ret"], x["stake"])):
        out.append(f"━━ {r['venue']} ━━")
        out.append(f"{int(r['stake'])} 注 · 中 {len(r['hits'])} · "
                   f"ROI {roi(r['ret'], r['stake']):+.1f}%")
        for rno, name, got, fin in r["hits"]:
            place = {1: "冠", 2: "亞", 3: "季"}.get(fin, str(fin))
            out.append(f"  ✅ R{rno} {name} {place} @{got:g}")
        won = {(h[0], h[1]) for h in r["hits"]}
        miss = [b for b in r["bets"] if (b[0], b[1]) not in won]
        if miss:
            out.append("  ❌ " + "、".join(f"R{a} {b}" for a, b, _c in miss[:6])
                       + ("…" if len(miss) > 6 else ""))
        out.append("")
    return "\n".join(out).rstrip()


def main() -> int:
    mode = sys.argv[1] if len(sys.argv) > 1 else "list"
    day = sys.argv[2] if len(sys.argv) > 2 else None
    sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
    if not day:
        print("要 <mode> <YYYY-MM-DD>")
        return 2
    text = ({"list": lambda d: bet_list(d, "first"),
             "update": lambda d: bet_list(d, "last"),
             "settle": settle}[mode])(day)
    print(text or "（冇嘢好報）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
