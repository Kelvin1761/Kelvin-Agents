from __future__ import annotations

from tennis_wc.model.segment_risk import apply_segment_risk, segment_risk
from tennis_wc.config import get_settings
from tennis_wc.model.features.market import decimal_price, implied_probability, remove_vig_two_way
from tennis_wc.model.match import predict_match_probability


def _value(payload, default=None):
    if isinstance(payload, dict) and "value" in payload:
        return payload["value"]
    return payload if payload is not None else default


def _market_odds(snapshot: dict) -> tuple[float | None, float | None]:
    market = snapshot.get("market", {})
    return _value(market.get("player_a_odds")), _value(market.get("player_b_odds"))


def _fair_odds(probability: float) -> float:
    return round(1 / probability, 4) if probability > 0 else 999.0


def _minimum_acceptable_odds(probability: float, min_edge: float) -> float:
    playable_probability = max(probability - min_edge, 0.01)
    return round(1 / playable_probability, 4)


def price_match_snapshot(snapshot: dict) -> dict:
    model = predict_match_probability(snapshot)
    odds_a, odds_b = _market_odds(snapshot)
    market_errors = list(snapshot.get("market", {}).get("errors") or [])
    if odds_a is not None and odds_b is not None and not market_errors:
        odds_a, odds_b = decimal_price(odds_a), decimal_price(odds_b)
        if odds_a is None or odds_b is None:
            market_errors.append("invalid_decimal_odds")
    if odds_a is None or odds_b is None or market_errors:
        return {
            "model": model,
            "selection_side": None,
            "selection_name": None,
            "model_probability": None,
            "fair_odds": None,
            "current_market_odds": None,
            "market_implied_probability": None,
            "no_vig_market_probability": None,
            "edge": None,
            "minimum_acceptable_odds": None,
            "errors": market_errors or ["missing_market_odds"],
        }

    prob_a = model["player_a_probability"]
    prob_b = model["player_b_probability"]
    implied_a = implied_probability(float(odds_a))
    implied_b = implied_probability(float(odds_b))
    no_vig_a, no_vig_b = remove_vig_two_way(implied_a, implied_b)

    edge_a = prob_a - no_vig_a
    edge_b = prob_b - no_vig_b
    if edge_a >= edge_b:
        side = "player_a"
        player = snapshot["player_a"]
        model_probability = prob_a
        market_odds = float(odds_a)
        implied = implied_a
        no_vig = no_vig_a
        edge = edge_a
    else:
        side = "player_b"
        player = snapshot["player_b"]
        model_probability = prob_b
        market_odds = float(odds_b)
        implied = implied_b
        no_vig = no_vig_b
        edge = edge_b

    # Single source of truth for segment risk: shrink the model probability
    # toward the market for noisy/low-data segments (WTA 250, unknown level)
    # HERE, so the single-bet card, the bet filter, the stake, and the
    # predictions-backed combos all use the same conservative number. The raw
    # market-path combo pool applies the same shrink separately because it never
    # passes through this layer.
    context = snapshot.get("match_context", {})
    risk_label, discount = segment_risk(_value(context.get("tour")), _value(context.get("level")))
    model_probability, edge = apply_segment_risk(model_probability, edge, no_vig, discount)

    min_edge = get_settings().min_edge_match_winner
    return {
        "model": model,
        "selection_side": side,
        "selection_player_id": _value(player.get("id")),
        "selection_name": player.get("name"),
        "model_probability": round(model_probability, 6),
        "fair_odds": _fair_odds(model_probability),
        "current_market_odds": market_odds,
        "market_implied_probability": round(implied, 6),
        "no_vig_market_probability": round(no_vig, 6),
        "edge": round(edge, 6),
        "minimum_acceptable_odds": _minimum_acceptable_odds(model_probability, min_edge),
        "segment_risk_label": risk_label,
        "segment_risk_discount": discount,
        "errors": [],
    }
