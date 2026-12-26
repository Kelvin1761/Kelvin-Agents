import json
import sys
from pathlib import Path
from datetime import datetime, timezone

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import nba_featured_clv as clv

NOW = datetime(2026, 11, 25, tzinfo=timezone.utc)
PICK = {'game_tag': 'A_B', 'player': 'Player', 'market': 'pts', 'ou_line': 20.5,
        'side': 'over', 'p_fair': 0.5, 'start_time_utc': '2026-11-24T12:00:00Z'}


def row(**kw):
    return dict(row_type='ou_two_way', game_tag='A_B', player='Player', market='pts', ou_line=20.5,
                side='over', price=1.8, complement_price=2.2, captured_at='2026-11-24T11:00:00Z',
                tip_off='2026-11-24T12:00:00Z', **kw)


def test_quotes_and_cache(tmp_path):
    ledger = tmp_path / 'ledger'; ledger.mkdir()
    path = ledger / '2026-11-24.jsonl'
    bad = {**row(), 'price': 3, 'post_tip': True, 'captured_at': '2026-11-24T11:59:00Z'}
    path.write_text('{"ou_two_way" broken\n' + '\n'.join(map(json.dumps, [row(), bad])))
    q = clv.day_quotes(path)
    assert q[json.dumps(['A_B', 'Player', 'pts', 20.5])][1:] == [1.8, 2.2]
    first = clv.quotes(ledger, ['2026-11-24'], tmp_path / 'cache')
    assert clv.quotes(ledger, ['2026-11-24'], tmp_path / 'cache') == first
    assert json.loads(json.dumps(first)) == first


def test_clv_statuses():
    q = {json.dumps(['A_B', 'Player', 'pts', 20.5]): ['2026-11-24T11:00:00+00:00', 1.8, 2.2]}
    assert clv.clv_for(PICK, q, NOW)['pp'] > 0
    assert clv.clv_for({**PICK, 'side': 'under'}, q, NOW)['pp'] < 0
    assert clv.clv_for(PICK, q, datetime(2026, 11, 24, tzinfo=timezone.utc)) == {'status': 'pending'}
    assert clv.clv_for(PICK, {}, NOW) == {'status': 'unavailable'}
    moved = {json.dumps(['A_B', 'Player', 'pts', 21.5]): next(iter(q.values()))}
    assert not clv.clv_for({**PICK, 'side': 'under'}, moved, NOW)['our_way']
    assert clv.clv_for(PICK, moved, NOW)['our_way']


def test_a_line_pulled_after_publication_is_not_a_zero_clv():
    """Its last pre-tip quote is the 21:00 one; that is not a close (Claude 2026-11-24)."""
    import json as _json
    key = _json.dumps(["A_B", "P", "ast", 5.5])
    other = _json.dumps(["A_B", "P", "ast", 6.5])
    day_q = {key: ["2026-11-20T09:59:00+00:00", 1.9, 1.9], other: ["2026-11-20T20:00:00+00:00", 1.9, 1.9]}
    pick = {"game_tag": "A_B", "player": "P", "market": "ast", "ou_line": 5.5, "side": "under", "p_fair": 0.5,
            "start_time_utc": "2026-11-21T00:00:00+00:00", "published_at": "2026-11-20T10:03:00+00:00"}
    out = clv.clv_for(pick, day_q, "2026-11-21T03:00:00+00:00")
    assert out["status"] == "line_moved" and out["close_line"] == 6.5 and out["our_way"] is False


def test_close_uses_only_latest_capture_even_when_old_line_is_balanced():
    q = {json.dumps(['A_B', 'Player', 'pts', 20.5]): ['2026-11-24T10:00:00+00:00', 1.9, 1.9],
         json.dumps(['A_B', 'Player', 'pts', 21.5]): ['2026-11-24T11:00:00+00:00', 1.7, 2.3]}
    result = clv.clv_for(PICK, q, NOW)
    assert result['status'] == 'line_moved' and result['close_line'] == 21.5
    q[json.dumps(['A_B', 'Player', 'pts', 20.5])] = ['2026-11-24T09:00:00+00:00', 1.9, 1.9]
    q[json.dumps(['A_B', 'Player', 'pts', 19.5])] = ['2026-11-24T10:00:00+00:00', 1.9, 1.9]
    assert clv.clv_for(PICK, q, NOW)['close_line'] == 21.5


def test_latest_game_market_capture_excludes_withdrawn_player(monkeypatch):
    q = {json.dumps(['A_B', 'Player', 'pts', 19.5]): ['2026-11-24T10:01:00+00:00', 1.9, 1.9],
         json.dumps(['A_B', 'Other', 'pts', 15.5]): ['2026-11-24T10:55:00+00:00', 1.9, 1.9]}
    monkeypatch.setattr(clv, 'quotes', lambda *args: {'2026-11-24': q})
    records = [{'day': '2026-11-24', 'legs': [PICK]}]
    clv.annotate(records, '/unused', '/unused', NOW)
    assert records[0]['clv']['status'] == 'unavailable'
    assert clv.summary(records)['against'] == 0
    q[json.dumps(['A_B', 'Other', 'reb', 8.5])] = q.pop(json.dumps(['A_B', 'Other', 'pts', 15.5]))
    clv.annotate(records, '/unused', '/unused', NOW)
    assert records[0]['clv']['status'] == 'unavailable'


def test_latest_milestone_and_late_write_invalidate_old_close(tmp_path):
    path = tmp_path / '2026-11-24.jsonl'
    old = {**row(), 'row_type': 'price_obs', 'price_source': 'ou_two_way', 'ou_line': 19.5}
    milestone = {**row(), 'row_type': 'price_obs', 'price_source': 'milestone_one_sided',
                 'player': 'Other', 'captured_at': '2026-11-24T11:55:00Z', 'complement_price': None}
    path.write_text('\n'.join(map(json.dumps, [old, milestone])))
    assert clv.clv_for(PICK, clv.day_quotes(path), NOW)['status'] == 'unavailable'
    late = {**row(), 'row_type': 'price_obs', 'price_source': 'ou_two_way', 'late_write': True,
            'captured_at': '2026-11-24T11:59:00Z'}
    path.write_text('\n'.join(map(json.dumps, [old, late])))
    assert clv.clv_for(PICK, clv.day_quotes(path), NOW)['close_line'] == 19.5


def test_old_cache_is_rebuilt_and_boundary_quotes_excluded(tmp_path):
    ledger = tmp_path / 'ledger'; ledger.mkdir()
    cache = tmp_path / 'cache'; cache.mkdir()
    day = '2026-11-24'
    path = ledger / (day + '.jsonl')
    valid = {**row(), 'row_type': 'price_obs', 'price_source': 'ou_two_way'}
    boundary = {**valid, 'captured_at': '2026-11-24T12:00:00Z', 'ou_line': 21.5}
    path.write_text('\n'.join(map(json.dumps, [valid, boundary])))
    stat = path.stat()
    (cache / 'nba-featured-clv-cache.json').write_text(json.dumps({day: {
        'signature': [stat.st_size, stat.st_mtime_ns], 'quotes': {}}}))
    first = clv.quotes(ledger, [day], cache)
    assert clv.clv_for(PICK, first[day], NOW)['status'] == 'same_line'
    assert clv.quotes(ledger, [day], cache) == first
