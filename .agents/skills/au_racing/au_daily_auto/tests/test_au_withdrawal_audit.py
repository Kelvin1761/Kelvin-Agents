"""Official withdrawal checks are independently observable and never trigger recovery."""
from datetime import datetime, timedelta
from pathlib import Path
import sys
import json
from urllib.parse import quote

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import au_healthcheck as health
import au_withdrawal_audit as audit

NOW = datetime(2026, 12, 20, 9, 15, tzinfo=audit.SYDNEY)
DAY = NOW.date().isoformat()
KEY = '2026Dec20,SA,Mount Gambier'


def source(key=KEY):
    return (f'<a href="/FreeFields/RaceProgram.aspx?Key={quote(key)}">Programme</a>'
            '<h3>Scratchings</h3><table><tr><td>Race 5:</td><td>5 ALPHA TEST (19/12 1300)</td></tr>'
            '<tr><td></td><td>7 GONE (19/12 1300)</td></tr></table>'
            '<h3>Late Scratchings</h3><table><tr><td>There are no late scratchings</td></tr></table>')


@pytest.fixture
def state(tmp_path):
    path = tmp_path / f'{DAY} Mt Gambier Race 1-8'
    path.mkdir()
    marker = path / '.ra_meeting.json'
    marker.write_text(json.dumps({'venue': 'Mount Gambier', 'key': KEY}))
    row = dict(race_number=5, start_time=int(NOW.timestamp())+3000, horses=[
        dict(horse_number=5, horse_name='Alpha Test'), dict(horse_number=8, horse_name='Beta')])
    meeting = dict(date=DAY, region='au', venue='Mt Gambier')
    grid = dict(meeting=meeting, races_by_analyst={'Kelvin': [row]})
    payload = {'races': {DAY+'|Mt Gambier': grid}}
    calls = []

    def get(k):
        calls.append(k)
        return source(k)

    collect = audit.assess

    def inspect(**overrides):
        opts = dict(day=DAY, root=tmp_path, fetch=get, payload=payload, now=NOW)
        return collect(**{**opts, **overrides})
    return inspect, calls, row, marker, payload


def test_alert_only_for_still_listed_then_clear(state):
    scan, calls, row, _, _ = state
    report = scan()
    assert calls == [KEY]
    assert report == {'checked_meetings': 1, 'uncertain_meetings': 0, 'stale_runners': 1,
                      'affected_races': 1, 'races': ['Mt Gambier R5']}
    assert '1 匹' in audit.message(report)
    row['horses'].pop(0)
    assert audit.message(scan()) == ''
    assert calls == [KEY, KEY]


def test_no_night_past_or_started_fetch(state):
    scan, calls, row, _, _ = state
    assert scan(now=NOW.replace(hour=2)) is None
    assert scan(now=NOW+timedelta(days=1)) is None
    assert scan(now=NOW+timedelta(seconds=3000))['checked_meetings'] == 0
    assert not calls


@pytest.mark.parametrize('kind', ['duplicate', 'wrong_name', 'wrong_day', 'missing_file',
                                    'wrong_venue', 'wrong_link', 'broken', 'timeout'])
def test_no_silent_clearance_or_false_scratch_on_uncertainty(state, kind):
    scan, calls, row, marker, _ = state
    opts = {}
    if kind == 'duplicate':
        row['horses'].append(row['horses'][0])
    if kind == 'wrong_name':
        row['horses'][0]['horse_name'] = 'Other'
    if kind == 'wrong_day':
        marker.write_text(marker.read_text().replace('Dec20', 'Dec18'))
    if kind == 'missing_file':
        marker.unlink()
    if kind == 'wrong_venue':
        marker.write_text(marker.read_text().replace('Mount Gambier', 'Bunbury'))
    if kind == 'wrong_link':
        opts['fetch'] = lambda k: source(k+'other')
    if kind == 'broken':
        opts['fetch'] = lambda k: '<body>empty'
    if kind == 'timeout':
        def timeout(k):
            raise TimeoutError('sensitive')
        opts['fetch'] = timeout
    report = scan(**opts)
    assert report['uncertain_meetings'] == 1 and report['stale_runners'] == 0
    assert '未能' in audit.message(report) and 'sensitive' not in str(report)
    if kind in ('wrong_day', 'wrong_venue', 'missing_file'):
        assert not calls


def test_skip_check_on_existing_problem_and_convey_notice(monkeypatch, state):
    scan, _, _, _, payload = state
    monkeypatch.setattr(health, 'run_in_progress', lambda: False)
    monkeypatch.setattr(health, 'local_scored', lambda day: {})
    monkeypatch.setattr(health, 'corpus_column_advisories', lambda: [])
    monkeypatch.setattr(health, '_board_inputs', lambda d: ({'Mt Gambier'}, {'Mt Gambier'}, payload, []))
    monkeypatch.setattr(health, 'quality_issues', lambda *a, **k: ([], []))
    calls = []
    def read(day, board):
        assert day == DAY and board is payload
        calls.append(day)
        return scan()
    monkeypatch.setattr(audit, 'assess', read)
    assert health.check(DAY)['state'] == 'ok'
    assert not calls
    res = health.check(DAY, review_withdrawals=True)
    assert calls == [DAY]
    assert res['state'] == 'ok-with-advisories' and '1 匹' in res['withdrawal_notice']
    assert not res.get('publishable')
    monkeypatch.setattr(health, 'quality_issues', lambda *a, **k: (['older issue'], []))
    assert health.check(DAY, review_withdrawals=True)['state'] == 'degraded'
    assert calls == [DAY]


def test_main_does_not_announce_clean_quality_for_withdrawals(monkeypatch):
    import au_notify
    sent = []
    monkeypatch.setattr(sys, 'argv', ['healthcheck', DAY])
    monkeypatch.setattr(health, 'check', lambda day, review_withdrawals: {
        "state": "ok-with-advisories", "withdrawal_notice": "仍有退出馬", "advisories": ["另有提示"]})
    monkeypatch.setattr(health, 'weekly_field_health_digest', lambda: None)
    monkeypatch.setattr(health, 'autofix_last_failure', lambda *a, **k: None)
    monkeypatch.setattr(au_notify, 'push', lambda message: sent.append(message))
    assert health.main() == 0
    assert len(sent) == 1 and '仍有退出馬' in sent[0] and '另有提示' in sent[0]
    assert '品質過關' not in sent[0]


def test_empty_future_card_is_not_clear(state):
    scan, calls, _, _, payload = state
    next(iter(payload['races'].values()))['races_by_analyst']['Kelvin'] = []
    report = scan()
    assert report['uncertain_meetings'] == 1 and report['checked_meetings'] == 0
    assert not calls


def test_live_timeout_is_per_request_and_budget_is_shared(monkeypatch, state):
    scan, _, _, _, _ = state
    clock = [1000]
    calls = []

    def elapsed(seconds):
        clock[0] += seconds

    def blocked(args, *, input, timeout, **kwargs):
        assert input.decode() == KEY and args[-1] == '--one'
        calls.append(timeout)
        elapsed(timeout)
        raise audit.subprocess.TimeoutExpired(args, timeout)

    monkeypatch.setattr(audit.time, 'monotonic', lambda: clock[0])
    monkeypatch.setattr(audit.time, 'sleep', elapsed)
    monkeypatch.setattr(audit.subprocess, 'run', blocked)
    fetch = audit._read_live()
    for _ in range(10):
        report = scan(fetch=fetch)
        assert report['uncertain_meetings'] == 1 and report['checked_meetings'] == 0
    assert 1 < len(calls) < 10 and max(calls) <= 13
    assert clock[0] <= 1120

@pytest.mark.parametrize('variant', ['same', 'replaced', 'crossed_start', 'new_day', 'lost_board', 'delay'])
def test_recheck_during_refresh_cannot_alert_for_a_superseded_card(state, variant):
    import copy
    _, calls, row, marker, payload = state
    latest = copy.deepcopy(payload)
    start = NOW
    stamps = [NOW, NOW + timedelta(seconds=1)]
    if variant == 'replaced':
        latest['races'][DAY+'|Mt Gambier']['races_by_analyst']['Kelvin'][0]['horses'].pop(0)
    elif variant == 'crossed_start':
        stamps = [NOW + timedelta(seconds=2999), NOW + timedelta(seconds=3000)]
    elif variant == 'new_day':
        stamps = [NOW.replace(hour=23,minute=59), NOW.replace(hour=23,minute=59) + timedelta(minutes=1)]
        row['start_time'] = int(stamps[0].timestamp())+30
    elif variant == 'lost_board':
        latest = None
    elif variant == 'delay':
        stamps[1] = start+timedelta(seconds=301)
    boards = [payload, latest]
    def get(key):
        calls.append(key)
        return source(key)
    def check():
        return audit.during_refresh(DAY, lambda: boards.pop(0), root=marker.parent.parent,
                                    fetch=get, clock=lambda: stamps.pop(0))
    if variant in ('lost_board','delay'):
        with pytest.raises(ValueError):
            check()
    else:
        got = check()
        if variant == 'same':
            assert got['stale_runners'] == 1 and 'Mt Gambier R5' in audit.message(got)
        else:
            assert not audit.message(got)
    assert calls == [KEY] and not boards


def test_readonly_during_refresh_preconditions_and_fallback(monkeypatch):
    monkeypatch.setattr(health, 'run_in_progress', lambda: True)
    monkeypatch.setattr(health, 'local_scored', lambda day: pytest.fail('must not consume a partial rebuild'))
    def unexpected():
        pytest.fail('network was not requested')
    for dt in (NOW-timedelta(hours=1), NOW+timedelta(days=1)):
        assert audit.during_refresh(DAY, unexpected, clock=lambda: dt) is None
    monkeypatch.setattr(health, 'read_live_dashboard', unexpected)
    assert health.check(DAY)['state']=='in-progress'
    def unavailable(*args):
        raise RuntimeError('private failure details')
    monkeypatch.setattr(audit,'during_refresh',unavailable)
    got=health.check(DAY,review_withdrawals=True)
    assert got['state']=='in-progress' and '未能' in got['withdrawal_notice']
    assert 'private' not in str(got) and not got.get('publishable')


@pytest.mark.parametrize('notice', ['', 'Mt Gambier R5'])
def test_active_maintenance_never_relaunches_or_posts_clean_summary(monkeypatch, notice):
    import au_notify
    sent = []
    monkeypatch.setattr(sys, 'argv', ['healthcheck', DAY])
    monkeypatch.setattr(health,'weekly_field_health_digest',lambda:None)
    monkeypatch.setattr(health,'check',lambda day,review_withdrawals:
                        {'state':'in-progress', 'withdrawal_notice':notice})
    def unexpected(*a):
        pytest.fail('no repair, retry or publish during an active writer')
    for f in ('heal','autofix_last_failure','start_analysis_recovery'):
        monkeypatch.setattr(health,f,unexpected)
    monkeypatch.setattr(au_notify,'push',lambda text,**kwargs:sent.append((text,kwargs)))
    assert health.main()==0
    assert len(sent)==int(bool(notice))
    if notice:
        text, opts = sent[0]
        assert notice in text and opts.get('audience','primary')=='primary' and '品質過關' not in text


def test_refresh_ignores_new_meeting_and_new_race_when_old_conflict_clears(state):
    import copy
    _, calls, _, marker, first = state
    latest = copy.deepcopy(first)
    entry = latest['races'][DAY+'|Mt Gambier']
    entry['races_by_analyst']['Kelvin'][0]['horses'].pop(0)
    entry['races_by_analyst']['Kelvin'].append(dict(race_number=8,
        start_time=int(NOW.timestamp())+4000, horses=[dict(horse_number=5, horse_name='Alpha Test')]))
    latest['races'][DAY+'|New Venue'] = dict(meeting=dict(date=DAY, region='au', venue='New Venue'),
        races_by_analyst={'Kelvin': [dict(race_number=5, start_time=int(NOW.timestamp())+4000,
                                          horses=[dict(horse_number=5, horse_name='Alpha Test')])]})
    boards = iter([first, latest])
    times = iter([NOW, NOW + timedelta(seconds=1)])
    report = audit.during_refresh(DAY, lambda: next(boards), root=marker.parent.parent,
                                  fetch=lambda k: calls.append(k) or source(k), clock=lambda: next(times))
    assert report['stale_runners'] == 0 and report['uncertain_meetings'] == 0
    assert calls == [KEY]


def test_initial_error_is_cached_and_rechecked_without_second_request(state):
    import copy
    _, calls, _, marker, first = state
    boards = iter([first, copy.deepcopy(first)])
    times = iter([NOW, NOW + timedelta(seconds=1)])
    def fail(key):
        calls.append(key)
        raise TimeoutError('private')
    report = audit.during_refresh(DAY, lambda: next(boards), root=marker.parent.parent,
                                  fetch=fail, clock=lambda: next(times))
    assert calls == [KEY] and report['uncertain_meetings'] == 1
    assert '未能' in audit.message(report) and 'private' not in str(report)


def test_uncertain_old_name_is_rechecked_after_rescore(state):
    import copy
    _, calls, _, marker, first = state
    entry = first['races'][DAY+'|Mt Gambier']
    entry['races_by_analyst']['Kelvin'][0]['horses'][0]['horse_name'] = 'Other'
    latest = copy.deepcopy(first)
    latest['races'][DAY+'|Mt Gambier']['races_by_analyst']['Kelvin'][0]['horses'][0]['horse_name'] = 'Alpha Test'
    boards = iter([first, latest])
    times = iter([NOW, NOW + timedelta(seconds=1)])
    report = audit.during_refresh(DAY, lambda: next(boards), root=marker.parent.parent,
                                  fetch=lambda k: calls.append(k) or source(k), clock=lambda: next(times))
    assert calls == [KEY] and report['stale_runners'] == 1
    assert 'Mt Gambier R5' in audit.message(report)


def test_initial_uncertainty_not_silently_cleared_when_old_board_disappears(state):
    _, calls, _, marker, first = state
    boards = iter([first, {'races': {}}])
    times = iter([NOW, NOW + timedelta(seconds=1)])
    def fail(key):
        calls.append(key)
        raise TimeoutError('private')
    report = audit.during_refresh(DAY, lambda: next(boards), root=marker.parent.parent,
                                  fetch=fail, clock=lambda: next(times))
    assert report['uncertain_meetings'] == 1 and calls == [KEY]


@pytest.mark.parametrize('loss', ['whole_meeting', 'race_only', 'empty_meeting'])
def test_one_readable_card_cannot_clear_a_disappearing_unknown(state, loss):
    import copy
    _, calls, _, marker, first = state
    key = DAY+'|Mt Gambier'
    entries = first['races'][key]['races_by_analyst']['Kelvin']
    entries[0]['horses'][0]['horse_name'] = 'Name mismatch'
    other = copy.deepcopy(entries[0])
    other.update(race_number=6)
    entries.append(other)
    # This other, already completed card remains present and is not evidence
    # that the first card with an identity conflict was successfully fixed.
    done = dict(other, start_time=int(NOW.timestamp())-5)
    first['races'][DAY+'|Other'] = dict(meeting=dict(date=DAY, region='au', venue='Other'),
                                         races_by_analyst={'Kelvin':[done]})
    latest = copy.deepcopy(first)
    if loss == 'whole_meeting':
        latest['races'].pop(key)
    else:
        latest['races'][key]['races_by_analyst']['Kelvin'] = [other] if loss == 'race_only' else []
    boards = iter([first, latest])
    times = iter([NOW, NOW + timedelta(seconds=1)])
    report = audit.during_refresh(DAY, lambda: next(boards), root=marker.parent.parent,
                                  fetch=lambda k: calls.append(k) or source(k), clock=lambda: next(times))
    assert report['uncertain_meetings'] == 1 and report['stale_runners'] == 0
    assert calls == [KEY]


def test_slow_fetch_crosses_start_does_not_alert(state):
    scan, _, row, _, _ = state
    row['start_time'] = int(NOW.timestamp()) + 1
    report = scan(fetch=lambda _: source(), clock=lambda: NOW + timedelta(seconds=2))
    assert report['stale_runners'] == 0 and report['affected_races'] == 0


def test_clock_backwards_or_wrong_day_is_not_silent_clear(state):
    scan, _, _, _, _ = state
    for instant in (NOW - timedelta(seconds=1), NOW + timedelta(days=1)):
        with pytest.raises(ValueError, match='observation clock invalid'):
            scan(clock=lambda: instant)


def test_parse_or_other_venue_delay_crosses_start_before_return(state):
    scan, _, row, _, _ = state
    row['start_time'] = int(NOW.timestamp()) + 2
    ticks = iter([NOW, NOW + timedelta(seconds=3)])
    report = scan(clock=lambda: next(ticks))
    assert report['stale_runners'] == 0 and report['affected_races'] == 0


def test_explicit_abandoned_row_without_start_does_not_obscure_future(state):
    scan, _, _, _, payload = state
    rows = next(iter(payload['races'].values()))['races_by_analyst']['Kelvin']
    rows.append({'race_number': 6, 'abandoned': True, 'horses': []})
    report = scan()
    assert report['uncertain_meetings'] == 0 and report['stale_runners'] == 1


@pytest.mark.parametrize('seconds', [(3, 2), (3, 4, 2), (-1,), (86400,)])
def test_clock_failure_aborts_even_if_it_would_recover_by_the_end(state, seconds):
    scan, calls, _, path, payload = state
    folder = path.parent.parent / f'{DAY} Horsham Race 1-8'
    folder.mkdir()
    key = '2026Dec20,VIC,Horsham'
    (folder / '.ra_meeting.json').write_text(json.dumps({'venue':'Horsham', 'key':key}))
    payload['races'][DAY+'|Horsham'] = {
        'meeting':dict(date=DAY, region='au', venue='Horsham'),
        'races_by_analyst':next(iter(payload['races'].values()))['races_by_analyst']}
    samples = iter(NOW + timedelta(seconds=s) for s in seconds)
    with pytest.raises(ValueError, match='observation clock invalid'):
        scan(clock=lambda: next(samples, NOW + timedelta(seconds=5)))
    assert calls == [KEY, key][:len(seconds)]
