"""Strict offline parser for a supplied HKJC zh-HK meeting summary body.

Amounts are announcements, not guaranteed dividends. No I/O or selections.
"""
import re
from datetime import date, datetime, time, timedelta, timezone

_HK = timezone(timedelta(hours=8))
_NUMBER = {'一': 1, '二': 2, '三': 3, '四': 4, '五': 5, '六': 6, '七': 7, '八': 8, '九': 9, '十': 10}


def _unique(matches, label):
    if len(matches) != 1:
        raise ValueError('missing or ambiguous ' + label)
    return matches[0]


def _amount(text):
    if text == '無':
        return 0
    if text == '$0':
        raise ValueError('zero must be explicitly stated as 無')
    if (len(text) > 19 or not text.isascii()
            or not re.fullmatch(r'\$(?:0|[1-9]\d{0,2}(?:,\d{3})*|[1-9]\d*)', text)):
        raise ValueError('invalid amount')
    return int(text[1:].replace(',', ''))


def parse_summary(text, *, day, venue, races):
    if not isinstance(text, str) or not text.strip() or not isinstance(venue, str) or not venue.strip() or type(races) is not int or races < 1:
        raise ValueError('invalid meeting')
    try:
        expected = date.fromisoformat(day)
    except (TypeError, ValueError) as exc:
        raise ValueError('invalid meeting date') from exc
    if (len(text) > 58_000 or expected.isoformat() != day or venue not in ('沙田', '跑馬地')
            or races > 14 or '\x00' in text):
        raise ValueError('invalid meeting scope')
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    heading = _unique([re.fullmatch(r'(\d{1,2})月(\d{1,2})日\s*-\s*(.+)', line) for line in lines
                       if re.fullmatch(r'\d{1,2}月\d{1,2}日\s*-\s*.+', line)], 'date heading')
    if (int(heading[1]), int(heading[2]), heading[3].strip()) != (expected.month, expected.day, venue):
        raise ValueError('meeting heading mismatch')
    dates = [m for line in lines if (m := re.fullmatch(r'賽事日期\s*:\s*(\d{1,2})/(\d{1,2})/(\d{4})\(星期([一二三四五六日])\)', line))]
    declared = _unique(dates, 'race date')
    if (int(declared[1]), int(declared[2]), int(declared[3])) != (expected.day, expected.month, expected.year) or '一二三四五六日'[expected.weekday()] != declared[4]:
        raise ValueError('race date mismatch')
    starts = [m for line in lines if (m := re.fullmatch(r'(\d+)\s*場\s+首場開跑時間\s*:\s*(\d{1,2}):(\d{2})', line))]
    start = _unique(starts, 'first race time')
    if int(start[1]) != races:
        raise ValueError('race count mismatch')
    try:
        first = datetime.combine(expected, time(int(start[2]), int(start[3])), _HK)
    except ValueError as exc:
        raise ValueError('invalid first race time') from exc
    header = '彩池\t多寶\t預計派彩'
    if lines.count('彩池') != 1 or lines.count(header) != 1:
        raise ValueError('missing or ambiguous pool table')
    begin, end = lines.index('彩池'), lines.index(header)
    if begin >= end:
        raise ValueError('invalid table order')
    schedules = {'孖T': {}, '三T': {}, '六環彩': {}}
    current = None
    known = {'孖T (D-T)': '孖T', '三T (T-T)': '三T', '六環彩 (6UP)': '六環彩'}
    seen = set()
    for line in lines[begin + 1:end]:
        parts = line.split('\t')
        if parts[0] in known:
            current = known[parts[0]]
            if current in seen or len(parts) != 2:
                raise ValueError('duplicate or malformed pool')
            seen.add(current)
            line = parts[1].strip()
        elif '\t' in line or re.match(r'[^：:]+\s*\([^)]*\)', line):
            if any(name in line for name in schedules):
                raise ValueError('unidentified schedule row')
            current = None
            continue
        if current is None:
            if any(name in line for name in schedules):
                raise ValueError('unidentified pool')
            continue
        if current == '三T':
            match = re.fullmatch(r'場次\s*：\s*(\d+(?:,\d+)*)', line)
            ordinal = 1
        else:
            match = re.fullmatch(r'第([一二三四五六七八九十])口' + re.escape(current) + r'\s*：\s*第\s*(\d+(?:,\d+)*)\s*場', line)
            ordinal = _NUMBER[match[1]] if match else None
        if not match:
            # Unrelated labelled sections terminate the schedule region.
            if re.match(r'[^：]+\s*\t', line):
                current = None
                continue
            raise ValueError('invalid pool schedule')
        legs = [int(n) for n in match[1 if current == '三T' else 2].split(',')]
        width = {'孖T': 2, '三T': 3, '六環彩': 6}[current]
        if ordinal in schedules[current] or len(legs) != width or legs != list(range(legs[0], legs[0] + width)) or legs[0] < 1 or legs[-1] > races:
            raise ValueError('invalid or duplicate leg')
        schedules[current][ordinal] = legs
    if seen != set(schedules) or any(not v or sorted(v) != list(range(1, len(v) + 1)) for v in schedules.values()):
        raise ValueError('missing pool or ordinal')
    for mapping in schedules.values():
        ordered = [v[0] for _, v in sorted(mapping.items())]
        if ordered != sorted(set(ordered)):
            raise ValueError('duplicate or reversed schedule')
    announcements = {'孖T': {}, '三T': {}, '六寶獎': {}}
    for line in lines[end + 1:]:
        parts = line.split('\t')
        if len(parts) != 3:
            if any(name in line for name in ('孖T', '三T', '六寶獎', '六環彩')):
                raise ValueError('malformed payout row')
            continue
        label = parts[0].strip()
        if label == '三T':
            pool, ordinal = '三T', 1
        else:
            match = re.fullmatch(r'第([一二三四五六七八九十])口\s*(孖T|六寶獎)', label)
            if not match:
                if any(name in label for name in ('孖T', '三T', '六寶獎', '六環彩')):
                    raise ValueError('invalid payout pool')
                continue
            ordinal, pool = _NUMBER[match[1]], match[2]
        if ordinal in announcements[pool]:
            raise ValueError('duplicate payout')
        announcements[pool][ordinal] = {'jackpot_hkd': _amount(parts[1].strip()), 'estimated_dividend_hkd': _amount(parts[2].strip())}
    for pool, schedule in (('孖T', '孖T'), ('三T', '三T'), ('六寶獎', '六環彩')):
        if set(announcements[pool]) != set(schedules[schedule]):
            raise ValueError('missing or mismatched payout')
    return {'date': expected.isoformat(), 'venue': venue, 'races': races,
            'first_race_at': first.isoformat(), 'estimated_not_guaranteed': True,
            'pools': {pool: [{'ordinal': ordinal, 'legs': legs,
                              **announcements['六寶獎' if pool == '六環彩' else pool][ordinal],
                              **({'dividend_kind': 'six_up_all_winners'} if pool == '六環彩' else {})}
                             for ordinal, legs in sorted(entries.items())]
                      for pool, entries in schedules.items()}}
