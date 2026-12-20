"""Research-only, fixed straight-course diagnostic; no model or production writes.

Candidate: per (course category, draw band) sum(y-p)/(N+100), multiplied by
2 and clipped to [-0.2,0.2] as a log multiplier. All races on the same date
are evaluated before that date updates the history. Missing course/draw gets
zero multiplier. Each field is renormalized; no fitting or tuning occurs.
"""
from collections import defaultdict
from itertools import groupby
from datetime import date
import math
import re


def _day(value):
    if not isinstance(value, str) or not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', value):
        raise ValueError('invalid date')
    return date.fromisoformat(value)


def _group(event, runner):
    course = event.get('course')
    draw = runner.get('draw')
    if not isinstance(course, str) or not course.strip() or type(draw) is not int or draw < 1:
        return None
    band = 'high' if draw >= 8 else ('mid' if draw >= 5 else 'low')
    return ('C/C+3' if course in ('C', 'C+3') else 'other', band)


def _season(d):
    year = d.year if d.month >= 9 else d.year - 1
    return f'{year}-{year + 1}'


def _validate(event):
    day = _day(event.get('date'))
    if type(event.get('race')) is not int or event['race'] <= 0:
        raise ValueError('invalid race number')
    runners = event.get('runners')
    if not isinstance(runners, list) or len(runners) < 2:
        raise ValueError('invalid field')
    ids, nums, ranks, finishes = set(), set(), set(), set()
    for r in runners:
        if not isinstance(r, dict) or not isinstance(r.get('id'), str) or not r['id'].strip():
            raise ValueError('invalid identity')
        for k in ('n', 'rank', 'finish'):
            if type(r.get(k)) is not int or r[k] <= 0:
                raise ValueError('invalid runner number, rank or finish')
        ids.add(r['id']); nums.add(r['n']); ranks.add(r['rank']); finishes.add(r['finish'])
    if any(len(x) != len(runners) for x in (ids, nums, ranks, finishes)) or 1 not in finishes:
        raise ValueError('duplicate runner or missing winner')
    ps = [r.get('p') for r in runners]
    if all(p is None for p in ps):
        return day, None
    if any(type(p) not in (float, int) or not math.isfinite(p) or p <= 0 or p > 1 for p in ps):
        raise ValueError('invalid or partially missing probabilities')
    if not math.isclose(sum(ps), 1., abs_tol=1e-5):
        raise ValueError('probabilities do not sum to one')
    return day, [float(p) / sum(ps) for p in ps]


def _empty():
    return {'races': 0, 'runners': 0, 'expected_wins': 0., 'actual_wins': 0., 'residual': 0.}


def analyse(events):
    """Aggregate only; no identities or individual race records in return value."""
    parsed = []
    seen = set()
    for event in events:
        d, ps = _validate(event)
        key = (d, event.get('venue'), event['race'])
        if key in seen:
            raise ValueError('duplicate race')
        seen.add(key)
        parsed.append((d, event, ps))
    parsed.sort(key=lambda x: x[0])
    hist = defaultdict(lambda: [0., 0])
    diagnostics = defaultdict(_empty)
    totals = {'races': 0, 'baseline_logloss': 0., 'candidate_logloss': 0.,
              'baseline_brier': 0., 'candidate_brier': 0., 'baseline_top1_wins': 0, 'candidate_top1_wins': 0}
    daily = defaultdict(lambda: [0, 0., 0.])
    missing_course = 0
    for d, day_events in groupby(parsed, key=lambda x: x[0]):
        pending = []
        for _, event, ps in day_events:
            if event.get('venue') != '沙田' or event.get('track') != 'Turf' or event.get('distance') not in (1000, 1200):
                continue
            cohort = 'straight' if event['distance'] == 1000 else 'control_1200'
            if ps is None:
                continue
            runners = event['runners']
            ys = [int(r['finish'] == 1) for r in runners]
            for label in ('overall', _season(d)):
                k = (label, cohort, 'all', 'all')
                a = diagnostics[k]; a['races'] += 1; a['runners'] += len(runners)
                a['expected_wins'] += sum(ps); a['actual_wins'] += sum(ys)
                if cohort == 'straight':
                    for g in {_group(event, r) or ('missing', 'missing') for r in runners}:
                        diagnostics[(label, cohort, *g)]['races'] += 1
                    for r, p, y in zip(runners, ps, ys):
                        g = _group(event, r) or ('missing', 'missing')
                        a = diagnostics[(label, cohort, *g)]
                        a['runners'] += 1; a['expected_wins'] += p; a['actual_wins'] += y
            if cohort != 'straight':
                continue
            if not event.get('course'):
                missing_course += 1
            factors = []
            for r in runners:
                group = _group(event, r)
                residual, n = hist[group] if group is not None else (0., 0)
                factors.append(math.exp(max(-.2, min(.2, 2 * residual / (n + 100)))))
            raw = [p * f for p, f in zip(ps, factors)]
            cand = [p / sum(raw) for p in raw]
            win = ys.index(1)
            bll, cll = -math.log(ps[win]), -math.log(cand[win])
            totals['races'] += 1; totals['baseline_logloss'] += bll; totals['candidate_logloss'] += cll
            totals['baseline_brier'] += sum((p-y)**2 for p, y in zip(ps, ys))
            totals['candidate_brier'] += sum((p-y)**2 for p, y in zip(cand, ys))
            totals['baseline_top1_wins'] += int(max(range(len(ps)), key=ps.__getitem__) == win)
            totals['candidate_top1_wins'] += int(max(range(len(cand)), key=cand.__getitem__) == win)
            daily[d.isoformat()][0] += 1; daily[d.isoformat()][1] += bll; daily[d.isoformat()][2] += cll
            pending.extend((g, y-p) for r, p, y in zip(runners, ps, ys) if (g := _group(event, r)) is not None)
        for group, residual in pending:
            hist[group][0] += residual; hist[group][1] += 1
    rows = []
    for (season, cohort, course, band), value in sorted(diagnostics.items()):
        value['residual'] = value['actual_wins'] - value['expected_wins']
        rows.append({'season': season, 'cohort': cohort, 'course': course, 'draw_band': band, **value})
    return {'diagnostics': rows, 'paired_straight': totals,
            'daily': [{'date': d, 'count': v[0], 'baseline_logloss_sum': v[1], 'candidate_logloss_sum': v[2]} for d, v in sorted(daily.items())],
            'straight_missing_course_races': missing_course,
            'limitations': 'Small samples; observational residuals, not causality. Same-day results excluded. No holdout or live change.'}
