import io
import json
import os
import subprocess
import sys
import urllib.error
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import weekly_scorecard as ws

SYD = ZoneInfo('Australia/Sydney')
MON = date(2026, 12, 21)
NOW = datetime(2026, 12, 21, 11, tzinfo=SYD)


REAL_BACKUP = ws.backup


@pytest.fixture(autouse=True)
def fresh_backup(monkeypatch):
    monkeypatch.setattr(ws, 'backup', lambda now: (['最近一次成功：3 小時前'], False))


def put(path, doc, day=None):
    if isinstance(doc, dict) and 'summary' in doc and path.parent.name in ws.DOMAINS:
        domain = path.parent.name
        doc = {'date': path.stem, ('platform' if domain in ('au', 'hkjc') else 'domain'): domain, **doc}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc))
    if day:
        t = datetime(day.year, day.month, day.day, 8, tzinfo=SYD).timestamp()
        os.utime(path, (t, t))


def no_alert(text):
    raise AssertionError(text)


def run(root, day, hour=11, ok=True):
    sent = []
    out = ws.step(root, lambda m: sent.append(m) or ('sent' if ok is True else ok or 'pending'), no_alert, datetime(day.year, day.month, day.day, hour, tzinfo=SYD))
    return out, sent


def card(root, day):
    return json.loads((ws.folder(root) / f'{day}.json').read_text())


def lines(doc, title):
    return dict(doc['sections'])[title]


def test_rota_covers_the_week_and_rests_on_sunday(tmp_path):
    names = [ws.focus(MON + timedelta(days=i)) for i in range(7)]
    assert names == ['hkjc', 'au', 'nba', 'tennis', 'system', 'catchup', None]
    assert run(tmp_path, MON + timedelta(days=6)) == ('星期日休息', [])
    assert run(tmp_path, MON, hour=9) == ('未到時間', [])


def test_sends_once_and_retries_the_same_card_when_telegram_fails(tmp_path):
    out, sent = run(tmp_path, MON, ok=False)
    assert '未發到' in out and len(sent) == 1 and card(tmp_path, MON)['notify'] == 'pending'
    again, sent2 = run(tmp_path, MON)
    assert '已發' in again and sent2 == sent and card(tmp_path, MON)['notify'] == 'sent'
    assert run(tmp_path, MON) == ('今日已出', [])


def test_undelivered_card_is_sent_on_a_later_day_with_its_own_date(tmp_path):
    run(tmp_path, MON, ok=False)
    _, sent = run(tmp_path, MON + timedelta(days=1))
    assert len(sent) == 1 and '香港馬（2026-12-21 嗰張，遲咗送到）' in sent[0]
    _, sent = run(tmp_path, MON + timedelta(days=1))
    assert len(sent) == 1 and '澳洲馬\n' in sent[0]
    run(tmp_path, MON + timedelta(days=5), ok=False)
    _, sunday = run(tmp_path, MON + timedelta(days=6))
    assert len(sunday) == 1 and '補跑' in sunday[0]


def test_interrupted_send_is_marked_unknown_and_never_repeated(tmp_path):
    def die(_):
        raise KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        ws.step(tmp_path, die, no_alert, NOW)
    assert card(tmp_path, MON)['notify'] == 'sending'
    out, sent = run(tmp_path, MON)
    assert sent == [] and '結果不明' in out and card(tmp_path, MON)['notify'] == 'unknown'
    assert run(tmp_path, MON) == ('今日已出', [])


def test_every_card_survives_empty_and_broken_files_without_claiming_ok(tmp_path):
    for day in range(5):
        run(tmp_path, MON + timedelta(days=day))
        assert card(tmp_path, MON + timedelta(days=day))['ok'] is False
    assert lines(card(tmp_path, MON), '資料健康') == ['資料健康讀唔到']
    broken = tmp_path / 'b'
    for name in ('data_health/latest.json', 'self_repair/boards.json', 'forward_tests/hkjc.json', 'reviews/hkjc/2026-12-20.json',
                 'colab_queue/pending/x.json', 'learning/dimension_checks/hkjc_daily/r1/a.json'):
        put(broken / name, [])
    for day in range(6):
        run(broken, MON + timedelta(days=day))
    todo = card(broken, MON)['todo']
    assert '補返近 7 日唔完整嘅覆盤' in todo and '1 個維度結果讀唔到' in todo and '前向測試板讀唔到' in todo and '1 張 Colab 單讀唔到' in todo
    assert '問題板讀唔到' in card(broken, MON + timedelta(days=4))['todo']


def health_doc(**extra):
    return {**dict(date=MON.isoformat(), sources=[dict(domain='hkjc', source='甲', status='ok'), dict(domain='tennis', source='乙', status='dead'),
                   dict(domain='nba', source='丙', status='dormant')], stale_jobs=[dict(label='au-x', message='壞')], runtime_checks=[],
                   field_alerts=dict(nba=[], tennis=[]), coverage_gaps=dict(nba={}, tennis={})), **extra}


def test_health_must_be_today_and_only_lists_that_sport(tmp_path):
    put(tmp_path / 'data_health/latest.json', health_doc())
    assert ws.health(tmp_path, 'hkjc', MON) == ([], [])
    assert ws.health(tmp_path, 'tennis', MON) == (['乙：停咗'], [])
    assert ws.health(tmp_path, 'nba', MON) == ([], ['丙：休季'])
    assert ws.health(tmp_path, 'au', MON) == (['冇呢個旺財嘅資料來源紀錄', '排程 au-x：壞'], [])
    assert '今日未更新' in ws.health(tmp_path, 'hkjc', MON + timedelta(days=1))[0][0]


@pytest.mark.parametrize('extra,word', [
    (dict(field_alerts=dict(error='x')), '欄位檢查做唔到'), (dict(coverage_gaps=dict(error='x')), '覆蓋檢查做唔到'),
    (dict(coverage_gaps=dict(hkjc=dict(error='x'))), '覆蓋檢查做唔到'), (dict(field_alerts=None), '欄位檢查做唔到'),
    (dict(stale_jobs=None), '排程檢查冇紀錄'), (dict(sources=[dict(domain='hkjc', source='甲', status=[])]), '甲：狀態不明'),
    (dict(runtime_checks=[dict(domain='hkjc', source='丁', status='warn')]), '丁：有警告')])
def test_failed_checks_are_problems(tmp_path, extra, word):
    put(tmp_path / 'data_health/latest.json', health_doc(**extra))
    assert ws.health(tmp_path, 'hkjc', MON)[0] == [word]


def review(root, day, model, market, races, sub='reviews/hkjc'):
    put(root / sub / f'{day}.json', dict(date=day, platform='hkjc', summary=dict(races=races, market_races=races, market_horses=races * 10, model_logloss_top3=model, market_logloss_top3=market),
                                             reconciliation=dict(ok=True)))


def test_market_gap_is_weighted_windows_do_not_overlap_and_archive_counts_once(tmp_path):
    review(tmp_path, '2026-12-14', .50, .40, 10)       # 近 7 日第一日
    review(tmp_path, '2026-12-20', .40, .40, 30)       # 近 7 日最後一日
    review(tmp_path, '2026-12-20', .90, .10, 30, 'reviews/_archive/hkjc/2026-12')      # 重複：原目錄為準
    review(tmp_path, '2026-12-13', .45, .50, 20, 'reviews/_archive/hkjc/2026-12')      # 之前 28 日
    review(tmp_path, '2026-12-21', .99, .10, 50)       # 今日未完，唔計
    review(tmp_path, '2026-12-16', None, None, 0)      # 冇賽事
    (tmp_path / 'reviews/hkjc/2026-12-17.ai.json').write_text('{}')
    gap, text, bad = ws.market(tmp_path, 'hkjc', MON)
    assert gap['now']['gap'] == pytest.approx(.025) and gap['now']['n'] == 40 and gap['now']['days'] == 2
    assert gap['before']['gap'] == pytest.approx(-.05) and gap['before']['n'] == 20
    assert text[0].startswith('近 7 日（12-14 至 12-20）：輸市場 0.0250') and any(x.startswith('之前 28 日（11-16 至 12-13）：贏市場 0.0500') for x in text)
    assert bad == [] and gap['now']['idle'] == 1 and gap['now']['absent'] == 4


def test_incomplete_reviews_are_counted_not_treated_as_no_racing(tmp_path):
    base = tmp_path / 'reviews/au'
    good = dict(races=60, market_races=60, market_horses=600, model_logloss_top3=.5, market_logloss_top3=.4)
    put(base / '2026-12-20.json', dict(summary=dict(races=0, market_races=0, market_horses=0), reconciliation=dict(ok=False, missing_races=9)))      # 成個場次冇快照
    put(base / '2026-12-19.json', dict(summary=good, reconciliation=dict(ok=False, missing_races=1)))
    put(base / '2026-12-18.json', dict(summary=dict(races=8, market_races=8, market_horses=80, model_logloss_top3=None, market_logloss_top3=.4), reconciliation=dict(ok=True)))
    put(base / '2026-12-17.json', [])
    gap, text, bad = ws.market(tmp_path, 'au', MON)
    assert gap['now']['n'] == 60 and bad == ['補返近 7 日唔完整嘅覆盤']
    assert '近 7 日覆盤唔完整：1 日讀唔到、2 日核對唔齊、1 日冇計到準確度（欠 10 場）' in text


def test_no_review_file_all_week_is_a_problem(tmp_path):
    assert '近 7 日完全冇覆盤檔，要查' in ws.market(tmp_path, 'nba', MON)[2]


def test_small_samples_never_report_a_direction(tmp_path):
    review(tmp_path, '2026-12-20', .40, .50, 9)
    assert '樣本太少' in ws.market(tmp_path, 'hkjc', MON)[1][0]


def test_only_an_explicit_finished_rerun_or_cancel_clears_a_failure(tmp_path):
    q = tmp_path / 'colab_queue'
    put(q / 'failed/nba-a.json', dict(id='nba-a', title='訓練', superseded_by='nba-b'), MON)
    put(q / 'done/nba-b.json', dict(id='nba-b', title='訓練（重跑）'), MON)
    put(q / 'failed/nba-c.json', dict(id='nba-c', title='訓練'), MON)                         # 標題一樣唔算已重做
    put(q / 'failed/nba-d.json', dict(id='nba-d', title='舊嘢'), MON - timedelta(days=20))
    put(q / 'failed/nba-e.json', dict(id='nba-e', title='取消咗', cancelled=True), MON)
    put(q / 'failed/nba-f.json', dict(id='nba-f', title='未重做完', superseded_by='nba-zz'), MON)
    c = ws.colab(tmp_path, NOW, 'nba')
    assert c['done'] == ['訓練（重跑）'] and c['failed'] == ['訓練', '未重做完']
    folder = tmp_path / 'learning/dimension_checks/nba_daily/r1'
    put(folder / 'x.json', dict(label='甲', status='failed', job='nba-a', total=2))
    put(folder / 'y.json', dict(label='乙', status='failed', job='nba-c', total=2))
    assert ws.clues(tmp_path, 'nba')[1] == ['逐維度體檢要重做：乙']


def board(root, domain, tests, updated):
    base = dict(experiment='E', unit='場', note='', count=None, minimum=9)
    put(root / f'forward_tests/{domain}.json', dict(domain=domain, updated_at=updated.astimezone(timezone.utc).isoformat(),
                                                    tests=[{**base, 'key': str(i), **t} for i, t in enumerate(tests)]))


def test_forward_section_names_live_monitors_and_ready_tests(tmp_path):
    board(tmp_path, 'au', [dict(label='甲', status='ready', count=5, minimum=5), dict(label='乙撤回監察', status='collecting'),
                           dict(label='舊規則（撤回對照）', status='collecting'), dict(label='丙', status='stalled')], NOW)
    text, todo = ws.forward(tmp_path, 'au', NOW)
    assert todo == ['前向測試停咗或者出錯：丙', '夠數要判：甲（5/5）']
    assert '上咗線監察緊：乙撤回監察（未計到/9）' in text and not any('撤回對照' in x for x in text)
    assert '小時冇更新' in ws.forward(tmp_path, 'au', NOW + timedelta(days=3))[1][0]


def test_saturday_reruns_missing_days_with_current_data(tmp_path):
    for i in (0, 1, 3):
        run(tmp_path, MON + timedelta(days=i))
    run(tmp_path, MON + timedelta(days=5))
    sat = card(tmp_path, MON + timedelta(days=5))
    assert [t for t, _ in sat['sections']][:2] == ['補返NBA', '補返成個系統']
    assert any(x.startswith('NBA：') for x in sat['todo']) and not any(x.startswith('網球：') for x in sat['todo'])


def test_unresolved_problem_board_and_stale_backup_need_follow_up(tmp_path, monkeypatch):
    put(tmp_path / 'data_health/latest.json', health_doc(stale_jobs=[]))
    names = list(ws.shared('board_intake').BOARDS)
    row = dict(label='板', open=0, needs_kelvin=0, failed=0, errors=0)
    def save(hours=1, only=None, **change):
        put(tmp_path / 'self_repair/boards.json', dict(checked_at=(NOW - timedelta(hours=hours)).isoformat(),
                                                       boards={n: {**row, **(change if i == 0 else {})} for i, n in enumerate(names[:only])}))
        return ws.system_card(tmp_path, NOW)
    assert save()['ok'] is True
    assert save(only=1)['todo'] == ['問題板讀唔到']
    assert save(hours=30)['todo'] == save(errors=1)['todo'] == ['問題板未更新或者檢查出錯']
    save(open=2)
    monkeypatch.setattr(ws, 'backup', lambda now: (['過期'], True))
    assert ws.system_card(tmp_path, NOW)['todo'] == ['清返問題板未解決嘅項目', '異地備份要處理']


def test_message_always_fits_telegram_and_keeps_follow_ups():
    text = ws.message(dict(day='d', name='香港馬', todo=['跟進' * 90] * 30, sections=[[f's{i}', ['長' * 300] * 20] for i in range(9)]), 'd')
    assert len(text) <= 3500 and '要跟進' in text and text.endswith('評分冇改。')


@pytest.mark.parametrize('item,who', [
    (dict(id='dim-r2-20261224-form_line', title='香港馬維度深入查：賽績線', args={}), 'hkjc'),
    (dict(id='tabicl-r4-20261222', title='HKJC 表格大模型挑戰', args={}), 'hkjc'),
    (dict(id='bias-hkjc-20261223', title='高估搜尋', args=[]), 'hkjc'), (dict(id='dim-t1-x', title='y', args=dict(domain='tennis')), 'tennis'),
    (dict(id='x', title='香港同澳洲比較', args='壞'), None), (dict(id='smoke', args=dict(domain=['au'])), None), ([], None), (dict(), None)])
def test_job_domain_is_safe_and_never_guesses_between_two(item, who):
    assert ws.job_domain(item) == who


def test_queue_order_keeps_priority_then_prefers_todays_sport():
    job = lambda i, p=0, d='': dict(id=i, priority=p, args=dict(domain=d))      # noqa: E731
    jobs = [job('nba-x'), job('hkjc-z'), job('dim-t', -1, 'tennis'), job('au-u', 5), job('hkjc-a'), job('au-b')]
    order = lambda day: [j['id'] for j in sorted(jobs, key=lambda j: ws.queue_order(j, day))]      # noqa: E731
    assert order(MON) == ['au-u', 'hkjc-a', 'hkjc-z', 'au-b', 'nba-x', 'dim-t']
    assert order(MON + timedelta(days=2)) == ['au-u', 'nba-x', 'au-b', 'hkjc-a', 'hkjc-z', 'dim-t']
    assert order(MON + timedelta(days=6)) == ['au-u', 'au-b', 'hkjc-a', 'hkjc-z', 'nba-x', 'dim-t']


def test_settled_games_without_market_prices_are_missing_data_not_a_rest_day(tmp_path):
    ok = dict(ok=True)
    put(tmp_path / 'reviews/nba/2026-12-20.json', dict(summary=dict(legs=3290, devig_legs=0), reconciliation=ok))
    put(tmp_path / 'reviews/nba/2026-12-19.json', dict(summary=dict(legs=0, devig_legs=0), reconciliation=ok))
    gap, _, bad = ws.market(tmp_path, 'nba', MON)
    assert gap['now']['unscored'] == 1 and gap['now']['idle'] == 1 and bad == ['補返近 7 日唔完整嘅覆盤']


def test_equal_to_market_is_a_tie(tmp_path):
    review(tmp_path, '2026-12-20', .4, .4, 40)
    assert '打和' in ws.market(tmp_path, 'hkjc', MON)[1][0]


def test_broken_card_is_rebuilt_but_not_sent_again(tmp_path):
    put(ws.folder(tmp_path) / f'{MON}.json', {})
    _, sent = run(tmp_path, MON)
    assert sent == [] and card(tmp_path, MON)['notify'] == 'unknown' and card(tmp_path, MON)['sections']


def test_unreadable_card_is_an_error_not_a_reason_to_make_a_new_one(tmp_path, monkeypatch):
    run(tmp_path, MON)
    path, real = ws.folder(tmp_path) / f'{MON}.json', Path.read_text
    monkeypatch.setattr(Path, 'read_text', lambda p, *a, **k: (_ for _ in ()).throw(PermissionError()) if p == path else real(p, *a, **k))
    sent, alerts = [], []
    with pytest.raises(PermissionError):
        ws.step(tmp_path, lambda m: sent.append(m) or 'sent', lambda m: alerts.append(m) or 'sent', NOW)
    assert sent == [] and len(alerts) == 1


def test_todays_crash_still_sends_older_cards_and_expired_ones_stop(tmp_path, monkeypatch):
    run(tmp_path, MON, ok=False)
    monkeypatch.setattr(ws, 'domain_card', lambda *a: 1 / 0)
    sent = []
    with pytest.raises(ZeroDivisionError):
        ws.step(tmp_path, lambda m: sent.append(m) or 'sent', lambda m: 'sent', NOW + timedelta(days=1))
    assert '香港馬（2026-12-21' in sent[0] and card(tmp_path, MON)['notify'] == 'sent'
    path = ws.folder(tmp_path) / f'{MON}.json'
    put(path, {**card(tmp_path, MON), 'notify': 'pending'})
    with pytest.raises(ZeroDivisionError):
        ws.step(tmp_path, lambda _: 'sent', lambda _: 'sent', NOW + timedelta(days=13))
    assert card(tmp_path, MON)['notify'] == 'unknown'


def test_crash_is_reported_once_a_day_inside_the_lock(tmp_path, monkeypatch):
    monkeypatch.setattr(ws, '_step', lambda *a: 1 / 0)
    sent = []
    for ok in ('pending', 'unknown', 'sent'):
        with pytest.raises(ZeroDivisionError):
            ws.step(tmp_path, None, lambda m: sent.append(m) or ok, NOW)
    assert len(sent) == 2                        # 確定冇送到先再試；結果不明都當講過，唔再嗌


def test_a_stuck_notifier_is_killed_so_the_queue_can_start(tmp_path):
    code = ('import sys, time; sys.path.insert(0, sys.argv[1]); import weekly_scorecard as w, colab_queue\n'
            'w.TIME_LIMIT = 1; w.step = lambda *a: time.sleep(60); w.main()')
    p = subprocess.run([sys.executable, '-c', code, str(Path(ws.__file__).parent)], timeout=30,
                       env={**os.environ, 'WONGCHOI_CONTROL_STATE_ROOT': str(tmp_path)})
    assert p.returncode == -14
    wrapper = Path(ws.__file__).parents[1] / 'skills/central_wong_choi/scripts/run_colab_queue.sh'
    assert 'weekly_scorecard.py" || true' in wrapper.read_text()


def test_racing_gap_counts_only_races_with_market_prices_and_weights_by_runner(tmp_path):
    ok = dict(ok=True)
    day = lambda d, **s: put(tmp_path / f'reviews/au/2026-12-{d}.json', dict(summary=s, reconciliation=ok))      # noqa: E731
    day(20, races=60, market_races=50, market_horses=300, model_logloss_top3=.5, market_logloss_top3=.4)
    day(19, races=50, market_races=50, market_horses=100, model_logloss_top3=.4, market_logloss_top3=.4)
    gap, text, _ = ws.market(tmp_path, 'au', MON)
    assert gap['now']['n'] == 100 and gap['now']['gap'] == pytest.approx(.075) and '估算' not in text[0]
    day(18, races=20, model_logloss_top3=.4, market_logloss_top3=.4)          # 舊檔冇寫分母
    gap, text, _ = ws.market(tmp_path, 'au', MON)
    assert gap['now']['n'] == 120 and gap['now']['gap'] == pytest.approx(.05) and '數量係估算' in text[0]


def test_tennis_window_ends_two_days_ago_because_reviews_run_at_night(tmp_path):
    thu = MON + timedelta(days=3)
    one = lambda gap: dict(summary=dict(props=60, market_props=60, model_logloss=.5 + gap, market_logloss=.5), reconciliation=dict(ok=True))      # noqa: E731
    for d, gap in ((23, .9), (22, .1), (16, .1), (15, .2)):
        put(tmp_path / f'reviews/tennis/2026-12-{d}.json', one(gap))
    gap, text, _ = ws.market(tmp_path, 'tennis', thu)
    assert '12-16 至 12-22' in text[0] and gap['now']['gap'] == pytest.approx(.1) and gap['before']['gap'] == pytest.approx(.2)


def test_stopped_tests_say_why_and_only_finished_ones_failed(tmp_path):
    board(tmp_path, 'tennis', [dict(label='甲', status='stop', count=267, minimum=600, note='Kelvin 停'), dict(label='乙', status='stop', count=9, note='冇樣本'),
                               dict(label='丙', status='stop', count=9, verdict='REJECT', note='長說明'), dict(label='丁', status='stop', count=3, verdict='REJECT')], NOW)
    text = ws.forward(tmp_path, 'tennis', NOW)[0]
    assert {'已停止：甲（Kelvin 停）', '已停止：乙（冇樣本）', '夠數唔過：丙', '已停止：丁'} <= set(text)


def test_every_wording_of_live_monitor_is_listed(tmp_path):
    names = ['甲撤回監察', '乙上線退回監察：新對舊', '丙退回監察（延長）', '丁 rollback 監察：M3',      # 以下係真總板標籤
             '外隊馬香港標準計法（試上線）vs 舊換算 vs 全中性', '大幅增程返首本唔扣上線後 vs 照扣', '直路表現數字實驗性上線後 vs 冇',
             '英愛法往績馬近績質素分由官方讓磅分推算（×0.43，用戶接受嘅實驗性上線）', 'WinningTime 速度分延長判決（2,000 場）：上線版 vs 冇速度分',
             'MS2 上線後盈利：live MS2 對 shadow 舊 MS', '實力分用開波前最新評分・試上線', '練馬師剩餘表現表版本 shadow＋自動回退']
    paper = ['戊（撤回對照）', '跑馬地 V3 rollback 對照', '40–60% 模型機率殘差（紙上、未入分）', '己（未上線版）']
    board(tmp_path, 'nba', [dict(label=n, status='collecting') for n in names + paper], NOW)
    text = [x for x in ws.forward(tmp_path, 'nba', NOW)[0] if x.startswith('上咗線監察緊')]
    assert len(text) == len(names) and all(any(n in x for x in text) for n in names)


def test_unknown_delivery_is_not_repeated(tmp_path):
    out, sent = run(tmp_path, MON, ok='unknown')
    assert '結果不明' in out and len(sent) == 1 and card(tmp_path, MON)['notify'] == 'unknown'
    assert run(tmp_path, MON) == ('今日已出', [])


@pytest.mark.parametrize('error,state', [
    (None, 'sent'), (urllib.error.URLError(OSError(8, 'nodename')), 'pending'), (urllib.error.URLError(ConnectionRefusedError(61, 'refused')), 'pending'),
    (urllib.error.HTTPError('u', 429, 'slow', {}, None), 'pending'), (urllib.error.HTTPError('u', 502, 'bad', {}, None), 'unknown'),
    (TimeoutError('read'), 'unknown'), (ConnectionResetError(54, 'reset'), 'unknown'), (urllib.error.URLError(TimeoutError('timed out')), 'pending')],
    ids=['ok', 'dns', 'refused', '429', '502', 'read-timeout', 'reset', 'wrapped-timeout'])
def test_post_tries_once_and_only_retries_later_when_surely_unsent(tmp_path, monkeypatch, error, state):
    import colab_queue
    monkeypatch.setenv('WONGCHOI_CONTROL_STATE_ROOT', str(tmp_path))
    monkeypatch.setenv('TELEGRAM_BOT_TOKEN', 'x')
    monkeypatch.setenv('TELEGRAM_CHAT_ID', '1')
    monkeypatch.delenv('WC_TELEGRAM_DISABLE', raising=False)
    monkeypatch.syspath_prepend(str(Path(ws.__file__).parents[1] / 'skills/shared_racing/scripts'))
    import racing_telegram
    calls = []

    def fake(request, timeout):
        calls.append(1)
        if error:
            if isinstance(error, urllib.error.URLError) and isinstance(error.reason, OSError):
                error.reason._telegram_connect_failure = True
            raise error
        return io.BytesIO(b'{"ok": true}')
    monkeypatch.setattr(racing_telegram, '_open_post', fake)
    before = racing_telegram.NOTICE_SENDER, racing_telegram.SEND_ATTEMPTS
    assert ws.post('📋 近 7 日完成 3 張、失敗 0 張') == state and len(calls) == 1
    assert (racing_telegram.NOTICE_SENDER, racing_telegram.SEND_ATTEMPTS) == before
    from shared_wong_choi import notice_intake
    rows = [json.loads(x) for p in (tmp_path / 'notices').glob('*.jsonl') for x in p.read_text().splitlines()]
    assert [r['sender'] for r in rows] == [ws.CARD_SENDER]
    now = datetime.now(notice_intake.SYDNEY)
    assert notice_intake._rows(tmp_path, now) == ([], True)                          # 例行成績單唔入維修隊
    notice_intake.record('⚠️ 每週輪值成績單出唔到\n壞', sender='weekly_scorecard', status='sent')
    assert len(notice_intake._rows(tmp_path, datetime.now(notice_intake.SYDNEY))[0]) == 1      # 出卡失敗照入
    assert colab_queue


def locked(monkeypatch, *paths):
    real = Path.read_text
    monkeypatch.setattr(Path, 'read_text', lambda p, *a, **k: (_ for _ in ()).throw(PermissionError()) if p in paths else real(p, *a, **k))


def test_one_unreadable_card_does_not_block_the_others(tmp_path, monkeypatch):
    old, tue = MON - timedelta(days=20), MON + timedelta(days=1)
    put(ws.folder(tmp_path) / f'{old}.json', {})
    run(tmp_path, MON, ok=False)
    locked(monkeypatch, ws.folder(tmp_path) / f'{old}.json')
    assert '香港馬（2026-12-21' in run(tmp_path, tue)[1][0]  # 過期嗰張讀唔到仍補發舊卡
    assert '澳洲馬' in run(tmp_path, tue)[1][0]
    put(ws.folder(tmp_path) / f'{MON}.json', {**card(tmp_path, MON), 'notify': 'pending'})
    locked(monkeypatch, ws.folder(tmp_path) / f'{tue}.json')
    sent, alerts = [], []
    with pytest.raises(PermissionError):                            # 今日嗰張讀唔到：先補發舊嗰張，再報錯
        ws.step(tmp_path, lambda m: sent.append(m) or 'sent', lambda m: alerts.append(m) or 'sent', NOW + timedelta(days=1))
    assert len(sent) == len(alerts) == 1 and '香港馬（2026-12-21' in sent[0]


def test_saturday_lists_an_unreadable_card_without_redoing_it(tmp_path, monkeypatch):
    for i in range(5):
        run(tmp_path, MON + timedelta(days=i))
    locked(monkeypatch, ws.folder(tmp_path) / f'{MON}.json')
    made = ws.catchup_card(tmp_path, NOW + timedelta(days=5))
    assert made['ok'] is False and '香港馬成績單讀唔到' in made['todo'] and not any('補返' in title for title, _ in made['sections'])


def test_rebuild_interrupted_after_moving_the_broken_card_is_not_sent(tmp_path, monkeypatch):
    path, real = ws.folder(tmp_path) / f'{MON}.json', ws.atomic
    put(path, {})
    monkeypatch.setattr(ws, 'atomic', lambda p, o: (_ for _ in ()).throw(OSError('disk full')) if p == path else real(p, o))
    with pytest.raises(OSError):
        ws.step(tmp_path, lambda m: 1 / 0, lambda m: 'sent', NOW)
    monkeypatch.setattr(ws, 'atomic', real)
    assert not path.exists()
    assert run(tmp_path, MON)[1] == [] and card(tmp_path, MON)['notify'] == 'unknown'


def test_small_sample_still_says_the_count_is_estimated(tmp_path):
    put(tmp_path / 'reviews/hkjc/2026-12-20.json', dict(summary=dict(races=9, model_logloss_top3=.4, market_logloss_top3=.4), reconciliation=dict(ok=True)))
    assert '樣本太少（9 場，數量係估算）' in ws.market(tmp_path, 'hkjc', MON)[1][0]


def test_v3_card_monitor_is_listed_by_key(tmp_path):
    board(tmp_path, 'nba', [dict(key='featured_v3_points', label='精選 v3（得分緩衝 1.5）對 v2（0.5）整張卡', status='collecting', count=6, minimum=150)], NOW)
    assert any(x.startswith('上咗線監察緊：精選 v3') and '6/150' in x for x in ws.forward(tmp_path, 'nba', NOW)[0])


@pytest.mark.parametrize('stuck', [MON - timedelta(days=20), MON])
def test_a_card_that_cannot_be_written_does_not_block_the_others(tmp_path, monkeypatch, stuck):
    tue, wed = MON + timedelta(days=1), MON + timedelta(days=2)
    run(tmp_path, MON, ok=False)
    run(tmp_path, tue, ok=False)
    folder, real = ws.folder(tmp_path), ws.atomic
    put(folder / f'{stuck}.json', {**card(tmp_path, MON), 'day': str(stuck), 'notify': 'pending'})
    monkeypatch.setattr(ws, 'atomic', lambda p, o: (_ for _ in ()).throw(PermissionError()) if p == folder / f'{stuck}.json' else real(p, o))
    sent = []
    for _ in range(3):
        try:
            ws.step(tmp_path, lambda m: sent.append(m) or 'sent', lambda m: 'sent', NOW + timedelta(days=2))
        except PermissionError:
            assert stuck == MON                             # 期內嗰張寫唔到要報；過咗期嗰張唔使日日嗌
    assert card(tmp_path, tue)['notify'] == card(tmp_path, wed)['notify'] == 'sent'
    assert not any(f'（{stuck}' in m for m in sent)         # 寫唔到「發送中」就唔會發


@pytest.mark.parametrize('error,state', [('URLError: <urlopen error [Errno 2] nodename nor servname provided>', 'pending'),
                                         ('URLError: <urlopen error [Errno 8] nodename nor servname provided>', 'pending'),
                                         ('URLError: <urlopen error [Errno 4] Non-recoverable failure in name resolution>', 'pending'),
                                         ('URLError: <urlopen error [Errno 7] No address associated with hostname>', 'pending'),
                                         ('URLError: <urlopen error [Errno 32] Broken pipe>', 'unknown'),
                                         ('URLError: <urlopen error [Errno 49] Can\'t assign requested address>', 'pending'),
                                         ('URLError: <urlopen error [SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed>', 'pending'),
                                         ('URLError: <urlopen error _ssl.c:1112: The handshake operation timed out>', 'pending'),
                                         ('URLError: <urlopen error Remote end closed connection without response>', 'unknown'),
                                         ('URLError: <urlopen error [Errno -3] Temporary failure in name resolution>', 'pending'),
                                         ('URLError: <urlopen error [Errno 54] Connection reset by peer>', 'unknown'), ('TimeoutError: timed out', 'unknown')])
def test_dns_failure_is_retried_but_a_lost_reply_is_not(error, state):
    assert ('pending' if ws.UNSENT.search(error) else 'unknown') == state


def test_deeply_nested_card_is_treated_as_broken(tmp_path):
    path = ws.folder(tmp_path) / f'{MON}.json'
    path.parent.mkdir(parents=True)
    path.write_text('[' * 200000)
    assert ws.valid(path) is None and ws.read(path) is None
    assert run(tmp_path, MON + timedelta(days=1))[1]


def test_sent_card_uses_the_turn_even_if_recording_fails(tmp_path, monkeypatch):
    tue = MON + timedelta(days=1)
    run(tmp_path, MON, ok=False)
    run(tmp_path, tue, ok=False)
    real, stuck = ws.atomic, ws.folder(tmp_path) / f'{MON}.json'
    monkeypatch.setattr(ws, 'atomic', lambda p, o: (_ for _ in ()).throw(OSError()) if p == stuck and o['notify'] == 'sent' else real(p, o))
    sent = []
    with pytest.raises(OSError):
        ws.step(tmp_path, lambda m: sent.append(m) or 'sent', lambda m: 'sent', NOW + timedelta(days=1))
    assert len(sent) == 1 and card(tmp_path, MON)['notify'] == 'sending' and card(tmp_path, tue)['notify'] == 'pending'


@pytest.mark.parametrize('bad', ['"\\ud800"', '[' * 993 + ']' * 993])
def test_card_that_cannot_be_written_back_does_not_block_the_others(tmp_path, bad):
    tue = MON + timedelta(days=1)
    run(tmp_path, MON, ok=False)
    doc = json.dumps({**card(tmp_path, MON), 'day': str(tue), 'extra': 0})
    (ws.folder(tmp_path) / f'{tue}.json').write_text(doc.replace('"extra": 0', '"extra": ' + bad))
    for i in (1, 2):                                        # 壞卡重出一張（唔再發），下一轉照補發星期一嗰張
        sent = []
        ws.step(tmp_path, lambda m: sent.append(m) or 'sent', lambda m: 'sent', NOW + timedelta(days=i))
        if card(tmp_path, MON)['notify'] == 'sent':
            break
    assert card(tmp_path, MON)['notify'] == 'sent'


def test_damaged_warning_record_still_warns(tmp_path, monkeypatch):
    put(ws.folder(tmp_path) / '_warned.json', [1])
    monkeypatch.setattr(ws, 'domain_card', lambda *a: 1 / 0)
    alerts = []
    with pytest.raises(ZeroDivisionError):
        ws.step(tmp_path, lambda m: 'sent', lambda m: alerts.append(m) or 'sent', NOW)
    assert len(alerts) == 1


def test_damaged_backup_state_is_reported_not_raised(monkeypatch):
    import offsite_backup
    monkeypatch.setattr(offsite_backup, 'status', lambda now: (_ for _ in ()).throw(ValueError('bad date')))
    lines, bad = REAL_BACKUP(NOW)
    assert bad and '讀唔到' in lines[0]


@pytest.mark.parametrize('extra,shown,bad', [
    ({'drill_overdue': False}, '還原演練：通過', False),
    ({'drill_overdue': True}, '還原演練：通過（逾期，未按時演練）', True),
    ({'drill_overdue': None}, '還原演練：通過（有冇逾期未能核對）', True),
    ({}, '還原演練：通過（有冇逾期未能核對）', True),
])
def test_backup_reports_overdue_restore_drill(monkeypatch, extra, shown, bad):
    import offsite_backup
    s = {'configured': True, 'last_success': '2026-12-21T00:00:00+00:00', 'age_hours': 3.0, 'fresh': True,
         'last_drill_ok': True, **extra}
    monkeypatch.setattr(offsite_backup, 'status', lambda now: s)
    lines, problem = REAL_BACKUP(NOW)
    assert (lines[1], problem) == (shown, bad)


def test_review_saved_under_the_wrong_day_is_not_counted_twice(tmp_path):
    review(tmp_path, '2026-12-20', .45, .50, 10)
    wrong = json.loads((tmp_path / 'reviews/hkjc/2026-12-20.json').read_text())
    put(tmp_path / 'reviews/hkjc/2026-12-19.json', {**wrong, 'date': '2026-12-20'})
    r = ws.losses(tmp_path, 'hkjc', date(2026, 12, 14), date(2026, 12, 20))
    assert (r['days'], r['n'], r['unreadable']) == (1, 10, 1)


def test_being_killed_every_round_is_reported_instead_of_silent(tmp_path):
    code = ('import sys, time; from pathlib import Path; sys.path.insert(0, sys.argv[1]); import weekly_scorecard as w, colab_queue\n'
            'from datetime import datetime; from zoneinfo import ZoneInfo\n'
            'now = datetime(2026, 12, 21, 11, tzinfo=ZoneInfo("Australia/Sydney")); real = w.step\n'
            'w.TIME_LIMIT = 1; w.domain_card = lambda *a: time.sleep(30)\n'
            'w.step = lambda control, send, alert: real(control, send, alert, now)\n'
            'w.post_alert = lambda text: (Path(sys.argv[2]) / "alerts").open("a").write(text + "\\n---\\n") and "sent"\n'
            'w.main()')
    alerts = tmp_path / 'alerts'
    counts = []
    for _ in range(4):
        p = subprocess.run([sys.executable, '-c', code, str(Path(ws.__file__).parent), str(tmp_path)], timeout=30,
                           env={**os.environ, 'WONGCHOI_CONTROL_STATE_ROOT': str(tmp_path)})
        assert p.returncode == -14
        counts.append(alerts.read_text().count('---') if alerts.exists() else 0)
    assert counts == [0, 0, 1, 1]                    # 一次可能只係熄機；連續兩次先嗌，一日一次
    assert '未做完就停咗' in alerts.read_text()
    assert '香港馬' in run(tmp_path, MON)[1][0] and not (ws.folder(tmp_path) / '_unfinished.json').exists()
    assert run(tmp_path, MON) == ('今日已出', [])


def test_nesting_check_does_not_depend_on_the_python_version(tmp_path):
    run(tmp_path, MON, ok=False)
    path, deep = ws.folder(tmp_path) / f'{MON}.json', []
    for _ in range(30):
        deep = [deep]
    put(path, {**card(tmp_path, MON), 'extra': deep})
    assert ws.valid(path) is None


@pytest.mark.parametrize('field,value', [('date', '2026-12-19'), ('platform', 'au')])
def test_review_requires_correct_domain_and_date(tmp_path, field, value):
    review(tmp_path, '2026-12-20', .45, .50, 10)
    p = tmp_path / 'reviews/hkjc/2026-12-20.json'
    doc = json.loads(p.read_text())
    doc[field] = value
    p.write_text(json.dumps(doc))
    result = ws.losses(tmp_path, 'hkjc', date(2026, 12, 20), date(2026, 12, 20))
    assert result['n'] == 0 and result['unreadable'] == 1


def test_colab_duplicate_state_is_counted_once(tmp_path):
    for state in ('running', 'done'):
        put(tmp_path / f'colab_queue/{state}/same.json', {'id': 'same', 'title': 'same'}, NOW.date())
    c = ws.colab(tmp_path, NOW)
    assert c['done'] == ['same'] and c['jobs'] == []


def test_lock_open_failure_alerts(tmp_path, monkeypatch):
    original = Path.open
    def denied(path, *args, **kwargs):
        if path.name == '.lock':
            raise OSError('lock denied')
        return original(path, *args, **kwargs)
    monkeypatch.setattr(Path, 'open', denied)
    alerts = []
    with pytest.raises(OSError):
        ws.step(tmp_path, lambda x: 'sent', lambda x: alerts.append(x) or 'sent', NOW)
    assert alerts


def test_dashboard_template_displays_weekly_scorecards():
    template = Path(__file__).resolve().parents[3] / 'Horse_Racing_Dashboard/static_template.html'
    assert 'lb.weekly_scorecards' in template.read_text()


def test_future_dated_finished_job_not_in_recent_results(tmp_path):
    p = tmp_path / 'colab_queue/done/future.json'
    put(p, {'id': 'future', 'title': 'future'})
    t = NOW.timestamp() + 3600
    os.utime(p, (t, t))
    assert ws.colab(tmp_path, NOW)['done'] == []


def test_bad_pending_jobs_counted_without_breaking_card(tmp_path):
    for ident, changes in [('badpriority', {'priority': 'bad'}), ('badid', {'id': ['bad']}), ('badtitle', {'title': '\ud800'})]:
        doc = {'id': ident, 'title': ident, 'args': {}, 'priority': 0, 'est_cu': 1, 'charges': [], 'attempts': 0, 'max_attempts': 1, 'capacity_retries': 0}
        doc.update(changes)
        put(tmp_path / 'colab_queue/pending' / f'{ident}.json', doc)
    result = ws.colab(tmp_path, NOW)
    assert result['broken'] == 3 and result['jobs'] == []


def test_alert_when_warning_marker_cannot_be_written(tmp_path, monkeypatch):
    alerts = []
    monkeypatch.setattr(ws, 'atomic', lambda *a, **kw: (_ for _ in ()).throw(OSError('disk full')))
    with pytest.raises(OSError):
        ws.step(tmp_path, lambda _: 'sent', lambda text: alerts.append(text) or 'sent', NOW)
    assert len(alerts) == 1 and 'disk full' in alerts[0]


def test_colab_uses_finished_time_and_marks_legacy_estimate(tmp_path):
    path = tmp_path / 'colab_queue/done/one.json'
    put(path, {'id': 'one', 'title': 'old', 'finished_at': (NOW - timedelta(days=8)).timestamp()}, MON)
    put(tmp_path / 'colab_queue/done/two.json', {'id': 'two', 'title': 'legacy'}, MON)
    c = ws.colab(tmp_path, NOW)
    assert c['done'] == ['legacy'] and c['estimated'] is True


def test_offline_all_day_then_first_reconnected_tick_sends_that_days_card(tmp_path):
    for hour in (10, 14, 20, 23):
        run(tmp_path, MON, hour=hour, ok=False)
    _, sent = run(tmp_path, MON, hour=23)
    assert len(sent) == 1 and '香港馬' in sent[0]
    assert card(tmp_path, MON)['notify'] == 'sent'


def test_offline_all_day_then_next_day_first_tick_sends_missed_card(tmp_path):
    for hour in (10, 14, 20, 23):
        run(tmp_path, MON, hour=hour, ok=False)
    _, sent = run(tmp_path, MON + timedelta(days=1))
    assert len(sent) == 1 and '香港馬（2026-12-21 嗰張，遲咗送到）' in sent[0]


@pytest.mark.parametrize('failed', ['dimension_daily.py', 'weekly_scorecard.py', 'both'])
def test_wrapper_runs_queue_when_daily_steps_fail(tmp_path, failed):
    wrapper = Path(ws.__file__).parents[1] / 'skills/central_wong_choi/scripts/run_colab_queue.sh'
    lines = wrapper.read_text().splitlines()
    stages = [line for line in lines if any(name in line for name in ('dimension_daily.py"', 'weekly_scorecard.py"', 'colab_queue.py" tick'))]
    assert len(stages) == 3
    fake = tmp_path / 'python'
    fake.write_text('#!/bin/sh\nprintf "%s\\n" "${1##*/}" >> "$CALLS"\ncase "$FAIL:${1##*/}" in\n  both:dimension_daily.py|both:weekly_scorecard.py|dimension_daily.py:dimension_daily.py|weekly_scorecard.py:weekly_scorecard.py) exit 1;;\nesac\n')
    fake.chmod(0o755)
    calls = tmp_path / 'calls'
    result = subprocess.run(['/bin/zsh', '-eu', '-c', '\n'.join(stages)], env={**os.environ, 'PY': str(fake), 'PROJECT_ROOT': str(tmp_path), 'CALLS': str(calls), 'FAIL': failed}, capture_output=True, text=True)
    assert result.returncode == 0
    assert calls.read_text().splitlines() == ['dimension_daily.py', 'weekly_scorecard.py', 'colab_queue.py']


def test_estimate_label_only_applies_to_selected_domain_and_catchup(tmp_path):
    put(tmp_path / 'colab_queue/done/au-old.json', {'id': 'au-old', 'title': 'AU old'}, MON)
    put(tmp_path / 'colab_queue/done/hkjc-new.json', {'id': 'hkjc-new', 'title': 'HKJC new', 'finished_at': NOW.timestamp()})
    put(tmp_path / 'colab_queue/failed/au-failed.json', {'id': 'au-failed', 'title': 'AU failed'}, MON)
    assert not ws.colab(tmp_path, NOW, 'hkjc')['estimated']
    assert '舊紀錄時間估算' in lines(ws.catchup_card(tmp_path, NOW), '近 7 日失敗')[0]


def test_overnight_pending_delivered_before_start(tmp_path):
    run(tmp_path, MON, ok=False)
    _, sent = run(tmp_path, MON + timedelta(days=1), hour=1)
    assert len(sent) == 1 and '2026-12-21' in sent[0]


def test_failed_day_rebuilt_after_recovery(tmp_path, monkeypatch):
    original = ws.domain_card
    monkeypatch.setattr(ws, 'domain_card', lambda *a: (_ for _ in ()).throw(RuntimeError('offline')))
    for hour in (10, 14, 20, 23):
        with pytest.raises(RuntimeError):
            ws.step(tmp_path, lambda _: 'pending', lambda _: 'pending', NOW.replace(hour=hour))
    monkeypatch.setattr(ws, 'domain_card', original)
    sent = []
    ws.step(tmp_path, lambda text: sent.append(text) or 'sent', lambda _: 'sent', NOW.replace(hour=1) + timedelta(days=1))
    assert card(tmp_path, MON)['notify'] == 'sent'
    assert len(sent) == 1 and '補建' in sent[0] and '2026-12-22' in sent[0]


def test_failed_alert_retries_after_card_recovers(tmp_path, monkeypatch):
    original = ws.domain_card
    monkeypatch.setattr(ws, 'domain_card', lambda *a: (_ for _ in ()).throw(RuntimeError('offline')))
    with pytest.raises(RuntimeError):
        ws.step(tmp_path, lambda _: 'pending', lambda _: 'pending', NOW)
    monkeypatch.setattr(ws, 'domain_card', original)
    alerts = []
    ws.step(tmp_path, lambda _: 'sent', lambda text: alerts.append(text) or 'sent', NOW + timedelta(days=1))
    assert len(alerts) == 1 and 'offline' in alerts[0]


def test_two_failed_days_are_both_recorded_and_rebuilt(tmp_path, monkeypatch):
    def fail(*args):
        raise RuntimeError('offline')
    original = ws.domain_card
    monkeypatch.setattr(ws, 'domain_card', fail)
    for day in (NOW, NOW + timedelta(days=1)):
        with pytest.raises(RuntimeError):
            ws.step(tmp_path, lambda _: 'sent', lambda _: 'pending', day)
    assert (ws.folder(tmp_path) / f'{(NOW + timedelta(days=1)).date()}.missing').exists()
    monkeypatch.setattr(ws, 'domain_card', original)
    sent = []
    for hour in (1, 2):
        ws.step(tmp_path, lambda t: sent.append(t) or 'sent', lambda _: 'sent', (NOW + timedelta(days=2)).replace(hour=hour))
    assert card(tmp_path, MON)['notify'] == 'sent'
    assert card(tmp_path, MON + timedelta(days=1))['notify'] == 'sent'
    assert '2026-12-21' in sent[0] and '2026-12-22' in sent[1]


def test_rebuilt_message_includes_scheduled_date():
    c = dict(day='2026-12-21', name='香港馬', generated_at='2026-12-23T01:00:00+11:00', rebuilt=True, todo=[], sections=[])
    assert '2026-12-21' in ws.message(c, '2026-12-23')


def test_tcp_connect_timeout_is_retryable_but_read_timeout_is_unknown(tmp_path, monkeypatch):
    """喺 HTTP 層注入：3.12 會先觸發網絡隔離檢查，喺 socket 注入試唔到真正嘅逾時分類。"""
    import http.client
    monkeypatch.setenv('WONGCHOI_CONTROL_STATE_ROOT', str(tmp_path))
    monkeypatch.setenv('TELEGRAM_BOT_TOKEN', 'x')
    monkeypatch.setenv('TELEGRAM_CHAT_ID', '1')
    monkeypatch.delenv('WC_TELEGRAM_DISABLE', raising=False)
    calls = []
    def fail(self):
        calls.append(1)
        raise TimeoutError('timed out')
    monkeypatch.setattr(http.client.HTTPSConnection, 'connect', fail)
    assert ws.post('test') == 'pending' and calls


def test_saturday_rebuilt_next_week_uses_original_week(tmp_path):
    for i in range(5):
        run(tmp_path, MON + timedelta(days=i))
    scheduled = MON + timedelta(days=5)
    rebuilt = ws.catchup_card(tmp_path, NOW + timedelta(days=7), scheduled)
    assert not any(title.startswith('補返') for title, _ in rebuilt['sections'])


def test_same_day_first_recovery_round_builds_and_sends(tmp_path, monkeypatch):
    original = ws.domain_card
    monkeypatch.setattr(ws, 'domain_card', lambda *args: (_ for _ in ()).throw(RuntimeError('offline')))
    for hour in (10, 14, 20):
        with pytest.raises(RuntimeError):
            ws.step(tmp_path, lambda _: 'pending', lambda _: 'pending', NOW.replace(hour=hour))
    monkeypatch.setattr(ws, 'domain_card', original)
    sent = []
    ws.step(tmp_path, lambda text: sent.append(text) or 'sent', lambda _: 'sent', NOW.replace(hour=23))
    assert len(sent) == 1 and card(tmp_path, MON)['notify'] == 'sent'
    ws.step(tmp_path, lambda text: sent.append(text) or 'sent', lambda _: 'sent', NOW.replace(hour=23, minute=30))
    assert len(sent) == 1


def test_failed_old_card_does_not_block_next_missing_day(tmp_path, monkeypatch):
    home = ws.folder(tmp_path)
    for d in (MON, MON + timedelta(days=1)):
        put(home / f'{d}.missing', {'day': str(d)})
    original = ws.domain_card
    def build(control, who, now):
        if who == ws.focus(MON):
            raise RuntimeError('one domain broken')
        return original(control, who, now)
    monkeypatch.setattr(ws, 'domain_card', build)
    sent = []
    with pytest.raises(RuntimeError):
        ws.step(tmp_path, lambda text: sent.append(text) or 'sent', lambda _: 'sent', (NOW + timedelta(days=2)).replace(hour=1))
    assert (home / f'{MON}.missing').exists()
    assert card(tmp_path, MON + timedelta(days=1))['notify'] == 'sent'
    assert len(sent) == 1


def test_socket_connect_timeout_retries_but_read_timeout_is_unknown(tmp_path, monkeypatch):
    import socket
    sys.path.insert(0, str(Path(ws.__file__).resolve().parents[1] / 'skills/shared_racing/scripts'))
    import racing_telegram as telegram
    monkeypatch.setenv('WONGCHOI_CONTROL_STATE_ROOT', str(tmp_path))
    monkeypatch.setenv('TELEGRAM_BOT_TOKEN', 'x')
    monkeypatch.setenv('TELEGRAM_CHAT_ID', '1')
    monkeypatch.delenv('WC_TELEGRAM_DISABLE', raising=False)
    def connect(*args, **kwargs):
        error = socket.timeout('timed out')
        error._telegram_connect_failure = True
        raise urllib.error.URLError(error)
    monkeypatch.setattr(telegram, '_open_post', connect)
    assert ws.post('test') == 'pending'
    def read(*args, **kwargs):
        raise socket.timeout('timed out')
    monkeypatch.setattr(telegram, '_open_post', read)
    assert ws.post('test') == 'unknown'


def test_saturday_card_survives_one_broken_domain(tmp_path, monkeypatch):
    original = ws.domain_card
    def build(control, who, now):
        if who == 'hkjc':
            raise RuntimeError('broken')
        return original(control, who, now)
    monkeypatch.setattr(ws, 'domain_card', build)
    made = ws.catchup_card(tmp_path, NOW + timedelta(days=5), MON + timedelta(days=5))
    titles = [title for title, _ in made['sections']]
    assert f"補返{ws.NAMES['hkjc']}" not in titles and f"補返{ws.NAMES['au']}" in titles
    assert any(ws.NAMES['hkjc'] in x and '出唔到' in x for x in made['todo']) and not made['ok']


def test_unknown_arguments_never_run_the_real_thing(monkeypatch, capsys):
    monkeypatch.setattr(ws, 'step', lambda *a: pytest.fail('真跑咗'))
    assert ws.main(['--help']) == 0 and ws.main(['--dry-run']) == 2


def test_reply_network_down_is_unknown(tmp_path, monkeypatch):
    import errno
    import urllib.error
    import racing_telegram as telegram
    monkeypatch.setenv('WONGCHOI_CONTROL_STATE_ROOT', str(tmp_path))
    monkeypatch.setenv('TELEGRAM_BOT_TOKEN', 'x')
    monkeypatch.setenv('TELEGRAM_CHAT_ID', '1')
    monkeypatch.delenv('WC_TELEGRAM_DISABLE', raising=False)
    def lost_reply(*args, **kwargs):
        raise urllib.error.URLError(OSError(errno.ENETDOWN, 'network down'))
    monkeypatch.setattr(telegram, '_open_post', lost_reply)
    assert ws.post('test') == 'unknown'
