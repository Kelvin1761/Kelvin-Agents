"""網球「過往賠率實力」（EXP-20270102-16 揀、-17 2024 單次確認過關）：試上線・forward 監察中（Kelvin D38、D39 批）。

- 做法：用球員「之前賽事」嘅賽前賠率反推實力 x（K=0.5，同研究版 run.Rating 逐位一樣），
  再同機器學習 A 嘅 logit 線性合併 z = a·z_A + b·x（冇截距），結果係正式勝率（賽局、盤數等衍生定價跟住用）。
  只喺 A 用咗嗰場先套用；揀注規則唔郁；全部紙上。
- 範圍（D39）：只限男子 ATP 主巡迴賽同大滿貫，見 `scope()`。挑戰賽、UNKNOWN、團體賽、資格賽、女子賽照用 A，reason 寫明。
- 今場賠率唔入模型：只用比賽日「嚴格早過」今場比賽日嘅場次，而且快照時間要早過決定時間 as_of；
  另外今場所屬成組編號（同一 Sportsbet event ID 串連、supersedes 串、同一對球員同賽事或者 14 日內改期）
  嘅價一律排走，唔理嗰個價掛喺邊個舊比賽日（上輪覆核甲 1：跨日改期會將今場首價當往績）。
- 價：一律經 `select/clean_price.clean_prematch_prices`（I137 乾淨賽前價）—— 每場第一個快照（MIN(id)）、
  要有開波時間、賽前、賠率合理、同原始頁面對得上先用；同一場幾個編號已串連成一場（`members`）。
  2026-10-10 之前來源 A/B 方向曾經有錯：clean_price 逐行用原始頁面（投注選項）核方向，
  證實調轉（flipped）、冇原始頁面（no_raw）、對唔上（identity／bad_price）嘅行一律剔走，唔會幫手反返轉；
  所以呢度唔使另外處理，冇法核方向嘅行本身已經唔用。
- key＝正式 player_id（跟 canonical_player_id 去到尾），唔用名，亦唔夾巡迴賽。**同研究版唔同**：研究版用
  (巡迴賽, 書價縮寫名)；正式庫約一半 fixture 嘅 tour 係 UNKNOWN、同一球員有 ATP／WTA 混標，夾 tour 會將同一個人
  拆做兩份實力（EXP-20270102-19 途中更正，433 場結果就係用呢個索引）。只計單打。
  被取代或者合併咗球員嘅 fixture：同比賽日、同一對正式球員只計一次（留最細快照編號）。
- 唔使賽果：退賽／未完賽照更新（同研究版一樣）。
- 係數：`resources/past_odds_coef.json`（EXP-20270102-19 記錄嘅 2023-04～2024-12 擬合，固定唔再調）；缺值／唔齊＝成個停用，照用 A。
- 開關：環境變數 TENNIS_PAST_ODDS，預設開；"0" = 退返 A。
- 只代表機率準咗少少，仍然輸市場；自己抓嘅價（EXP-19）未見改善。
"""
from __future__ import annotations

import bisect
import collections
import json
import math
import os
from datetime import date
from pathlib import Path

EXPERIMENT = "EXP-20270102-17"
SWITCH = "TENNIS_PAST_ODDS"
K = 0.5
MIN_PRIOR = 3
RESCHEDULE_DAYS = 14          # 同一對球員 14 日內再遇當係同一場改期，排走（寧可少計一場往績）
SAME_EVENT_DAYS = 60          # 同一對球員同 tournament_id：60 日內先當同一屆改期（一屆賽事連資格賽都唔夠一個月）
LABEL = "過往賠率實力・試上線・forward 監察中"
TOOLTIP = ("呢場正式勝率喺機器學習 A 之上加咗「過往賠率實力」（EXP-20270102-17）。只用喺男子 ATP 主巡迴賽同大滿貫；"
           "挑戰賽、團體賽、級別未明、資格賽、女子賽，同埋雙方未各有 3 場過往價嘅場次照用 A。"
           "2024 年歷史價 3,295 場每場 log-loss −0.0041 [−0.0079, −0.0007]；"
           "換用自己抓嘅 Sportsbet 價 433 場（八成幾係挑戰賽）未見改善（+0.012，分唔到）。"
           "只用球員之前賽事嘅賽前賠率，今場賠率唔入模型。仍然輸市場；全部紙上。"
           "600 場同 1,500 場檢查，比 A 差（95% CI 下界 >0）就撤回。")
COEF = Path(__file__).resolve().parent / "resources" / "past_odds_coef.json"

# D39 批准範圍：男子主巡迴賽（A 凍結編碼入面嘅級別名）。ATP 250／500 喺 A 編碼入面只代表資格賽，
# 正賽會編成 UNKNOWN（ml_inputs.frozen_level），所以要睇返原本賽事級別先分到，見 scope()。
TOUR_TIERS = frozenset({"ATP_1000", "ATP_FINALS", "GRAND_SLAM"})
# 女子 WTA 主巡迴賽喺 D39 批准範圍，但而家 A 對女子停用（ml_alone.WTA_STALE_SINCE，EXP-20270102-20），冇 A logit。
# 將來 A 對女子重開，唔可以自動連埋啟用：混合未喺「女子補返來源之後嘅 A」上面重驗過。重驗過先改呢個值。
WTA_ENABLED = False

_CACHE: dict = {}      # {(資料庫＋寫入版本, as_of 日): 已排好嘅賽事}；只留一個
_RATINGS: dict = {}    # {(資料庫＋寫入版本, as_of 日, 比賽日, 用到第幾個快照): Rating}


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
        return None, "擬合期或者來源未填"
    if coef.get("experiment") != EXPERIMENT:
        return None, "實驗編號唔啱"
    return coef, None


def active() -> bool:
    """開關開住、係數齊，而且 A 開住（監察、標籤、砌輸入用）：冇 A 就冇混合，唔使掃庫（覆核甲 6）。"""
    from tennis_wc.model import ml_alone
    return enabled() and ml_alone.active() and load()[0] is not None


def scope(ml_inputs, level, raw_round=None) -> str | None:
    """D39 範圍；None＝可以用，否則係照用 A 嘅原因。
    ml_inputs：A 嘅輸入（tour、tier 就係 A 正式用嗰套，ml_inputs.table_row 砌）；level：原本賽事級別（match_context.level）；
    raw_round：原始輪次（matches.round）。A 編碼只分 ATP 250／500 資格賽，大滿貫／1000 資格賽 tier 照寫 GRAND_SLAM／ATP_1000，
    所以資格賽要用 round_labels.draw_round 另外擋（EXP-17 只驗過正賽；覆核甲 2）。"""
    from tennis_wc.model.features.ml_inputs import ATP_QUALIFIER_TIERS
    from tennis_wc.model.features.round_labels import QUALIFYING_ROUNDS, draw_round

    inputs = ml_inputs if isinstance(ml_inputs, dict) else {}
    tour, tier = inputs.get("tour"), inputs.get("tier")
    raw = str(level or "").strip().upper()
    if raw_round is not None and draw_round(raw_round) in QUALIFYING_ROUNDS:
        return "資格賽：歷史確認只有正賽，照用 A"
    if tour == "WTA":
        # 就算 WTA_ENABLED 改咗都照擋：女子級別點樣對應 A 編碼要重驗時一齊定，唔好喺度估
        return ("女子賽：A 而家停用；將來 A 重開都要另外重驗混合先用，照用 A" if not WTA_ENABLED
                else "女子賽級別範圍未定義，照用 A")
    if tour != "ATP":
        return f"巡迴賽 {tour or 'UNKNOWN'} 唔喺批准範圍（只限 ATP），照用 A"
    if tier in TOUR_TIERS:
        return None
    if tier in ATP_QUALIFIER_TIERS:
        return "ATP 250／500 資格賽：歷史確認只有正賽，照用 A"
    if tier == "UNKNOWN" and raw in ATP_QUALIFIER_TIERS:
        return None                                   # A 編碼：ATP 250／500 正賽 = UNKNOWN
    return f"級別 {raw or tier or 'UNKNOWN'} 唔喺批准範圍（挑戰賽、團體賽、級別未明照用 A）"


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
    """games：[(比賽日, 次序, 球員 a, 球員 b, a 贏嘅去水機率)]（五欄）；只用比賽日嚴格早過 day 嘅場次。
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
    """快取 key：資料庫檔（記憶體資料庫用 conn 本身）＋最新快照／賽程編號：同日再入新價或者新賽程就重砌（覆核甲 5）。
    唔用 PRAGMA data_version／total_changes：每場可能開新連線，嗰兩個數只喺同一條連線內先比得，會令每場重掃。"""
    path = next((r[2] for r in conn.execute("PRAGMA database_list") if r[1] == "main"), "")
    top = conn.execute("SELECT (SELECT MAX(id) FROM odds_snapshots), (SELECT MAX(id) FROM matches)").fetchone()
    return (path or id(conn), *top)


def _games(conn) -> dict:
    """→ {"times": 快照時間, "games": [(快照時間, 比賽日, 快照編號, 正式 a, 正式 b, p, 同場編號, 賽事編號)],
          "by_member": {編號: [第幾場]}, "by_pair": {正式球員對: [第幾場]}, "chain": {編號: supersedes 串}}，按快照時間排。"""
    from tennis_wc.select.clean_price import _dt, clean_prematch_prices
    from tennis_wc.sources.confirmed_metadata import is_doubles_competition
    from tennis_wc.sources.identity import terminal_canonical_id

    prices, _ = clean_prematch_prices(conn, "1900-01-01")     # 全部歷史；截止喺 _rating 按比賽日同 as_of 做
    has_tournaments = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='tournaments'").fetchone()
    cols = {r[1] for r in conn.execute("PRAGMA table_info(matches)")}
    info = {r[0]: r for r in conn.execute(
        f"""SELECT m.id, m.match_date, m.player_a_id, m.player_b_id, pa.name, pb.name,
            {'t.name' if has_tournaments else 'NULL'}, {'m.tournament_id' if 'tournament_id' in cols else 'NULL'},
            {'m.supersedes_match_id' if 'supersedes_match_id' in cols else 'NULL'} FROM matches m
        JOIN players pa ON pa.id=m.player_a_id JOIN players pb ON pb.id=m.player_b_id
        {'LEFT JOIN tournaments t ON t.id=m.tournament_id' if has_tournaments else ''}""")}
    # supersedes 串：新舊 fixture 係同一場（改咗球員或者改期重開），任何方向都連埋
    chain: dict = {}
    for mid, row in info.items():
        if row[8] is not None:
            group = chain.get(mid, {mid}) | chain.get(row[8], {row[8]})
            for m in group:
                chain[m] = group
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
        _, day, a, b, a_name, b_name, event = row[:7]
        if is_doubles_competition(event) or "/" in str(a_name) or "/" in str(b_name):
            continue                                  # 單打先計
        ca, cb = who(a), who(b)
        if ca is None or cb is None or ca == cb:
            continue
        members = set(price.get("members") or (match_id,))
        for m in list(members):
            members |= chain.get(m, set())
        tours = {info[m][7] for m in members if m in info} - {None}
        key = (day, frozenset((ca, cb)))        # 被取代／合併嘅同一場只計一次
        if key in seen:                         # 重複嗰個嘅編號都要記低，排走今場先齊
            old = seen[key]
            members |= old[6]
            tours |= old[7]
            if old[2] < price["odds_id"]:               # 留舊價就連舊嘅球員次序一齊留，唔係會反轉機率（覆核甲 3）
                fetched, price, ca, cb = old[0], {"odds_id": old[2], "p_market": old[5]}, old[3], old[4]
        seen[key] = (fetched, day, price["odds_id"], ca, cb, price["p_market"], frozenset(members), frozenset(tours))
    games = sorted(seen.values(), key=lambda g: (g[0], g[2]))
    by_member, by_pair = collections.defaultdict(list), collections.defaultdict(list)
    for i, g in enumerate(games):
        for m in g[6]:
            by_member[m].append(i)
        by_pair[frozenset(g[3:5])].append(i)
    return {"times": [g[0] for g in games], "games": games, "by_member": by_member, "by_pair": by_pair, "chain": chain}


def _today(batch, day, match, pair) -> set:
    """今場所屬成組編號嘅價（第幾場）：同場編號／supersedes 串、同一對球員同賽事或者 14 日內。唔理舊比賽日。"""
    mid = match.get("id")
    ids = batch["chain"].get(mid, {mid}) if mid is not None else set()
    out = {i for m in ids for i in batch["by_member"].get(m, ())}
    tid, d = match.get("tournament_id"), date.fromisoformat(day)
    for i in batch["by_pair"].get(pair, ()):
        g = batch["games"][i]
        gap = abs((date.fromisoformat(str(g[1])[:10]) - d).days)
        # Sportsbet 賽事編號冇年份，跨年同站共用 tournament_id，所以同賽事都要喺同一屆窗口內先當改期（覆核甲 4）
        if (tid is not None and tid in g[7] and gap <= SAME_EVENT_DAYS) or gap <= RESCHEDULE_DAYS:
            out.add(i)
    return out


def _rating(conn, day: str, cut, match: dict, pair) -> tuple:
    """成批砌一次（同一資料庫、同一 as_of 日），之後按（比賽日、快照截止）快取。→ (Rating, 排走咗幾多個今場價)。"""
    base = (_db(conn), cut.date().isoformat())
    if base not in _CACHE:
        _CACHE.clear()
        _RATINGS.clear()
        _CACHE[base] = _games(conn)
    batch = _CACHE[base]
    games = batch["games"]
    k = bisect.bisect_left(batch["times"], cut)               # 快照時間嚴格早過決定時間
    drop = {i for i in _today(batch, day, match, pair) if i < k and games[i][1] < day}
    if drop:                                                  # 少見：今場價掛咗喺舊比賽日，呢場自己重播
        return replay([g[1:6] for i, g in enumerate(games[:k]) if i not in drop], day), len(drop)
    key = (*base, day, k)
    if key not in _RATINGS:
        _RATINGS[key] = replay([g[1:6] for g in games[:k]], day)
    return _RATINGS[key], 0


def inputs(conn, match, day, as_of) -> dict:
    """→ {"x", "n_a", "n_b", "reason", "dropped_today"}；x＝球員 A 減球員 B 實力。讀庫出錯寫原因，唔當 0。"""
    from tennis_wc.select.clean_price import _dt
    from tennis_wc.sources.identity import terminal_canonical_id

    out = {"x": None, "n_a": 0, "n_b": 0, "reason": None}
    cut = _dt(as_of)
    if cut is None:
        out["reason"] = f"決定時間唔明：{as_of!r}"
        return out
    try:
        day = str(day)[:10]
        a, b = (terminal_canonical_id(conn, match[k]) for k in ("player_a_id", "player_b_id"))
        rate, dropped = _rating(conn, day, cut, match, frozenset((a, b)))
    except Exception as exc:  # noqa: BLE001 - 一場讀唔到只退返 A，唔停 card
        out["reason"] = f"讀庫出錯：{type(exc).__name__}: {exc}"
        return out
    out.update(x=rate.t.get(a, 0.) - rate.t.get(b, 0.), n_a=rate.n[a], n_b=rate.n[b], dropped_today=dropped)
    return out


def apply(z_a, inputs, ml_inputs=None, level=None) -> dict:
    """z = a·z_A + b·x；係數齊、喺 D39 範圍、雙方各 ≥3 場先用，否則照 A 並寫明原因。"""
    base = 1 / (1 + math.exp(-z_a))
    info: dict = {"experiment": EXPERIMENT, "used": False, "probability": base, "reason": None, "x": None, "n": None}
    coef, why = load()
    if coef is None:
        info["reason"] = why
        return info
    why = scope(ml_inputs, level, inputs.get("round") if isinstance(inputs, dict) else None)
    if why:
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


def used_in(pricing_json) -> bool:
    """呢份定價（predictions.pricing_json）嘅正式勝率有冇用到混合；讀唔到當冇（標籤寧可唔出）。"""
    try:
        return bool((json.loads(pricing_json)["pricing"]["model"].get("past_odds") or {}).get("used"))
    except (TypeError, ValueError, KeyError, AttributeError):
        return False
