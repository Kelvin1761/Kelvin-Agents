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


def probability_label(trial):
    if trial:
        return "大細盤精選：市場＋新模型（缺資料時用原有機率）"
    return "大細盤精選：原有里程碑模型（按分鐘資料用 MS4／MS3／MS2，缺資料時用 MS 或 C）"


def fallback_reason(code):
    reason = str(code or "")
    if reason.startswith("package:"):
        reason = reason[len("package:"):]
    explanations = {"history_incomplete": "歷史數據未齊", "no_package_features": "封存包缺少新底資料",
                    "below_15_minutes": "球員預計上陣少於 15 分鐘", "history_lt5": "球員歷史少於五場",
                    "game_missing_features": "有盤口球員缺少特徵或盤口超出模型範圍",
                    "not_m3": "呢條盤口未用 M3", "model_unavailable": "新底模型檔不可用",
                    "prior_unavailable": "往季資料檔不可用", "unsupported_season_type": "新底未支援呢類賽事",
                    "error": "新底資料抽取失敗"}
    category, sep, detail = reason.partition(":")
    text = explanations.get(category, category or "封存未有原因")
    return f"{text}（{detail}）" if sep else text


def base_disclosure(official, legs):
    """Use the selected leg for the card, and every scoreable leg for a whole-game outage."""
    picks = official.get("featured") or official.get("featured_backfill") or []
    chosen = picks[:1] or legs
    sources = {row.get("official_source") for row in chosen}
    source = "new_base" if "new_base" in sources else "legacy" if sources == {"legacy"} else "unknown"
    reasons = {row.get("official_reason") for row in chosen if row.get("official_source") == "legacy"}
    if "game_missing_features" in reasons:
        # Other players' legs often carry the underlying player-level cause.
        reasons.update(row.get("official_reason") for row in legs)
        reasons.discard(None)
        if len(reasons) > 1:
            reasons.discard("game_missing_features")
    return {"source": source, "reason": "、".join(sorted({fallback_reason(r) for r in reasons})),
            "all_legacy": source == "legacy" and bool(legs) and
                          all(row.get("official_source") == "legacy" for row in legs)}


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
