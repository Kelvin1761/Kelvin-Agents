"""Bounded, optional price-capture diagnostics; never retain prices or runner IDs."""
from collections import Counter

from odds_quality import runner_priced, valid_price

MAX_PAGES = 32
MAX_COUNT = 999
EVENTS = frozenset({'mapping_missing', 'cache_missing', 'race_number_missing', 'parse_error'})
LABELS = frozenset({'morning-refresh', 'analysis', 'morning-rebuild', 'fill-today'})


def _count(n):
    return min(max(int(n), 0), MAX_COUNT)


class Coverage:
    def __init__(self):
        self.events = Counter()
        self.rows = []
        self.truncated = 0
        self.seen = set()

    def event(self, category):
        try:
            if category in EVENTS:
                self.events[category] = _count(self.events[category] + 1)
        except Exception:
            pass

    def page(self, race, live, field, active_count):
        """Inputs are ephemeral; output only coarse counts. Active IDs are not known."""
        try:
            if type(race) is not int or not 1 <= race <= 999 or not isinstance(live, dict):
                self.event('race_number_missing')
                return
            if len(self.rows) >= MAX_PAGES:
                self.truncated = _count(self.truncated + 1)
                return
            matched, invalid = {}, 0
            for number, item in live.items():
                try:
                    n = int(number)
                    if n <= 0 or n in matched:
                        raise ValueError('invalid number')
                except (TypeError, ValueError):
                    invalid += 1
                    continue
                matched[n] = item
            known = isinstance(field, set) and bool(field)
            field = field if known else set()
            active_known = type(active_count) is int and active_count > 0
            win = {n for n, item in matched.items() if isinstance(item, dict)
                   and valid_price(item.get('Sportsbet-FixedWin'))}
            priced = ({n for n, item in matched.items() if runner_priced(
                {'market_win_odds': item.get('Sportsbet-FixedWin'),
                 'market_place_odds': item.get('Sportsbet-FixedPlace')} if isinstance(item, dict) else {},
                active_count)} if active_known else None)
            duplicate = race in self.seen
            self.seen.add(race)
            self.rows.append({'race': race, 'duplicate_race_number': duplicate,
                              'mapped_runners': _count(len(matched)),
                              'invalid_runner_numbers': _count(invalid),
                              'field_count': _count(len(field)) if known else None,
                              'active_count': _count(active_count) if type(active_count) is int and active_count > 0 else None,
                              'win_priced_count': _count(len(win)),
                              'priced_count': _count(len(priced)) if priced is not None else None,
                              'priced_in_field': _count(len(priced & field)) if known and priced is not None else None,
                              'missing_from_page': _count(len(field - set(matched))) if known else None,
                              'outside_field': _count(len(set(matched) - field)) if known else None,
                              'active_runner_matching': 'unresolved',
                              'source_freshness': 'unverified'})
        except Exception:
            # Optional instrumentation must not affect capture.
            pass

    def emit(self, runlog, label):
        try:
            runlog.step('price-coverage', 'diagnostic', label=label if label in LABELS else 'other',
                        source='cached_page_observed', counts=dict(self.events),
                        races=list(self.rows), omitted_pages=self.truncated,
                        rendered_formguide='not_inspected', upstream_cause='unresolved')
        except Exception:
            pass


def create():
    try:
        return Coverage()
    except Exception:
        return None
