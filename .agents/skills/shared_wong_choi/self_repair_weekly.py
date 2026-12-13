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
              'reason': '紀錄未能連接每宗事故、維修動作同驗證結果', 'corrupt_lines': 0}
    # A cohort is incidents first seen during this Sydney week. Outcomes are
    # measured through today, including records later in the same week.
    try:
        records = []
        seen_ids = set()
        with (Path(control) / 'self_repair_incidents.jsonl').open('rb') as ledger:
            for line in ledger:
                try:
                    event = json.loads(line.decode('utf-8'))
                    if not isinstance(event['incident_id'], str) or not isinstance(event['event'], str):
                        raise ValueError('invalid event')
                    stamp = datetime.fromisoformat(event['ts'].replace('Z', '+00:00'))
                    if stamp.tzinfo is None:
                        raise ValueError('ledger timestamp has no timezone')
                    day = stamp.astimezone(ZoneInfo('Australia/Sydney')).date()
                    event_id = event.get('event_id')
                    if event_id is not None:
                        if not isinstance(event_id, str):
                            raise ValueError('invalid event id')
                        if event_id in seen_ids:
                            continue
                        seen_ids.add(event_id)
                    if day <= today:
                        records.append((day, event))
                except (ValueError, UnicodeDecodeError, TypeError, KeyError, AttributeError):
                    result['corrupt_lines'] += 1
        week_events = [event for day, event in records if start <= day <= today]
        if week_events:
            cohort = {e['incident_id'] for e in week_events if e['event'] == 'seen'}
            grouped = {key: [] for key in cohort}
            for day, event in records:
                if event['incident_id'] in grouped:
                    grouped[event['incident_id']].append((datetime.fromisoformat(event['ts'].replace('Z', '+00:00')), event['event']))
            attempted = {key for key, events in grouped.items() if any(
                action == 'action' and not any(resolved == 'resolved' and resolved_time < action_time
                                               for resolved_time, resolved in events)
                for action_time, action in events)}
            fixed = {key for key, events in grouped.items() if any(
                action_time <= resolved_time for action_time, action in events if action == 'action'
                for resolved_time, resolved in events if resolved == 'resolved')}
            escalated = {key for key, events in grouped.items()
                         if any(e in {'escalated_opus', 'escalated_kelvin'} for _, e in events)}
            result.update(incidents_seen=len(cohort), attempted=len(attempted),
                          verified_fixed=len(fixed), escalated=len(escalated),
                          still_open=sum(not any(e == 'resolved' for _, e in events) for events in grouped.values()),
                          success_rate=len(attempted & fixed) / len(attempted) if attempted else None,
                          reason=None)
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        pass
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
