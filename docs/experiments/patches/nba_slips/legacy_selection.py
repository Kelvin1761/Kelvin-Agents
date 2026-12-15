# Frozen from origin/main commit 42f261ad613ca0e6f38ffe40722bd2912dbbe075; do not update for selector comparisons.
from __future__ import annotations
import itertools, math
from collections import Counter
from nba_engine.legs import Leg, CATEGORY, LABEL, MARKET
from nba_engine.slips.joint import all_hit
from nba_engine.slips.probability import milestone, side_probability
STRICT = dict(hit=80, l5=80, min_price=1.20, max_cov=0.65, l3_factor=1.0, buffer=0.15, target=(2.0, 3.5))
FALLBACK = dict(hit=70, l5=70, min_price=1.15, max_cov=0.75, l3_factor=0.85, buffer=None, target=(2.0, 4.0))
EARLY_FLAGS = {"l10_mostly_previous_season", "new_team"}
BLOCK_FLAGS = {"bench_minutes", "volatile_3pm"}
PLAYOFF_PHASES = {"PLAYOFFS", "PLAY_IN"}
MIN_LEGS, MAX_LEGS, C_TOP, TOLERANCE = 2, 4, 25, 1.2
RULE = "nba-featured-ou-v1"
MIN_EDGE, MAX_PRICE, DAILY_LIMIT = 0.05, 3.0, 10

def pct(x):
    return round(100 * x, 1)


def edge(leg: Leg) -> float:
    return round(100 * (leg.p_c or 0.0) - round(100 / leg.price, 2), 2)


def ast_guard_ok(leg: Leg) -> bool:
    if leg.stat != "AST" or not leg.line or not leg.median or leg.line < leg.median:
        return True
    return leg.p_s is not None and 100 * (leg.p_s - leg.market) >= 3


def playoff_ok(leg: Leg, phase: str | None) -> bool:
    if phase not in PLAYOFF_PHASES:
        return True
    if 0 < leg.minutes_l10 < 18 or (leg.l3_avg > 0 and leg.l3_avg < leg.line * 0.8):
        return False
    if leg.stat == "AST" and leg.cov > 0.45 and leg.minutes_l10 < 30:
        return False
    return max(pct(leg.p_c or 0), pct(leg.hit_l10)) >= 60 and pct(leg.hit_l5) >= 60


def pool(legs, rule, phase=None):
    out = []
    for leg in legs:
        if leg.p_c is None or leg.availability != "ok" or (BLOCK_FLAGS | EARLY_FLAGS) & set(leg.flags):
            continue
        if pct(leg.hit_l10) < rule["hit"] or pct(leg.hit_l5) < rule["l5"]:
            continue
        if leg.price < rule["min_price"] or leg.cov > rule["max_cov"]:
            continue
        if leg.l3_avg < leg.line * rule["l3_factor"]:
            continue
        if rule["buffer"] is not None and leg.line > 0 and leg.avg > 0 and (leg.avg - leg.line) / leg.line < rule["buffer"]:
            continue
        if not ast_guard_ok(leg) or not playoff_ok(leg, phase):
            continue
        out.append(leg)
    if rule is STRICT:
        out.sort(key=lambda l: (-pct(l.hit_l10), -pct(l.hit_l5), -edge(l), l.price))
    else:
        out.sort(key=lambda l: (-pct(l.hit_l10), -edge(l), l.price))
    return out


def allowed(combo) -> bool:
    teams = Counter(l.team for l in combo)
    pts = Counter(l.team for l in combo if l.stat == "PTS")
    ast = Counter(l.team for l in combo if l.stat == "AST")
    return (len({l.player for l in combo}) == len(combo) and max(pts.values(), default=0) <= 2
            and max(ast.values(), default=0) <= 1)


def product(combo) -> float:
    return math.prod(l.price for l in combo)


def c_selection_and_pool(legs: list[Leg], phase: str | None = None):
    """Return C selection and the exact pool used, including fallback behaviour."""
    for pool_rule, name in ((STRICT, "banker_c"), (FALLBACK, "banker_c_fallback")):
        candidates = pool(legs, pool_rule, phase)[:C_TOP]
        lo, hi = pool_rule["target"]
        best = None
        for n in range(MIN_LEGS, MAX_LEGS + 1):
            for combo in itertools.combinations(candidates, n):
                if not allowed(combo) or max(Counter(l.team for l in combo).values()) > 3:
                    continue
                price = product(combo)
                if lo <= price <= hi * TOLERANCE:
                    rank = (all_hit(l.p_final for l in combo), -n, price)
                    if best is None or rank > best[0]:
                        best = (rank, combo)
        if best:
            return list(best[1]), name, candidates
    return [], "none", []


def select_c(legs: list[Leg], phase: str | None = None) -> tuple[list[Leg], str]:
    """Select the highest joint probability within the frozen B2 pools."""
    selected, rule, _ = c_selection_and_pool(legs, phase)
    return selected, rule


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
                        "rule": RULE, "player": player, "team": leg.team, "market": MARKET[stat],
                        "stat": LABEL[stat], "ou_line": ou, "side": side, "price": price,
                        "other_price": under if side == "over" else over,
                        "p_model": round(p_model, 4), "p_fair": round(fair, 4),
                        "edge": round(p_model - fair, 4), "milestone_line": leg.line,
                    })
    return out


def game_pick(odds: dict, legs: list, prob: str = "p_final") -> dict | None:
    """The one featured bet of this game, or None. Ties break on a fixed key, never on order."""
    pool = [c for c in candidates(odds, legs, prob) if c["edge"] >= MIN_EDGE and c["price"] <= MAX_PRICE]
    if not pool:
        return None
    return max(pool, key=lambda c: (c["edge"], c["player"], c["market"], -c["ou_line"], c["side"]))


def daily_top(picks: list[dict], limit: int = DAILY_LIMIT) -> list[dict]:
    """Same-day cap shared by the card, the dashboard and the evaluation."""
    ranked = sorted(picks, key=lambda c: (-c["edge"], str(c.get("game_tag")), c["player"]))
    return ranked[:limit]


def choose(legs, n, phase=None, frozen=None):
    """Highest-p compatible combination, strict pool first then fallback."""
    frozen = frozen or {}
    for rule in (STRICT, FALLBACK):
        candidates = pool(legs, rule, phase)
        def probability(leg):
            return frozen.get((leg.player, MARKET[leg.stat], leg.line), leg.p_final)
        candidates = [l for l in candidates if probability(l) is not None and 0 <= probability(l) <= 1]
        candidates.sort(key=lambda l: (-probability(l), l.player, l.stat, l.line))
        # The first compatible tuple in lexicographic rank is the highest ranked set.
        for combo in itertools.combinations(candidates, n):
            if allowed(combo):
                return list(combo)
    return []


# Frozen select_day and helpers from 42f261ad.
import hashlib, json
from datetime import datetime
from pathlib import Path
from nba_engine.legs import build_legs
from nba_engine.slips.joint import outcomes
from nba_engine.slips.pricing import reprice, ladbrokes_lookup, ladbrokes_leg, sportsbet_quote, ladbrokes_quote, validate_quote
from nba_sgm_quote import quote_combo
from nba_daily_auto import nba_ladbrokes
BONUS_RULE = "bet_return_sgm_v1"

def probabilities(ps, odds):
    if not ps or any(not isinstance(p, (int, float)) or isinstance(p, bool) or not math.isfinite(p) or not 0 <= p <= 1 for p in ps):
        raise ValueError('invalid probability')
    win, one, _ = outcomes(ps)
    return {'p_win': win, 'p_one_miss': one, 'ev_bonus': win * odds - 1 + .7 * one,
            'ev_cash': win * odds - 1 + one}


def _payload(combo, frozen, platform, price_for):
    result = []
    for l in combo:
        p = frozen[(l.player, MARKET[l.stat], l.line)]
        price = price_for(l)
        if not isinstance(price, (int, float)) or isinstance(price, bool) or not math.isfinite(price) or price <= 1:
            price = None
        result.append({'player': l.player, 'team': l.team, 'market': MARKET[l.stat], 'line': l.line,
                       'side': 'over', 'price': price, 'leg_price': price, 'price_book': platform,
                       'leg_edge': p - 1 / price if price is not None else None, 'p_final': p})
    return result


def select_day(target_date, snapshot, ladbrokes_folder, *, event_starts=None, sb_quote=quote_combo, lb_quote=nba_ladbrokes.quote_sgm, excluded_tags=(), exclude_failed_games=False):
    """Quote at the 21:00 step. Returns picks and per-arm diagnostic reasons; writes nothing."""
    snapshot, ladbrokes_folder = Path(snapshot), Path(ladbrokes_folder)
    manifest = json.loads((snapshot / 'manifest.json').read_text())
    if manifest.get('snapshot_role') != 'production':
        raise ValueError('production snapshot required')
    candidates = {3: [], 4: []}
    diagnostics = {3: set(), 4: set()}
    details = {3: {}, 4: {}}
    for source in sorted(snapshot.glob('Sportsbet_Odds_*.json')):
        tag = source.stem.removeprefix('Sportsbet_Odds_')
        if tag in excluded_tags:
            details[3][tag] = details[4][tag] = 'ladbrokes_unavailable'
            continue
        start = (event_starts or {}).get(tag)
        if not isinstance(start, datetime) or start.tzinfo is None:
            diagnostics[3].add('missing_official_start'); diagnostics[4].add('missing_official_start')
            details[3][tag] = details[4][tag] = 'missing_official_start'
            continue
        try:
            odds = json.loads(source.read_text())
            package = json.loads((snapshot / f'nba_game_data_{tag}.json').read_text())
            report = snapshot / f'Game_{tag}_Full_Analysis.md'
            side = json.loads(Path(str(report) + '.market_legs.json').read_text())
            if hashlib.sha256(report.read_bytes()).hexdigest() != side.get('report_sha256'):
                raise ValueError('report mismatch')
            legs, _ = build_legs(odds, package)
            frozen = {(x['player'], x['market'], x['line']): x['p_final'] for x in side['legs']}
            expected = sorted((l.player, MARKET[l.stat], l.line, None if l.p_final is None else round(l.p_final, 4)) for l in legs)
            actual = sorted((l['player'], l['market'], l['line'], l.get('p_final')) for l in side['legs'])
            if expected != actual or len(frozen) != len(side['legs']):
                raise ValueError('snapshot leg mismatch')
            phase = (package.get('meta') or {}).get('season_phase')
        except (OSError, ValueError, TypeError, KeyError):
            diagnostics[3].add('invalid_snapshot'); diagnostics[4].add('invalid_snapshot')
            details[3][tag] = details[4][tag] = 'invalid_snapshot'
            continue
        try:
            lb = json.loads((ladbrokes_folder / f'Ladbrokes_Odds_{tag}.json').read_text())
            if nba_ladbrokes.match_event(odds, [lb]) is None:
                raise ValueError('Ladbrokes event mismatch')
            lookup = ladbrokes_lookup(lb)
            def lb_value(l):
                return ladbrokes_leg(lookup, l)
            lb_legs = reprice(legs, lambda l: (lb_value(l) or {}).get('price'))
        except (OSError, ValueError, TypeError, KeyError):
            lb, lb_legs = None, []
        for n in (4, 3):
            platforms = [('Ladbrokes', lb_legs)] if n == 4 else [('Sportsbet', legs)]
            for platform, available in platforms:
                combo = choose(available, n, phase, frozen)
                if not combo:
                    diagnostics[n].add('no_eligible_game')
                    details[n][tag] = 'no_eligible_game' if n == 3 or lb else 'ladbrokes_unavailable'
                    continue
                payload = _payload(combo, frozen, platform, (lambda l: (lb_value(l) or {}).get('price'))
                                   if platform == 'Ladbrokes' else (lambda l: l.price))
                try:
                    if platform == 'Sportsbet':
                        price = sportsbet_quote(sb_quote, odds, payload)
                    else:
                        if not lb or not lb.get('ladbrokes_event_id'):
                            raise ValueError('event unmatched')
                        selections = [{'market_id': lb_value(l)['market_id'], 'entrant_id': lb_value(l)['entrant_id']} for l in combo]
                        price = ladbrokes_quote(lb_quote, lb, selections)
                    captured, below_minimum = validate_quote(price, start, datetime.now)
                    if below_minimum:
                        details[n][tag] = 'quote_below_2'
                        raise ValueError('quote below minimum')
                    ps = [x['p_final'] for x in payload]
                    metrics = probabilities(ps, price)
                    candidates[n].append({'rule': BONUS_RULE, 'target_date': target_date, 'game_tag': tag,
                                          'platform': platform, 'leg_count': n, 'legs': payload,
                                          'odds': price, 'quoted_at': captured, 'model_probability': metrics['p_win'],
                                          'bet_edge': metrics['p_win'] - 1 / price, **metrics})
                    break
                except Exception:  # external quote errors are diagnostics, never content
                    diagnostics[n].add('quote_failed')
                    details[n].setdefault(tag, 'quote_unavailable')
    for n in (3, 4):
        if not candidates[n] and not diagnostics[n]:
            diagnostics[n].add('no_eligible_game')
    if exclude_failed_games:
        failures = {'quote_unavailable', 'ladbrokes_unavailable', 'invalid_snapshot', 'missing_official_start'}
        failed_tags = {tag for games in details.values() for tag, reason in games.items() if reason in failures}
        candidates = {n: [pick for pick in rows if pick['game_tag'] not in failed_tags]
                      for n, rows in candidates.items()}
    picks = [max(candidates[n], key=lambda r: r['ev_bonus']) for n in (4, 3) if candidates[n]]
    return {'picks': picks, 'reasons': {str(n): sorted(diagnostics[n]) if not candidates[n] else [] for n in (4, 3)},
            'game_reasons': {str(n): details[n] for n in (4, 3)}}
