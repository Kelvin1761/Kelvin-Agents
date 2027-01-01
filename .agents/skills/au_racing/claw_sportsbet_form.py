#!/usr/bin/env python3
import os
os.environ.setdefault('PYTHONUTF8', '1')
import sys
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
"""claw_sportsbet_form.py — AU 賽馬表格抓取（Sportsbet），Racenet 嘅替代品。

點解要換：Racenet 三條 transport 全部封死（profile 403、results 202 攔截頁、
Playwright 202）。Sportsbet 用返我哋一直用嗰套 `curl_cffi` chrome120 TLS 指紋
就攞到，而且**帶埋三樣 Racenet 從來冇畀過我哋嘅數據**：

    In running 800m/400m   逐場定位  ← 「settling position」，實測值 14–20pp 前三
    Sectionals 600m        往績賽事末段環境（race-level，唔係逐駒末段）
    每場往績嘅 1st/2nd/3rd  具名對手  ← 賽績線嘅 88.5% 缺口

架構（照 `nba_data_extractor/scripts/claw_sportsbet_odds.py` 嗰套）：
    curl_cffi Session(impersonate="chrome120") → 直接攞 server-rendered HTML

⚠️ 兩個已知陷阱，唔好踩：
  1. `sportsbetform.com.au/` **首頁 403**（CloudFront 只擋 root），但
     `/{meetingId}/{raceId}/` 賽事頁 200。所以 ID 發現唔可以靠首頁。
  2. **會 rate limit** —— 連續請求之後，一個啱啱通到嘅頁面會突然 403。
     預設每個請求隔 `--delay` 秒，而且抓到就落 cache，重跑唔會再打。

用法：
    # 單場抓取 + 覆蓋率量度（唔寫任何 meeting 檔）
    python3 claw_sportsbet_form.py --race-url https://www.sportsbetform.com.au/446213/3394476/ --probe
    python3 claw_sportsbet_form.py --meeting 446213 --race 3394476 --probe
"""
import argparse
import hashlib
import html as _html
import io
import json
import re
import time
from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from wongchoi_paths import cold_file, cold_glob  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parent / "au_wong_choi_auto/scripts"))
from au_racing_engine.formguide import TRIAL_CLASS_RE  # noqa: E402

try:
    from curl_cffi import requests
except ImportError:  # pragma: no cover - 環境問題，唔應該靜靜失敗
    print("❌ 缺少 curl_cffi 套件。請執行: pip install curl_cffi")
    sys.exit(1)

BASE = "https://www.sportsbetform.com.au"
DEFAULT_DELAY = 6.0
DEFAULT_RETRIES = 3
CACHE_DIR = Path(os.environ.get("WC_SB_CACHE", "")) if os.environ.get("WC_SB_CACHE") \
    else Path(__file__).resolve().parent / ".sportsbet_cache"

# ⚠️ `WC_SB_CACHE_ONLY=1` = **呢個 process 一個 sportsbetform 請求都唔准出**。
# 2026-08-05 實測：curl_cffi 同 headless Chrome 都俾個站 403，只有 headed 真 Chrome
# 通（見 `sb_browser_fetch.py` 個表）。所以現役分工係「攞頁面行真瀏覽器、parse 同
# 寫檔行 Python」。冇咗呢個總開關，任何一段 Python（例如 write_meeting 之後嗰個
# `sb_people_stats.refresh`）都會靜靜咁去敲一次已經明講唔得嘅門 —— 唔止攞唔到，
# 仲會延長封鎖。開咗之後 cache miss 直接回 None，由 caller 決定點做。
CACHE_ONLY = os.environ.get("WC_SB_CACHE_ONLY") == "1"
# One-shot so a broken L600 benchmark import shouts once, not once per form row.
_L600_IMPORT_WARNED = False


# ── 抓取 ────────────────────────────────────────────────────────────────────
class SportsbetFormFetcher:
    def __init__(self, delay=DEFAULT_DELAY, retries=DEFAULT_RETRIES, cache_dir=CACHE_DIR,
                 use_cache=True, verbose=True, cache_only=None):
        self.session = requests.Session(impersonate="chrome120")
        self.delay = delay
        self.retries = retries
        self.cache_dir = Path(cache_dir)
        self.use_cache = use_cache
        self.verbose = verbose
        self.cache_only = CACHE_ONLY if cache_only is None else cache_only
        self._last_request = 0.0
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    def _cache_write_path(self, url):
        return self.cache_dir / (hashlib.sha1(url.encode()).hexdigest() + ".html")

    def _cache_path(self, url):
        return cold_file(self._cache_write_path(url), "sportsbetform")

    def get_cached(self, url):
        """只讀 cache，**永遠唔會出網**。冇 cache 就返 None。

        Speedmap 版係靠 `sb_browser_bridge.py` 用真瀏覽器餵落 cache 嘅
        （curl_cffi 攞呢一版一定 403）。抽取流程唔應該因為想要佢而多打一個
        請求 —— sportsbetform 一個冷卻窗大約只夠抽一個場次。
        """
        cp = self._cache_path(url)
        if cp.exists():
            try:
                return cp.read_text(encoding="utf-8")
            except OSError:
                return None
        return None

    def get(self, url):
        """回傳 HTML；失敗回 None（絕不 raise —— 一場攞唔到唔應該炸咗成個馬場）。"""
        cp = self._cache_path(url)
        if self.use_cache and cp.exists():
            if self.verbose:
                print(f"   （cache）{url}")
            return cp.read_text(encoding="utf-8")
        if self.cache_only:
            # 唔出網。攞頁面係真瀏覽器嘅工作（`sb_browser_fetch.py`）。
            if self.verbose:
                print(f"   ⏭️ cache-only，唔出網：{url}")
            return None
        # ⚠️ 重試只係為咗 rate limit（見上面第 2 點：連續請求之後一個啱啱通到嘅
        # 頁面會突然 403，退避之後就通）。但一個**從來未通過**嘅 URL 回 403，
        # 嗰個係拒絕，唔係暫時性 —— 重試落去只係喺人哋明講唔畀嘅時候再敲三次門。
        # 分辨方法：同一個 (status, 長度) 連續出現兩次 = 穩定攔截頁，唔係 rate
        # limit（rate limit 退避之後行為會變）。見到就即刻停，唔燒埋剩低嘅嘗試。
        seen = None
        for attempt in range(1, self.retries + 1):
            wait = self.delay - (time.time() - self._last_request)
            if wait > 0:
                time.sleep(wait)
            try:
                r = self.session.get(url, timeout=45)
            except Exception as exc:  # noqa: BLE001 — 網絡問題唔應該中斷抽取
                if self.verbose:
                    print(f"   ⚠️ {type(exc).__name__} ({attempt}/{self.retries}) {url}")
                self._last_request = time.time()
                continue
            self._last_request = time.time()
            if r.status_code == 200 and len(r.text) > 5000:
                self._cache_write_path(url).write_text(r.text, encoding="utf-8")
                if self.verbose:
                    print(f"   ✅ {len(r.text):,} bytes  {url}")
                return r.text
            sig = (r.status_code, len(r.text))
            if self.verbose:
                print(f"   ⚠️ HTTP {r.status_code} len={len(r.text)} "
                      f"({attempt}/{self.retries}) {url}")
            if sig == seen:
                if self.verbose:
                    print(f"   ⛔ 同一個 HTTP {sig[0]}／長度 {sig[1]} 連續兩次 —— "
                          f"當係拒絕而唔係 rate limit，停低唔再試")
                return None
            seen = sig
            # 撞到 rate limit 就退避得更耐，唔好死𠝹爛𠝹
            self.delay = min(self.delay * 1.8, 60.0)
        return None

    def race(self, meeting_id, race_id):
        return self.get(f"{BASE}/{meeting_id}/{race_id}/")


# ── 解析 ────────────────────────────────────────────────────────────────────
def to_text(html):
    """HTML → 單行空白正規化嘅純文字。Sportsbet 係 server-rendered，唔使跑 JS。"""
    t = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", html, flags=re.S | re.I)
    t = re.sub(r"<br\s*/?>", "\n", t, flags=re.I)
    t = re.sub(r"</(tr|div|p|li|table)>", "\n", t, flags=re.I)
    t = re.sub(r"<[^>]+>", " ", t)
    t = (t.replace("&nbsp;", " ").replace("&amp;", "&")
         .replace("&#39;", "'").replace("&quot;", '"'))
    return "\n".join(re.sub(r"[ \t]+", " ", l).strip() for l in t.splitlines())


# ⚠️ 檔位同負磅**兩樣都可以冇**。試閘寫成
#     `Finished 2/8 (of 0), Jockey Thomas Stockdale, Weight kg`
# —— 完全冇 `Barrier N,`，而 `Weight kg` 中間冇數字。舊 regex 兩樣都要求，
# 所以呢類**一段都 match 唔到**：Flemington R5 頁面有 160 段 `Finished x/y`，
# 只 parse 到 109 段，**漏咗 51 段（32%）**，而且全部係試閘。
# 呢個就係 `trial_score` 追唔到現有數據源嘅主因。
# 冇檔位／負磅嘅時候留 None —— 現有源都係寫 `(None) Nonekg`，格式對得上。
RE_RUN = re.compile(
    # Overseas / some trial rows omit field size: ``Finished 6/ 5.50L``.
    # Without the decimal guard, ``5`` (the margin's integer part) becomes a
    # fabricated field size and serialises as the impossible ``finish:6/5``.
    # Keep the run, placing and margin, but leave field=None when it is absent.
    r"Finished\s+(?P<pos>-?\d+)\s*/\s*(?:"
    r"(?P<field>\d+)(?![\d.])(?:\s+(?P<margin>[\d.]+)L)?"
    r"|(?P<margin_without_field>[\d.]+)L)"
    # ⚠️ 去 `Jockey` 之前唔准跨過下一個 `Finished x/` —— 本仗冇 `Weight …kg`
    # （例如 `Weight N/A`）時，`.*?` 會一路食到下一仗，砌出「第一仗場地名次 +
    # 第二仗騎師負磅時間」嘅混合仗。寧可呢仗唔出，都唔好拼。
    r"(?:(?!Finished\s+-?\d+\s*/).)*?Jockey\s*(?P<jockey>[^,]*?)"
    r"(?:,\s*Barrier\s+(?P<barrier>\d+))?"
    # ⚠️ SP 後面唔可以跟字母。負磅冇數字嘅時候，下一個 token 係 `1st Kyle …`，
    # 而 `[\d.]+` 會食咗個 "1" 當 SP —— 試閘變咗 `Flucs:$- $1`。
    r",\s*Weight\s*(?P<weight>[\d.]+)?kg(?:\s+(?P<sp>\d+(?:\.\d+)?)(?![\w.]))?", re.S)
# ⚠️ 試閘寫 `(of 0)` —— **冇 `$` 號**。舊 regex 要求 `$`，所以試閘 match 唔到，
# 跟住喺較闊嘅視窗度撈到隔籬**正式賽**嘅獎金：試閘顯示 $175,000，班次判斷即刻錯。
RE_PRIZE = re.compile(r"\(of\s*\$?([\d,]+)\)")
# Sportsbet 嘅 checkpoint 不但可有可無，仲會因路程多少而改變：
#     Settled 3rd, 1200m 3rd, 800m 5th, 400m 7th
#     Settled 8th, 800m 7th, 400m 5th
#     400m 2nd
# 舊 regex 要求 Settled 之後立即係 800m，一有 1200m 就將**整段**掉咗；
# 只有 400m 嘅短程寫法亦同樣掉咗。先围住 `In running` body，再獨立
# parse 每個 checkpoint，唔再用一條收得太緊嘅 regex 綁死整個 schema。
RE_INRUN = re.compile(
    r"In running\s+(?P<body>.*?)(?=\s+Sectionals\b|$)",
    re.I,
)
RE_INRUN_POS = re.compile(
    r"(?P<marker>Settled|\d{3,4}m)\s+(?P<pos>\d+(?:st|nd|rd|th))",
    re.I,
)
RE_SECT = re.compile(r"Sectionals\s+600m\s+(?P<l600>[\d.]+)s")
# ⚠️ 分鐘部分**唔可以**當必需。跑少過一分鐘嘅賽事寫成 `Winning Time 58.420`
# （冇 `M:`），舊 regex 硬要 `M:SS.mmm`，所以**所有短途賽**（≈≤1000m）嘅
# 冠軍時間靜靜咁被丟走。實測 60 個 cache 頁面 2,603 個 `Winning Time`：
# 捉到 1,868、漏走 735 = **28.2%**，而漏走嘅每一個都係 <60 秒
# （54.810 … 59.770）—— 唔係隨機丟失，係同距離相關嘅系統性偏差。
# 同 `Settled` / `L600 Delta` / 試閘 header / finish 名次 / margin 的 `L`
# 一模一樣嘅失敗模式，第七次。
RE_WINNING_TIME = re.compile(
    r"Winning Time\s+(?P<time>(?:\d{1,2}:)?\d{1,2}\.\d{2,3})", re.I)
# ⚠️ 場地係寫成 "Flemington ( Soft ) 20/06/2026"（括號入面有空格），
# 唔容許空格就成條 header 都 match 唔到（實測覆蓋率會由 92% 跌到 0%）。
# ⚠️ 場地可以係**空**：試閘寫成 `Southside Cranbourne ( ) 13/04/2026 Race 2 800m
# Jump Out - H8 Barrier Trial` —— 括號入面乜都冇。舊 regex 要求最少一個字母，
# 所以**成類試閘都 match 唔到 header**，跟住喺 `run_line` 靜靜咁被丟。
# 實測：Flemington R5 109 段往績有 26 段（24%）冇 header，`trial_score` 只得 7%
# 有證據，而現有數據源有 54%。呢個係同 `Settled`、`L600 Delta` 一模一樣嘅
# 失敗模式 —— **regex 收得太緊，靜靜咁掉走一整類數據**，第三次。
RE_HDR = re.compile(
    r"(?<![A-Za-z/\d.])(?P<track>[A-Z][A-Za-z' \-]+?)\s*\(\s*(?P<going>[A-Za-z]*(?:\s*-?\s*\d+)?)\s*\)\s*"
    r"(?P<date>\d{2}/\d{2}/\d{4})\s*Race\s*(?P<race>\d+)\s*(?P<dist>\d{3,4})\s*m\s*(?P<cls>[^|]{0,40})")
# 日期獨立於地況格式：未知地況仍然可以識別賽後頁，亦可截斷上一仗。
RE_HISTORY_DATE = re.compile(r"(?P<date>\d{2}/\d{2}/\d{4})\s*Race\s*\d+\s*\d{3,4}\s*m")
# 下游用 `**(TRIAL)**` 認試閘（`inject_fact_anchors.TRIAL_MARKER`），
# 認到就唔會計入 PI／近績趨勢，但仍然入到試閘分。
TRIAL_MARKER = "**(TRIAL)**"
RE_TRIAL = re.compile(r"Barrier\s*Trial|Jump\s*Out", re.I)
# ⚠️ 試閘唔публ負磅，寫 `1st Rivkin (Mollie Fitzgerald n/a)`。舊 regex 硬要
# `NN.Nkg`，所以**試閘嘅頭三名全部攞唔到** —— 而嗰個正正係試閘最有價值嘅嘢。
RE_OPP = re.compile(r"(?P<ord>1st|2nd|3rd)\s+(?P<name>[A-Z][A-Za-z'\- ]+?)\s*"
                    r"\((?P<jockey>[^)]*?)\s(?:(?P<wt>[\d.]+)kg|n/a)\)"
                    r"(?:\s*(?P<mgn>[\d.]+)L)?")
RE_STAT = re.compile(r"(?P<k>1st Up|2nd Up|3rd Up|Distance|Track|Trk/Dist|Firm|Good|Soft|"
                     r"Heavy|Synthetic|Turf|Career|Jockey|12 months)\s+(?P<v>\d+:\s*[\d\-]+)")


def _parse_in_running(text):
    """將 Sportsbet 不定長 checkpoint 轉成穩定 key。

    同一段偶然重覆 marker 時取第一個；一個 marker 壞了亦唔會影響其他
    marker，避免再出現「一格不合格、整行消失」。
    """
    match = RE_INRUN.search(str(text or ""))
    if not match:
        return {}
    positions = {}
    for pos_match in RE_INRUN_POS.finditer(match.group("body")):
        marker = pos_match.group("marker").lower()
        key = "settled" if marker == "settled" else f"p{marker[:-1]}"
        positions.setdefault(key, pos_match.group("pos"))
    return positions


def parse_overview(html):
    """總覽表：編號／名／練／騎／A-S／Days／Ave$／Career／Win%／Place%／Last6／Rating／賠率。

    ⚠️ 一定要行 HTML table 而唔係扁平文字 —— Sportsbet 逐格一行，而且會有
    HTML 屬性殘骸漏出嚟（實測見到 `14 : 5-0-4">`），純文字切法對唔齊欄。
    """
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html, "lxml")
    cols = ("name", "trainer", "jockey", "age_sex", "days", "ave_prize", "career",
            "win_pct", "place_pct", "last6", "rating", "fixed_win")
    out = {}
    for tr in soup.find_all("tr"):
        cells = [c.get_text(" ", strip=True) for c in tr.find_all(("td", "th"))]
        if len(cells) < 8 or not re.fullmatch(r"\d{1,2}[a-z]?", cells[0]):
            continue
        num = int(re.sub(r"\D", "", cells[0]))
        if num in out:
            continue
        rec = dict(zip(cols, cells[1:]))
        rec["jockey"] = re.sub(r"\s*\([^)]*\)\s*$", "", rec.get("jockey", "")).strip()
        rec["scratched"] = "scr" in str(rec.get("fixed_win", "")).lower()
        # ⚠️ 表尾嗰格係**投注掣**（文字 "W"），唔係賠率 —— 賠率由 JS 填，
        # static HTML 攞唔到。之前照抄就寫咗 `Flucs:$- $W` 落 Formguide。
        # 真賠率要行 sportsbet.com.au 嘅 Markets API（winPrice / placePrice）。
        if not re.fullmatch(r"\$?\d+(?:\.\d+)?", str(rec.get("fixed_win", "")).strip()):
            rec["fixed_win"] = "-"
        out[num] = rec
    return out


RE_PERSON = re.compile(r'href="/(Jockey|Trainer)/(\d+)/"[^>]*>([^<]{2,60})<')

# 騎師負磅調整：runner 區塊 `J` 行嘅後綴（2026-10-14，EXP-20261014-02）。
#   `Tom Orr (a-1.5)`          → 見習減磅 1.5kg：實負 = 分配 − 1.5
#   `Chad Schofield (a0.5)`    → **冇減號** = 超磅 0.5kg：實負 = 分配 + 0.5
# 8,854 個 cache 頁、44,096 個 `J`：`a-N` 9,010（只有 1.5/2/3/4，全部見習），
# `aN` 1,081（James McDonald、Tommy Berry 呢類資深騎師；52% 喺全場最低磅，
# 基準 24% —— 即係壓唔到最低磅）。`aN` = 超磅係**由數據推斷**，Sportsbet 冇寫明。
# 證實 `W` 係分配負磅：見習馬嘅 `W` 有 96% 跟住號碼次序單調，`W − 減磅` 94% 唔跟。
RE_JOCKEY_ALLOWANCE = re.compile(r"\(\s*a\s*(?P<sign>-?)\s*(?P<kg>\d+(?:\.\d+)?)\s*\)\s*$", re.I)


def parse_jockey_allowance(jockey_text):
    """`J` 行文字 → 有符號負磅調整（kg）：減磅為負、超磅為正、冇後綴 = 0.0。"""
    m = RE_JOCKEY_ALLOWANCE.search(str(jockey_text or ""))
    if not m:
        return 0.0
    kg = float(m.group("kg"))
    return -kg if m.group("sign") else kg


def carried_weight(allotted_kg, allowance_kg):
    """分配負磅 + 騎師調整 = 實負磅。分配負磅唔明就回 None。"""
    try:
        allotted = float(str(allotted_kg).lower().replace("kg", "").strip())
    except (TypeError, ValueError):
        return None
    return round(allotted + float(allowance_kg or 0.0), 2)


def format_weight_field(weight, allowance_kg):
    """Racecard `Weight:` 欄。

    第一個數字**一定**係分配負磅 —— `inject_fact_anchors`、`au_backfill_weights`、
    `source_alignment.RACECARD_META_RE` 全部攞 `Weight:` 後面第一個數字，而讓磅
    代理（`_handicap_weight_proxy`）要嘅正正係讓磅官派嘅分配負磅。調整寫喺括號，
    `RACECARD_META_RE` 本身已容許 `(…)`。**唔准**加 `|`：`ra_fields` 靠
    `rsplit("Rating:")`、`build_au_logic` 靠固定欄序。冇調整就同舊格式逐字一樣。
    """
    if not allowance_kg:
        return str(weight)
    carried = carried_weight(weight, allowance_kg)
    if carried is None:
        return str(weight)
    label = "Claim" if allowance_kg < 0 else "Overweight"
    return f"{weight} ({label} {abs(allowance_kg):g}kg, Carried {carried:g}kg)"


RE_SILK_IMAGE_THEN_NUMBER = re.compile(
    # ⚠️ 兩個容器都要中：`selection-runner`（只有貼士推介嗰幾匹）同 `runner-silks`
    # （接近全場）。兩者嘅馬號 span 都帶後綴 —— `runner-number active`、
    # `runner-number bordered active`。舊 pattern 寫死 `class="runner-number"`，要求
    # 緊接一個收引號，於是**一個都唔中**：2026-08-06 五個場次實測 0/380 匹有綵衣，
    # 而每版頁面其實有 12 個綵衣 URL。改成收後綴，同時貼住結構 match（img 之後
    # 緊接馬號 span）而唔用萬用 `.*?`，免得一個冇馬號嘅 img 配到下一匹馬身上。
    r'<img[^>]+src="(?P<u>[^"]*images\.puntcdn\.com/silks/[^"]+\.svg[^"]*)"[^>]*>'
    r'\s*<span class="runner-number[^"]*"[^>]*>\s*(?P<num>\d+)', re.I)

# Current Sportsbet markup places the runner number immediately before its
# `runner-silks` container.  Keep both exact sibling orders: a broad cross-row
# wildcard can silently attach an orphan image to the following horse.
RE_SILK_NUMBER_THEN_IMAGE = re.compile(
    r'<(?:div|span) class="runner-number[^"]*"[^>]*>\s*(?P<num>\d+)\s*</(?:div|span)>'
    r'\s*<div class="runner-silks[^"]*"[^>]*>\s*'
    r'<img[^>]+src="(?P<u>[^"]*images\.puntcdn\.com/silks/[^"]+\.svg[^"]*)"[^>]*>',
    re.I,
)


def existing_ratings(rc_path):
    """{正規化馬名: 讓磅分字串}，由**現有** Racecard 讀返已經補咗嘅官方讓磅分。

    Sportsbet 個 rating 欄 0% 有值，數字全部係 `ra_fields` 之後由 RA 補。賽日早更
    重抓 Racecard 會寫返 `Rating: -`，再補又要靠 RA 州曆仲列住個場次 —— 2026-10-02
    Cranbourne 76 個讓磅分就係咁冇咗。讓磅分喺接受報名嗰刻就定咗，賽日唔會變，
    所以重寫之前沿用返，唔使靠網絡。
    """
    out = {}
    try:
        lines = Path(rc_path).read_text(encoding="utf-8").splitlines()
    except OSError:
        return out
    for i, line in enumerate(lines[1:], start=1):
        if "| Rating:" not in line:
            continue
        head = re.match(r"\s*\d+\.\s*(?P<horse>[^(]+)", lines[i - 1])
        value = line.rsplit("Rating:", 1)[1].strip()
        if head and re.fullmatch(r"\d+(?:\.\d+)?", value):
            out[_rating_key(head.group("horse"))] = value
    return out


def _rating_key(name):
    return "".join(ch for ch in str(name).lower() if ch.isalnum())


def rating_for_card(sportsbet_value, kept):
    """Sportsbet 有數就用 Sportsbet；冇（`-`／空）就用返舊 Racecard 個數，都冇就照寫原值。"""
    text = str(sportsbet_value or "").strip()
    if re.fullmatch(r"\d+(?:\.\d+)?", text):
        return text
    return kept or text


def parse_silks(html):
    """賽事頁 → {馬號: 綵衣 SVG URL}。

    ⚠️ 綵衣**唔喺跑馬表**。Sportsbet 個表格冇綵衣欄，綵衣出現喺兩個地方：
      * `<span class="selection-runner">` —— 「Selections:」貼士推介，只有幾匹；
      * `<div class="runner-silks">`      —— 接近全場。
    兩者都係 `<img …puntcdn.com/silks/…svg>` 加一個 `<span class="runner-number …">N`。
    2026-08-06 實測（08-06 三個場次、賽前頁）覆蓋 34–42%，唔係 100% —— 有啲場次
    嗰個區塊冇渲染出嚟。賽果重抽會覆蓋 cache，而賽後頁完全冇綵衣，所以已歸檔嘅
    場次會變 0%（Canterbury 08-05 實測）。

    dashboard 本身已經識呢個格式（`race_display_metadata.AU_SILK_URL_RE`），佢讀
    Racecard 嘅 `Silk: <url>` 行，所以有幾多就顯示幾多。要全場綵衣要另一個來源
    （sportsbet.com.au 投注站 markets API，或者 punters.com.au）。

    URL 係 protocol-relative（`//…`），要補 `https:` 否則過唔到 dashboard 個 regex。
    """
    out = {}
    for pattern in (RE_SILK_IMAGE_THEN_NUMBER, RE_SILK_NUMBER_THEN_IMAGE):
        for match in pattern.finditer(html):
            url = match.group("u").strip()
            if url.startswith("//"):
                url = "https:" + url
            out.setdefault(int(match.group("num")), url)
    return out


def parse_people(html):
    """賽事頁 → {(kind, 正規化名): person_id}。

    連結文字係**截短**咗嘅（`Ben, Will & Jd ...`、`Daniel Stackhou...`），
    仲會帶埋後綴（`Emily Pozman  (a-3)`）。所以配對要用**前綴**，唔可以要求
    全等 —— 總覽表出全名，連結出短名。
    """
    out = {}
    for kind, pid, raw in RE_PERSON.findall(html):
        name = re.sub(r"\s*\([^)]*\)\s*$", "", raw).strip().rstrip(".").strip()
        if name:
            key = (kind, _people_key(name))
            # 兩個唔同 ID 截短成同一個名（`William & Jane...` = 101 同 102）：
            # 唔可以留第一個 —— 標 None 做歧義，`_match_person` 見到就唔配。
            out[key] = pid if out.get(key, pid) == pid else None
    return out


def _people_key(name):
    """人名 → 比對用嘅 key。

    ⚠️ 一定要先 `html.unescape`。連結文字係由 HTML 嚟嘅，合夥練馬師寫成
    `Brett &amp; Georgie`；`re.sub(r"[^a-z0-9]")` 會把 `&amp;` 剝成 **`amp`**
    留喺 key 中間 —— 於是連結 key `brettampgeorgie` 同總覽表 key
    `brettgeorgiecavanough` 互相都唔係前綴，`_match_person` 回 None。

    實測（80 個 cache 頁）：合夥練馬師名嘅解析成功率 **0.0%（0/6）**，
    而單人名 95.9%、騎師 100%。合夥練馬師佔 runner **5.8%**，全部白白跌落
    `trainer_score` fallback（7.58% 排名權重）。
    """
    return re.sub(r"[^a-z0-9]", "", _html.unescape(name or "").lower())


def _match_person(people, kind, name, min_len=6):
    """總覽表嘅全名 → person_id。連結文字截短過，所以做前綴比對。"""
    key = _people_key(name)
    if not key:
        return None
    if (kind, key) in people:
        return people[(kind, key)]     # None = 連結文字本身已經撞名（見 parse_people）
    # ⚠️ 前綴比對**兩邊**都要夠長。只限制候選長度嘅話，一個 "C" 之類嘅殘缺名
    # 會前綴配中 "ciaronmaher" —— 配錯人比冇數據更差，因為佢會靜靜咁畀
    # 另一個練馬師嘅往績當咗自己嘅。
    if len(key) < min_len:
        return None
    matches = {pid for (k, cand), pid in people.items()
               if k == kind and len(cand) >= min_len
               and (key.startswith(cand) or cand.startswith(key))}
    # 撞正多過一個、或者候選本身係歧義（None）就唔猜 —— 寧可冇數據
    return matches.pop() if len(matches) == 1 else None


# 配備變更公告：`<a class="anchorlink" ...>馬名</a> Blinkers OFF FIRST TIME.`
# 只認以 FIRST TIME / AGAIN 結尾嘅句子，避免掃到普通馬名連結。
RE_GEAR = re.compile(
    r'<a class="anchorlink"[^>]*>([^<]{2,40})</a>\s*'
    r'([A-Za-z\'\- ]{0,40}?(?:FIRST TIME|AGAIN))',
    re.I,
)


# 頁面 <title>「Flemington Race 7」→ 場地同場次。全 repo 由頁面讀場次一律用呢個（見 parse_race 註釋）。
PAGE_TITLE_RACE = re.compile(r"<title>\s*([A-Z][A-Za-z' \-]+?)\s+Race\s+(\d+)\s*</title>")


def page_race_number(html):
    """賽事頁 → 場次（int）；讀唔到 → None。**唔好**用 raceId 喺對應表嘅位置推場次。"""
    m = PAGE_TITLE_RACE.search(html or "")
    return int(m.group(2)) if m else None


def cached_page_race_number(cache_file):
    """已 cache 嘅賽事頁 → 場次；冇檔或者讀唔到 → None。"""
    try:
        return page_race_number(Path(cache_file).read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return None


def _race_text(html):
    txt = to_text(html)
    return txt, re.sub(r"\s+", " ", txt)


def parse_race(html, *, result_header_only=False):
    """由賽事頁 HTML 抽出 meta + 逐匹馬 + 逐場往績。"""
    txt, flat = _race_text(html)
    meta = {}
    # The temperature is the next sibling on SportsbetForm.  Flattening the
    # page used to turn ``Track: Good`` + ``25°C`` into the impossible going
    # ``Good 25``.  Read only the condition word and an optional *valid*
    # Australian track grade; the scheduler can still add a fresher official
    # grade later.
    m = re.search(
        r"Track:\s*(Firm|Good|Soft|Heavy|Synthetic|Slow)\b\s*\(?\s*(\d{1,2})?",
        flat,
        re.I,
    )
    if m:
        family = m.group(1).title()
        grade = int(m.group(2)) if m.group(2) else None
        valid = {
            "Firm": {1, 2},
            "Good": {3, 4},
            "Soft": {5, 6, 7},
            "Heavy": {8, 9, 10},
        }
        meta["track_condition"] = (
            f"{family} {grade}"
            if grade is not None and grade in valid.get(family, set())
            else family
        )
    # ⚠️ 場地同場次一定要由頁面攞 —— **唔可以**靠呼叫者嘅 raceId 次序推。
    # raceId 唔跟場次遞增（實測 2026-08-01 Flemington：3393737=R7、3393739=R9、
    # 3394294=R6、3394295=R8），所以「照 raceId 排序當場次」會將 R6–R9 錯配。
    # 之前呢度個 regex 要求 `Race 7 - 14:30` 嘅開跑時間，但賽後頁面得
    # `Flemington Race 7`，所以成個 meta（venue / race_number）長期係 None，
    # 靜靜跌返落 enumerate 次序。開跑時間變成可有可無。
    m = PAGE_TITLE_RACE.search(html) \
        or re.search(r"^\s*([A-Z][A-Za-z' \-]+?)\s+Race\s+(\d+)\s*$", txt, re.M)
    if m:
        meta.update(venue=m.group(1).strip(), race_number=int(m.group(2)))
    m = re.search(r"Race\s+\d+\s*-\s*(\d{2}:\d{2})", txt)
    if m:
        meta["start"] = m.group(1)
    # 賽事名同路程喺 `eventname` 內，呢個錨定比全頁第一個
    # `NNNNm` 安全（頁面同時有其他場次連結同大量歷史路程）。
    event = re.search(
        r'<div\s+class="eventname"[^>]*>.*?'
        r'<span(?P<attrs>[^>]*)>'
        r'\s*(?P<distance>\d{3,4})m\s+(?P<label>.*?)</span>',
        html,
        re.I | re.S,
    )
    if event:
        meta["distance"] = int(event.group("distance"))
        # SportsbetForm truncates long visible labels (``HIGHWAY HA....``) but
        # keeps the complete race title in the span's ``title`` attribute.
        # The previous regex made that capture optional *after* a greedy
        # ``[^>]*``; the greedy part swallowed the attribute and the optional
        # group therefore stayed empty on every real page. Parse attributes
        # separately so the full source title wins without guessing a CL/BM.
        title_match = re.search(
            r"\btitle\s*=\s*(['\"])(?P<title>.*?)\1",
            event.group("attrs") or "",
            re.I | re.S,
        )
        source_title = title_match.group("title") if title_match else event.group("label")
        race_class = re.sub(r"<[^>]+>", " ", _html.unescape(source_title or ""))
        race_class = re.sub(r"\s+", " ", race_class).strip().rstrip(".")
        if race_class:
            meta["race_class"] = race_class
    m = re.search(r"(\d{3,4})m\s", flat)
    if m:
        meta.setdefault("distance", int(m.group(1)))

    if result_header_only:
        # Historical CSV needs only the race number and track condition.
        # It reads dated runner records separately, never current profiles.
        return {"meta": meta}

    overview = parse_overview(html)
    # 名 → ID 對應，寫 meeting 檔嗰陣攞騎練統計用
    meta["people_by_name"] = parse_people(html)
    # 賠率：瀏覽器攞返嚟嘅頁面先會有值（curl_cffi 攞到空格），賽後頁冇。
    # 攞唔到就係空 dict，唔會炸。
    meta["odds"] = parse_odds_html(html)
    # 綵衣：dashboard 靠 Racecard 個 `Silk:` 行顯示（見 parse_silks 註）。
    meta["silks"] = parse_silks(html)
    # 騎練 profile ID 直接喺賽事頁 —— 冇 slug 要猜（Racenet 就係死喺呢度兩次）。
    people = [(k, pid) for k, pid in
              re.findall(r'href="/(Jockey|Trainer)/(\d+)/"', html)]
    seen_p, meta["people"] = set(), []
    for k, pid in people:
        if (k, pid) in seen_p:
            continue
        seen_p.add((k, pid))
        meta["people"].append((k, pid))
    # 個人頁本身冇名，名只喺賽事頁條 link 嘅 `title="Nash Rawiller  - Career
    # Statistics"`。以前 refresh 傳 `""` 做名，每次 TTL 過期重抓就洗走成個記錄
    # 嘅名（2026-10-10 實測 2,554 人 2,191 個空）。
    meta["people_names"] = {
        (k, pid): re.sub(r"\s+", " ", name).strip()
        for k, pid, name in re.findall(
            r'href="/(Jockey|Trainer)/(\d+)/"\s+title="([^"]*?)\s*-\s*Career Statistics"', html)
    }

    runs = _parse_flat_runs(txt)
    # ── 配備變更（2026-08-26）─────────────────────────────────────────────
    # 賽事頁有一段配備公告，例如
    #   <a class="anchorlink" href="#02">Chef's Kiss</a> Blinkers OFF FIRST TIME.
    # 由頭到尾冇人抽。實測（817 場 / 2,245 條，按馬匹數修正）三個類別都係負：
    #   首次配戴 −2.15pp [−4.75,+0.34] ・ 再次配戴 −2.73pp [−7.21,+1.93]
    #   **除下 OFF FIRST TIME −3.86pp [−6.94,−0.75] 顯著**
    # 機制：會俾人搞配備嘅馬，就係馬房覺得要修嘅馬。
    #
    # ⚠️ 唔入排名。實測加落 ability 四個 k 全部跨 0，而且量到同 `form_score`
    # 重複（有配備變更嘅馬 form 平均 59.83 vs 冇嘅 62.10）—— form 已經知。
    # 抽佢係為咗出報告：一個顯著嘅負訊號，用戶睇分析嗰陣想知。
    # 賽前公告，所以 point-in-time 安全，唔似 career overview 嗰批會賽後刷新。
    gear = {}
    for gm in RE_GEAR.finditer(html):
        name = _html.unescape(gm.group(1)).strip()
        note = re.sub(r"\s+", " ", gm.group(2)).strip().rstrip(".")
        if name and note:
            gear.setdefault(name, []).append(note)
    meta["gear_changes"] = {k: "；".join(v) for k, v in gear.items()}
    return {"meta": meta, "overview": overview, "runs": runs, "text": txt}


def _parse_flat_runs(flat):
    # 先以場地 header 切仗；無日期或無有效 Finished 的段落亦要切開，
    # 防止向相鄰往績借欄位。原始換行保留至切段後才壓平。
    boundary = re.compile(
        r"(?<![A-Za-z/\d.])[A-Z][A-Za-z' \-\n]*?\s*"
        r"(?:(?:\((?:[^()]|\([^()]*\))*\)\s*)+(?:[^\s()]+\s*)?"
        r"|\d{2}/\d{2}/\d{4}\s*)Race\s*\d+\s*[\d,]{3,5}\s*m")
    headers = []
    for match in boundary.finditer(flat):
        start = match.start()
        # A missing weight is written literally as "Weight kg"; it is not
        # part of the following venue, even across a line break.
        prefix = match.group()
        skip = list(re.finditer(r"(?:\bWeight\s*kg\b|\bFinished\s+DNF\b|\bJockey[^\n]*|(?m:^T$))\s*", prefix))
        if skip:
            start += skip[-1].end()
        headers.append(start)
    runs = []
    for i, header in enumerate(headers):
        end = headers[i + 1] if i + 1 < len(headers) else len(flat)
        chunk = re.sub(r"\s+", " ", flat[header:end]).strip()
        # A second valid date starts another race, even without a Race marker.
        dates = [m for m in re.finditer(r"\d{2}/\d{2}/\d{4}", chunk)
                 if run_date({'header': {'date': m.group()}})]
        if len(dates) > 1:
            chunk = chunk[:dates[1].start()]
        # Even an unrecognised next header must stop this run borrowing fields.
        race_markers = list(re.finditer(r"\bRace\s*\d+\b", chunk, re.I))
        if len(race_markers) > 1:
            chunk = chunk[:race_markers[1].start()]
        finished = re.search(r"\bFinished\b", chunk)
        if not finished:
            continue
        hdr_match = RE_HDR.match(chunk[:finished.start()])
        if not hdr_match:
            continue
        hdr = hdr_match.groupdict()
        if not run_date({'header': hdr}):
            continue
        hdr['cls'] = re.sub(r'\s+', ' ', hdr['cls'])
        seg = chunk[finished.start():finished.start() + 900]
        next_finished = re.search(r"\bFinished\b", seg[len("Finished"):])
        if next_finished:
            seg = seg[:len("Finished") + next_finished.start()]
        m = RE_RUN.match(seg)
        if not m:
            continue
        in_running = _parse_in_running(seg)
        sc = RE_SECT.search(seg)
        winning_time = RE_WINNING_TIME.search(seg)
        opps = [o.groupdict() for o in RE_OPP.finditer(seg)][:3]
        # 獎金一定喺 `Finished x/y … (of $N), Jockey …` 之間，即係 RE_RUN
        # 個 match 範圍以內。掃闊過呢個範圍就會撈到下一仗嘅獎金。
        pz = RE_PRIZE.search(seg[:m.end()])
        # 試閘**只**睇 header 個 class 欄（例如 `OPEN-BT Barrier Trial`）。
        # ⚠️ 唔好掃成段文字 —— 試過掃 seg[:320]，結果隔籬段嘅 "Barrier Trial"
        # 漏過嚟，把一場 14 匹、負 15.85L 嘅正式 Caulfield 賽事標成試閘。
        # 試閘獎金寫成 `(of 0)`，係第二個獨立訊號。
        cls_txt = (hdr or {}).get("cls") or ""
        is_trial = bool(RE_TRIAL.search(cls_txt))
        if pz is None:
            is_trial = is_trial or bool(TRIAL_CLASS_RE.search(cls_txt))
        elif pz.group(1) == "0":
            is_trial = True
        raw_margin = m.group("margin") or m.group("margin_without_field")
        runs.append({**m.groupdict(),
                     # `Finished 1/N 5.75L` 入面嘅 5.75L 係**勝距**，唔係
                     # 呢匹頭馬嘅輸距。Performance Quality 食嘅欄位係 beaten
                     # margin，所以頭馬無論頁面有冇印距離都一定要歸零。
                     "margin": (
                         "0" if m.group("pos") == "1" else raw_margin
                     ),
                     "header": hdr,
                     "is_trial": is_trial,
                     "prize": pz.group(1) if pz else None,
                     "p1200": in_running.get("p1200"),
                     "p800": in_running.get("p800"),
                     "p400": in_running.get("p400"),
                     "settled": in_running.get("settled"),
                     "l600": sc.group("l600") if sc else None,
                     "winning_time": (
                         winning_time.group("time") if winning_time else None
                     ),
                     "opponents": opps})
    return runs


# ── 覆蓋率量度 ──────────────────────────────────────────────────────────────
def coverage(parsed):
    runs = parsed["runs"]
    n = len(runs)
    if not n:
        return {"runs": 0}
    def pct(k):
        return 100.0 * sum(1 for r in runs if r.get(k)) / n
    return {
        "runners": len(parsed["overview"]),
        "runs": n,
        "in_running_pct": 100.0 * sum(
            1 for r in runs
            if any(r.get(key) for key in ("settled", "p1200", "p800", "p400"))
        ) / n,
        "settled_pct": pct("settled"),
        "position_1200_pct": pct("p1200"),
        "position_800_pct": pct("p800"),
        "position_400_pct": pct("p400"),
        "sectional_600_pct": pct("l600"),
        "winning_time_pct": pct("winning_time"),
        "opponent_lines_pct": 100.0 * sum(1 for r in runs if len(r["opponents"]) >= 1) / n,
        "opponent_full_top3_pct": 100.0 * sum(1 for r in runs if len(r["opponents"]) >= 3) / n,
        "header_pct": pct("header"),
        "sp_pct": pct("sp"),
        "margin_pct": pct("margin"),
    }


def probe(parsed, label=""):
    c = coverage(parsed)
    m = parsed["meta"]
    print(f"\n{'='*72}\n{label or m.get('venue','?')} R{m.get('race_number','?')}"
          f"  {m.get('distance','?')}m  場地 {m.get('track_condition','?')}\n{'='*72}")
    if not c.get("runs"):
        print("  ❌ 解析唔到任何往績"); return c
    print(f"  出賽馬 {c['runners']}   往績場數 {c['runs']}")
    rows = [("In running 任一 checkpoint（定位）", c["in_running_pct"], "settling position"),
            ("Settled / 1200m / 800m / 400m", c["settled_pct"], "Settled coverage"),
            ("歷史賽事 Winning Time", c["winning_time_pct"], "time research"),
            ("Sectionals 600m（賽事末段環境）", c["sectional_600_pct"], "pace_figure"),
            ("對手線 至少一個", c["opponent_lines_pct"], "賽績線"),
            ("對手線 完整前三", c["opponent_full_top3_pct"], "賽績線"),
            ("賽事 header（場地/班次/路程）", c["header_pct"], ""),
            ("SP 賠率", c["sp_pct"], ""), ("輸距", c["margin_pct"], "")]
    for name, v, use in rows:
        bar = "█" * int(v / 4)
        print(f"    {name:30}{v:>6.1f}%  {bar}{('  ← ' + use) if use else ''}")
    ex = next((r for r in parsed["runs"] if r.get("p800") and r.get("l600")), None)
    if ex:
        h = ex["header"] or {}
        print(f"\n  樣本：{h.get('track','?')} ({h.get('going','?')}) {h.get('date','?')} "
              f"{h.get('dist','?')}m {h.get('cls','')[:24]}")
        print(f"        名次 {ex['pos']}/{ex['field']}  輸距 {ex.get('margin')}L  "
              f"檔 {ex['barrier']}  負磅 {ex['weight']}kg  SP {ex.get('sp')}")
        print(f"        定位 1200m {ex.get('p1200') or '-'} → 800m {ex['p800']} "
              f"→ 400m {ex['p400']}   末段 600m {ex['l600']}s")
        for o in ex["opponents"]:
            print(f"        {o['ord']} {o['name']} ({o['jockey']} {o['wt']}kg)"
                  + (f" {o['mgn']}L" if o.get("mgn") else ""))
    return c


# ── 寫成現役 Formguide compatibility contract ─────────────────────────────
# 下游（inject_fact_anchors → Facts.md → engine）仍食歷史兼容文字 contract，
# 所以呢度要逐個欄位對返齊，唔可以自創格式。呢個係 schema compatibility，
# 唔代表 runtime 仍依賴舊網站。已核實嘅解析點：
#   ` starters:N`                 → 馬群大細（form_score 百分位化靠佢）
#   ` PF[L600 Delta: X ...]`      → 往績賽事末段環境（X 係**同基準嘅差值**）
#   `Nth@800m Nth@400m`           → 定位（settling position）
#   `(LY: 288:53-39-35)`          → 騎練去年 starts:1st-2nd-3rd
_POS_ORD = {"1st": 1, "2nd": 2, "3rd": 3}


def _ord_to_int(text):
    if not text:
        return None
    if text in _POS_ORD:
        return _POS_ORD[text]
    m = re.match(r"(\d+)", str(text))
    return int(m.group(1)) if m else None


def _l600_delta(raw_seconds, track, distance_m):
    """Sportsbet 畀 race-level 600m 秒數，轉成同場地標準嘅差值。

    用引擎自己嗰張標準表換算，咁 live 同重跑 archive 先係同一把尺。
    攞唔到標準就回 None —— 寧可唔寫，唔好寫個假 delta 落去。

    同一歷史場次嘅值會喺每匹 runner block 重覆；佢描述賽事末段環境，
    唔係該駒自己嘅個體 split。內部 key 為兼容舊 Logic 保留不變。
    """
    if raw_seconds is None or not track or not distance_m:
        return None
    try:
        # ⚠️ 一定要插 `scripts`（package 嘅**父目錄**），唔可以插
        # `au_racing_engine` 本身 —— 插住 package 目錄會令入面啲 module 變返
        # top-level，`from au_racing_engine.engine_core import ...` 就會
        # ModuleNotFoundError，而下面個 `except Exception: return None` 會靜靜
        # 吞咗，於是每一行往績都冇 PF token，pace_figure_score（排名 12.2% 權重）
        # 全場中性 60。2026-08-22 六個場次就係咁全空，而 WinningTime 有 54 個 ——
        # 原始資料齊全，只係基準查唔到。
        sys.path.insert(0, str(Path(__file__).resolve().parent
                               / "au_wong_choi_auto" / "scripts"))
        from au_racing_engine.engine_core import _lookup_standard_l600
    except Exception as exc:  # noqa: BLE001 — 抽取唔應該因為 import 死
        # ⚠️ 但**唔可以靜靜死**。2026-08-22：上面條 sys.path 插錯（指住 package
        # 目錄本身），呢個 except 每次都吞咗 ModuleNotFoundError，於是十個場次
        # 一個 PF token 都冇寫，`pace_figure_score`（排名 12.2% 權重）全場中性 60。
        # 抽取報「成功」、WinningTime 54 個齊全、冇任何一行錯 —— 完全靜。
        # import 失敗係 **code bug**，唔係資料條件，所以要嘈；查唔到基準（下面
        # `return None`）才係正常資料條件，嗰個照靜。
        global _L600_IMPORT_WARNED
        if not _L600_IMPORT_WARNED:
            _L600_IMPORT_WARNED = True
            print(f"⚠️  FATAL-ish: 攞唔到 L600 標準表（{type(exc).__name__}: {exc}）"
                  f" —— 今次抽取每一行往績都唔會有 PF token，pace_figure_score "
                  f"會全場中性。呢個係 code bug 唔係資料問題。", file=sys.stderr)
        return None
    std = _lookup_standard_l600(track, int(distance_m))
    if not std:
        return None
    return round(float(raw_seconds) - float(std), 3)


def run_date(run):
    """往績行嘅日期，正規化做 YYYY-MM-DD（攞唔到就回 ""）。

    Sportsbet 出 DD/MM/YYYY，下游 regex 要 YYYY-MM-DD。
    """
    d = ((run.get("header") or {}).get("date") or "").strip()
    m = re.fullmatch(r"(\d{2})/(\d{2})/(\d{4})", d)
    if not m:
        return d
    from datetime import date
    try:
        return date(int(m.group(3)), int(m.group(2)), int(m.group(1))).isoformat()
    except ValueError:
        return ""


def clean_run_track(track):
    """Apply the renderer’s trial and first-start venue cleanup."""
    track = RE_TRIAL.sub("", track or "").strip()
    return re.sub(r"^First\s*Start\s+", "", track, flags=re.I)


def run_line(run):
    """砌一條下游兼容嘅 Sportsbet 往績行。"""
    h = run.get("header") or {}
    # `Barrier Trial Apiam Bendigo` —— header regex 個 track group 會連前面
    # 嗰句 "Barrier Trial" 一齊食咗，落到賽事名度就變咗個唔存在嘅馬場。
    track = clean_run_track(h.get("track"))
    dist = h.get("dist")
    # `( Soft 5 )` 會抽成 `Soft 5`；寫成 `cond:Soft 5` 會令下游 `cond:\S+ \$` 對唔到、
    # 成條往績消失。統一寫 `Soft5`（同 `Good4` 現有寫法一致）。
    cond = re.sub(r"\s+", "", h.get("going") or "")
    # 下游 Formguide header 要
    #     `^場地 R\d+ YYYY-MM-DD \d+m cond:\S+ $獎金（缺值用 -）`
    # Sportsbet 出 DD/MM/YYYY，而且賽事獎金唔喺同一行。兩者任何一樣唔啱，
    # 成條往績行會被靜靜丟棄（Facts 會報「數據不足」而唔會報錯）。
    d = run_date(run)
    prize = str(run.get("prize", "")).strip().removeprefix("$").replace(",", "")
    if not prize.isdecimal():
        prize = "0" if run.get("is_trial") else "-"
    # 現有數據源寫 `Southside Cranbourne **(TRIAL)** R8 ...`，下游照住認。
    label = f"{track} {TRIAL_MARKER}" if run.get("is_trial") else track
    parts = [f"{label} R{h.get('race','?')} {d} {dist or '?'}m cond:{cond or 'None'} ${prize}"]
    parts.append(f"{(run.get('jockey') or '').strip()} ({run.get('barrier','?')})"
                 f" {run.get('weight','?')}kg")
    if run.get("sp"):
        parts.append(f"Flucs:$- ${run['sp']}")
    pos = []
    if run.get("p1200"):
        pos.append(f"{run['p1200']}@1200m")
    if run.get("p800"):
        pos.append(f"{run['p800']}@800m")
    if run.get("p400"):
        pos.append(f"{run['p400']}@400m")
    # `Nth@Settled` 一定要寫喺最後、同其他走位同一行 —— `inject_fact_anchors`
    # 用 `(\d+)\w+@Settled` 喺成個 race_block 度搵，而 PI = Settled − Finish。
    if run.get("settled"):
        pos.append(f"{run['settled']}@Settled")
    tail = " ".join(pos) + "."
    non_standard = bool(run.get("pos") is not None and int(run["pos"]) <= 0)
    if non_standard:
        tail += f" ResultStatus:NON_STANDARD SourceFinish:[{run.get('pos')}/{run.get('field')}]"
    if run.get("margin") and not non_standard:
        tail += f" margin:{run['margin']}L"
    if run.get("field"):
        tail += f" starters:{run['field']}"
    # ⚠️ 名次一定要寫落去。`Finished 4/8` 喺源頁面**每一條正式賽往績行都有**
    # （實測 7,069/7,069 = 100.0%），`RE_RUN` 亦一直正確 parse 咗
    # `run['pos']` —— 但呢個函數由來只寫 `starters:`，把名次靜靜丟掉。
    # 下游 `inject_fact_anchors` 於是只能由 `1-x, 2-y, 3-z` 上名行重建名次，
    # 而嗰行按定義唔會提到任何跑第 4 或以後嘅馬。後果（2026-08-22 量度，
    # 乾淨語料 2026-08-05 起）：
    #   * 18,394/27,932 計分 form 行（65.9%）名次變 `-`
    #   * `parse_float("- (-1.5L)")` 讀到 **-1.5**（輸距當名次），
    #     於 `_form_score` 嘅 `place <= 5` 一律 base 60，輸 0.3L 同 24L 一樣
    #   * `field_size` 由同一格 parse，所以馬匹數正規化只曾對上名場生效
    #   * PI（`settled - finish`）只有 19.1% 算得出，未上名嘅 0/22,846
    # 寫 `finish:N/M` 而唔係只寫 `N` —— 自帶馬匹數，令下游唔需要靠
    # `starters:` 同一格對齊，亦令舊 formguide（冇呢個 token）有清晰 fallback。
    if run.get("pos") and run.get("field") and not non_standard:
        tail += f" finish:{run['pos']}/{run['field']}"
    # Sportsbet historical headers already expose the exact race class (for
    # example ``F&M CL3-SW`` / ``BM64`` / ``HIGHWAY-C2``).  This used to die
    # here even though ``parse_race`` had parsed it successfully, leaving the
    # Facts layer with prize money as its only class proxy.  Preserve the raw
    # label as an explicitly delimited evidence token.  It is transport-only:
    # the production scorer does not consume it until a candidate passes the
    # model regression gate.
    source_class = re.sub(r"\s+", " ", str(h.get("cls") or "")).strip()
    if source_class:
        source_class = source_class.replace("[", "(").replace("]", ")")
        tail += f" RaceClass:[{source_class}]"
    # 呢個係同場 race-level winning time，唔係本駒 runner time。
    # 先完整 transport，交由 point-in-time 研究程式做 track/distance/going
    # normalization；絕對唔喺呢度直接當成個體速度加分。
    if run.get("winning_time"):
        tail += f" WinningTime:{run['winning_time']}"
    # 賽事 L600 原始秒數（速度重建 2a，2026-11-01）。之前只寫 `L600 Delta`（減咗標準表之後嘅差），
    # 標準一改歷史就錯，而且查唔到標準嘅場地成條數消失。原秒照存，標準可以隨時重算。
    if run.get("l600"):
        tail += f" RaceL600:{run['l600']}"
    delta = _l600_delta(run.get("l600"), track, dist)
    if delta is not None and not non_standard:
        # ⚠️ 個 key **一定要**係 `L600 Delta:`，唔係 `Last600:`。
        # `_pace_figure_score` 讀 `pf_aggregates['l600_delta_avg']`，而佢淨係由
        # `L600 Delta:` 嚟（engine_core `_parse_pf_token`）。`Last600:` 會去咗
        # `l600_time`，冇任何 leaf 讀 —— 所以寫錯 key 唔會報錯，只會令 L600 環境分
        # 全場中性 60。實測：2026-08-01 Flemington 九場，PF 寫咗 96% 嘅往績行，
        # 但 pace_figure_score 嘅 evidence 係 **0%**、SD 0.00。
        # 而且 Racenet PF 嘅 `Last600:` 係跑到「剩 600m」嗰刻嘅累積時間；
        # `Runner Time - Last600` 先係真正末段 600。Sportsbet `l600` 係嗰場
        # 賽事 race-level 末段 600 秒數；報告唔可以再話係本駒個體末段。
        # Source marker is part of the token contract.  Without it the engine
        # cannot distinguish Sportsbet's race-level sectional context from
        # Racenet's runner-level benchmark deltas after both are serialized to
        # the legacy `L600 Delta` key.
        tail += f" PF[Source: sportsbet_race_context L600 Delta: {delta}]"
    line = " ".join(parts) + " " + tail
    opp = {o['ord']: o for o in (run.get("opponents") or [])}
    def fmt(i):
        x = opp.get(("1st", "2nd", "3rd")[i])
        if not x:
            return f"{i+1}-"
        s = f"{i+1}-{x['name']} ({x['wt']}kg)"
        return s + (f" {x['mgn']}L" if x.get("mgn") else "")
    return line, ", ".join(fmt(i) for i in range(3))


_STAT_KEYS = ("Prizemoney", "Ave $", "Win Range", "Win", "Place", "Career", "12 months",
              "Jockey", "Turf", "Synthetic", "1st Up", "2nd Up", "3rd Up", "Distance",
              "Track", "Trk/Dist", "Firm", "Good", "Soft", "Heavy")


def parse_runner_blocks(html, *, include_runs=True):
    """逐匹馬嘅統計區塊。Sportsbet 用 label 行 + value 行交替，所以掃 label→下一個非空行。

    ⚠️ `Jockey` 呢個 key 喺呢度係**人馬配搭往績**（`5: 3-1-0` = 呢位騎師策騎過呢隻馬
    5 次、3 冠 1 亞），唔係騎師本人往績。佢正正係 `jockey_horse_fit_score` 缺嘅嘢。
    """
    txt = to_text(html)
    lines = [l for l in txt.splitlines()]
    ne = [(i, l) for i, l in enumerate(lines) if l.strip()]
    blocks, cur = [], None
    for k, (i, l) in enumerate(ne):
        # ⚠️ 馬名／檔位／`T` 係**各自一行**，唔係 "Name (barrier)" 一行；
        #    而且會有 HTML 註釋殘骸（`Silent Shares -->`）。實測靠一行 regex 會 0 命中。
        if (k + 2 < len(ne)
                and re.fullmatch(r"[A-Z][A-Za-z'’\-. ()]+", l) and not l.endswith("-->")
                and re.fullmatch(r"\(\d+\)", ne[k + 1][1])
                and ne[k + 2][1] == "T"):
            cur = {"name": l.strip(), "barrier": int(ne[k + 1][1].strip("()")),
                   "stats": {}, "profile": {}, "_start": i}
            # 負磅：`W` 標籤之後嗰行（例 `61.5kg`）。Racecard 要佢，
            # 唔攞就會寫成 `Weight: ?`。
            # ⚠️ `W` 係**分配負磅**，騎師減磅／超磅另寫喺 `J` 嗰行（`Tom Orr (a-1.5)`）。
            # 總覽表個騎師格只得 `( )`，所以一定要喺呢度攞。見 `parse_jockey_allowance`。
            for j in range(k + 3, min(k + 12, len(ne))):
                if ne[j][1] == "J" and j + 1 < len(ne) and "jockey_allowance_kg" not in cur:
                    cur["jockey_allowance_kg"] = parse_jockey_allowance(ne[j + 1][1])
                if ne[j][1] == "W" and j + 1 < len(ne) and re.fullmatch(r"[\d.]+kg", ne[j + 1][1]):
                    cur["stats"]["Weight"] = ne[j + 1][1]
                    break
            blocks.append(cur)
            continue
        if cur is not None and l in _STAT_KEYS and k + 1 < len(ne):
            cur["stats"].setdefault(l, ne[k + 1][1])
        if cur is not None:
            # Sportsbet 將血統／識別資料放喺 runner-stats 頭兩行，gear
            # 放喺 table 前面。以前 parser 只掃 record label，所以明明 raw
            # HTML 全部有齊，Formguide 仍然寫成空 `Sire: | Dam:`。
            # 同一行可以有多個 label，用 lookahead 分開，唔讓 Breeder
            # 食埋 Colours。
            for profile_match in re.finditer(
                r"(?P<label>Foaled|Sire|Dam|Breeder|Colours|Gear Changes):\s*"
                r"(?P<value>.*?)(?=\s+(?:Foaled|Sire|Dam|Breeder|Colours|Gear Changes):|$)",
                l,
                re.I,
            ):
                key = profile_match.group("label").lower().replace(" ", "_")
                value = profile_match.group("value").strip().rstrip(".")
                if value:
                    cur["profile"].setdefault(key, value)
            # 真實 HTML 通常將 `<strong>Gear Changes:</strong>` 同
            # `<span class="comment">...</span>` 分開兩行；`to_text` 會保留
            # 個 newline。label-only 行要明確食下一個 non-empty value。
            if (l.strip().lower() == "gear changes:" and k + 1 < len(ne)
                    and not re.match(r"^[A-Za-z ]+:\s*$", ne[k + 1][1])):
                cur["profile"].setdefault(
                    "gear_changes", ne[k + 1][1].strip().rstrip(".")
                )
        if cur is not None:
            cur["_end"] = i
        if cur is not None and "_start" not in cur:
            cur["_start"] = i
    # 往績要歸返俾對應嗰匹馬：用區塊嘅行號範圍切原文，再喺切片入面 parse
    full = "\n".join(lines)
    offsets, pos = [], 0
    for l in lines:
        offsets.append(pos)
        pos += len(l) + 1
    for b in blocks:
        if not include_runs:
            b["runs"] = []
            continue
        s = offsets[b.get("_start", 0)]
        e = offsets[min(b.get("_end", len(lines) - 1) + 1, len(lines) - 1)]
        # The runner slice only needs its history. Keep the same second
        # text normalization as parse_race, without parsing page metadata.
        history = full[s:e] if e > s else ""
        b["runs"] = _parse_flat_runs(history)
        # Keep dates even when an otherwise valid history row has no parseable
        # weight. They are evidence for the point-in-time safety check only.
        b["history_dates"] = []
        previous = 0
        for finished in re.finditer(r"Finished\s+-?\d+\s*/", history):
            dates = list(RE_HISTORY_DATE.finditer(history[max(previous, finished.start() - 260):finished.start()]))
            if dates:
                date = run_date({"header": dates[-1].groupdict()})
                if date:
                    b["history_dates"].append(date)
            previous = finished.start()
    return blocks


# ── Point-in-time 累積統計（EXP-20261015-04，L1 leak 4）────────────────────
# 表格頁嘅 Career / Last 10 / Track / Distance / Good / 12 months / J/H / Win% /
# Place% / Days 係「抓頁嗰刻」嘅累積數。賽前抓（live）= 賽前數，冇問題；賽後
# 抓（重抽舊場次、或者同日賽後重跑）就已經計埋 D 同之後嘅賽果。往績**行**一直有
# `run_date >= D` 閘，但呢批統計係原封抄 —— 所以重抽會靜靜咁餵答案。
#
# 歷史模式唔用頁面累積數，改由**已經過咗日期閘嘅往績行**重新計。代價要講清楚：
# 頁面最多 10 行往績（含試閘），所以 Career／Track／Distance… 係**下限**，唔係
# 全數；量度見 EXP-20261015-04「live divergence」。Prize／Ave $ 由往績行計唔到
# （行入面係賽事總獎金，唔係本駒所得），歷史模式寫 `-`。
_SPELL_DAYS = 63            # 兩仗正式賽相隔 ≥ 9 星期 = 新一個 preparation（live 語料擬合，見 EXP）
_GOING_FAMILIES = ("Firm", "Good", "Soft", "Heavy", "Synthetic")


def _norm_track(name):
    text = RE_TRIAL.sub("", _html.unescape(name or ""))
    text = re.sub(r"^First\s*Start\s+", "", text.strip(), flags=re.I)
    return re.sub(r"[^a-z]", "", text.lower())


def _norm_jockey(name):
    return _people_key(re.sub(r"\([^)]*\)", "", name or ""))


def _going_family(run):
    going = str((run.get("header") or {}).get("going") or "").strip()
    track = str((run.get("header") or {}).get("track") or "")
    if re.search(r"synthetic|poly|tapeta", going + " " + track, re.I):
        return "Synthetic"
    # `Soft5` 冇空格，舊寫法 split(" ") 會得 `Soft5`，歸唔到 Soft。只攞開頭嘅字母。
    word = re.match(r"[A-Za-z]*", going).group(0).title()
    return word if word in _GOING_FAMILIES else ""


def _run_pos(run):
    try:
        return int(str(run.get("pos") or "").strip())
    except ValueError:
        return None


def _record(rows):
    n = len(rows)
    w = s = t = 0
    for r in rows:
        p = _run_pos(r)
        w += p == 1
        s += p == 2
        t += p == 3
    return f"{n}: {w}-{s}-{t}"


def pit_runner_stats(runs, date_str, venue, distance, jockey, spell_days=None):
    """由已過日期閘嘅往績行重計累積統計（歷史模式用）。

    回 `(stats, overview)`：形狀同 `parse_runner_blocks()['stats']` 同
    `parse_overview()` 一樣，`write_meeting` 直接當頁面數用。
    """
    from datetime import date as _date, timedelta as _td

    spell = _SPELL_DAYS if spell_days is None else spell_days
    dated = []
    for r in runs or []:
        d = run_date(r)
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", d) and d < date_str:
            dated.append((d, r))
    dated.sort(key=lambda x: x[0])                     # 舊 → 新
    official = [(d, r) for d, r in dated if not r.get("is_trial")]
    rows = [r for _, r in official]
    venue_key = _norm_track(venue)
    try:
        dist = int(distance)
    except (TypeError, ValueError):
        dist = None

    def run_dist(r):
        try:
            return int(str((r.get("header") or {}).get("dist") or "").strip())
        except ValueError:
            return None

    same_track = [r for r in rows if venue_key and _norm_track((r.get("header") or {}).get("track")) == venue_key]
    same_dist = [r for r in rows if dist is not None and run_dist(r) == dist]
    D = _date.fromisoformat(date_str)
    year_ago = (D - _td(days=365)).isoformat()
    jkey = _norm_jockey(jockey)
    stats = {
        "Career": _record(rows),
        "Track": _record(same_track),
        "Distance": _record(same_dist),
        "Trk/Dist": _record([r for r in same_track if r in same_dist]),
        "12 months": _record([r for d, r in official if d >= year_ago]),
        "Jockey": _record([r for r in rows if jkey and _norm_jockey(r.get("jockey")) == jkey]),
        "Turf": _record([r for r in rows if _going_family(r) != "Synthetic"]),
    }
    for fam in _GOING_FAMILIES:
        stats[fam] = _record([r for r in rows if _going_family(r) == fam])
    # preparation：正式賽之間相隔 ≥ _SPELL_DAYS 就重新開始數
    ups = {1: [], 2: [], 3: []}
    stage, prev = 0, None
    for d, r in official:
        cur = _date.fromisoformat(d)
        stage = 1 if prev is None or (cur - prev).days >= spell else stage + 1
        prev = cur
        if stage in ups:
            ups[stage].append(r)
    stats["1st Up"], stats["2nd Up"], stats["3rd Up"] = (_record(ups[k]) for k in (1, 2, 3))
    win_d = sorted(run_dist(r) for r in rows if _run_pos(r) == 1 and run_dist(r))
    stats["Win Range"] = f"{win_d[0]}m - {win_d[-1]}m" if win_d else "-"
    stats["Prizemoney"] = "-"
    # Last 10（頁面叫 last6）：Sportsbet 格式 = 最後 6 個字元（含 `x`），右邊最新；
    # 名次 ≥10 寫 0；兩仗正式賽之間（同埋最後一仗到 D）休咗 ≥ spell 日就插 `x`
    # （下游 `parse_last10` 跳過 `x`）。
    chars, prev = [], None
    for d, r in official:
        cur = _date.fromisoformat(d)
        if prev is not None and (cur - prev).days >= spell:
            chars.append("x")
        prev = cur
        p = _run_pos(r)
        chars.append("0" if p is not None and p >= 10 else (str(p) if p and p > 0 else "0"))
    if prev is not None and (D - prev).days >= spell:
        chars.append("x")
    chars = chars[-6:]
    n = len(rows)
    w = sum(_run_pos(r) == 1 for r in rows)
    pl = sum(1 for r in rows if (_run_pos(r) or 99) <= 3)
    overview = {
        "career": stats["Career"].replace(": ", " : "),
        "win_pct": f"{round(w / n * 100)}%" if n else "0%",
        "place_pct": f"{round(pl / n * 100)}%" if n else "0%",
        "last6": "".join(chars) or "-",
        # 頁面 `Days` 只計正式賽（試閘唔計）：live 語料對照 official-only 吻合較高。
        "days": str((D - _date.fromisoformat(official[-1][0])).days) if official else "-",
        "ave_prize": "-",
    }
    return stats, overview


def _race_is_post_race_page(blocks, date_str):
    """頁面出現 D 當日或之後嘅往績行 = 賽後先抓 = 累積統計已經計埋 D。"""
    return any(d and d >= date_str for b in blocks or [] for d in b.get("history_dates", [])) or any(run_date(run) >= date_str
               for b in blocks or [] for run in (b.get("runs") or [])
               if run_date(run))


def _resolve_pit_mode(pit_mode, date_str):
    if pit_mode in ("live", "historical"):
        return pit_mode
    sys.path.insert(0, str(Path(__file__).resolve().parent / "au_wong_choi_auto" / "scripts"))
    from au_racing_engine import pit
    return "historical" if pit.is_historical(date_str) else "live"


def _sydney_today():
    from datetime import datetime
    from zoneinfo import ZoneInfo
    return datetime.now(ZoneInfo('Australia/Sydney')).date().isoformat()


def _parse_start_epoch(value):
    """Parse finite positive epoch seconds or a tz-aware ISO timestamp; fail closed."""
    if isinstance(value, bool):
        return None
    try:
        if isinstance(value, (int, float)):
            start = float(value)
            return start if 0 < start < float('inf') else None
        if isinstance(value, str):
            from datetime import datetime
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if parsed.tzinfo is None or parsed.utcoffset() is None:
                return None
            start = parsed.timestamp()
            return start if 0 < start < float('inf') else None
    except (TypeError, ValueError, OverflowError, OSError):
        return None
    return None


def write_meeting(races, out_dir, date_str, venue, verbose=True,
                  speedmaps=None, odds=None, pit_mode=None, record_first_seen=True):
    """寫下游兼容嘅 Sportsbet meeting 檔。`races` = [(race_no, parsed, blocks)]。

    格式**唔可以自創** —— 下游 `inject_fact_anchors` 同引擎逐行 regex 食佢。
    對照 `claw_racenet_scraper.py` 147–252 行。
    """
    out = Path(out_dir)
    # Existing extracts are immutable unless this specific race is confirmed future.
    protected = out.exists() and (list(out.glob('* Racecard.md')) or list(out.glob('* Formguide.md')))
    blocked = []
    if protected:
        try:
            starts = json.loads((out / 'Race_Start_Times.json').read_text())['races']
            if not isinstance(starts, dict):
                starts = {}
        except (OSError, ValueError, TypeError, KeyError):
            starts = {}
        safe = []
        for race_no, parsed, blocks in races:
            start = _parse_start_epoch(starts.get(str(race_no)))
            future = start is not None and time.time() < start
            if date_str < _sydney_today() or not future or _race_is_post_race_page(blocks, date_str):
                blocked.append(race_no)
            else:
                safe.append((race_no, parsed, blocks))
        races = safe
        if blocked:
            print(f"   ⚠️ 保留賽前檔，未確認未開跑: {blocked}")
        if not races:
            raise ValueError(f'{out.name}: refusing to overwrite existing pre-race files after start or without a reliable timetable')
    out.mkdir(parents=True, exist_ok=True)
    mm_dd = date_str[5:]
    idx = ["# AU Wong Choi Formguide Index\n", f"Meeting: {venue} {date_str}\n"]
    speedmaps = speedmaps or {}
    odds = odds or {}
    kept = dropped = ly_hit = ly_miss = 0
    # ⚠️ `_trainer_ly` / `_jockey_ly` 一直**有人讀、冇人寫** —— write_meeting 用
    # `st.get('_trainer_ly','-')`，但成個 repo 冇一個地方 set 佢，所以每匹馬都出
    # `(LY: -)`。引擎個 `(LY: N:w-p-s)` token 就係騎練往績嘅入口，冇咗佢
    # `jockey_score` 得 63%（現有源 99%）、`trainer_score` 51%。
    # 抓一千幾個個人頁但唔接呢條線，等於抓完擺喺度。
    try:
        import sb_people_stats
        _people_cache = sb_people_stats.load_cache()
    except Exception as exc:  # noqa: BLE001 — 攞唔到統計唔應該炸咗寫檔
        # ⚠️ 一定要出聲。呢個 except 曾經靜靜食咗一個 `ModuleNotFoundError:
        # wongchoi_paths`（claw 用 cwd=au_racing 跑，repo root 唔喺 sys.path），
        # 結果 `_people_cache` 空，1,064 個 `(LY:)` 全部寫成 `-`，而
        # jockey_score / trainer_score 照樣出數（有 fallback），所以錶面完全睇唔出。
        print(f"   ⚠️ 攞唔到騎練統計（{type(exc).__name__}: {exc}）—— "
              f"(LY:) 會全部空，jockey/trainer 評分會跌落 fallback")
        sb_people_stats, _people_cache = None, {}
    else:
        if not _people_cache:
            print("   ⚠️ 騎練統計 cache 係空 —— (LY:) 會全部空")
    # ── Point-in-time 模式（EXP-20261015-04）──────────────────────────────
    # 場次日期早過今日（悉尼）→ 成個 meeting 歷史；同日賽後重跑 → 頁面已經有
    # D 嘅往績行嗰幾場歷史。歷史場次：(1) 累積統計由往績行重計，(2) `(LY:)`
    # 用 D 之前最後一個騎練快照，冇就 `-`（中性）—— 唔准跌返 current cache。
    meeting_mode = _resolve_pit_mode(pit_mode, date_str)
    race_modes = {}
    for race_no, _p, blocks in races:
        post_race = pit_mode != "live" and _race_is_post_race_page(blocks, date_str)
        race_modes[race_no] = "historical" if (meeting_mode == "historical" or post_race) else "live"
    _people_as_of = {}
    if sb_people_stats is not None and "historical" in race_modes.values():
        keys = {f"{kind.lower()}|{pid}"
                for race_no, p, _b in races if race_modes[race_no] == "historical"
                for (kind, _k), pid in (p["meta"].get("people_by_name") or {}).items() if pid}
        try:
            _people_as_of = sb_people_stats.load_as_of(date_str, keys=keys, cache=_people_cache)
        except Exception as exc:  # noqa: BLE001 — 讀唔到快照 = 中性，唔係 current cache
            print(f"   ⚠️ 騎練快照讀唔到（{type(exc).__name__}: {exc}）—— 歷史場次 (LY:) 全部 `-`")
            _people_as_of = {}
    pit_races = sum(1 for m in race_modes.values() if m == "historical")
    updated = []
    for race_no, p, blocks in races:
        meta = p["meta"]
        historical = race_modes[race_no] == "historical"
        people_source = _people_as_of if historical else _people_cache
        sm = speedmaps.get(race_no) or {}
        # 賠率優先用頁面 parse 到嗰批（瀏覽器路徑），caller 傳入嘅做後備。
        page_odds = meta.get("odds") or {}
        od = {n: (v.get("Sportsbet-FixedWin"), v.get("Sportsbet-FixedPlace"))
              for n, v in page_odds.items()} or (odds.get(race_no) or {})
        cond = meta.get("track_condition", "Unknown")
        dist = meta.get("distance", "?")
        # ⚠️ 標題**一定要**係 `RACE N -- XXXm | class`（行首大寫 RACE）。
        # `inject_fact_anchors` 用 `^RACE\s+\d+\s*[—–-]\s*(\d{3,5})m` 抽路程，
        # 個 regex 只食**單個**破折號，所以 `RACE 4 -- 1410m`（兩個 hyphen）一樣唔得。
        hdr = f"RACE {race_no} — {dist}m"
        if meta.get("race_class"):
            hdr += f" | {meta['race_class']}"
        by_name = {b["name"].lower(): b for b in blocks}
        rc_path = out / f"{mm_dd} Race {race_no} Racecard.md"
        fg_path = out / f"{mm_dd} Race {race_no} Formguide.md"
        first_seen_runs = []
        kept_ratings = existing_ratings(rc_path)
        if protected:
            try:
                current = json.loads((out / 'Race_Start_Times.json').read_text())['races']
                start = _parse_start_epoch(current[str(race_no)]) if isinstance(current, dict) else None
                safe_now = start is not None and time.time() < start
            except (OSError, KeyError, TypeError, ValueError, OverflowError):
                safe_now = False
            if date_str < _sydney_today() or not safe_now or _race_is_post_race_page(blocks, date_str):
                blocked.append(race_no)
                continue
        updated.append((race_no, p, blocks))
        with open(rc_path, "w", encoding="utf-8") as f_rc, \
                io.StringIO() as f_fg:
            for f in (f_rc, f_fg):
                f.write(f"{hdr}\n")
                f.write(f"Track: {cond} | Weather: {meta.get('weather','Unknown')} "
                        f"| Rail: {meta.get('rail','')}\n{'='*60}\n")
            if meta.get("quote_epoch") is not None:
                f_fg.write(f"{QUOTE_TIME_HEADER}{meta['quote_epoch']}\n")
            for num in sorted(p["overview"]):
                ov = p["overview"][num]
                name = ov.get("name", "?")
                blk = by_name.get(name.lower(), {})
                st = blk.get("stats", {})
                if historical and not ov.get("scratched"):
                    pit_st, pit_ov = pit_runner_stats(
                        blk.get("runs", []), date_str, venue, dist, ov.get("jockey", ""))
                    # 負磅唔係累積統計（係今場分配），照用頁面數。
                    st = {**pit_st, "Weight": st.get("Weight", "?")}
                    ov = {**ov, **pit_ov}
                profile = blk.get("profile", {})
                bar = blk.get("barrier", "?")
                if ov.get("scratched"):
                    f_rc.write(f"{num}. {name} - status:Scratched\n")
                    f_fg.write(f"{num}. {name} - status:Scratched\n\n")
                    continue
                f_rc.write(f"{num}. {name} ({bar})\n")
                f_rc.write(f"Trainer: {ov.get('trainer','')} | Jockey: {ov.get('jockey','')} "
                           f"| Weight: {format_weight_field(st.get('Weight','?'), blk.get('jockey_allowance_kg'))} "
                           f"| Age: {ov.get('age_sex','')} "
                           f"| Rating: {rating_for_card(ov.get('rating', ''), kept_ratings.get(_rating_key(name)))}\n")
                f_rc.write(f"Career: {ov.get('career','')} | Win: {ov.get('win_pct','')} "
                           f"| Place: {ov.get('place_pct','')}\n")
                # 配備變更（2026-08-26）。同 `Silk:` 一樣擺喺 meta 區塊**之後** ——
                # `build_au_logic` 讀 `lines[index+1]` 再 `index += 2`，插喺馬名同
                # `Trainer:` 之間會令官方讓磅分靜靜消失（見下面 Silk 註）。
                # 只出報告，唔入排名：實測同 `form_score` 重複（EXP-20260826-07）。
                gc = (meta.get("gear_changes") or {}).get(name)
                if gc:
                    f_rc.write(f"Gear: {gc}\n")
                # ⚠️ `Silk:` 一定要寫喺 meta 區塊**之後**。`build_au_logic` 用
                # `lines[index+1]` 讀 meta 行然後 `index += 2` —— 插喺馬名同
                # `Trainer:` 之間會令成個 meta 行 parse 唔到，官方讓磅分靜靜咁
                # 消失（2026-08-05 實測：有綵衣嘅 4 個場次 rating 由 86% 跌到 40%，
                # 冇綵衣嘅 2 個正常）。dashboard 個 `parse_au_racecard_silks`
                # 只要求「馬名行之後、下一個馬名行之前」，所以擺呢度一樣讀得到。
                silk = (meta.get("silks") or {}).get(num)
                if silk:
                    f_rc.write(f"Silk: {silk}\n")
                f_rc.write("-" * 40 + "\n")
                f_fg.write(f"[{num}] {name} ({bar})\n")
                f_fg.write(
                    f"{ov.get('age_sex','')} | Sire: {profile.get('sire','')} "
                    f"| Dam: {profile.get('dam','')}\n"
                )
                f_fg.write(
                    f"Foaled: {profile.get('foaled','-')} | "
                    f"Breeder: {profile.get('breeder','-')} | "
                    f"Colours: {profile.get('colours','-')}\n"
                )
                # Gear 係賽前公開資料，但「任何 gear change = 加分」冇有
                # 能力根據。先用 Sportsbet-specific key 完整保留做 review，
                # 唔喂入現有 `Gear:` health-score regex，等過 canonical gate 先入分。
                if profile.get("gear_changes"):
                    f_fg.write(f"SportsbetGear: Changes: {profile['gear_changes']}\n")
                fixed = ov.get("fixed_win", "-")
                if fixed == "-" and (od.get(num) or (None,))[0]:
                    # HTTP 攞嘅頁冇 JS 填嘅賠率格 → 用攞頁嗰刻嘅 API 獨贏價，格式同瀏覽器格一樣。
                    # 排程嘅市場警號（`market_odds_from_formguide`）讀呢一行。
                    fixed = f"{float(od[num][0]):.2f}"
                f_fg.write(f"Flucs:$- ${fixed}\n")
                def _ly(kind, person_name):
                    nonlocal ly_hit, ly_miss
                    pid = _match_person(meta.get("people_by_name") or {}, kind,
                                        person_name)
                    entry = people_source.get(f"{kind.lower()}|{pid}") if pid else None
                    tok = (entry or {}).get("ly") or "-"
                    if tok != "-":
                        ly_hit += 1
                    else:
                        ly_miss += 1
                    return tok
                f_fg.write(f"T: {ov.get('trainer','')} (LY: {_ly('Trainer', ov.get('trainer',''))}) "
                           f"| J: {ov.get('jockey','')} (LY: {_ly('Jockey', ov.get('jockey',''))})\n\n")
                f_fg.write(f"{'Career:':<10} {st.get('Career','-'):<15} "
                           f"{'Sportsbet last6:':<16} {(ov.get('last6') or '-'):<7} (最多六個字元，含休賽符號 x) "
                           f"{'Prize:':<10} {st.get('Prizemoney','-'):<15}\n")
                f_fg.write(f"{'Win %:':<10} {ov.get('win_pct','-'):<15} "
                           f"{'Place %:':<10} {ov.get('place_pct','-'):<15} "
                           f"{'ROI:':<10} {'-':<15}\n\n")
                f_fg.write(f"{'Track:':<10} {st.get('Track','-'):<15} "
                           f"{'Distance:':<10} {st.get('Distance','-'):<15} "
                           f"{'Trk/Dist:':<10} {st.get('Trk/Dist','-'):<15}\n")
                f_fg.write(f"{'Firm:':<10} {st.get('Firm','-'):<15} "
                           f"{'Good:':<10} {st.get('Good','-'):<15} "
                           f"{'Soft:':<10} {st.get('Soft','-'):<15}\n")
                f_fg.write(f"{'Heavy:':<10} {st.get('Heavy','-'):<15} "
                           f"{'Synth:':<10} {st.get('Synthetic','-'):<15} "
                           f"{'Class:':<10} {'-':<15}\n\n")
                f_fg.write(f"{'1st Up:':<10} {st.get('1st Up','-'):<15} "
                           f"{'2nd Up:':<10} {st.get('2nd Up','-'):<15} "
                           f"{'3rd Up:':<10} {st.get('3rd Up','-'):<15}\n")
                f_fg.write(f"{'Season:':<10} {'-':<15} "
                           f"{'12 Month:':<10} {st.get('12 months','-'):<15} "
                           f"{'Fav:':<10} {'-':<15}\n")
                # Sportsbet 獨有／之前冇寫出嚟嘅欄位。純新增行，唔會撞到既有 regex。
                # `Days` = 距上仗日數（久休訊號）；`Ave $` = 平均獎金（班次代理）；
                # `J/H` = 人馬配搭往績（`jockey_horse_fit_score` 缺咗嘅嘢）。
                if not historical and meta.get("form_page_date"):
                    f_fg.write(f"Sportsbet 表格抓頁日: {meta['form_page_date']}\n")
                f_fg.write(f"{'Days:':<10} {ov.get('days','-') or '-':<15} "
                           f"{'Ave $:':<10} {ov.get('ave_prize','-'):<15} "
                           f"{'J/H:':<10} {st.get('Jockey','-'):<15}\n")
                f_fg.write(f"{'WinRange:':<10} {st.get('Win Range','-'):<15} "
                           f"{'Turf:':<10} {st.get('Turf','-'):<15} "
                           f"{'12moRec:':<10} {st.get('12 months','-'):<15}\n")
                # Sportsbet 獨有：官方預測定位序（Speedmap）同 win/place 賠率。
                # 兩樣都係新增行，唔會撞到既有 regex；暫時冇 leaf 讀，留住備用。
                w, pl = od.get(num, (None, None))
                f_fg.write(f"{'SpeedPos:':<10} {str(sm.get(num,'-')):<15} "
                           f"{'WinOdds:':<10} {str(w or '-'):<15} "
                           f"{'PlcOdds:':<10} {str(pl or '-'):<15}"
                           + (" SpeedPosSource: map_position_v1" if USE_OFFICIAL_SETTLE_FIX and num in sm else "")
                           + "\n\n")
                for run in blk.get("runs", []):
                    # ⚠️ 時點正確性 —— 呢個 filter 唔可以拆。Sportsbet 嘅表格頁係
                    # **賽後**先抓到，所以每匹馬嘅往績第一行就係我哋要預測嗰場，
                    # 連名次、負距、頭馬名同 600m 段速都齊。留住佢等於將答案餵返
                    # 落 form_score / L600 環境 / 賽績線 / 定位，backtest 會靚到假。
                    # 實測：2026-08-01 Flemington 520 條往績有 89 條（17.1%）
                    # 係當日或之後，而且係**最近一行**，即係近績加權最重嗰行。
                    if run_date(run) >= date_str:
                        dropped += 1
                        continue
                    a, b = run_line(run)
                    f_fg.write(a + "\n" + b + "\n")
                    f_fg.write("Video: \nNote: \nStewards: \n\n")
                    h = run.get("header") or {}
                    first_seen_runs.append((h.get("track"), run_date(run), h.get("race"),
                                            h.get("dist"), name, run.get("winning_time"),
                                            run.get("margin"), h.get("going"), h.get("cls")))
                    kept += 1
                f_fg.write("=" * 60 + "\n\n")
            formguide_content = f_fg.getvalue().encode("utf-8")
        fg_path.write_bytes(formguide_content)
        try:
            if record_first_seen:
                from au_formguide_first_seen import record_formguide
                record_formguide(fg_path, formguide_content, date_str, venue, race_no, first_seen_runs)
        except Exception as exc:  # noqa: BLE001 — recording must never stop extraction
            print(f"   ⚠️ Formguide 首見紀錄失敗 R{race_no}：{type(exc).__name__}: {exc}")
        idx.append(f"- Race {race_no}: {dist}m — {rc_path.name} / {fg_path.name}\n")
        if verbose:
            print(f"   ✅ R{race_no}: {len(p['overview'])} 匹 → {fg_path.name}")
    if not blocked:
        (out / f"{mm_dd} Formguide_Index.md").write_text("".join(idx), encoding="utf-8")
    if not blocked:
        (out / "Meeting_Summary.md").write_text(
        f"# {venue} {date_str}\n\n{len(races)} races extracted from Sportsbet.\n"
        f"Form runs kept: {kept}; dropped as on/after {date_str}: {dropped}\n"
        f"Jockey/trainer LY tokens filled: {ly_hit}; missing: {ly_miss}\n"
        f"Point-in-time mode: {meeting_mode}; races with page stats recomputed "
        f"from as-of rows and LY from pre-{date_str} snapshots: {pit_races}\n",
        encoding="utf-8")
    # Each batch describes prices observed on the same Sydney date. A retry
    # crossing midnight must not record yesterday's prices as today's.
    batches = {}
    for row in updated:
        quote_time = row[1]["meta"].get("quote_epoch")
        day = (datetime.fromtimestamp(quote_time, ZoneInfo("Australia/Sydney")).date().isoformat()
               if quote_time is not None else "undated")
        batches.setdefault(day, []).append(row)
    snap = sum(_write_odds_snapshot(batches[day], out, date_str, venue) for day in sorted(batches))
    if verbose:
        print(f"   往績行：保留 {kept}，因為喺 {date_str} 當日或之後而丟棄 {dropped}")
        if snap:
            print(f"   💰 賠率快照：{snap} 匹 → Odds.json")
        else:
            print("   💰 賠率：0 匹（賽後頁冇賠率；賽前頁要行瀏覽器）")
    if verbose and pit_races:
        print(f"   🕰️ PIT 歷史模式：{pit_races} 場累積統計由往績行重計、(LY:) 用 {date_str} 前快照")
    return {"kept": kept, "dropped": dropped, "ly_hit": ly_hit,
            "ly_miss": ly_miss, "odds": snap, "pit_mode": meeting_mode,
            "pit_races": pit_races, "updated_races": [r[0] for r in updated],
            "blocked_races": blocked}


def _write_odds_snapshot(races, out, date_str, venue, captured_at=None, oldest_page_at=None):
    """把賠率寫落 `Odds.json`（**追加快照**，唔覆蓋）。→ 今次寫咗幾多匹。

    ⚠️ **呢個檔唔入分析。** Kelvin 2026-08-04 講明賠率係做 dashboard 預填同
    將來策略用，唔做評分輸入。所以特登寫做一個獨立 JSON 而唔係塞入 Facts/
    Formguide 嘅評分路徑 —— 引擎讀 `*Facts.md` 同 Logic 嘅 `_data`，
    唔會掃呢個檔。`test_odds_capture.py` 有一條測試釘住呢件事。
    ⚠️ 而且：市場排序場內 AUC 0.7393 vs 我哋 0.6530，所以佢**一入分就會主導**
    ——「唔入分析」呢個決定要靠檔案位置守住，唔可以靠記性。

    ⚠️ **追加而唔覆蓋**：賠率會郁，一個時間點嘅快照對 dashboard 有用，
    但一連串快照先睇得出市場點變。每次抽取都加一個帶時間戳嘅快照。
    """
    import datetime
    import json as _json

    snap = {}
    field = {}
    topn = {}
    topn_at = {}
    paper_sources = {}
    for race_no, p, _blocks in races:
        od = (p["meta"].get("odds") or {})
        if od:
            snap[str(race_no)] = {str(n): v for n, v in sorted(od.items())}
        if p["meta"].get("paper_source") and od:
            paper_sources[str(race_no)] = p["meta"]["paper_source"]
        if p["meta"].get("topn") and p["meta"].get("topn_captured_at"):
            topn[str(race_no)] = p["meta"]["topn"]
            topn_at[str(race_no)] = p["meta"]["topn_captured_at"]
        status = p["meta"].get("sb_status")
        if status is not None:
            field[str(race_no)] = status
    if not snap:
        return 0
    path = out / "Odds.json"
    try:
        doc = _json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(doc, dict) or "snapshots" not in doc:
            raise ValueError
        if not isinstance(doc["snapshots"], list):
            raise ValueError("invalid odds snapshots")
    except (OSError, ValueError) as exc:
        # 抽取（冇傳 captured_at）照舊重建；朝早刷新遇到壞檔就唔准覆蓋。
        if captured_at is not None and not isinstance(exc, FileNotFoundError):
            raise
        doc = {"venue": venue, "date": date_str, "snapshots": []}
    observed = [p["meta"].get("quote_epoch") for _, p, _ in races if p["meta"].get("odds")]
    observed_at = None
    if captured_at is None and observed and all(t is not None for t in observed):
        observed_at = datetime.datetime.fromtimestamp(max(observed)).astimezone().isoformat(timespec="seconds")
        oldest_page_at = datetime.datetime.fromtimestamp(min(observed)).astimezone().isoformat(timespec="seconds")
    snapshot = {
        "captured_at": captured_at or observed_at or datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "races": snap,
    }
    if field:
        snapshot["field"] = field
    if paper_sources:
        snapshot["paper_sources"] = paper_sources
    if topn:
        snapshot["topn"] = topn
        snapshot["topn_captured_at"] = topn_at
    if oldest_page_at is not None:
        snapshot["oldest_page_at"] = oldest_page_at
    if captured_at is not None:
        # 讀者攞「最新一張」用：同一時間唔可以有兩張，場次少過上一張都唔准蓋住佢。
        olds = [o for o in doc["snapshots"] if isinstance(o, dict)]
        moment = lambda t: datetime.datetime.fromisoformat(str(t).replace("Z", "+00:00")).timestamp()
        if any(moment(o.get("captured_at")) == moment(captured_at) for o in olds):
            return 0
        if olds and not set(olds[-1].get("races") or {}) <= set(snap):
            raise ValueError("今次場次少過上一張快照，唔寫入")
    if observed_at and snapshot in doc["snapshots"]:
        return 0
    doc["snapshots"].append(snapshot)
    import tempfile
    temp_name = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=out, delete=False) as fh:
            temp_name = fh.name
            _json.dump(doc, fh, ensure_ascii=False, indent=1)
        os.replace(temp_name, path)
    finally:
        if temp_name and os.path.exists(temp_name):
            os.unlink(temp_name)
    return sum(len(v) for v in snap.values())


# B3（12-11）：舊 parse 將檔位當官方預計走位；新抽法讀 Speedmap data-position。只入顯示唔入分。env=0 退返舊行為。
USE_OFFICIAL_SETTLE_FIX = os.environ.get("USE_OFFICIAL_SETTLE_FIX", "1") != "0"

RE_SPEED = re.compile(r"^\s*(\d{1,2})\s*$")


def parse_speedmap(html):
    r"""`?view=Speedmap` → {馬號: 預測定位序}（**1 = 最前，貼欄／領放**）。

    ⚠️ 佢**唔係圖** —— 零 SVG/canvas，純 DOM 文字。`Finish post` 之後係一串
    `<馬號>. <馬名>` 同 `<行號>` 交替出現，行號 N…1，1 = 最貼 finish post。

    ⚠️⚠️ **版面有兩款，而舊版只識一款。**（2026-09-02 實測 836 個 cache 頁）

        數字先：  `13`  `3. Smokin' Romans`  `12`  `5. Freedom Rally` …
        馬先：    `3. Depth Of Character`  `10`  `5. Port Lockroy`  `9` …

    舊版寫死「數字先」（`(\d+)\s+(\d+)\.\s`），撞正「馬先」嗰款就會將**上一匹馬
    嘅行號**派畀下一匹，同時**靜靜丟咗第一匹**（即係預測跑最後嗰匹）。
    實測 463 個頁面係「馬先」款，另外 373 個兩種讀法都砌得出合法排列 ——
    全部 836 個頁面 parse 出嚟嘅 map 都同真值唔同。

    單元測試一直綠，因為 fixture 只寫咗「數字先」嗰款。

    順帶一提：呢個 bug 其實唔會扭轉**次序**（每匹都平移一格，相對排序不變），
    所以佢造成嘅唔係「方向錯」，而係「每場靜靜少咗最後嗰匹馬」。

    而家兩款都讀，再用「行號一定要係 1..N 嘅排列」做驗證閘：驗唔過就返空 dict，
    唔會交一個砌到似模似樣但係錯嘅 map 出去。
    """
    if USE_OFFICIAL_SETTLE_FIX:
        from bs4 import BeautifulSoup
        import math
        soup = BeautifulSoup(html, "html.parser")
        maps = soup.select(".formSpeedMapStyles")
        if len(maps) != 1:
            return {}
        positions = {}
        for runner in maps[0].select("li.speedRunner"):
            node = runner.select_one(".speedmapRunner.speedRun")
            if node is None:  # explicit missing prediction
                continue
            link = node.select_one("a.speedmapInter")
            match = re.match(r"\s*(\d{1,2})\.", link.get_text(" ", strip=True)) if link else None
            try:
                position = float(node["data-position"])
            except (KeyError, ValueError, TypeError):
                return {}
            if not match or not math.isfinite(position) or not 0 <= position <= 100:
                return {}
            num = int(match.group(1))
            if num in positions:
                return {}
            positions[num] = position
        # Both layouts measure from the barriers towards the finish post.
        return {num: 1 + sum(other > pos for other in positions.values())
                for num, pos in positions.items()}
    txt = to_text(html)
    i = txt.find("Finish post")
    if i < 0:
        return {}
    seg = txt[i + len("Finish post"):]
    for stop in ("Replay speed map", "Weather", "Track Details"):
        j = seg.find(stop)
        if j >= 0:
            seg = seg[:j]
    tokens = [line.strip() for line in seg.split("\n") if line.strip()]
    horse = re.compile(r"^(\d{1,2})\.\s")

    def pair(number_first):
        out = {}
        for a, b in zip(tokens, tokens[1:]):
            if number_first:
                m = horse.match(b)
                if a.isdigit() and m:
                    out.setdefault(int(m.group(1)), int(a))
            else:
                m = horse.match(a)
                if m and b.isdigit():
                    out.setdefault(int(m.group(1)), int(b))
        return out

    listed = {int(m.group(1)) for m in (horse.match(t) for t in tokens) if m}

    def score(candidate):
        """揀邊個讀法：行號唔可以撞，而且**每一匹列出嘅馬都要有行號**。

        唔硬性要求 1..N（完整頁面實測都係，但截斷嘅片段唔應該因此攞唔到嘢），
        不過「有馬冇號」同「撞號」兩樣都代表讀錯咗版面，寧願返空。
        """
        if not candidate:
            return None
        rows = list(candidate.values())
        if len(set(rows)) != len(rows):
            return None            # 撞行號 = 一定讀錯咗
        if len(candidate) != len(listed):
            return None            # 有馬冇行號 = 讀錯咗，唔好交半份
        is_permutation = sorted(rows) == list(range(1, len(candidate) + 1))
        return (is_permutation, len(candidate))

    best, best_score = {}, None
    for number_first in (False, True):
        candidate = pair(number_first)
        rank = score(candidate)
        if rank and (best_score is None or rank > best_score):
            best, best_score = candidate, rank
    return best


def fetch_odds(fetcher, event_id):
    """Sportsbet Markets API → {馬號: (winPrice, placePrice)}。

    ⚠️ 賠率**唔喺** sportsbetform 嘅 static HTML（嗰格係投注掣，價錢由 JS 填），
    所以一定要行呢個 API。

    ⚠️⚠️ **呢個函數由寫低嗰日起從未被呼叫過（2026-08-04 查證）。**
    全 repo 零個呼叫點，兩個 `write_meeting()` 呼叫都冇傳 `odds=`，
    所以每一行都寫 `WinOdds: -  PlcOdds: -`。而且個 `event_id` 參數
    **冇任何來源** —— 賽事頁上得個 sportsbetform 嘅 raceId（`data-event`），
    唔係 sportsbet.com.au 嘅 event id，所以就算想叫都接唔到。

    實測（2026-08-04，一場未跑嘅賽事）：
        瀏覽器      span.ppodds.fixed-win → 15.00 / 31.00 / 21.00
        curl_cffi   同一版，24 個 fixed-win container **全部空**
        parse_race  fixed_win 0/15 有值

    即係**過去同未來賽事都冇賠率**：賽後頁拆走咗，賽前頁靠 JS 填。
    要攞就要行瀏覽器（`sb_browser_bridge.py` 已經有），或者搵到 OddsAgent
    實際打嗰個 endpoint。`place` 賠率仲要多一步 —— `parse_race` 嘅 overview
    連讀都冇讀（欄位只有 `fixed_win`）。

    ⚠️ 值唔值得做：市場（SP 排序）場內 AUC **0.7393** vs 我哋 0.6530，
    所以賠率係目前為止最有價值嘅可加數據。但 2026-08-04 實測，任何有意義
    嘅市場權重都令我哋變成市場複述而唔係獨立分析 —— 見 `REFIT_PLAN.md`。
    """
    url = ("https://www.sportsbet.com.au/apigw/sportsbook-racing/Sportsbook/"
           f"Racing/Events/{event_id}/Markets")
    try:
        r = fetcher.session.get(url, timeout=30)
        data = r.json() if r.status_code == 200 else None
    except Exception:  # noqa: BLE001
        return {}
    out = {}

    def walk(o):
        if isinstance(o, dict):
            num = o.get("runnerNumber") or o.get("competitorNumber")
            if num and (o.get("winPrice") or o.get("placePrice")):
                out[int(num)] = (o.get("winPrice"), o.get("placePrice"))
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    walk(data or {})
    return out


# ── 賠率 ────────────────────────────────────────────────────────────────────
# `<span class="ppodds fixed-win" data-key="32526112-Sportsbet-FixedWin">15.00</span>`
# win 格喺 `td[data-number="01"]` 入面（有馬號），place 格喺另一個結構（冇馬號），
# 但兩者 `data-key` 共用同一個 runnerId，所以用 runnerId 對返馬號。
# 以 `<td>` 為範圍砌「market id → 馬號」對應表。⚠️ 唔可以要求 `<tr>` 包住 ——
# 真實頁面有，但測試 fixture 係裸 `<td>`，而且個站唔同 section 嘅表結構唔一致。
RE_ODD_ROW = re.compile(r"<td\b[^>]*\bdata-number=[^>]*>.*?</td>", re.I | re.S)
RE_ODD_NUM = re.compile(r'\bdata-number="(?P<num>\d+)"', re.I)
RE_ODD_SPAN = re.compile(r'<span(?P<attrs>[^>]*\bclass="[^"]*\bppodds\b[^"]*"[^>]*)>', re.I)

RE_ODD = re.compile(
    r'<span[^>]*class="ppodds[^"]*"[^>]*data-key="(?P<rid>\d+)-(?P<kind>[\w-]+)"[^>]*>'
    r'\s*(?P<val>[^<]*?)\s*</span>')
RE_ODD_TD = re.compile(
    r'<td[^>]*data-number="(?P<num>\d+)"[^>]*>.*?data-key="(?P<rid>\d+)-', re.S)


def parse_odds_html(html):
    """賽事頁 HTML → {馬號: {盤口: 賠率}}。

    ⚠️ **curl_cffi 攞到嘅係空格。** 啲數字由 `OddsAgent.min.js` 執行時填，
    所以呢個 parser 只有喺**瀏覽器攞返嚟嘅頁面**（經 `sb_browser_bridge.py`）
    先有嘢出。實測同一條 URL：瀏覽器 15.00/31.00/21.00，curl_cffi 24 個
    container 全部空。

    ⚠️ 賽後頁冇賠率（拆咗），所以呢個只對**未跑**嘅賽事有意義。
    """
    # ⚠️ 2026-08-05 修好。原本嘅架構（用 market id 做錨點）係對嘅，錯喺兩個
    # regex 細節，結果由頭到尾攞到 0 匹：
    #   1. 舊 regex 要求 `class="ppodds"` 出現喺 `data-key` **之前**，但實際屬性
    #      次序係 `data-event` → `data-key` → `data-decimals` → `class`（而且唔同
    #      section 嘅次序仲唔一樣）。
    #   2. 舊 regex 用 `(?P<val>[^<]*?)` 當賠率係 span 嘅直接文字，但實際係包喺
    #      `<a class="oc-table-link">21.00</a>` 裡面，`[^<]` 跨唔過個 tag。
    #      個 span 有 `data-odds="21"` —— 乾淨數字，比讀文字穩健。
    #
    # 錨點一定要用 **market id**（`data-key` 個 `-` 之前嗰截），唔可以用「最近一個
    # `<td data-number>`」：位置賠率同勝出賠率共用同一個 market id，但位置賠率嗰批
    # span 唔喺有 `data-number` 嘅表裡面（實測向後 3,000 字元都冇 data-number）。
    # 用 market id 兩批都接得返。
    num_by_mid = {}
    for row in RE_ODD_ROW.finditer(html):
        block = row.group(0)
        num_m = RE_ODD_NUM.search(block)
        if not num_m:
            continue
        num = int(num_m.group("num"))
        for span in RE_ODD_SPAN.finditer(block):
            mid = re.search(r'data-key="(?P<mid>\d+)-', span.group("attrs") or "")
            if mid:
                num_by_mid.setdefault(mid.group("mid"), num)

    out = {}
    for span in RE_ODD_SPAN.finditer(html):
        attrs = span.group("attrs") or ""
        key = re.search(r'data-key="(?P<mid>\d+)-(?P<kind>[\w-]+)"', attrs)
        if not key:
            continue
        num = num_by_mid.get(key.group("mid"))
        raw = re.search(r'data-odds="(?P<val>[^"]*)"', attrs)
        if raw:
            val = raw.group("val").strip()
        else:
            # 冇 `data-odds` 就讀 span 內嘅第一個數字（可能包喺 `<a>` 裡面）。
            # 兩種形狀都要食得：個站唔同 section 嘅 markup 唔一致，而且將來會變。
            tail = html[span.end():span.end() + 400]
            inner = tail.split("</span>", 1)[0]
            text = re.sub(r"<[^>]*>", "", inner).strip()
            val = text
        # 未開盤嗰陣係空字串或者 "W"/"P" 佔位字，唔係賠率
        if num is None or not re.fullmatch(r"\d+(?:\.\d+)?", val):
            continue
        out.setdefault(num, {})[key.group("kind")] = float(val)
    return out


def cached_page_data(cache_file):
    """一版已 cache 嘅賽事頁嘅賠率 → `{馬號: {盤口: 賠率}}`（同 `parse_odds_html` 一樣格式）。

    瀏覽器攞嘅頁有 JS 填好嘅賠率，直接 parse HTML；HTTP 攞嘅頁冇（raw HTML 永遠空），
    就讀 `sb_http_fetch` 喺攞頁嗰刻由 Sportsbet API 寫嘅 sidecar `<cache>.odds.json`。
    兩樣都冇 → `{}`（同以前瀏覽器冇填到賠率一樣）。
    """
    cache_file = Path(cache_file)
    try:
        odds = parse_odds_html(cache_file.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        odds = {}
    if odds:
        return odds, None
    return _api_odds_and_status(_odds_sidecar(cache_file))


# sidecar 喺 HTTP 抓頁「寫完 HTML 之後」先寫，所以正常一定唔早過 HTML。早過 = 舊回應嘅價
# （例如 19:00 HTTP 留低、22:30 改用 Chrome 抓新頁冇寫 sidecar），唔准配新頁。
# 容差只防同秒 mtime 精度（Astra 2026-12-21 第六輪 FIX）。
SIDECAR_STALE_SLACK_SECONDS = 2.0


def _odds_sidecar(cache_file):
    path = cold_file(Path(cache_file).with_suffix(".odds.json"), "sportsbetform")
    try:
        if path.stat().st_mtime + SIDECAR_STALE_SLACK_SECONDS < Path(cache_file).stat().st_mtime:
            return {}
        doc = json.loads(path.read_text(encoding="utf-8"))
        return doc if isinstance(doc, dict) else {}
    except (OSError, ValueError):
        return {}


def _api_odds_and_status(doc):
    try:
        odds = {int(k): dict(v) for k, v in (doc.get("odds") or {}).items()}
        status = ({"scratched": doc["scratched"], "runners": doc["runners"]}
                  if isinstance(doc.get("scratched"), list) and isinstance(doc.get("runners"), list) else None)
        return odds, status
    except (ValueError, AttributeError, TypeError):
        return {}, None


QUOTE_TIME_HEADER = "Sportsbet quote epoch: "


def cached_quote_epoch(cache_file, sidecar=None):
    if sidecar is None:
        return cache_file.stat().st_mtime
    if sidecar.get("captured_at"):
        value = sidecar["captured_at"]
        if not isinstance(value, str):
            raise ValueError("invalid sidecar quote time")
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    return cold_file(cache_file.with_suffix(".odds.json"), "sportsbetform").stat().st_mtime


def _date_cached_odds(meta, cache_file, sidecar=None):
    try:
        meta["quote_epoch"] = cached_quote_epoch(cache_file, sidecar)
    except (OSError, ValueError) as exc:
        print(f"   ⚠️ {cache_file.name} 賠率時間無法核實，略過報價：{exc}")
        meta["odds"] = {}
        meta.pop("paper_source", None)


def _attach_cached_markets(meta, cache_file):
    """The quote, scratch list and capture proof must belong to the same response."""
    sidecar = _odds_sidecar(cache_file)
    # parse_race already filled any browser prices from this exact HTML.
    browser_odds = bool(meta.get("odds"))
    if not browser_odds:
        odds, status = _api_odds_and_status(sidecar)
        meta["odds"] = odds
        if status is not None:
            meta["sb_status"] = status
        if (odds and sidecar.get("source") == "sportsbet_api_racecard"
                and isinstance(sidecar.get("paper_source"), dict)
                and {str(k): v for k, v in odds.items()} == sidecar.get("odds")):
            meta["paper_source"] = sidecar["paper_source"]
    if meta.get("odds"):
        _date_cached_odds(meta, cache_file, None if browser_odds else sidecar)
    if sidecar.get("topn") and sidecar.get("captured_at"):
        meta["topn"] = sidecar["topn"]
        meta["topn_captured_at"] = sidecar["captured_at"]


def cached_page_odds(cache_file):
    return cached_page_data(cache_file)[0]


def parse_date_index(html):
    """`/{YYYY-MM-DD}/` 嗰版 → {slug: {"meetingId", "races": [...]}}。

    **呢個就係歷史 meetingId 嘅索引**，之前以為冇。首頁「Previous Form Guides」
    嘅日曆 widget 就係行呢條路（`document.location = '/'+date+'/'`）。widget 本身
    設咗 `setStartDate(-14)`，但**個限制淨係喺 widget 度** —— 直接開 URL
    實測返到一年前（2025-08-02，23 個馬場、185 場）。

    每個馬場嘅 meetingId 由 puntcdn 檔名嚟：
        //puntcdn.com/form-guides-sportsbet/20260725_caulfield_445618.pdf
                                            ^日期      ^slug      ^meetingId
    同版仲有齊 `/{meetingId}/{raceId}/` 嘅賽事連結，所以 raceId 都唔使猜。

    ⚠️ **呢版 curl_cffi 攞唔到（403）**，同首頁一樣 —— CloudFront 淨係擋
    index/root，唔擋 `/{meetingId}/{raceId}/`。所以發現要行瀏覽器（每個日期
    一版），抽取先行 curl_cffi。呢個函數只做 parse，唔負責攞頁。
    已抽好嘅結果放喺 `data/sb_archive_meeting_ids.json`（94 個場次 / 836 場）。
    """
    out = {}
    for m in re.finditer(
            r"form-guides-sportsbet/(\d{8})_([a-z0-9_]+?)_(\d+)(?:_[A-Za-z]+)?\.pdf", html):
        out.setdefault(m.group(2), {"date": m.group(1), "meetingId": m.group(3),
                                    "races": []})
    by_mid = {v["meetingId"]: v for v in out.values()}
    for m in re.finditer(r'href="/(\d{5,7})/(\d{5,9})/"', html):
        entry = by_mid.get(m.group(1))
        if entry is not None and m.group(2) not in entry["races"]:
            entry["races"].append(m.group(2))
    for v in out.values():
        v["races"].sort()
    return out


def discover_meetings(fetcher, country="Australia"):
    """由 sportsbet.com.au 賽馬 API 攞今日賽事。

    ⚠️ 唔可以行 sportsbetform 首頁 —— 佢對 curl_cffi 403（CloudFront 只擋 root）。
    """
    url = ("https://www.sportsbet.com.au/apigw/sportsbook-racing/Sportsbook/Racing/"
           "NextEvents?racingFilters=HR_DOMESTIC&groupByFilters=true")
    try:
        r = fetcher.session.get(url, timeout=30)
        data = r.json() if r.status_code == 200 else None
    except Exception:  # noqa: BLE001
        return []
    if not data:
        return []
    found = []

    def walk(o):
        if isinstance(o, dict):
            if o.get("id") and o.get("competitionName") and o.get("raceNumber"):
                found.append(o)
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    walk(data)
    return [e for e in found if not country or e.get("country") == country]


def main():
    ap = argparse.ArgumentParser(description="Sportsbet AU 賽馬表格抓取")
    ap.add_argument("--race-url", help="完整賽事頁 URL")
    ap.add_argument("--meeting", help="meetingId")
    ap.add_argument("--race", help="raceId")
    ap.add_argument("--probe", action="store_true", help="只做覆蓋率量度，唔寫檔")
    ap.add_argument("--delay", type=float, default=DEFAULT_DELAY)
    ap.add_argument("--no-cache", action="store_true")
    ap.add_argument("--dump-text", help="把純文字寫去呢個路徑（debug 用）")
    ap.add_argument("--meeting-url", help="馬場首頁 URL（/{meetingId}/{raceId}/ 任何一場都得）")
    ap.add_argument("--races", help="逗號分隔嘅 raceId 清單")
    ap.add_argument("--out-dir", help="寫 Racecard/Formguide 落邊")
    ap.add_argument("--date", help="YYYY-MM-DD")
    ap.add_argument("--venue", help="馬場名")
    args = ap.parse_args()

    # 成個馬場模式
    if args.meeting_url and args.races and args.out_dir:
        f = SportsbetFormFetcher(delay=args.delay, use_cache=not args.no_cache)
        mid = re.search(r"/(\d+)/", args.meeting_url)
        mid = mid.group(1) if mid else args.meeting
        out = []
        speedmaps = {}
        for i, rid in enumerate(args.races.split(","), 1):
            base_url = f"{BASE}/{mid}/{rid.strip()}/"
            html = f.get(base_url)
            if not html:
                print(f"   ⚠️ R{i} 攞唔到，跳過")
                continue
            pr = parse_race(html)
            cache = f._cache_path(base_url)
            _attach_cached_markets(pr["meta"], cache)
            # Date the actual page version, including cache-only retries.
            from datetime import datetime
            from zoneinfo import ZoneInfo
            try:
                with cache.open(encoding="utf-8") as stream:
                    stamp = os.fstat(stream.fileno()).st_mtime
                    if stream.read() == html:
                        pr["meta"]["form_page_date"] = datetime.fromtimestamp(stamp, ZoneInfo("Australia/Sydney")).date().isoformat()
            except OSError:
                pass
            race_no = pr["meta"].get("race_number", i)
            out.append((race_no, pr, parse_runner_blocks(html)))
            # Expert Tips 存檔（2026-10-14）：賽前頁先有，賽後重抽就冇咗，以前
            # 從來冇寫低過，所以一直冇得量佢有冇資訊。**只存檔，唔入評分／
            # Racecard／Formguide**。只收賽前頁（見 sb_expert_tips docstring）。
            # 攞頁時間用 cache 檔 mtime。失敗非致命，同下面馬匹索引一樣。
            try:
                import sb_expert_tips
                if sb_expert_tips.capture(
                        html, cache_file=f._cache_path(base_url), source_url=base_url,
                        race_date=args.date, venue=args.venue, race_number=race_no,
                        names={k: v.get("name") for k, v in pr["overview"].items()}):
                    print(f"   💬 R{race_no} Expert Tips 已存檔")
            except Exception as exc:  # noqa: BLE001 — 存檔失敗唔應該炸咗抽取
                print(f"   ⚠️ Expert Tips 存檔略過（{type(exc).__name__}: {exc}）")
            # 官方預測定位序：**只由 cache 讀**，唔會多打請求。
            # `write_meeting()` 由來冇收過 `speedmaps=`，所以 11,356 行
            # `SpeedPos:` 全部係 `-`（2026-09-02 實測）。有 cache 就填返。
            sm_html = f.get_cached(base_url + "?view=Speedmap")
            if sm_html:
                sm = parse_speedmap(sm_html)
                if sm:
                    speedmaps[race_no] = sm
        if not out:
            print("❌ 一場都攞唔到")
            return 1
        if speedmaps:
            print(f"   🗺️ 官方 Speedmap：{len(speedmaps)}/{len(out)} 場由 cache 攞到")
        result = write_meeting(out, args.out_dir, args.date or "2026-01-01",
                      args.venue or (out[0][1]["meta"].get("venue") or "Unknown"),
                      speedmaps=speedmaps, record_first_seen=bool(args.date))
        print("AU_UPDATED_RACES=" + json.dumps(result["updated_races"]))
        out = [race for race in out if race[0] in result["updated_races"]]
        # 馬匹往績索引：抽取嘅副產品，賽績線靠佢查對手後續走勢。
        # 每個 runner block 已經帶埋成個往績清單，所以呢度**唔會多打一個請求**。
        try:
            import sb_horse_index
            stats = sb_horse_index.update([b for _, _, bl in out for b in bl])
            print(f"   📇 馬匹索引 +{stats['runs_added']} 條往績"
                  f"（共 {stats['index_size']:,} 匹）")
        except Exception as exc:  # noqa: BLE001 — 索引失敗唔應該炸咗抽取
            print(f"   ⚠️ 馬匹索引略過（{type(exc).__name__}: {exc}）")
        # 逐場攞新鮮騎練統計。ID 由賽事頁直接嚟，所以唔會撞錯人；
        # `sb_people_stats` 有 TTL cache，跑熟之後每場只補幾個。失敗非致命。
        try:
            import sb_people_stats
            ppl = [(k, pid, (pr["meta"].get("people_names") or {}).get((k, pid), ""))
                   for _, pr, _ in out
                   for k, pid in (pr["meta"].get("people") or [])]
            if ppl:
                # `cache_only` 一定要傳落去 —— `refresh()` 個 docstring 講得好白：
                # live 抽取階段 curl_cffi 會 403，於是呢個 refresh 靜靜咁失敗，
                # `(LY:)` 全部變 `-`，jockey/trainer 覆蓋率由 99%/95% 跌到 63%/51%。
                # 正路係抽取階段行瀏覽器把個人頁落 cache，呢度 cache-only 讀返。
                sb_people_stats.refresh(ppl, fetcher=f, cache_only=CACHE_ONLY)
        except Exception as exc:  # noqa: BLE001 — 統計攞唔到唔應該炸咗抽取
            print(f"   ⚠️ 騎練統計略過（{type(exc).__name__}: {exc}）")
        return 0

    if args.race_url:
        url = args.race_url
    elif args.meeting and args.race:
        url = f"{BASE}/{args.meeting}/{args.race}/"
    else:
        ap.error("要 --race-url 或者 --meeting + --race")

    f = SportsbetFormFetcher(delay=args.delay, use_cache=not args.no_cache)
    html = f.get(url)
    if not html:
        print("❌ 攞唔到頁面（可能撞咗 rate limit，隔陣再試）")
        return 1
    parsed = parse_race(html)
    if args.dump_text:
        Path(args.dump_text).write_text(parsed["text"], encoding="utf-8")
    probe(parsed, label=url)
    return 0


if __name__ == "__main__":
    sys.exit(main())
