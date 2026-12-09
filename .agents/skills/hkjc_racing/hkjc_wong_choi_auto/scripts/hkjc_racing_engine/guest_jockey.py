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
    for row in rows:
        d = live_priors._parse_as_of_date(row.get('date'))
        p = str(row.get('pos') or '').strip()
        if d and d < day and str(row.get('jockey') or '').strip() == name and p.isdigit() and int(p) > 0:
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
        for key, race in payload.items():
            if not isinstance(race, dict) or not race.get('results'):
                continue
            venue = 'HV' if str(race.get('venue')) in ('跑馬地', 'HappyValley') else 'ST'
            rid = (str(race.get('racedate')), venue, str(race.get('race_no') or key))
            if rid in seen:
                continue
            seen.add(rid)
            for r in race['results']:
                if isinstance(r, dict):
                    name = str(r.get('jockey') or '').strip()
                    rows.setdefault(name, []).append({'date': rid[0], 'jockey': name, 'pos': r.get('pos')})
    return rows if seen else None


def for_race(jockey, race_date):
    if live_priors._parse_as_of_date(race_date) is None:
        return None
    rows = load_results()
    return classify(jockey, race_date, rows.get(str(jockey or '').strip(), ())) if rows is not None else None
