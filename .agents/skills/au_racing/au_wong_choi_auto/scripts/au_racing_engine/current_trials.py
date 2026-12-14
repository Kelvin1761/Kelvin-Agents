"""One definition of trials belonging to the current preparation."""
from datetime import date
import re


def iso_date(value):
    text = str(value or '')
    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', text):
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def current_prep_trials(data, race_date, starts=None, facts_section=None, rows=None):
    race = iso_date(race_date)
    facts = facts_section if facts_section is not None else data.get('facts_section', '')
    records = []
    for line in str(facts or '').splitlines():
        if not line.strip().startswith('|'):
            continue
        cols = [c.strip() for c in line.strip().strip('|').split('|')]
        if len(cols) >= 10 and cols[0] != '#':
            records.append(cols)
    cutoff = iso_date(data.get('fg_last_formal_date'))
    if cutoff is not None and (race is None or cutoff >= race):
        cutoff = None
    if cutoff is None:
        dates = [iso_date(c[2]) for c in records if '試閘' not in c[1]]
        cutoff = max((d for d in dates if d is not None and race is not None and d < race), default=None)
    try:
        debut = float(starts) == 0
    except (TypeError, ValueError):
        debut = False
    unverified = cutoff is None and not debut
    if rows is None:
        rows = data.get('fg_trials')
        if rows is None:
            rows = [{'date': c[2], 'finish_pos': c[7].split('/')[0].split(' ')[0], 'starters': None}
                    for c in records if '試閘' in c[1]]
    selected = []
    for row in rows:
        day = iso_date(row.get('date') or row.get('run_date'))
        if day is not None and race is not None and day < race and (cutoff is None or day > cutoff):
            selected.append(row)
    return selected, unverified


def trial_counts(rows):
    good = 0
    for row in rows:
        try:
            finish = int(row.get('finish_pos'))
            starters = int(row.get('starters') or 0)
        except (ValueError, TypeError):
            continue
        good += ((finish - 1) / (starters - 1) <= .4) if starters >= 2 else finish <= 3
    return len(rows), good
