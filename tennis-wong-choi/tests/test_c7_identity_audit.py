import importlib.util
import json
from pathlib import Path
import sqlite3

spec = importlib.util.spec_from_file_location('c7_audit', Path(__file__).parents[1] / 'scripts/c7_identity_audit.py')
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


def row(a, an, b, bn):
    return {'winner_id': a, 'winner_name': an, 'loser_id': b, 'loser_name': bn}


def test_scopes_and_versions_are_candidates():
    receipts = [
        (1, 'ATP_MAIN-2024', json.dumps([row('1', 'Alice A', '2', 'Bob B'), row('1', 'Carol C', '3', 'Alice A')])),
        (2, 'ATP_MAIN-2024', json.dumps([row('1', 'David D', '2', 'Bob B')])),
        (3, 'CHALLENGER-2024', json.dumps([row('1', 'Eve E', '2', 'Bob B')])),
    ]
    result, observations = m.audit(receipts)
    assert result['counts'] == {'same_file': 1, 'version_replacement': 1, 'cross_file': 1, 'same_name_multiple_ids': 1}
    assert result['ambiguous_observations'] == len(observations) == 8
    conn = sqlite3.connect(':memory:')
    m.write_table(conn, observations)
    assert conn.execute("select count(*) from person_identity_v1 where status='ambiguous' and person_id is null").fetchone()[0] == 8
    m.write_table(conn, observations)
    assert conn.execute('select count(*) from person_identity_v1').fetchone()[0] == 8


def test_invalid_receipt_is_not_silently_skipped():
    import pytest
    with pytest.raises(ValueError):
        m.audit([(1, 'bad', '{}')])
