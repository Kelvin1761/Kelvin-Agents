from __future__ import annotations

import math
from dataclasses import dataclass

from tennis_wc.model import ml_alone, past_odds
from tennis_wc.model.features.elo import elo_probability


# Backbone: the walk-forward-calibrated Elo blend (0.65 surface + 0.35 overall)
# scores ~62% favourite accuracy on 11.5k historical matches on its own. It is
# the trusted base probability; everything else only nudges it.
ELO_BACKBONE_WEIGHTS = {
    "surface_elo_edge": 0.65,
    "overall_elo_edge": 0.35,
}

# Nudge gains in logit units per unit of (component_probability - 0.5). A neutral
# component (0.5) adds 0. Gains are deliberately modest so secondary signals
# adjust the Elo base rather than override it. serve/return carries the most
# weight because hold/break is the strongest non-Elo match signal.
# (injury_penalty removed 2026-07-12: no injury data source exists — the
# component was permanently neutral with gain 0.0.)
NUDGE_GAINS = {
    "serve_return_edge": 1.10,
    "recent_form_edge": 0.55,
    "opponent_rank_bucket_edge": 0.55,
    "tournament_level_edge": 0.35,
    "round_performance_edge": 0.20,
    "big_match_edge": 0.20,
    "pressure_edge": 0.30,
    "head_to_head_edge": 0.45,
    "fatigue_edge": 0.30,
}

# Component weights as surfaced in reports/diagnostics. These are the ACTUAL
# influence numbers — backbone shares for the Elo components, logit nudge gains
# for the rest. (The old hand-picked "display weights" dict was decorative and
# misranked factors in the report's 支持因素 lines, e.g. H2H shown at 0.03
# while its real gain is 0.45; removed 2026-07-12.)
WEIGHTS = {**ELO_BACKBONE_WEIGHTS, **NUDGE_GAINS}

# SHADOW backbone (EXP-20261009-01): start-of-day Elo from
# `player_elo_history_v2` and a 0.35 surface share. Over 2019-2025 walk-forward
# it beats production's backbone on every fold (confirm fold 2024-25 Delta
# log-loss -0.0052 [-0.0062, -0.0042]). Priced and stored beside the old
# backbone on every match; since 2026-12-24 it IS production (on trial) through
# ELO_VERSION below, with the old backbone kept as the rollback comparison.
SHADOW_BACKBONE_VERSION = "elo-v2-start-of-day.surface-0.35"
SHADOW_SURFACE_WEIGHT = 0.35

# 正式版用邊套實力分（EXP-20261224-38，D5）。v2 = 上面嗰套，只喺兩位球員都有開波前評分時用，
# 否則成場照用舊版，唔會兩把尺撈埋；兩套都會寫低，方便撤回監察。退回 = 改返 "v1"。
# Kelvin 2026-12-24 批（D5「d5 ok」），試上線；撤回監察見 select/elo_forward.py。
ELO_VERSION = "v2"
ELO_V2_SINCE: str | None = "2026-12-28"   # D6 補完賽果、由頭重建之後先計（預測最早提前 3 日出）
ELO_V2_LABEL = "實力分用開波前最新評分・試上線"

# Cap the total nudge so secondary signals cannot fully override the Elo base.
_MAX_TOTAL_NUDGE = 1.20


def _logit(probability: float) -> float:
    p = min(max(probability, 1e-6), 1 - 1e-6)
    return math.log(p / (1 - p))


def _sigmoid(value: float) -> float:
    return 1.0 / (1.0 + math.exp(-value))


@dataclass(frozen=True)
class Component:
    name: str
    probability: float
    weight: float
    reason: str
    warnings: tuple[str, ...] = ()


def _value(payload, default=None):
    if isinstance(payload, dict) and "value" in payload:
        return payload["value"]
    return payload if payload is not None else default


def _provenance_warnings(payload) -> tuple[str, ...]:
    if isinstance(payload, dict):
        provenance = payload.get("provenance") or {}
        return tuple(provenance.get("warnings") or ())
    return ()


def _clamp(value: float, low: float = 0.05, high: float = 0.95) -> float:
    return max(low, min(high, value))


def _rate_component(a_rate: float | None, b_rate: float | None, name: str, weight: float,
                    extra_warnings: tuple[str, ...] = ()) -> Component:
    """`extra_warnings` records an input that was absent even when a rate was
    still computable -- the rank buckets fall back to an UNKNOWN bucket rather
    than to None, so without this the component looks fully informed."""
    if a_rate is None or b_rate is None:
        return Component(name, 0.5, weight, f"{name}: missing rate, neutralised",
                         tuple(sorted({"missing_rate", *extra_warnings})))
    return Component(name, _clamp(0.5 + (a_rate - b_rate) / 2), weight,
                     f"{name}: compared shrinked rates", tuple(sorted(extra_warnings)))


def select_relevant_rank_bucket(opponent_rank: int | None) -> str:
    if opponent_rank is None:
        return "UNKNOWN"
    if opponent_rank <= 10:
        return "TOP_10"
    if opponent_rank <= 25:
        return "TOP_25"
    if opponent_rank <= 50:
        return "TOP_50"
    if opponent_rank <= 100:
        return "TOP_100"
    if opponent_rank <= 200:
        return "RANK_101_200"
    return "RANK_201_PLUS"


def _bucket_rate(player: dict, bucket: str) -> float | None:
    bucket_payload = player.get("opponent_rank_buckets", {}).get(bucket, {})
    # Prefer the shrinked rate; fall back to raw only when it is genuinely
    # absent. A legitimate 0.0 must NOT be treated as missing (the old `or`
    # discarded a real 0.0 win rate and defeated the shrinkage step).
    shrinked = _value(bucket_payload.get("shrinked_win_rate"))
    if shrinked is not None:
        return shrinked
    return _value(bucket_payload.get("win_rate"))


def _component_probabilities(feature_snapshot: dict) -> list[Component]:
    a = feature_snapshot["player_a"]
    b = feature_snapshot["player_b"]

    a_surface_elo = _value(a.get("surface_elo"))
    b_surface_elo = _value(b.get("surface_elo"))
    a_overall_elo = _value(a.get("overall_elo"))
    b_overall_elo = _value(b.get("overall_elo"))
    # An unknown court is not a court. When `match_context.surface` is missing,
    # `get_surface_elo` returns the OVERALL rating as its fallback and
    # `_elo_as_of` does the same, so `surface_elo` silently equals
    # `overall_elo`: the surface component keeps its full backbone weight while
    # carrying no information the overall component does not already have, and
    # nothing anywhere says so.
    #
    # Measured 2026-08-29 on the 866 graded, tier-bettable, complete-input
    # fixtures -- the population a bet is actually chosen from -- after folding
    # `tournament_levels.surface` to one case and recovering surfaces from
    # sibling events:
    #
    #     hard      n=318  Delta logloss  +0.0157  [-0.0231, +0.0525]  level
    #     clay      n=302                 +0.0318  [+0.0030, +0.0618]  MARKET WINS
    #     grass     n=202                 -0.0172  [-0.0687, +0.0289]  level
    #     unknown   n= 44                   too few to measure
    #
    # A first pass at this read the deficit as sitting entirely on unknown
    # surface (+0.0667). It did not: the buckets had been split by string case
    # and 153 of the 866 fixtures were mis-sorted. The remaining deficit is on
    # CLAY, which is a modelling question and not a missing input.
    #
    # The warning is still warranted, on the mechanism: an unknown court makes
    # `surface_elo` fall back to the overall rating, so this component keeps its
    # backbone weight while duplicating one already in the blend.
    surface = feature_snapshot.get("match_context", {}).get("surface")
    if isinstance(surface, dict):
        surface = surface.get("value")
    surface_missing = not str(surface or "").strip()
    surface_elo_warnings = tuple(
        sorted(set([*_provenance_warnings(a.get("surface_elo")),
                    *_provenance_warnings(b.get("surface_elo")),
                    *(("missing_surface",) if surface_missing else ())]))
    )
    overall_elo_warnings = tuple(
        sorted(set([*_provenance_warnings(a.get("overall_elo")), *_provenance_warnings(b.get("overall_elo"))]))
    )

    components: list[Component] = []
    if a_surface_elo is not None and b_surface_elo is not None:
        components.append(
            Component(
                "surface_elo_edge",
                elo_probability(float(a_surface_elo), float(b_surface_elo)),
                WEIGHTS["surface_elo_edge"],
                "Surface Elo probability from stored player rating",
                surface_elo_warnings,
            )
        )
    else:
        components.append(Component("surface_elo_edge", 0.5, WEIGHTS["surface_elo_edge"], "Missing surface Elo", ("missing_surface_elo",)))

    if a_overall_elo is not None and b_overall_elo is not None:
        components.append(
            Component(
                "overall_elo_edge",
                elo_probability(float(a_overall_elo), float(b_overall_elo)),
                WEIGHTS["overall_elo_edge"],
                "Overall Elo probability from stored player rating",
                overall_elo_warnings,
            )
        )
    else:
        components.append(Component("overall_elo_edge", 0.5, WEIGHTS["overall_elo_edge"], "Missing overall Elo", ("missing_overall_elo",)))

    a_hold = _value(a.get("tournament_level_stats", {}).get("hold_rate"))
    a_break = _value(a.get("tournament_level_stats", {}).get("break_rate"))
    b_hold = _value(b.get("tournament_level_stats", {}).get("hold_rate"))
    b_break = _value(b.get("tournament_level_stats", {}).get("break_rate"))
    if None not in {a_hold, a_break, b_hold, b_break}:
        # hold_rate = fraction of own service games held; break_rate = fraction of
        # opponent service games broken (return games won). Their average is the
        # player's overall game-win rate. Map the rate DIFFERENCE the same way as
        # every other rate component (0.5 + diff/2) so this 0.20-weight signal is
        # not twice as sensitive as the rest (the missing /2 was a scaling bug).
        a_srv_ret = (float(a_hold) + float(a_break)) / 2
        b_srv_ret = (float(b_hold) + float(b_break)) / 2
        components.append(Component("serve_return_edge", _clamp(0.5 + (a_srv_ret - b_srv_ret) / 2), WEIGHTS["serve_return_edge"], "Serve/return proxy from tournament-level stats"))
    else:
        components.append(Component("serve_return_edge", 0.5, WEIGHTS["serve_return_edge"], "Serve/return API fields incomplete", ("missing_serve_return",)))

    a_recent = _value(a.get("opponent_rank_buckets", {}).get("TOP_100", {}).get("shrinked_win_rate"))
    b_recent = _value(b.get("opponent_rank_buckets", {}).get("TOP_100", {}).get("shrinked_win_rate"))
    components.append(_rate_component(a_recent, b_recent, "recent_form_edge", WEIGHTS["recent_form_edge"]))

    a_rank = _value(a.get("current_rank"))
    b_rank = _value(b.get("current_rank"))
    # A missing rank had no warning at all: `select_relevant_rank_bucket(None)`
    # returns "UNKNOWN", the component reads that bucket's win rate and nudges
    # the probability as though it had learned something. `current_rank` is one
    # of only four inputs here that is not a re-slice of past results, and it is
    # absent on 41.2% of as-of player-sides -- so the one place the model could
    # say "I was not given this" said nothing, and the output was
    # indistinguishable from an informed one.
    rank_warnings = tuple(
        sorted({name for name, rank in (("missing_current_rank_a", a_rank),
                                        ("missing_current_rank_b", b_rank))
                if rank is None})
    )
    components.append(
        _rate_component(
            _bucket_rate(a, select_relevant_rank_bucket(b_rank)),
            _bucket_rate(b, select_relevant_rank_bucket(a_rank)),
            "opponent_rank_bucket_edge",
            WEIGHTS["opponent_rank_bucket_edge"],
            extra_warnings=rank_warnings,
        )
    )
    components.append(
        _rate_component(
            _value(a.get("tournament_level_stats", {}).get("shrinked_win_rate")),
            _value(b.get("tournament_level_stats", {}).get("shrinked_win_rate")),
            "tournament_level_edge",
            WEIGHTS["tournament_level_edge"],
        )
    )
    # Round metadata is unreliable for many fixtures (provisional Sportsbet
    # fixtures carry no confirmed round). When the round is UNKNOWN,
    # calculate_round_stats silently buckets on the player's OTHER unknown-round
    # history, producing a win-rate that has nothing to do with real round
    # context. Treat that as no signal instead of letting a heuristic nudge the
    # price — this matches the report's own "未有可靠來源前唔應該用 heuristic" gate.
    round_code = str(_value(feature_snapshot.get("match_context", {}).get("round")) or "").upper()
    if not round_code or round_code == "UNKNOWN":
        components.append(
            Component(
                "round_performance_edge",
                0.5,
                WEIGHTS["round_performance_edge"],
                "Round metadata unconfirmed; neutralised",
                ("round_unknown",),
            )
        )
    else:
        components.append(
            _rate_component(
                _value(a.get("round_stats", {}).get("shrinked_win_rate")),
                _value(b.get("round_stats", {}).get("shrinked_win_rate")),
                "round_performance_edge",
                WEIGHTS["round_performance_edge"],
            )
        )
    components.append(
        _rate_component(
            _value(a.get("big_match_stats", {}).get("win_rate")),
            _value(b.get("big_match_stats", {}).get("win_rate")),
            "big_match_edge",
            WEIGHTS["big_match_edge"],
        )
    )
    components.append(
        _rate_component(
            _value(a.get("pressure_stats", {}).get("pressure_score")),
            _value(b.get("pressure_stats", {}).get("pressure_score")),
            "pressure_edge",
            WEIGHTS["pressure_edge"],
        )
    )
    h2h_a = _value(a.get("head_to_head", {}).get("win_rate"))
    h2h_b = _value(b.get("head_to_head", {}).get("win_rate"))
    h2h_matches = min(
        int(_value(a.get("head_to_head", {}).get("sample_size"), 0) or 0),
        int(_value(b.get("head_to_head", {}).get("sample_size"), 0) or 0),
    )
    if h2h_a is not None and h2h_b is not None and h2h_matches >= 3:
        components.append(_rate_component(h2h_a, h2h_b, "head_to_head_edge", WEIGHTS["head_to_head_edge"]))
    else:
        components.append(Component("head_to_head_edge", 0.5, WEIGHTS["head_to_head_edge"], "H2H sample below 3; neutralised", ("low_h2h_sample",)))
    a_rest = _value(a.get("fatigue", {}).get("rest_days"))
    b_rest = _value(b.get("fatigue", {}).get("rest_days"))
    if a_rest is not None and b_rest is not None:
        rest_diff = max(-7.0, min(7.0, float(a_rest) - float(b_rest)))
        components.append(Component("fatigue_edge", _clamp(0.5 + rest_diff * 0.015, 0.40, 0.60), WEIGHTS["fatigue_edge"], "Rest-days differential from match history"))
    else:
        components.append(Component("fatigue_edge", 0.5, WEIGHTS["fatigue_edge"], "Fatigue rest-days unavailable; neutralised", ("fatigue_unknown",)))
    return components


def _combine_components(components: list[Component]) -> tuple[float, float, float]:
    """
    Logit-space combiner: a calibrated Elo backbone plus modest nudges.

    Returns (probability_a, elo_base_logit, total_nudge).

    Why not a linear average of probabilities? Every component is anchored at
    0.5, so averaging ten components (most neutral) drags a strong Elo edge back
    toward a coin flip and renormalising over active components made *sparser*
    data look *more* confident. Here neutral (0.5) components contribute exactly
    0 in logit space, so they neither dilute nor inflate. The Elo blend is the
    trusted base; secondary signals only nudge it.
    """
    by_name = {component.name: component for component in components}

    # --- Elo backbone (renormalised over whichever Elo components are present) ---
    base_logit = 0.0
    backbone_weight = 0.0
    for name, weight in ELO_BACKBONE_WEIGHTS.items():
        component = by_name.get(name)
        if component is None or not _is_active_component(component):
            continue
        base_logit += weight * _logit(component.probability)
        backbone_weight += weight
    if backbone_weight > 0:
        base_logit /= backbone_weight  # average of available Elo logits

    # --- Nudges from secondary signals (neutral components add 0) ---
    total_nudge = 0.0
    for name, gain in NUDGE_GAINS.items():
        if gain == 0.0:
            continue
        component = by_name.get(name)
        if component is None or not _is_active_component(component):
            continue
        total_nudge += gain * (component.probability - 0.5)
    total_nudge = max(-_MAX_TOTAL_NUDGE, min(_MAX_TOTAL_NUDGE, total_nudge))

    # When the Elo backbone is missing, fall back to the nudges alone (still
    # shrunk because each gain is modest and there is no strong base).
    probability_a = _clamp(_sigmoid(base_logit + total_nudge), 0.02, 0.98)
    return probability_a, base_logit, total_nudge


def predict_match_probability(feature_snapshot: dict) -> dict:
    components = _component_probabilities(feature_snapshot)
    probability_a, base_logit, total_nudge = _combine_components(components)
    shadow = _shadow_prediction(feature_snapshot, total_nudge)
    versions: dict = {"shadow": shadow}
    if ELO_VERSION == "v2" and shadow is not None:
        versions = {"elo_version": "v2",
                    "rollback": {"version": "v1", "elo_base_logit": round(base_logit, 6),
                                 "player_a_probability": round(probability_a, 6)}}
        probability_a, base_logit = shadow["player_a_probability"], shadow["elo_base_logit"]
        components = _with_v2_backbone(components, feature_snapshot["shadow_backbone"])
    if ELO_VERSION == "v2":
        versions["elo_code"] = "v2"      # 定價嗰刻行緊邊版 code（退返舊版嗰場都有）：精選靠佢剔走切版前嘅舊價
    if ml_alone.enabled():
        # EXP-20261227-02 A 試上線：正式勝率用機器學習；舊公式（上面計好嗰個）照記，撤回監察兩個都要
        ml = ml_alone.apply(feature_snapshot.get("ml_alone_inputs"))
        if ml["used"]:
            ml["formula_probability"] = probability_a
            probability_a = ml["probability"]
        if past_odds.enabled():
            # EXP-20270102-17 試上線（D39）：A 用咗而且喺範圍內，混合就係正式勝率；ml_alone.probability 照記 A 本身
            if ml["used"]:
                level = (feature_snapshot.get("match_context") or {}).get("level")
                po = past_odds.apply(ml["logit"], feature_snapshot.get("past_odds_inputs"),
                                     feature_snapshot.get("ml_alone_inputs"), level.get("value") if isinstance(level, dict) else level)
                po["base_probability"] = ml["probability"]
                probability_a = po["probability"]
            else:
                po = {"experiment": past_odds.EXPERIMENT, "used": False,
                      "reason": f"機器學習 A 未用（{ml.get('reason')}），冇 A logit 唔套用"}
            versions["past_odds"] = po
        versions["ml_alone"] = ml
    active_components = [component for component in components if _is_active_component(component)]
    total_weight = sum(component.weight for component in active_components)
    return {
        **versions,
        "player_a_probability": probability_a,
        "player_b_probability": 1 - probability_a,
        "active_weight": total_weight,
        "elo_base_logit": round(base_logit, 6),
        "total_nudge_logit": round(total_nudge, 6),
        "components": [
            {
                "name": component.name,
                "probability": component.probability,
                "weight": component.weight,
                "active": _is_active_component(component),
                "reason": component.reason,
                "warnings": list(component.warnings),
            }
            for component in components
        ],
    }


def _shadow_edges(backbone: dict) -> tuple[float, float] | None:
    """(場地, 整體) 勝算；任何一位冇開波前整體評分就 None。"""
    a, b = backbone["player_a"], backbone["player_b"]
    if a.get("overall") is None or b.get("overall") is None:
        return None
    a_surface = a.get("surface") if a.get("surface") is not None else a["overall"]
    b_surface = b.get("surface") if b.get("surface") is not None else b["overall"]
    return (elo_probability(float(a_surface), float(b_surface)),
            elo_probability(float(a["overall"]), float(b["overall"])))


def _with_v2_backbone(components: list[Component], backbone: dict) -> list[Component]:
    """顯示同有效比重都跟正式版實際用嗰套評分。"""
    p_surface, p_overall = _shadow_edges(backbone)
    swap = {"surface_elo_edge": (p_surface, SHADOW_SURFACE_WEIGHT),
            "overall_elo_edge": (p_overall, 1 - SHADOW_SURFACE_WEIGHT)}
    missing = {"missing_surface_elo", "missing_overall_elo"}
    return [Component(c.name, *swap[c.name], "Start-of-day Elo (v2)",
                      tuple(w for w in c.warnings if w not in missing))
            if c.name in swap else c for c in components]


def _shadow_prediction(feature_snapshot: dict, total_nudge: float) -> dict | None:
    """The same nudges on the shadow backbone. None when either player has no
    start-of-day rating -- production prices those on nudges alone, and a
    comparison is only meaningful where both backbones exist."""
    try:
        shadow = feature_snapshot.get("shadow_backbone")
        if not shadow:
            return None
        edges = _shadow_edges(shadow)
        if edges is None:
            return None
        p_surface, p_overall = edges
        base = (SHADOW_SURFACE_WEIGHT * _logit(p_surface)
                + (1 - SHADOW_SURFACE_WEIGHT) * _logit(p_overall))
        probability_a = _clamp(_sigmoid(base + total_nudge), 0.02, 0.98)
        return {
            "version": SHADOW_BACKBONE_VERSION,
            "elo_base_logit": round(base, 6),
            "player_a_probability": round(probability_a, 6),
        }
    except Exception:
        return None


def _is_active_component(component: Component) -> bool:
    inactive_warnings = {
        "missing_rate",
        "missing_surface_elo",
        "missing_overall_elo",
        "missing_serve_return",
        "fatigue_unknown",
        "round_unknown",
    }
    return not any(warning in inactive_warnings for warning in component.warnings)
