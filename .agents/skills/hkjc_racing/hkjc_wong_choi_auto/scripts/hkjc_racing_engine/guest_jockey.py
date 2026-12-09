"""Display-only HKJC jockey history, strictly before the meeting date."""
from datetime import date, timedelta
from functools import lru_cache
import json
from pathlib import Path

from . import live_priors


def classify(jockey, race_date=None, rows=()):
    """Classify valid, dated HK rides; rows contain date, jockey and pos."""
    day = live_priors.hk_today() if race_date is None else live_priors._parse_as_of_date(race_date)
    if day is None or not str(jockey or '').strip():
        return None
    name = str(jockey).strip()
    prior = []
    if not isinstance(rows, (list, tuple)):
        return None
    for row in rows:
        if not isinstance(row, dict) or not all(k in row and row[k] is not None for k in ('date', 'jockey', 'pos')):
            return None
        d = live_priors._parse_as_of_date(row.get('date'))
        if d is None or not isinstance(row['jockey'], str) or not isinstance(row['pos'], (str, int)):
            return None
        p = str(row.get('pos') or '').strip()
        if d < day and str(row.get('jockey') or '').strip() == name and p.isdigit() and int(p) > 0:
            prior.append((d, int(p)))
    n = len(prior)
    recent = sum(d >= day - timedelta(days=365) for d, _ in prior)
    placed = sum(p <= 3 for _, p in prior)
    return {'low_record': recent < 30, 'class': 'unknown' if n < 5 else ('strong' if placed * 5 >= n else 'weak'),
            'rides_365': recent, 'past_rides': n, 'top3_rate': placed / n * 100 if n else None}


@lru_cache(maxsize=1)
def load_results():
    """Read the same HKJC JSON corpus used by performance_figure."""
    from .performance_figure import _root
    root = _root()
    paths = sorted((root / '_research_old_season_results').glob('*.json'))
    paths += sorted((root / 'HKJC_Race_Results_Database').glob('hkjc results */*/*.json'))
    if not paths:
        return None
    rows, seen = {}, set()
    for path in paths:
        try:
            payload = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return None
        if not isinstance(payload, dict) or not payload:
            return None
        for key, race in payload.items():
            if (not isinstance(race, dict) or not live_priors._parse_as_of_date(race.get('racedate'))
                    or not isinstance(race.get('results'), list) or not race['results']):
                return None
            venue = 'HV' if str(race.get('venue')) in ('跑馬地', 'HappyValley') else 'ST'
            rid = (str(race.get('racedate')), venue, str(race.get('race_no') or key))
            if rid in seen:
                continue
            seen.add(rid)
            for r in race['results']:
                if (not isinstance(r, dict) or not isinstance(r.get('jockey'), str)
                        or not r['jockey'].strip() or not isinstance(r.get('pos'), (str, int))):
                    return None
                name = str(r['jockey']).strip()
                rows.setdefault(name, []).append({'date': rid[0], 'jockey': name, 'pos': r['pos']})
    return rows if seen else None


def for_race(jockey, race_date):
    try:
        if live_priors._parse_as_of_date(race_date) is None:
            return None
        rows = load_results()
        return classify(jockey, race_date, rows.get(str(jockey or '').strip(), ())) if isinstance(rows, dict) else None
    except Exception:
        # This display-only annotation must never interrupt scoring.
        return None
