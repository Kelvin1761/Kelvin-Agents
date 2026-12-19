import hashlib
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import learning_decisions as decisions


def sample(root):
    learning = root / 'learning'
    learning.mkdir()
    row = {'id': 'H-au-1', 'domain': 'au', 'title': 'test', 'born': '2026-01-01',
           'cohort': ['x'], 'direction': 'model_under', 'judged_at': '2026-02-01',
           'state': 'supported', 'progress': {'n': 500, 'need_n': 300, 'days': 40, 'need_days': 30},
           'result': {'ci_pp': [4, 8], 'effect_pp': 3}}
    sealed = {k: row[k] for k in ('id', 'domain', 'born', 'cohort', 'direction', 'judged_at', 'progress', 'result')}
    sealed.update(version=1, rows=[{'p': 0.2}])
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


def test_judge_creates_bound_snapshot(tmp_path, monkeypatch):
    import hypothesis_judge as judge
    row = sample(tmp_path)
    row['state'] = 'watching'
    for key in ('result', 'progress', 'judged_at', 'evidence_snapshot'):
        row.pop(key)
    ledger = tmp_path / 'learning/hypotheses.jsonl'
    ledger.write_text(json.dumps(row) + '\n')
    monkeypatch.setattr(judge, 'judge', lambda h, rows: {'state': 'supported',
                        'progress': {'n': 500, 'need_n': 300, 'days': 40, 'need_days': 30},
                        'result': {'ci_pp': [4, 8], 'effect_pp': 3}})
    judge.run('2026-02-01', ledger=ledger, rows_fn=lambda *args: [{'p': 0.2}])
    assert len(decisions.dashboard_summary(tmp_path)['pending']) == 1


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


def test_telegram_buttons_use_primary_only(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / 'shared_racing/scripts'))
    import racing_telegram as tg
    monkeypatch.setenv("WC_TELEGRAM_DISABLE", "0")
    monkeypatch.setattr(tg, "telegram_credentials", lambda: ("fake", "test"))
    monkeypatch.setattr(tg, "telegram_targets", lambda audience: ["test"])
    sent = []
    monkeypatch.setattr(tg, "_post_with_retry", lambda req, t: sent.append(json.loads(req.data)) or {"ok": True})
    with pytest.raises(ValueError):
        tg.send_message("test", audience="content", study_digest="1" * 64)
    assert not sent
    assert tg.send_message("test", audience="primary", study_digest="1" * 64)["ok"]
    buttons = sent[0]["reply_markup"]["inline_keyboard"][0]
    assert [b["callback_data"] for b in buttons] == ["study:yes:" + "1" * 40, "study:no:" + "1" * 40]
    tg.send_message("plain", audience="primary")
    assert "reply_markup" not in sent[1]
