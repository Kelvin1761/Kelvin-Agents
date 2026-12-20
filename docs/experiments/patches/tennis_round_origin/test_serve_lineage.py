import importlib.util
import json
from pathlib import Path
import sqlite3

import pytest

spec = importlib.util.spec_from_file_location('serve_lineage', Path(__file__).with_name('serve_lineage.py'))
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


def test_real_parser_handles_missing_invalid_and_after_cutoff():
    rows = [dict(tourney_date='20260518', w_SvGms='10', w_bpSaved='3', w_bpFaced='5',
                 l_SvGms='10', l_bpSaved='4', l_bpFaced='5'),
            dict(tourney_date='20260517', w_SvGms='0', w_bpSaved='0', w_bpFaced='0'),
            dict(tourney_date='20261201', w_SvGms='10', w_bpSaved='3', w_bpFaced='5'),
            dict(tourney_date='20261199')]
    out = m.serve_counts(rows)
    assert out['latest_tournament_date'] == '20260518'
    assert out['counts']['source_matches'] == 2
    assert out['counts']['parser_usable_hold'] == 2
    assert out['counts']['invalid_or_out_of_scope_date'] == 2


def make_db(tmp_path):
    path = tmp_path / 'tennis.db'
    c = sqlite3.connect(path)
    c.executescript('''CREATE TABLE raw_api_responses (id INTEGER, provider_name TEXT, entity_type TEXT,
        entity_external_id TEXT, fetched_at TEXT, created_at TEXT, status_code INTEGER, response_json TEXT);
        CREATE TABLE player_match_history (source_provider TEXT, history_status TEXT, tour TEXT,
        match_date TEXT, created_at TEXT, hold_rate REAL, player_id INTEGER, opponent_id INTEGER, raw_response_id INTEGER);''')
    rows = [dict(tourney_date='20260518', w_SvGms='10', w_bpSaved='3', w_bpFaced='5',
                 l_SvGms='10', l_bpSaved='4', l_bpFaced='5'),
            dict(tourney_date='20261201', w_SvGms='10', w_bpSaved='3', w_bpFaced='5')]
    c.execute('INSERT INTO raw_api_responses VALUES (?,?,?,?,?,?,?,?)',
              (1, 'jeff_sackmann', 'match_history', 'WTA-2026', '2026-06-02T00:00:00Z',
               '2026-06-02T00:00:00Z', 200, json.dumps(rows)))
    c.executemany('INSERT INTO player_match_history VALUES (?,?,?,?,?,?,?,?,?)', [
        ('jeff_sackmann','ACTIVE','WTA','2026-05-18','2026-06-02T00:00:00Z',.8,1,2,1),
        ('other','ACTIVE','WTA','2026-11-01','2026-11-02T00:00:00Z',None,1,2,2),
        ('other','ACTIVE','WTA','2026-12-01','2026-11-02T00:00:00Z',.8,1,2,2)])
    c.commit(); c.close()
    return path


def test_readonly_cutoff_projection_and_seal(tmp_path, monkeypatch):
    path = make_db(tmp_path)
    before = path.read_bytes()
    monkeypatch.setattr(m, 'read_split', lambda *_: {'keys_sha256': m.PIN, 'keys': ['x'] * 216,
                        'source_summary': {'settlement_cutoff': m.CUTOFF}})
    out = m.audit(tmp_path, path)
    assert out['raw_2026']['counts']['source_matches'] == 1
    assert out['raw_2026']['counts']['parser_usable_hold'] == 2
    assert out['history_referencing_cached_response'][0]['usable_hold'] == 1
    assert out['wta_history_after_may18'][0]['n'] == 1
    assert out['repair_authorized'] is False
    assert path.read_bytes() == before
    monkeypatch.setattr(m, 'read_split', lambda *_: {'keys_sha256': 'wrong', 'keys': []})
    with pytest.raises(ValueError, match='split'):
        m.audit(tmp_path, path)


def test_payload_budget_fails_closed(tmp_path, monkeypatch):
    path = make_db(tmp_path)
    monkeypatch.setattr(m, 'MAX_BYTES', 1)
    monkeypatch.setattr(m, 'read_split', lambda *_: {'keys_sha256': m.PIN, 'keys': ['x'] * 216,
                        'source_summary': {'settlement_cutoff': m.CUTOFF}})
    with pytest.raises(ValueError, match='byte budget'):
        m.audit(tmp_path, path)


def test_archive_roundtrip_and_corruption(tmp_path, monkeypatch):
    from shared_wong_choi.sqlite_payload_archive import compact_payloads
    path = make_db(tmp_path)
    monkeypatch.setattr(m, 'read_split', lambda *_: {'keys_sha256': m.PIN, 'keys': ['x'] * 216,
                        'source_summary': {'settlement_cutoff': m.CUTOFF}})
    expected = m.audit(tmp_path, path)
    with sqlite3.connect(path) as conn:
        compact_payloads(conn, 'raw_response', 'id=1')
    assert m.audit(tmp_path, path) == expected
    with sqlite3.connect(path) as conn:
        conn.execute("UPDATE raw_api_responses SET response_json='{}' WHERE id=1")
    with pytest.raises(ValueError):
        m.audit(tmp_path, path)
