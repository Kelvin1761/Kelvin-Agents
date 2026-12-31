import pytest

@pytest.mark.parametrize('day,expected', [
    ('2026-12-31', (2026, 2026)), ('2027-01-01', (2026, 2027)),
    ('2027-01-31', (2026, 2027)), ('2027-02-01', (2027, 2027)),
])
def test_history_year_window(day, expected):
    from tennis_wc.run import _history_year_window
    assert _history_year_window(day) == expected
