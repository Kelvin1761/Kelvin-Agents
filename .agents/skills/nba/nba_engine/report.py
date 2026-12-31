"""Write one game's analysis: Game_<tag>_Full_Analysis.md and its .market_legs.json sidecar.

The sidecar is the only machine contract: the dashboard, publication firewall, ledger, SGM
summary and reflector read only it (bound to the report by ``report_sha256``). The Markdown
is for people and free-form; nothing parses it.
SGM and milestone probabilities use ``Leg.p_final``. The official featured card has its own probability.
"""
from __future__ import annotations

import hashlib
import json
import math
import os

from . import featured, model
from .slips.pricing import MIN_SGM_PRICE
from .slips.joint import all_hit
from .slips.payout import expected_value
from .legs import MARKET, Leg
from nba_identity import leg_identity

SCHEMA = "nba-market-eval-legs/v1"
ENGINE_ID = "nba_engine:ms2+b2"
STRATEGY_PROFILE = "banker-steady-c-ms2-v1"   # the dashboard/ledger key for the formal banker line
STEADY_MARKER = f"正式穩膽政策：{STRATEGY_PROFILE}"
DISCLAIMER = ("正式穩膽 = steady（C，EXP-20261129-10）：命中率產品線，模型預期 EV 為負；"
              "固定 $1 平注；累計 −10u 或 60 注後 ROI 上限 <0 自動暫停。")


def _pct(x):
    return "—" if x is None else f"{100 * x:.1f}%"


def _round(x, digits=4):
    return None if x is None else round(x, digits)


def joint(combo) -> float:
    return all_hit(leg.p_final for leg in combo)


def leg_row(i: int, leg: Leg) -> str:
    p = leg.p_final
    return (f"| 🧩 {i} | {leg.desc} | @{leg.price:g} | {_pct(leg.hit_l10)} | {_pct(p)} | "
            f"{100 * (p - leg.market):+.1f}% | {100 * (expected_value(p, leg.price)):+.1f}% | CoV {leg.cov:.2f} |")


def heading(combo, price) -> str:
    """Combo 1's title line; the sidecar carries it so nobody parses it from the Markdown."""
    return f"🛡️ 組合 1: Banker SGM（{len(combo)} Legs）— 組合賠率 @{price:g}"


def _featured_desc(pick: dict) -> str:
    from .featured import describe
    return describe(pick)


def render(odds, package, legs, combo, quote, diagnostics, paused=None) -> str:
    meta = package.get("meta") or {}
    official = diagnostics.get("featured_official")
    base = featured.base_disclosure(official, [{"player": leg.player, **leg.official_fields()} for leg in legs]) if official else {}
    out = [f"# 🏀 {odds['away_team']} @ {odds['home_team']} — NBA Wong Choi", "",
           f"> SPORTSBET_LIVE | 賠率擷取 {odds.get('extraction_time')} | 開賽 {odds.get('event_start_time')}",
           f"> season_phase: {meta.get('season_phase')} | roster_season: {meta.get('roster_season')} | "
           f"L10_ORDER:newest_first | SPORTSBET_MILESTONE_OVER_ONLY",
           f"> 引擎版本: {ENGINE_ID} | {featured.probability_label(base.get('source'))} | SGM 用里程碑機率 | 數據來源: ESPN", "",
           "## 🎰 SGM Parlay 組合 (Python Auto-Selection)", "",
           f"> 📌 {STEADY_MARKER} — {DISCLAIMER}"]
    if paused:
        out.append(f"> ⛔ 正式穩膽停損暫停中（{paused}）；今日 NO BET。")
    if meta.get("season_phase") == "PRESEASON":
        out.append("> ⛔ NO BET — PRESEASON SHADOW ONLY：季前賽只作分析，禁止投注。")
    out.append("")
    price = (quote or {}).get("decimal_odds")
    if combo and price:
        p = joint(combo)
        out += [f"### {heading(combo, price)}", "",
                f"揀法：{diagnostics.get('rule')} | 模型組合命中率 {_pct(p)} | 真實 SGM 報價 @{price:g} | "
                f"模型 EV {100 * (expected_value(p, price)):+.1f}%" + ("（模型預期 EV 為負）" if p * price <= 1 else ""), "",
                "| # | 選項 | 賠率 | L10 命中 | 模型機率 | Edge | EV | 波幅 |",
                "|---|---|---|---|---|---|---|---|"]
        out += [leg_row(i, leg) for i, leg in enumerate(combo, 1)]
        out += ["", "固定 $1 平注。"]
    else:
        out += ["### 🛡️ 組合 1: NO BET", "", f"原因：{diagnostics.get('no_bet_reason', 'no_combo')}"]
    pick = (official["featured"] or official["featured_backfill"] or [None])[0] if official else diagnostics.get("featured")
    out += ["", "## ⭐ 大細盤精選（紙上盤，EXP-20261110-01）", "",
            "> 前向測試：未證實賺錢，唔好落真錢。每場一注、每日最多 10 注。", ""]
    if official:
        badge = featured.trial_badge([pick]) if pick else None
        if badge:
            when = featured.absence_list_time(package) if badge["label"] == featured.ABSENCE_LABEL else None
            out += [f"> {badge['label']}｜{badge['tooltip']}" + (f"｜{when}" if when else ""), ""]
        elif base["source"] == "legacy":
            out += [f"> 退回舊底：{base['reason']}", ""]
        if base.get("excluded_players"):
            out += ["> " + "；".join(base["excluded_players"]), ""]
        if base.get("absence_reason"):                    # 覆核甲 4：冇精選嘅場都要印退回現行新底原因
            out += [f"> {base['absence_reason']}", ""]
    if pick:
        suffix = "（補位）" if official and not official["featured"] else ""
        ev = f"｜模型 EV {100 * pick['ev']:+.1f}%" if official and pick.get("ev") is not None else ""
        out += [f"**{_featured_desc(pick)} @{pick['price']:g}**{suffix} — 模型 {_pct(pick['p_model'])}｜"
                f"去水市場 {_pct(pick['p_fair'])}｜edge {100 * pick['edge']:+.1f}pp{ev}"]
    elif not official and diagnostics.get("featured_backfill"):
        pick = diagnostics["featured_backfill"]
        out += [f"**{_featured_desc(pick)} @{pick['price']:g}**（補位）— 模型 {_pct(pick['p_model'])}｜"
                f"去水市場 {_pct(pick['p_fair'])}｜edge {100 * pick['edge']:+.1f}pp"]
    else:
        v3 = "featured_v3_exclusions" in diagnostics
        exclusions = (official or diagnostics).get("featured_v3_exclusions" if v3 else "featured_v2_exclusions") or []
        reasons = {"signed_buffer_below_0.5": "緩衝不足", "signed_buffer_below_1.5": "得分緩衝不足 1.5", "median_direction_mismatch": "方向唔一致", "mean_direction_mismatch": "方向唔一致", "unknown": "輸入 unknown"}
        if exclusions:
            out += [("v3" if v3 else "v2") + " 剔除：" + "、".join(reasons.get(e.get("reason"), "輸入 unknown") for e in exclusions)]
        else:
            out += ["今場冇大細盤 edge ≥ 5pp。"]
    out += ["", "## 📊 全部盤口（按模型機率）", "",
            "| 選項 | 賠率 | 市場 | 模型 | 季度模型 S | L10 | L5 | 平均 | 分鐘 | 備註 |",
            "|---|---|---|---|---|---|---|---|---|---|"]
    for leg in sorted(legs, key=lambda l: -(l.p_final or 0))[:40]:
        notes = ", ".join(leg.flags + ([leg.availability] if leg.availability != "ok" else []))
        out.append(f"| {leg.desc} | @{leg.price:g} | {_pct(leg.market)} | {_pct(leg.p_final)} | {_pct(leg.p_s)} | "
                   f"{_pct(leg.hit_l10)} | {_pct(leg.hit_l5)} | {leg.avg:g} | {leg.minutes_l10:g} | {notes} |")
    skipped = ", ".join(f"{k} {v}" for k, v in sorted(diagnostics.get("skipped", {}).items()))
    out += ["", f"> 盤口 {diagnostics.get('candidates', len(legs))} 條；略過球員：{skipped or '無'}", "",
            "未填寫項目 殘留: 0", ""]
    return "\n".join(out)


# Contract strings the dashboard tracking reads (nba_tracking._research_card,
# nba_latest_analysis): candidate_id 'steady' and this version allow 2-4 legs.
RESEARCH_VERSION = "banker-ev-shadow-v1"


def research_record(proposal, quote, verified, paused=None) -> dict:
    """A quoted OBSERVE record for either the published or shadow selection."""
    p = joint(proposal)
    price = (quote or {}).get("decimal_odds") if verified else None
    reasons = ["穩膽研究記錄：保留揀選組合同報價；停損暫停期間照記錄。正式注以組合 1 為準。"]
    if not verified:
        reasons.append("未取得有效 Sportsbet 組合報價。")
    elif price < MIN_SGM_PRICE:
        reasons.append(f"真實組合價低於穩膽最低{MIN_SGM_PRICE}倍。")
    if paused:
        reasons.append(f"正式穩膽停損暫停中（{paused}）。")
    ev = round(expected_value(p, price), 6) if price else None
    if ev is not None and ev <= 0:
        reasons.append("按真實組合價計算模型 EV 非正：命中率產品線，見 EXP-20261027-21。")
    return {"candidate_id": "steady", "label": "穩膽研究記錄", "version": RESEARCH_VERSION,
            "analysis_only": True, "decision": "OBSERVE", "odds": price, "sgm_quote": quote or {},
            "quote_verified_at_generation": bool(verified), "model_probability": round(p, 6),
            "expected_value": ev, "reasons": reasons,
            "legs": [{"player": l.player, "team": l.team, **leg_identity(l), "market": MARKET[l.stat], "category": l.label,
                      "line": l.line, "side": "over", "price": l.price, "odds": l.price, "selection": l.desc,
                      "model_probability": round(l.p_final, 4), "l10_hit_rate": l.hit_l10} for l in proposal]}


def sidecar(report_text, odds, package, legs, combo, quote, diagnostics) -> dict:
    diagnostics = dict(diagnostics)
    research = diagnostics.pop("research", None)
    official = diagnostics.pop("featured_official", None)
    estimates = diagnostics.pop("new_base_estimates", None)
    by_leg = {(l.player, l.team, MARKET[l.stat], l.line): l for l in legs}
    meta = package.get("meta") or {}
    model_id = model.probability_model_id()
    picked = {(l.player, l.stat, l.line) for l in combo}
    combos = []
    if combo and quote and quote.get("status") == "ok":
        p = round(joint(combo), 10)
        combos.append({
            "combo_id": "1", "selection_rule": diagnostics.get("rule"),
            "heading": heading(combo, quote["decimal_odds"]),
            "legs": [{"market_type": "PLAYER_MILESTONE", "player": l.player, "team": l.team, **leg_identity(l),
                      "market": MARKET[l.stat], "line": l.line, "side": "over", "price": l.price,
                      "p_final": round(l.p_final, 4), "desc": l.desc} for l in combo],
            "product_of_leg_prices": round(math.prod(l.price for l in combo), 4),
            "naive_joint_prob": p, "correlation_penalty": 0.0, "adjusted_joint_prob": p,
            "combo_ev_pct": round(100 * (expected_value(p, quote["decimal_odds"])), 2),
            "sportsbet_sgm_price": quote["decimal_odds"], "sportsbet_sgm_status": "ok", "sgm_quote": quote,
        })
    return {
        "schema_version": SCHEMA, "engine": ENGINE_ID,
        "report_sha256": hashlib.sha256(report_text.encode("utf-8")).hexdigest(),
        "odds_extraction_time": odds.get("extraction_time"),
        "captured_at_utc": odds.get("captured_at_utc"),
        "two_way_legs": [{"player": c["player"], "team": c["team"], **leg_identity(c), "market": c["market"],
                          "line": c["ou_line"], "side": c["side"], "price": c["price"],
                          "p_final": c["p_model"], "engine": ENGINE_ID,
                          **by_leg[c["player"], c["team"], c["market"], c["milestone_line"]].official_fields(c["side"], digits=4),
                          "probability_model_id": next((l.probability_model_id for l in legs if l.player == c["player"] and l.team == c["team"] and MARKET[l.stat] == c["market"] and l.line == c["milestone_line"]), model_id)}
                         for c in featured.candidates(odds, legs)],
        "sportsbet_event_id": odds.get("sportsbet_event_id"),
        "event_start_time": odds.get("event_start_time"),
        "game_date": meta.get("date"), "away": odds["away_team"], "home": odds["home_team"],
        "season_phase": meta.get("season_phase"), "strategy_profile": STRATEGY_PROFILE,
        "sgm_rule": diagnostics.get("sgm_rule"),
        "legs": [{"player": l.player, "team": l.team, **leg_identity(l), "market": MARKET[l.stat], "line": l.line, "side": "over",
                  "price": l.price, "p_final": _round(l.p_final), "p_market": _round(l.market),
                  "p_c": _round(l.p_c), "p_s": _round(l.p_s), "p_ms": _round(l.p_ms),
                  "p_s2": _round(l.p_s2), "p_ms2": _round(l.p_ms2), "p_legacy": _round(l.p_legacy), "minutes_ratio": l.minutes_ratio,
                  "p_s4": _round(l.p_s4), "p_ms4": _round(l.p_ms4), "p_ms2_m2": _round(l.p_ms2_m2), "minutes_ratio_m3": l.minutes_ratio_m3, "first_game_out_pool": l.first_game_out_pool, "returning_pool": l.returning_pool,
                  **l.official_fields(digits=4),
                  "p_s3": _round(l.p_s3), "p_ms3": _round(l.p_ms3), "minutes_ratio_m2": l.minutes_ratio_m2, "pool_persist": l.pool_persist,
                  "p_l10_base_rate": l.hit_l10, "hit_l5": l.hit_l5, "cov": l.cov, "availability": l.availability,
                  "flags": l.flags, "engine": ENGINE_ID, "probability_model_id": l.probability_model_id, "legacy_probability_model_id": model.legacy_probability_model_id(),
                  # Display only (dashboard「點解揀」): what the leg was priced from.
                  "explain": {"opponent": l.opponent, "l10": l.l10, "avg": l.avg, "median": l.median,
                              "minutes_l10": l.minutes_l10, "expect": l.expect},
                  "picked": (l.player, l.stat, l.line) in picked,
                  "picked_in": ["1"] if (l.player, l.stat, l.line) in picked else []} for l in legs],
        "combos": combos,
        "quote_attempts": {"1": quote} if quote else {},
        "review_candidates": [research] if research else [],
        "selection_diagnostics": diagnostics,
        **({"new_base_estimates": estimates} if estimates else {}),
        **({"featured_official": official} if official else {}),
        "featured": [diagnostics["featured"]] if diagnostics.get("featured") else [],
        **({"featured_v1_shadow": [diagnostics["featured_v1_shadow"]] if diagnostics.get("featured_v1_shadow") else [],
            "featured_v2_exclusions": diagnostics.get("featured_v2_exclusions", [])}
           if "featured_v1_shadow" in diagnostics else {}),
        # EXP-20261223-14：v3 上卡之後，v2 整張卡（正選＋補位）只作背後比較
        **({"featured_v2_shadow": [diagnostics["featured_v2_shadow"]] if diagnostics["featured_v2_shadow"] else [],
            "featured_v2_backfill_shadow": [diagnostics["featured_v2_backfill_shadow"]] if diagnostics.get("featured_v2_backfill_shadow") else [],
            "featured_v3_exclusions": diagnostics.get("featured_v3_exclusions", [])}
           if "featured_v2_shadow" in diagnostics else {}),
        # 補位（EXP-20261222-42）：分開一欄，等凍結嘅 v2 forward 只讀 featured；發佈面計入精選
        **({"featured_backfill": [diagnostics["featured_backfill"]]} if diagnostics.get("featured_backfill") else {}),
        "featured_legacy": [diagnostics["featured_legacy"]] if diagnostics.get("featured_legacy") else [],
        "availability": {"meta": dict(meta), "injuries": package.get("injuries") or {}},
    }


def write(output_path: str, report_text: str, payload: dict) -> None:
    for path, text in ((output_path, report_text),
                       (output_path + ".market_legs.json",
                        json.dumps(payload, ensure_ascii=False, sort_keys=True, allow_nan=False))):
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, path)
