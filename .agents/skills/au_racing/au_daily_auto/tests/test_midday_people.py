"""Exercise the existing noon and evening paths with an offline Sportsbet session."""
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from zoneinfo import ZoneInfo
import os
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import au_daily_schedule as S
import sb_browser_fetch as B
import sb_http_fetch as H
from shared_wong_choi.au_adapter import AUAdapter
from shared_wong_choi.contracts import Domain, Operation, RunIdentity, RunRequest

DAY = date(2026, 12, 24)
TARGET = '2026-12-26'  # The next listed race day skips a holiday.
INDEX = f'{H.BASE}/{TARGET}/'
RACE = f'{H.BASE}/123456/1234567/'
PEOPLE = [f'{H.BASE}/Jockey/{n}/' for n in range(1, 6)]


@pytest.fixture
def noon(tmp_path, monkeypatch):
    cache = tmp_path / 'cache'
    cache.mkdir()
    monkeypatch.setattr(B, 'CACHE_DIR', cache)
    monkeypatch.setenv('WC_AU_PEOPLE_PER_MEETING', '2')
    monkeypatch.setenv('WC_AU_PEOPLE_FRESH_HOURS', '12')
    clock = [datetime(2026, 12, 24, 12, 34, tzinfo=ZoneInfo(S.TIMEZONE))]
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock[0].astimezone(tz)
    monkeypatch.setattr(S, 'datetime', Clock)
    monkeypatch.setattr(S.time, 'time', lambda: clock[0].timestamp())
    pages = {
        INDEX: 'form-guides-sportsbet/20261226_scone_123456.pdf href="/123456/1234567/"',
        RACE: '<title>Scone Race 1</title>' + ''.join(f'href="/Jockey/{i}/"' for i in range(1, 6)),
        **{url: 'person stats' for url in PEOPLE},
    }
    calls = []
    def get(url, timeout):
        calls.append(url)
        return SimpleNamespace(status_code=200 if url in pages else 404, text=pages.get(url, '') + ' ' * 6000)

    sequence = []
    def browser(log):
        if log.browser_session is None:
            session = H.HttpFetcher(session=SimpleNamespace(get=get))
            session._pace = lambda: sequence.append('paced')
            session._write_odds_sidecar = Mock(side_effect=AssertionError('no noon quote'))
            log.browser_session = session
        return log.browser_session
    monkeypatch.setattr(S, 'browser', browser)
    monkeypatch.setattr(S, 'api_next_events', lambda _: [])
    monkeypatch.setattr(S, 'events_by_day', lambda _: {TARGET: {'Scone': {}}})
    monkeypatch.setattr(S, 'api_day_meetings', lambda *_a, **_k: ['Scone'])
    for name in ('step_au_tabicl_paper_health', 'step_race_start_times', 'step_refresh_active',
                 'step_exotic_shadow', 'step_prediction_evidence', '_check_refresh_cutoffs',
                 '_settle_ranking_moves', 'step_mirror_reports', 'push_run_summary', 'push_betting'):
        monkeypatch.setattr(S, name, Mock(return_value=[] if name == 'step_refresh_active' else True))
    monkeypatch.setattr(S, 'step_dashboard', lambda *_a, **_k: sequence.append('dashboard') or True)
    monkeypatch.setattr(S, '_card_delivery', lambda *_a, **_k: (False, True))
    args = SimpleNamespace(midday_people=True, skip_review=True, skip_refresh=False, skip_analysis=True,
                           skip_deploy=False, max_meetings=0, rounds=1, round_gap=0)
    def run():
        log = S.RunLog('morning', DAY, tmp_path / 'run.json', notify=False)
        log.browser_session = None
        return S.run_morning(log, args, DAY), log
    return SimpleNamespace(run=run, calls=calls, pages=pages, args=args, sequence=sequence, clock=clock, cache=cache)


def test_noon_transfers_actual_evening_work_without_replacing_cards(noon, tmp_path):
    noon.pages[RACE] += ' href="/Jockey/1/"'
    for url in PEOPLE[2:]:
        B.cache_path(url).write_text('old person')
        os.utime(B.cache_path(url), (1, 1))
    for url in (INDEX, RACE):
        B.cache_path(url).write_text('prior official page')
    sidecar = H.odds_sidecar_path(RACE)
    sidecar.write_text('prior official quote')
    code, log = noon.run()
    assert code == S.EXIT_OK
    assert noon.calls == [INDEX, RACE, *PEOPLE[:2]]
    assert noon.sequence == ['dashboard', *['paced'] * len(noon.calls)]
    assert all(B.cache_path(url).read_text() == 'prior official page' for url in (INDEX, RACE))
    assert sidecar.read_text() == 'prior official quote'
    assert not log.data['meetings_processed']

    for url in PEOPLE[:2]:
        os.utime(B.cache_path(url), (noon.clock[0].timestamp(),) * 2)
    noon.calls.clear()
    assert noon.run()[0] == S.EXIT_OK
    assert noon.calls == [INDEX, RACE]  # no new personal-page quota on retry
    noon.clock[0] = noon.clock[0].replace(hour=19)
    B.cache_path(RACE).write_text(noon.pages[RACE] + ' href="/Trainer/99/"')
    new_person = f'{H.BASE}/Trainer/99/'
    noon.pages[new_person] = 'new nomination'
    evening = S.RunLog('evening-analyse', DAY, tmp_path / 'evening.json', notify=False)
    evening.browser_session = None
    noon.calls.clear()
    S.warm_people_pages(evening, ['1234567'], '123456', 'Scone', force=True)
    assert noon.calls == [new_person]
    assert evening.data['steps'][-1]['reused'] == 2


@pytest.mark.parametrize('mode,slot,inferred,expected', [
    ('morning', '12:00', True, True), ('morning', '12:00', False, False),
    ('morning', '10:00', True, False), ('morning', 'manual-12:00', True, False),
    ('evening-analyse', '19:00', True, False)])
def test_only_live_noon_slot_opts_in(tmp_path, mode, slot, inferred, expected):
    req = RunRequest(RunIdentity(Domain.AU, mode, DAY, slot), Operation.PREDICT,
                     metadata={'date_inferred': inferred})
    cmd = AUAdapter(S.PROJECT_ROOT, tmp_path).command(req)
    assert ('--midday-people' in cmd) is expected


@pytest.mark.parametrize('index,expected_calls', [
    ('', [INDEX]),
    ('form-guides-sportsbet/20261225_scone_123456.pdf href="/123456/1234567/"', [INDEX]),
    ('form-guides-sportsbet/20261226_foreign_123456.pdf href="/123456/1234567/"', [INDEX])])
def test_absent_wrong_date_or_unmatched_index_never_fetches_people(noon, index, expected_calls, monkeypatch):
    monkeypatch.setattr(S, 'alert_now', Mock(side_effect=AssertionError('optional discovery sent alert')))
    noon.pages[INDEX] = index
    assert noon.run()[0] == S.EXIT_OK
    assert noon.calls == expected_calls
    assert not list(noon.cache.iterdir())


@pytest.mark.parametrize('hour,minute,day', [(11, 59, 24), (13, 45, 24), (12, 10, 25)])
def test_outside_window_or_date_does_no_discovery(noon, hour, minute, day, monkeypatch):
    noon.clock[0] = noon.clock[0].replace(hour=hour, minute=minute, day=day)
    discovery = Mock(side_effect=AssertionError('outside window'))
    monkeypatch.setattr(S, 'api_next_events', discovery)
    assert noon.run()[0] == S.EXIT_OK
    discovery.assert_not_called()
    assert not noon.calls


@pytest.mark.parametrize('race_html', [
    '<title>Different Track Race 1</title> href="/Jockey/1/"',
    '<title>Scone Race 1</title>no nominations yet',
    'unknown race href="/Jockey/1/"'])
def test_unidentified_or_empty_card_cannot_claim_a_warmup(noon, race_html):
    noon.pages[RACE] = race_html
    code, log = noon.run()
    assert code == S.EXIT_OK
    assert noon.calls == [INDEX, RACE]
    step = next(s for s in reversed(log.data['steps']) if s['step'] == 'midday-people')
    assert step['status'] == 'partial' and step['fetched'] == 0


def test_future_lookup_cannot_relabel_todays_health_manifest(noon):
    _, log = noon.run()
    assert not any(s['step'] == 'discover' and s.get('race_day') == TARGET for s in log.data['steps'])


def test_source_refusal_stops_and_retry_only_fetches_the_gap(noon):
    del noon.pages[PEOPLE[1]]
    code, log = noon.run()
    assert code == S.EXIT_OK and log.site_refusing
    assert noon.calls == [INDEX, RACE, *PEOPLE[:2]]
    step = next(s for s in reversed(log.data['steps']) if s['step'] == 'midday-people')
    assert step['status'] == 'partial' and step['fetched'] == 1
    os.utime(B.cache_path(PEOPLE[0]), (noon.clock[0].timestamp(),) * 2)
    noon.pages[PEOPLE[1]] = 'restored stats'
    noon.calls.clear()
    assert noon.run()[0] == S.EXIT_OK
    assert noon.calls == [INDEX, RACE, PEOPLE[1]]


def test_soft_deadline_stops_inside_a_large_meeting(noon, monkeypatch):
    mono = [0]
    monkeypatch.setattr(S.time, 'monotonic', lambda: mono[0])
    noon.clock[0] = noon.clock[0].replace(hour=13, minute=44, second=0)
    original = S.fetch_page
    def fetch(log, url, **kw):
        result = original(log, url, **kw)
        if url == PEOPLE[0]:
            mono[0] = 60
        return result
    monkeypatch.setattr(S, 'fetch_page', fetch)
    code, log = noon.run()
    assert code == S.EXIT_OK and noon.calls == [INDEX, RACE, PEOPLE[0]]
    step = next(s for s in reversed(log.data['steps']) if s['step'] == 'midday-people')
    assert step['status'] == 'deferred' and step['fetched'] == 1
    assert B.people_lookup_dir.get() is None


@pytest.mark.parametrize('age_seconds,refetch', [(12*3600 - 1, False), (12*3600, True), (-1, True)])
def test_exact_freshness_boundary_and_future_timestamp(noon, tmp_path, age_seconds, refetch):
    noon.clock[0] = noon.clock[0].replace(hour=19)
    at = noon.clock[0].timestamp() - age_seconds
    B.cache_path(RACE).write_text('href="/Jockey/1/"')
    B.cache_path(PEOPLE[0]).write_text('cached stats')
    os.utime(B.cache_path(PEOPLE[0]), (at, at))
    log = S.RunLog('evening-analyse', DAY, tmp_path / 'evening.json', notify=False)
    log.browser_session = None
    S.warm_people_pages(log, ['1234567'], '123456', 'Scone', force=True)
    assert noon.calls == ([PEOPLE[0]] if refetch else [])


@pytest.mark.parametrize('result', ['failed', 'partial', 'rebuild'])
def test_no_extra_work_on_primary_failure_or_manual_rebuild(noon, monkeypatch, result):
    if result == 'failed':
        monkeypatch.setattr(S, '_card_delivery', lambda *_a, **_k: (False, False))
    if result == 'partial':
        monkeypatch.setattr(S, 'step_prediction_evidence', lambda *_a, **_k: False)
    if result == 'rebuild':
        noon.args.skip_refresh = True
        monkeypatch.setattr(S, 'dashboard_au_meetings', lambda _: [])
    code, _ = noon.run()
    assert code == {'failed': S.EXIT_FAILED, 'partial': S.EXIT_TEMPORARY, 'rebuild': S.EXIT_OK}[result]
    assert not noon.calls


@pytest.mark.parametrize('backend', ['http', 'browser'])
def test_interrupted_person_write_preserves_prior_page(noon, tmp_path, monkeypatch, backend):
    url = PEOPLE[0]
    target = B.cache_path(url)
    target.write_text('previous complete stats')
    old = target.stat().st_mtime_ns
    if backend == 'http':
        session = H.HttpFetcher(session=Mock(get=Mock(return_value=SimpleNamespace(
            status_code=200, text='s' * 6000))))
    else:
        session = B.BrowserFetcher()
        fake_page = Mock()
        fake_page.goto.return_value.status = 200
        fake_page.content.return_value = 's' * 6000
        monkeypatch.setattr(session, '_ensure_page', lambda: fake_page)
    original = Path.write_text
    def interrupted(path, value, **kwargs):
        original(path, value[:30], **kwargs)
        raise OSError('simulated interrupted write')
    monkeypatch.setattr(Path, 'write_text', interrupted)
    with pytest.raises(OSError, match='simulated interrupted write'):
        session.get(url, force=True)
    assert target.read_text() == 'previous complete stats'
    assert target.stat().st_mtime_ns == old
    assert list(noon.cache.iterdir()) == [target]


def test_shared_people_count_toward_noon_quota_at_second_venue(noon, monkeypatch):
    noon.pages[INDEX] += ' form-guides-sportsbet/20261226_wagga_234567.pdf href="/234567/2345678/"'
    wagga = f'{H.BASE}/234567/2345678/'
    noon.pages[wagga] = noon.pages[RACE].replace('Scone', 'Wagga')
    monkeypatch.setattr(S, 'api_day_meetings', lambda *_a, **_k: ['Scone', 'Wagga'])
    assert noon.run()[0] == S.EXIT_OK
    assert noon.calls == [INDEX, RACE, *PEOPLE[:2], wagga]


def test_partial_roster_prewarms_confirmed_meeting_and_reports_gap(noon, monkeypatch):
    monkeypatch.setattr(S, 'api_day_meetings', lambda *_a, **_k: ['Scone', 'Wagga'])
    alert = Mock()
    monkeypatch.setattr(S, 'alert_now', alert)
    code, log = noon.run()
    assert code == S.EXIT_OK and noon.calls == [INDEX, RACE, *PEOPLE[:2]]
    assert not log.data['meetings_processed']
    alert.assert_not_called()
    step = next(s for s in reversed(log.data['steps']) if s['step'] == 'midday-people')
    assert step['status'] == 'partial' and step['fetched'] == 2


def test_after_success_extra_work_cannot_fail_a_finished_run(tmp_path, monkeypatch):
    import datetime as dt
    import au_daily_schedule as S
    monkeypatch.setattr(S, "close_browser", lambda runlog: None)
    log = S.RunLog("morning", dt.date(2026, 12, 30), tmp_path / "run.json", notify=False)
    assert S.finish_run(log, True, False, on_success=lambda: 1 / 0) == S.EXIT_OK
    assert log.data["status"] == "ok"
    assert any("ZeroDivisionError" in str(w) for w in log.data["warnings"])
