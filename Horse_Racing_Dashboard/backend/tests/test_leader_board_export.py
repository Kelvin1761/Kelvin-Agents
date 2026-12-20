import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from services import leader_board_export as board


def test_only_public_meetings_contribute_and_never_export_paths(tmp_path):
    root = tmp_path / 'leader_paper'
    path = root / 'hkjc.jsonl'
    candidate = {'key': 'hkjc:2026-12-20_ShaTin:1', 'platform': 'hkjc', 'meeting': '2026-12-20_ShaTin',
                 'race': 1, 'leader': '1', 'runners': [{'no': '1', 'name': 'Alpha'}, {'no': '2', 'name': 'Beta'}],
                 'source_path': '/private/secret'}
    board.paper._append(path, {'kind': 'seal', 'key': candidate['key'], 'candidate': candidate})
    board.paper.mark_public_observation(path, candidate['key'])
    board.paper._append(path, {'kind': 'settlement', 'key': candidate['key'], 'pnl': 2.5,
                               'result': {'status': 'final', 'winner': '1', 'source_path': '/private/secret'}})
    other = {**candidate, 'meeting': '2026-12-21_ShaTin', 'key': 'hkjc:2026-12-21_ShaTin:1'}
    board.paper._append(path, {'kind': 'seal', 'key': other['key'], 'candidate': other})
    board.paper.mark_public_observation(path, other['key'])
    unverified = {**candidate, 'meeting': '2026-12-22_ShaTin', 'key': 'hkjc:2026-12-22_ShaTin:1'}
    board.paper._append(path, {'kind': 'seal', 'key': unverified['key'], 'candidate': unverified})
    meta = [{'date': '2026-12-20', 'venue': 'ShaTin', 'region': 'hkjc'}]
    result = board.build(meta, root=tmp_path)
    hk = result['hkjc']
    assert (hk['pending'], hk['settled'], hk['hits'], hk['pnl'], hk['roi']) == (0, 1, 1, 2.5, 2.5)
    assert hk['records'] == [{'day': '2026-12-20', 'venue': 'ShaTin', 'race': 1,
                              'leader': '1', 'name': 'Alpha', 'status': 'won'}]
    assert '/private/' not in json.dumps(result)
    assert result['au']['roi'] is None
    hidden = board.build([], root=tmp_path)['hkjc']
    assert hidden['settled'] == 0 and hidden['cumulative']['settled'] == 1
    assert hidden['cumulative']['pending'] == 1 and hidden['records'] == []


def test_corrupt_ledger_never_exports_partial_results(tmp_path):
    folder = tmp_path / 'leader_paper'
    folder.mkdir()
    (folder / 'hkjc.jsonl').write_text('{bad')
    result = board.build([{'date': '2026-12-20', 'venue': 'ShaTin', 'region': 'hkjc'}], root=tmp_path)['hkjc']
    assert result['records'] == [] and result['status'] == 'unavailable'


def test_pending_void_and_hidden_count_isolation(tmp_path):
    path = tmp_path / 'leader_paper' / 'au.jsonl'
    base = {'platform': 'au', 'meeting': '2026-12-20 Venue Race 1-3',
            'leader': '1', 'runners': [{'no': '1', 'name': 'First'}, {'no': '2', 'name': 'Second'}]}
    for race in (1, 2, 3):
        key = f"au:{base['meeting']}:{race}"
        board.paper._append(path, {'kind': 'seal', 'key': key, 'candidate': {**base, 'race': race}})
        board.paper.mark_public_observation(path, key)
        if race == 2:
            board.paper._append(path, {'kind': 'settlement', 'key': key,
                                       'pnl': 0.0, 'result': {'status': 'void'}})
    visible = [{'date': '2026-12-20', 'venue': 'Venue', 'region': 'au'}]
    au = board.build(visible, root=tmp_path)['au']
    assert (au['pending'], au['void'], au['settled'], au['hits'], au['roi']) == (2, 1, 0, 0, None)
    assert {x['status'] for x in au['records']} == {'pending', 'void'}


def test_hkjc_aliases_and_analyst_folders_share_public_identity(tmp_path):
    path = tmp_path / 'leader_paper' / 'hkjc.jsonl'
    for meeting, race in [('2026-12-20 Sha Tin (Kelvin)', 1),
                          ('2026-12-20_沙田 (Heison)', 2),
                          ('2026-12-20_Happy Valley', 3)]:
        key = f'hkjc:{meeting}:{race}'
        candidate = {'platform': 'hkjc', 'meeting': meeting, 'race': race,
                     'leader': 1, 'runners': [{'no': '1', 'name': 'A'}, {'no': '2', 'name': 'B'}]}
        board.paper._append(path, {'kind': 'seal', 'key': key, 'candidate': candidate})
        board.paper.mark_public_observation(path, key)
        board.paper._append(path, {'kind': 'settlement', 'key': key, 'pnl': 1,
                                  'result': {'status': 'final', 'winner': '1'}})
    for label in ('ShaTin', 'Sha Tin', '沙田'):
        result = board.build([{'date': '2026-12-20', 'venue': label, 'region': 'hkjc'}], root=tmp_path)['hkjc']
        assert result['settled'] == 2 and result['hits'] == 2
        assert {r['venue'] for r in result['records']} == {'ShaTin'}
        assert result['cumulative']['hits'] == 3
    result = board.build([{'date': '2026-12-20', 'venue': '跑馬地', 'region': 'hkjc'}], root=tmp_path)['hkjc']
    assert result['settled'] == 1 and result['records'][0]['venue'] == 'HappyValley'


def test_dashboard_reads_each_ledger_once(tmp_path, monkeypatch):
    path = tmp_path / 'leader_paper' / 'hkjc.jsonl'
    candidate = {'platform': 'hkjc', 'meeting': '2026-12-20_ShaTin', 'race': 1,
                 'leader': '1', 'runners': [{'no': '1', 'name': 'A'}, {'no': '2', 'name': 'B'}]}
    key = 'hkjc:2026-12-20_ShaTin:1'
    board.paper._append(path, {'kind': 'seal', 'key': key, 'candidate': candidate})
    board.paper.mark_public_observation(path, key)
    original = board.paper.read_events
    calls = []
    def read_once(file):
        calls.append(str(file))
        return original(file)
    monkeypatch.setattr(board.paper, 'read_events', read_once)
    result = board.build([{'date': '2026-12-20', 'venue': '沙田', 'region': 'hkjc'}], root=tmp_path)['hkjc']
    assert calls.count(str(path)) == 1
    assert result['pending'] == result['cumulative']['pending'] == 1


def test_absent_domain_is_not_an_observed_zero(tmp_path):
    out = board.build([], root=tmp_path)
    assert {k: v['status'] for k,v in out.items()} == {'au':'not_started', 'hkjc':'not_started'}
    assert all(not row['records'] and row['cumulative']['roi'] is None for row in out.values())
