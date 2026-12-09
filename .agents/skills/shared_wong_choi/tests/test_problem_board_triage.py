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
