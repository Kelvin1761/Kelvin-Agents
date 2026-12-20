import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location('serve_qa', Path(__file__).with_name('audit.py'))
a = importlib.util.module_from_spec(spec)
spec.loader.exec_module(a)


def row(**changes):
    result = {'score': '7-6(5) 6-2', 'best_of': '3', 'w_SvGms': '10', 'l_SvGms': '10',
              'w_bpFaced': '3', 'w_bpSaved': '2', 'l_bpFaced': '5', 'l_bpSaved': '2'}
    result.update(changes)
    return result


def test_consistent_tiebreak_and_counterexample():
    assert a.diagnose(row()) == 'consistent_under_assumptions'
    assert a.diagnose(row(score='7:6 6:2')) == 'consistent_under_assumptions'
    assert a.diagnose(row(w_SvGms='7', l_SvGms='5', w_bpFaced='11', w_bpSaved='8',
                          l_bpFaced='7', l_bpSaved='2')) == 'conflict_service_game_count'


def test_break_conservation_and_impossible_saved():
    assert a.diagnose(row(l_bpSaved='3')) == 'conflict_score_break_conservation'
    assert a.diagnose(row(w_bpSaved='4')) == 'conflict_breakpoint_arithmetic'
    assert a.diagnose(row(l_bpFaced='20', l_bpSaved='0')) == 'conflict_breakpoint_arithmetic'


def test_incomplete_unusual_or_ambiguous_never_pass():
    for score in ['7-6(5) 3-2 RET', 'W/O', '7-6(5) 6-2 [10-8]', '6-3',
                  '7-6(5) 6-2 6-0', '6-4 3-6 6-6', '6-3(5) 6-2', '2-6 2-6']:
        assert a.diagnose(row(score=score)) == 'insufficient_score_or_format'
    assert a.diagnose(row(w_SvGms='')) == 'insufficient_stats'
    assert a.diagnose(row(w_SvGms=True)) == 'insufficient_stats'
    assert a.diagnose(row(best_of='')) == 'insufficient_score_or_format'


def test_set_order_uneven_total_and_bo5():
    assert a.diagnose(row(score='6-4 6-4', w_SvGms='10', l_SvGms='10',
                          w_bpFaced='4', w_bpSaved='2', l_bpFaced='5', l_bpSaved='1')) == 'consistent_under_assumptions'
    assert a.parse_score('6-4 6-4 6-4', '5') == [(6,4),(6,4),(6,4)]
    assert a.parse_score('6-4 6-4', '5') is None


def test_local_audit_cutoff_and_readonly(tmp_path, monkeypatch):
    import json
    import sqlite3
    db = tmp_path / 'cache.db'
    c = sqlite3.connect(db)
    c.execute('CREATE TABLE raw_api_responses (id INTEGER, provider_name TEXT, entity_type TEXT, entity_external_id TEXT, fetched_at TEXT, created_at TEXT, status_code INTEGER, response_json TEXT)')
    values = [dict(row(), tourney_date='20260518'), dict(row(), tourney_date='20261201')]
    c.execute('INSERT INTO raw_api_responses VALUES (?,?,?,?,?,?,?,?)', (1, 'jeff_sackmann', 'match_history', 'WTA-2026', '2026-06-02T00:00:00Z', '2026-06-02T00:00:00Z', 200, json.dumps(values)))
    c.commit(); c.close()
    before = db.read_bytes()
    monkeypatch.setattr(a, 'read_split', lambda *_: {'keys_sha256': a.PIN, 'keys': ['x'] * 216,
                        'source_summary': {'settlement_cutoff': a.CUTOFF}})
    report = a.audit(tmp_path, db)
    assert report['years']['2026']['rows'] == 1
    assert report['counts']['consistent_under_assumptions'] == 1
    assert report['years']['2025']['status'] == 'raw_missing_invalid_or_oversize'
    assert report['repair_authorized'] is False
    assert db.read_bytes() == before


def test_future_and_duplicate_event_keys_do_not_disappear():
    valid = dict(row(), tourney_date='20260518', tourney_id='2026-X', match_num='1')
    future = dict(valid, tourney_date='20260603', match_num='2')
    bad_date = dict(valid, tourney_date='20260230', match_num='3')
    report = a.analyze_rows([valid, dict(valid), future, bad_date], '2026-06-02T00:00:00Z')
    assert report['counts']['insufficient_future_date_key'] == 1
    assert report['counts']['insufficient_invalid_date'] == 1
    assert report['conflict_detail']['duplicate_event_key_groups'] == 1
    assert report['conflict_detail']['duplicate_event_key_rows'] == 2
    assert report['counts']['consistent_under_assumptions'] == 2


def test_impossible_score_never_diagnosed_as_valid_and_no_relaxed_fix():
    for score in ('8-0 6-2', '7-4 6-2', '6-6 6-2', '6-1 0-6 7-7', '0-0 6-0'):
        assert a.diagnose(row(score=score)) == 'insufficient_score_or_format'
    noisy = dict(row(), tourney_date='20260518', tourney_id='2026-X', match_num='1',
                 w_SvGms='11', l_SvGms='10')
    out = a.analyze_rows([noisy], '2026-06-02T00:00:00Z')
    assert out['counts']['conflict_service_game_count'] == 1
    assert out['conflict_detail']['service_game_excess_equals_tiebreaks'] == 1
    assert out['original_hold_usability_by_diagnosis']['both']['conflict_service_game_count'] == 1


def test_archived_serve_source_roundtrip_and_corruption(tmp_path, monkeypatch):
    import json
    import sqlite3
    import pytest
    from shared_wong_choi.sqlite_payload_archive import compact_payloads
    db = tmp_path / 'synthetic.db'
    with sqlite3.connect(db) as conn:
        conn.execute('''CREATE TABLE raw_api_responses (id INTEGER, provider_name TEXT,
            entity_type TEXT, entity_external_id TEXT, fetched_at TEXT, created_at TEXT,
            status_code INTEGER, response_json TEXT)''')
        conn.execute('INSERT INTO raw_api_responses VALUES (?,?,?,?,?,?,?,?)',
                     (1, 'jeff_sackmann', 'match_history', 'WTA-2026',
                      '2026-06-02T00:00:00Z', '2026-06-02T00:00:00Z', 200,
                      json.dumps([dict(row(), tourney_date='20260518')])))
    monkeypatch.setattr(a, 'read_split', lambda *_: {'keys_sha256': a.PIN,
                        'keys': ['x'] * 216, 'source_summary': {'settlement_cutoff': a.CUTOFF}})
    expected = a.audit(tmp_path, db)
    with sqlite3.connect(db) as conn:
        compact_payloads(conn, 'raw_response', 'id=1')
    assert a.audit(tmp_path, db) == expected
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE raw_api_responses SET response_json='{}' WHERE id=1")
    with pytest.raises(ValueError):
        a.audit(tmp_path, db)
