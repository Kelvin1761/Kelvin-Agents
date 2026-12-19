import json
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import au_exotic_settlement as settle
import au_forward_tracker as tracker


def meeting(tmp_path):
    folder = tmp_path / '2026-12-18 Test Race 1-1'
    folder.mkdir()
    base = {'price': 5, 'price_captured_at': '2026-12-18T11:00:00+11:00', 'ev': .1}
    race = {'scratched': [9], 'sealed_at': '2026-12-18T10:00:00+11:00', 'race_start': '2026-12-18T12:00:00+11:00',
            'Q': [dict(base, combo=[2, 1]), dict(base, combo=[1, 3]), dict(base, combo=[1, 9])],
            'Exacta': [dict(base, combo=[1, 2]), dict(base, combo=[2, 1])],
            'Trifecta': [dict(base, combo=[1, 2, 3]), dict(base, combo=[1, 3, 2], price=None)]}
    (folder / 'AU_Exotic_Shadow.json').write_text(json.dumps({'races': {'1': race}}))
    (folder / 'Race_Results_Reflector.md').write_text('## Race 1\n1st: #1 A\n2nd: #2 B\n3rd: #3 C\n4th: #4 D\n')
    return folder


def test_settlement_and_rerun(tmp_path):
    folder = meeting(tmp_path)
    original = (folder / 'AU_Exotic_Shadow.json').read_bytes()
    first = settle.settle_meeting(folder)
    assert [r['result'] for r in first['rows']] == ['win', 'loss', 'void', 'win', 'loss', 'win', 'loss']
    assert first['rows'][2]['void_reason']
    assert settle.settle_meeting(folder) == first
    assert original == (folder / 'AU_Exotic_Shadow.json').read_bytes()
    report = settle.summary(first['rows'])
    assert report['total']['all']['bets'] == 5
    assert report['total']['all']['wins'] == 3
    assert report['total']['all']['profit'] == 10
    assert report['total']['all']['bonus_conversion'] == 12 / 5


def test_forward_below_threshold_and_idempotent(tmp_path):
    meeting(tmp_path)
    work = tmp_path / 'work'
    a = settle.update(tmp_path, tmp_path / 'archive', work, date(2026, 12, 18))
    b = settle.update(tmp_path, tmp_path / 'archive', work, date(2026, 12, 18))
    assert a == b and a['races_collected'] == 5 and a['evaluation'] is None
    test = next(t for t in tracker.FORWARD_TESTS if t.key == 'exotic_shadow')
    progress = tracker.progress(test, work_dir=work)
    assert not progress['ready'] and not progress['done']


def test_scheduler_isolates_failure(monkeypatch):
    import au_daily_schedule as schedule
    class Runlog:
        def __init__(self):
            self.steps = []
        def step(self, *args, **kwargs):
            self.steps.append((args, kwargs))
    def fail(*args):
        raise RuntimeError('bad result')
    monkeypatch.setattr(settle, 'update', fail)
    log = Runlog()
    schedule.step_exotic_settlement(log, date(2026, 12, 18))
    assert log.steps[0][0] == ('exotic-settlement', 'failed')


def test_late_prices_and_dead_heats_are_not_settled(tmp_path):
    folder = meeting(tmp_path)
    path = folder / 'AU_Exotic_Shadow.json'
    doc = json.loads(path.read_text())
    doc['races']['1']['Q'][0]['price_captured_at'] = '2026-12-18T12:00:00+11:00'
    path.write_text(json.dumps(doc))
    assert not settle.settle_meeting(folder)['rows'][0]['priced']
    (folder / 'Race_Results_Reflector.md').write_text('## Race 1\n1st=: #1 A\n1st=: #2 B\n3rd: #3 C\n')
    assert [r['result'] for r in settle.settle_meeting(folder)['rows']] == [
        'pending', 'pending', 'void', 'pending', 'pending', 'pending', 'pending']


def test_threshold_freezes_cluster_verdict(tmp_path, monkeypatch):
    days = [f'2026-12-{d:02d}' for d in range(18, 29)]
    for day in days:
        folder = tmp_path / (day + ' Venue')
        folder.mkdir()
        (folder / 'AU_Exotic_Shadow.json').write_text('{}')
        rows = [{'type': 'Q', 'priced': True, 'result': 'win', 'price': 2, 'ev': .1}] * 30
        (folder / 'AU_Exotic_Shadow_Settlement.json').write_text(json.dumps({'day': day, 'rows': rows}))
    first = settle.update(tmp_path, tmp_path / 'archive', tmp_path / 'work', date(2026, 12, 28))
    assert first['races_collected'] == 330
    assert first['evaluation']['verdict'] == 'PASS'
    assert first['evaluation']['lower_95'] == 1
    assert first['evaluation']['days'] == days[:10] and first['evaluation']['bets'] == 300
    second = settle.update(tmp_path, tmp_path / 'archive', tmp_path / 'work', date(2026, 12, 28))
    assert second['evaluation'] == first['evaluation']


def test_missing_fourth_is_pending_until_result_complete(tmp_path):
    folder = meeting(tmp_path)
    path = folder / 'AU_Exotic_Shadow.json'
    doc = json.loads(path.read_text())
    doc['races']['1']['Q'][2]['combo'] = [1, 4]
    path.write_text(json.dumps(doc))
    result_path = folder / 'Race_Results_Reflector.md'
    result_path.write_text('## Race 1\n1st: #1 A\n2nd: #2 B\n3rd: #3 C\n4th: Unknown\n')
    assert settle.settle_meeting(folder)['rows'][2]['result'] == 'pending'
    result_path.write_text('## Race 1\n1st: #1 A\n2nd: #2 B\n3rd: #3 C\n4th: #4 D\n')
    assert settle.settle_meeting(folder)['rows'][2]['result'] == 'loss'


def test_late_or_unverifiable_seal_excluded_from_roi(tmp_path):
    folder = meeting(tmp_path)
    path = folder / 'AU_Exotic_Shadow.json'
    doc = json.loads(path.read_text())
    for seal in ('2026-12-18T12:00:00+11:00', '2026-12-18T12:01:00+11:00', '2026-12-18T10:00:00'):
        doc['races']['1']['sealed_at'] = seal
        path.write_text(json.dumps(doc))
        assert settle.summary(settle.settle_meeting(folder)['rows'])['total']['all']['bets'] == 0


def test_first_day_threshold_freezes_and_tracker_matches(tmp_path):
    """300 bets on one day is not enough: judge only once >=10 race days are also collected."""
    work = tmp_path / 'work'
    test = next(t for t in tracker.FORWARD_TESTS if t.key == 'exotic_shadow')
    def add_day(day, count):
        folder = tmp_path / (day + ' Venue')
        folder.mkdir()
        (folder / 'AU_Exotic_Shadow.json').write_text('{}')
        rows = [{'type': 'Q', 'priced': True, 'result': 'win', 'price': 2, 'ev': .1}] * count
        (folder / 'AU_Exotic_Shadow_Settlement.json').write_text(json.dumps({'day': day, 'rows': rows}))
    add_day('2026-12-18', 300)
    first = settle.update(tmp_path, tmp_path / 'archive', work, date(2026, 12, 18))
    assert first['races_collected'] == 300 and first['evaluation'] is None
    assert first['eligible_days'] == 1 and first['min_days'] == 10
    progress = tracker.progress(test, work_dir=work)
    assert not progress['ready'] and not progress['done']
    assert progress['day_note'] == '合資格賽日 1/10'
    for d in range(19, 28):
        add_day(f'2026-12-{d:02d}', 5)
    judged = settle.update(tmp_path, tmp_path / 'archive', work, date(2026, 12, 27))
    assert judged['evaluation']['bets'] == 345 and len(judged['evaluation']['days']) == 10
    progress = tracker.progress(test, work_dir=work)
    assert progress['ready'] and progress['done'] and progress['count'] == 345
    add_day('2026-12-28', 300)
    again = settle.update(tmp_path, tmp_path / 'archive', work, date(2026, 12, 28))
    assert again['evaluation'] == judged['evaluation']
    assert again['eligible_days'] == 11
    assert tracker.progress(test, work_dir=work)['day_note'] == '判決樣本 10/10 個賽日'
    assert tracker.progress(test, work_dir=work)['count'] == 345  # frozen sample, not 645


def test_tracker_does_not_announce_unjudged_threshold(tmp_path):
    test = next(t for t in tracker.FORWARD_TESTS if t.key == 'exotic_shadow')
    (tmp_path / test.status_file).write_text(json.dumps({'races_collected': 300, 'evaluation': None, 'ready': False}))
    progress = tracker.progress(test, work_dir=tmp_path)
    assert progress['count'] == 300 and not progress['ready'] and not progress['done']


def test_explicit_result_scratch_is_void(tmp_path):
    folder = meeting(tmp_path)
    path = folder / 'AU_Exotic_Shadow.json'
    doc = json.loads(path.read_text())
    doc['races']['1']['scratched'] = []
    path.write_text(json.dumps(doc))
    (folder / 'Race_Results_Reflector.md').write_text(
        '## Race 1\n1st: #1 A\n2nd: #2 B\n3rd: #3 C\n#9 Horse scratched\n')
    assert settle.settle_meeting(folder)['rows'][2]['result'] == 'void'


def test_preview_matches_settlement_without_mutation(tmp_path):
    folder = meeting(tmp_path)
    expected = {p.name: p.read_bytes() for p in folder.iterdir()}
    replay = settle.preview_meeting(folder)
    assert expected == {p.name: p.read_bytes() for p in folder.iterdir()}
    assert settle.settle_meeting(folder) == replay


def test_only_days_with_priced_decisions_contribute_to_exotic_progress(tmp_path):
    for n, (priced, result) in enumerate([(True, "loss"), (False, "win"), (True, "pending"), (True, "void")]):
        day = f"2026-12-{18+n:02d}"
        folder = tmp_path / f"{day} Track"
        folder.mkdir()
        (folder / "AU_Exotic_Shadow.json").write_text("{}")
        doc = {"day": day, "rows": [{"type": "Q", "priced": priced, "result": result, "price": 6.5}]}
        (folder / "AU_Exotic_Shadow_Settlement.json").write_text(json.dumps(doc))
    work = tmp_path / "work"
    current = settle.update(tmp_path, tmp_path / "Archive", work, date(2026, 12, 21))
    assert current["eligible_days"] == current["races_collected"] == 1
    test = next(t for t in tracker.FORWARD_TESTS if t.key == "exotic_shadow")
    item = tracker.progress(test, work_dir=work)
    assert tracker._board_note(test, item) == "合資格賽日 1/10"
    assert "合資格賽日 1/10" in tracker.summary_line({test.key: item})
    assert not item["ready"]
    assert tracker._board_note(test, dict(item, error="bad data")) == "bad data"


def test_prices_precede_jump_but_must_not_precede_selection(tmp_path):
    folder = meeting(tmp_path)
    path = folder / 'AU_Exotic_Shadow.json'
    doc = json.loads(path.read_bytes())
    race = doc['races']['1']
    for label in ('Q', 'Exacta', 'Trifecta'):
        for item in race[label]:
            item['price_captured_at'] = '2026-12-17T22:59:59.999999Z'
    path.write_text(json.dumps(doc))
    rows = settle.preview_meeting(folder)['rows']
    assert rows and all(not row['priced'] for row in rows)
    assert settle.summary(rows)['total']['all']['bets'] == 0
    item = dict(race['Q'][0], price_captured_at='2026-12-17T23:00:00Z')
    assert settle.valid_price(item, race['race_start'], race['sealed_at'])
    for bad in (True, None, '2026-12-18T01:00:00Z', '2026-12-18T10:59:00', 'not a date'):
        assert not settle.valid_price(dict(item, price_captured_at=bad), race['race_start'], race['sealed_at'])
    assert not settle.valid_price(dict(item, price=10**500), race['race_start'], race['sealed_at'])
