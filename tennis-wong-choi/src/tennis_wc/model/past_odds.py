"""網球「過往賠率實力分」（EXP-20270102-16 揀、-17 2024 單次確認過關）：試上線・forward 監察中（Kelvin D38 批）。

- 做法：用球員「之前賽事」嘅賽前賠率反推實力 x（K=0.5，同研究版 run.Rating 逐位一樣），
  再同機器學習 A 嘅 logit 線性合併 z = a·z_A + b·x（冇截距）。只喺 A 用咗嗰場先套用；揀注規則唔郁。
- 今場賠率唔入模型：只用比賽日「嚴格早過」今場比賽日嘅場次，而且快照時間要早過決定時間 as_of。
- 價：一律經 `select/clean_price.clean_prematch_prices`（I137 乾淨賽前價）—— 每場第一個快照（MIN(id)）、
  要有開波時間、賽前、賠率合理、同原始頁面對得上先用；同一場幾個編號已串連成一場。
  2026-10-10 之前來源 A/B 方向曾經有錯：clean_price 逐行用原始頁面（投注選項）核方向，
  證實調轉（flipped）、冇原始頁面（no_raw）、對唔上（identity／bad_price）嘅行一律剔走，唔會幫手反返轉；
  所以呢度唔使另外處理，冇法核方向嘅行本身已經唔用。
- key＝正式 player_id（跟 canonical_player_id 去到尾），唔用名，亦唔夾巡迴賽：正式庫好多 fixture 嘅 tour 係 UNKNOWN，
  夾埋會將同一個人拆做兩份實力。研究版夾 tour 只係因為佢用名做 key。只計單打。
  被取代（supersedes）或者合併咗球員嘅 fixture：同比賽日、同一對正式球員只計一次（留最細快照編號）。
- 唔使賽果：退賽／未完賽照更新（同研究版一樣）。
- 係數：`resources/past_odds_coef.json`（由總指揮跑 fit_live.py 填）；缺值／唔齊＝成個停用，照用 A。
- 開關：環境變數 TENNIS_PAST_ODDS，預設開；"0" = 退返 A。
- 只代表機率準咗少少，仍未贏市場；女子單獨未證實。
"""
from __future__ import annotations

import bisect
import collections
import json
import math
import os
from pathlib import Path

EXPERIMENT = "EXP-20270102-17"
SWITCH = "TENNIS_PAST_ODDS"
K = 0.5
MIN_PRIOR = 3
LABEL = "過往賠率實力・試上線・forward 監察中"
TOOLTIP = ("正式勝率喺機器學習 A 之上加「過往賠率實力」（EXP-20270102-16／-17）：2024 年 3,295 場每場 log-loss "
           "−0.0041 [−0.0079, −0.0007]。只用球員之前賽事嘅賽前賠率，今場賠率唔入模型；雙方未各有 3 場就照用 A。"
           "仍未贏市場；女子單獨未證實。600 場同 1,500 場檢查，比 A 差（95% CI 下界 >0）就撤回。")
COEF = Path(__file__).resolve().parent / "resources" / "past_odds_coef.json"

_CACHE: dict = {}      # {(資料庫, as_of 日): 已排好嘅賽事}；只留一個
_RATINGS: dict = {}    # {(資料庫, as_of 日, 比賽日, 用到第幾個快照): Rating}


def enabled() -> bool:
    return os.environ.get(SWITCH, "1").strip() != "0"


def _real(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def load() -> tuple[dict | None, str | None]:
    """(係數, None) 或 (None, 原因)；任何一格唔齊＝停用。"""
    try:
        coef = json.loads(COEF.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return None, f"係數檔讀唔到：{exc}"
    if not isinstance(coef, dict):
        return None, "係數檔格式唔啱"
    if not (_real(coef.get("a")) and _real(coef.get("b"))):
        return None, "未有係數（a／b 未填）"
    if coef.get("k") != K or isinstance(coef.get("k"), bool):
        return None, f"k 唔係 {K}"
    if coef.get("min_prior") != MIN_PRIOR or not isinstance(coef.get("min_prior"), int) or isinstance(coef.get("min_prior"), bool):
        return None, f"min_prior 唔係 {MIN_PRIOR}"
    rows = coef.get("rows")
    if not isinstance(rows, int) or isinstance(rows, bool) or rows <= 0:
        return None, "擬合場數未填"
    if not all(isinstance(coef.get(k), str) and coef[k].strip() for k in ("fit_from", "fit_to", "source_commit")):
        return None, "擬合期或者 commit 未填"
    if coef.get("experiment") != EXPERIMENT:
        return None, "實驗編號唔啱"
    return coef, None


def active() -> bool:
    """開關開住而且係數齊（標籤、監察用）。"""
    return enabled() and load()[0] is not None


# ---- 實力：數學同研究版 docs/experiments/patches/tennis_past_odds_20270102/run.py 一樣，只係 key 唔夾 tour ----

def logit(p):
    return math.log(p / (1 - p))


class Rating:
    def __init__(self, k):
        self.k, self.t, self.n = k, collections.defaultdict(float), collections.Counter()

    def day(self, games):                 # 同日全部用開日前實力，先計後改
        ch = collections.defaultdict(float)
        for a, b, p in games:
            e = self.k * (logit(p) - (self.t[a] - self.t[b])) / 2
            ch[a] += e
            ch[b] -= e
            self.n[a] += 1
            self.n[b] += 1
        for q, v in ch.items():
            self.t[q] += v


def replay(games, day) -> Rating:
    """games：[(比賽日, 次序, 球員 a, 球員 b, a 贏嘅去水機率)]；只用比賽日嚴格早過 day 嘅場次。
    同日按次序（快照編號）一齊計，同研究版 ratings_at 一樣先計後改。"""
    by = collections.defaultdict(list)
    for d, _, a, b, p in sorted((g for g in games if g[0] < day), key=lambda g: g[:2]):
        by[d].append((a, b, p))
    rate = Rating(K)
    for d in sorted(by):
        rate.day(by[d])
    return rate


# ---- 由資料庫砌 ----

def _db(conn):
    """快取 key：資料庫檔；記憶體資料庫用 conn 本身。"""
    path = next((r[2] for r in conn.execute("PRAGMA database_list") if r[1] == "main"), "")
    return path or id(conn)


def _games(conn) -> tuple[list, list]:
    """→ (快照時間列表, [(快照時間, 比賽日, 快照編號, 正式 a, 正式 b, p)])，按快照時間排。"""
    from tennis_wc.select.clean_price import _dt, clean_prematch_prices
    from tennis_wc.sources.confirmed_metadata import is_doubles_competition
    from tennis_wc.sources.identity import terminal_canonical_id

    prices, _ = clean_prematch_prices(conn, "1900-01-01")     # 全部歷史；截止喺 _rating 按比賽日同 as_of 做
    has_tournaments = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='tournaments'").fetchone()
    info = {r[0]: r for r in conn.execute(
        f"""SELECT m.id, m.match_date, m.player_a_id, m.player_b_id, pa.name, pb.name,
            {'t.name' if has_tournaments else 'NULL'} FROM matches m
        JOIN players pa ON pa.id=m.player_a_id JOIN players pb ON pb.id=m.player_b_id
        {'LEFT JOIN tournaments t ON t.id=m.tournament_id' if has_tournaments else ''}""")}
    canon: dict = {}

    def who(pid):
        if pid not in canon:
            canon[pid] = terminal_canonical_id(conn, pid)
        return canon[pid]

    seen: dict = {}
    for match_id, price in prices.items():
        row = info.get(match_id)
        fetched = _dt(price["fetched_at"])
        if row is None or fetched is None:
            continue
        _, day, a, b, a_name, b_name, event = row
        if is_doubles_competition(event) or "/" in str(a_name) or "/" in str(b_name):
            continue                                  # 單打先計
        ca, cb = who(a), who(b)
        if ca is None or cb is None or ca == cb:
            continue
        key = (day, frozenset((ca, cb)))        # 被取代／合併嘅同一場只計一次
        game = (fetched, day, price["odds_id"], ca, cb, price["p_market"])
        if key not in seen or game[2] < seen[key][2]:
            seen[key] = game
    out = sorted(seen.values(), key=lambda g: (g[0], g[2]))
    return [g[0] for g in out], out


def _rating(conn, day: str, cut) -> Rating:
    """成批砌一次（同一資料庫、同一 as_of 日），之後按（比賽日、快照截止）快取。"""
    base = (_db(conn), cut.date().isoformat())
    if base not in _CACHE:
        _CACHE.clear()
        _RATINGS.clear()
        _CACHE[base] = _games(conn)
    times, games = _CACHE[base]
    k = bisect.bisect_left(times, cut)               # 快照時間嚴格早過決定時間
    key = (*base, day, k)
    if key not in _RATINGS:
        _RATINGS[key] = replay([g[1:] for g in games[:k]], day)
    return _RATINGS[key]


def inputs(conn, match, day, as_of) -> dict:
    """→ {"x", "n_a", "n_b", "reason"}；x＝球員 A 減球員 B 實力。讀庫出錯寫原因，唔當 0。"""
    from tennis_wc.select.clean_price import _dt
    from tennis_wc.sources.identity import terminal_canonical_id

    out = {"x": None, "n_a": 0, "n_b": 0, "reason": None}
    cut = _dt(as_of)
    if cut is None:
        out["reason"] = f"決定時間唔明：{as_of!r}"
        return out
    try:
        day = str(day)[:10]
        rate = _rating(conn, day, cut)
        a, b = (terminal_canonical_id(conn, match[k]) for k in ("player_a_id", "player_b_id"))
    except Exception as exc:  # noqa: BLE001 - 一場讀唔到只退返 A，唔停 card
        out["reason"] = f"讀庫出錯：{type(exc).__name__}: {exc}"
        return out
    out.update(x=rate.t.get(a, 0.) - rate.t.get(b, 0.), n_a=rate.n[a], n_b=rate.n[b])
    return out


def apply(z_a, inputs) -> dict:
    """z = a·z_A + b·x；雙方各 ≥3 場而且係數齊先用，否則照 A 並寫明原因。"""
    base = 1 / (1 + math.exp(-z_a))
    info: dict = {"experiment": EXPERIMENT, "used": False, "probability": base, "reason": None, "x": None, "n": None}
    coef, why = load()
    if coef is None:
        info["reason"] = why
        return info
    if not isinstance(inputs, dict):
        info["reason"] = "未砌輸入"
        return info
    if inputs.get("reason"):
        info["reason"] = inputs["reason"]
        return info
    x, n_a, n_b = inputs.get("x"), inputs.get("n_a"), inputs.get("n_b")
    if not (_real(x) and isinstance(n_a, int) and isinstance(n_b, int)):
        info["reason"] = "輸入唔齊"
        return info
    info.update(x=x, n=min(n_a, n_b))
    if info["n"] < coef["min_prior"]:
        info["reason"] = f"過往有價場數唔夠（{n_a}／{n_b}，要各 ≥{coef['min_prior']}）"
        return info
    z = coef["a"] * z_a + coef["b"] * x
    if not math.isfinite(z):
        info["reason"] = "計唔到：結果唔係有限數"
        return info
    info.update(used=True, probability=1 / (1 + math.exp(-z)), logit=z, a=coef["a"], b=coef["b"])
    return info
