import datetime
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'shared_racing' / 'scripts'))
import au_forward_tracker as tracker
import model_probability as mp


def setup_days(tmp_path, monkeypatch, count):
    meetings = []
    for i in range(count):
        day = datetime.date(2026, 12, 18) + datetime.timedelta(days=i)
        meeting = tmp_path / f'{day} Venue'
        meeting.mkdir()
        runners = [{'horse_no': n, 'horse_name': str(n), 'f': .2, 'pi': .2,
                    'p': [.4, .15, .15, .15, .15][n-1],
                    'combined_rank': n, 'model_rank': n} for n in range(1, 6)]
        record = {'race': 1, 'captured_at': f'{day}T10:00:00+11:00',
                  'odds_sha256': 'a' * 64, 'alpha': 0, 'beta': 1, 'runners': runners}
        (meeting / tracker.RANKING_LOCK_FILE).write_text(json.dumps([record]))
        results = [{'horse_no': n, 'horse_name': str(n), 'placing': n, 'odds': 4} for n in range(1, 6)]
        (meeting / 'result.json').write_text(json.dumps({'results': results}))
        meetings.append(meeting)
    class Core:
        @staticmethod
        def find_existing_results_file(platform, meeting):
            return meeting / 'result.json' if (meeting / 'result.json').exists() else None
        @staticmethod
        def load_structured_results(platform, path):
            return {1: json.loads(path.read_text())}
    monkeypatch.setattr(mp, 'default_root', lambda _: tmp_path)
    monkeypatch.setattr(mp, 'meeting_list', lambda *_: meetings)
    monkeypatch.setattr(mp, '_core', lambda: Core())
    return meetings


def test_59_60_61_freeze_and_alert(tmp_path, monkeypatch):
    meetings = setup_days(tmp_path, monkeypatch, 59)
    work = tmp_path / 'work'
    monkeypatch.setattr(tracker, '_forward_board', lambda: type('Board', (), {'row': staticmethod(lambda *a, **k: k), 'publish': staticmethod(lambda *a: None)})())
    test = next(t for t in tracker.FORWARD_TESTS if t.key == 'benter_ranking_trial')
    alerts = []
    push = lambda msg: (alerts.append(msg), True)[1]
    assert tracker.check(work_dir=work, push=push, tests=(test,))[test.key]['count'] == 59
    # A meeting without a lock does not count.
    extra = tmp_path / '2027-02-15 no-lock'
    extra.mkdir()
    meetings.append(extra)
    assert tracker.check(work_dir=work, push=push, tests=(test,))[test.key]['count'] == 59
    extra.rmdir()
    meetings.pop()
    # Reuse the fixture's data generator for two further days by copying and renaming.
    import shutil
    for day in ('2027-02-15', '2027-02-16'):
        meeting = tmp_path / f'{day} Venue'
        shutil.copytree(meetings[0], meeting)
        meetings.append(meeting)
        got = tracker.check(work_dir=work, push=push, tests=(test,))[test.key]
        if got['count'] == 60:
            before = (work / tracker.RANKING_VERDICT_FILE).read_bytes()
            assert got['verdict'] == '保留'
    assert got['count'] == 61 and got['verdict'] == '保留'
    assert (work / tracker.RANKING_VERDICT_FILE).read_bytes() == before
    assert len(alerts) == 1 and '保留' in alerts[0]


def test_missing_results_block_earlier_day(tmp_path, monkeypatch):
    meetings = setup_days(tmp_path, monkeypatch, 3)
    (meetings[0] / 'result.json').unlink()
    got = tracker._ranking_trial_progress(tmp_path / 'work', 2)
    assert got['count'] == 2 and not got['ready'] and got['pending_days'] == ['2026-12-18']


def test_no_sp_gap_improvement_recommends_withdrawal(tmp_path, monkeypatch):
    meetings = setup_days(tmp_path, monkeypatch, 1)
    path = meetings[0] / tracker.RANKING_LOCK_FILE
    data = json.loads(path.read_text())
    for runner in data[0]['runners']:
        runner['p'] = runner['f']
    path.write_text(json.dumps(data))
    assert tracker._ranking_trial_progress(tmp_path / 'work', 1)['verdict'] == '建議撤回'


@pytest.mark.parametrize('gold,good,gap,expected', [
    (-.01, 0, -.01, '保留'), (0, -.01, -.01, '保留'),
    (-.0101, 0, -.01, '建議撤回'), (0, -.0101, -.01, '建議撤回'),
    (0, 0, 0, '建議撤回'),
])
def test_decision_thresholds(gold, good, gap, expected):
    assert tracker._ranking_trial_verdict({'gold': gold, 'good': good, 'gap': gap}) == expected
