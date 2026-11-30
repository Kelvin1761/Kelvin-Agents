"""精選 (featured picks): at most ten bets a day, one per match, frozen when sent.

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
yet started, within the same ten-a-day cap.
"""
from __future__ import annotations

import math
import random
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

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
MAX_PER_DAY = 10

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
    cols = [r[1] for r in conn.execute("PRAGMA table_info(featured_run_log)").fetchall()]
    if cols and "run_id" not in cols:
        conn.execute("DROP TABLE featured_run_log")  # 未上線嘅第一版 run log（冇 run_id），重建
    conn.execute(RUN_LOG_SCHEMA)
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


def _sort_key(c: Candidate) -> tuple:
    # Tie-break order agreed 2026-11-05: edge, then EV, then price.
    return (c.edge, c.ev, c.odds)


def choose(candidates: list[Candidate], already_featured_matches: set[int],
           slots_left: int) -> list[Candidate]:
    """Pure rule: best bet per new match, best matches first, within the cap."""
    if slots_left <= 0:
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


MIN_DATA_QUALITY = 0.65

# Kelvin 2026-12-01：照發精選，但講清楚（EXP-20261201-04／-09）：引擎自己按市場擬合嘅模型權重近期 ≈ 0，
# 即係模型對市場未有證據有額外資訊；精選用原始模型 edge 揀，edge 可能主要係模型偏差。Dashboard 同一句。
MODEL_EDGE_NOTICE = "⚠️ 模型對市場未有證據有優勢（系統校準權重 ≈ 0），精選 edge 可能係模型偏差；紙上測試中。"

# 數據完整度門檻（Kelvin 2026-11-30，live；EXP-20261130-01）：兩位球員嘅發球 profile 都要「可用」先可以上精選。
# 「可用」只用引擎自己嘅定義（serve.MIN_SAMPLES 場、有 hold_rate），唔另立門檻。WTA 125／ITF 冇免費逐場發球數據，
# 自然被排除。冇門檻嘅舊規則由 featured_shadow 嘅 `no_data_gate` arm 紙上追蹤。
DATA_GATE_SINCE = "2026-12-01"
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
        SELECT p.id, p.match_id, p.market_key, p.selection, p.match_label,
               p.feed_market_name, p.feed_selection_name,
               p.decimal_odds, p.edge, p.ev, p.model_prob_raw, p.blended_prob,
               p.pricing_evidence_json, p.priced_at, p.recorded_at,
               m.start_time_utc, m.fixture_status, m.source_provider,
               m.player_a_id, m.player_b_id
        FROM prop_tracker p
        JOIN matches m ON m.id = p.match_id
        WHERE p.match_date = ? AND p.is_value = 1
          AND (? = 0 OR p.result_status = 'PENDING')
        """,
        (match_date, 1 if pending_only else 0),
    ).fetchall()
    out: list[Candidate] = []
    for r in rows:
        start = _utc(r["start_time_utc"])
        priced = _utc(r["priced_at"] or r["recorded_at"])
        if start is None or priced is None or not (priced < start) or now >= start:
            continue
        if r["fixture_status"] == "DISPUTED" or r["source_provider"] == "mock":
            continue
        if family_for_market(r["market_key"] or "") not in FAMILIES:
            continue
        if not meets_formal_profile(
            r["market_key"], r["model_prob_raw"], r["blended_prob"], r["decimal_odds"],
            _live_quality(r["pricing_evidence_json"]), r["edge"], r["ev"],
        ):
            continue
        if require_complete and not data_complete(r["pricing_evidence_json"], (r["player_a_id"], r["player_b_id"])):
            continue
        out.append(Candidate(
            prop_id=int(r["id"]), match_id=int(r["match_id"]),
            market_key=r["market_key"], selection=str(r["selection"] or ""),
            match_label=str(r["match_label"] or ""), start_time_utc=r["start_time_utc"],
            odds=float(r["decimal_odds"]), edge=float(r["edge"] or 0.0),
            ev=float(r["ev"] or 0.0),
            model_prob=None if r["model_prob_raw"] is None else float(r["model_prob_raw"]),
            feed_market_name=str(r["feed_market_name"] or ""),
            feed_selection_name=str(r["feed_selection_name"] or ""),
        ))
    return out


def default_run_id(run_label: str, now: datetime) -> str:
    return uuid.uuid4().hex


def record(conn, match_date: str, run_label: str, now: datetime | None = None,
           run_id: str | None = None) -> list[dict]:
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
    taken = {int(r["match_id"]) for r in existing}
    next_rank = max((int(r["rank"]) for r in existing), default=0) + 1
    picks = choose(candidates(conn, match_date, now), taken, MAX_PER_DAY - len(existing))
    added = []
    for offset, c in enumerate(picks):
        row = {
            "prop_id": c.prop_id, "match_id": c.match_id, "match_date": match_date, "run_id": run_id,
            "rank": next_rank + offset, "run_label": run_label, "market_key": c.market_key,
            "selection": c.selection, "match_label": c.match_label,
            "feed_market_name": c.feed_market_name, "feed_selection_name": c.feed_selection_name,
            "start_time_utc": c.start_time_utc, "odds": c.odds, "edge": c.edge,
            "ev": c.ev, "model_prob": c.model_prob, "featured_at": _iso(now),
        }
        conn.execute(
            f"INSERT OR IGNORE INTO featured_picks ({', '.join(row)}) "
            f"VALUES ({', '.join('?' for _ in row)})",
            tuple(row.values()),
        )
        added.append(row)
    conn.execute("INSERT OR IGNORE INTO featured_run_log (match_date, run_label, run_id, ran_at) VALUES (?,?,?,?)",
                 (match_date, run_label, run_id, _iso(now)))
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


def gate_comparison(live_rows: list[dict], shadow_rows: list[dict], paired_days) -> dict:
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
    if live_settled >= GATE_FINAL_VERDICT and out["ci_low"] is not None:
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
            f"• 賠率 {float(p['odds']):.2f}｜1 注",
        ]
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
                     gated_perf: dict | None = None, state: dict | None = None) -> str:
    """kind: 'main' (23:00, always sent) or 'topup' (09:00, new picks only).

    The main card lists every pick frozen for the date so far, the silent
    21:00 pass included (Kelvin 2026-11-20 moved the card from 21:00).
    """
    if kind == "main":
        head = [f"🎾 Tennis Wong Choi｜精選｜{match_date}",
                f"聽日精選 {len(picks)}／{MAX_PER_DAY} 注（每注 1 單位，收到就可以落；按開賽時間排）"]
        if not picks:
            head.append("聽日暫時無精選。明朝 09:00 會再睇，有先通知。")
    else:
        head = [f"🎾 Tennis Wong Choi｜補充精選｜{match_date}",
                f"新增 {len(picks)} 注（之前未開盤）"]
    verdict = display_verdict(perf, state)
    footer = ["", _progress_line(perf, gated_perf), MODEL_EDGE_NOTICE,
              "未證實賺錢，只係紙上前向測試，唔好落真錢。" if verdict is None
              else f"前向判決：{verdict}（落唔落真錢由 Kelvin 決定）"]
    return "\n".join(head + _pick_lines(picks) + footer)
