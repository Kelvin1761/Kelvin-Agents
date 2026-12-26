"""Meeting-level projection of a separately validated HKJC jackpot receipt."""
from datetime import date, datetime, timezone
from pathlib import Path
import re
import sys
from zoneinfo import ZoneInfo

HK = ZoneInfo('Asia/Hong_Kong')
VENUES = {'ShaTin': '沙田', 'Sha Tin': '沙田', '沙田': '沙田', '沙田AWT': '沙田',
          'HappyValley': '跑馬地', 'Happy Valley': '跑馬地', '跑馬地': '跑馬地'}


def _instant(value):
    if not isinstance(value, str):
        raise ValueError('missing time')
    value = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if value.utcoffset() is None:
        raise ValueError('missing timezone')
    return value


def _venue(value):
    if value not in VENUES:
        raise ValueError('unknown venue')
    return VENUES[value]


def _same_venue(a, b):
    try:
        return _venue(a) == _venue(b)
    except (ValueError, TypeError):
        return False


def _folder_matches(folder, day, venue):
    match = re.fullmatch(r'(\d{4}-\d{2}-\d{2})[_ ](.+?)(?:\s*\((?:Kelvin|Heison)\))?', folder.name)
    return bool(match and match[1] == day and _venue(match[2]) == venue)


def _projection(doc, *, day, venue, starts, now):
    if not isinstance(doc, dict) or doc.get('date') != day or doc.get('venue') != venue:
        raise ValueError('meeting identity mismatch')
    n = doc.get('races')
    if type(n) is not int or not 6 <= n <= 14 or set(starts) != {str(i) for i in range(1, n + 1)}:
        raise ValueError('incomplete timetable')
    if any(type(x) is not int for x in starts.values()) or doc.get('starts') != starts:
        raise ValueError('changed timetable')
    first, observed = _instant(doc.get('first_race_at')), _instant(doc.get('observed_at'))
    if (doc.get('pre_race_observation') is not True or doc.get('estimated_not_guaranteed') is not True
            or first.astimezone(HK).date().isoformat() != day or first.timestamp() != starts['1']
            or any(start < starts['1'] for start in starts.values())
            or observed.astimezone(HK).date().isoformat() != day
            or observed > now or observed >= first or now >= first):
        raise ValueError('invalid observation clock')
    pools = doc.get('pools')
    if not isinstance(pools, dict) or set(pools) != {'孖T', '三T', '六環彩'}:
        raise ValueError('invalid pools')
    clean = {}
    for pool, rows in pools.items():
        if not isinstance(rows, list) or not rows:
            raise ValueError('missing pool')
        clean[pool] = []
        for ordinal, row in enumerate(rows, 1):
            if not isinstance(row, dict) or type(row.get('ordinal')) is not int or row['ordinal'] != ordinal:
                raise ValueError('invalid ordinal')
            legs = row.get('legs')
            width = {'孖T': 2, '三T': 3, '六環彩': 6}[pool]
            if (not isinstance(legs, list) or len(legs) != width or any(type(x) is not int for x in legs)
                    or legs != list(range(legs[0], legs[0] + width)) or legs[0] < 1 or legs[-1] > n):
                raise ValueError('invalid legs')
            projected = {'ordinal': ordinal, 'legs': list(legs)}
            for key in ('jackpot_hkd', 'estimated_dividend_hkd'):
                value = row.get(key)
                if type(value) is not int or value < 0:
                    raise ValueError('invalid amount')
                projected[key] = value
            if pool == '六環彩':
                if row.get('dividend_kind') != 'six_up_all_winners':
                    raise ValueError('wrong six-up prize')
                projected['dividend_kind'] = 'six_up_all_winners'
            clean[pool].append(projected)
    return {'date': day, 'venue': venue, 'races': n, 'first_race_at': first.isoformat(),
            'observed_at': observed.isoformat(), 'estimated_not_guaranteed': True, 'pools': clean}


def attach_jackpot(meeting, meeting_data, races_data, starts, *, now=None, root=None, reader=None):
    """Replace any cached value; expose only same-meeting, pre-race announcements."""
    nested = races_data.get('meeting')
    if isinstance(nested, dict):
        if nested is meeting_data:
            races_data['meeting'] = nested = dict(nested)
        nested.pop('jackpot_summary', None)
    meeting_data.pop('jackpot_summary', None)
    try:
        region = getattr(meeting.region, 'value', meeting.region)
        if str(region).lower() != 'hkjc':
            return
        day = date.fromisoformat(meeting.date).isoformat()
        venue = _venue(meeting.venue)
        if meeting_data.get('date') != day or _venue(meeting_data.get('venue')) != venue:
            return
        instant = now if now is not None else datetime.now(timezone.utc)
        if not isinstance(instant, datetime) or instant.utcoffset() is None or instant.astimezone(HK).date().isoformat() != day:
            return
        if not isinstance(starts, dict):
            return
        folders = sorted({Path(p) for p in (meeting.folder_paths or {}).values()})
        if not folders or not all(_folder_matches(folder, day, venue) for folder in folders):
            return
        if reader is None:
            repo = Path(__file__).resolve().parents[3]
            scripts = repo / '.agents/skills/shared_racing/scripts'
            for path in (repo, scripts):
                if str(path) not in sys.path:
                    sys.path.insert(0, str(path))
            from hkjc_jackpot_capture import read_summary
            from wongchoi_paths import control_state_root
            reader = read_summary
            if root is None:
                root = control_state_root()
        projected = [_projection(reader(folder, root=root, now=instant), day=day, venue=venue,
                                 starts=starts, now=instant) for folder in folders]
        if all(item == projected[0] for item in projected):
            meeting_data['jackpot_summary'] = projected[0]
    except (OSError, ValueError, TypeError, AttributeError, KeyError, ImportError, OverflowError, RecursionError, IndexError):
        return


def refresh_jackpots(data, discover, *, now=None, root=None, reader=None):
    """Clear serialized amounts and project only against this exact published card."""
    instant = now if now is not None else datetime.now(timezone.utc)
    rows = data.get('meetings') or []
    published = data.get('races') or {}
    for item in rows:
        if isinstance(item, dict):
            item.pop('jackpot_summary', None)
    for races in published.values():
        if isinstance(races, dict) and isinstance(races.get('meeting'), dict):
            races['meeting'].pop('jackpot_summary', None)
    if not isinstance(instant, datetime) or instant.utcoffset() is None:
        return
    today = instant.astimezone(HK).date().isoformat()
    jobs = [m for m in rows if isinstance(m, dict) and m.get('region') == 'hkjc' and m.get('date') == today]
    if len(jobs) != 1:
        return
    item = jobs[0]
    try:
        venue = item['venue']
        first = item['first_start']
        if type(first) is not int or first <= instant.timestamp():
            return
        keys = [key for key in published if isinstance(key, str) and '|' in key
                and key.split('|', 1)[0] == today and _same_venue(key.split('|', 1)[1], venue)]
        if len(keys) != 1:
            return
        races = published[keys[0]]
        nested = races['meeting']
        if (any(item[k] != nested[k] for k in ('date', 'region', 'first_start'))
                or not _same_venue(venue, nested['venue'])):
            return
        groups = races['races_by_analyst']
        if not isinstance(groups, dict) or not groups:
            return
        starts = {}
        for group in groups.values():
            if not isinstance(group, list) or not 6 <= len(group) <= 14:
                return
            current = {}
            for race in group:
                n, start = str(race['race_number']), race['start_time']
                if n in current or race.get('abandoned') or type(start) is not int:
                    return
                current[n] = start
            if starts and current != starts:
                return
            starts = current
        if starts.get('1') != first:
            return
        matches = [m for m in discover() if m.date == today and _same_venue(m.venue, venue)
                   and getattr(m.region, 'value', m.region) == 'hkjc']
        if len(matches) == 1:
            attach_jackpot(matches[0], item, races, starts, now=instant, root=root, reader=reader)
    except (OSError, TypeError, AttributeError, ValueError, KeyError, OverflowError):
        return
