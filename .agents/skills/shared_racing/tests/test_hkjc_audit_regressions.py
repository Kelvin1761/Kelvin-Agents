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


def _complete(monkeypatch, mp, meeting):
    from types import SimpleNamespace
    path = meeting / '2026-12-03_全日賽果.json'
    path.write_text('{}', encoding='utf-8')
    monkeypatch.setattr(mp, '_hkjc_verified', lambda folder: SimpleNamespace(complete=True, path=path, status='complete', reason=''))


def test_model_probability_rejects_future_results_in_past_folder(tmp_path):
    """20 日資料夾放咗 26 日賽果：唔准當 20 日樣本入校準（覆核甲組第 1 點）。"""
    import model_probability as mp
    sys.path.insert(0, str(ROOT / '.agents/skills/hkjc_racing/hkjc_daily_auto/tests'))
    from verified_fixture import official_meeting
    meeting = tmp_path / '2026-12-20_ShaTin'
    official_meeting(meeting, {1: [{'pos': str(n), 'horse_no': str(n), 'horse_name': f'馬{n}'} for n in (1, 2, 3)]},
                     day='2026-12-26')

    class DummyCore:
        def select_prerace_snapshot(self, *_args, **_kwargs):
            raise AssertionError('衝突賽果唔准再行落去')

    assert mp.collect_meeting('hkjc', meeting, core=DummyCore()) == ([], 'conflict_results')


def test_model_probability_skips_unverified_cutoff(tmp_path, monkeypatch):
    import model_probability as mp
    meeting = tmp_path / '2026-12-03_HappyValley'
    meeting.mkdir()
    _complete(monkeypatch, mp, meeting)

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


def test_model_probability_skips_when_only_postrace_snapshot_exists(tmp_path, monkeypatch):
    from datetime import datetime, timezone
    import model_probability as mp
    meeting = tmp_path / '2026-12-03_HappyValley'
    meeting.mkdir()
    _complete(monkeypatch, mp, meeting)

    class DummyCore:
        def select_prerace_snapshot(self, *_args, **_kwargs):
            return (None, None, datetime(2026, 12, 3, 18, 35, tzinfo=timezone.utc))

        def load_structured_results(self, *_args, **_kwargs):
            raise AssertionError('should not read meeting_dir when no prerace snapshot qualifies')

    races, src = mp.collect_meeting('hkjc', meeting, core=DummyCore())
    assert races == []
    assert src == 'no_prerace_snapshot'


def test_hkjc_dimension_attribution_skips_ledger_without_prerace_snapshot(tmp_path):
    from datetime import datetime, timezone
    import dimension_attribution as da

    meeting = tmp_path / '2026-12-03_HappyValley'
    meeting.mkdir()
    ledger = tmp_path / da.LEDGER_NAME
    existing = '{"meeting": "2026-11-30_ShaTin", "kind": "missed", "main": ["draw"]}\n'
    ledger.write_text(existing, encoding='utf-8')
    csv = (
        '馬號,馬名,綜合戰力分,檔位與走位得分,近績得分,班次評分得分\n'
        '1,A,70,20,25,25\n2,B,65,18,24,23\n3,C,60,15,23,22\n4,D,55,10,22,23\n'
    )
    (meeting / 'Race1_馬匹分析矩陣.csv').write_text(csv, encoding='utf-8')
    structured = {1: {'results': [{'horse_no': 1, 'placing': 1}, {'horse_no': 2, 'placing': 2}, {'horse_no': 4, 'placing': 3}]}}

    lines = core._hkjc_dimension_attribution(meeting, meeting, structured, None, record_ledger=False)
    assert any('唔會寫入跨賽日假設佇列' in line for line in lines)
    assert ledger.read_text(encoding='utf-8') == existing

    # 指定賽果檔都要過統一入口：寫一份身份齊、對得上排位表嘅賽果
    sys.path.insert(0, str(ROOT / '.agents/skills/hkjc_racing/hkjc_daily_auto/tests'))
    from verified_fixture import official_meeting
    official_meeting(meeting, {1: [{'pos': str(n), 'horse_no': str(n), 'horse_name': f'馬{n}'} for n in (1, 2, 3)]},
                     name='2026-12-03_全日賽果.json')
    seen = {}
    orig_select = core.select_prerace_snapshot
    orig_stats = core._import_reflector_auto_stats
    orig_struct = core.load_structured_results
    orig_pred = core.load_prediction_rows
    orig_build = core.build_race_performances
    orig_attr = core._hkjc_dimension_attribution
    orig_rail = core._hkjc_record_rail_bias
    orig_bt = core.run_hkjc_backtests
    orig_sum = core.write_reflected_evaluation_summary
    try:
        core.select_prerace_snapshot = lambda *_a, **_kw: (None, None, datetime(2026, 12, 3, 18, 35, tzinfo=timezone.utc))
        core._import_reflector_auto_stats = lambda: (lambda *_a, **_kw: {'races': [{'race_num': 1}]})
        core.load_structured_results = lambda *_a, **_kw: structured
        core.load_prediction_rows = lambda *_a, **_kw: {}
        core.build_race_performances = lambda *_a, **_kw: []
        core._hkjc_dimension_attribution = lambda *_a, **kw: seen.setdefault('record_ledger', kw.get('record_ledger')) or []
        core._hkjc_record_rail_bias = lambda *_a, **_kw: None
        core.run_hkjc_backtests = lambda *_a, **_kw: []
        core.write_reflected_evaluation_summary = lambda *_a, **_kw: meeting / 'evaluation_summary.json'
        core.run_unified_reflector(
            'hkjc', meeting, results_file=meeting / '2026-12-03_全日賽果.json',
            report_path=meeting / 'report.md', skip_backtest=True,
        )
        assert seen['record_ledger'] is False
    finally:
        core.select_prerace_snapshot = orig_select
        core._import_reflector_auto_stats = orig_stats
        core.load_structured_results = orig_struct
        core.load_prediction_rows = orig_pred
        core.build_race_performances = orig_build
        core._hkjc_dimension_attribution = orig_attr
        core._hkjc_record_rail_bias = orig_rail
        core.run_hkjc_backtests = orig_bt
        core.write_reflected_evaluation_summary = orig_sum


def test_forced_extraction_uses_new_verified_version(tmp_path, monkeypatch):
    """原件已完整；強制補抓寫出同名次、新 metadata 嘅補抓1。覆盤、入庫同之後所有讀者都要用補抓1（唔 mock 統一入口）。"""
    sys.path.insert(0, str(ROOT / '.agents/skills/hkjc_racing/hkjc_daily_auto/tests'))
    from verified_fixture import official_meeting
    meeting = tmp_path / '2026-12-26_ShaTin'
    original = official_meeting(meeting, {1: [{'pos': str(n), 'horse_no': str(n), 'horse_name': f'馬{n}'} for n in (1, 2, 3)]},
                                name='2026-12-26_ShaTin_全日賽果.json')
    before = original.read_bytes()

    def extract(cmd, *_a, **_kw):
        payload = json.loads(before)
        payload['1']['going'] = '好地（修訂）'
        Path(cmd[3]).write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')

    synced = []
    verifier = core._hkjc_verifier()
    monkeypatch.setattr(core, 'run_logged_command', extract)
    monkeypatch.setattr(core, '_import_hkjc_sync', lambda: lambda m: synced.append(
        verifier.load_verified_results('2026-12-26', 'ShaTin', meeting_dir=m).path) or [])
    fresh = meeting / '2026-12-26_ShaTin_全日賽果.補抓1.json'
    assert core._ensure_hkjc_results(meeting, 'url', True) == fresh.resolve()
    assert synced == [fresh]  # 入庫見到嘅係新版
    assert verifier.load_verified_results('2026-12-26', 'ShaTin', meeting_dir=meeting).path == fresh
    assert original.read_bytes() == before  # 原件唔郁


def test_database_only_result_gets_local_copy_for_archive(tmp_path, monkeypatch):
    """只有資料庫 full_day_results.json：另存本地檔，封存唔會因父目錄名唔係賽日而永遠失敗。"""
    sys.path.insert(0, str(ROOT / '.agents/skills/hkjc_racing/hkjc_daily_auto/tests'))
    from verified_fixture import official_meeting
    meeting = tmp_path / '2026-12-26_ShaTin'
    local = official_meeting(meeting, {1: [{'pos': str(n), 'horse_no': str(n), 'horse_name': f'馬{n}'} for n in (1, 2, 3)]})
    db = tmp_path / 'HKJC_Race_Results_Database' / 'hkjc results 2026 27' / '2026-12-26'
    db.mkdir(parents=True)
    (db / 'full_day_results.json').write_bytes(local.read_bytes())
    raw = local.read_bytes()
    local.unlink()
    got = core._ensure_hkjc_results(meeting, None, False)
    assert got.parent == meeting.resolve() and got.read_bytes() == raw
    assert (db / 'full_day_results.json').read_bytes() == raw
