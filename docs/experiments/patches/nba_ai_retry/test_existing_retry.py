"""Real retry control flow with synthetic files and entirely mocked AI/ledger."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / '.agents/skills/shared_wong_choi'))
import review_ai as R

DAY = '2026-12-19'


def report(domain='nba', day=DAY):
    return {'version': 'post-review-sports-v1', 'domain': domain, 'date': day,
            'generated_at': '2026-12-19T03:00:00+00:00',
            'summary': {'legs': 3}, 'featured_summary': {}, 'cohorts': [],
            'reconciliation': {'ok': True, 'legs_settled': 3, 'featured_unsettled': 0}}


def seed(path):
    (path / f'{DAY}.ai.json').write_text(json.dumps({'version': R.VERSION, 'domain': 'nba', 'date': DAY,
        'status': 'fallback', 'writer': 'python_fallback', 'writer_pending': True,
        'narrative': 'synthetic placeholder', 'hypotheses': []}))


def test_missing_file_is_not_discovered(tmp_path, monkeypatch):
    (tmp_path / f'{DAY}.json').write_text(json.dumps(report()))
    monkeypatch.setattr(R, 'run_gemini', lambda *_: (_ for _ in ()).throw(AssertionError('unexpected writer')))
    result = R.retry_pending(today=DAY, root=tmp_path)
    assert result['retried'] == 0
    assert not (tmp_path / f'{DAY}.ai.json').exists()


def test_pending_retry_can_modify_markdown_and_register(monkeypatch, tmp_path):
    (tmp_path / f'{DAY}.json').write_text(json.dumps(report()))
    md = tmp_path / f'{DAY}.md'; md.write_text('# synthetic pre-existing report\n')
    seed(tmp_path)
    calls = []
    h = {'title': 'synthetic', 'cohort': ['market:synthetic'], 'direction': 'model_under'}
    monkeypatch.setattr(R, 'run_gemini', lambda *_: ({'narrative': 'synthetic', 'hypotheses': [h]}, ''))
    monkeypatch.setattr(R, 'fact_check', lambda narrative, review: (narrative, []))
    monkeypatch.setattr(R, 'check_hypotheses', lambda hs, review, domain: (hs, []))
    monkeypatch.setattr(R, 'review_hypotheses', lambda domain, day, hs: (hs, 'synthetic', ''))
    monkeypatch.setattr(R, 'register', lambda *a, **k: calls.append('register') or 1)
    result = R.retry_pending(today=DAY, root=tmp_path)
    assert result['writer_healed'] == 1 and calls == ['register']
    assert 'AI 解讀' in md.read_text()
    assert json.loads((tmp_path / f'{DAY}.ai.json').read_text())['status'] == 'ok'
    assert R.retry_pending(today=DAY, root=tmp_path)['retried'] == 0


def test_pending_retry_rejects_numeric_report_identity_mismatch(tmp_path, monkeypatch):
    (tmp_path / f'{DAY}.json').write_text(json.dumps(report(domain='tennis', day='2026-12-18')))
    seed(tmp_path); calls = []
    monkeypatch.setattr(R, 'run_gemini', lambda domain, path: (calls.append(domain) or {'narrative': 'mock', 'hypotheses': []}, ''))
    monkeypatch.setattr(R, 'fact_check', lambda narrative, obj: (narrative, []))
    monkeypatch.setattr(R, 'check_hypotheses', lambda *args: ([], []))
    monkeypatch.setattr(R, 'review_hypotheses', lambda *args: ([], 'mock', ''))
    result = R.retry_pending(today=DAY, root=tmp_path)
    assert calls == [] and result['writer_healed'] == 0


def test_failed_writer_still_rewrites_pending_record(tmp_path, monkeypatch):
    (tmp_path / f'{DAY}.json').write_text(json.dumps(report()))
    seed(tmp_path)
    monkeypatch.setattr(R, 'run_gemini', lambda *_: (None, 'synthetic failure'))
    result = R.retry_pending(today=DAY, root=tmp_path)
    saved = json.loads((tmp_path / f'{DAY}.ai.json').read_text())
    assert result['retried'] == 1 and saved['writer_pending'] is True
    assert saved['writer_error'] == 'synthetic failure'


def test_standard_python_fallback_does_not_prove_all_ai_unavailable():
    result = R._python_fallback_review('nba', report())
    assert '所有 AI 額度暫滿' not in result['narrative']
    assert 'Python 確定性摘要' in result['narrative']
    assert result['hypotheses'] == []
