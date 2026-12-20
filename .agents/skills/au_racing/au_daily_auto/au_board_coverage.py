"""Read-only comparison of one AllRacing day, local score files and the public board."""
from __future__ import annotations

from collections import defaultdict
import csv
from datetime import datetime
import json
from pathlib import Path
import re
import stat
from zoneinfo import ZoneInfo


class Incomplete(ValueError):
    """No authoritative denominator for this comparison."""


def _number(value):
    if type(value) is int and value > 0:
        return value
    if type(value) is str and re.fullmatch(r'[1-9][0-9]{0,14}', value):
        return int(value)
    raise Incomplete('場號或馬號無效')


def _one_per(rows, key):
    if not isinstance(rows, list):
        raise Incomplete('名單格式無效')
    output = {}
    for item in rows:
        number = _number(item[key])
        if number in output:
            raise Incomplete('場號或馬號重複')
        output[number] = item
    return output


def roster(payload, day):
    """Reject partial/ambiguous days instead of treating API failure as a meeting-free day."""
    import au_daily_schedule as schedule
    dates = payload.get('dates') if isinstance(payload, dict) else None
    if not isinstance(dates, list) or len(dates) != 1 or type(dates[0]) is not dict:
        raise Incomplete('全日賽程缺失')
    stamp = dates[0].get('meetingDate')
    tz = ZoneInfo(schedule.TIMEZONE)
    if type(stamp) is not int or datetime.fromtimestamp(stamp, tz).date().isoformat() != day:
        raise Incomplete('賽程日期唔吻合')
    sections = dates[0].get('sections')
    if not isinstance(sections, list) or any(not isinstance(s, dict) for s in sections):
        raise Incomplete('賽程分類缺失')
    horse = [s for s in sections if str(s.get('raceType', '')).lower() == 'horse']
    if len(horse) != 1 or not isinstance(horse[0].get('meetings'), list):
        raise Incomplete('純種馬賽程缺失或重複')
    if any(not isinstance(m, dict) or not isinstance(m.get('regionName'), str)
           or not m.get('regionName') or not isinstance(m.get('name'), str) or not m['name'].strip()
           for m in horse[0]['meetings']):
        raise Incomplete('馬場身份不全')
    seen, ids = set(), set()
    for meeting in schedule._au_horse_meetings(payload):
        key = schedule._venue_key(meeting['name'])
        if not key or key in seen:
            raise Incomplete('馬場名稱唔唯一')
        seen.add(key)
        races = _one_per(meeting.get('events'), 'raceNumber')
        if not races or sorted(races) != list(range(1, len(races) + 1)):
            raise Incomplete('全日場號有缺口')
        for race in races.values():
            event_id = _number(race['id'])
            # Known active/result codes and the scheduler's abandoned status.
            # A provider change is a diagnostic, never a reason to republish.
            if event_id in ids or race.get('statusCode') not in ('A', 'R', schedule.ABANDONED_STATUS):
                raise Incomplete('賽事編號或狀態唔清楚')
            ids.add(event_id)
            if race['statusCode'] == schedule.ABANDONED_STATUS:
                continue
            start = _number(race['startTime'])
            if datetime.fromtimestamp(start, tz).date().isoformat() != day:
                raise Incomplete('開跑日期不符')
    return schedule.au_race_start_times(payload)


def _runner_name(value):
    import au_daily_schedule as schedule
    if not isinstance(value, str) or not schedule.normalise(value):
        raise Incomplete('馬名缺失')
    return schedule.normalise(value)


def _names_in_scores(folder, number):
    from racing_data_health import _source_runner_names, _source_runner_numbers
    starters, cards = _source_runner_numbers(folder, number, 'au')
    if len(cards) != 1 or not starters:
        raise Incomplete('未有唯一有效排位表')
    want = {_number(x) for x in starters}
    with (folder / f'Race_{number}_Auto_Scoring.csv').open(encoding='utf-8-sig', newline='') as f:
        scored = _one_per(list(csv.DictReader(f)), 'horse_number')
    if set(scored) != want or any(_number(r['race_number']) != number for r in scored.values()):
        raise Incomplete('評分表同排位表馬號唔一致')
    names = _source_runner_names(cards[0])
    expected = {n: _runner_name(names.get(str(n))) for n in want}
    if len(set(expected.values())) != len(expected):
        raise Incomplete('排位表有重複馬名')
    if any(_runner_name(r.get('horse_name')) != expected[n] for n, r in scored.items()):
        raise Incomplete('評分表同排位表馬名唔一致')
    return expected


def _cancelled_issues(venue, slot, available):
    """Displayed cancelled races must carry the dashboard's explicit marker."""
    issues = []
    for number in sorted(set(available) & set(slot['abandoned'])):
        row = available[number]
        if row.get('abandoned') is not True or row.get('start_time') is not None:
            issues.append(f'{venue} R{number} 已取消但公開頁未正確標示')
    return issues


def _meeting_issues(venue, slot, folder, entry):
    import au_daily_schedule as schedule
    starts = json.loads((folder / schedule.RACE_START_TIMES_FILE).read_bytes())
    if (starts.get('source') != 'sportsbet-allracing'
            or schedule._venue_key(starts['venue']) != schedule._venue_key(venue)):
        raise Incomplete('本機時間表來源或馬場唔吻合')
    available = {}
    if entry is not None:
        listing = entry['races_by_analyst']
        rows = listing.get('auto', listing.get('Kelvin'))
        available = _one_per(rows, 'race_number')
    active = {int(n) for n in slot['races']}
    unknown = set(available) - active - set(slot['abandoned'])
    issues = _cancelled_issues(venue, slot, available)
    if unknown:
        issues.append(f'{venue} 公開頁出現賽程以外場號 {sorted(unknown)}')
    for n in sorted(active):
        prefix = f'{venue} R{n}'
        key = str(n)
        try:
            if (_number(starts['events'][key]['id']) != slot['events'][key]['id']
                    or _number(starts['races'][key]) != slot['races'][key]
                    or (n in available and _number(available[n]['start_time']) != slot['races'][key])):
                issues.append(prefix + ' 賽事編號或時間與全日賽程不符')
            names = _names_in_scores(folder, n)
            expected = set(names)
            analysis = folder / f'Race_{n}_Auto_Analysis.md'
            if not analysis.is_file() or not analysis.read_text(encoding='utf-8').strip():
                issues.append(prefix + ' 欠本機分析')
            if entry is None:
                continue
            if n not in available:
                issues.append(prefix + ' 公開頁欠整場分析')
                continue
            by_no = _one_per(available[n]['horses'], 'horse_number')
            public = set(by_no)
            if public != expected:
                issues.append(f'{prefix} 公開頁馬號同排位表不符，欠 {len(expected-public)}、多 {len(public-expected)}')
            elif any(_runner_name(h.get('horse_name')) != names[j] for j, h in by_no.items()):
                issues.append(f'{prefix} 公開頁馬名同排位表不符')
        except Incomplete as exc:
            issues.append(f'{prefix} {exc}')
        except (OSError, ValueError, TypeError, KeyError, AttributeError, csv.Error):
            issues.append(prefix + ' 無法核對本機或公開頁紀錄')
    return issues


_SCORE_ARTIFACT = re.compile(r'Race_[1-9][0-9]*_Auto_(?:Analysis\.md|Scoring\.csv)\Z')


def _has_score_artifacts(folder):
    """Partial genuine scoring blocks recovery; temp names do not count."""
    try:
        if not stat.S_ISDIR(folder.lstat().st_mode):
            raise Incomplete('本機場次目錄無效')
        found = False
        for path in folder.iterdir():
            if path.name != 'Meeting_Auto_Scoring.csv' and not _SCORE_ARTIFACT.fullmatch(path.name):
                continue
            # A vanished, linked, or non-regular canonical artifact is ambiguous,
            # not evidence that this is an unanalysed meeting.
            if not stat.S_ISREG(path.lstat().st_mode):
                raise Incomplete('本機評分檔型不明')
            found = True
        if not stat.S_ISDIR(folder.lstat().st_mode):
            raise Incomplete('本機場次目錄已變更')
        return found
    except OSError as exc:
        raise Incomplete('本機場次無法讀取') from exc


def compare(day, timetable, payload, root, *, missing_live=()):
    """A check only. Missing data must never trigger scoring, writes or repairs here."""
    import au_daily_schedule as schedule
    key = schedule._venue_key
    missing_keys = {key(name) for name in missing_live}
    dirs, live = defaultdict(list), defaultdict(list)
    try:
        source = Path(root)
        if not stat.S_ISDIR(source.stat().st_mode):
            raise Incomplete('本機資料根目錄無法讀取')
        for folder in source.iterdir():
            if not folder.name.startswith(day + ' '):
                continue
            if not stat.S_ISDIR(folder.lstat().st_mode):
                raise Incomplete('本機場次目錄檔型不明')
            name = re.sub(r'\s+Race\s+[\d\-]+$', '', folder.name[11:]).strip()
            dirs[key(name)].append(folder)
        if not stat.S_ISDIR(source.stat().st_mode):
            raise Incomplete('本機資料根目錄已變更')
    except OSError as exc:
        raise Incomplete('本機資料根目錄無法讀取') from exc
    for name, entry in payload['races'].items():
        m = entry['meeting']
        if m.get('date') == day and m.get('region') == 'au':
            if name != f"{day}|{m['venue']}":
                raise Incomplete('公開場次索引唔吻合')
            live[key(m['venue'])].append(entry)
    issues = []
    for venue, slot in timetable.items():
        k = key(venue)
        if not slot['races']:
            # An entirely abandoned meeting may still be displayed, but never
            # as a normal live card. No local analysis is required to check it.
            if len(live[k]) > 1:
                issues.append(f'{venue} 公開場次不唯一')
            elif live[k]:
                try:
                    listing = live[k][0]['races_by_analyst']
                    rows = _one_per(listing.get('auto', listing.get('Kelvin')), 'race_number')
                    issues.extend(_cancelled_issues(venue, slot, rows))
                    if set(rows) - set(slot['abandoned']):
                        issues.append(f'{venue} 公開頁出現賽程以外場號')
                except (Incomplete, KeyError, TypeError, AttributeError):
                    issues.append(f'{venue} 公開取消名單未能核對')
            continue
        missing = k in missing_keys
        if missing and not live[k]:
            # A failed extraction can leave a card or an empty folder. Only
            # a genuinely unanalysed venue can use the once-a-day recovery.
            # Keep partial scores, stale analysis and ambiguous aliases blocked.
            if not dirs[k] or (len(dirs[k]) == 1 and not _has_score_artifacts(dirs[k][0])):
                continue
        if len(dirs[k]) != 1 or len(live[k]) != int(not missing):
            issues.append(f'{venue} 未能唯一核對本機同公開場次')
            continue
        try:
            entry = None if missing else live[k][0]
            issues.extend(_meeting_issues(venue, slot, dirs[k][0], entry))
        except Incomplete as exc:
            issues.append(f'{venue} {exc}')
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            issues.append(f'{venue} 時間表或公開名單未能核對')
    unknown = (set(live) | set(dirs)) - {key(name) for name in timetable}
    if unknown:
        issues.append(f'本機或公開頁有 {len(unknown)} 個場地未見於全日賽程')
    return issues
