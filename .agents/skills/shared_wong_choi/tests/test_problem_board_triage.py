import importlib.util
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

PATH = Path(__file__).resolve().parents[1] / 'problem_board_triage.py'
spec = importlib.util.spec_from_file_location('problem_board_triage', PATH)
triage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(triage)


def write_review(root, domain, day, findings):
    path = root / 'reviews' / domain / (day + '.investigate.json')
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({'cases': [{'findings_kept': findings}]}), encoding='utf-8')


def finding(claim, kind='extraction_error'):
    return {'type': kind, 'claim': claim}


def test_matching_groups_and_idempotent_rerun(tmp_path):
    day = '2026-12-09'
    write_review(tmp_path, 'au', day, [finding('試閘負名次'), finding('馬號3資料缺失'),
                                      finding('馬號12資料缺失'), finding('無事', 'nothing_found')])
    result = triage.run(day, tmp_path)
    assert result['total'] == 3
    assert result['matched'][0]['id'] == 'AU-FORMLINE-TRIAL'
    assert result['candidates'][0]['count'] == 2
    assert set(result['missing_domains']) == {'hkjc', 'nba', 'tennis'}
    triage.run(day, tmp_path)
    bugs = triage.registry(tmp_path)['bugs']
    assert next(b for b in bugs if b['id'] == 'AU-FORMLINE-TRIAL')['count'] == 1


def test_seed_match_specific_types(tmp_path):
    bugs = triage.registry(tmp_path)['bugs']
    assert triage.match_bug(bugs, 'au', finding('Facts going 空', 'data_gap'))['id'] == 'AU-DATAGAP-NOISE'
    assert triage.match_bug(bugs, 'au', finding('步速圖缺地況'))['id'] == 'AU-FACTS-GOING'
    assert triage.match_bug(bugs, 'au', finding('班次與獎金'))['id'] == 'AU-CLASS-LABEL'
    assert triage.match_bug(bugs, 'au', finding('強組比例'))['id'] == 'AU-STRONG-RATIO-LABEL'
    assert triage.match_bug(bugs, 'nba', finding('強組比例')) is None


def test_atomic_write_preserves_existing_file_on_replace_failure(tmp_path, monkeypatch):
    path = tmp_path / 'registry.json'
    triage.atomic_json(path, {'old': 1})
    def fail(*args):
        raise OSError('failed replace')
    monkeypatch.setattr(os, 'replace', fail)
    with pytest.raises(OSError):
        triage.atomic_json(path, {'new': 2})
    assert json.loads(path.read_text()) == {'old': 1}
    assert list(tmp_path.iterdir()) == [path]


def test_fixed_red_flag_and_mock_telegram(tmp_path, monkeypatch):
    bugs = triage.registry(tmp_path)
    bugs['bugs'][1].update(status='fixed', commit='abcdef0')
    triage.atomic_json(tmp_path / 'bugs/registry.json', bugs)
    write_review(tmp_path, 'au', '2026-12-09', [finding('步速圖缺地況')])
    calls = []
    monkeypatch.setitem(sys.modules, 'racing_telegram', SimpleNamespace(send_message=lambda text, **kw: calls.append((text, kw)) or {'ok': True}))
    result = triage.run('2026-12-09', tmp_path, telegram=True)
    assert result['matched'][0]['fixed_reappeared'] is True
    assert '修咗但仲出現' in calls[0][0]
    assert calls[0][1] == {'audience': 'primary'}


def test_telegram_dedup_force_and_failed_retry(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    calls = []
    def send(text, **kwargs):
        calls.append(text)
        return {'ok': True}
    monkeypatch.setitem(sys.modules, 'racing_telegram', SimpleNamespace(send_message=send))
    day = '2026-01-02'
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda _: triage.run(day, tmp_path, telegram=True), range(4)))
    assert len(calls) == 1
    triage.run(day, tmp_path, telegram=True, force_telegram=True)
    assert len(calls) == 2
    monkeypatch.setitem(sys.modules, 'racing_telegram', SimpleNamespace(send_message=lambda *a, **k: {'ok': False}))
    with pytest.raises(RuntimeError):
        triage.run('2026-01-03', tmp_path, telegram=True)
    assert '2026-01-03' not in json.loads((tmp_path / 'bugs/telegram_state.json').read_text())['sent_dates']
    monkeypatch.setitem(sys.modules, 'racing_telegram', SimpleNamespace(send_message=send))
    triage.run('2026-01-03', tmp_path, telegram=True)
    assert len(calls) == 3


def test_heartbeat_today_failure_and_historical_rerun(tmp_path, monkeypatch):
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo
    today = datetime.now(ZoneInfo('Australia/Sydney')).date()
    triage.run(today.isoformat(), tmp_path)
    path = tmp_path / 'bugs/last_run.json'
    initial = path.read_bytes()
    assert json.loads(initial)['status'] == 'succeeded'
    triage.run((today - timedelta(days=1)).isoformat(), tmp_path)
    assert path.read_bytes() == initial
    monkeypatch.setattr(triage, 'read_findings', lambda *args: (_ for _ in ()).throw(ValueError('bad input')))
    with pytest.raises(ValueError):
        triage.run(today.isoformat(), tmp_path)
    assert json.loads(path.read_text())['status'] == 'failed'


def test_problem_board_plist_logs_in_control_root():
    import plistlib
    central = PATH.parents[1] / 'central_wong_choi'
    template = central / 'launchd/com.antigravity.central-wong-choi.problem-board.plist.template'
    plist = plistlib.loads(template.read_bytes())
    assert plist['StandardOutPath'] == '__LOG_DIR__/problem-board.out'
    assert plist['StandardErrorPath'] == '__LOG_DIR__/problem-board.err'
    installer = (central / 'install_problem_board.sh').read_text()
    assert 'WongChoiData/WongChoiControl}"' in installer and 'LOG_DIR="$CONTROL_ROOT/logs"' in installer
    assert "replace('__LOG_DIR__', escape(logs))" in installer


def test_disabled_telegram_not_recorded_as_sent(tmp_path, monkeypatch):
    fake = SimpleNamespace(send_message=lambda *a, **k: {"ok": True, "status": "disabled", "sent_parts": 0})
    monkeypatch.setitem(sys.modules, 'racing_telegram', fake)
    triage.run('2026-12-09', tmp_path, telegram=True)
    state = tmp_path / 'bugs/telegram_state.json'
    assert not state.exists() or '2026-12-09' not in json.loads(state.read_text())['sent_dates']


def test_installer_passes_control_root_to_job():
    base = Path(__file__).resolve().parents[2] / 'central_wong_choi'
    tpl = (base / 'launchd/com.antigravity.central-wong-choi.problem-board.plist.template').read_text()
    sh = (base / 'install_problem_board.sh').read_text()
    assert 'WONGCHOI_CONTROL_STATE_ROOT' in tpl and '__CONTROL_ROOT__' in tpl and '__CONTROL_ROOT__' in sh
