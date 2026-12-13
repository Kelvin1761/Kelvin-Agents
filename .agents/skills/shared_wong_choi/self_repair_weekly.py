"""Read the existing self-repair state without inventing incident outcomes."""
import json
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo


def weekly_self_repair(control, today=None):
    """Return Sydney-week recorded activity; missing incident linkage means no rate."""
    if today is None:
        today = datetime.now(ZoneInfo('Australia/Sydney')).date()
    elif isinstance(today, str):
        today = date.fromisoformat(today)
    start = today - timedelta(days=today.weekday())
    result = {'week_start': start.isoformat(), 'week_end': (start + timedelta(days=6)).isoformat(),
              'incidents_seen': None, 'attempted': None, 'verified_fixed': None,
              'escalated': None, 'still_open': None, 'success_rate': None,
              'recorded_actions': None, 'recorded_verified': None, 'recorded_escalated_labels': None,
              'reason': '紀錄未能連接每宗事故、維修動作同驗證結果'}
    try:
        state = json.loads((Path(control) / 'self_repair_state.json').read_text(encoding='utf-8'))
        actions, stats = state['actions'], state['daily_stats']
        if not isinstance(actions, dict) or not isinstance(stats, dict):
            return result
        days = [(start + timedelta(days=i)).isoformat() for i in range((today - start).days + 1)]
        if not any(day in actions or day in stats for day in days):
            return result
        count = 0
        verified, escalated = set(), set()
        for day in days:
            a, s = actions.get(day, {}), stats.get(day, {})
            if not isinstance(a, dict) or not isinstance(s, dict):
                return result
            for key, value in a.items():
                if not isinstance(key, str) or type(value) is not int or value < 0:
                    return result
                if not key.startswith('llm:'):
                    count += value
            for bucket, target in [('verified', verified), ('opus', escalated), ('kelvin', escalated)]:
                items = s.get(bucket, [])
                if not isinstance(items, list) or any(not isinstance(x, str) for x in items):
                    return result
                target.update(items)
        result.update(recorded_actions=count, recorded_verified=len(verified), recorded_escalated_labels=len(escalated))
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return result
