import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / '.agents/skills/shared_racing'))
sys.path.insert(0, str(ROOT / '.agents/skills/shared_racing/scripts'))
sys.path.insert(0, str(ROOT / '.agents/skills/shared_racing/race_reflector/scripts'))
sys.path.insert(0, str(ROOT / '.agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts'))
sys.path.insert(0, str(ROOT / '.agents/skills/hkjc_racing/hkjc_race_extractor/scripts'))

from hkjc_racing_engine.past_runs import is_actual_start
import dimension_attribution as da
import miss_autopsy as ma
import unified_reflector_core as core
import hkjc_shadow_monitor as shadow
import extract_trackwork as tw


def test_actual_start_excludes_withdrawals_keeps_nonfinishers():
    for code in ('WV', 'WV-A', 'WX', 'WX-A', 'WXNR', 'W', '退出'):
        assert not is_actual_start({'placing_raw': code})
    for code in ('1', 'PU', 'UR'):
        assert is_actual_start({'placing_raw': code})


def test_excluded_ledger_remains_untouched_and_queue_ignores_it(tmp_path):
    ledger = tmp_path / 'ledger.jsonl'
    bad = '2026-10-07_HappyValley'
    row = {'meeting': bad, 'kind': 'missed', 'main': ['form']}
    ledger.write_text(json.dumps(row) + '\n')
    before = ledger.read_bytes()
    da.write_ledger(ledger, bad, [row])
    assert ledger.read_bytes() == before
    assert da.queue_summary(ledger) == []
    assert ma.autopsy_meeting('hkjc', tmp_path / bad)['status'] == 'excluded'


def test_missing_first_post_is_unverifiable(tmp_path):
    meeting = tmp_path / '2026-12-03_ShaTin'
    snap = meeting / 'Prediction_Snapshots' / 'one'
    snap.mkdir(parents=True)
    (snap / 'manifest.json').write_text(json.dumps({'created_at': '2026-12-03T12:00:00+08:00'}))
    (snap / 'Race_1_Logic.json').write_text('{}')
    (snap / 'Race_1_Auto_Scoring.csv').write_text('x\n')
    assert core.select_prerace_snapshot(meeting) == (None, None, None)
    with pytest.raises(RuntimeError, match='無法核實'):
        shadow._prerace_snapshot(meeting)


def test_debut_flag_requires_confirmed_debut():
    entries = [{'type': 'trial', 'date': str(i), 'gear': ''} for i in range(2)]
    for horse in ({}, {'is_debut': False}):
        assert '初出備戰完備' not in tw.make_digest(horse, entries, 21)['stability_positive_flags']
    assert '初出備戰完備' in tw.make_digest({'is_debut': True}, entries, 21)['stability_positive_flags']


def test_profile_enrichment_uses_last_actual_start(monkeypatch):
    import hkjc_auto_orchestrator as orchestrator
    entries = [
        {'date': '03/12/2026', 'placing_raw': 'WV-A', 'jockey': '何澤堯', 'venue_track': '跑馬地', 'distance': 1000},
        {'date': '16/09/2026', 'placing_raw': '3', 'placing': 3, 'jockey': '周俊樂', 'venue_track': '沙田', 'distance': 1200},
    ]
    monkeypatch.setattr(orchestrator, '_get_profile_scraper', lambda: lambda _id: {'entries': entries})
    horse = {'hkjc_horse_id': 'HK_2020_A001', 'jockey': '何澤堯', '_data': {}}
    orchestrator._enrich_profile_history({'1': horse})
    assert horse['_data']['prev_jockey'] == '周俊樂'
    assert horse['_data']['prev_distance'] == 1200
    assert horse['_data']['jockey_prior_rides'] == 0


def test_formguide_preserves_withdrawal_code():
    from hkjc_racing_engine.past_runs import parse_formguide
    text = '馬號: 1\n[1] 14/10/2026 | 1 | 跑馬地 "A" 1200\n負磅: 120 名次: WV-A/12\n'
    run = parse_formguide(text)[1]['runs'][0]
    assert run['placing_raw'] == 'WV-A'
    assert not is_actual_start(run)


def test_tags_past_runs_and_jockey_change_ignore_withdrawal():
    from hkjc_racing_engine import tags
    profile = {
        'entries': [
            {'date': '14/10/2026', 'placing': 'WV-A', 'venue_track': '跑馬地', 'distance': 1200, 'jockey': '何澤堯'},
            {'date': '16/09/2026', 'placing': 3, 'venue_track': '跑馬地', 'distance': 1200, 'jockey': '周俊樂'},
        ]
    }
    runs = tags.past_runs(profile, '2026-12-03')
    assert len(runs) == 1
    assert runs[0]['jockey'] == '周俊樂'
    horse = {'jockey': '何澤堯', '_data': {'prev_jockey': '周俊樂'}}
    auto = {'trainer_signal_detail': {'adjustments': [{'factor': '換騎', 'delta': -1.5, 'evidence': '換騎'}]}}
    result = tags._jockey_change_tag(horse, auto, runs)
    assert result and result[0]['label'] == '換騎（周俊樂→何澤堯）'


def test_missing_race1_time_ignores_race2_time(tmp_path):
    meeting = tmp_path / '2026-12-03_HappyValley'
    snap = meeting / 'Prediction_Snapshots' / 'one'
    snap.mkdir(parents=True)
    (snap / 'manifest.json').write_text(json.dumps({'created_at': '2026-12-03T18:50:00+08:00'}))
    (snap / 'Race_1_Auto_Scoring.csv').write_text('x\n')
    (meeting / '12-03 Race 1 排位表.md').write_text('班次: 第四班\n', encoding='utf-8')
    (meeting / '12-03 Race 2 排位表.md').write_text('時間: 19:15\n', encoding='utf-8')
    assert core.first_post_time(meeting) is None
    assert core.select_prerace_snapshot(meeting) == (None, None, None)


def test_model_probability_skips_unverified_cutoff(tmp_path):
    import model_probability as mp
    meeting = tmp_path / '2026-12-03_HappyValley'
    meeting.mkdir()
    (meeting / '2026-12-03_全日賽果.json').write_text('{}', encoding='utf-8')

    class DummyCore:
        def select_prerace_snapshot(self, *_args, **_kwargs):
            return (None, None, None)

        def load_structured_results(self, *_args, **_kwargs):
            raise AssertionError('should not read meeting_dir results when cutoff is unverified')

    races, src = mp.collect_meeting('hkjc', meeting, core=DummyCore())
    assert races == []
    assert src == 'unverified_cutoff'


def test_extract_timestamp_not_treated_as_first_post(tmp_path):
    meeting = tmp_path / '2026-12-03_HappyValley'
    meeting.mkdir()
    (meeting / '12-03 Race 1 排位表.md').write_text('提取時間: 20:15\n班次: 第四班\n', encoding='utf-8')
    (meeting / '12-03 Race 2 排位表.md').write_text('時間: 19:15\n', encoding='utf-8')
    assert core.first_post_time(meeting) is None


def test_model_probability_skips_when_only_postrace_snapshot_exists(tmp_path):
    from datetime import datetime, timezone
    import model_probability as mp
    meeting = tmp_path / '2026-12-03_HappyValley'
    meeting.mkdir()
    (meeting / '2026-12-03_全日賽果.json').write_text('{}', encoding='utf-8')

    class DummyCore:
        def select_prerace_snapshot(self, *_args, **_kwargs):
            return (None, None, datetime(2026, 12, 3, 18, 35, tzinfo=timezone.utc))

        def load_structured_results(self, *_args, **_kwargs):
            raise AssertionError('should not read meeting_dir when no prerace snapshot qualifies')

    races, src = mp.collect_meeting('hkjc', meeting, core=DummyCore())
    assert races == []
    assert src == 'no_prerace_snapshot'
