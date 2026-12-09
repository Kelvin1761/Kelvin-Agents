from datetime import date, timedelta
from hkjc_racing_engine import guest_jockey


def rows(n, places=0, day=date(2026, 12, 9)):
    return [{'date': (day - timedelta(days=1)).isoformat(), 'jockey': '甲', 'pos': 1 if i < places else 4} for i in range(n)]


def test_boundaries_and_day_exclusion():
    day = date(2026, 12, 9)
    assert guest_jockey.classify('甲', day, rows(29))['low_record']
    assert not guest_jockey.classify('甲', day, rows(30))['low_record']
    assert guest_jockey.classify('甲', day, rows(4, 4))['class'] == 'unknown'
    assert guest_jockey.classify('甲', day, rows(5, 1))['class'] == 'strong'
    assert guest_jockey.classify('甲', day, rows(1000, 199))['class'] == 'weak'
    data = rows(5, 1) + [{'date': day.isoformat(), 'jockey': '甲', 'pos': 1}, {'date': (day-timedelta(days=365)).isoformat(), 'jockey': '甲', 'pos': 2}]
    result = guest_jockey.classify('甲', day, data)
    assert result['past_rides'] == 6 and result['rides_365'] == 6


def test_default_uses_hong_kong_date(monkeypatch):
    day = date(2026, 12, 9)
    monkeypatch.setattr(guest_jockey.live_priors, 'hk_today', lambda: day)
    assert guest_jockey.classify('甲', rows=rows(5, 1, day))['past_rides'] == 5


def test_hk_today_uses_hong_kong_timezone(monkeypatch):
    from datetime import datetime
    class Clock:
        @staticmethod
        def now(tz):
            assert tz.key == 'Asia/Hong_Kong'
            return datetime(2026, 12, 9, 23, 30, tzinfo=tz)
    monkeypatch.setattr(guest_jockey.live_priors, 'datetime', Clock)
    assert guest_jockey.live_priors.hk_today() == date(2026, 12, 9)


def test_results_source_deduplicates_and_unavailable_is_not_zero(tmp_path, monkeypatch):
    import json
    from hkjc_racing_engine import performance_figure
    monkeypatch.setattr(performance_figure, '_root', lambda: tmp_path)
    guest_jockey.load_results.cache_clear()
    assert guest_jockey.for_race('甲', '2026-12-09') is None
    folder = tmp_path / '_research_old_season_results'
    folder.mkdir()
    race = {'1': {'racedate': '2026-12-01', 'venue': '跑馬地', 'race_no': 1,
                  'results': [{'jockey': '甲', 'pos': '1'}]}}
    (folder / 'a.json').write_text(json.dumps(race))
    (folder / 'b.json').write_text(json.dumps(race))
    guest_jockey.load_results.cache_clear()
    assert guest_jockey.for_race('甲', '2026-12-09')['past_rides'] == 1
    guest_jockey.load_results.cache_clear()


def test_malformed_results_are_unavailable(tmp_path, monkeypatch):
    import json
    from hkjc_racing_engine import performance_figure
    monkeypatch.setattr(performance_figure, '_root', lambda: tmp_path)
    folder = tmp_path / '_research_old_season_results'
    folder.mkdir()
    path = folder / 'a.json'
    for payload in ([], {'1': {'racedate': '2026-12-01', 'results': 42}},
                    {'1': {'results': [{'jockey': '甲', 'pos': 1}]}},
                    {'1': {'racedate': '2026-12-01', 'results': None}},
                    {'1': {'racedate': 'invalid', 'results': [{'jockey': '甲', 'pos': 1}]}},
                    {'1': {'racedate': '2026-12-01', 'results': [{'jockey': None, 'pos': 1}]}}, None):
        path.write_text(json.dumps(payload))
        guest_jockey.load_results.cache_clear()
        assert guest_jockey.for_race('甲', '2026-12-09') is None
    guest_jockey.load_results.cache_clear()
    assert guest_jockey.classify('甲', date(2026, 12, 9), [None])['past_rides'] == 0
    assert guest_jockey.classify('甲', date(2026, 12, 9), None) is None


def test_future_bad_files_do_not_change_prior_and_bad_rows_are_skipped(tmp_path, monkeypatch):
    import json
    from hkjc_racing_engine import performance_figure
    monkeypatch.setattr(performance_figure, '_root', lambda: tmp_path)
    folder = tmp_path / '_research_old_season_results'
    folder.mkdir()
    race = {'1': {'racedate': '2026-12-08', 'results': [
        {'jockey': '甲', 'pos': p} for p in (1, 4, 4, 4, 4)] + [None, {'jockey': None, 'pos': 1}]}}
    (folder / '2026-12-08.json').write_text(json.dumps(race))
    guest_jockey.load_results.cache_clear()
    expected = guest_jockey.for_race('甲', '2026-12-09')
    assert expected['class'] == 'strong' and expected['past_rides'] == 5
    for day in ('2026-12-09', '2026-12-10'):
        path = folder / f'{day}.json'
        path.write_text(json.dumps({'1': {'racedate': day, 'results': 42}}))
    original_read = type(folder).read_text
    def guarded_read(path, *args, **kwargs):
        assert path.name not in ('2026-12-09.json', '2026-12-10.json')
        return original_read(path, *args, **kwargs)
    monkeypatch.setattr(type(folder), 'read_text', guarded_read)
    guest_jockey.load_results.cache_clear()
    assert guest_jockey.for_race('甲', '2026-12-09') == expected
    # Even an undated legacy container must filter a future race before validation.
    (folder / 'legacy.json').write_text(json.dumps({'1': {'racedate': '2026-12-10', 'results': 42}}))
    guest_jockey.load_results.cache_clear()
    assert guest_jockey.for_race('甲', '2026-12-09') == expected
    guest_jockey.load_results.cache_clear()
