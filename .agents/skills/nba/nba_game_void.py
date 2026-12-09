"""Shared NBA game void classification; callers must supply original tip-off."""
from datetime import datetime, timedelta, timezone
import re


def game_void_reason(game, *, now=None):
    reason = game.get('void_reason')
    if reason in {'game_postponed', 'game_canceled', 'no_result_48h'}:
        return reason
    status = ' '.join(str(game.get(key) or '') for key in ('status', 'espn_status', 'scoreboard_status_text')).lower().replace('_', ' ')
    if re.search(r'\b(postponed|postponement|suspended|suspension)\b', status):
        return 'game_postponed'
    if re.search(r'\b(cancelled|canceled|cancellation)\b', status):
        return 'game_canceled'
    if re.fullmatch(r'final(?:/\d*ot|\s+\([^()]+\))?', str(game.get('status') or '').strip(), re.I):
        return None
    try:
        tip = datetime.fromisoformat(str(game.get('original_start_time') or '').replace('Z', '+00:00'))
        if tip.tzinfo is None:
            return None
        if (now or datetime.now(timezone.utc)) >= tip + timedelta(hours=48):
            return 'no_result_48h'
    except (TypeError, ValueError):
        pass
    return None
