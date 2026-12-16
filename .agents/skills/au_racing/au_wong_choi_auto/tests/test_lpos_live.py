import copy
import gzip
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1] / 'scripts'))
import au_auto_orchestrator as auto
import au_lpos_common as common
import au_mobile_sectionals as mobile
from au_racing_engine.renderer import render_race_csv, render_meeting_csv


def fixture(tmp_path, monkeypatch):
    folder = tmp_path / '2026-12-16 Randwick Race 1-8'
    folder.mkdir()
    (folder / 'Race_Start_Times.json').write_text(json.dumps({'venue': 'Randwick', 'races': {'1': '2026-12-16T04:00:00+00:00'}}))
    (folder / '12-16 Race 1 Formguide.md').write_text('[1] Alpha (1)\n[2] Beta (2)\n')
    data = {'race_analysis': {'race_number': 1}, 'horses': {str(i): {
        'horse_number': str(i), 'horse_name': name,
        'python_auto': {'ability_score': score, 'final_rank_score': score, 'rank_score': score, 'grade': 'C'}
    } for i, name, score in [(1, 'Alpha', 60.0), (2, 'Beta', 70.0), (3, 'Gamma', 80.0)]}}
    page = {'day': '2026-12-16', 'event_id': 10, 'venue': 'Randwick', 'race': 1,
            'fetched_at': '2026-12-16T00:00:00+00:00', 'runners': [
                {'number': 1, 'name': 'Alpha', 'runs': [{'value': 1.0}]},
                {'number': 2, 'name': 'Beta', 'runs': [{'value': -1.0}]}]}
    monkeypatch.setattr(common, 'lpos_avg4', lambda runs, fg, day: runs[0]['value'])
    monkeypatch.setattr(mobile, 'store_dir', lambda root=None: tmp_path / 'cache')
    cache = tmp_path / 'cache' / '_prerace' / '2026-12-16'
    cache.mkdir(parents=True)
    (cache / '10.json.gz').write_bytes(gzip.compress(json.dumps(page).encode()))
    return folder / 'Race_1_Logic.json', data, cache, page


def test_live_formula_and_csv(tmp_path, monkeypatch):
    path, data, _, _ = fixture(tmp_path, monkeypatch)
    cutoff = datetime(2026, 12, 16, 1, tzinfo=timezone.utc)
    auto._apply_lpos(data, path, cutoff)
    expected = common.candidate_scores([60, 70, 80], [1, -1, None])
    for i, value in enumerate(expected, 1):
        horse = data['horses'][str(i)]['python_auto']
        assert horse['ability_score'] == horse['final_rank_score'] == horse['rank_score'] == round(value, 4)
        assert horse['score_pre_lpos'] == [60, 70, 80][i-1]
        assert horse['lpos_adj'] == round(round(value, 4) - horse['score_pre_lpos'], 4)
    assert data['horses']['3']['python_auto']['lpos_avg4'] is None
    assert 'score_pre_lpos,lpos_avg4,lpos_adj' in render_race_csv(data)
    assert 'score_pre_lpos' in render_meeting_csv([{'race_analysis': {}, 'horses': {}}, data])


def test_disabled_and_missing_or_late_snapshots(tmp_path, monkeypatch):
    path, data, cache, page = fixture(tmp_path, monkeypatch)
    cutoff = datetime(2026, 12, 16, 1, tzinfo=timezone.utc)
    original = copy.deepcopy(data)
    old_csv = render_race_csv(copy.deepcopy(original))
    monkeypatch.setattr(auto, 'LPOS_LIVE', False)
    auto._apply_lpos(data, path, cutoff)
    assert json.dumps(data) == json.dumps(original)
    assert render_race_csv(copy.deepcopy(data)) == old_csv
    monkeypatch.setattr(auto, 'LPOS_LIVE', True)
    page['fetched_at'] = cutoff.isoformat()
    (cache / '10.json.gz').write_bytes(gzip.compress(json.dumps(page).encode()))
    auto._apply_lpos(data, path, cutoff)
    for h in data['horses'].values():
        a = h['python_auto']
        assert a['lpos_status'] == 'no_prerace_page'
        assert a['score_pre_lpos'] == a['ability_score'] and a['lpos_adj'] == 0
    (cache / '10.json.gz').unlink()
    auto._apply_lpos(data, path, cutoff)
    assert all(h['python_auto']['lpos_status'] == 'no_prerace_page' for h in data['horses'].values())
