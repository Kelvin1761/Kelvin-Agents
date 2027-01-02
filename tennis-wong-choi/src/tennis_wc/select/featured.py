"""精選 (featured picks): one qualifying bet per match, frozen on the first pass.

Pre-registered 2026-11-05 (docs/plans/2026-11-05-tennis-strategy-and-rebuild-plan.md
section C, EXP-20261105-10). Do not change the rule after looking at results:
a new rule is a new forward arm.

Why one per match: on 264 point-in-time matches that carried several value
props, the highest-edge bet beat the rest of the same match by +15.1pp
[+4.2, +25.9]; the extra bets were mostly the same player's handicap ladder.
Why not "top ten by confidence": ranking the day by model probability picked
the shortest prices and was the worst ordering measured (-16.4%).

A pick is frozen at the price and moment it is first sent. Later passes (23:00
and the 09:00 backup) may only ADD picks for matches not yet featured and not
yet started. K253 has no daily cap from the 2026-12-29 card onward.

Evidence capture landed on 2026-12-04 (some 2026-12-03 picks already
have it); earlier picks can have NULL frozen_evidence_json. Never backfill it: later data cannot recreate first-send evidence.
"""
from __future__ import annotations

import math
import json
import random
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from tennis_wc.model import match

def frozen_market_probability(evidence_json):
    """Return the market probability sealed with the pick, never a later price."""
    try:
        value = json.loads(evidence_json or "{}")["prop"]["market_prob_fair"]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        value = float(value)
        return value if math.isfinite(value) and 0 <= value <= 1 else None
    except (ValueError, TypeError, KeyError, OverflowError):
        return None


# Score-settled families only (Kelvin 2026-11-05). Aces, double faults, match
# aces and exact set score are paused: thin samples, and stat-settled.
FAMILIES = frozenset({
    "player_game_handicap",
    "first_set_winner",
    "player_win_a_set",
    "player_first_set_game_handicap",
    "player_set_handicap",
    "player_total_games",
})
MAX_PER_DAY = 10   # 只限 K253 之前嘅日子同舊規則對照 arm；新規則冇每日上限（daily_cap）

# Forward test (section D of the plan). It starts with the first pick ever written
# to featured_picks; replays are never written there.
FORWARD_FIRST_VERDICT = 250
FORWARD_FINAL_VERDICT = 600
BOOTSTRAP_DRAWS = 4000
BOOTSTRAP_SEED = 20260826

SCHEMA = """
CREATE TABLE IF NOT EXISTS featured_picks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    prop_id INTEGER NOT NULL UNIQUE,
    match_id INTEGER NOT NULL UNIQUE,
    match_date TEXT NOT NULL,
    rank INTEGER NOT NULL,
    run_label TEXT NOT NULL,
    market_key TEXT NOT NULL,
    selection TEXT NOT NULL,
    match_label TEXT,
    feed_market_name TEXT,
    feed_selection_name TEXT,
    start_time_utc TEXT NOT NULL,
    odds REAL NOT NULL,
    edge REAL,
    ev REAL,
    model_prob REAL,
    featured_at TEXT NOT NULL
)
"""


# 每次 live 精選 pass 跑完（包括零注）寫一行：配對對照要區分「跑完但零注」同「根本冇跑／冇紀錄」（EXP-20261130-01）。
RUN_LOG_SCHEMA = """
CREATE TABLE IF NOT EXISTS featured_run_log (
    match_date TEXT NOT NULL,
    run_label TEXT NOT NULL,
    run_id TEXT NOT NULL,
    ran_at TEXT NOT NULL,
    PRIMARY KEY (match_date, run_label, run_id)
)
"""


def ensure_schema(conn) -> None:
    conn.execute(SCHEMA)
    if "run_id" not in {r[1] for r in conn.execute("PRAGMA table_info(featured_picks)")}:
        conn.execute("ALTER TABLE featured_picks ADD COLUMN run_id TEXT")
    if "frozen_evidence_json" not in {r[1] for r in conn.execute("PRAGMA table_info(featured_picks)")}:
        conn.execute("ALTER TABLE featured_picks ADD COLUMN frozen_evidence_json TEXT")
    if "rule" not in {r[1] for r in conn.execute("PRAGMA table_info(featured_picks)")}:
        conn.execute("ALTER TABLE featured_picks ADD COLUMN rule TEXT NOT NULL DEFAULT 'legacy-unversioned'")
    cols = [r[1] for r in conn.execute("PRAGMA table_info(featured_run_log)").fetchall()]
    if cols and "run_id" not in cols:
        conn.execute("DROP TABLE featured_run_log")  # 未上線嘅第一版 run log（冇 run_id），重建
    conn.execute(RUN_LOG_SCHEMA)
    conn.execute("CREATE TABLE IF NOT EXISTS featured_rule_runs (run_id TEXT PRIMARY KEY, rule TEXT NOT NULL)")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_featured_picks_date ON featured_picks(match_date)"
    )


def _utc(value) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else None


def _iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


@dataclass(frozen=True)
class Candidate:
    prop_id: int
    match_id: int
    market_key: str
    selection: str
    match_label: str
    start_time_utc: str
    odds: float
    edge: float
    ev: float
    model_prob: float | None
    feed_market_name: str = ""
    feed_selection_name: str = ""
    frozen_evidence_json: str | None = None


def _sort_key(c: Candidate) -> tuple:
    # Tie-break order agreed 2026-11-05: edge, then EV, then price.
    return (c.edge, c.ev, c.odds)


def choose(candidates: list[Candidate], already_featured_matches: set[int],
           slots_left: int | None) -> list[Candidate]:
    """Pure rule: best bet per new match, best matches first, within the cap (None = no cap)."""
    if slots_left is not None and slots_left <= 0:
        return []
    best: dict[int, Candidate] = {}
    for c in candidates:
        if c.match_id in already_featured_matches:
            continue
        current = best.get(c.match_id)
        if current is None or _sort_key(c) > _sort_key(current):
            best[c.match_id] = c
    ranked = sorted(best.values(), key=_sort_key, reverse=True)
    return ranked[:slots_left]


def relisted_match_ids(conn, match_ids) -> dict[int, set[int]]:
    """莊家換咗賽事編號重新上架嘅同一場：同一對球員、賽日相差唔過一日嘅其他 match id（I589）。"""
    found: dict[int, set[int]] = {}
    for match_id in {int(m) for m in match_ids}:
        found[match_id] = {int(r[0]) for r in conn.execute(
            """SELECT other.id FROM matches this JOIN matches other ON other.id <> this.id
               AND other.match_date BETWEEN date(this.match_date, '-1 day') AND date(this.match_date, '+1 day')
               AND ((other.player_a_id = this.player_a_id AND other.player_b_id = this.player_b_id)
                 OR (other.player_a_id = this.player_b_id AND other.player_b_id = this.player_a_id))
               WHERE this.id = ?""", (match_id,))}
    return found


def one_listing_per_fixture(conn, pool: list[Candidate], taken: set[int]) -> list[Candidate]:
    """同一場兩個編號只計一注：已揀過就唔再揀；同一轉兩個都喺度就用最新嗰個編號。"""
    relisted = relisted_match_ids(conn, {c.match_id for c in pool})
    in_pool = set(relisted)
    return [c for c in pool if not relisted[c.match_id] & taken
            and not any(other > c.match_id for other in relisted[c.match_id] & in_pool)]


MIN_DATA_QUALITY = 0.65

# Kelvin 2026-12-01：照發精選，但講清楚（EXP-20261201-04／-09）：引擎自己按市場擬合嘅模型權重近期 ≈ 0，
# 即係模型對市場未有證據有額外資訊；精選用原始模型 edge 揀，edge 可能主要係模型偏差。Dashboard 同一句。
MODEL_EDGE_NOTICE = "⚠️ 模型對市場未有證據有優勢（系統校準權重 ≈ 0），精選 edge 可能係模型偏差；紙上測試中。"

# 數據完整度門檻（Kelvin 2026-11-30，live；EXP-20261130-01）：兩位球員嘅發球 profile 都要「可用」先可以上精選。
# 「可用」只用引擎自己嘅定義（serve.MIN_SAMPLES 場、有 hold_rate），唔另立門檻。WTA 125／ITF 冇免費逐場發球數據，
# 自然被排除。冇門檻嘅舊規則由 featured_shadow 嘅 `no_data_gate` arm 紙上追蹤。
DATA_GATE_SINCE = "2026-12-01"
ODDS_CAP_SINCE = "2026-12-14"
ODDS_CAP = 3.0
ODDS_CAP_VERDICT = 300
PRE_MAX20_RULE = "featured-cap3-v1"
MAX20_RULE = "featured-cap3-max20-v1"
# 實力分換新版 = 揀注輸入變咗，當新規則由零計，唔同舊序列混（EXP-20261224-38）。
ELO2_RULE = "featured-elo2-cap3-max20-v1"
# K253 第 2 點（Kelvin 2026-12-28 批）：唯一揀注規則 = 數據完整度（candidates）＋只做巡迴賽／WTA125／挑戰賽
# ＋賠率 <3＋差距 ≤20pp（rule_pool）＋一場一注（choose），合資格就全部出：Kelvin 2026-12-28 開始收數之前取消每日 10 注上限（K256）。其餘門檻數值冇改。
# 新規則名、由零計；實力分退回舊版 = 輸入唔同，另一條序列。舊帳、已封存注唔改。
K253_SINCE = "2026-12-29"
K253_RULE = "featured-k253-v1"
K253_ELO1_RULE = "featured-k253-elo1-v1"
K253_RULES = (K253_RULE, K253_ELO1_RULE)
K253_FORWARD_TARGET = 250
K253_FORWARD_KEY = f"{K253_RULE}:{K253_FORWARD_TARGET}"
MAX20_RULES = (MAX20_RULE, ELO2_RULE, *K253_RULES)
RULE = K253_RULE if match.ELO_VERSION == "v2" else K253_ELO1_RULE
# 由零計嘅序列（主卡顯示「由零計」嗰行）；值 = 顯示名。
ZERO_BASED_RULES = {ELO2_RULE: "換新版之後", K253_RULE: "新揀注規則（K253）", K253_ELO1_RULE: "新揀注規則（K253）"}
V2_PRICED_RULES = (ELO2_RULE, K253_RULE)   # 呢啲規則只收實力分新版定嘅價


def max20_active() -> bool:
    return RULE in MAX20_RULES


def count_label(n: int, match_date: str) -> str:
    cap = daily_cap(match_date)
    return f"{n} 注" if cap is None else f"{n}／{cap} 注"


def rule_for_date(match_date: str) -> str:
    if RULE in K253_RULES and match_date < K253_SINCE:
        return ELO2_RULE if RULE == K253_RULE else MAX20_RULE
    return RULE


def daily_cap(match_date: str) -> int | None:
    """每日最多幾多注；None = 冇上限（K253 規則，K256）。"""
    return None if rule_for_date(match_date) in K253_RULES else MAX_PER_DAY


MAX_DISAGREEMENT = 0.20
# 過渡日：2026-12-01 嘅 live 精選喺 11-30 21:37（悉尼）已凍結，當時 no_data_gate arm 未上線（第一輪 shadow 要到 23:41），
# 所以嗰日冇配對對照。已凍結選注保留；嗰日剔出門檻比較，亦唔入舊規則序列（除非可核實係舊規則原輪次凍結）。
TRANSITION_DAYS = frozenset({"2026-12-01"})
# 過渡日舊規則原輪次（run_label ＋ 該輪凍結時刻，同一輪嘅注共用同一個 featured_at）：12-01 嗰日只有 11-30 悉尼 21:37:47 嗰輪
# （label "21:00"，5 注）係門檻上線前凍結；23:00／09:00 補揀已經係門檻後 live（23:41:09 嗰注），唔入舊規則序列。
# 用輪次身份而唔係時間截止：同一個 label 之後重跑（featured_at 唔同）亦唔入。
TRANSITION_OLD_RULE_PASS = {"2026-12-01": ("21:00", "2026-11-30T10:37:47Z")}


def data_complete(evidence_json, player_ids) -> bool:
    """賽前定價證據入面，指定兩位球員嘅 serve profile 都達到引擎「可用」標準。

    所有玩法一律要求（定價時每場必寫雙方 profile，唔依賴同場其他盤口）。畸形證據（包括 1e999、list、NaN）→ False，
    只淘汰當前候選，唔拋錯。
    """
    from tennis_wc.model.serve import profile_dict_usable
    from tennis_wc.store.evidence import read_evidence

    try:
        evidence = read_evidence(evidence_json)
        if not isinstance(evidence, dict):
            return False
        profiles_root = evidence.get("profiles")
        profiles = profiles_root.get("serve_return") if isinstance(profiles_root, dict) else None
        if not isinstance(profiles, dict):
            return False
        ids = [str(i) for i in player_ids if i is not None]
        if len(ids) != 2:
            return False
        return all(profile_dict_usable(profiles.get(pid)) for pid in ids)
    except (TypeError, ValueError, AttributeError, OverflowError):
        return False


def _quality(value) -> float:
    try:
        quality = float(value)
    except (TypeError, ValueError):
        return 0.0
    if quality > 1.0:
        quality /= 100.0
    return max(0.0, min(1.0, quality))


def meets_formal_profile(market_key, probability_raw, probability_blended, odds, data_quality, edge, ev) -> bool:
    """Inside the family's odds band and probability floor, quality >= 0.65, edge and EV > 0."""
    from tennis_wc.pricing.families import family_for_market, value_profile_for_family

    profile = value_profile_for_family(family_for_market(market_key or ""))
    try:
        odds_value = float(odds)
        quality = _quality(data_quality)
        probability = float(probability_raw if probability_raw is not None else probability_blended)
    except (TypeError, ValueError):
        return False
    return (profile.min_probability <= probability <= 1.0 and quality >= MIN_DATA_QUALITY
            and profile.min_odds <= odds_value <= profile.max_odds
            and float(edge or 0) > 0 and float(ev or 0) > 0)


def _live_quality(evidence_json) -> float | None:
    from tennis_wc.store.evidence import read_evidence

    evidence = read_evidence(evidence_json)
    return evidence.get("source_quality") if evidence else None


class ReplayUnavailable(RuntimeError):
    """The current price rows cannot reconstruct this historical pass."""


def _replay_fixture(conn, match_id, now, current_status=None):
    """(開賽時間, 輪次時賽事狀態)；任何一樣斷定唔到就係 None。

    開賽時間 = 輪次前最新快照；狀態 = ``fixture_status_at``（轉換行封存嘅係「改之前」狀態）。
    """
    import sqlite3
    from tennis_wc.sources.fixture_versions import fixture_status_at

    try:
        rows = conn.execute("SELECT fixture_json, observed_at FROM fixture_observations "
                            "WHERE match_id = ?", (match_id,)).fetchall()
    except sqlite3.Error:
        return None, None
    now_second = now.replace(microsecond=0)
    earlier, same_second = [], []
    for row in rows:
        observed = _utc(row['observed_at'])
        if observed is None:
            continue
        second = observed.replace(microsecond=0)
        if second > now_second:
            continue
        try:
            start = _utc(json.loads(row['fixture_json']).get('start_time_utc'))
        except (ValueError, TypeError, AttributeError):
            start = None
        (same_second if second == now_second else earlier).append((observed, start))
    if not earlier and not same_second:
        return None, None
    # REFRESH 冇開賽時間 = 正式寫入保留原時間（COALESCE），所以沿用最近一個有開賽時間嘅快照。
    start = None
    for moment in sorted({o for o, st in earlier if st is not None}, reverse=True):
        starts = {st for o, st in earlier if o == moment and st is not None}
        start = starts.pop() if len(starts) == 1 else None
        break
    # 同一秒內改開賽時間：分唔清輪次前定後 = 無法斷定。
    if any(st is not None and st != start for _, st in same_second):
        start = None
    return start, fixture_status_at(conn, match_id, now, current_status)


def candidates(conn, match_date: str, now: datetime, *, pending_only: bool = True,
               require_complete: bool | None = None) -> list[Candidate]:
    """Value props for the date that are bettable right now under the formal profile.

    ``pending_only=False`` is for replays of past dates only.
    ``require_complete``：數據完整度門檻；預設 = 賽日 >= DATA_GATE_SINCE 先開（舊日子重播唔受影響）。
    """
    if require_complete is None:
        require_complete = match_date >= DATA_GATE_SINCE
    from tennis_wc.pricing.families import family_for_market

    rows = conn.execute(
        """
        SELECT p.*,
               m.start_time_utc, m.fixture_status, m.source_provider,
               m.player_a_id, m.player_b_id
        FROM prop_tracker p
        JOIN matches m ON m.id = p.match_id
        WHERE p.match_date = ?
          AND (? = 0 OR p.result_status = 'PENDING')
        """,
        (match_date, 1 if pending_only else 0),
    ).fetchall()
    out: list[Candidate] = []
    rule = rule_for_date(match_date)
    has_captures = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='market_captures'").fetchone()
    for r in rows:
        if pending_only:
            start, fixture_status = _utc(r["start_time_utc"]), r["fixture_status"]
        else:
            start, fixture_status = _replay_fixture(conn, r["match_id"], now, r["fixture_status"])
        priced = _utc(r["priced_at"] if not pending_only else (r["priced_at"] or r["recorded_at"]))
        if not pending_only and (priced is None or priced > now):
            raise ReplayUnavailable(f"無法重播 {match_date}：價格版本缺失或晚於輪次（prop {r['id']}）")
        if not pending_only and start is None:
            raise ReplayUnavailable(f"無法重播 {match_date}：輪次開賽時間無法確認（prop {r['id']}）")
        if not pending_only and fixture_status is None:
            raise ReplayUnavailable(f"無法重播 {match_date}：輪次賽事狀態無法確認（prop {r['id']}）")
        if r["is_value"] != 1:
            continue
        if start is None or priced is None or not (priced < start) or now >= start:
            continue
        if fixture_status != "ACTIVE" or r["source_provider"] == "mock":
            continue
        if has_captures:
            caps = conn.execute("""SELECT * FROM market_captures WHERE match_id=?
                AND source_provider IN ('sportsbet','sportsbet_scrape')
                AND target_table='market_odds_snapshots' ORDER BY id DESC""", (r["match_id"],)).fetchall()
            cap = next((c for c in caps if _utc(c["captured_at"]) is not None
                          and _utc(c["captured_at"]) <= now), None)
            if cap and not cap["listed"]:
                continue
            from tennis_wc.select.visible_price import visible_price
            quote = visible_price(conn, {"match_id": r["match_id"],
                "feed_market_name": r["feed_market_name"], "feed_selection_name": r["feed_selection_name"],
                "featured_at": _iso(priced)}, as_of=now)
            if quote["status"] == "withdrawn":
                continue
        if family_for_market(r["market_key"] or "") not in FAMILIES:
            continue
        if not meets_formal_profile(
            r["market_key"], r["model_prob_raw"], r["blended_prob"], r["decimal_odds"],
            _live_quality(r["pricing_evidence_json"]), r["edge"], r["ev"],
        ):
            continue
        if pending_only and not _prediction_allowed(conn, r["match_id"], r["pricing_evidence_json"], rule):
            continue
        if require_complete and not data_complete(r["pricing_evidence_json"], (r["player_a_id"], r["player_b_id"])):
            continue
        out.append(Candidate(
            prop_id=int(r["id"]), match_id=int(r["match_id"]),
            market_key=r["market_key"], selection=str(r["selection"] or ""),
            match_label=str(r["match_label"] or ""), start_time_utc=_iso(start) if not pending_only else r["start_time_utc"],
            odds=float(r["decimal_odds"]), edge=float(r["edge"] or 0.0),
            ev=float(r["ev"] or 0.0),
            model_prob=None if r["model_prob_raw"] is None else float(r["model_prob_raw"]),
            feed_market_name=str(r["feed_market_name"] or ""),
            feed_selection_name=str(r["feed_selection_name"] or ""),
            frozen_evidence_json=json.dumps({"prop": dict(r), "match": {"player_a_id": r["player_a_id"], "player_b_id": r["player_b_id"]}}),
        ))
    return out


def _prediction_allowed(conn, match_id, evidence_json, rule) -> bool:
    if rule in V2_PRICED_RULES:
        return _priced_under_v2(conn, match_id, evidence_json)
    from tennis_wc.store.evidence import read_evidence
    from tennis_wc.model.ml_alone import prediction_allowed
    evidence = read_evidence(evidence_json) or {}
    prediction_id = evidence.get("match_prediction_id")
    if prediction_id is None:
        # K253 定價會明寫 null；只有舊規則未封存 Elo 版本嘅舊價可以冇呢個欄。
        return "match_prediction_id" in evidence or (rule not in K253_RULES and "elo_code" not in evidence)
    row = conn.execute("SELECT pricing_json FROM predictions WHERE id=? AND match_id=?",
                       (prediction_id, match_id)).fetchone()
    return row is not None and prediction_allowed(row[0])


def past_odds_used(conn, frozen_evidence_json) -> bool:
    """呢注封存時用嗰份預測，正式勝率有冇加過往賠率實力（EXP-20270102-17）；讀唔到當冇。標籤用。"""
    from tennis_wc.model.past_odds import used_in
    from tennis_wc.store.evidence import read_evidence
    try:
        prop = (json.loads(frozen_evidence_json or "{}") or {}).get("prop") or {}
        prediction_id = (read_evidence(prop.get("pricing_evidence_json")) or {}).get("match_prediction_id")
        if prediction_id is None:
            return False
        row = conn.execute("SELECT pricing_json FROM predictions WHERE id=?", (prediction_id,)).fetchone()
    except (AttributeError, TypeError, ValueError, sqlite3.Error):
        return False
    return row is not None and used_in(row[0])


def _priced_under_v2(conn, match_id, evidence_json) -> bool:
    """只認定價嗰刻封印嘅證據：程式同所用預測都要係新版；切版前留低嘅舊價唔准入新序列。"""
    from tennis_wc.store.evidence import read_evidence
    evidence = read_evidence(evidence_json) or {}
    if evidence.get("elo_code") != "v2" or "match_prediction_id" not in evidence:
        return False
    if evidence.get("match_prediction_id") is None:
        return True          # 呢個價冇用到勝算預測
    row = conn.execute("SELECT pricing_json FROM predictions WHERE id=? AND match_id=?",
                       (evidence["match_prediction_id"], match_id)).fetchone()
    try:
        from tennis_wc.model.ml_alone import prediction_allowed
        return prediction_allowed(row[0]) and json.loads(row[0])["pricing"]["model"].get("elo_code") == "v2"
    except (AttributeError, KeyError, TypeError, ValueError):
        return False


def prediction_allowed_pool(conn, pool: list[Candidate], *, rule: str | None = None) -> list[Candidate]:
    """候選池由前一步傳入時，落帳前用原定價證據再驗一次 A 撤回開關。"""
    out = []
    for candidate in pool:
        try:
            frozen = json.loads(candidate.frozen_evidence_json or "{}")
            evidence_json = frozen.get("prop", {}).get("pricing_evidence_json")
        except (AttributeError, TypeError, ValueError):
            continue
        if _prediction_allowed(conn, candidate.match_id, evidence_json, rule or RULE):
            out.append(candidate)
    return out


def max20_state_key(milestone: int) -> str:
    """max20 判決按規則版本分開凍結；舊版沿用原有鍵。"""
    return f"{RULE}:pre_max20:{milestone}" if RULE in (ELO2_RULE, *K253_RULES) else f"pre_max20:{milestone}"


def default_run_id(run_label: str, now: datetime) -> str:
    return uuid.uuid4().hex


def live_candidates(conn, match_date: str, now: datetime) -> list[Candidate]:
    """舊正式規則（數據完整度＋賠率上限按日子）嘅候選池；pre_max20 對照用。現行揀注 = rule_pool(candidates(...))。"""
    pool = candidates(conn, match_date, now)
    if match_date >= ODDS_CAP_SINCE:
        pool = [c for c in pool if c.odds < ODDS_CAP]
    return pool


def main_tier(conn, match_id: int, as_of: str | None = None) -> bool:
    """主要賽事（巡迴賽，包括資格賽、團體賽、WTA125；挑戰賽）：同每日頁、定價一樣經 ``props.match_tier``，唔另寫分類。
    級別未明（例如只得內部編號名）唔算主要賽事。"""
    from tennis_wc.pricing.props import BETTABLE_TIERS, match_tier

    return match_tier(conn, match_id, as_of)[0] in BETTABLE_TIERS


def rule_pool(conn, pool: list[Candidate], match_date: str, as_of: str | None = None, *, rule_override: str | None = None) -> list[Candidate]:
    """現行揀注規則喺候選池上嘅篩選（唯一定義；publish_featured、record 同重播共用）。

    數據完整度喺 ``candidates``／``complete_candidates``；一場一注、每日上限喺 ``choose``。
    舊規則：賠率上限按賽日（ODDS_CAP_SINCE）；K253：賠率上限、差距、級別一律適用（重播舊日子都一樣）。
    """
    k253 = (rule_override or rule_for_date(match_date)) in K253_RULES
    out = [c for c in pool if not (k253 or match_date >= ODDS_CAP_SINCE) or c.odds < ODDS_CAP]
    if max20_active():
        out = [c for c in out if c.edge <= MAX_DISAGREEMENT]
    if k253:
        tiers: dict[int, bool] = {}
        for c in out:
            if c.match_id not in tiers:
                tiers[c.match_id] = main_tier(conn, c.match_id, as_of)
        out = [c for c in out if tiers[c.match_id]]
    return out


def complete_candidates(pool: list[Candidate]) -> list[Candidate]:
    """Apply the live completeness gate to the already frozen candidate evidence."""
    result = []
    for candidate in pool:
        try:
            evidence = json.loads(candidate.frozen_evidence_json or "{}")
            prop, match = evidence["prop"], evidence["match"]
            if data_complete(prop.get("pricing_evidence_json"),
                             (match.get("player_a_id"), match.get("player_b_id"))):
                result.append(candidate)
        except (ValueError, TypeError, KeyError, AttributeError):
            continue
    return result


def record(conn, match_date: str, run_label: str, now: datetime | None = None,
           run_id: str | None = None, *, pool: list[Candidate] | None = None) -> list[dict]:
    """Freeze any new picks for the date; return only the newly added ones.

    ``run_id`` identifies this pass; the shadow arms get the same one (publish_featured) so live and shadow
    can be paired pass-for-pass (EXP-20261130-01).
    """
    now = now or datetime.now(timezone.utc)
    run_id = run_id or default_run_id(run_label, now)
    ensure_schema(conn)
    existing = conn.execute(
        "SELECT match_id, rank FROM featured_picks WHERE match_date = ?", (match_date,)
    ).fetchall()
    taken = {int(r[0]) for r in conn.execute("SELECT match_id FROM featured_picks")}
    used_props = {int(r[0]) for r in conn.execute("SELECT prop_id FROM featured_picks")}
    next_rank = max((int(r["rank"]) for r in existing), default=0) + 1
    if pool is None:
        pool = candidates(conn, match_date, now)
    else:
        pool = prediction_allowed_pool(conn, pool, rule=rule_for_date(match_date))
        if match_date >= DATA_GATE_SINCE:
            pool = complete_candidates(pool)
    pool = rule_pool(conn, pool, match_date)
    pool = one_listing_per_fixture(conn, pool, taken)
    cap = daily_cap(match_date)
    picks = choose([c for c in pool if c.prop_id not in used_props], taken,
                   None if cap is None else cap - len(existing))
    added = []
    for offset, c in enumerate(picks):
        row = {
            "prop_id": c.prop_id, "match_id": c.match_id, "match_date": match_date, "run_id": run_id,
            "rank": next_rank + offset, "run_label": run_label, "market_key": c.market_key,
            "selection": c.selection, "match_label": c.match_label,
            "feed_market_name": c.feed_market_name, "feed_selection_name": c.feed_selection_name,
            "start_time_utc": c.start_time_utc, "odds": c.odds, "edge": c.edge,
            "ev": c.ev, "model_prob": c.model_prob, "featured_at": _iso(now),
            "frozen_evidence_json": c.frozen_evidence_json, "rule": rule_for_date(match_date),
        }
        cur = conn.execute(
            f"INSERT OR IGNORE INTO featured_picks ({', '.join(row)}) "
            f"VALUES ({', '.join('?' for _ in row)})",
            tuple(row.values()),
        )
        # UNIQUE(prop_id)／UNIQUE(match_id) 係全域：同一場已喺另一個賽日凍結過就會被 IGNORE。
        # 冇寫入嘅唔可以當「新增」報出去（補充精選訊息、log 都用呢個 list）。
        if cur.rowcount == 1:
            added.append(row)
    conn.execute("INSERT OR IGNORE INTO featured_run_log (match_date, run_label, run_id, ran_at) VALUES (?,?,?,?)",
                 (match_date, run_label, run_id, _iso(now)))
    conn.execute("INSERT OR IGNORE INTO featured_rule_runs (run_id, rule) VALUES (?,?)", (run_id, rule_for_date(match_date)))
    conn.commit()
    return added


def unit_profit(status: str | None, odds: float) -> float | None:
    if status == "WON":
        return odds - 1.0
    if status == "LOST":
        return -1.0
    if status == "VOID":
        return 0.0
    return None


def picks_with_results(conn, since: str | None = None, until: str | None = None,
                       *, read_only: bool = False) -> list[dict]:
    """Featured picks joined to the single source of results (prop_tracker).

    ``read_only=True``（dashboard 唯讀連線）：唔建表；表唔存在就當冇紀錄。
    """
    if read_only:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='featured_picks'").fetchone():
            return []
    else:
        ensure_schema(conn)
    where, params = [], []
    if since:
        where.append("f.match_date >= ?"); params.append(since)
    if until:
        where.append("f.match_date <= ?"); params.append(until)
    sql = (
        f"SELECT f.*, p.result_status{'' if read_only else ', p.actual_value'} FROM featured_picks f "
        "LEFT JOIN prop_tracker p ON p.id = f.prop_id"
        + (" WHERE " + " AND ".join(where) if where else "")
        + " ORDER BY f.match_date, f.rank"
    )
    rows = []
    for r in conn.execute(sql, params).fetchall():
        row = dict(r)
        row["unit_profit"] = unit_profit(row.get("result_status"), float(row["odds"]))
        rows.append(row)
    return rows


def k253_forward_sample(conn) -> list[dict]:
    """只計 K253 新版已結算嘅紙上注。一次過跨過 250 時，按賽日同原封存順位取首 250 注。"""
    rows = picks_with_results(conn, since=K253_SINCE, read_only=True)
    return [r for r in rows if r["match_date"] >= K253_SINCE and r.get("rule") == K253_RULE
            and r["result_status"] in ("WON", "LOST")][:K253_FORWARD_TARGET]


def performance(rows: list[dict]) -> dict:
    """ROI over settled non-void picks with a 95% bootstrap CI.

    One pick per match, so resampling picks is resampling matches.
    """
    settled = [r for r in rows if r["unit_profit"] is not None and r.get("result_status") != "VOID"]
    n = len(settled)
    out = {
        "picks": len(rows), "settled": n,
        "wins": sum(r["result_status"] == "WON" for r in settled),
        "pending": sum(r["unit_profit"] is None for r in rows),
        "pnl": round(sum(r["unit_profit"] for r in settled), 3),
        "roi": None, "ci_low": None, "ci_high": None,
    }
    if not n:
        return out
    profits = [r["unit_profit"] for r in settled]
    out["roi"] = sum(profits) / n
    if n >= 10:
        rng = random.Random(BOOTSTRAP_SEED)
        draws = sorted(sum(rng.choice(profits) for _ in range(n)) / n for _ in range(BOOTSTRAP_DRAWS))
        out["ci_low"] = draws[int(0.025 * BOOTSTRAP_DRAWS)]
        out["ci_high"] = draws[int(0.975 * BOOTSTRAP_DRAWS) - 1]
    return out


GATE_EXPERIMENT = "EXP-20261130-01"
GATE_FINAL_VERDICT = FORWARD_FINAL_VERDICT  # 分母 = 門檻後 live 已結算注數


def split_by_gate(live_rows: list[dict]) -> tuple[list[dict], list[dict]]:
    """(切換前 live, 切換後 live)；切換日 = DATA_GATE_SINCE（按賽日）。"""
    pre = [r for r in live_rows if r["match_date"] < DATA_GATE_SINCE]
    post = [r for r in live_rows if r["match_date"] >= DATA_GATE_SINCE]
    return pre, post


def _day_profit(rows: list[dict]) -> tuple[dict[str, float], set[str]]:
    """逐日已結算（唔計 VOID）盈虧；有未結算注嘅日子另外列出。"""
    profit: dict[str, float] = {}
    pending: set[str] = set()
    for r in rows:
        day = r["match_date"]
        profit.setdefault(day, 0.0)
        if r["unit_profit"] is None:
            pending.add(day)
        elif r.get("result_status") != "VOID":
            profit[day] += r["unit_profit"]
    return profit, pending


def gate_comparison(live_rows: list[dict], shadow_rows: list[dict], paired_days, *, threshold=GATE_FINAL_VERDICT) -> dict:
    """EXP-20261130-01：同日整個 arm 盈虧比較（門檻後 live − no_data_gate），按日 cluster bootstrap。

    資料一律係「已核實配對」：``paired_days`` = live 同 no_data_gate 兩邊都有跑完紀錄（run log）嘅日子（見
    featured_shadow.gate_inputs），過渡日已剔走。冇登記配對嘅日子唔入——所以「一邊有紀錄、一邊零注」同「一邊缺紀錄」
    唔會混淆：配對日入面冇注 = 真係零注（當日盈虧 0u）。
    分母 = 兩邊全部已結算嘅配對日入面 live 已結算注數（要 GATE_FINAL_VERDICT）；進度同判決都由呢個函數出。
    只比較兩邊全部已結算嘅日子；日差 = live 當日盈虧 − no_data_gate 當日盈虧（單位），統計量 = 平均日差。
    CI 上限 < 0 = 門檻傷害（GATE_HURTS）；下限 > 0 = 門檻有幫助（GATE_HELPS）；否則 UNDECIDED。
    """
    paired = set(paired_days) - TRANSITION_DAYS
    live_rows = [r for r in live_rows if r["match_date"] in paired]
    shadow_rows = [r for r in shadow_rows if r["match_date"] in paired]
    live_day, live_pending = _day_profit(live_rows)
    old_day, old_pending = _day_profit(shadow_rows)
    days = sorted(paired - live_pending - old_pending)
    day_set = set(days)
    # 分母（同判決）只計兩邊全部結算嘅配對日（Kelvin：只有完整結算嘅配對日計入 600 同 CI）。
    live_settled = sum(1 for r in live_rows if r["match_date"] in day_set
                       and r["unit_profit"] is not None and r.get("result_status") != "VOID")
    diffs = [live_day.get(d, 0.0) - old_day.get(d, 0.0) for d in days]
    out = {"live_settled": live_settled, "paired_days": len(paired), "days": len(days), "settled_days": days,
           "mean_daily_diff": None,
           "total_diff": round(sum(diffs), 3) if diffs else None,
           "ci_low": None, "ci_high": None, "verdict": None}
    if not diffs:
        return out
    n = len(diffs)
    out["mean_daily_diff"] = sum(diffs) / n
    if n >= 10:
        rng = random.Random(BOOTSTRAP_SEED)
        draws = sorted(sum(rng.choice(diffs) for _ in range(n)) / n for _ in range(BOOTSTRAP_DRAWS))
        out["ci_low"] = draws[int(0.025 * BOOTSTRAP_DRAWS)]
        out["ci_high"] = draws[int(0.975 * BOOTSTRAP_DRAWS) - 1]
    if live_settled >= threshold and out["ci_low"] is not None:
        out["verdict"] = ("GATE_HURTS" if out["ci_high"] < 0
                          else "GATE_HELPS" if out["ci_low"] > 0 else "UNDECIDED")
    return out


def gate_display_verdict(cmp: dict, state: dict | None) -> str | None:
    """EXP-20261130-01 顯示用判決：已凍結（Telegram 發出時存低）嘅 `no_data_gate:600` 優先，唔重算；未凍結先用即時。"""
    frozen = (state or {}).get(f"no_data_gate:{GATE_FINAL_VERDICT}")
    if isinstance(frozen, dict) and frozen.get("verdict"):
        return frozen["verdict"]
    return cmp.get("verdict")


def forward_verdict(perf: dict) -> str | None:
    """Pre-registered decision; None until the first verdict point."""
    n = perf["settled"]
    if n < FORWARD_FIRST_VERDICT or perf["ci_low"] is None:
        return None
    if perf["ci_low"] > 0:
        return "ELIGIBLE_FOR_RELEASE_REVIEW"
    if perf["ci_high"] < 0:
        return "REJECT"
    if n >= FORWARD_FINAL_VERDICT:
        # No further extension: still unproven means no real money.
        return "NOT_PROVEN"
    return "CONTINUE_TO_600"


FIRST_TERMINAL = frozenset({"REJECT", "ELIGIBLE_FOR_RELEASE_REVIEW"})


def frozen_core():
    """共用凍結判決核心（.agents/skills/shared_wong_choi/frozen_verdict.py）。"""
    import sys
    from pathlib import Path
    shared = str(Path(__file__).resolve().parents[4] / ".agents" / "skills" / "shared_wong_choi")
    if shared not in sys.path:
        sys.path.insert(0, shared)
    import frozen_verdict
    return frozen_verdict


def _forward_sample_spec(version: str, milestone: int, verdict_for, *, exact: bool = False):
    fv = frozen_core()

    def again(r):
        fv.need(r["settled"] == r["performance"]["settled"] == len(r["sample"]), "凍結樣本數唔一致")
        if exact:
            fv.need(r["settled"] == milestone, f"凍結樣本應為 {milestone} 注")
        fv.need(all(isinstance(x, list) and len(x) == 3 and x[0] is not None and
                    x[1] in ("WON", "LOST") and type(x[2]) in (int, float) and math.isfinite(x[2])
                    for x in r["sample"]), "凍結樣本內容唔啱")
        fv.need(r["performance"]["ci_low"] <= r["performance"]["ci_high"], "CI 次序倒轉")
        fv.need(len({str(x[0]) for x in r["sample"]}) == len(r["sample"]), "樣本 ID 重複")
        fv.need(all((x[1] == "LOST" and x[2] == -1) or (x[1] == "WON" and x[2] > 0)
                    for x in r["sample"]), "賽果同盈虧唔一致")
        calculated = performance([{"result_status": x[1], "unit_profit": x[2]} for x in r["sample"]])
        for field in ("wins", "pnl", "roi", "ci_low", "ci_high"):
            fv.need(field in r["performance"] and math.isclose(r["performance"][field], calculated[field], rel_tol=1e-9, abs_tol=1e-9),
                    f"{field} 同樣本唔一致")
        return verdict_for(r["performance"])
    return fv.Spec(version, (
        ("verdict", "str"), ("settled", "int"), ("sample", "list"), ("message", "str"),
        ("performance.settled", "int"), ("performance.ci_low", "num"), ("performance.ci_high", "num")),
        again, minimum=(("settled", milestone),))


def shadow_spec(milestone: int):
    """shadow arm 250／600 凍結判決：樣本數三方一致，判決由凍結表現重算吻合。"""
    return _forward_sample_spec(f"tennis-shadow-{milestone}-v1", milestone, forward_verdict)


def k253_forward_verdict(perf: dict) -> str:
    if perf["ci_low"] > 0:
        return "95% CI 全段高於零"
    if perf["ci_high"] < 0:
        return "95% CI 全段低於零"
    return "未證實（95% CI 包含零）"


def k253_forward_spec():
    return _forward_sample_spec(K253_FORWARD_KEY, K253_FORWARD_TARGET, k253_forward_verdict, exact=True)


def cap3_spec():
    """EXP-20261212-03 cap3 300 注凍結判決：CI 上限 < 0 = 建議撤回，否則保留。"""
    fv = frozen_core()

    def again(r):
        fv.need(r["comparison"]["live_settled"] == r["settled"], "凍結樣本數唔一致")
        fv.need(r["comparison"]["ci_low"] <= r["comparison"]["ci_high"], "CI 次序倒轉")
        return "建議撤回 cap3（等 Kelvin）" if r["comparison"]["ci_high"] < 0 else "保留"
    return fv.Spec("tennis-cap3-300-v1", (
        ("verdict", "str"), ("settled", "int"), ("message", "str"), ("comparison.live_settled", "int"),
        ("comparison.ci_low", "num"), ("comparison.ci_high", "num")), again, minimum=(("settled", ODDS_CAP_VERDICT),))


def frozen_arm_reading(state: dict | None, arm: str):
    """shadow arm 凍結判決經共用核心驗：250 終判優先，否則 600 先過 250；冇就「未判」。"""
    fv = frozen_core()
    first, final = ((state or {}).get(f"{arm}:{n}") for n in (FORWARD_FIRST_VERDICT, FORWARD_FINAL_VERDICT))
    one = fv.check(first, shadow_spec(FORWARD_FIRST_VERDICT)) if first is not None else fv.Reading(fv.UNJUDGED)
    if final is None or (arm == "cap3" and one.valid):
        return one
    return fv.check(final, shadow_spec(FORWARD_FINAL_VERDICT))


def frozen_is_final(arm: str, frozen: dict) -> bool:
    """總板同 dashboard 共用：有效凍結判決係咪終判（600 注，或者 cap3 250 注 REJECT／ELIGIBLE）；否則係中期判決，照收集。"""
    return frozen["settled"] >= FORWARD_FINAL_VERDICT or (arm == "cap3" and frozen["settled"] >= FORWARD_FIRST_VERDICT)


def frozen_arm_verdict(state: dict | None, arm: str) -> dict:
    """總板同 dashboard 共用：只回「有效」嘅凍結判決；殘缺／舊格式一律當冇。"""
    reading = frozen_arm_reading(state, arm)
    return reading.result if reading.valid else {}


def display_verdict(perf: dict, state: dict | None) -> str | None:
    """Card／總板顯示嘅判決：已凍結嘅里程碑一律用 state 入面嗰個（唔重算），未凍結先用即時重算。

    >=600 睇 state['600']，>=250 睇 state['250']；冇凍結（例如 Telegram 未發出）先 fall back 去 forward_verdict。
    """
    state = state or {}
    settled = perf["settled"]
    for milestone in (FORWARD_FINAL_VERDICT, FORWARD_FIRST_VERDICT):
        if settled >= milestone:
            frozen = state.get(str(milestone))
            if isinstance(frozen, dict) and frozen.get("verdict"):
                return frozen["verdict"]
            break
    return forward_verdict(perf)


# ---------------------------------------------------------------- Telegram

FAMILY_LABELS = {
    "player_game_handicap": "讓局",
    "first_set_winner": "首盤勝方",
    "player_win_a_set": "贏至少一盤",
    "player_first_set_game_handicap": "首盤讓局",
    "player_set_handicap": "讓盤",
    "player_total_games": "球員總局數",
}


def _sydney_time(start_time_utc: str) -> str:
    from zoneinfo import ZoneInfo

    moment = _utc(start_time_utc)
    return moment.astimezone(ZoneInfo("Australia/Sydney")).strftime("%H:%M") if moment else "--:--"


def _pick_lines(picks: list[dict]) -> list[str]:
    from tennis_wc.pricing.families import family_for_market

    lines = []
    for p in sorted(picks, key=lambda r: (r["start_time_utc"], r["rank"])):
        family = FAMILY_LABELS.get(family_for_market(p["market_key"] or ""), "")
        market = p.get("feed_market_name") or family
        choice = p.get("feed_selection_name") or p.get("selection") or ""
        lines += [
            "",
            f"{_sydney_time(p['start_time_utc'])}  {p.get('match_label') or ''}",
            f"• Sportsbet：{market} → {choice}",
            f"• 凍結價 {float(p['odds']):.2f}｜1 注",
        ]
        if p.get("past_odds_used"):
            lines.append("• 勝率加咗過往賠率實力（試上線）")
        quote = p.get("visible_price") or {}
        if quote.get("status") == "visible":
            lines.append(f"• 最新可見價 {quote['odds']:.2f}（{quote['captured_at']}）")
        elif quote.get("status") == "withdrawn":
            lines.append(f"• 已撤盤（{quote['captured_at']}）")
        else:
            lines.append("• 最新價未能確認")
    return lines


def _progress_line(perf: dict, gated: dict | None = None) -> str:
    """perf = 舊規則連續序列（切換前 live＋切換後 no_data_gate；EXP-20261105-10）；gated = 門檻後 live（獨立序列）。"""
    if not perf["settled"]:
        line = "前向測試：暫時未有已結算精選。"
    else:
        roi = f"{perf['roi']:+.1%}" if perf["roi"] is not None else "—"
        ci = (f"｜95% CI [{perf['ci_low']:+.1%}, {perf['ci_high']:+.1%}]"
              if perf["ci_low"] is not None else "")
        line = f"前向測試（舊規則序列）：{perf['settled']}／{FORWARD_FIRST_VERDICT} 注已結算｜ROI {roi}{ci}"
    if gated is not None and gated["settled"]:
        groi = f"{gated['roi']:+.1%}" if gated["roi"] is not None else "—"
        line += f"\n數據門檻後精選（有對照日子）：{gated['settled']}／{GATE_FINAL_VERDICT} 注已結算｜ROI {groi}"
    return line


def telegram_message(match_date: str, picks: list[dict], *, kind: str, perf: dict,
                     gated_perf: dict | None = None, state: dict | None = None,
                     elo2_perf: dict | None = None, view: dict | None = None) -> str:
    """kind: 'main' (23:00, always sent) or 'topup' (09:00, new picks only).

    The main card lists every pick frozen for the date so far, the silent
    21:00 pass included (Kelvin 2026-11-20 moved the card from 21:00).
    ``view``（publish.daily_view.build）：主卡分開「今日預測」同「值得考慮嘅注」，零注寫實數原因（K253 第 4 點）。
    """
    predictions: list[str] = []
    if kind == "main":
        head = [f"🎾 Tennis Wong Choi｜精選｜{match_date}"]
        if view is not None:
            from tennis_wc.publish.daily_view import telegram_prediction_lines
            predictions = [""] + telegram_prediction_lines(view) + ["", "值得考慮嘅注"]
        head_count = f"聽日精選 {count_label(len(picks), match_date)}（每注 1 單位，收到就可以落；按開賽時間排）"
        tail = [head_count]
        if not picks:
            reason = (view or {}).get("no_pick_text")
            tail.append(f"聽日暫時無精選：{reason}明朝 09:00 會再睇，有先通知。" if reason
                        else "聽日暫時無精選。明朝 09:00 會再睇，有先通知。")
        if view is None:
            head += tail
        else:
            predictions += tail
    else:
        head = [f"🎾 Tennis Wong Choi｜補充精選｜{match_date}",
                f"新增 {len(picks)} 注（之前未開盤）"]
    verdict = display_verdict(perf, state)
    if max20_active():
        head.append("試上線：唔揀同市場差距 >20pp（forward 監察中）")
    active_rule = rule_for_date(match_date)
    if active_rule in K253_RULES:
        verdict = None      # 舊規則判決唔可以掛喺新規則個頁尾；K253 自己嘅判決夠 250 注會另外發
        head.append("只揀巡迴賽／WTA125／挑戰賽（K253 新規則）")
    if active_rule in ZERO_BASED_RULES:
        if active_rule in V2_PRICED_RULES:
            head.append(f"{match.ELO_V2_LABEL}（forward 監察中）")
        if elo2_perf is not None:
            roi = f"{elo2_perf['roi']:+.1%}" if elo2_perf["roi"] is not None else "—"
            head.append(f"{ZERO_BASED_RULES[active_rule]}（由零計）：{elo2_perf['settled']} 注已結算｜ROI {roi}")
    from tennis_wc.model import ml_alone
    if ml_alone.active():
        head.append(f"{ml_alone.LABEL}（只代表機率準咗，未證明贏莊家）")
    from tennis_wc.model import past_odds
    mixed = sum(bool(p.get("past_odds_used")) for p in picks)
    if mixed and past_odds.active():       # 只有真係用咗嘅注先標，唔會全卡都話已套用
        head.append(f"{past_odds.LABEL}：{mixed} 注勝率有用（只限男子主巡迴賽；其餘照用 A；仍輸市場；紙上）")
    footer = ["", _progress_line(perf, gated_perf), MODEL_EDGE_NOTICE,
              "未證實賺錢，只係紙上前向測試，唔好落真錢。" if verdict is None
              else f"前向判決：{verdict}（落唔落真錢由 Kelvin 決定）"]
    return "\n".join(head + predictions + _pick_lines(picks) + footer)
