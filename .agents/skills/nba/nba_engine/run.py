"""Analyse one game: Sportsbet odds + ESPN package -> report, sidecar and (maybe) a banker.

usage: python3 -m nba_engine.run --sportsbet <Sportsbet_Odds_TAG.json> \
           --extractor <nba_game_data_TAG.json> --output <Game_TAG_Full_Analysis.md>

Same arguments and outputs as the retired generate_nba_reports.py, so the orchestrator,
ledger, reflector and dashboard keep working unchanged.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

if __package__ in (None, ""):          # `python3 nba_engine/run.py` as well as `-m`
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    __package__ = "nba_engine"

from nba_sgm_quote import legs_identity, quote_combo, quote_valid  # noqa: E402
import nba_steady_policy  # noqa: E402

from . import report  # noqa: E402
from .banker import C_RULE, pool_sizes, select_b2, select_c  # noqa: E402
from .legs import MARKET, build_legs  # noqa: E402
from . import featured, new_base  # noqa: E402
from .books import MIN_SGM_PRICE, bettable  # noqa: E402,F401  （同 Ladbrokes 共用門檻）


def quote_payload(legs):
    return [{"player": l.player, "market": MARKET[l.stat], "line": l.line, "side": "over"} for l in legs]


def analyse(odds: dict, package: dict, *, quote=quote_combo, valid=quote_valid, paused=None):
    """(legs, combo, quote or None, diagnostics). The combo is non-empty only with a valid
    Sportsbet SGM quote >= 2.0 and the steady stop-loss not paused.

    The C pick is quoted even when it cannot be bet (stop-loss pause, quote under 2.0):
    diagnostics["research"] carries it as the OBSERVE record dashboard tracking follows
    the B2 comparator is recorded separately.
    """
    estimates = {}
    legs, skipped = build_legs(odds, package, estimates=estimates)
    phase = (package.get("meta") or {}).get("season_phase")
    proposal, rule = select_c(legs, phase)
    b2, b2_rule = select_b2(legs, phase)
    diagnostics = {"sgm_rule": C_RULE, "rule": rule, "skipped": skipped, "candidates": len(legs), "banker_pool": pool_sizes(legs, phase),
                   "flags": dict(Counter(f for l in legs for f in l.flags))}
    if estimates:
        diagnostics["new_base_estimates"] = estimates
    # EXP-20261110-01 大細盤精選（紙上盤）: independent of B2 / SGM, never a bet.
    diagnostics["featured"] = None if phase == "PRESEASON" else featured.game_pick(odds, legs)
    if str((package.get("meta") or {}).get("date") or "")[:10] >= "2026-12-22":
        original = diagnostics["featured"]
        diagnostics["featured_v1_shadow"] = original
        rows = [{"player": l.player, "market": MARKET[l.stat], "line": l.line,
                 "probability_model_id": l.probability_model_id,
                 "minutes_ratio": l.minutes_ratio, "minutes_ratio_m2": l.minutes_ratio_m2,
                 "minutes_ratio_m3": l.minutes_ratio_m3,
                 "explain": {"expect": l.expect}} for l in legs]
        picked, _, excluded = featured.v2_day([original] if original else [], {None: {"legs": rows}})
        diagnostics["featured"] = picked[0] if picked else None
        diagnostics["featured_v2_exclusions"] = excluded
        if original and not picked and phase != "PRESEASON":
            diagnostics["featured_backfill"] = featured.backfill_pick(odds, legs, rows)
        if featured.sydney_day(odds, package) >= featured.V3_START:   # EXP-20261223-14：正式卡用 v3，v2 整張卡留低比較
            diagnostics["featured_v2_shadow"] = diagnostics["featured"]
            diagnostics["featured_v2_backfill_shadow"] = diagnostics.pop("featured_backfill", None)
            picked, _, excluded = featured.v3_day([original] if original else [], {None: {"legs": rows}})
            diagnostics["featured"] = picked[0] if picked else None
            diagnostics["featured_v3_exclusions"] = excluded
            if original and not picked and phase != "PRESEASON":
                diagnostics["featured_backfill"] = featured.backfill_pick(odds, legs, rows, v3=True)
            if new_base.enabled() and phase != "PRESEASON":
                official = featured.game_pick(odds, legs, prob="p_official")
                kept, _, rejected = featured.v3_day([official] if official else [], {None: {"legs": rows}})
                fill = (featured.backfill_pick(odds, legs, rows, prob="p_official", v3=True)
                        if official and not kept else None)
                diagnostics["featured_official"] = {
                    "featured": kept,
                    "featured_backfill": [fill] if fill else [],
                    "featured_v1_shadow": [official] if official else [],
                    "featured_v3_exclusions": rejected,
                    **({"label": featured.NEW_BASE_LABEL, "tooltip": featured.NEW_BASE_TOOLTIP}
                       if any(p.get("official_source") == "new_base" for p in kept or ([fill] if fill else [])) else {}),
                }
    diagnostics["featured_legacy"] = None if phase == "PRESEASON" else featured.game_pick(odds, legs, prob="p_legacy")
    if phase == "PRESEASON":
        diagnostics["no_bet_reason"] = "preseason_shadow_only"
        return legs, [], None, diagnostics
    def safe_quote(payload):
        try:
            result = getattr(quote(odds, payload), "quote", None)
            if not isinstance(result, dict):
                return {"status": "quote_missing"}, False
            return result, bool(valid(result, odds, payload))
        except Exception as exc:
            return {"status": f"quote_error:{type(exc).__name__}"}, False

    q, verified = (None, False)
    if proposal:
        payload = quote_payload(proposal)
        q, verified = safe_quote(payload)
    if b2:
        shadow_payload = quote_payload(b2)
        shadow_quote, shadow_verified = ((q, verified) if proposal and legs_identity(payload) == legs_identity(shadow_payload)
                                           else safe_quote(shadow_payload))
        shadow_paused = nba_steady_policy.paused_reason()
        diagnostics["research_shadow"] = {**report.research_record(b2, shadow_quote, shadow_verified, shadow_paused), "rule": b2_rule}
    if not proposal:
        diagnostics["no_bet_reason"] = "no_c_combo"
        return legs, [], None, diagnostics
    diagnostics["research"] = report.research_record(proposal, q, verified, paused)
    if paused:
        diagnostics["no_bet_reason"] = f"steady_paused:{paused}"
        return legs, [], q, diagnostics
    if not verified or not bettable(q.get("decimal_odds")):
        diagnostics["no_bet_reason"] = f"quote_rejected:{q.get('status')}:{q.get('decimal_odds')}"
        return legs, [], q, diagnostics
    return legs, proposal, q, diagnostics


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sportsbet", required=True)
    parser.add_argument("--extractor", required=True)
    parser.add_argument("--output", required=True)
    args, _ = parser.parse_known_args(argv)   # tolerate the old generator's extra flags
    odds = json.loads(Path(args.sportsbet).read_text(encoding="utf-8"))
    package = json.loads(Path(args.extractor).read_text(encoding="utf-8"))
    paused = nba_steady_policy.paused_reason(policy=nba_steady_policy.C_POLICY)
    legs, combo, q, diagnostics = analyse(odds, package, paused=paused)
    text = report.render(odds, package, legs, combo, q, diagnostics, paused=paused)
    report.write(args.output, text, report.sidecar(text, odds, package, legs, combo, q, diagnostics))
    banker = " + ".join(l.desc for l in combo) if combo else f"NO BET ({diagnostics['no_bet_reason']})"
    print(f"{odds['away_team']}@{odds['home_team']}: {len(legs)} legs, banker={banker}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
