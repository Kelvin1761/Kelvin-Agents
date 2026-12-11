"""Shared HKJC form-line opponent identity, recency and strength rules."""
import re
from datetime import datetime


def _name(row):
    value = str(row.get('opponents') or row.get('opponent') or row.get('horse_name') or '')
    value = re.sub(r'^\s*\[\d+\]\s*', '', value)
    value = re.sub(r'\s*\[ID:[^\]]*\]', '', value)
    value = re.sub(r'\s*[（(](?:頭馬|亞軍|季軍)[）)].*$', '', value).strip()
    return value if value not in ('未知', '賽果查詢失敗', '搵唔到對手', '') else ''


def _date(value):
    for fmt in ('%d/%m/%y', '%d/%m/%Y', '%Y/%m/%d', '%Y-%m-%d', '%d-%b-%Y'):
        try:
            return datetime.strptime(str(value).strip(), fmt)
        except ValueError:
            pass
    return datetime.min


def _id(row):
    explicit = str(row.get('horse_id') or row.get('opponent_id') or '').strip()
    match = re.search(r'\[ID:([^\]]+)\]', str(row.get('opponents') or row.get('opponent') or ''))
    return explicit or (match.group(1).strip() if match else '')


def before_cutoff(rows, cutoff):
    limit = _date(cutoff)
    if limit == datetime.min:
        return []
    return [row for row in rows if datetime.min < _date(row.get('date') or row.get('race_date')) < limit]


def dedupe_opponents(rows):
    """Keep latest encounter; unknown identities remain separate. IDs take priority."""
    names_to_ids = {}
    for row in rows:
        name, ident = _name(row), _id(row)
        if name and ident:
            names_to_ids.setdefault(name, set()).add(ident)
    selected = {}
    for i, row in enumerate(rows):
        name = _name(row)
        ident = _id(row)
        ids = names_to_ids.get(name, set())
        key = ('id', ident or next(iter(ids))) if ident or len(ids) == 1 else (('name', name) if name else ('unknown', i))
        if key not in selected or _date(row.get('date') or row.get('race_date')) > _date(rows[selected[key]].get('date') or rows[selected[key]].get('race_date')):
            selected[key] = i
    return [row for i, row in enumerate(rows) if i in set(selected.values())]


def strength_rating(rows):
    score = 0.0
    valid = 0
    for row in rows:
        label = str(row.get('strength') or '')
        if '超強' in label:
            score += 2
        elif '強組' in label:
            score += 1
        elif '中組' in label:
            score += .5
        elif '弱組' not in label:
            continue
        valid += 1
    if not valid:
        return '無資料', 'N/A'
    ratio = score / valid
    rating = '✅✅ 極強' if ratio >= .7 else '✅ 強' if ratio >= .5 else '中強' if ratio >= .3 else '中弱' if ratio >= .15 else '❌ 弱'
    return rating, f'{score:g}/{valid}'
