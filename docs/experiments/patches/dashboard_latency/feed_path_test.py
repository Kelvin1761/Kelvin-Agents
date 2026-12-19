import copy
import json
from feed_path_clv import fixtures, indexed_annotate, run_once, NOW, DAY
import nba_featured_clv as clv
from unittest.mock import patch


def compare(rows, days):
    left, right = copy.deepcopy(rows), copy.deepcopy(rows)
    with patch.object(clv, 'quotes', return_value=days):
        clv.annotate(left, '/synthetic', '/synthetic', NOW)
    indexed_annotate(right,days,NOW)
    assert left == right


def test_feed_path_equivalence():
    rows, days = fixtures(players=5, lines=3, picks=10)
    a,_ = run_once(rows,days,False)
    b,_ = run_once(rows,days,True)
    assert a == b


def test_pending_moved_unavailable_and_corrupt():
    rows, days = fixtures(players=2,lines=2,picks=4)
    rows[0]['legs'][0]['start_time_utc'] = '2026-12-03T00:00:00+00:00'
    rows[1]['legs'][0]['ou_line'] = 99
    rows[2]['legs'][0]['player'] = 'missing'
    rows[3]['legs'][0]['published_at'] = '2026-12-01T21:30:00+00:00'
    compare(rows,days)
    days[DAY]['bad-json'] = ['invalid',1,2]
    compare(rows,days)
    del days[DAY]['bad-json']
    days[DAY][json.dumps({'unexpected':'shape'})] = ['invalid',1,2]
    compare(rows,days)


def test_statuses_and_mutated_fresh_input():
    rows, days = fixtures(players=2, lines=2, picks=4)
    rows[0]['legs'][0]['start_time_utc'] = '2026-12-03T00:00:00+00:00'
    rows[1]['legs'][0]['ou_line'] = 99
    rows[2]['legs'][0]['player'] = 'missing'
    baseline, _ = run_once(rows, days, True)
    records = baseline['sports']['nba']['tracking']['records']
    assert [r['clv']['status'] for r in records[:3]] == ['pending', 'line_moved', 'unavailable']
    changed = copy.deepcopy(days)
    changed[DAY].clear()
    later, _ = run_once(rows, changed, True)
    assert later['sports']['nba']['tracking']['records'][3]['clv']['status'] == 'unavailable'
    compare(rows, changed)


def test_unhashable_pick_falls_back_to_canonical_scan():
    rows, days = fixtures(players=2, lines=2, picks=1)
    rows[0]['legs'][0]['player'] = ['unexpected']
    compare(rows, days)
