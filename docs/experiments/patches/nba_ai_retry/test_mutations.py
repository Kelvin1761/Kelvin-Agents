"""Synthetic race, malformed input, and verified-narrative retry boundaries."""
import copy
import json
from pathlib import Path

import pytest
from test_existing_retry import DAY, report, seed
import review_ai as R


def prep(tmp_path, day=DAY):
    tmp_path.mkdir(parents=True, exist_ok=True)
    row = report(day=day); row['generated_at'] = f'{day}T03:00:00+00:00'
    (tmp_path / f'{day}.json').write_text(json.dumps(row))
    pending = {'version': R.VERSION, 'domain': 'nba', 'date': day,
               'status': 'fallback', 'writer': 'python_fallback', 'writer_pending': True,
               'narrative': 'original synthetic pending', 'hypotheses': []}
    (tmp_path / f'{day}.ai.json').write_text(json.dumps(pending))
    return tmp_path / f'{day}.json', tmp_path / f'{day}.ai.json'


def no_real_side_effects(monkeypatch):
    calls = []
    monkeypatch.setattr(R, 'register', lambda *a, **k: calls.append('register') or 0)
    return calls


def test_report_mutation_during_writer_aborts_before_review_and_publish(tmp_path, monkeypatch):
    source, ai = prep(tmp_path); before = ai.read_bytes(); calls = no_real_side_effects(monkeypatch)
    md = tmp_path / f'{DAY}.md'; md.write_text('unchanged')
    def writer(*_):
        data = json.loads(source.read_text()); data['summary']['legs'] = 4
        data['reconciliation']['legs_settled'] = 4; source.write_text(json.dumps(data))
        return {'narrative': 'Synthetic.', 'hypotheses': []}, ''
    monkeypatch.setattr(R, 'run_gemini', writer)
    monkeypatch.setattr(R, 'review_hypotheses', lambda *a: pytest.fail('must stop before reviewer'))
    result = R.retry_pending(today=DAY, root=tmp_path)
    assert result['writer_healed'] == 0 and calls == [] and ai.read_bytes() == before
    assert md.read_text() == 'unchanged'
    assert result['errors']


def test_report_mutation_during_reviewer_aborts_before_register(tmp_path, monkeypatch):
    source, ai = prep(tmp_path); before = ai.read_bytes(); calls = no_real_side_effects(monkeypatch)
    md = tmp_path / f'{DAY}.md'; md.write_text('unchanged')
    h = {'title': 'synthetic', 'cohort': ['market:synthetic'], 'direction': 'model_under'}
    monkeypatch.setattr(R, 'run_gemini', lambda *_: ({'narrative': 'Synthetic.', 'hypotheses': [h]}, ''))
    monkeypatch.setattr(R, 'check_hypotheses', lambda hs, *_: (hs, []))
    def reviewer(_domain, _day, hs):
        data = json.loads(source.read_text()); data['summary']['legs'] = 4
        data['reconciliation']['legs_settled'] = 4; source.write_text(json.dumps(data))
        return hs, 'synthetic', ''
    monkeypatch.setattr(R, 'review_hypotheses', reviewer)
    result = R.retry_pending(today=DAY, root=tmp_path)
    assert result['writer_healed'] == 0 and calls == [] and ai.read_bytes() == before
    assert md.read_text() == 'unchanged'
    assert result['errors']


@pytest.mark.parametrize('file_day', ['2026-12-18', DAY])
def test_nba_file_in_other_domain_folder_never_calls_writer(tmp_path, monkeypatch, file_day):
    wrong = tmp_path / 'hkjc'; _, ai = prep(wrong, file_day); before = ai.read_bytes(); calls = []
    no_real_side_effects(monkeypatch)
    monkeypatch.setattr(R, 'run_gemini', lambda *a: (calls.append(a) or None, 'synthetic'))
    result = R.retry_pending(today=DAY, root=wrong)
    assert calls == [] and result['writer_healed'] == 0 and ai.read_bytes() == before


@pytest.mark.parametrize('broken', ['pending_array', 'numeric_array', 'cohorts_array_member', 'numeric_meta_array'])
def test_malformed_first_item_does_not_block_next_valid(tmp_path, monkeypatch, broken):
    bad_day = '2026-12-18'; old_report, old_ai = prep(tmp_path, bad_day)
    if broken == 'pending_array': old_ai.write_text('[]')
    elif broken == 'numeric_array': old_report.write_text('[]')
    else:
        data = json.loads(old_report.read_text())
        if broken == 'cohorts_array_member': data['cohorts'] = [None]
        if broken == 'numeric_meta_array': data['meta'] = []
        old_report.write_text(json.dumps(data))
    _, valid_ai = prep(tmp_path)
    calls = []; no_real_side_effects(monkeypatch)
    monkeypatch.setattr(R, 'run_gemini', lambda domain, path: (calls.append(path.name) or {'narrative': 'Synthetic.', 'hypotheses': []}, ''))
    monkeypatch.setattr(R, 'review_hypotheses', lambda *a: ([], 'synthetic', ''))
    result = R.retry_pending(today=DAY, root=tmp_path)
    assert f'{DAY}.json' in calls
    assert json.loads(valid_ai.read_text())['status'] == 'ok'


def test_empty_fact_checked_narrative_cannot_complete_or_register(tmp_path, monkeypatch):
    source, ai = prep(tmp_path); before = ai.read_bytes(); calls = no_real_side_effects(monkeypatch)
    data = json.loads(source.read_text()); data['cohorts'] = [{'cohort': 'market:synthetic', 'today_hits': 0, 'today_n': 1}]
    source.write_text(json.dumps(data))
    hypothesis = {'title': 'mock', 'cohort': ['market:synthetic'], 'direction': 'model_under'}
    # 999.99 is absent from report, so the real fact_check removes the sentence.
    monkeypatch.setattr(R, 'run_gemini', lambda *_: ({'narrative': 'There were 999.99 events.', 'hypotheses': [hypothesis]}, ''))
    monkeypatch.setattr(R, 'review_hypotheses', lambda domain, day, hs: (hs, 'synthetic', ''))
    result = R.retry_pending(today=DAY, root=tmp_path)
    assert result['writer_healed'] == 0 and calls == []
    assert ai.read_bytes() == before
