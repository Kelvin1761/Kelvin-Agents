import json
import os
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import weekly_scorecard as ws

MON = date(2026, 12, 21)


def put(path, doc, day=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc))
    if day:
        t = datetime(day.year, day.month, day.day, 12).timestamp()
        os.utime(path, (t, t))


def run(root, day, hour=11, ok=True):
    sent = []
    out = ws.step(root, lambda m: sent.append(m) or ok, datetime(day.year, day.month, day.day, hour))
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
    assert '未發到' in out and len(sent) == 1 and not card(tmp_path, MON)['notified']
    again, sent2 = run(tmp_path, MON)
    assert '已出' in again and sent2 == sent and card(tmp_path, MON)['notified']
    assert run(tmp_path, MON) == ('今日已出', [])


def test_every_card_survives_empty_and_broken_files_without_claiming_ok(tmp_path):
    for day in range(5):
        run(tmp_path, MON + timedelta(days=day))
        assert card(tmp_path, MON + timedelta(days=day))['ok'] is False
    assert lines(card(tmp_path, MON), '資料健康') == ['資料健康讀唔到']
    broken = tmp_path / 'b'
    for name in ('data_health/latest.json', 'self_repair/boards.json', 'offsite_backup_state.json', 'forward_tests/hkjc.json', 'reviews/hkjc/2026-12-20.json',
                 'colab_queue/pending/x.json', 'learning/dimension_checks/hkjc_daily/r1/a.json'):
        put(broken / name, [])
    for day in range(6):
        run(broken, MON + timedelta(days=day))
    assert '1 日覆盤讀唔到，冇計入' in lines(card(broken, MON), '同市場差距')


def test_health_must_be_today_and_only_lists_that_sport(tmp_path):
    doc = dict(date=MON.isoformat(), sources=[dict(domain='hkjc', source='甲', status='ok'), dict(domain='tennis', source='乙', status='dead')],
               stale_jobs=[dict(label='au-x', message='壞')])
    put(tmp_path / 'data_health/latest.json', doc)
    assert ws.health(tmp_path, 'hkjc', MON) == (True, [])
    assert ws.health(tmp_path, 'tennis', MON) == (False, ['乙：停咗'])
    assert ws.health(tmp_path, 'au', MON) == (False, ['排程 au-x：壞'])
    ok, stale = ws.health(tmp_path, 'hkjc', MON + timedelta(days=1))
    assert not ok and '今日未更新' in stale[0]


def review(root, day, model, market, races, sub='reviews/hkjc'):
    put(root / sub / f'{day}.json', dict(summary=dict(races=races, model_logloss_top3=model, market_logloss_top3=market)))


def test_market_gap_is_weighted_windows_do_not_overlap_and_archive_counts_once(tmp_path):
    review(tmp_path, '2026-12-14', .50, .40, 10)       # 近 7 日第一日
    review(tmp_path, '2026-12-20', .40, .40, 30)       # 近 7 日最後一日
    review(tmp_path, '2026-12-20', .90, .10, 30, 'reviews/_archive/hkjc/2026-12')      # 重複：原目錄為準
    review(tmp_path, '2026-12-13', .45, .50, 20, 'reviews/_archive/hkjc/2026-12')      # 之前 28 日
    review(tmp_path, '2026-12-21', .99, .10, 50)       # 今日未完，唔計
    review(tmp_path, '2026-12-16', None, None, 0)      # 冇賽事
    (tmp_path / 'reviews/hkjc/2026-12-17.ai.json').write_text('{}')
    gap, text = ws.market(tmp_path, 'hkjc', MON)
    assert gap['now']['gap'] == pytest.approx(.025) and gap['now']['n'] == 40 and gap['now']['days'] == 2
    assert gap['before']['gap'] == pytest.approx(-.05) and gap['before']['n'] == 20
    assert text[0].startswith('近 7 日：輸市場 0.0250') and text[1].startswith('之前 28 日：贏市場 0.0500') and len(text) == 2


def test_small_samples_never_report_a_direction(tmp_path):
    review(tmp_path, '2026-12-20', .40, .50, 9)
    assert '樣本太少' in ws.market(tmp_path, 'hkjc', MON)[1][0]


def test_failed_job_that_later_succeeded_is_not_listed_and_old_jobs_drop_out(tmp_path):
    q = tmp_path / 'colab_queue'
    put(q / 'failed/nba-a.json', dict(id='nba-a', title='訓練'), MON)
    put(q / 'done/nba-b.json', dict(id='nba-b', title='訓練'), MON)
    put(q / 'failed/nba-c.json', dict(id='nba-c', title='對手'), MON)
    put(q / 'failed/nba-d.json', dict(id='nba-d', title='舊嘢'), MON - timedelta(days=20))
    assert ws.finished(tmp_path, MON, 'nba') == dict(done=['訓練'], failed=['對手'])


def test_forward_section_names_live_monitors_and_ready_tests(tmp_path):
    put(tmp_path / 'forward_tests/au.json', dict(tests=[
        dict(label='甲', status='ready', count=5, minimum=5), dict(label='乙撤回監察', status='collecting', count=None, minimum=9),
        dict(label='丙', status='stalled')]))
    text, wait = ws.forward(tmp_path, 'au')
    assert wait == ['甲（5/5）'] and '上咗線監察緊：乙撤回監察（未計到/9）' in text and '停咗或者出錯：丙' in text


def test_saturday_lists_missing_cards(tmp_path):
    for i in (0, 1, 3):
        run(tmp_path, MON + timedelta(days=i))
    run(tmp_path, MON + timedelta(days=5))
    assert card(tmp_path, MON + timedelta(days=5))['todo'] == ['補返未出嘅成績單：NBA、成個系統']


def test_queue_order_keeps_priority_then_prefers_todays_sport():
    job = lambda i, p=0, d='': dict(id=i, priority=p, args=dict(domain=d))      # noqa: E731
    jobs = [job('nba-x'), job('hkjc-z'), job('dim-t', -1, 'tennis'), job('au-u', 5), job('hkjc-a'), job('au-b')]
    order = lambda day: [j['id'] for j in sorted(jobs, key=lambda j: ws.queue_order(j, day))]      # noqa: E731
    assert order(MON) == ['au-u', 'hkjc-a', 'hkjc-z', 'au-b', 'nba-x', 'dim-t']
    assert order(MON + timedelta(days=2)) == ['au-u', 'nba-x', 'au-b', 'hkjc-a', 'hkjc-z', 'dim-t']
    assert order(MON + timedelta(days=6)) == ['au-u', 'au-b', 'hkjc-a', 'hkjc-z', 'nba-x', 'dim-t']


def test_main_reports_a_crash_once_a_day_and_never_raises(tmp_path, monkeypatch):
    import colab_queue
    sent = []
    monkeypatch.setenv('WONGCHOI_CONTROL_STATE_ROOT', str(tmp_path))
    monkeypatch.setattr(colab_queue, 'notify', lambda m: sent.append(m) or True)
    monkeypatch.setattr(ws, 'step', lambda *a: 1 / 0)
    assert ws.main() == 1 and ws.main() == 1 and len(sent) == 1
