#!/usr/bin/env python3
"""Racing Australia FreeFields —— 官方賽事資料，補 Sportsbet 攞唔到嘅欄位。

**點解要呢個來源。** Sportsbet 冇官方讓磅分：1,321 匹實測 overview 個 `rating`
欄 **0% 有值**，render 後 DOM、`?view=Head`、`?view=Predictor` 都冇。於是
`rating_score` 100% 走 fallback（級數分＋場內負磅代理各半），而
`class_weight` 維度佔 7.17% 權重。Racing Australia 嘅 Acceptances 頁有
**`Hcp Rating`** 欄，實測 2026-08-05 Canterbury 87 匹有 **86.2%**。

⚠️ 86.2% 唔係抽取失敗，係**原則上限** —— 處女／未評分馬根本冇官方讓磅分。
所以 fallback 仍然要留返畀嗰批（fallback 本來就係為處女賽設計，實測 AUC 0.6078）。

**同 Sportsbet 完全唔同嘅抽取條件**（呢個係好消息）：
    Sportsbet   curl_cffi 403、headless 403 → 只可以 headed 真 Chrome，25 秒一版
    RA          curl_cffi **200** → 直接出網，唔使瀏覽器
所以兩條線互不干擾：RA 唔會食 Sportsbet 嘅 rate budget，反之亦然。

其他免費送嘅欄位（Sportsbet 全部冇或者要另外抽）：
    `Penalty`（罰磅）· `Probable Weight` · `Barrier` · `Last 10` · `Weight`
再加獨立 `Scratchings.aspx` —— 早更本來要逐場重抓 Sportsbet 賽事頁去 diff
退出馬（一個場次 8–9 版 × 25 秒），一版官方 scratchings 就搞定。

URL 格式：`?Key=<2026Aug05>,<STATE>,<RA 馬場名>`
⚠️ RA 嘅馬場名同 Sportsbet 唔一樣（`Canterbury Park` vs `Canterbury`），所以一定要
由州曆（`Calendar.aspx?State=…`）發現，唔可以砌名。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path
from urllib.parse import quote, unquote

sys.path.insert(0, str(Path(__file__).resolve().parent))

BASE = "https://racingaustralia.horse"
STATES = ("NSW", "VIC", "QLD", "WA", "SA", "TAS", "ACT", "NT")
CACHE_DIR = Path(os.environ.get("WC_RA_CACHE", "")) if os.environ.get("WC_RA_CACHE") \
    else Path(__file__).resolve().parent / ".ra_cache"
DEFAULT_DELAY = 6.0        # RA 冇封過我哋，但照守保守節奏
MIN_BYTES = 5000
# 州曆嘅 URL 唔變但內容日日變 —— 六個鐘之後就要重抓，唔可以食舊 cache。
# 一日跑一次嘅排程即係每次都會攞新版；同一個 run 入面八個州唔會重複出網。
CALENDAR_MAX_AGE = 6 * 3600
# 配到嘅 RA 場次（venue + key）寫喺 meeting folder，賽日州曆查唔到時用返（見 apply_to_meeting）。
RA_MEETING_FILE = ".ra_meeting.json"

_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun",
           "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def ra_date(day: str) -> str:
    """`2026-08-05` → `2026Aug05`（RA 個 Key 用呢個格式）。"""
    y, m, d = day.split("-")
    return f"{y}{_MONTHS[int(m) - 1]}{d}"


class Fetcher:
    """curl_cffi + 檔案 cache。同 Sportsbet 個 cache **分開**（唔同 host、唔同節奏）。"""

    def __init__(self, delay: float = DEFAULT_DELAY, use_cache: bool = True,
                 verbose: bool = True):
        from curl_cffi import requests
        self.session = requests.Session(impersonate="chrome120")
        self.delay = max(float(delay), 2.0)
        self.use_cache = use_cache
        self.verbose = verbose
        self._last = 0.0
        CACHE_DIR.mkdir(parents=True, exist_ok=True)

    def _path(self, url: str) -> Path:
        return CACHE_DIR / (hashlib.sha1(url.encode()).hexdigest() + ".html")

    def get(self, url: str, force: bool = False, max_age: float | None = None) -> str | None:
        """`max_age` 秒之後就當 cache 過期。None = 永遠當新鮮（預設）。

        Acceptances 頁一出就唔會變，永久 cache 啱。**但 Calendar 頁唔係** ——
        見 `CALENDAR_MAX_AGE`。
        """
        cp = self._path(url)
        if self.use_cache and not force and cp.exists():
            fresh = True
            if max_age is not None:
                try:
                    fresh = (time.time() - cp.stat().st_mtime) < max_age
                except OSError:
                    fresh = False
            if fresh:
                if self.verbose:
                    print(f"   （cache）{url}")
                return cp.read_text(encoding="utf-8")
        wait = self.delay - (time.time() - self._last)
        if wait > 0:
            time.sleep(wait)
        try:
            r = self.session.get(url, timeout=45)
        except Exception as exc:  # noqa: BLE001
            print(f"   ⚠️ {type(exc).__name__} {url}")
            return None
        finally:
            self._last = time.time()
        if r.status_code != 200 or len(r.text) < MIN_BYTES:
            # 同 Sportsbet 一樣嘅紀律：撞到非 200 唔重試。
            print(f"   ⛔ HTTP {r.status_code} len={len(r.text)} {url}")
            return None
        cp.write_text(r.text, encoding="utf-8")
        if self.verbose:
            print(f"   ✅ {len(r.text):,} bytes  {url}")
        return r.text


def _tables(html: str):
    from bs4 import BeautifulSoup
    return BeautifulSoup(html, "lxml")


def meetings_for(day: str, fetcher: Fetcher | None = None,
                 states=STATES) -> list[dict]:
    """→ [{date, state, venue, key, urls…}]，由州曆發現（唔砌馬場名）。

    ⚠️ **州曆一定要當會變嘅內容**。個 URL（`Calendar.aspx?State=VIC`）成世唔變，
    但入面嘅賽日窗口日日向前行。舊寫法無條件食 cache，於是每個州第一次抓完
    就永遠凍結喺嗰日 —— 2026-08-16 實測：NSW（啱啱先重抓過）出 Aug16–23，
    而 VIC / QLD / WA / SA / TAS / ACT / NT **七個州全部仲停留喺 Aug05**，
    即係除咗 NSW 之外冇一個場次配得到，rating 靜靜咁全部落 fallback。
    近三星期 75 個場次有 26 個零 rating，就係咁嚟。
    Acceptances 頁一出就唔會再改，所以嗰邊照舊永久 cache。
    """
    f = fetcher or Fetcher()
    stamp = ra_date(day)
    found: dict[str, dict] = {}
    for state in states:
        html = f.get(f"{BASE}/FreeFields/Calendar.aspx?State={state}",
                     max_age=CALENDAR_MAX_AGE)
        if not html:
            continue
        # ⚠️ 引號兩種都要food：NSW 個曆用 `href="…"`，VIC 用 `href='…'`。
        # 只認雙引號嘅話 VIC/QLD 等等會靜靜咁一個場次都搵唔到（實測只搵到 NSW）。
        for raw in re.findall(
                r"""href=["'](/FreeFields/\w+\.aspx\?Key=[^"']+)["']""", html):
            key = unquote(raw.split("Key=", 1)[1]).strip()
            if not key.startswith(stamp):
                continue
            parts = [p.strip() for p in key.split(",")]
            if len(parts) < 3 or "Trial" in parts:
                continue          # 試閘唔要
            venue = parts[2]
            found.setdefault(key, {"date": day, "state": parts[1], "venue": venue,
                                   "key": key})
    return sorted(found.values(), key=lambda m: (m["state"], m["venue"]))


def matches_venue(ra_venue: str, other: str) -> bool:
    """RA 馬場名同 Sportsbet／我哋 folder 個名對唔對得上。

    ⚠️ RA 帶**贊助商前綴**：`Southside Cranbourne`、`Canterbury Park`、
    `bet365 Traralgon`。所以一定要子字串比對，唔可以要求相等 —— 實測
    要求相等會令 5 個場次之中 4 個配唔到。
    """
    def norm(s):
        return "".join(ch for ch in str(s).lower() if ch.isalnum())
    a, b = norm(ra_venue), norm(other)
    if not a or not b:
        return False
    names = {b} | ({VENUE_ALIASES[b]} if b in VENUE_ALIASES else set())
    return any(a == n or a.endswith(n) or n in a or a in n for n in names)


# RA 用馬場名，Sportsbet／我哋用城市名。2026-11-02 查實：Alice Springs 三個場次、
# Mt Isa、Cairns 由頭到尾配唔到 —— RA 叫佢哋 `Ladbrokes Pioneer Park`、
# `Sportsbet Mount Isa`、Cannon Park（Cairns 嘅馬場；RA cache 未見過，配錯都冇害，原名照試）。
VENUE_ALIASES = {
    "alicesprings": "pioneerpark",
    "mtisa": "mountisa",
    "cairns": "cannonpark",
}


def _page_url(page: str, key: str) -> str:
    return f"{BASE}/FreeFields/{page}.aspx?Key={quote(key)}"


def horse_key(value):
    """Canonical RA / racecard spelling, shared by lookup and its diagnostics."""
    return "".join(ch for ch in str(value).lower() if ch.isalnum())


def acceptances(key: str, fetcher: Fetcher | None = None,
                force: bool = False) -> dict:
    """→ {race_no: {"name":…, "runners":[{no, horse, trainer, jockey, barrier,
    weight, probable_weight, penalty, hcp_rating, last10}]}}"""
    f = fetcher or Fetcher()
    html = f.get(_page_url("Acceptances", key), force=force)
    if not html:
        return {}
    soup = _tables(html)
    out: dict[int, dict] = {}
    race_no = 0
    race_name = ""
    for table in soup.find_all("table"):
        rows = table.find_all("tr")
        header = None
        for tr in rows:
            cells = [c.get_text(" ", strip=True) for c in tr.find_all(["th", "td"])]
            if not cells:
                continue
            joined = " ".join(cells)
            m = re.match(r"Race\s+(\d+)\s*-\s*[\d:APM ]*(.*)", joined)
            if m and "Hcp Rating" not in joined:
                race_no = int(m.group(1))
                race_name = re.sub(r"\s+", " ", m.group(2)).strip()
                out.setdefault(race_no, {"name": race_name, "runners": []})
                continue
            # 標題下一行（`race-info`）：`Of $55,000.1st $30,250, …` + 賽事條件。
            # Sportsbet 嘅賽事頁同 API 都冇今場總獎金，呢度係唯一來源；冇咗佢，
            # 「上一仗 → 今場」嘅升降班冇得計（見 engine `_class_move_today`）。
            if race_no and "prize" not in out.get(race_no, {}):
                pm = re.search(r"\bOf\s+\$\s*([\d,]+)", joined)
                if pm:
                    out[race_no]["prize"] = int(pm.group(1).replace(",", ""))
                    # Use the official conditions, not sponsor text in the title.
                    conditions = re.findall(
                        r"(?:\.\s*|\bdistribution\s+|\$[\d,]+\s+)Maiden,\s*(Set Weights|Handicap)(?=,|\.|$)",
                        joined, re.I)
                    kind = conditions[0].casefold() if len(conditions) == 1 else ""
                    out[race_no]["is_maiden_set_weights"] = kind == "set weights"
                    out[race_no]["is_maiden_handicap"] = kind == "handicap"
                    gm = re.search(r"\b(Group\s*[123]|Listed)\b", joined, re.I)
                    out[race_no]["grade"] = gm.group(1).title().replace("  ", " ") if gm else ""
                    continue
            if "Hcp Rating" in joined:
                header = cells
                continue
            if header is None or race_no == 0:
                continue
            if len(cells) < len(header) - 3:
                continue
            rec = dict(zip(header, cells))
            valid_columns = (len(cells) == len(header)
                             and all(header.count(c) == 1 for c in ("No", "Horse", "Hcp Rating")))

            def val(*names):
                for n in names:
                    v = str(rec.get(n) or "").strip()
                    if v and v != "-":
                        return v
                return ""

            horse = val("Horse")
            if not horse:
                continue
            rating = val("Hcp Rating")
            out[race_no]["runners"].append({
                "no": val("No"),
                "horse": re.sub(r"\s*\((?:NZ|GB|IRE|USA|JPN|FR|GER|SAF|ARG|BRZ)\)\s*$",
                                "", horse).strip(),
                "trainer": val("Trainer"),
                "jockey": re.sub(r"\s*\([^)]*\)\s*$", "", val("Jockey")).strip(),
                "barrier": val("Barrier"),
                "weight": val("Weight"),
                "probable_weight": val("Probable Weight"),
                "penalty": val("Penalty"),
                "hcp_rating": float(rating) if re.fullmatch(r"\d+(?:\.\d+)?", rating) else None,
                "hcp_rating_column_valid": valid_columns,
                "hcp_rating_blank": valid_columns and rec.get("Hcp Rating") in ("", "-"),
                "last10": val("Last 10"),
            })
    result = {k: v for k, v in out.items() if v["runners"]}
    if not result and not force:
        # Acceptances 頁永久 cache：RA 偶然俾個淨導航、冇內容嘅殼（2026-10-23 Sunshine Coast
        # 28KB 冇 `Hcp Rating`），cache 咗就永遠「parse 唔到」。實測 Darwin、Swan Hill、
        # Grafton、Tatura 同一個形狀，之後重抓全部 parse 到。所以空就強制重抓一次。
        return acceptances(key, f, force=True)
    return result


def scratchings(key: str, fetcher: Fetcher | None = None,
                force: bool = True) -> dict:
    """→ {race_no: [{no, horse}, …]}。⚠️ 預設 `force=True` —— 退出馬會變到開跑前一刻。"""
    f = fetcher or Fetcher()
    html = f.get(_page_url("Scratchings", key), force=force)
    if not html:
        return {}
    return parse_scratchings(html)


def parse_scratchings(html: str) -> dict:
    """Read only the two withdrawal tables; never interpret rider changes as scratches.

    An unreadable board is not evidence that every runner starts. The first horse in a
    race shares its row with the race heading. Only blank headings inherit a race.
    """
    soup = _tables(html)
    sections = {"scratchings", "late scratchings"}
    seen = set()
    runners = {}
    out: dict[int, list] = {}
    for header in soup.find_all("h3"):
        title = " ".join(header.stripped_strings).strip().casefold()
        if title not in sections:
            continue
        table = header.find_next_sibling()
        if title in seen or not table or table.name != "table":
            raise ValueError("RA: missing or duplicate scratchings table")
        seen.add(title)
        rows = table.find_all("tr")
        if not rows:
            raise ValueError("RA: empty scratchings table")
        race_no = None
        for tr in rows:
            cells = [c.get_text(" ", strip=True) for c in tr.find_all(["td", "th"], recursive=False)]
            if (len(rows) == 1 and len(cells) == 1
                    and cells[0].casefold().rstrip(".") == "there are no " + title):
                continue
            if len(cells) != 2:
                raise ValueError("RA: unexpected scratchings row")
            if cells[0]:
                race = re.fullmatch(r"Race\s+([1-9]\d?)\s*:?", cells[0], re.I)
                if not race:
                    raise ValueError("RA: unknown race heading")
                race_no = int(race[1])
            row = re.fullmatch(r"([1-9]\d?)e?\s+(.+)", " ".join(cells[1].split()), re.I)
            if not row or race_no is None:
                raise ValueError("RA: missing runner or race")
            no = row[1]
            horse = re.sub(r"\s*\([^)]*\)\s*$", "", row[2]).strip()
            horse = re.sub(r"\s*\((?:NZ|GB|IRE|USA|JPN|FR|GER|SAF|ARG|BRZ)\)$", "", horse).strip()
            if not horse or not any(c.isalpha() for c in horse):
                raise ValueError("RA: missing runner name")
            key = race_no, no
            if key in runners:
                if runners[key] != horse:
                    raise ValueError("RA: conflicting scratched runner names")
                continue
            runners[key] = horse
            out.setdefault(race_no, []).append({"no": no, "horse": horse})
    if seen != sections:
        raise ValueError("RA: incomplete scratchings board")
    return out



# ── 接線入 pipeline ────────────────────────────────────────────────────────
def apply_to_meeting(folder: Path, day: str, ra_venue_hint: str,
                     fetcher: "Fetcher | None" = None, dry_run: bool = False,
                     allowed_races=None) -> dict:
    """把 RA 官方讓磅分寫入 meeting folder 嘅 Racecard `Rating:` 欄。

    ⚠️ 點解改 Racecard 而唔係改 Logic：`build_au_logic.py` 個 `RACECARD_META_RE`
    就係由 Racecard 嗰行 `… | Rating: <N>` 抽 `horse_rating`，而 `_horse_rating()`
    再由 Logic 讀。所以喺 Racecard 補返個數字，成條下游（Facts → Logic → 評分）
    自動接上，唔使改任何 parser。

    Sportsbet 寫落去嘅係 `Rating: -`（overview 個欄實測 1,321 匹 0% 有值），
    所以呢一步係**淨加**：只填 `-`，唔會覆蓋已經有值嘅。

    馬名配對：RA 出大寫並帶產地後綴（`NAMASTE (NZ)`），Racecard 出 title-case。
    兩邊都正規化成「只留字母數字、細寫」先比。
    """
    f = fetcher or Fetcher()
    meets = meetings_for(day, f)
    match = next((m for m in meets if matches_venue(m["venue"], ra_venue_hint)), None)
    saved = folder / RA_MEETING_FILE
    if not match and saved.exists():
        # 賽日朝早 RA 州曆唔再列呢個場次（已轉去賽果），但前一晚配到嘅 Acceptances 頁永久 cache 咗。
        # 2026-10-02 Cranbourne：晚更補咗 76 個讓磅分，早更重抓 Racecard 寫返 `Rating: -`，再查州曆
        # 查唔到 → 全場行 fallback。記低前一晚個 key 就唔會再咁。
        try:
            match = json.loads(saved.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            match = None
    if not match:
        return {"ok": False, "reason": f"RA 冇 {day} {ra_venue_hint}",
                "candidates": [m["venue"] for m in meets]}
    races = acceptances(match["key"], f)
    if not races:
        return {"ok": False, "reason": "Acceptances 頁 parse 唔到"}
    if not dry_run:
        saved.write_text(json.dumps({"venue": match["venue"], "key": match["key"]},
                                    ensure_ascii=False), encoding="utf-8")

    norm = horse_key

    rating_by_horse = {}
    for info in races.values():
        for r in info["runners"]:
            if r["hcp_rating"] is not None:
                rating_by_horse[norm(r["horse"])] = r["hcp_rating"]

    filled = blank = already = 0
    prize_stamped = prize_unmatched = 0
    touched = []
    audit_cards = {}
    duplicate_numbers = set()
    for card in sorted(folder.glob("* Racecard.md")):
        number = re.search(r"\bRace (\d+) Racecard\.md$", card.name)
        if allowed_races is not None and (not number or int(number.group(1)) not in allowed_races):
            continue
        card_text = card.read_text(encoding="utf-8")
        if number:
            audit_no = int(number.group(1))
            if audit_no in audit_cards:
                duplicate_numbers.add(audit_no)
            audit_cards[audit_no] = card_text
        lines = card_text.splitlines()
        changed = False
        stamped = stamp_race_prize(lines, races, norm)
        if stamped is True:
            prize_stamped += 1
            changed = True
        elif stamped is False:
            prize_unmatched += 1
        for i, line in enumerate(lines):
            if "| Rating:" not in line:
                continue
            # 上一行係「N. HORSE NAME (檔位)」
            head = lines[i - 1] if i else ""
            hm = re.match(r"\s*\d+\.\s*(?P<horse>[^(]+)", head)
            if not hm:
                continue
            cur = line.rsplit("Rating:", 1)[1].strip()
            if cur and cur not in ("-", "None"):
                already += 1
                continue
            got = rating_by_horse.get(norm(hm.group("horse")))
            if got is None:
                blank += 1
                continue
            lines[i] = line.rsplit("Rating:", 1)[0] + f"Rating: {got:g}"
            filled += 1
            changed = True
        if allowed_races is not None and not dry_run:
            race_no = int(number.group(1))
            try:
                from datetime import datetime
                from zoneinfo import ZoneInfo
                starts = json.loads((folder / 'Race_Start_Times.json').read_text())['races']
                raw_start = starts[str(race_no)]
                if isinstance(raw_start, bool):
                    start = None
                elif isinstance(raw_start, (int, float)):
                    start = float(raw_start)
                elif isinstance(raw_start, str):
                    parsed = datetime.fromisoformat(raw_start.replace("Z", "+00:00"))
                    start = parsed.timestamp() if parsed.tzinfo is not None and parsed.utcoffset() is not None else None
                else:
                    start = None
                safe = (day >= datetime.now(ZoneInfo('Australia/Sydney')).date().isoformat()
                        and start is not None and 0 < start < float('inf') and time.time() < start)
            except (OSError, KeyError, TypeError, ValueError, OverflowError):
                safe = False
            if not safe:
                allowed_races.discard(race_no)
                continue
        if changed and not dry_run:
            card.write_text("\n".join(lines) + "\n", encoding="utf-8")
            touched.append(card.name)
    diagnosis = {}
    if blank and not filled and not already and not duplicate_numbers:
        try:
            from au_daily_auto.ra_rating_diagnostic import diagnose
            scope = set(audit_cards) if allowed_races is None else set(allowed_races)
            if scope == set(audit_cards):
                diagnosis = diagnose(races, audit_cards, scope)
        except (ImportError, ValueError, KeyError, TypeError):
            # A diagnostic failure must keep the original zero-filled warning.
            diagnosis = {}
    return {"ok": True, "ra_venue": match["venue"], "ra_key": match["key"],
            "rating_diagnosis": diagnosis,
            "filled": filled, "no_official_rating": blank, "already_had": already,
            "prize_stamped": prize_stamped, "prize_unmatched": prize_unmatched,
            "racecards_touched": len(touched)}


def stamp_race_prize(lines: list, races: dict, norm) -> "bool | None":
    """喺 Racecard 標題加今場總獎金：`RACE 3 — 1100m | Cap D'Antibes Stakes | $55,000`。

    `build_au_logic._extract_race_meta` 本來就識喺標題讀 `$…`（Racenet 年代有），
    Sportsbet 嘅標題冇，所以 `race_analysis.prize` 自 2026-08 起 1,242 場得 1 場有值。

    ⚠️ 唔靠場次號對：用馬名重疊揀 RA 場次，至少一半（同埋 ≥2 匹）對得上先寫，
    寧願唔寫都唔好寫錯場。→ True 寫咗；False 有獎金但對唔上；None 唔使做。
    """
    if not lines or "$" in lines[0]:
        return None
    card = {norm(m.group("horse")) for line in lines
            if (m := re.match(r"\s*\d+\.\s*(?P<horse>[^(]+)", line))}
    if not card:
        return None
    best, overlap = None, 0
    for info in races.values():
        if not info.get("prize"):
            continue
        hit = len(card & {norm(r["horse"]) for r in info["runners"]})
        if hit > overlap:
            best, overlap = info, hit
    if best is None:
        return None
    if overlap < max(2, len(card) / 2):
        return False
    lines[0] = f"{lines[0]} | ${best['prize']:,}"
    return True


def main() -> int:
    ap = argparse.ArgumentParser(description="Racing Australia FreeFields")
    ap.add_argument("day", help="YYYY-MM-DD")
    ap.add_argument("--venue", help="只做名入面含呢個字嘅場次")
    ap.add_argument("--delay", type=float, default=DEFAULT_DELAY)
    ap.add_argument("--scratchings", action="store_true")
    args = ap.parse_args()

    f = Fetcher(delay=args.delay)
    meets = meetings_for(args.day, f)
    if args.venue:
        meets = [m for m in meets if args.venue.lower() in m["venue"].lower()]
    print(f"\n{args.day}：{len(meets)} 個場次")
    for m in meets:
        races = acceptances(m["key"], f)
        runners = [r for v in races.values() for r in v["runners"]]
        rated = [r for r in runners if r["hcp_rating"] is not None]
        extra = {k: sum(1 for r in runners if r[k]) for k in
                 ("penalty", "probable_weight", "barrier", "last10")}
        print(f"   {m['state']:4} {m['venue']:22} {len(races)} 場 {len(runners):>3} 匹  "
              f"讓磅分 {len(rated)}/{len(runners)} "
              f"({100 * len(rated) / len(runners) if runners else 0:.0f}%)  {extra}")
        if args.scratchings:
            scr = scratchings(m["key"], f)
            print(f"        退出馬：{ {k: v for k, v in sorted(scr.items())} }")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
