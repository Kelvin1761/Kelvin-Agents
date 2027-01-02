import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from au_refund_pick import evaluation, pick, summarise


def test_pick_boundaries():
    assert pick({})['reason'] == 'no_prices'
    assert pick({1: 2, 2: 3, 3: 4, 4: 5})['reason'] == 'fewer_than_five_runners'
    assert pick({1: 2, 2: 2, 3: 4, 4: 5, 5: 6})['reason'] == 'joint_favourite'
    assert pick({1: 4, 2: 5, 3: 6, 4: 7, 5: 8})['reason'] == 'price_not_below_four'
    assert pick({1: 2, 2: None, 3: 4, 4: 5, 5: 6})['reason'] == 'missing_price'
    assert pick({1: 3.99, 2: 4, 3: 5, 4: 6, 5: 7})['horse_number'] == '1'


def test_outcome_roi_and_exclusions():
    rows = [dict(day='2026-12-22', result=r, price=3, actual_runners=8) for r in
            ('win', 'second', 'third', 'loss', 'pending', 'void')]
    report = summarise(rows)
    assert (report['bets'], report['pending'], report['void']) == (4, 1, 1)
    assert report['metrics']['ordinary']['roi'] == -0.25
    assert abs(report['metrics']['actual_refund']['roi'] - 0.1) < 1e-9
    small = summarise([dict(day='2026-12-22', result='third', price=3, actual_runners=7)])
    assert small['metrics']['actual_refund']['roi'] == -1
    assert small['by_field']['under_8']['bets'] == 1


def test_freeze_once():
    rows = [dict(day=f'{day:02}', result='win', price=2, actual_runners=8) for day in range(30) for _ in range(34)]
    first = evaluation(rows)
    assert first['verdict'] == 'PASS'
    assert first['bets'] == 1020
    assert evaluation([], first) is first
    assert evaluation(rows[:999]) is None


ITEM = {'horse_number': '1', 'price': 2.5, 'sealed_at': '2026-12-22T10:31:00+11:00', 'price_captured_at': '2026-12-22T10:00:00+11:00',
        'race_start': '2026-12-22T12:00:00+11:00'}


def _settle(tmp_path, body, *, scratched=(), abandoned=(), start='2026-12-22T12:00:00+11:00', today=None, item=ITEM):
    import json
    from datetime import date, datetime
    from au_refund_pick import settle_meeting
    folder = tmp_path / '2026-12-22 Example Race 1-1'
    folder.mkdir(exist_ok=True)
    (folder / 'AU_Refund_Pick.json').write_text(json.dumps({'races': {'1': item}}))
    (folder / 'Race_Start_Times.json').write_text(json.dumps({'races': {'1': int(datetime.fromisoformat(start).timestamp())}, 'abandoned': list(abandoned)}))
    (folder / 'Odds.json').write_text(json.dumps({'snapshots': [{'captured_at': '2026-12-22T11:00:00', 'field': {'1': {'scratched': list(scratched)}}}]}))
    if body:
        (folder / 'Race_Results_Reflector.md').write_text('## Race 1\n' + body)
    return settle_meeting(folder, today=today or date(2026, 12, 23))['rows'][0]


def test_settlement_outcomes(tmp_path):
    import pytest
    from datetime import date
    order = lambda *nums: ''.join(f'{i}{("st", "nd", "rd")[i - 1] if i < 4 else "th"}: #{n} X\n' for i, n in enumerate(nums, 1))
    assert _settle(tmp_path, '5th: #5 X\n')['result'] == 'pending'
    assert _settle(tmp_path, '', today=date(2027, 1, 10))['result'] == 'excluded'
    row = _settle(tmp_path, order(2, 3, 1, 4, 5, 6, 7), scratched=[8])          # 8 匹退一匹：跑第三只輸
    assert (row['result'], row['actual_runners']) == ('third', 7)
    assert _settle(tmp_path, order(2, 1, 3, 4), scratched=[5])['result'] == 'second'
    assert _settle(tmp_path, order(2, 3, 4, 5), scratched=[1])['result'] == 'void'
    assert _settle(tmp_path, order(2, 3, 4, 5))['result'] == 'loss'            # 冇名次又冇退出證據 = 保守當輸
    assert _settle(tmp_path, '1st=: #1 A\n1st=: #2 B\n3rd: #3 C\n')['result'] == 'excluded'
    assert _settle(tmp_path, '5th: #5 X\n')['result'] == 'pending'             # 未抽齊
    assert _settle(tmp_path, '5th: #5 X\n', today=date(2027, 1, 10))['result'] == 'excluded'
    assert _settle(tmp_path, order(2, 3, 1, 4, 5) + '6th: #? Y\n7th: #7 Z\n')['result'] == 'pending'   # 欠馬號唔可以少計匹數
    assert _settle(tmp_path, order(2, 3, 1, 4) + '6th: #6 Y\n')['result'] == 'pending'
    level = _settle(tmp_path, order(2, 3, 1) + '4th=: #4 X\n4th=: #5 Y\n6th: #6 Z\n')
    assert (level['result'], level['actual_runners']) == ('third', 6)          # 第四名並列係完整賽果
    assert _settle(tmp_path, order(1, 2, 3), abandoned=['1'])['result'] == 'void'
    import au_timetable_evidence
    with pytest.MonkeyPatch.context() as patch:                                # 夜班另存嘅中途取消證據一樣退返
        patch.setattr(au_timetable_evidence, 'confirmed_abandoned', lambda folder, now: {1})
        assert _settle(tmp_path, '5th: #5 X\n')['result'] == 'void'
        patch.setattr(au_timetable_evidence, 'confirmed_abandoned', lambda folder, now: {2})
        assert _settle(tmp_path, '5th: #5 X\n')['result'] == 'pending'
    assert _settle(tmp_path, order(1, 2, 3), start='2026-12-22T10:20:00+11:00')['result'] == 'excluded'
    with pytest.raises(ValueError):
        _settle(tmp_path, order(1, 2, 3), item=dict(ITEM, price=99))


def test_verdict_waits_for_pending_and_ignores_float_noise():
    rows = [dict(day=f'{d:02}', result=r, price=1.9, actual_runners=8) for d in range(30) for _ in range(9) for r in ('win', 'second', 'second', 'third')]
    assert evaluation(rows)['verdict'] == '未分到'
    assert evaluation(rows + [dict(day='03', result='pending', price=2)]) is None


def test_public_verdict_survives_a_new_checkout(tmp_path):
    import json
    from datetime import date
    from au_refund_pick import update
    public = tmp_path / 'public.json'
    public.write_text(json.dumps({'evaluation': {'verdict': 'STOP'}}))
    update(tmp_path / 'none', tmp_path / 'none', tmp_path / 'work', date(2026, 12, 22), public=public)
    assert json.loads(public.read_text())['evaluation'] == {'verdict': 'STOP'}


def test_archive_duplicate_counted_once(tmp_path):
    import json
    from datetime import date
    from au_refund_pick import update

    root = tmp_path / 'data'
    archive = root / 'Archive'
    name = '2026-12-22 Example Race 1-1'
    for folder in (root / name, archive / name):
        folder.mkdir(parents=True)
        (folder / 'AU_Refund_Pick.json').write_text(json.dumps({'races': {'1': {
            'horse_number': '1', 'price': 3, 'sealed_at': '2026-12-22T10:31:00+11:00', 'price_captured_at': '2026-12-22T10:00:00+11:00', 'race_start': '2026-12-22T12:00:00+11:00', 'active_numbers': ['1', '2', '3', '4', '5']}}}))
        (folder / 'Race_Start_Times.json').write_text('{}')
        (folder / 'Race_Results_Reflector.md').write_text('## Race 1\n1st: #1 A\n2nd: #2 B\n3rd: #3 C\n4th: #4 D\n5th: #5 E\n')
    report = update(root, archive, tmp_path / 'work', date(2026, 12, 22))
    assert report['bets'] == 1
    assert report['metrics']['ordinary']['roi'] == 2


def test_preview_alone_never_enters_forward_status(tmp_path):
    import json
    from datetime import date
    from au_refund_pick import update

    root = tmp_path / 'data'
    meeting = root / '2026-12-22 Example Race 1-1'
    meeting.mkdir(parents=True)
    (meeting / 'AU_Refund_Pick_Preview.json').write_text(json.dumps({
        'races': {'1': {'horse_number': '1', 'price': 2.5}}
    }))
    report = update(root, root / 'Archive', tmp_path / 'work', date(2026, 12, 22))
    assert report['bets'] == 0
    assert report['pending'] == 0
    assert report['ready'] is False
    assert not (meeting / 'AU_Refund_Pick_Settlement.json').exists()






def _live_meeting(tmp_path):
    import json
    from datetime import datetime
    folder = tmp_path / '2026-12-22 Example Race 1-2'
    folder.mkdir(parents=True)
    epoch = int(datetime.fromisoformat('2026-12-22T12:00:00+11:00').timestamp())
    (folder / 'Race_Start_Times.json').write_text(json.dumps({'races': {'1': epoch, '2': epoch + 1800, '3': epoch}, 'abandoned': ['3']}))
    quotes = {str(n): {'Sportsbet-FixedWin': 1.5 + n} for n in range(1, 9)}
    snap = {'captured_at': '2026-12-22T00:10:00+11:00', 'races': {'1': quotes, '2': quotes, '3': quotes},
            'field': {'1': {'runners': list(range(1, 9)), 'scratched': []}, '2': {'runners': list(range(1, 9)), 'scratched': [1]}}}
    (folder / 'Odds.json').write_text(json.dumps({'snapshots': [snap]}))
    return folder, snap


def test_preview_then_seal_is_immutable_and_never_after_jump(tmp_path):
    import json
    from datetime import datetime
    from au_refund_pick import run_for_meeting
    folder, snap = _live_meeting(tmp_path)
    at = lambda t: datetime.fromisoformat(f'2026-12-22T{t}+11:00')
    run_for_meeting(folder, at('09:00:00'), clock=lambda: at('09:00:00'))
    assert not (folder / 'AU_Refund_Pick.json').exists()
    assert json.loads((folder / 'AU_Refund_Pick_Preview.json').read_text())['races']['1']['price'] == 2.5
    run_for_meeting(folder, at('10:31:00'), clock=lambda: at('10:31:00'))
    sealed = (folder / 'AU_Refund_Pick.json').read_text()
    races = json.loads(sealed)['races']
    assert set(races) == {'1', '2'} and races['2']['horse_number'] == '2' and races['2']['runners'] == 7
    (folder / 'AU_Refund_Pick.json').unlink()
    scr = dict(snap, captured_at='2026-12-22T10:45:00+11:00', field={'1': {'runners': list(range(1, 9)), 'scratched': [1]}})
    (folder / 'Odds.json').write_text(json.dumps({'snapshots': [snap, scr]}))
    run_for_meeting(folder, at('10:50:00'), clock=lambda: at('10:50:00'))
    assert json.loads((folder / 'AU_Refund_Pick.json').read_text())['races']['1']['horse_number'] == '1'   # 截止後退出唔換馬
    sealed = (folder / 'AU_Refund_Pick.json').read_text()
    late = dict(snap, captured_at='2026-12-22T11:00:00+11:00', races={'1': {'5': {'Sportsbet-FixedWin': 1.2}}, '2': {}})
    (folder / 'Odds.json').write_text(json.dumps({'snapshots': [snap, late]}))
    run_for_meeting(folder, at('11:05:00'), clock=lambda: at('11:05:00'))
    assert (folder / 'AU_Refund_Pick.json').read_text() == sealed
    (folder / 'AU_Refund_Pick.json').unlink()
    run_for_meeting(folder, at('12:10:00'), clock=lambda: at('12:10:00'))
    assert set(json.loads((folder / 'AU_Refund_Pick.json').read_text())['races']) == {'2'}


def test_run_all_isolates_a_broken_meeting(tmp_path):
    from datetime import datetime
    from au_refund_pick import run_all
    folder, _ = _live_meeting(tmp_path)
    bad = tmp_path / '2026-12-22 Broken Race 1-2'
    bad.mkdir()
    (bad / 'Odds.json').write_text('{')
    (bad / 'Race_Start_Times.json').write_text('{}')
    report = run_all(tmp_path, datetime.fromisoformat('2026-12-22T09:00:00+11:00'))
    assert report['meetings'] == 1 and len(report['errors']) == 1


def test_publish_when_only_the_refund_section_changed(tmp_path, monkeypatch):
    import json
    import au_daily_schedule as schedule
    import wongchoi_paths
    from Horse_Racing_Dashboard.backend.services.au_refund_export import build
    from datetime import datetime, timedelta
    day = (datetime.now(schedule.ZoneInfo('Australia/Sydney')) + timedelta(days=1)).date().isoformat()
    folder = tmp_path / f'{day} Example Race 1-1'
    folder.mkdir()
    (folder / 'Race_Start_Times.json').write_text(json.dumps({'races': {'1': 4102444800}}))
    monkeypatch.setattr(schedule, 'AU_RACING', tmp_path)
    monkeypatch.setattr(wongchoi_paths, 'control_state_root', lambda: tmp_path)
    live = tmp_path / 'live.json'
    live.write_text(json.dumps({'au_refund': build(tmp_path, tmp_path / 'x', tier=lambda v: 'metro')}))
    assert schedule._refund_changed(live) is False
    (folder / 'AU_Refund_Pick.json').write_text(json.dumps({'races': {'1': dict(ITEM, active_numbers=['1'])}}))
    assert schedule._refund_changed(live) is True
    live.write_text('{}')
    assert schedule._refund_changed(live) is False
