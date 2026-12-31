import pytest

@pytest.mark.parametrize('day,expected', [
    ('2026-12-31', (2026, 2026)), ('2027-01-01', (2026, 2027)),
    ('2027-01-31', (2026, 2027)), ('2027-02-01', (2027, 2027)),
])
def test_history_year_window(day, expected):
    from tennis_wc.run import _history_year_window
    assert _history_year_window(day) == expected


def test_result_files_cover_cross_year_tournament_window():
    from tennis_wc.sources.ingest_tennismylife import _candidate_files
    files = [{'name': f'{year}_wta.csv'} for year in (2026, 2027)]
    for day in ('2027-01-01', '2027-01-20', '2026-12-31'):
        assert _candidate_files(files, {day}) == files
    assert _candidate_files(files, {'2027-02-01'}) == files[1:]
