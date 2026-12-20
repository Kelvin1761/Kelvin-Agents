import hashlib
from datetime import date, datetime, timedelta
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import learning_decisions as decisions


def fake_observations():
    return [{'date':(date(2026, 1, 2)+timedelta(days=i % 40)).isoformat(),
             'p':0.2} for i in range(500)]


def sample(root):
    learning = root / 'learning'
    learning.mkdir()
    row = {'id': 'H-au-1', 'domain': 'au', 'title': 'test', 'born': '2026-01-01',
           'cohort': ['x'], 'direction': 'model_under', 'judged_at': '2026-02-12',
           'state': 'supported', 'progress': {'n': 500, 'need_n': 300, 'days': 40, 'need_days': 30},
           'result': {'ci_pp': [4, 8], 'effect_pp': 3}}
    sealed = {k: row[k] for k in ('id', 'domain', 'born', 'cohort', 'direction', 'judged_at', 'progress', 'result')}
    sealed.update(version=1, rows=fake_observations())
    raw = json.dumps(sealed).encode()
    (learning / 'snapshot.json').write_bytes(raw)
    row['evidence_snapshot'] = {'path': 'learning/snapshot.json', 'sha256': hashlib.sha256(raw).hexdigest()}
    (learning / 'hypotheses.jsonl').write_text(json.dumps(row) + '\n')
    return row


def test_decisions_are_version_bound_and_idempotent(tmp_path):
    row = sample(tmp_path)
    pending = decisions.dashboard_summary(tmp_path)['pending']
    selector = pending[0]['selector']
    first = decisions.decide(tmp_path, selector, 'yes', actor='telegram:test')
    assert decisions.decide(tmp_path, selector, 'yes', actor='telegram:test') == first
    with pytest.raises(ValueError):
        decisions.decide(tmp_path, selector, 'no', actor='telegram:test')
    assert not decisions.dashboard_summary(tmp_path)['pending']
    row['title'] = 'new version'
    (tmp_path / 'learning/hypotheses.jsonl').write_text(json.dumps(row) + '\n')
    assert decisions.dashboard_summary(tmp_path)['pending'][0]['selector'] != selector


def test_missing_or_tampered_evidence_fails_closed(tmp_path):
    sample(tmp_path)
    (tmp_path / 'learning/snapshot.json').write_text('{}')
    assert not decisions.dashboard_summary(tmp_path)['pending']


def test_accepted_evidence_is_rechecked_before_research(tmp_path):
    sample(tmp_path)
    selector = decisions.dashboard_summary(tmp_path)['pending'][0]['selector']
    decisions.decide(tmp_path, selector, 'yes', actor='telegram:test')
    item = decisions.approved_research(tmp_path)[0]
    assert item['evidence_verified']
    assert item['status'] == 'blocked_full_dev_unverified'
    (tmp_path / 'learning/snapshot.json').write_text('{}')
    item = decisions.approved_research(tmp_path)[0]
    assert item['status'] == 'stale_or_invalid_evidence'
    assert not item['evidence_verified']


def test_button_digest_and_edited_proposal(tmp_path):
    row = sample(tmp_path)
    item = decisions.dashboard_summary(tmp_path)['pending'][0]
    assert '百分點' in decisions.proposal_text(item)
    action = 'study:yes:' + item['digest'][:40]
    assert len(action.encode()) <= 64
    with pytest.raises(ValueError):
        decisions.decide_button(tmp_path, action[:-1], actor='test')
    row['title'] = 'changed'
    (tmp_path / 'learning/hypotheses.jsonl').write_text(json.dumps(row) + '\n')
    with pytest.raises(ValueError):
        decisions.decide_button(tmp_path, action, actor='test')
    new = decisions.dashboard_summary(tmp_path)['pending'][0]
    decline = 'study:no:' + new['digest'][:40]
    first = decisions.decide_button(tmp_path, decline, actor='test')
    assert first == decisions.decide_button(tmp_path, decline, actor='test')
    with pytest.raises(ValueError):
        decisions.decide_button(tmp_path, decline.replace(':no:', ':yes:'), actor='test')


def _bind(root, row, sealed):
    raw = json.dumps(sealed).encode()
    (root / 'learning/snapshot.json').write_bytes(raw)
    row['evidence_snapshot']['sha256'] = hashlib.sha256(raw).hexdigest()
    (root / 'learning/hypotheses.jsonl').write_text(json.dumps(row) + '\n')


@pytest.mark.parametrize('field,value', [
    ('n', True), ('n', 0), ('n', 500.0), ('days', True), ('days', -1),
    ('need_n', 0), ('need_n', True), ('need_n', 199), ('need_n', 501),
    ('need_days', 0), ('need_days', 29), ('need_days', 41), ('days', 41),
    ('ci_pp', [3, 8]), ('ci_pp', [4, 3]), ('effect_pp', 0), ('effect_pp', True)])
def test_refuse_invalid_progress_even_with_new_matching_receipt(tmp_path, field, value):
    row = sample(tmp_path)
    sealed = json.loads((tmp_path / 'learning/snapshot.json').read_text())
    key = 'progress' if field in row['progress'] else 'result'
    row[key][field] = sealed[key][field] = value
    _bind(tmp_path, row, sealed)
    assert not decisions.dashboard_summary(tmp_path)['pending']


@pytest.mark.parametrize('corruption', [
    'null', 'version', 'shape', 'missing_rows', 'missing_day', 'future_row', 'birth_row', 'numeric_type'])
def test_malformed_receipts_cannot_go_to_research(tmp_path, corruption):
    row = sample(tmp_path)
    sealed = json.loads((tmp_path / 'learning/snapshot.json').read_text())
    if corruption == 'null':
        sealed = None
    elif corruption == 'version':
        sealed['version'] = True
    elif corruption == 'shape':
        sealed['rows'][0] = None
    elif corruption == 'missing_rows':
        sealed['rows'].pop()
    elif corruption == 'missing_day':
        for item in sealed['rows']:
            if item['date'] == '2026-01-02':
                item['date'] = '2026-01-03'
    elif corruption == 'future_row':
        sealed['rows'][0]['date'] = '2026-02-13'
    elif corruption == 'birth_row':
        sealed['rows'][0]['date'] = row['born']
    else:
        sealed['progress']['n'] = 500.0
    _bind(tmp_path, row, sealed)
    assert not decisions.dashboard_summary(tmp_path)['pending']


def test_regional_clock_at_sydney_midnight(tmp_path, monkeypatch):
    import hypothesis_judge as judge

    class Clock(datetime):
        @classmethod
        def now(cls, zone):
            return datetime.fromisoformat('2026-02-11T13:05:00+00:00').astimezone(zone)

    monkeypatch.setattr(decisions, 'datetime', Clock)
    monkeypatch.setattr(judge, 'hk_today', lambda: date(2026, 2, 11))
    row = sample(tmp_path)
    assert decisions.dashboard_summary(tmp_path)['pending']
    sealed = json.loads((tmp_path / 'learning/snapshot.json').read_text())
    row['domain'] = sealed['domain'] = 'hkjc'
    _bind(tmp_path, row, sealed)
    assert not decisions.dashboard_summary(tmp_path)['pending']
    monkeypatch.setattr(judge, 'hk_today', lambda: date(2026, 2, 12))
    assert decisions.dashboard_summary(tmp_path)['pending']


def test_mixed_corrupt_ledger_blocks_instead_of_counting_as_empty(tmp_path):
    sample(tmp_path)
    with (tmp_path / 'learning/hypotheses.jsonl').open('a') as ledger:
        ledger.write('null\n')
    with pytest.raises(ValueError, match='invalid research ledger'):
        decisions.dashboard_summary(tmp_path)
    with pytest.raises(ValueError, match='invalid research ledger'):
        decisions.approved_research(tmp_path)
