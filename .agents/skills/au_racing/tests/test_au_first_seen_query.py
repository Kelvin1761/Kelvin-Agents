from datetime import datetime, timezone
from pathlib import Path
import sqlite3
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from au_first_seen_query import first_seen_query, replay_cutoff


def test_query_excludes_later_conflict_horse_class_and_same_day(tmp_path):
    path = tmp_path / "observations.sqlite"
    with sqlite3.connect(path) as db:
        db.executescript('''
        CREATE TABLE formguide_versions (id INTEGER, observed_at_utc TEXT, meeting_date TEXT,
          venue TEXT, race_number TEXT, sha256 TEXT, content BLOB);
        CREATE TABLE formguide_history (version_id INTEGER, ordinal INTEGER, track TEXT,
          race_date TEXT, race_number TEXT, distance TEXT, horse TEXT, winning_time TEXT,
          margin TEXT, going TEXT, race_class TEXT);
        INSERT INTO formguide_versions VALUES (1,'2026-01-01T00:00:00+00:00','2026-01-02','T','1','a',X'61');
        INSERT INTO formguide_versions VALUES (2,'2026-01-03T00:00:00+00:00','2026-01-03','T','1','b',X'62');
        INSERT INTO formguide_history VALUES (1,0,'T','2025-12-01','1','1200','A','70','0','Good','BM64');
        INSERT INTO formguide_history VALUES (1,1,'T','2026-01-02','2','1200','A','70','0','Good','BM64');
        INSERT INTO formguide_history VALUES (2,0,'T','2025-12-01','1','1200','B','71','0','Good','BM70');
        ''')
    cutoff = datetime(2026, 1, 2, tzinfo=timezone.utc)
    result = first_seen_query(path, '2026-01-02', cutoff)
    assert [(r['horse'], r['winning_time'], r['race_class']) for r in result] == [('A', '70', 'BM64')]
    assert first_seen_query(path, '2026-01-02', cutoff, horse='A', key=('T', '2025-12-01', 1, 1200)) == result
    assert first_seen_query(path, '2026-01-02', cutoff, horse='B') == []


def test_replay_cutoff_uses_sydney_dst_and_requires_aware_cutoff(tmp_path):
    assert replay_cutoff('2026-01-02').isoformat() == '2026-01-01T13:00:00+00:00'
    assert replay_cutoff('2026-07-02').isoformat() == '2026-07-01T14:00:00+00:00'
    with pytest.raises(ValueError):
        first_seen_query(tmp_path / 'missing', '2026-01-02', datetime(2026, 1, 1))
    assert not (tmp_path / 'missing').exists()


def test_cutoff_preserves_submillisecond_precision(tmp_path):
    path = tmp_path / 'precision.sqlite'
    with sqlite3.connect(path) as db:
        db.executescript('''
        CREATE TABLE formguide_versions (id INTEGER, observed_at_utc TEXT, meeting_date TEXT,
          venue TEXT, race_number TEXT, sha256 TEXT, content BLOB);
        CREATE TABLE formguide_history (version_id INTEGER, ordinal INTEGER, track TEXT,
          race_date TEXT, race_number TEXT, distance TEXT, horse TEXT, winning_time TEXT,
          margin TEXT, going TEXT, race_class TEXT);
        INSERT INTO formguide_versions VALUES (1,'2026-01-01T00:00:00.000200+00:00','2026-01-02','T','1','a',X'61');
        INSERT INTO formguide_history VALUES (1,0,'T','2025-12-01','1','1200','A','70','0','Good','BM64');
        ''')
    assert first_seen_query(path, '2026-01-02', datetime(2026, 1, 1, 0, 0, 0, 100, tzinfo=timezone.utc)) == []
    assert len(first_seen_query(path, '2026-01-02', datetime(2026, 1, 1, 0, 0, 0, 200, tzinfo=timezone.utc))) == 1


def test_target_version_and_cache_key_respect_precise_cutoff(tmp_path):
    from au_first_seen_query import target_formguide_version

    path = tmp_path / 'versions.sqlite'
    with sqlite3.connect(path) as db:
        db.executescript('''
        CREATE TABLE formguide_versions (id INTEGER, meeting_date TEXT, venue TEXT,
          race_number TEXT, observed_at_utc TEXT, sha256 TEXT, history_sha256 TEXT, content BLOB);
        INSERT INTO formguide_versions VALUES (1,'2026-01-02','T','1','2026-01-01T00:00:00+00:00','a','h1',X'61');
        INSERT INTO formguide_versions VALUES (2,'2026-01-02','T','1','2026-01-01T00:00:00.000200+00:00','b','h2',X'62');
        ''')
    early = datetime(2026, 1, 1, 0, 0, 0, 100, tzinfo=timezone.utc)
    late = datetime(2026, 1, 1, 0, 0, 0, 200, tzinfo=timezone.utc)
    first = target_formguide_version(path, '2026-01-02', 'T', 1, early)
    second = target_formguide_version(path, '2026-01-02', 'T', 1, late)
    assert first['content'] == b'a'
    assert second['content'] == b'b'
    assert first['cache_key'] != second['cache_key']
    same_version = target_formguide_version(path, '2026-01-02', 'T', 1,
                                           datetime(2026, 1, 1, tzinfo=timezone.utc))
    assert same_version['id'] == first['id']
    assert same_version['cache_key'] != first['cache_key']
    assert target_formguide_version(path, '2026-01-02', 'T', 2, late) is None
    with pytest.raises(ValueError):
        target_formguide_version(path, '2026-01-02', 'T', 1, datetime(2026, 1, 1))


def test_query_normalizes_dates_and_excludes_invalid(tmp_path):
    path = tmp_path / 'dates.sqlite'
    with sqlite3.connect(path) as db:
        db.executescript('''CREATE TABLE formguide_versions (id INTEGER, observed_at_utc TEXT, meeting_date TEXT, venue TEXT, race_number TEXT, sha256 TEXT, content BLOB);
        CREATE TABLE formguide_history (version_id INTEGER, ordinal INTEGER, track TEXT, race_date TEXT, race_number TEXT, distance TEXT, horse TEXT);
        INSERT INTO formguide_versions VALUES (1,'2026-10-01T00:00:00+00:00','2026-11-01','T','1','a',X'61');''')
        for i, value in enumerate(('20261101', '01/11/26', '', 'bad', '31/10/26', '20261030')):
            db.execute('INSERT INTO formguide_history VALUES (1,?,?,?,?,?,?)', (i, 'T', value, '1', '1200', str(i)))
    from collections import defaultdict
    audit = defaultdict(int)
    rows = first_seen_query(path, '2026-11-01', datetime(2026, 11, 1, tzinfo=timezone.utc), audit=audit)
    assert [row['horse'] for row in rows] == ['4', '5']
    assert audit['invalid_date_rows'] == 2
    assert len(first_seen_query(path, '2026-11-01', datetime(2026, 11, 1, tzinfo=timezone.utc), key=('T', '2026-10-31', 1, 1200))) == 1


def test_compact_target_date_is_normalized_before_comparison(tmp_path):
    """Sol 2026-12-02：目標日 `20260102` 要同 `2026-01-02` 一樣排除同日往績。"""
    path = tmp_path / "observations.sqlite"
    with sqlite3.connect(path) as db:
        db.executescript('''
        CREATE TABLE formguide_versions (id INTEGER, observed_at_utc TEXT, meeting_date TEXT,
          venue TEXT, race_number TEXT, sha256 TEXT, content BLOB);
        CREATE TABLE formguide_history (version_id INTEGER, ordinal INTEGER, track TEXT,
          race_date TEXT, race_number TEXT, distance TEXT, horse TEXT, winning_time TEXT,
          margin TEXT, going TEXT, race_class TEXT);
        INSERT INTO formguide_versions VALUES (1,'2026-01-01T00:00:00+00:00','2026-01-02','T','1','a',X'61');
        INSERT INTO formguide_history VALUES (1,0,'T','2025-12-01','1','1200','A','70','0','Good','BM64');
        INSERT INTO formguide_history VALUES (1,1,'T','2026-01-02','2','1200','A','70','0','Good','BM64');
        ''')
    cutoff = datetime(2026, 1, 2, tzinfo=timezone.utc)
    compact = first_seen_query(path, '20260102', cutoff)
    assert [r['race_date'] for r in compact] == ['2025-12-01']
    assert compact == first_seen_query(path, '2026-01-02', cutoff)
    with pytest.raises(ValueError):
        first_seen_query(path, 'not-a-date', cutoff)


def test_content_shared_across_history_rows(tmp_path):
    path = tmp_path / 'shared.sqlite'
    with sqlite3.connect(path) as db:
        db.executescript('''CREATE TABLE formguide_versions (id INTEGER, observed_at_utc TEXT, meeting_date TEXT, venue TEXT, race_number TEXT, sha256 TEXT, content BLOB);
        CREATE TABLE formguide_history (version_id INTEGER, ordinal INTEGER, race_date TEXT);
        INSERT INTO formguide_versions VALUES (1,'2026-01-01T00:00:00+00:00','2026-01-02','T','1','a',zeroblob(10000));
        INSERT INTO formguide_history VALUES (1,0,'2025-01-01');
        INSERT INTO formguide_history VALUES (1,1,'2025-02-01');''')
    rows = first_seen_query(path, '2026-01-02', datetime(2026, 1, 2, tzinfo=timezone.utc))
    assert len(rows) == 2 and rows[0]['content'] is rows[1]['content']


def test_key_and_horse_match_rendered_normalized_values(tmp_path):
    path = tmp_path / 'seen.sqlite'
    with sqlite3.connect(path) as db:
        db.executescript('''CREATE TABLE formguide_versions (id INTEGER, observed_at_utc TEXT, meeting_date TEXT, venue TEXT, race_number TEXT, sha256 TEXT, content BLOB);
        CREATE TABLE formguide_history (version_id INTEGER, ordinal INTEGER, track TEXT, race_date TEXT, race_number TEXT, distance TEXT, horse TEXT, winning_time TEXT, margin TEXT, going TEXT, race_class TEXT);
        INSERT INTO formguide_versions VALUES (1,'2026-01-01T00:00:00+00:00','2026-01-02','T','1','a',X'61');
        INSERT INTO formguide_history VALUES (1,0,'First Start Moe','2025-12-01','1','1200',' Horse A ','70','0','Good','BM64');''')
    cutoff = datetime(2026, 1, 1, tzinfo=timezone.utc)
    assert len(first_seen_query(path, '2026-01-02', cutoff, horse='horse a', key=('Moe', '2025-12-01', 1, 1200))) == 1
    assert first_seen_query(path, '2026-01-02', cutoff, key=('Other', '2025-12-01', 1, 1200)) == []
