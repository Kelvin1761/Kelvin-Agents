"""Tests exercise only temporary roots; no production data is read or written."""
from datetime import datetime, timedelta, timezone
import fcntl
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from nba_engine.slips import ledger


DAY = '2026-12-01'


def decision():
    return {'day': DAY, 'slip_id': ledger.slip_id(DAY, 'v1', 'SB', 'A_B'),
            'legs': [{'player': 'A', 'quote': 1.5}], 'stake': 1}


def test_idempotence_and_conflicting_decision(tmp_path):
    item = decision()
    assert ledger.append_decision(tmp_path, item) == 'appended'
    assert ledger.append_decision(tmp_path, {**item, 'recorded_at': 'ignored'}) == 'duplicate'
    assert ledger.append_decision(tmp_path, {**item, 'stake': 2}) == 'conflict'
    assert ledger.project(tmp_path, DAY)[0]['decision']['stake'] == 1
    conflict = json.loads((tmp_path / 'conflicts' / (DAY + '.jsonl')).read_text())
    assert conflict['incoming']['stake'] == 2


def test_settlement_events_and_as_of(tmp_path):
    item = decision()
    ledger.append_decision(tmp_path, item)
    past = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
    pending = {'day': DAY, 'slip_id': item['slip_id'], 'state': 'pending'}
    void = {**pending, 'state': 'void', 'reason': 'withdrawn'}
    assert ledger.append_settlement(tmp_path, pending) == 'appended'
    assert ledger.append_settlement(tmp_path, pending) == 'duplicate'
    assert ledger.append_settlement(tmp_path, void) == 'appended'
    assert ledger.project(tmp_path, DAY)[0]['settlement']['state'] == 'void'
    assert ledger.project(tmp_path, DAY, past) == []


def test_hash_preserves_capture_time_and_leg_order():
    item = decision()
    assert ledger.evidence_hash(item) == ledger.evidence_hash({**item, 'recorded_at': 'later'})
    assert ledger.evidence_hash(item) != ledger.evidence_hash({**item, 'quote_at': 'late'})
    with pytest.raises(ValueError):
        ledger.evidence_hash({'odds': float('nan')})


def test_lock_timeout_and_atomic_report(tmp_path):
    lock_dir = tmp_path / 'locks'
    lock_dir.mkdir()
    with (lock_dir / (DAY + '.lock')).open('a') as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        with pytest.raises(TimeoutError):
            with ledger._lock(tmp_path, DAY, timeout=.01):
                pass
    ledger.write_report(tmp_path, DAY, {'status': 'incomplete'})
    assert json.loads((tmp_path / 'reports' / (DAY + '.json')).read_text()) == {'status': 'incomplete'}


def test_write_failure_does_not_replace_report(tmp_path, monkeypatch):
    ledger.write_report(tmp_path, DAY, {'status': 'old'})
    def fail(*args):
        raise OSError('injected')
    monkeypatch.setattr(ledger.os, 'replace', fail)
    with pytest.raises(OSError):
        ledger.write_report(tmp_path, DAY, {'status': 'new'})
    assert json.loads((tmp_path / 'reports' / (DAY + '.json')).read_text()) == {'status': 'old'}


def test_partial_tail_recovers_before_next_append(tmp_path):
    item = decision()
    ledger.append_decision(tmp_path, item)
    path = tmp_path / 'decisions' / (DAY + '.jsonl')
    with path.open('ab') as stream:
        stream.write(b'{"slip_id":')
    with pytest.warns(RuntimeWarning):
        assert len(ledger.project(tmp_path, DAY)) == 1
    with pytest.warns(RuntimeWarning):
        assert ledger.append_decision(tmp_path, {**item, 'slip_id': 'second'}) == 'appended'
    assert len(ledger.project(tmp_path, DAY)) == 2
