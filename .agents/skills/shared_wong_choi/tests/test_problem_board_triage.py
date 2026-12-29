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
    bugs['bugs'][1].update(status='fixed', commit='abcdef0', fixed_on='2026-12-08')
    triage.atomic_json(tmp_path / 'bugs/registry.json', bugs)
    write_review(tmp_path, 'au', '2026-12-09', [finding('步速圖缺地況')])
    calls = []
    monkeypatch.setitem(sys.modules, 'racing_telegram', SimpleNamespace(send_message=lambda text, **kw: calls.append((text, kw)) or {'ok': True}))
    result = triage.run('2026-12-09', tmp_path, telegram=True)
    assert result['matched'][0]['fixed_reappeared'] is True
    assert not calls
    assert '修咗但仲出現' in (tmp_path / 'bugs/daily/2026-12-09.md').read_text()


def test_concurrent_and_forced_runs_stay_quiet(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    calls = []
    def send(text, **kwargs):
        calls.append(text)
        return {'ok': True}
    monkeypatch.setitem(sys.modules, 'racing_telegram', SimpleNamespace(send_message=send))
    day = '2026-01-02'
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda _: triage.run(day, tmp_path, telegram=True), range(4)))
    triage.run(day, tmp_path, telegram=True, force_telegram=True)
    assert not calls
    assert day in json.loads((tmp_path / 'bugs/telegram_state.json').read_text())['sent_domains']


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


def test_existing_registry_merges_new_seeds_preserving_state(tmp_path):
    legacy = {
        'version': 1,
        'bugs': [
            {'id': 'AU-DATAGAP-NOISE', 'domain': 'au', 'title': 'Facts 空 going 被誤報',
             'regex': r'(?=.*facts)(?=.*going)(?=.*(?:空|缺|missing|empty))', 'types': ['data_gap'],
             'status': 'wontfix', 'commit': None, 'reason': 'noise', 'first_seen': None,
             'last_seen': None, 'count': 0, 'daily_counts': {}},
            {'id': 'AU-FACTS-GOING', 'domain': 'au', 'title': '步速圖缺地況',
             'regex': r'going.*空', 'types': [], 'status': 'fixed', 'commit': '1234567',
             'reason': None, 'first_seen': '2026-12-08', 'last_seen': '2026-12-08',
             'count': 5, 'daily_counts': {'2026-12-08': 5}},
        ],
    }
    triage.atomic_json(tmp_path / 'bugs/registry.json', legacy)
    merged = triage.registry(tmp_path)
    by_id = {b['id']: b for b in merged['bugs']}
    assert len(merged['bugs']) == len(by_id) == len(triage.SEEDS)
    assert by_id['AU-DATAGAP-NOISE']['status'] == 'wontfix'
    assert by_id['AU-DATAGAP-NOISE']['reason'] == 'noise'
    assert by_id['AU-FACTS-GOING']['status'] == 'fixed'
    assert by_id['AU-FACTS-GOING']['commit'] == '1234567'
    assert by_id['AU-FACTS-GOING']['count'] == 5
    assert by_id['AU-JOCKEY-FALLBACK']['status'] == 'hypothesis'
    assert by_id['HKJC-TRACKWORK-UNUSED']['domain'] == 'hkjc'
    assert by_id['HKJC-TRACKWORK-UNUSED']['status'] == 'hypothesis'
    persisted = json.loads((tmp_path / 'bugs/registry.json').read_text(encoding='utf-8'))
    assert len(persisted['bugs']) == len(triage.SEEDS)


def test_hypothesis_status_no_open_days_no_red_flag_and_separate_section(tmp_path):
    au_findings = [
        finding('#3 騎師未曾策騎該駒，jockey_horse_fit_score 退返 fallback 58.0', 'data_gap'),
        finding('pace_map_score 只用 barrier_rank_big_field，忽略快步速', 'model_misuse'),
        finding('全新未知異常項目', 'extraction_error'),
    ]
    hkjc_findings = [
        finding('兩駒晨操已提取但模型 trackwork 及 trackwork_trend_score 同為 60.0', 'model_misuse'),
    ]
    write_review(tmp_path, 'au', '2026-12-08', au_findings)
    write_review(tmp_path, 'hkjc', '2026-12-08', hkjc_findings)
    triage.run('2026-12-08', tmp_path)

    write_review(tmp_path, 'au', '2026-12-09', au_findings)
    write_review(tmp_path, 'hkjc', '2026-12-09', hkjc_findings)
    result = triage.run('2026-12-09', tmp_path)
    assert result['total'] == 4
    assert result['unmatched'] == 1
    assert result['matched'] == []
    assert result['hypothesis_count'] == 3

    rendered = triage.render(result)
    assert '假設（已入帳）：3 條' in rendered
    assert 'AU-JOCKEY-FALLBACK' not in rendered
    assert 'AU-HYP-PACE-BARRIER-ONLY' not in rendered and 'HKJC-TRACKWORK-UNUSED' not in rendered
    assert '未修' not in rendered and '🚩' not in rendered
    assert '全新未知異常項目' in rendered.split('未分類新候選：', 1)[1]


def test_new_seed_cluster_matching_and_regex_valid(tmp_path):
    import re
    bugs = triage.registry(tmp_path)['bugs']
    for b in bugs:
        re.compile(b['regex'], re.I)
    cases = [
        ('au', finding('#4 係初出馬，冇正式賽績，模型多項欄位退返 60.0', 'data_gap'), 'AU-DEBUT-NEUTRAL'),
        ('au', finding('#3 僅得 1 場正式賽（EARLY_CAREER），退返 consistency_fallback', 'data_gap'), 'AU-DEBUT-NEUTRAL'),
        ('au', finding('#6 同騎師合作 0:0-0-0，jockey_horse_fit_score 退返 fallback 58.0', 'data_gap'), 'AU-JOCKEY-FALLBACK'),
        ('au', finding('兩駒賽績表 L600/RT 全缺，sectional_score 退返 60.0', 'data_gap'), 'AU-SECTIONAL-MISSING'),
        ('au', finding('兩駒近 3 仗走位消耗全部「未知」，加權累積消耗退返 2.5/5.0', 'data_gap'), 'AU-EFFORT-UNKNOWN'),
        ('au', finding('距離分佈同 Formguide 自相矛盾：同程紀錄唔一致', 'extraction_error'), 'AU-DISTANCE-MISMATCH'),
        ('au', finding('步速圖 official_settle 誤將檔位 SpeedPos 當走位，與後上跑法矛盾', 'extraction_error'), 'AU-PACE-SETTLE-CONFLICT'),
        ('au', finding('步速圖 predicted_pace 未明且 7 匹 unclassified', 'data_gap'), 'AU-PACE-UNCLASSIFIED'),
        ('au', finding('欠缺官方評分，rating_score 以 class_proxy 退返 fallback', 'data_gap'), 'AU-RATING-FALLBACK'),
        ('au', finding('Formguide 缺今仗班次（Class: -），class_score 退返中性 60.0', 'data_gap'), 'AU-CLASS-MISSING'),
        ('au', finding('pace_map_score 僅用 barrier_rank_big_field，未反映快步速', 'model_misuse'), 'AU-HYP-PACE-BARRIER-ONLY'),
        ('au', finding('pace_figure_score 採用全場 RaceL600 Delta，未校場地與敗距', 'model_misuse'), 'AU-HYP-PACE-FIG-CONTEXT'),
        ('au', finding('觸發 class_drop_strong_formline 但 class_score 仍停中性 60.0', 'model_misuse'), 'AU-HYP-CLASS-WEIGHT-FLAT'),
        ('au', finding('風險標記明言休前往績需與復出後表現分開睇，卻仍用休前賽績推高分數', 'model_misuse'), 'AU-HYP-SPELL-FORM-MIX'),
        ('au', finding('近三仗大敗但 formline_score 仍達滿分 100', 'model_misuse'), 'AU-HYP-FORMLINE-WEIGHT'),
        ('hkjc', finding('晨操加壓但 trackwork 及 trackwork_trend_score 劃一 60.0', 'model_misuse'), 'HKJC-TRACKWORK-UNUSED'),
    ]
    for domain, item, expected_id in cases:
        hit = triage.match_bug(bugs, domain, item)
        assert hit is not None and hit['id'] == expected_id
    # Guard against false positives (e.g. '生涯10場' matching '[01]場', or wrong domain/type).
    assert triage.match_bug(bugs, 'au', finding('生涯10場但缺其他記錄', 'data_gap')) is None
    assert triage.match_bug(bugs, 'hkjc', finding('晨操檔練馬師欄位自相矛盾', 'extraction_error')) is None
    assert triage.match_bug(bugs, 'au', finding('trackwork_trend_score 同為 60.0', 'model_misuse')) is None


# ---- 回看模式（冇 --date）----
def freeze_today(monkeypatch, iso):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    monkeypatch.setattr(triage, '_sydney_now',
                        lambda: datetime.fromisoformat(iso + 'T09:30:00').replace(tzinfo=ZoneInfo('Australia/Sydney')))


def fake_telegram(monkeypatch):
    calls = []
    monkeypatch.setitem(sys.modules, 'racing_telegram',
                        SimpleNamespace(send_message=lambda text, **kw: calls.append((text, kw)) or {'ok': True}))
    return calls


def test_lookback_reads_yesterdays_named_investigation(tmp_path, monkeypatch):
    freeze_today(monkeypatch, '2026-12-10')
    write_review(tmp_path, 'au', '2026-12-09', [finding('試閘負名次')])
    results = triage.run(None, tmp_path)
    assert [r['date'] for r in results] == ['2026-12-07', '2026-12-08', '2026-12-09', '2026-12-10']
    by_day = {r['date']: r for r in results}
    assert by_day['2026-12-09']['total'] == 1
    assert 'au' not in by_day['2026-12-09']['missing_domains']
    assert by_day['2026-12-10']['total'] == 0
    assert (tmp_path / 'bugs/daily/2026-12-09.json').exists()
    triage.run(None, tmp_path)  # 冪等
    bug = next(b for b in triage.registry(tmp_path)['bugs'] if b['id'] == 'AU-FORMLINE-TRIAL')
    assert bug['count'] == 1


def test_lookback_telegram_resends_only_for_new_domain(tmp_path, monkeypatch):
    freeze_today(monkeypatch, '2026-12-10')
    calls = fake_telegram(monkeypatch)
    write_review(tmp_path, 'au', '2026-12-09', [finding('試閘負名次')])
    triage.run(None, tmp_path, telegram=True)
    triage.run(None, tmp_path, telegram=True)
    write_review(tmp_path, 'tennis', '2026-12-09', [finding('某網球異常')])
    triage.run(None, tmp_path, telegram=True)
    assert '某網球異常' in (tmp_path / 'bugs/daily/2026-12-09.md').read_text()
    state = json.loads((tmp_path / 'bugs/telegram_state.json').read_text())
    assert state['sent_domains']['2026-12-09'] == ['au', 'tennis']
    triage.run(None, tmp_path, telegram=True)
    assert not calls


def test_lookback_multiple_days_single_message_and_none_when_empty(tmp_path, monkeypatch):
    freeze_today(monkeypatch, '2026-12-10')
    calls = fake_telegram(monkeypatch)
    triage.run(None, tmp_path, telegram=True)
    assert calls == []  # 四個 domain 全冇檔，唔發
    write_review(tmp_path, 'au', '2026-12-08', [finding('試閘負名次')])
    write_review(tmp_path, 'hkjc', '2026-12-09', [finding('某異常')])
    triage.run(None, tmp_path, telegram=True)
    assert not calls
    assert all((tmp_path / f'bugs/daily/2026-12-{day}.json').exists() for day in ('08', '09', '10'))


def test_lookback_ignores_legacy_run_date_sent_dates(tmp_path, monkeypatch):
    # 舊 sent_dates 記嘅係執行日（當日讀錯檔），唔代表嗰個賽日嘅結果發過
    freeze_today(monkeypatch, '2026-12-10')
    calls = fake_telegram(monkeypatch)
    triage.atomic_json(tmp_path / 'bugs/telegram_state.json', {'sent_dates': ['2026-12-09']})
    write_review(tmp_path, 'au', '2026-12-09', [finding('試閘負名次')])
    triage.run(None, tmp_path, telegram=True)
    assert not calls
    triage.run(None, tmp_path, telegram=True)
    assert not calls
    assert json.loads((tmp_path / 'bugs/telegram_state.json').read_text())['sent_domains']['2026-12-09'] == ['au']


def test_lookback_heartbeat_is_sydney_today(tmp_path, monkeypatch):
    freeze_today(monkeypatch, '2026-12-10')
    triage.run(None, tmp_path)
    hb = json.loads((tmp_path / 'bugs/last_run.json').read_text())
    assert hb['date'] == '2026-12-10' and hb['status'] == 'succeeded'
    monkeypatch.setattr(triage, 'read_findings', lambda *a: (_ for _ in ()).throw(ValueError('x')))
    out = triage.run(None, tmp_path)
    assert len(out.errors) == 4
    assert json.loads((tmp_path / 'bugs/last_run.json').read_text())['status'] == 'failed'


def test_lookback_bad_json_day_does_not_stop_others(tmp_path, monkeypatch):
    freeze_today(monkeypatch, '2026-12-10')
    calls = fake_telegram(monkeypatch)
    bad = tmp_path / 'reviews/au/2026-12-08.investigate.json'
    bad.parent.mkdir(parents=True)
    bad.write_text('{broken', encoding='utf-8')
    write_review(tmp_path, 'hkjc', '2026-12-09', [finding('某異常')])
    out = triage.run(None, tmp_path, telegram=True)
    assert list(out.errors) == ['2026-12-08']
    assert (tmp_path / 'bugs/daily/2026-12-09.json').exists()
    assert not calls and '某異常' in (tmp_path / 'bugs/daily/2026-12-09.md').read_text()
    assert json.loads((tmp_path / 'bugs/last_run.json').read_text())['status'] == 'failed'
    with pytest.raises(json.JSONDecodeError):
        triage.run('2026-12-08', tmp_path)


def test_fixed_reappeared_only_after_fixed_on(tmp_path, monkeypatch):
    freeze_today(monkeypatch, '2026-12-10')
    data = triage.registry(tmp_path)
    data['bugs'][1].update(status='fixed', commit='abcdef0', fixed_on='2026-12-09')
    bug_id = data['bugs'][1]['id']
    triage.atomic_json(tmp_path / 'bugs/registry.json', data)
    write_review(tmp_path, 'au', '2026-12-08', [finding('步速圖缺地況')])
    write_review(tmp_path, 'au', '2026-12-10', [finding('步速圖缺地況')])
    by_day = {r['date']: r for r in triage.run(None, tmp_path)}
    assert by_day['2026-12-08']['matched'] == []
    assert by_day['2026-12-08']['fixed_suppressed_count'] == 1
    assert bug_id not in triage.render(by_day['2026-12-08'])
    assert '修咗但仲出現' not in triage.render(by_day['2026-12-08'])
    assert by_day['2026-12-10']['matched'][0]['id'] == bug_id
    assert by_day['2026-12-10']['matched'][0]['fixed_reappeared'] is True


def test_fixed_without_fixed_on_uses_commit_date_or_stays_quiet(tmp_path, monkeypatch):
    data = triage.registry(tmp_path)
    data['bugs'][1].update(status='fixed', commit='abcdef0')
    data['bugs'][1].pop('fixed_on', None)
    triage.atomic_json(tmp_path / 'bugs/registry.json', data)
    write_review(tmp_path, 'au', '2026-12-09', [finding('步速圖缺地況')])
    monkeypatch.setattr(triage, '_commit_date', lambda c: None)
    assert triage.run('2026-12-09', tmp_path)['matched'][0]['fixed_reappeared'] is False
    monkeypatch.setattr(triage, '_commit_date', lambda c: '2026-12-08')
    assert triage.run('2026-12-09', tmp_path)['matched'][0]['fixed_reappeared'] is True
    assert triage.registry(tmp_path)['bugs'][1]['fixed_on'] == '2026-12-08'


def test_mark_fixed_records_fixed_on(tmp_path, monkeypatch):
    freeze_today(monkeypatch, '2026-12-10')
    monkeypatch.setattr(triage, 'root', lambda: tmp_path)
    monkeypatch.setattr(sys, 'argv', ['x', 'mark', '--id', 'AU-FACTS-GOING', '--status', 'fixed', '--commit', 'abcdef0'])
    triage.main()
    bug = next(b for b in triage.registry(tmp_path)['bugs'] if b['id'] == 'AU-FACTS-GOING')
    assert bug['fixed_on'] == '2026-12-10'


def test_force_telegram_unions_sent_domains(tmp_path, monkeypatch):
    fake_telegram(monkeypatch)
    triage.atomic_json(tmp_path / 'bugs/telegram_state.json', {'sent_domains': {'2026-12-09': ['au', 'hkjc']}})
    write_review(tmp_path, 'tennis', '2026-12-09', [finding('某網球異常')])
    triage.run('2026-12-09', tmp_path, telegram=True, force_telegram=True)
    state = json.loads((tmp_path / 'bugs/telegram_state.json').read_text())
    assert state['sent_domains']['2026-12-09'] == ['au', 'hkjc', 'tennis']


def test_late_domain_candidates_survive_truncation(tmp_path, monkeypatch):
    freeze_today(monkeypatch, '2026-12-10')
    calls = fake_telegram(monkeypatch)
    write_review(tmp_path, 'au', '2026-12-09', [finding(f'獨特異常項目{chr(65 + i)}{i}') for i in range(8)])
    triage.run(None, tmp_path, telegram=True)
    write_review(tmp_path, 'nba', '2026-12-09', [finding('籃球遲到異常')])
    triage.run(None, tmp_path, telegram=True)
    assert not calls and '籃球遲到異常' in (tmp_path / 'bugs/daily/2026-12-09.json').read_text()


def test_new_domain_candidate_ranked_beyond_10_still_shown(tmp_path, monkeypatch):
    freeze_today(monkeypatch, '2026-12-10')
    calls = fake_telegram(monkeypatch)
    write_review(tmp_path, 'au', '2026-12-09', [finding(f'獨特異常{chr(65 + i)}{i}') for i in range(3)])
    triage.run(None, tmp_path, telegram=True)
    # nba 候選字母序排尾、count 又細，排第 11+ 名
    write_review(tmp_path, 'nba', '2026-12-09', [finding('籃球遲到異常')])
    write_review(tmp_path, 'hkjc', '2026-12-09', [finding(f'賽馬異常{chr(65 + i)}{i}') for i in range(12)])
    triage.run(None, tmp_path, telegram=True)
    assert not calls
    msg = (tmp_path / 'bugs/daily/2026-12-09.json').read_text()
    assert '籃球遲到異常' in msg and '賽馬異常' in msg
    assert len(json.loads((tmp_path / 'bugs/daily/2026-12-09.json').read_text())['candidates']) > 10


def test_force_single_day_keeps_new_domain_candidate(tmp_path, monkeypatch):
    calls = fake_telegram(monkeypatch)
    triage.atomic_json(tmp_path / 'bugs/telegram_state.json', {'sent_domains': {'2026-12-09': ['au']}})
    write_review(tmp_path, 'au', '2026-12-09', [finding(f'賽馬異常{chr(65 + i)}{i}') for i in range(12)])
    write_review(tmp_path, 'tennis', '2026-12-09', [finding('網球遲到異常')])
    triage.run('2026-12-09', tmp_path, telegram=True, force_telegram=True)
    assert not calls and '網球遲到異常' in (tmp_path / 'bugs/daily/2026-12-09.json').read_text()


def test_new_empty_domain_does_not_imply_old_candidates_are_new(tmp_path, monkeypatch):
    freeze_today(monkeypatch, '2026-12-10')
    calls = fake_telegram(monkeypatch)
    write_review(tmp_path, 'au', '2026-12-09', [finding('澳洲新候選')])
    triage.run(None, tmp_path, telegram=True)
    write_review(tmp_path, 'tennis', '2026-12-09', [])
    triage.run(None, tmp_path, telegram=True)
    assert not calls
    daily = json.loads((tmp_path / 'bugs/daily/2026-12-09.json').read_text())
    assert 'tennis' not in daily['missing_domains'] and daily['candidates'][0]['example'] == '澳洲新候選'


def test_first_single_day_send_keeps_every_domain_candidate(tmp_path, monkeypatch):
    # Sol r3：冇任何舊紀錄嘅首次單日推送都要保位
    calls = fake_telegram(monkeypatch)
    write_review(tmp_path, 'au', '2026-12-09', [finding(f'賽馬異常{chr(65 + i)}{i}') for i in range(12)])
    write_review(tmp_path, 'tennis', '2026-12-09', [finding('網球遲到異常')])
    triage.run('2026-12-09', tmp_path, telegram=True)
    assert not calls and '網球遲到異常' in (tmp_path / 'bugs/daily/2026-12-09.json').read_text()

def test_commit_date_converted_to_sydney(monkeypatch):
    def fake(iso):
        return lambda *a, **k: SimpleNamespace(returncode=0, stdout=iso + '\n')
    # 2026-12-08 20:00 -05:00 = 2026-12-09 12:00 悉尼（夏令 +11）
    monkeypatch.setattr(triage.subprocess, 'run', fake('2026-12-08T20:00:00-05:00'))
    assert triage._commit_date('abc1234') == '2026-12-09'
    monkeypatch.setattr(triage.subprocess, 'run', fake('2026-12-09T08:00:00+11:00'))
    assert triage._commit_date('abc1234') == '2026-12-09'
    monkeypatch.setattr(triage.subprocess, 'run', fake('garbage'))
    assert triage._commit_date('abc1234') is None


# ---- 入板前按登記冊降級 ----
def test_prefilter_wontfix_excluded_from_list_and_counted(tmp_path):
    data = triage.registry(tmp_path)
    for b in data['bugs']:
        if b['id'] in ('AU-CLASS-MISSING', 'HKJC-TRACKWORK-UNUSED'):
            b.update(status='wontfix', reason='已知唔修')
    triage.atomic_json(tmp_path / 'bugs/registry.json', data)
    write_review(tmp_path, 'au', '2026-12-09', [
        finding('Formguide 缺今仗班次（Class: -），class_score 退返中性 60.0', 'data_gap'),
        finding('欠缺今仗班次致 class_score 退返 60', 'data_gap'),
    ])
    write_review(tmp_path, 'hkjc', '2026-12-09', [
        finding('晨操加壓但 trackwork 及 trackwork_trend_score 劃一 60.0', 'model_misuse'),
        finding('晨操已提取但 trackwork 分數仍劃一中性 60', 'model_misuse'),
        finding('trackwork 劃一 60', 'model_misuse'),
    ])
    result = triage.run('2026-12-09', tmp_path)
    assert result['total'] == 5
    assert result['matched'] == []
    assert result['wontfix_count'] == 5
    rendered = triage.render(result)
    assert '已知唔修 5 條' in rendered
    assert 'AU-CLASS-MISSING' not in rendered and 'HKJC-TRACKWORK-UNUSED' not in rendered
    by_id = {b['id']: b for b in triage.registry(tmp_path)['bugs']}
    assert by_id['AU-CLASS-MISSING']['count'] == 2
    assert by_id['HKJC-TRACKWORK-UNUSED']['count'] == 3


def test_prefilter_hypothesis_moved_to_recorded_count(tmp_path):
    write_review(tmp_path, 'au', '2026-12-09', [
        finding('#6 同騎師合作 0:0-0-0，jockey_horse_fit_score 退返 fallback 58.0', 'data_gap'),
        finding('#2 同騎師合作 0:0-0-0，jockey_horse_fit_score 退返 fallback 58.0', 'data_gap'),
        finding('pace_map_score 僅用 barrier_rank_big_field，未反映快步速', 'model_misuse'),
    ])
    result = triage.run('2026-12-09', tmp_path)
    assert result['total'] == 3
    assert result['matched'] == []
    assert result['hypothesis_count'] == 3
    rendered = triage.render(result)
    assert '假設（已入帳）：3 條' in rendered
    assert 'AU-JOCKEY-FALLBACK' not in rendered and 'AU-HYP-PACE-BARRIER-ONLY' not in rendered
    assert '未修' not in rendered and '🚩' not in rendered


def test_prefilter_fixed_suppressed_on_or_before_fixed_on_and_reappeared_after(tmp_path, monkeypatch):
    freeze_today(monkeypatch, '2026-12-10')
    data = triage.registry(tmp_path)
    target = next(b for b in data['bugs'] if b['id'] == 'AU-FACTS-GOING')
    target.update(status='fixed', commit='abcdef0', fixed_on='2026-12-09')
    triage.atomic_json(tmp_path / 'bugs/registry.json', data)
    write_review(tmp_path, 'au', '2026-12-08', [finding('步速圖缺地況')])
    write_review(tmp_path, 'au', '2026-12-09', [finding('步速圖缺地況'), finding('步速圖缺地況')])
    write_review(tmp_path, 'au', '2026-12-10', [finding('步速圖缺地況')])
    by_day = {r['date']: r for r in triage.run(None, tmp_path)}
    assert by_day['2026-12-08']['matched'] == [] and by_day['2026-12-08']['fixed_suppressed_count'] == 1
    assert 'AU-FACTS-GOING' not in triage.render(by_day['2026-12-08'])
    assert by_day['2026-12-09']['matched'] == [] and by_day['2026-12-09']['fixed_suppressed_count'] == 2
    assert 'AU-FACTS-GOING' not in triage.render(by_day['2026-12-09'])
    assert len(by_day['2026-12-10']['matched']) == 1
    assert by_day['2026-12-10']['matched'][0]['id'] == 'AU-FACTS-GOING'
    assert by_day['2026-12-10']['matched'][0]['fixed_reappeared'] is True
    assert by_day['2026-12-10']['fixed_suppressed_count'] == 0
    assert '修咗但仲出現' in triage.render(by_day['2026-12-10'])


def test_prefilter_open_merges_same_registry_id_per_day(tmp_path):
    data = triage.registry(tmp_path)
    dup = dict(next(b for b in data['bugs'] if b['id'] == 'AU-FORMLINE-TRIAL'))
    data['bugs'].append(dup)
    triage.atomic_json(tmp_path / 'bugs/registry.json', data)
    path = tmp_path / 'reviews/au/2026-12-09.investigate.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({'cases': [
        {'findings_kept': [finding('試閘名次負數：First Start 計成 -1'), finding('First Start 負名次漏計')]},
        {'findings_kept': [
            finding('負名次被當正名次'),
            finding('距離分佈同 Formguide 自相矛盾：同程紀錄唔一致', 'extraction_error'),
        ]},
    ]}), encoding='utf-8')
    result = triage.run('2026-12-09', tmp_path)
    assert result['total'] == 4
    by_id = {m['id']: m for m in result['matched']}
    assert len(result['matched']) == 2
    assert by_id['AU-FORMLINE-TRIAL']['count'] == 3
    assert by_id['AU-DISTANCE-MISMATCH']['count'] == 1
    rendered = triage.render(result)
    assert rendered.count('AU-FORMLINE-TRIAL') == 1
    assert '3 條（open，未修 0 日）' in rendered


def test_formline_trial_regex_ignores_other_trial_findings_and_dup_has_own_bug(tmp_path, monkeypatch):
    pb = triage
    monkeypatch.setenv('WONGCHOI_CONTROL_STATE_ROOT', str(tmp_path))
    bugs = pb.registry(tmp_path)['bugs']
    f = lambda claim: {'type': 'model_misuse', 'claim': claim, 'field': None}
    assert pb.match_bug(bugs, 'au', f('#6 最近一次試閘已係 2026-10-13，trial_speed_score 滿分')) is None
    assert pb.match_bug(bugs, 'au', f('First Start 試閘名次 -1 被計入賽績線'))['id'] == 'AU-FORMLINE-TRIAL'
    assert pb.match_bug(bugs, 'au', f('#9 賽績線將對手之後嘅 6 場賽事重複計兩次'))['id'] == 'AU-FORMLINE-DUP'


def test_registry_syncs_changed_seed_regex_and_keeps_counts(tmp_path):
    import json
    pb = triage
    path = tmp_path / 'bugs/registry.json'
    path.parent.mkdir(parents=True)
    old = pb._seed_entry(next(s for s in pb.SEEDS if s['id'] == 'AU-FORMLINE-TRIAL'))
    old.update(regex='(?:試閘)', count=278, status='fixed')
    path.write_text(json.dumps({'version': 1, 'bugs': [old]}), encoding='utf-8')
    got = {b['id']: b for b in pb.registry(tmp_path)['bugs']}
    assert got['AU-FORMLINE-TRIAL']['regex'] != '(?:試閘)'
    assert got['AU-FORMLINE-TRIAL']['count'] == 278 and got['AU-FORMLINE-TRIAL']['status'] == 'fixed'
    assert json.loads(path.read_text())['bugs'][0]['regex'] == got['AU-FORMLINE-TRIAL']['regex']


def test_first_candidate_and_reappeared_followed_up_without_message(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(PATH.parents[1]))
    from shared_wong_choi import board_intake
    freeze_today(monkeypatch, '2026-12-10')
    calls = fake_telegram(monkeypatch)
    write_review(tmp_path, 'au', '2026-12-07', [finding('新故障')])
    triage.run(None, tmp_path, telegram=True)
    assert not calls
    items = board_intake.collect(tmp_path, triage._sydney_now())['items']
    assert any(i['title'] == '新故障' for i in items)
