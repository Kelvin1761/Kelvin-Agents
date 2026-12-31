"""大細盤精選（EXP-20261110-01）：每場一注、每日最多 10 注嘅紙上盤 forward 測試。

Sportsbet 嘅球員大細盤（O/U .5 線）兩邊有價，抽水大約係 milestone 盤嘅一半。每條 O/U 線嘅模型機率
借用同一球員、同一 stat 嘅 milestone 腿：over X.5 == 「ceil(X.5)+」，所以 P(over) = 嗰條腿嘅 p_final。
edge = 模型機率 − 去水機率（去水 = 兩邊隱含機率按比例除返 1）。每場揀 edge 最高嗰一邊，edge ≥ 5pp 先出；
同日超過 10 場就按 edge 取頭 10 注（`daily_top`）。

規則喺 EXP-20261110-01 協議凍結；呢度只係紙上盤，唔會落注，亦唔會影響 B2／SGM。
"""
from __future__ import annotations

import math
from datetime import datetime
from zoneinfo import ZoneInfo

from .legs import CATEGORY, LABEL, MARKET
from nba_identity import leg_identity
from .slips.probability import milestone, side_probability

RULE = "nba-featured-ou-v1"
V2_RULE = "nba-featured-ou-v2"
BACKFILL_RULE = "nba-featured-ou-backfill-v1"
# EXP-20261223-14（Kelvin 2026-12-23）：得分緩衝要 ≥1.5，其他項目照 0.5；v2 整張卡照喺背後記錄比較。
V3_RULE = "nba-featured-ou-v3"
BACKFILL_V2_RULE = "nba-featured-ou-backfill-v2"
BACKFILL_RULES = (BACKFILL_RULE, BACKFILL_V2_RULE)
V3_START = "2026-12-24"
MIN_EDGE = 0.05
MAX_PRICE = 3.0
MIN_SIGNED_BUFFER = 0.5
V3_MIN_BUFFER = {"pts": 1.5}   # market → 緩衝下限；冇列嘅照 MIN_SIGNED_BUFFER
DAILY_LIMIT = 10


def sydney_day(odds: dict, package: dict) -> str:
    """悉尼賽日。package meta.date 係 ESPN 嘅 UTC 開波時間，直接截頭十個字會將早場當咗前一日。"""
    if odds.get("target_analysis_date"):
        return str(odds["target_analysis_date"])
    raw = str((package.get("meta") or {}).get("date") or "")
    if "T" not in raw:
        return raw[:10]
    return datetime.fromisoformat(raw.replace("Z", "+00:00")).astimezone(ZoneInfo("Australia/Sydney")).date().isoformat()


NEW_BASE_LABEL = "試上線・forward 監察中"
NEW_BASE_TOOLTIP = "比舊底準：−0.00063 [−0.00124,+0.00001]，未證明贏到莊家"
# EXP-20261231-01（WC_NBA_ABSENCE_BASE=1）：唯一一份標籤定義；report／run／Telegram 卡／dashboard 一律 import 呢度
ABSENCE_SOURCE = "new_base_absence"                   # 同 new_base.ABSENCE_SOURCE（測試核對）
ABSENCE_LABEL = "新模型＋傷停名單（試上線・監察中）"
ABSENCE_TOOLTIP = ("按賽前傷停名單估隊友空出嘅上場時間、出手、籃板；歷史五季準過之前新底"
                   "（−0.00111 [−0.00130,−0.00093]，模擬名單）；未證明贏莊家")
ABSENCE_FALLBACK = "用緊現行新底"


def absence_list_time(package) -> str | None:
    """覆核甲 3：L 用嘅係計分嗰刻嘅賽前名單（19:00／21:00／朝早更新都得），唔一定係 21:00。
    有名單時間就回「傷停名單 MM-DD HH:MM 悉尼」（兩隊取最遲）；冇／讀唔到 = None。只顯示。"""
    try:
        from nba_availability import aware_time
        meta = ((package.get("meta") or {}).get("availability") or {})
        times = [aware_time(v) for v in (meta.get("team_captured_at") or {}).values()]
        if meta.get("status") != "verified" or not times or any(t is None for t in times):
            return None
        return "傷停名單 " + max(times).astimezone(ZoneInfo("Australia/Sydney")).strftime("%m-%d %H:%M") + " 悉尼"
    except (AttributeError, TypeError, ValueError, ImportError):
        return None


def trial_badge(rows):
    """{label, tooltip} 或 None。rows 有用傷停名單新模型 → 嗰個標籤；有現行新底 → 現行標籤；全部舊底 → None。"""
    sources = {row.get("official_source") for row in rows if isinstance(row, dict)}
    if ABSENCE_SOURCE in sources:
        return {"label": ABSENCE_LABEL, "tooltip": ABSENCE_TOOLTIP}
    if "new_base" in sources:
        return {"label": NEW_BASE_LABEL, "tooltip": NEW_BASE_TOOLTIP}
    return None


def probability_label(trial):
    """trial：True／"new_base" = 現行新底；"new_base_absence" = 傷停名單新模型；其他 = 原有。"""
    if trial == ABSENCE_SOURCE:
        return "大細盤精選：市場＋新模型＋傷停名單（缺名單時用現行新底，再缺資料時用原有機率）"
    if trial is True or trial == "new_base":
        return "大細盤精選：市場＋新模型（缺資料時用原有機率）"
    return "大細盤精選：原有里程碑模型（按分鐘資料用 MS4／MS3／MS2，缺資料時用 MS 或 C）"


_ABSENCE_EXPLAIN = {"list_superseded": "傷停名單更新咗、未重計", "list_missing": "冇傷停名單",
                    "list_unreadable": "傷停名單讀唔到", "list_stale": "傷停名單過時", "list_after_capture": "傷停名單時間不符",
                    "list_after_tip": "傷停名單喺開波後", "computed_after_tip": "開波後先計", "name_missing": "名單對唔到球員",
                    "contract_mismatch": "傷停資料版本唔啱", "base_changed": "新底資料有變、未重計",
                    "base_refresh_failed": "傷停資料補算失敗", "base_unavailable": "現行新底未齊",
                    "missing_feature": "球員缺傷停欄", "invalid_features": "傷停資料格式壞",
                    "invalid_distributions": "新模型輸出無效", "score_error": "新模型計算失敗", "not_in_package": "球員唔喺封存包",
                    "model_unavailable": "傷停新模型檔不可用", "no_package_features": "封存包冇傷停資料",
                    "error": "傷停資料抽取失敗", "game_missing_features": "有盤口球員缺傷停欄"}


def fallback_reason(code, *, player="球員"):
    reason = str(code or "")
    if reason.startswith("absence:"):                 # 第二模型退回現行新底
        category, sep, detail = reason[len("absence:"):].partition(":")
        text = _ABSENCE_EXPLAIN.get(category) or fallback_reason(reason[len("absence:"):])
        return f"{ABSENCE_FALLBACK}（{text}{'：' + detail if sep and category in _ABSENCE_EXPLAIN else ''}）"
    if reason.startswith("package:"):
        reason = reason[len("package:"):]
    explanations = {"history_incomplete": "歷史數據未齊", "no_package_features": "封存包缺少新底資料",
                    "below_15_minutes": f"{player}預計上陣少於 15 分鐘", "history_lt5": f"{player}歷史少於五場",
                    "game_missing_features": "有盤口球員缺少特徵或盤口超出模型範圍",
                    "not_m3": "呢條盤口未用 M3", "model_unavailable": "新底模型檔不可用",
                    "prior_unavailable": "往季資料檔不可用", "unsupported_season_type": "新底未支援呢類賽事",
                    "error": "新底資料抽取失敗"}
    category, sep, detail = reason.partition(":")
    text = explanations.get(category, category or "封存未有原因")
    return f"{text}（{detail}）" if sep else text


def absence_fallback(rows):
    """開關開咗而用緊現行新底嘅行 → 中文原因（去重）；開關關住（冇 absence_status）或者全部用 L → ""。"""
    reasons = sorted({fallback_reason(row["absence_status"]) for row in rows
                      if isinstance(row, dict) and row.get("official_source") == "new_base"
                      and isinstance(row.get("absence_status"), str) and row["absence_status"] != "used"})
    return "、".join(reasons)


def base_disclosure(official, legs):
    """Use the selected leg for the card, and every scoreable leg for a whole-game outage."""
    picks = official.get("featured") or official.get("featured_backfill") or []
    chosen = picks[:1] or legs
    sources = {row.get("official_source") for row in chosen}
    source = (ABSENCE_SOURCE if ABSENCE_SOURCE in sources else "new_base" if "new_base" in sources
              else "legacy" if sources == {"legacy"} else "unknown")
    reasons = {row.get("official_reason") for row in chosen if row.get("official_source") == "legacy"}
    if "game_missing_features" in reasons:
        # Other players' legs often carry the underlying player-level cause.
        reasons.update(row.get("official_reason") for row in legs)
        reasons.discard(None)
        if len(reasons) > 1:
            reasons.discard("game_missing_features")
    excluded = sorted({fallback_reason(row.get("official_reason"), player=row["player"] + " ") + "，唔評"
                       for row in legs if row.get("official_source") == "excluded" and row.get("player")})
    absence = absence_fallback(chosen) if source == "new_base" else ""
    return {"source": source, "reason": "、".join(sorted({fallback_reason(r) for r in reasons})),
            "all_legacy": source == "legacy" and bool(legs) and
                          all(row.get("official_source") == "legacy" for row in legs),
            **({"excluded_players": excluded} if excluded else {}),
            **({"absence_reason": absence} if absence else {})}            # 開關關住永遠冇呢個 key


def official_card_fields(payload):
    """正式卡嘅選擇。冇正式新欄嘅舊封存照用原有資料。"""
    return payload.get("featured_official", payload)


def candidates(odds: dict, legs: list, prob: str = "p_final") -> list[dict]:
    """Every scoreable side of every two-way line in one game (both sides, one row each)."""
    by_leg = {(l.player, l.stat, l.line): l for l in legs}
    out = []
    for category, by_player in (odds.get("player_props_two_way") or {}).items():
        stat = CATEGORY.get(category)
        if stat is None:
            continue
        for player, lines in (by_player or {}).items():
            for line_text, prices in (lines or {}).items():
                try:
                    ou = float(line_text)
                    over, under = float(prices["over"]), float(prices["under"])
                except (KeyError, TypeError, ValueError):
                    continue
                if (not (math.isfinite(ou) and math.isfinite(over) and math.isfinite(under))
                        or ou.is_integer() or over < 1.01 or under < 1.01):
                    continue
                leg = by_leg.get((player, stat, milestone(ou)))
                p = getattr(leg, prob, None) if leg is not None else None
                if p is None or leg.availability != "ok":
                    continue
                fair_over = (1 / over) / (1 / over + 1 / under)
                for side, price, p_model, fair in (("over", over, p, fair_over),
                                                   ("under", under, side_probability(p, "under"), 1 - fair_over)):
                    out.append({
                        "rule": RULE, "player": player, "team": leg.team, **leg_identity(leg), "market": MARKET[stat],
                        "stat": LABEL[stat], "ou_line": ou, "side": side, "price": price,
                        "other_price": under if side == "over" else over,
                        "p_model": round(p_model, 4), "p_fair": round(fair, 4),
                        "edge": round(p_model - fair, 4), "milestone_line": leg.line,
                        **({"official_source": leg.official_source, "official_reason": leg.official_reason,
                            "ev": round(p_model * price - 1, 4)} if prob == "p_official" else {}),
                        # EXP-20261231-01：開關開咗先有（顯示退回原因用）；關住時呢行一個 key 都唔加
                        **({"absence_status": leg.absence_status}
                           if prob == "p_official" and getattr(leg, "absence_status", None) is not None else {}),
                    })
    return out


def game_pick(odds: dict, legs: list, prob: str = "p_final") -> dict | None:
    from .slips.selection import featured_game
    from .slips.policies import policy
    return featured_game(candidates(odds, legs, prob), policy("featured_ou"))



def daily_top(picks: list[dict], limit: int = DAILY_LIMIT) -> list[dict]:
    from .slips.selection import featured_day
    return featured_day(picks, limit)


def published_baseline(picks, published_at, selected_tags):
    """Apply the daily cap at each publication; only bets already issued hold a place."""
    batches = {}
    for pick in picks:
        batches.setdefault(published_at[pick["game_tag"]], []).append(pick)
    locked, available, admitted = {}, [], []
    for at in sorted(batches):
        available.extend(batches[at])
        remaining = [p for p in available if p["game_tag"] not in locked]
        admitted = [*locked.values(), *daily_top(remaining, DAILY_LIMIT - len(locked))]
        locked = {p["game_tag"]: p for p in admitted if p["game_tag"] in selected_tags}
    return daily_top(admitted)


def v2_day(picks: list[dict], sidecars: dict, floors: dict | None = None, rule: str = V2_RULE) -> tuple[list[dict], list[dict], list[dict]]:
    """Filter the frozen v1 daily card without replacement; return picks, shadow, exclusions.

    The caller supplies contemporaneous sidecars keyed by game_tag.
    """
    from .featured_strategy_shadow import signed_buffer
    from .model import nb_median

    shadow = daily_top(picks)
    retained, excluded = [], []
    stat_by_market = {market: stat for stat, market in MARKET.items()}
    for pick in shadow:
        buffer = signed_buffer(pick, (sidecars.get(pick.get("game_tag")) or {}).get("legs") or [], require_ratio=True)
        line, side = pick.get("ou_line"), pick.get("side")
        stat = stat_by_market.get(pick.get("market"))
        reason = None
        mu = median = None
        if buffer is None or stat is None:
            reason = "unknown"
        else:
            mu = line + buffer if side == "over" else line - buffer
            try:
                median = nb_median(mu, stat)
            except (ValueError, TypeError, KeyError, OverflowError, ZeroDivisionError):
                reason = "unknown"
            if reason is None:
                if buffer <= 0:
                    reason = "mean_direction_mismatch"
                elif buffer < (floors or {}).get(pick.get("market"), MIN_SIGNED_BUFFER):
                    reason = f"signed_buffer_below_{(floors or {}).get(pick.get('market'), MIN_SIGNED_BUFFER):g}"
                elif not (median > line if side == "over" else median < line):
                    reason = "median_direction_mismatch"
        if reason:
            excluded.append({"pick": pick, "reason": reason})
            continue
        p = pick.get("p_model")
        p_over = p if side == "over" else 1 - p if isinstance(p, (int, float)) else None
        retained.append({**pick, "rule": rule, "mu": mu, "median": median,
                         "signed_buffer": buffer, "p_over_model": p_over})
    return retained, shadow, excluded


def v3_day(picks: list[dict], sidecars: dict) -> tuple[list[dict], list[dict], list[dict]]:
    """v2 全部門檻，另加得分緩衝 ≥1.5。"""
    return v2_day(picks, sidecars, V3_MIN_BUFFER, V3_RULE)


def backfill_pick(odds: dict, legs: list, rows: list, prob: str = "p_final", *, v3: bool = False) -> dict | None:
    """補位（EXP-20261222-42，Kelvin 批）：正選俾 v2 剔走之後，同場過到 v2 全部門檻嘅注入面 edge 最高嗰注。

    計入正式精選；用獨立 rule，v2 forward 唔會讀到。"""
    from .slips.policies import policy
    config = policy("featured_ou")
    pool = [c for c in candidates(odds, legs, prob) if c["edge"] >= config["min_edge"] and c["price"] <= config["price_max"]]
    for pick in sorted(pool, key=lambda c: (c["edge"], c["player"], c["market"], -c["ou_line"], c["side"]), reverse=True):
        kept, _, _ = (v3_day if v3 else v2_day)([pick], {None: {"legs": rows}})
        if kept:
            return {**kept[0], "rule": BACKFILL_V2_RULE if v3 else BACKFILL_RULE}
    return None


# Sportsbet's own wording, so a pick can be found on the site: market "{Player} - Points",
# selection "Under 9.5".  Display only — it is not part of the frozen rule.
SPORTSBET_STAT = {"PTS": "Points", "REB": "Rebounds", "AST": "Assists", "3PM": "Made Threes"}


def describe(pick: dict) -> str:
    side = "Over" if pick["side"] == "over" else "Under"
    stat = SPORTSBET_STAT.get(pick.get("stat"), pick.get("stat"))
    return f"{pick['player']} - {stat}｜{side} {pick['ou_line']:g}"
