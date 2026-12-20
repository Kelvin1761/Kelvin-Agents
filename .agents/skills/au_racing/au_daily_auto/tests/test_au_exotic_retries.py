"""Repeated pre-market scans should retain evidence without duplicate writes."""
from datetime import datetime, timedelta
import json
from pathlib import Path
import sys
from zoneinfo import ZoneInfo

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import au_exotic_shadow as shadow


NOW = datetime(2026, 12, 19, 10, 30, tzinfo=ZoneInfo('Australia/Sydney'))


@pytest.fixture
def trial(tmp_path, monkeypatch):
    meeting = tmp_path / '2026-12-19 Venue Race 1-8'
    meeting.mkdir()
    monkeypatch.setattr(shadow.exotic.early, 'odds_index', lambda *_: {})
    monkeypatch.setattr(shadow.exotic.model_probability, 'default_root', lambda *_: tmp_path)
    calls, writes, states = [], [], {}
    original = shadow.os.replace

    def record(src, dst):
        data = json.loads(Path(src).read_text())
        original(src, dst)
        writes.append(data)

    def race(_, no, when):
        calls.append(no)
        return dict(states.get(no, {'status': 'unavailable', 'reason': 'no_eligible_early_quote'}))

    monkeypatch.setattr(shadow.os, 'replace', record)
    monkeypatch.setattr(shadow.exotic, 'race_exotics', race)

    def run(when):
        calls.clear()
        writes.clear()
        outcome = {'sealed': 0, 'failed': False}
        doc = shadow.run_for_meeting(meeting, when, clock=lambda: when, outcome=outcome)
        assert json.loads((meeting / 'AU_Exotic_Shadow.json').read_text()) == doc
        return doc, outcome

    return states, calls, writes, run


def test_repeated_waiting_results_keep_one_heartbeat_and_all_retries(trial):
    states, calls, writes, run = trial
    states[8] = {'status': 'incomplete_prices'}
    a, _ = run(NOW)
    assert len(writes) == 8
    later = NOW + timedelta(seconds=60)
    b, outcome = run(later)
    assert calls == list(range(1, 9))
    assert outcome == {'sealed': 0, 'failed': True}
    assert len(writes) == 1 and a['races'] == b['races']
    assert b['generated_at'] == later.isoformat()


def test_opening_in_middle_is_persisted_before_final_heartbeat(trial):
    states, calls, writes, run = trial
    run(NOW)
    states[3] = {'status': 'ok', 'race_start': (NOW + timedelta(hours=1)).isoformat(),
                 'quote_captured_at': NOW.isoformat(), 'odds_sha256': 'synthetic'}
    b, outcome = run(NOW + timedelta(minutes=1))
    assert outcome == {'sealed': 1, 'failed': True}
    assert len(writes) == 2 and writes[0]['races']['3']['sealed_at']
    states[3] = {'status': 'error'}
    c, outcome = run(NOW + timedelta(minutes=2))
    assert len(writes) == 1 and 3 not in calls and outcome['sealed'] == 0
    assert b['races']['3'] == c['races']['3']


@pytest.mark.parametrize('marker', ['no_early_odds', 'after_jump', 'already_sealed'])
def test_changed_reason_and_repeated_error_are_not_hidden(trial, marker):
    states, calls, writes, run = trial
    states[1] = {'status': 'error', 'detail': 'fixture'}
    run(NOW)
    states[5] = {'status': 'unavailable', 'reason': marker}
    _, outcome = run(NOW + timedelta(minutes=1))
    assert len(writes) == 3 and outcome['failed']
    assert writes[1]['races']['5']['reason'] == marker


def test_last_attempt_can_precede_already_sealed_tail(trial):
    states, calls, writes, run = trial
    states[8] = {'status': 'ok', 'race_start': (NOW + timedelta(hours=1)).isoformat(),
                 'quote_captured_at': NOW.isoformat(), 'odds_sha256': 'synthetic'}
    run(NOW)
    run(NOW + timedelta(minutes=1))
    assert len(writes) == 1 and calls == list(range(1, 8))


def test_type_changes_in_a_diagnostic_are_committed(trial):
    states, calls, writes, run = trial
    states[1] = {'status': 'incomplete_prices', 'missing': 1}
    run(NOW)
    states[1]['missing'] = True
    run(NOW + timedelta(minutes=1))
    assert len(writes) == 2 and writes[0]['races']['1']['missing'] is True
