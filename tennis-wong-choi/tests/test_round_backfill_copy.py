import importlib.util
import sqlite3
from pathlib import Path

import pytest
from tennis_wc.sources.sportsbet_fixture_mapping import sportsbet_round_label

spec = importlib.util.spec_from_file_location('round_backfill_copy', Path(__file__).parents[1] / 'scripts/round_backfill_copy.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


# Complete inventory from round-source-inventory.md, plus explicit provider variants.
ROUND_EXAMPLES = {
    'Round 1': 'ROUND 1', 'Round 2': 'ROUND 2', 'Round 3': 'ROUND 3',
    'Round 4': 'ROUND 4', 'Quarterfinal': 'QF', 'Semifinal': 'SF',
    'Qualifying 1st Round': 'Q1', 'Qualifying 2nd Round': 'Q2',
    'Qualifying Final': 'QUALIFYING', 'Final': 'F', 'Group Stage': 'GROUP STAGE',
    'Qualifying Round 1': 'Q1', 'Qualifying Round 2': 'Q2', 'Qualifying Round 3': 'Q3',
    'Qualifying Finals': 'QUALIFYING', 'Q3': 'Q3', 'Qualifying Semi-final': 'QUALIFYING',
    'Round of 32': 'R32', 'Round of 64': 'R64', 'Round of 128': 'R128',
    'SF': 'SF', 'QF': 'QF', 'Men’s Singles - Final': 'F',
    'Challenger - Round of 32': 'R32', 'WTA Tour Finals': '', '': '',
    'ATP Canberra Qualifying': 'QUALIFYING', 'ATP Canberra - Qualifying': 'QUALIFYING',
    'ATP Canberra Round of 32': 'R32', 'ATP Canberra - Round 2': 'ROUND 2',
    'ATP Canberra Semifinal': 'SF',
    'ATP Canberra': '', 'ATP Canberra Prequalifying': '',
}


@pytest.mark.parametrize(('source', 'expected'), ROUND_EXAMPLES.items())
def test_labels_and_case_whitespace_property(source, expected):
    for value in (source, source.upper(), source.lower(), f'  {source}  '):
        assert sportsbet_round_label(value) == expected


def test_db_guard(tmp_path, monkeypatch):
    import os
    import tempfile
    with tempfile.TemporaryDirectory(dir='/private/tmp') as directory:
        base = Path(directory)
        live_root = base / 'live'
        live_root.mkdir()
        live = live_root / 'live.db'
        live.touch()
        copy = base / 'copy.db'
        copy.touch()
        link = base / 'link.db'
        link.symlink_to(live)
        monkeypatch.setenv('WONGCHOI_DATA_ROOT', str(live_root))
        monkeypatch.setenv('TMPDIR', str(live_root))
        assert module.validate_db(copy) == copy.resolve()
        for target in (live, link):
            with pytest.raises(ValueError):
                module.validate_db(target)
        monkeypatch.setenv('DATABASE_URL', f'sqlite:///{copy}')
        with pytest.raises(ValueError):
            module.validate_db(copy)
        monkeypatch.setenv('DATABASE_URL', f'sqlite:///{live}')
        hardlink = base / 'hardlink.db'
        os.link(live, hardlink)
        with pytest.raises(ValueError):
            module.validate_db(hardlink)


def test_backfill_idempotent_and_conflicts():
    conn = sqlite3.connect(':memory:')
    conn.executescript('''
    CREATE TABLE matches(id INTEGER, source_provider TEXT, market_event_id TEXT, round TEXT, match_date TEXT);
    CREATE TABLE fixture_observations(match_id INTEGER, source_provider TEXT, fixture_json TEXT, raw_response_id INTEGER, observation_kind TEXT);
    CREATE TABLE raw_api_responses(id INTEGER, provider_name TEXT, response_json TEXT);
    INSERT INTO matches VALUES(1, 'composite', '1', 'UNKNOWN', '2026-12-17');
    INSERT INTO matches VALUES(2, 'composite', '2', 'UNKNOWN', '2026-12-17');
    INSERT INTO matches VALUES(3, 'composite', '3', 'F', '2026-12-17');
    INSERT INTO matches VALUES(4, 'sportsbet', '4', 'F', '2026-12-17');
    INSERT INTO fixture_observations VALUES(1,'composite','{"round":"Round 2"}',NULL,'CREATED');
    INSERT INTO fixture_observations VALUES(2,'composite','{"round":"Final"}',NULL,'CREATED');
    INSERT INTO fixture_observations VALUES(2,'composite','{"round":"Semifinal"}',NULL,'REFRESH');
    INSERT INTO fixture_observations VALUES(3,'composite','{"round":"Qualifying Final"}',NULL,'CREATED');
    INSERT INTO fixture_observations VALUES(4,'sportsbet','{}',10,'CREATED');
    INSERT INTO raw_api_responses VALUES(10,'sportsbet','[{"event_id":"4","competition":"ATP Finals Doubles"}]');
    ''')
    assert len(module.backfill(conn, '2026-12-17', '2026-12-17')) == 2
    assert module.backfill(conn, '2026-12-17', '2026-12-17') == []
    assert [r[0] for r in conn.execute('SELECT round FROM matches ORDER BY id')] == ['ROUND 2', 'UNKNOWN', 'QUALIFYING', 'F']
