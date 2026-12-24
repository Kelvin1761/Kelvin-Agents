import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import kelvin_decisions as k

ITEM = dict(kind='model', domain='au', title='改動', what='內容', gain='未知，誤差未知', risk='風險', recommend='wait', if_yes='先研究，可撤回')

def test_store_decisions_and_supersede(tmp_path):
    a = k.propose(tmp_path, ITEM)
    assert k.propose(tmp_path, ITEM) == a
    with pytest.raises(ValueError): k.propose(tmp_path, {**ITEM, 'extra': 'x'})
    with pytest.raises(ValueError): k.decide(tmp_path, 1, '0'*12, 'yes', 'x')
    b = k.propose(tmp_path, {**ITEM, 'title':'新'}, supersedes=1)
    with pytest.raises(ValueError): k.decide(tmp_path, 1, a['digest12'], 'yes', 'x')
    out = k.decide(tmp_path, 2, b['digest12'], 'yes', 'kelvin')
    assert k.decide(tmp_path, 2, b['digest12'], 'yes', 'kelvin') == out
    with pytest.raises(ValueError): k.decide(tmp_path, 2, b['digest12'], 'no', 'kelvin')
    assert k.mark_shipped(tmp_path, 2, '1234567')['shipped'] == '1234567'

def test_later_and_bad_file(tmp_path):
    a = k.propose(tmp_path, ITEM)
    k.decide(tmp_path, 1, a['digest12'], 'later', 'kelvin')
    assert len(k.summary(tmp_path)['later']) == 1
    path = tmp_path / 'decisions/D1.json'; row = json.loads(path.read_text())
    row['decided_at'] = (datetime.now(timezone.utc)-timedelta(days=8)).isoformat()
    path.write_text(json.dumps(row))
    assert len(k.summary(tmp_path)['pending']) == 1
    assert k.decide(tmp_path, 1, a['digest12'], 'yes', 'kelvin')['action'] == 'yes'
    (tmp_path / 'decisions/D2.json').write_text('{')
    assert k.summary(tmp_path)['errors'] == ['D2.json']

def test_pull(tmp_path, monkeypatch):
    a = k.propose(tmp_path, ITEM)
    monkeypatch.setattr(k, 'PIN_FILE', tmp_path / 'none')
    assert k.pull(tmp_path)['status'] == 'no_pin'
    class Response:
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def read(self, *args): return json.dumps({'answers':[{'n':1,'digest12':a['digest12'],'action':'yes','at':datetime.now(timezone.utc).isoformat()}]}).encode()
    with patch.object(k, 'urlopen', return_value=Response()):
        assert k.pull(tmp_path, '123456')['recorded'] == 1
    assert k.summary(tmp_path)['approved'][0]['actor'] == 'kelvin-dashboard'


def test_tick_reminds_every_three_days_and_confirms_dashboard_answers(tmp_path, monkeypatch):
    sent, ok = [], {'ok': True, 'status': 'sent'}
    send = lambda text: (sent.append(text), ok)[1]
    monkeypatch.setattr(k, 'pull', lambda root: {'status': 'ok', 'recorded': 0})
    now = datetime.now(timezone.utc)
    assert k.tick(tmp_path, send, now)['sent'] is False
    a = k.propose(tmp_path, ITEM)
    assert k.tick(tmp_path, lambda text: {'ok': False, 'status': 'failed'}, now)['sent'] is False
    assert k.tick(tmp_path, send, now)['sent'] and '有 1 件事等你決定' in sent[-1]
    assert k.tick(tmp_path, send, now + timedelta(days=2))['sent'] is False
    assert k.tick(tmp_path, send, now + timedelta(days=3))['sent'] is True
    k.decide(tmp_path, 1, a['digest12'], 'yes', 'kelvin-dashboard')
    assert k.tick(tmp_path, send, now)['sent'] and '收到你答 D1' in sent[-1]
    assert k.tick(tmp_path, send, now)['sent'] is False and len(sent) == 3


def test_same_words_proposed_again_need_a_new_answer(tmp_path):
    a = k.propose(tmp_path, ITEM); k.decide(tmp_path, 1, a['digest12'], 'no', 'x')
    b = k.propose(tmp_path, ITEM)
    assert b['n'] == 2 and b['digest12'] != a['digest12']


def test_second_later_restarts_the_wait(tmp_path):
    a = k.propose(tmp_path, ITEM); k.decide(tmp_path, 1, a['digest12'], 'later', 'x')
    path = tmp_path / 'decisions/D1.json'; row = json.loads(path.read_text())
    row['decided_at'] = (datetime.now(timezone.utc) - timedelta(days=8)).isoformat(); path.write_text(json.dumps(row))
    k.decide(tmp_path, 1, a['digest12'], 'later', 'x')
    assert k.summary(tmp_path)['pending'] == []


def test_unreadable_answers_are_reported_after_an_hour_then_daily(tmp_path, monkeypatch):
    sent = []; send = lambda text: (sent.append(text), {'ok': True, 'status': 'sent'})[1]
    monkeypatch.setattr(k, 'pull', lambda root: {'status': 'error 401', 'recorded': 0})
    now = datetime.now(timezone.utc); k.propose(tmp_path, ITEM)
    k.tick(tmp_path, send, now); assert '收唔到' not in sent[-1]
    k.tick(tmp_path, send, now + timedelta(hours=2)); assert '收唔到' in sent[-1]
    k.tick(tmp_path, send, now + timedelta(hours=3)); assert len(sent) == 2
    assert k.summary(tmp_path)['errors'] == []


def test_approved_but_unshipped_is_chased_after_a_day(tmp_path, monkeypatch):
    sent = []; send = lambda text: (sent.append(text), {'ok': True, 'status': 'sent'})[1]
    monkeypatch.setattr(k, 'pull', lambda root: {'status': 'ok', 'recorded': 0})
    a = k.propose(tmp_path, ITEM); k.decide(tmp_path, 1, a['digest12'], 'yes', 'kelvin-chat')
    now = datetime.now(timezone.utc)
    assert k.unshipped(tmp_path, now) == [] and k.tick(tmp_path, send, now)['sent'] is False
    later = now + timedelta(hours=25)
    assert [r['n'] for r in k.unshipped(tmp_path, later)] == [1]
    assert k.tick(tmp_path, send, later)['sent'] and '仲未上線' in sent[-1]
    assert k.tick(tmp_path, send, later + timedelta(days=2))['sent'] is False
    assert k.tick(tmp_path, send, later + timedelta(days=3))['sent'] is True
    k.mark_shipped(tmp_path, 1, '1234567')
    assert k.unshipped(tmp_path, later) == [] and k.tick(tmp_path, send, later + timedelta(days=9))['sent'] is False


def test_unshipped_command_reports_rows_and_bad_files(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(k, 'control_root', lambda: tmp_path); monkeypatch.setattr(sys, 'argv', ['x', 'unshipped'])
    def rc():
        with pytest.raises(SystemExit) as e: k.main()
        return e.value.code
    a = k.propose(tmp_path, ITEM); k.decide(tmp_path, 1, a['digest12'], 'yes', 'kelvin'); assert rc() == 0
    p = tmp_path / 'decisions/D1.json'; row = json.loads(p.read_text()); row['decided_at'] = 'bad'; p.write_text(json.dumps(row))
    assert rc() == 10 and 'D1 改動' in capsys.readouterr().out
    (tmp_path / 'decisions/D2.json').write_text('{'); assert rc() == 2
    monkeypatch.setattr(k, 'control_root', lambda: tmp_path / 'gone')
    with pytest.raises(OSError): k.main()
