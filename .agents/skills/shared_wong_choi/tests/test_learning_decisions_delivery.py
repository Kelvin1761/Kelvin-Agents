"""Integration coverage for evidence creation and the Telegram hand-off."""
import json
from pathlib import Path

import pytest

from test_learning_decisions import decisions, fake_observations, sample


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
    judge.run('2026-02-12', ledger=ledger, rows_fn=lambda *args: fake_observations())
    assert len(decisions.dashboard_summary(tmp_path)['pending']) == 1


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
