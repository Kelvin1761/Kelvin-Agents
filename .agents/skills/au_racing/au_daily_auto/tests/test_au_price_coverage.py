import json
import sys
import types
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import au_price_coverage as C
import au_daily_schedule as S


def test_coverage_counts_only_and_unknown_active():
    c = C.Coverage()
    live = {1: {'Sportsbet-FixedWin': 4.5, 'Sportsbet-FixedPlace': 1.8},
            2: {'Sportsbet-FixedWin': 5.5}, 9: {}, 'bad': {}}
    c.page(3, live, {1,2,3}, 5)
    r = c.rows[0]
    assert (r['field_count'], r['active_count'], r['priced_count'], r['priced_in_field']) == (3,5,1,1)
    assert (r['missing_from_page'], r['outside_field'], r['invalid_runner_numbers']) == (1,1,1)
    assert r['active_runner_matching'] == 'unresolved'
    assert '4.5' not in json.dumps(r) and '5.5' not in json.dumps(r)
    c.page(4, live, None, None)
    assert c.rows[1]['priced_count'] is None and c.rows[1]['missing_from_page'] is None
    assert c.rows[1]['win_priced_count'] == 2


def test_small_field_and_bounded_output():
    c = C.Coverage()
    for _ in range(C.MAX_PAGES + 3):
        c.page(2, {1: {'Sportsbet-FixedWin': 3}}, {1,2}, 2)
    assert len(c.rows) == C.MAX_PAGES and c.truncated == 3
    assert c.rows[0]['priced_count'] == 1 and c.rows[1]['duplicate_race_number']
    c.event('parse_error'); c.event('not_whitelisted')
    assert dict(c.events) == {'parse_error': 1}


def test_optional_failure_does_not_change_capture(tmp_path, monkeypatch):
    class Fetch:
        def __init__(self, **kwargs): pass
        def _cache_path(self, url): return tmp_path / 'synthetic-cache'
    class Log:
        def __init__(self): self.events = []
        def step(self, *a, **kw): self.events.append((a,kw))
        def warn(self, *a): raise AssertionError('no warning expected')
    fake = types.ModuleType('claw_sportsbet_form')
    fake.BASE = 'https://synthetic.invalid'
    fake.SportsbetFormFetcher = Fetch
    fake.cached_page_race_number = lambda _: 1
    fake.cached_page_odds = lambda _: {1: {'Sportsbet-FixedWin': 3, 'Sportsbet-FixedPlace': 2}}
    fake.parse_odds_html = lambda _: {}
    fake._odds_sidecar = lambda _: {'captured_at': '2020-01-01T00:00:00+00:00'}
    fake.cached_quote_epoch = lambda _, side=None: 1577836800.0
    fake.SIDECAR_STALE_SLACK_SECONDS = 1
    fake.cached_page_data = lambda _: (fake.cached_page_odds(_), None)
    (tmp_path / 'synthetic-cache').write_text('synthetic')
    (tmp_path / 'x Race 1 Racecard.md').write_text('1. Horse\n')
    monkeypatch.setitem(sys.modules, 'claw_sportsbet_form', fake)
    monkeypatch.setattr(S, 'load_mapping', lambda: {'key': {'meetingId': 'x', 'races': ['y']}})
    log = Log()
    with patch.object(C.Coverage, 'page', side_effect=RuntimeError('optional failure')):
        assert S.record_odds_from_cache(log, tmp_path, 'key', 'morning-refresh') == 1
    assert any(a[0] == 'odds-snapshot' for a,_ in log.events)
    assert any(a[0] == 'price-coverage' for a,_ in log.events)
    assert len(json.loads((tmp_path / 'odds_history.json').read_text())['1']) == 1


def test_emit_failure_is_ignored():
    class Broken:
        def step(self, *args, **kwargs): raise RuntimeError('no logging')
    C.Coverage().emit(Broken(), 'unknown-input')


def test_cache_failures_are_counted_without_inventing_race_ids(tmp_path, monkeypatch):
    class Fetch:
        def __init__(self, **kwargs): pass
        def _cache_path(self, url): return tmp_path / url.rsplit('/', 2)[-2]
    class Log:
        def __init__(self): self.steps = []
        def step(self, *args, **kwargs): self.steps.append((args, kwargs))
    fake = types.ModuleType('claw_sportsbet_form')
    fake.BASE = 'https://synthetic.invalid'
    fake.SportsbetFormFetcher = Fetch
    fake.cached_page_race_number = lambda p: None if p.name == 'bad-number' else 1
    def parse(p):
        raise ValueError('synthetic parsing failure')
    fake.cached_page_odds = parse
    for name in ('bad-number', 'bad-parse'):
        (tmp_path / name).write_text('fixture')
    monkeypatch.setitem(sys.modules, 'claw_sportsbet_form', fake)
    monkeypatch.setattr(S, 'load_mapping', lambda: {'key': {'meetingId':'x', 'races':['missing','bad-number','bad-parse']}})
    log = Log()
    assert S.record_odds_from_cache(log, tmp_path, 'key', 'morning-refresh') == 0
    item = next(kw for args, kw in log.steps if args[0] == 'price-coverage')
    assert item['counts'] == {'cache_missing': 1, 'race_number_missing': 1, 'parse_error': 1}
    assert item['races'] == [] and item['rendered_formguide'] == 'not_inspected'
    assert not (tmp_path / 'odds_history.json').exists()


def test_empty_page_with_unknown_field_keeps_unresolved():
    c = C.Coverage()
    c.page(1, {}, None, None)
    assert c.rows[0]['mapped_runners'] == 0
    assert c.rows[0]['field_count'] is None
    assert c.rows[0]['missing_from_page'] is None
    assert c.rows[0]['priced_count'] is None
