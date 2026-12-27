"""Leg probabilities: the market, the C layer, and the price-free season-rate model S.

Every number here is frozen by an experiment; the constants live in config.json.

* market  = 1/price (Sportsbet one-sided milestone price, vig included)
* C       = logit p = a_stat + beta*logit(market) + gamma*logit(L10 hit rate)   (EXP-20261022-03)
* S       = P(X >= line), X ~ NB(mu, k);  mu = projected minutes x per-minute rate x opponent
            factor; previous-season games down-weighted early in a season    (EXP-20261025-13, -26-07)
* MS      = logit p = a_stat + beta*logit(market) + gamma*logit(S)            (EXP-20261103-15)
            legacy probability; C stands in when S cannot be computed
* MS2     = market + S2, published when available; otherwise MS, then C

All inputs are ESPN: the per-game ``season_log`` and the opponent ``allowed`` table the
extractor writes. Functions return None when a leg cannot be scored; they never raise on
bad data.
"""
from __future__ import annotations

import hashlib
import json
import math
from functools import lru_cache
from pathlib import Path

STATS = ("PTS", "REB", "AST", "FG3M")
LOG_FIELDS = ("MIN", "PTS", "REB", "AST", "FG3M", "FGA", "FG3A", "FTA", "FGM", "FTM")


@lru_cache(maxsize=None)
def config(path: str | None = None) -> dict:
    return json.loads(Path(path or Path(__file__).with_name("config.json")).read_text(encoding="utf-8"))


def minutes_mode() -> str:
    """Effective minutes model from WC_NBA_MINUTES_MODEL: "v2", "m2", or (default／anything else) "m3"."""
    import os
    value = os.environ.get("WC_NBA_MINUTES_MODEL", "m3")
    return value if value in ("v2", "m2") else "m3"


def m3_coefficient_sha() -> str | None:
    """sha256 of the frozen M3 coefficient file, or None when it is unreadable／invalid（唔准拋錯）。"""
    try:
        from nba_minutes import M3_COEF_PATH, load_m3_coefficients
        load_m3_coefficients()
        return hashlib.sha256(M3_COEF_PATH.read_bytes()).hexdigest()
    except Exception:
        return None


def probability_model_id(cfg: dict | None = None, *, mode: str | None = None) -> str:
    """Identity of the published probability: every coefficient, no descriptive notes.

    M2 minutes (EXP-20261202-06) is published unless WC_NBA_MINUTES_MODEL=v2; M3 (EXP-20261203-01)
    on top unless =m2 or =v2; the id says which. Bad M3 coefficients never raise: warn and say M2.
    """
    c = cfg or config()
    mode = mode or minutes_mode()
    names = ("c_layer", "ms_layer", "ms2_layer", "season_rate", "minutes_v2")
    m2 = mode != "v2" and "minutes_m2" in c
    if m2:
        names = names + ("minutes_m2",)
    numbers = {name: {k: v for k, v in c[name].items() if not k.startswith("_")} for name in names}
    coef_sha = None
    if m2 and mode == "m3":
        coef_sha = m3_coefficient_sha()
        if coef_sha is None:
            import warnings
            warnings.warn("M3 coefficients invalid; using M2")
        else:
            from nba_minutes import M3_COEF_PATH
            numbers["minutes_m3"] = json.loads(M3_COEF_PATH.read_text(encoding="utf-8"))
    m3 = coef_sha is not None
    raw = json.dumps(numbers, sort_keys=True, allow_nan=False).encode()
    version = f"{coef_sha[:8]}:" if m3 else ""
    return f"nba_engine:{'ms2m3' if m3 else 'ms2m2' if m2 else 'ms2'}:{version}{hashlib.sha256(raw).hexdigest()[:16]}"



def legacy_probability_model_id(cfg: dict | None = None) -> str:
    """Identity of the probability published before MS2."""
    c = cfg or config()
    numbers = {name: {k: v for k, v in c[name].items() if not k.startswith("_")}
               for name in ("c_layer", "ms_layer", "season_rate")}
    raw = json.dumps(numbers, sort_keys=True, allow_nan=False).encode()
    return f"nba_engine:ms:{hashlib.sha256(raw).hexdigest()[:16]}"


def c_probability_model_id(cfg: dict | None = None) -> str:
    """Identity of the C-only fallback probability."""
    layer = (cfg or config())["c_layer"]
    raw = json.dumps({"c_layer": {k: v for k, v in layer.items() if not k.startswith("_")}},
                     sort_keys=True, allow_nan=False).encode()
    return f"nba_engine:c:{hashlib.sha256(raw).hexdigest()[:16]}"


def _logit(p: float) -> float:
    return math.log(p / (1.0 - p))


def _sigmoid(z: float) -> float:
    return 1.0 / (1.0 + math.exp(-z)) if z >= 0 else math.exp(z) / (1.0 + math.exp(z))


def _clip(x: float, lo: float, hi: float) -> float:
    return min(max(x, lo), hi)


def market_prob(price) -> float | None:
    try:
        price = float(price)
    except (TypeError, ValueError):
        return None
    return 1.0 / price if math.isfinite(price) and price > 1.0 else None


def c_prob(stat: str, price, hit_l10: float | None, cfg: dict | None = None) -> float | None:
    """C layer. `hit_l10` is a fraction in [0, 1]."""
    c = (cfg or config())["c_layer"]
    m = market_prob(price)
    if m is None or hit_l10 is None or stat not in c["intercepts"] or not 0 <= hit_l10 <= 1:
        return None
    z = (c["intercepts"][stat] + c["beta_market"] * _logit(_clip(m, *c["clip_market"]))
         + c["gamma_l10"] * _logit(_clip(hit_l10, *c["clip_l10"])))
    return _sigmoid(z)


def ms_prob(stat: str, price, s: float | None, cfg: dict | None = None) -> float | None:
    """MS layer: the market anchored, corrected by the price-free season-rate model."""
    c = (cfg or config())["ms_layer"]
    m = market_prob(price)
    if m is None or s is None or stat not in c["intercepts"]:
        return None
    return _sigmoid(c["intercepts"][stat] + c["beta_market"] * _logit(_clip(m, *c["clip"]))
                    + c["gamma_s"] * _logit(_clip(s, *c["clip"])))


def ms2_prob(stat: str, price, s: float | None, cfg: dict | None = None) -> float | None:
    """MS2 layer: the market anchored, corrected by the price-free season-rate model."""
    c = (cfg or config())["ms2_layer"]
    m = market_prob(price)
    if m is None or s is None or stat not in c["intercepts"]:
        return None
    return _sigmoid(c["intercepts"][stat] + c["beta_market"] * _logit(_clip(m, *c["clip"]))
                    + c["gamma_s"] * _logit(_clip(s, *c["clip"])))


def nb_tail(line: float, mu: float, k: float) -> float:
    """P(X >= line) for NB with mean mu, variance mu + mu^2/k; line a positive integer."""
    p = k / (k + mu)
    term = cdf = p ** k
    for x in range(1, int(line)):
        term *= (x + k - 1) / x * (1 - p)
        cdf += term
    return _clip(1.0 - cdf, 0.0, 1.0)


def nb_dispersion(mu: float, stat: str, cfg: dict | None = None) -> float:
    """Dispersion used by the season-rate model for a given mean."""
    s = (cfg or config())["season_rate"]
    scale, power = s["dispersion"][stat]
    return s["dispersion_k"][stat] * scale * (max(mu, 0.3) / s["dispersion_ref"][stat]) ** power


def nb_median(mu: float, stat: str, cfg: dict | None = None) -> int:
    """Smallest integer m for which the season-rate NB CDF is at least 0.5."""
    if not math.isfinite(mu) or mu < 0:
        raise ValueError("mu must be finite and nonnegative")
    k = nb_dispersion(mu, stat, cfg)
    if not math.isfinite(k) or k <= 0:
        raise ValueError("dispersion must be finite and positive")
    lo, hi = 0, max(1, math.ceil(mu))
    while nb_tail(hi + 1, mu, k) > 0.5:
        hi *= 2
    while lo < hi:
        mid = (lo + hi) // 2
        if nb_tail(mid + 1, mu, k) <= 0.5:
            hi = mid
        else:
            lo = mid + 1
    return lo


def _games(season_log: dict, stat: str | None = None) -> list[dict] | None:
    """Usable games, newest first: not preseason, MIN > 0, every field finite and >= 0.

    A None (unknown ESPN value) makes that game unusable, exactly like NaN; never 0.
    """
    try:
        dates = list(season_log["dates"])
        cols = {f: [math.nan if v is None else float(v) for v in season_log[f]] for f in LOG_FIELDS}
        kinds = list(season_log.get("season_types") or [""] * len(dates))
        seasons = list(season_log.get("seasons") or [None] * len(dates))
        teams = list(season_log.get("teams") or [None] * len(dates))
    except (KeyError, TypeError, ValueError):
        return None
    if (any(len(v) != len(dates) for v in (*cols.values(), kinds, seasons, teams))
            or dates != sorted(dates, reverse=True) or len(set(dates)) != len(dates)):
        return None
    required = set(LOG_FIELDS) if stat is None else {"MIN", stat}
    if stat == "PTS":
        required.update(("FGA", "FG3A", "FG3M", "FGM", "FTA", "FTM"))
    return [{"date": dates[i], "season": seasons[i], "team": teams[i], **{f: cols[f][i] for f in cols}}
            for i in range(len(dates))
            if "pre" not in str(kinds[i]).lower() and cols["MIN"][i] > 0
            and all(math.isfinite(cols[f][i]) and cols[f][i] >= 0 for f in required)
            and (stat != "FG3M" or all(
                not (math.isfinite(cols[a][i]) and math.isfinite(cols[b][i]))
                or cols[a][i] <= cols[b][i]
                for a, b in (("FG3M", "FGM"), ("FG3A", "FGA"),
                             ("FGM", "FGA"), ("FTM", "FTA"))))
            and (stat not in (None, "PTS") or (
                cols["FG3A"][i] <= cols["FGA"][i] and cols["FG3M"][i] <= cols["FGM"][i]
                and cols["FGM"][i] <= cols["FGA"][i] and cols["FTM"][i] <= cols["FTA"][i]))]


def season_mu(season_log: dict, stat: str, opponent: dict, season: str, team: str,
              cfg: dict | None = None) -> tuple[float, float] | None:
    """(mu, k) of the S model, or None. `opponent` = package['opponent_context'][opp]."""
    fit = season_fit(season_log, stat, opponent, season, team, cfg)
    return None if fit is None else (fit["mu"], fit["k"])


def season_fit(season_log: dict, stat: str, opponent: dict, season: str, team: str,
               cfg: dict | None = None) -> dict | None:
    """The S model's mean with its three factors, for display: mu = minutes x per_minute x opponent_factor.

    `mu` and `k` are exactly what `season_mu` returns; the factors only explain them.
    """
    s = (cfg or config())["season_rate"]
    if stat not in STATS or not isinstance(season_log, dict) or not season:
        return None
    if not isinstance(opponent, dict) or opponent.get("status") != "available":
        return None
    try:
        allowed = [float(v) for v in opponent["allowed"][stat]]
        league = float(opponent["league_avg"][stat])
    except (KeyError, TypeError, ValueError):
        return None
    if not (math.isfinite(league) and league > 0 and all(math.isfinite(a) and a >= 0 for a in allowed)):
        return None
    games = _games(season_log, stat)
    if games is None or len(games) < s["min_games"]:
        return None
    previous = [g["season"] != season for g in games]
    moved = False
    if any(previous):
        last_team = next(g["team"] for g, p in zip(games, previous) if p)
        if last_team is None:
            return None
        from nba_schedule import canonical_team_abbr
        moved = canonical_team_abbr(last_team) != canonical_team_abbr(team)
    weight, moved_factor = s["previous_season_weight"][stat]
    f = [weight * (moved_factor if moved else 1.0) if p else 1.0 for p in previous]

    mins = [g["MIN"] for g in games]
    wm = [0.5 ** (i / s["minutes_half_life"]) * f[i] for i in range(len(games))]
    wr = [0.5 ** (i / s["rate_half_life"]) * f[i] for i in range(len(games))]
    minutes = sum(w * m for w, m in zip(wm, mins)) / sum(wm)
    total_minutes = sum(x * m for x, m in zip(f, mins))
    prior = s["prior_minutes"]

    def total(values):
        return sum(x * v for x, v in zip(f, values))

    def rate(values):
        return ((sum(w * v for w, v in zip(wr, values)) + prior * total(values) / total_minutes)
                / (sum(w * m for w, m in zip(wr, mins)) + prior))

    col = lambda name: [g[name] for g in games]  # noqa: E731
    if stat == "PTS":
        eff = s["efficiency_prior"]
        two_att = [g["FGA"] - g["FG3A"] for g in games]
        two_made = [g["FGM"] - g["FG3M"] for g in games]
        e2 = (total(two_made) + eff["two"][0] * eff["two"][1]) / (total(two_att) + eff["two"][1])
        e3 = (total(col("FG3M")) + eff["three"][0] * eff["three"][1]) / (total(col("FG3A")) + eff["three"][1])
        eft = (total(col("FTM")) + eff["ft"][0] * eff["ft"][1]) / (total(col("FTA")) + eff["ft"][1])
        mu = minutes * (rate(two_att) * e2 * 2 + rate(col("FG3A")) * e3 * 3 + rate(col("FTA")) * eft)
    else:
        mu = minutes * rate(col(stat))
    shrink = s["opponent_shrink_games"]
    per_minute = mu / minutes if minutes > 0 else None
    opponent_factor = ((sum(allowed) + shrink * league) / (len(allowed) + shrink)) / league
    mu *= opponent_factor
    k = nb_dispersion(mu, stat, cfg)
    return {"mu": max(mu, 0.05), "k": k, "minutes": minutes, "per_minute": per_minute,
            "opponent_factor": opponent_factor, "games": len(games)}


def s2_prob(season_log, stat, line, opponent, season, team, ratio, cfg=None) -> float | None:
    """S with the v2 minutes forecast (EXP-20261111-03): mean scaled by `ratio` = v2 / base minutes.

    None when S itself or the ratio cannot be computed.
    """
    try:
        line, ratio = float(line), float(ratio)
    except (TypeError, ValueError):
        return None
    if not line.is_integer() or line < 1 or not math.isfinite(ratio) or ratio <= 0:
        return None
    fit = season_mu(season_log, stat, opponent, season, team, cfg)
    if fit is None:
        return None
    mu = max(fit[0] * ratio, 0.05)
    return nb_tail(line, mu, nb_dispersion(mu, stat, cfg))


def s_prob(season_log, stat, line, opponent, season, team, cfg=None) -> float | None:
    try:
        line = float(line)
    except (TypeError, ValueError):
        return None
    if not line.is_integer() or line < 1:
        return None
    fit = season_mu(season_log, stat, opponent, season, team, cfg)
    return None if fit is None else nb_tail(line, *fit)
