"""Synthetic regression probes only; production data and network never accessed."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / '.agents/skills/au_racing/au_wong_choi_auto/scripts'))
sys.path.insert(0, str(ROOT / '.agents/skills/au_racing/au_daily_auto'))
import au_benter_stage2 as stage2
import au_forward_tracker as tracker


def make_prediction(path, meeting):
    field = {str(i): f'Synthetic {i}' for i in range(1, 6)}
    p = {name: .4 for name in field.values()}
    row = {'day': '2026-12-18', 'meeting': meeting.name, 'race': 1,
           'arm': 'sb_place_early', 'k': 2, 'field': field,
           'pi': p, 'f': p, 'p': p, 'coefficients': {'alpha': 0, 'beta': 1}}
    path.write_text(json.dumps(row) + '\n')
    return row


def complete_result():
    return {'results': [{'horse_no': i, 'horse_name': f'Synthetic {i}', 'placing': i} for i in range(1, 6)]}


def test_partial_result_then_complete_cannot_replace_error(tmp_path):
    meeting = tmp_path / 'synthetic-meeting'
    pred, out = tmp_path / 'predictions.jsonl', tmp_path / 'results.jsonl'
    make_prediction(pred, meeting)
    partial = complete_result(); partial['results'].pop()
    stage2._settle_places('2026-12-18', meeting, {}, {1: partial}, pred, out)
    first = out.read_bytes()
    assert json.loads(first)['status'] == 'settle_error'
    stage2._settle_places('2026-12-18', meeting, {}, {1: complete_result()}, pred, out)
    assert out.read_bytes() == first
    # Fresh synthetic output proves the corrected input passes the same rule.
    fresh = tmp_path / 'fresh.jsonl'
    stage2._settle_places('2026-12-18', meeting, {}, {1: complete_result()}, pred, fresh)
    assert json.loads(fresh.read_text())['status'] == 'matched'


def test_tracker_skips_error_without_reporting_gap(tmp_path, monkeypatch):
    import wongchoi_paths
    monkeypatch.setattr(wongchoi_paths, 'AU_RACING', tmp_path)
    prediction = make_prediction(tmp_path / 'AU_Benter_Stage2.jsonl', tmp_path / 'synthetic-meeting')
    result = {k: prediction[k] for k in ('day', 'meeting', 'race', 'arm', 'k')}
    result['status'] = 'settle_error'
    (tmp_path / 'AU_Benter_Stage2_Results.jsonl').write_text(json.dumps(result) + '\n')
    got = tracker._benter_place_progress(tmp_path / 'synthetic-work', 60, 'sb_place_early')
    assert got['count'] == 0 and got['error'] == '' and not got['ready']


def test_result_selector_prefers_first_json_without_completeness_check(tmp_path):
    sys.path.insert(0, str(ROOT / '.agents/skills/shared_racing/race_reflector/scripts'))
    import unified_reflector_core as core
    early = tmp_path / 'Race_Results_20261218_a.json'
    later = tmp_path / 'Race_Results_20261218_b.json'
    early.write_text(json.dumps({'events': {}, 'results': {}}))
    later.write_text(json.dumps({'events': {}, 'results': {'1': [
        {'finish_position': i, 'competitor_number': i, 'horse_name': f'Synthetic {i}'}
        for i in range(1, 6)]}}))
    selected = core.find_existing_results_file('au', tmp_path)
    assert selected == early and core.load_structured_results('au', selected) == {}
    assert len(core.load_structured_results('au', later)[1]['results']) == 5
