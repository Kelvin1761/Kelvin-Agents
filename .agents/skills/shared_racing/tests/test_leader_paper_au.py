import copy
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import leader_paper_au as au

NOW = datetime(2026, 12, 18, 23, tzinfo=timezone.utc)


def source():
    event = {'id': 33, 'raceNumber': 1, 'startTime': 1797724800, 'markets': [
        {'name': 'Win or Place', 'selections': [
            {'runnerNumber': 1, 'name': 'First', 'statusCode': 'A', 'prices': [{'priceCode': 'L', 'winPrice': 3.5}]},
            {'runnerNumber': 2, 'name': 'Second', 'statusCode': 'A', 'prices': [{'priceCode': 'L', 'winPrice': 4.0}]},
        ]}]}
    raw = json.dumps(event, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode()
    return {'version': 1, 'date': '2026-12-20', 'venue': 'Venue', 'event_id': '33',
            'race_number': 1, 'captured_at': '2026-12-18T22:00:00+00:00',
            'event': event, 'event_sha256': hashlib.sha256(raw).hexdigest()}


def verify(s):
    return au._verified_quote(s, day='2026-12-20', venue='Venue', race=1,
                              runners=[{'no': '1', 'name': 'First'}, {'no': '2', 'name': 'Second'}], now=NOW)


def test_source_and_exact_field():
    assert verify(source())['prices'] == {'1': 3.5, '2': 4.0}


@pytest.mark.parametrize('mutation', ['hash', 'identity', 'scratch', 'duplicate', 'future'])
def test_invalid_source_cannot_quote(mutation):
    s = source()
    if mutation == 'hash':
        s['event_sha256'] = '0' * 64
    elif mutation == 'future':
        s['captured_at'] = '2026-12-19T23:00:00+00:00'
    else:
        selections = s['event']['markets'][0]['selections']
        if mutation == 'identity': selections[0]['name'] = 'Wrong'
        if mutation == 'scratch': selections[0]['statusCode'] = 'S'
        if mutation == 'duplicate': selections.append(copy.deepcopy(selections[0]))
        raw = json.dumps(s['event'], sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode()
        s['event_sha256'] = hashlib.sha256(raw).hexdigest()
    with pytest.raises(ValueError): verify(s)


def test_seal_binds_manifest_and_same_capture(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import hashlib
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW
    monkeypatch.setattr(au, 'datetime', Clock)
    meeting = tmp_path / '2026-12-20 Venue Race 1-1'
    snap = meeting / '_prediction_snapshots' / 'snapshot'
    snap.mkdir(parents=True)
    selection = source()
    start = datetime.fromtimestamp(selection['event']['startTime'], timezone.utc).isoformat()
    score = ('race_number,horse_number,horse_name,rank,ability_score\n'
             '1,1,First,1,80.0\n1,2,Second,2,75.0\n').encode()
    times = json.dumps({'races': {'1': start}}).encode()
    files = []
    for name, raw in [('Race_1_Auto_Scoring.csv', score), ('Race_Start_Times.sealed.json', times)]:
        (snap / name).write_bytes(raw)
        files.append({'name': name, 'bytes': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()})
    manifest = {'domain': 'au', 'event_id': meeting.name, 'created_at': '2026-12-18T21:00:00+00:00',
                'sealed_completed_at': '2026-12-18T21:01:00+00:00', 'files': files}
    manifest_raw = json.dumps(manifest).encode()
    (snap / 'manifest.json').write_bytes(manifest_raw)
    (meeting / 'Odds.json').write_text(json.dumps({'date': '2026-12-20', 'venue': 'Venue', 'snapshots': [{
        'paper_sources': {'1': selection}, 'races': {'1': {
            '1': {'Sportsbet-FixedWin': 3.5}, '2': {'Sportsbet-FixedWin': 4.0}}}}]}))
    calls = []
    core = SimpleNamespace(classify_gap=lambda *a: {'category': 'clear', 'gap': 5},
                           _prototype_seal=lambda *args, **kwargs: calls.append(args) or True)
    monkeypatch.setitem(sys.modules, 'leader_paper', core)
    monkeypatch.setitem(sys.modules, 'wongchoi_paths', SimpleNamespace(prediction_snapshot_dir=lambda m: m / '_prediction_snapshots'))
    digest = hashlib.sha256(manifest_raw).hexdigest()
    assert au.seal_au(tmp_path / 'ledger', meeting, 1, digest, '1')
    candidate = calls[0][1]
    assert candidate['price'] == 3.5 and candidate['leader'] == '1'
    assert candidate['source_sha256'] == digest
    with pytest.raises(ValueError, match='leader'):
        au.seal_au(tmp_path / 'ledger', meeting, 1, digest, '2')


@pytest.mark.parametrize('winner,expected', [('1', 2.5), ('2', -1.0)])
def test_complete_result_settles_at_sealed_fixed_price(tmp_path, winner, expected, monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 21, tzinfo=timezone.utc)
    monkeypatch.setattr(au, 'datetime', Clock)
    import leader_paper as core
    meeting = tmp_path / '2026-12-20 Venue Race 1-1'
    meeting.mkdir()
    ledger = tmp_path / 'ledger.jsonl'
    key = 'au:' + meeting.name + ':1'
    candidate = {'key': key, 'platform': 'au', 'meeting': meeting.name, 'race': 1,
                 'start': '2026-12-20T01:00:00+00:00', 'leader': '1', 'price': 3.5,
                 'runners': [{'no': '1', 'name': 'First'}, {'no': '2', 'name': 'Second'}]}
    core._append(ledger, {'kind': 'seal', 'key': key, 'candidate': candidate})
    result = meeting / 'Race_Results_Reflector.md'
    first, second = ('#1 First', '#2 Second') if winner == '1' else ('#2 Second', '#1 First')
    result.write_text(f'# Venue Race Results — 2026-12-20\n\n## Race 1\n1st: {first} SP$99.00\n2nd: {second} (1.00L)\n')
    assert au.settle_au(ledger, key, result)
    with ledger.open() as handle:
        events, _ = core._read(handle)
    assert events[-1]['pnl'] == expected
    assert au.settle_au(ledger, key, result) is False


@pytest.mark.parametrize('body', [
    '1st: #1 First\n',
    '1st: #1 First\n2nd: #2 Wrong\n',
    '1st=: #1 First\n1st=: #2 Second\n',
    '1st: #1 First\n2nd: #2 Second scratched\n',
    '1st: #1 First\n3rd: #2 Second\n',
    '1st: #1 First\n2nd: #2 Second\nVOID\n',
])
def test_unverifiable_result_stays_pending(tmp_path, body, monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 21, tzinfo=timezone.utc)
    monkeypatch.setattr(au, 'datetime', Clock)
    import leader_paper as core
    meeting = tmp_path / '2026-12-20 Venue Race 1-1'
    meeting.mkdir()
    ledger = tmp_path / 'ledger.jsonl'
    key = 'au:' + meeting.name + ':1'
    candidate = {'key': key, 'platform': 'au', 'meeting': meeting.name, 'race': 1,
                 'start': '2026-12-20T01:00:00+00:00', 'leader': '1', 'price': 3.5,
                 'runners': [{'no': '1', 'name': 'First'}, {'no': '2', 'name': 'Second'}]}
    core._append(ledger, {'kind': 'seal', 'key': key, 'candidate': candidate})
    result = meeting / 'Race_Results_Reflector.md'
    result.write_text('# Venue Race Results — 2026-12-20\n\n## Race 1\n' + body)
    with pytest.raises(ValueError): au.settle_au(ledger, key, result)
    with ledger.open() as handle:
        events, _ = core._read(handle)
    assert len(events) == 1
