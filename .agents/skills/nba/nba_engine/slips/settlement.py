"""Independent, side-effect-free settlement from raw results and availability evidence."""
from datetime import date, datetime, timedelta
import hashlib
import json
import math
import re

from nba_game_void import game_void_reason
from nba_daily_auto.nba_bonus_sgm import REFUND
from nba_schedule import canonical_team_abbr
from nba_reflector.scripts.verify_props_hits import get_player_actual, parse_minutes, compute_actual_value, normalize_stat

from .ledger import evidence_hash
from .payout import profit


def _number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _time(value):
    try:
        dt = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        return dt if dt.tzinfo else None
    except ValueError:
        return None


def settle(decision, evidence, as_of):
    """Evidence contains raw brief bytes, their SHA256, and availability entries.

    as_of must be timezone-aware. Missing or invalid evidence never settles a leg.
    """
    if not isinstance(as_of, datetime) or as_of.tzinfo is None:
        raise ValueError('as_of must be timezone-aware')
    source, kind = decision['source'], decision['kind']
    raw = evidence.get('results_bytes')
    brief = {}
    digest = None
    observed = _time(evidence.get('observed_at'))
    if isinstance(raw, bytes) and observed and observed <= as_of:
        digest = hashlib.sha256(raw).hexdigest()
        if digest == evidence.get('results_sha256'):
            try:
                candidate = json.loads(raw)
                if isinstance(candidate, dict) and candidate.get('_version') == 'RESULTS_BRIEF_V1' and not candidate.get('index_partial'):
                    brief = candidate
            except (ValueError, UnicodeDecodeError):
                pass
    expected_date = (date.fromisoformat(decision['day']) - timedelta(days=1)).isoformat()
    date_ok = brief.get('date') == expected_date
    tag = source.get('game_tag') or ''
    away, _, home = tag.partition('_')
    games = [g for g in (brief.get('games') or []) if isinstance(g, dict)
             and canonical_team_abbr((g.get('away') if isinstance(g.get('away'), dict) else {}).get('team')) == canonical_team_abbr(away)
             and canonical_team_abbr((g.get('home') if isinstance(g.get('home'), dict) else {}).get('team')) == canonical_team_abbr(home)] if away and home else []
    game = games[0] if len(games) == 1 else None
    expected_id = source.get('game_id') or source.get('espn_event_id')
    actual_id = (game or {}).get('espn_event_id') or str((game or {}).get('game_id') or '').removeprefix('espn:')
    identity_ok = game and (not game.get('sydney_date') or game['sydney_date'] == decision['day']) and (not expected_id or str(expected_id).removeprefix('espn:') == str(actual_id))
    invalid_reason = 'results_date_mismatch_or_missing' if not date_ok else 'game_identity_mismatch_or_missing'
    if not date_ok or not identity_ok:
        game = None
    results = []
    for leg in (source.get('legs') or []):
        leg = leg if isinstance(leg, dict) else {}
        state, actual, pending_reason = 'pending', None, (invalid_reason if not game else 'game_or_player_unavailable')
        if game:
            reason = game_void_reason(game, now=as_of)
            final = re.fullmatch(r'final(?:/\d*ot|\s+\([^()]+\))?', str(game.get('status') or '').strip(), re.I)
            if reason:
                state = 'void'
            elif final and leg.get('player'):
                players = [p for p in (game.get('players') or []) if isinstance(p, dict) and isinstance(p.get('name'), str)]
                player = get_player_actual(players, leg['player']) if isinstance(leg['player'], str) else None
                expected_team = leg.get('team')
                if player and expected_team and (not isinstance(expected_team, str) or not isinstance(player.get('team'), str) or canonical_team_abbr(expected_team) != canonical_team_abbr(player['team'])):
                    player = None
                    pending_reason = 'player_team_mismatch_or_missing'
                if player:
                    minutes = parse_minutes(player.get('minutes'))
                    if minutes is not None and minutes <= 0:
                        state = 'void'
                    elif minutes is None or not math.isfinite(minutes):
                        pending_reason = 'minutes_missing_or_invalid'
                    else:
                        market = leg.get('stat') or leg.get('market') or ''
                        market = market if isinstance(market, str) else ''
                        stat = normalize_stat(market)
                        components = {'pra': ('pts', 'reb', 'ast'), 'pr': ('pts', 'reb'), 'pa': ('pts', 'ast'), 'ra': ('reb', 'ast'), 'sb': ('stl', 'blk')}
                        required = components.get(stat, (stat,))
                        if all(_number(player.get(k)) for k in required):
                            safe_stats = {k: player.get(k) if _number(player.get(k)) else 0 for k in ('pts', 'reb', 'ast', 'fg3m', 'stl', 'blk', 'tov')}
                            actual = compute_actual_value(safe_stats, market)
                        if actual is None:
                            pending_reason = 'stat_missing_or_invalid'
                        line = leg.get('ou_line') if kind == 'featured' else leg.get('line')
                        if _number(actual) and _number(line):
                            if kind == 'featured':
                                won = actual > line if leg.get('side') == 'over' else actual < line
                            else:
                                won = actual >= line if (leg.get('side') or 'over') == 'over' else actual < line
                            state = 'won' if won else 'lost'
        if kind == 'featured' and date_ok and identity_ok:
            for entry in (evidence.get('availability') or []):
                if not isinstance(entry, dict):
                    continue
                at = _time(entry.get('withdrawn_at'))
                pick = [leg.get('player'), leg.get('market'), leg.get('ou_line'), leg.get('side')]
                if entry.get('game_tag') == tag and entry.get('pick') == pick and at and at <= as_of:
                    state = 'void'
                    break
        results.append({'player': leg.get('player'), 'market': leg.get('stat') or leg.get('market'),
                        'line': leg.get('ou_line') if kind == 'featured' else leg.get('line'),
                        'side': leg.get('side') or 'over', 'state': state, 'actual': actual,
                        **({'reason': pending_reason} if state == 'pending' else {})})
    states = [r['state'] for r in results]
    if not states:
        state = 'pending'
    elif 'void' in states:
        state = 'void_refund' if kind == 'return' else 'void'
    elif kind == 'return':
        state = ('pending' if 'pending' in states else 'won' if states.count('lost') == 0
                 else 'one_miss' if states.count('lost') == 1 else 'lost')
    elif kind == 'featured':
        state = states[0]
    else:
        state = ('unpriced' if not _number(source.get('odds')) else 'lost' if 'lost' in states
                 else 'pending' if 'pending' in states else 'won')
    price = source.get('odds')
    price = price if _number(price) else None
    value = profit(state, price)
    if kind != 'return' and state == 'won' and value is not None:
        value = round(value, 2)
    outcome = {'state': state, 'profit': value, 'legs': results}
    if kind == 'return':
        outcome.update(profit_bonus=profit(state, price, REFUND), profit_cash=profit(state, price, 1))
    provenance = {'results_sha256': digest, 'availability': evidence.get('availability') or []}
    event = {'day': decision['day'], 'slip_id': decision['slip_id'], 'source': outcome, 'provenance': provenance}
    event['evidence_hash'] = evidence_hash(event)
    return event
