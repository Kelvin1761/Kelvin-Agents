"""Retrospective, dev-only handicap diagnostics; no production scoring changes."""
from collections import defaultdict
from datetime import date
import math

START = date(2020, 9, 1)
END = date(2024, 7, 31)
EVAL_START = date(2021, 9, 1)
SHRINK = 80
MAX_SHIFT = .03
EPS = .000001


def _date(value):
    if not isinstance(value, str):
        raise ValueError('invalid date')
    result = date.fromisoformat(value)
    if result.isoformat() != value:
        raise ValueError('noncanonical date')
    return result


def _grade(value):
    return value is None or (type(value) is int and 1 <= value <= 5)


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _optional_fields(row):
    if (not _grade(row.get('grade')) or
            (row.get('rating') is not None and (type(row['rating']) is not int or row['rating'] < 0)) or
            (row.get('weight') is not None and (not _number(row['weight']) or row['weight'] <= 0))):
        raise ValueError('invalid handicap fields')
    for key in ('trainer', 'jockey'):
        v = row.get(key)
        if v is not None and (not isinstance(v, str) or not v or v != v.strip()):
            raise ValueError('invalid participant name')


def _validate(events):
    if type(events) is not list:
        raise ValueError('expected event list')
    keys = set()
    for event in events:
        day = _date(event['date'])
        if not START <= day <= END:
            raise ValueError('outside dev window')
        race, venue = event['race'], event['venue']
        key = (day, venue, race)
        if (type(race) is not int or race < 1 or venue not in ('沙田', '跑馬地')
                or event['track'] not in ('Turf', 'AWT')
                or type(event['distance']) is not int or event['distance'] <= 0
                or (event['course'] is not None and not isinstance(event['course'], str))
                or not _grade(event['grade']) or key in keys):
            raise ValueError('invalid or duplicate event')
        keys.add(key)
        runners = event['runners']
        if type(runners) is not list or not runners:
            raise ValueError('missing runners')
        ids, numbers = set(), set()
        for r in runners:
            if not isinstance(r, dict) or not isinstance(r.get('id'), str) or not r['id'] or r['id'] != r['id'].strip() or r['id'] in ids:
                raise ValueError('invalid horse identity')
            ids.add(r['id'])
            n, rank, finish, p = r['n'], r['rank'], r['finish'], r['p']
            if (type(n) is not int or n <= 0 or n in numbers or type(rank) is not int or rank <= 0
                    or type(finish) is not int or finish <= 0
                    or (r.get('draw') is not None and (type(r['draw']) is not int or r['draw'] <= 0))
                    or (p is not None and (not _number(p) or not 0 < p < 1 or day < EVAL_START))):
                raise ValueError('invalid runner')
            numbers.add(n)
            _optional_fields(r)
            prior_days = []
            for key in ('prev', 'prev2'):
                prev = r.get(key)
                if prev is None:
                    prior_days.append(None)
                    continue
                if not isinstance(prev, dict):
                    raise ValueError('invalid previous run')
                prior = _date(prev['date'])
                if prior >= day or type(prev.get('finish')) is not int or prev['finish'] <= 0:
                    raise ValueError('invalid previous date or finish')
                _optional_fields(prev)
                prior_days.append(prior)
            if prior_days[1] is not None and (prior_days[0] is None or prior_days[1] >= prior_days[0]):
                raise ValueError('previous runs out of order')
    return sorted(events, key=lambda e: (e['date'], e['venue'], e['race']))


def _season(day):
    d = _date(day)
    year = d.year if d.month >= 9 else d.year - 1
    return f'{year}-{str(year + 1)[-2:]}'


def _loss(y, p):
    return -(y * math.log(p) + (1 - y) * math.log1p(-p))


def analyse(events):
    events = _validate(events)
    # Groups contain runner counts, not independent race counts.
    groups = defaultdict(lambda: [0, 0.0, 0])
    prior = {'trainer': defaultdict(lambda: [0, 0.0]),
             'jockey': defaultdict(lambda: [0, 0.0])}
    daily = defaultdict(lambda: [0, 0.0, 0.0])
    evidence = defaultdict(int)
    def add(season, name, p, y):
        for period in ('overall', season):
            stat = groups[(period, name)]
            stat[0] += 1
            stat[1] += p
            stat[2] += y
    index = 0
    while index < len(events):
        day = events[index]['date']
        end = index
        while end < len(events) and events[end]['date'] == day:
            end += 1
        updates = []
        for event in events[index:end]:
            season = _season(day)
            runners = event['runners']
            all_present = all(r['p'] is not None for r in runners)
            valid_total = all_present and abs(sum(r['p'] for r in runners) - 1.0) <= 1e-6
            winners = sum(r['finish'] == 1 for r in runners)
            has_drop = any(event['grade'] is not None and r.get('prev') is not None
                           and r['prev'].get('grade') is not None
                           and event['grade'] > r['prev']['grade'] for r in runners)
            eligible = valid_total and winners == 1 and has_drop
            evidence['races'] += 1
            if not all_present:
                evidence['races_missing_probability'] += 1
            elif not valid_total:
                evidence['races_invalid_probability_sum'] += 1
            if winners != 1:
                evidence['races_nonunique_winner'] += 1
            if not has_drop:
                evidence['races_without_verified_drop'] += 1
            if eligible:
                evidence['eligible_races'] += 1
            race_candidates, race_updates = [], []
            for r in runners:
                evidence['runners'] += 1
                p = r['p']
                if p is None:
                    evidence['without_probability'] += 1
                    continue
                evidence['with_probability'] += 1
                if not valid_total or winners != 1:
                    evidence['excluded_unusable_field'] += 1
                    continue
                y = int(r['finish'] == 1)
                prev, prev2 = r.get('prev'), r.get('prev2')
                grade, previous_grade = event['grade'], prev.get('grade') if prev else None
                drop = grade is not None and previous_grade is not None and grade > previous_grade
                if grade is None or previous_grade is None:
                    evidence['unknown_class_comparison'] += 1
                elif drop:
                    add(season, 'class_drop', p, y)
                elif grade == previous_grade:
                    add(season, 'same_class', p, y)
                else:
                    add(season, 'class_up', p, y)
                ratings = [r.get('rating'), prev.get('rating') if prev else None,
                           prev2.get('rating') if prev2 else None]
                if all(v is not None for v in ratings):
                    add(season, 'two_rating_drops' if ratings[0] < ratings[1] < ratings[2]
                        else 'other_rating_sequences', p, y)
                else:
                    evidence['unknown_two_rating_drops'] += 1
                if drop:
                    for role in ('trainer', 'jockey'):
                        if r.get(role) and prev.get(role):
                            add(season, 'drop_' + role + ('_same' if r[role] == prev[role] else '_changed'), p, y)
                        else:
                            evidence['unknown_drop_' + role] += 1
                    if r.get('weight') is not None and prev.get('weight') is not None:
                        delta = r['weight'] - prev['weight']
                        label = 'down' if delta < 0 else 'up' if delta > 0 else 'same'
                        add(season, 'drop_actual_weight_' + label, p, y)
                    else:
                        evidence['unknown_drop_actual_weight'] += 1
                shift = 0.0
                if drop:
                    for role in ('trainer', 'jockey'):
                        if r.get(role):
                            n, residual = prior[role][r[role]]
                            shift += .5 * residual / (n + SHRINK)
                    shift = max(-MAX_SHIFT, min(MAX_SHIFT, shift))
                    for role in ('trainer', 'jockey'):
                        if r.get(role):
                            race_updates.append((role, r[role], y - p))
                if eligible:
                    candidate = max(EPS, min(1 - EPS, p + shift))
                    race_candidates.append((p, candidate, y))
            if eligible:
                denominator = sum(row[1] for row in race_candidates)
                winner = next(row for row in race_candidates if row[2] == 1)
                day_stats = daily[day]
                day_stats[0] += 1
                day_stats[1] -= math.log(winner[0] / sum(row[0] for row in race_candidates))
                day_stats[2] -= math.log(winner[1] / denominator)
                updates.extend(race_updates)
        for role, name, residual in updates:
            stat = prior[role][name]
            stat[0] += 1
            stat[1] += residual
        index = end
    periods = {}
    for (period, name), (n, expected, wins) in sorted(groups.items()):
        periods.setdefault(period, {})[name] = {'count': n, 'expected_wins': expected,
                                                'actual_wins': wins, 'residual_wins': wins - expected}
    return {'research_only': True, 'diagnostics': periods, 'evidence': dict(sorted(evidence.items())),
            'daily_logloss': {day: values for day, values in sorted(daily.items())},
            'candidate': {'population': 'class_drop_only', 'shrinkage': SHRINK,
                          'role_weight': .5, 'max_shift': MAX_SHIFT, 'epsilon': EPS,
                          'history': 'earlier days only; class drops in complete eligible races',
                          'evaluation': 'complete races with at least one known class drop; winner log loss',
                          'normalization': 'clip each candidate then normalize over full field'},
            'limitations': ['historical actual weight is retrospective, not a pre-race modifier',
                            'residuals are descriptive and not independent causal effects',
                            'no inference of intent', 'not a point-in-time source verification',
                            'no promotion authorization']}
