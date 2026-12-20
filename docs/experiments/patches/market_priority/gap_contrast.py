"""Matched-market comparisons of existing levels; descriptive, no fitting.

S/A, S/A/B and S denote the existing >=10, >=4 and >=15 groups. Common
cells have weight min(high count, low count); zero support yields None.
"""
from datetime import date
from leader_agreement import _bucket, _size, summarize

HIGH = {'10': frozenset(('S', 'A')), '4': frozenset(('S', 'A', 'B')),
        '15': frozenset(('S',))}
LEVELS = ('S', 'A', 'B', 'C')


def summarize_days(rows_by_day):
    if type(rows_by_day) is not dict or not rows_by_day:
        raise ValueError('missing days')
    for day, rows in rows_by_day.items():
        if type(day) is not str:
            raise ValueError('invalid day')
        try:
            parsed = date.fromisoformat(day)
        except ValueError:
            raise ValueError('invalid day') from None
        if parsed.isoformat() != day or not isinstance(rows, (list, tuple)) or not rows:
            raise ValueError('invalid day or empty cohort')
    days = sorted(rows_by_day)
    bands = {level: {'n': 0, 'top2': 0, 'win': 0} for level in LEVELS}
    validated = {}
    for day in days:
        validated[day] = []
        for level, item in rows_by_day[day]:
            if level not in LEVELS or type(item) is not dict:
                raise ValueError('invalid level or metrics')
            top2, win = item['leader_top2'], item['leader_win']
            if type(top2) is not int or type(win) is not int or top2 not in (0, 1) or win not in (0, 1) or win > top2:
                raise ValueError('invalid outcome')
            _bucket(item['market_prob_model_leader'])
            _size(item['n'])
            validated[day].append((level, item))
            band = bands[level]
            band['n'] += 1
            band['top2'] += top2
            band['win'] += win
    result = {}
    for contrast, high in HIGH.items():
        transformed = {day: [{**item, 'agreed': level in high} for level, item in validated[day]]
                       for day in days}
        # Existing B strata and smaller-group weighting; agreed means high.
        total = summarize([r for day in days for r in transformed[day]], 'B')
        keys = [s['key'] for s in total['strata']]
        indices = {key: i for i, key in enumerate(keys)}
        daily = []
        for day in days:
            cells = []
            for cell in summarize(transformed[day], 'B')['strata']:
                cells.append([indices[cell['key']], *(cell[side][field]
                    for side in ('agreed', 'differs') for field in ('n', 'top2', 'win'))])
            daily.append(cells)
        std = total['standardized']
        result[contrast] = {'day_order': days, 'strata': keys, 'days': daily,
            'summary': {'overlap_strata': total['overlap_strata'], 'overlap_races': total['overlap_races'],
                        'uncovered_hi': total['uncovered_agreed'], 'uncovered_lo': total['uncovered_differs'],
                        'sparse_strata': sum(s['low_sample'] and min(s['agreed']['n'], s['differs']['n']) > 0
                                     for s in total['strata']),
                        'sparse_definition': 'either group <10',
                        'standardized': {'weight': std['weight'], 'hi_top2': std['agreed_top2'],
                                         'lo_top2': std['differs_top2'], 'hi_win': std['agreed_win'],
                                         'lo_win': std['differs_win']}}}
    return {'bands': bands, 'contrasts': result}
