from datetime import date, timedelta
from hkjc_racing_engine.rating_manage import observations, trainer_drop_rate


def history(ratings, margin='5'):
    today = date(2026, 12, 20)
    return [{'date': (today - timedelta(days=10 * (i + 1))).isoformat(),
             'rating': rating, 'lbw': margin} for i, rating in enumerate(ratings)]


def test_first_second_and_missing():
    first = history([60, 64, 64, 64, 64, 64, 64])
    assert observations(58, '2026-12-20', first)['first_drop'] is True
    second = history([58, 60, 64, 64, 64, 64, 64, 64])
    result = observations(58, '2026-12-20', second)
    assert result['second_drop'] is True and result['first_drop'] is False
    assert observations(58, '2026-12-20', first[:6])['first_drop'] is None
    assert result['near_class_floor'] is None
    first[3]['rating'] = None
    assert observations(58, '2026-12-20', first)['first_drop'] is None


def test_margin_rest_and_dates():
    rows = history([60] * 7, '5-1/2')
    assert observations(54, '2026-12-20', rows)['two_large_defeats_drop'] is True
    rows[0]['lbw'] = 'unknown'
    assert observations(54, '2026-12-20', rows)['two_large_defeats_drop'] is None
    for row in rows:
        row['date'] = (date.fromisoformat(row['date']) - timedelta(days=60)).isoformat()
    rows.extend([{'date': '2026-12-20', 'rating': 100}, {'date': '2026-12-21', 'rating': 100}])
    assert observations(54, '2026-12-20', rows)['rest_low_rating'] is True
    assert observations(55, '2026-12-20', rows)['rest_low_rating'] is False
    assert observations(None, '2026-12-20', rows)['rest_low_rating'] is None


def test_trainer_threshold_and_strict_cutoff():
    def profile(i):
        return [{'date': '2026-12-19', 'rating': 50, 'trainer': 'T', 'pos': 1 if i == 0 else 2},
                {'date': '2026-11-01', 'rating': 52},
                {'date': '2026-12-20', 'rating': 48, 'trainer': 'T', 'pos': 1}]
    assert trainer_drop_rate([profile(i) for i in range(19)], 'T', '2026-12-20') == (None, 19)
    assert trainer_drop_rate([profile(i) for i in range(20)], 'T', '2026-12-20') == (0.05, 20)
