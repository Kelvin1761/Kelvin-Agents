"""Shared NBA game void classification; callers must supply original tip-off."""
from datetime import datetime, timedelta, timezone
import re


def game_final_seen(game):
    statuses = (game.get('status'), game.get('espn_status'), game.get('scoreboard_status_text'))
    if game.get('final_seen') or any(re.fullmatch(r'(?:status_)?final(?:/\d*ot|\s+\([^()]+\))?', str(value or '').strip(), re.I) for value in statuses):
        return True
    return False


def game_void_reason(game, *, now=None):
    reason = game.get('void_reason')
    if reason in {'game_postponed', 'game_canceled', 'no_result_48h'}:
        return reason
    if game_final_seen(game):
        return None
    status = ' '.join(str(game.get(key) or '') for key in ('status', 'espn_status', 'scoreboard_status_text')).lower().replace('_', ' ')
    if re.search(r'\b(postponed|postponement|suspended|suspension)\b', status):
        return 'game_postponed'
    if re.search(r'\b(cancelled|canceled|cancellation)\b', status):
        return 'game_canceled'
    try:
        tip = datetime.fromisoformat(str(game.get('original_start_time') or '').replace('Z', '+00:00'))
        if tip.tzinfo is None:
            return None
        if (now or datetime.now(timezone.utc)) >= tip + timedelta(hours=48):
            return 'no_result_48h'
    except (TypeError, ValueError):
        pass
    return None


def combo_outcome(results) -> str:
    """Shared NBA SGM settlement precedence (a void leg voids the ticket)."""
    results = list(results)
    if any(r == "void" for r in results):
        state = "void"
    elif any(r == "miss" for r in results):
        state = "loss"
    elif any(r == "unresolved" for r in results):
        state = "pending"
    elif all(r == "hit" for r in results):
        state = "win"
    else:
        state = "loss"
    return state
