from datetime import datetime, timezone
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from au_first_seen_builders import build_tables, write_tables
from au_first_seen_query import first_seen_query


def add(db, ident, when, horse, seconds, race_class='BM64'):
    line = f'Track R1 2026-11-01 1200m cond:Good4 $10000 J (1) 58kg margin:1L RaceClass:[{race_class}] WinningTime:{seconds}'
    content = f'[1] {horse} (1)\n{line}\n'.encode()
    db.execute('INSERT INTO formguide_versions VALUES (?,?,?,?,?,?,?)',
               (ident, when, '2026-12-02', 'T', '1', str(ident), content))
    db.execute('INSERT INTO formguide_history VALUES (?,?,?,?,?,?,?,?,?,?,?)',
               (ident, 0, 'Track', '2026-11-01', '1', '1200', horse, seconds, '1', 'Good4', race_class))


def test_builders_exclude_later_conflict_horse_and_class(tmp_path):
    path = tmp_path / 'seen.sqlite'
    with sqlite3.connect(path) as db:
        db.executescript('''CREATE TABLE formguide_versions (id INTEGER, observed_at_utc TEXT, meeting_date TEXT,
          venue TEXT, race_number TEXT, sha256 TEXT, content BLOB);
          CREATE TABLE formguide_history (version_id INTEGER, ordinal INTEGER, track TEXT, race_date TEXT,
          race_number TEXT, distance TEXT, horse TEXT, winning_time TEXT, margin TEXT, going TEXT, race_class TEXT);''')
        add(db, 1, '2026-12-01T00:00:00+00:00', 'A', '70')
    before = datetime(2026, 12, 1, 12, tzinfo=timezone.utc)
    first = build_tables(path, '2026-12-02', before)
    assert len(first[0]['events']) == len(first[1]['rows']) == 1
    with sqlite3.connect(path) as db:
        add(db, 2, '2026-12-01T13:00:00+00:00', 'B', '70', 'BM90')
        add(db, 3, '2026-12-01T14:00:00+00:00', 'C', '71', 'BM90')
    assert build_tables(path, '2026-12-02', before) == first
    intermediate = build_tables(path, '2026-12-02', datetime(2026, 12, 1, 13, tzinfo=timezone.utc))
    assert len(intermediate[0]['events'][0]['rows']) == 2
    assert len(first[0]['events'][0]['rows']) == 1
    late = build_tables(path, '2026-12-02', datetime(2026, 12, 1, 14, tzinfo=timezone.utc))
    assert late[0]['events'] == []
    assert late[0]['audit']['conflict_events'] == 1
    assert late[1]['rows'] == first[1]['rows']
    assert first_seen_query(path, '2026-12-02', datetime(2026, 11, 30, tzinfo=timezone.utc)) == []

    out = tmp_path / 'output'
    write_tables(path, '2026-12-02', before, out)
    import gzip
    import json
    assert json.loads(gzip.decompress((out / 'AU_SB_FullTime_FirstSeen.json.gz').read_bytes())) == first[0]
    assert json.loads((out / 'AU_Speed_Reference_FirstSeen.json').read_text()) == first[1]


def test_builder_handles_extractor_lines_and_bad_records(tmp_path):
    from claw_sportsbet_form import run_line
    path = tmp_path / 'extractor.sqlite'
    with sqlite3.connect(path) as db:
        db.executescript('''CREATE TABLE formguide_versions (id INTEGER, observed_at_utc TEXT, meeting_date TEXT, venue TEXT, race_number TEXT, sha256 TEXT, content BLOB);
        CREATE TABLE formguide_history (version_id INTEGER, ordinal INTEGER, track TEXT, race_date TEXT, race_number TEXT, distance TEXT, horse TEXT, winning_time TEXT, margin TEXT, going TEXT, race_class TEXT);''')
        runs = [
            {'header': {'track': 'First Start Track', 'date': '01/11/2026', 'race': '1', 'dist': '1200', 'going': 'Good4'}, 'winning_time': '70', 'margin': '1', 'prize': '$10000'},
            {'header': {'track': 'Jump Out Track', 'date': '02/11/2026', 'race': '2', 'dist': '1200', 'going': 'Good4'}, 'is_trial': True},
            {'header': {'track': 'Track', 'date': '', 'race': '3', 'dist': '1200', 'going': 'Good4'}},
        ]
        lines = [run_line(run)[0] for run in runs]
        content = ('[1] A (1)\n' + '\n'.join(lines) + '\n').encode()
        db.execute('INSERT INTO formguide_versions VALUES (?,?,?,?,?,?,?)', (1, '2026-12-01T00:00:00+00:00', '2026-12-02', 'T', '1', 'a', content))
        for i, (track, date) in enumerate([('First Start Track', '20261101'), ('Jump Out Track', '2026-11-02'), ('Track', ''), ('Missing', '2026-11-03')]):
            db.execute('INSERT INTO formguide_history VALUES (?,?,?,?,?,?,?,?,?,?,?)', (1, i, track, date, str(i + 1), '1200', 'A', '70', '1', 'Good4', 'BM64'))
    s2, wt = build_tables(path, '2026-12-02', datetime(2026, 12, 1, tzinfo=timezone.utc))
    assert s2['audit']['invalid_date_rows'] == 1
    assert s2['audit']['unmatched_source_rows'] == 1
    assert s2['audit']['unparseable_run_rows'] >= 1
    assert len(s2['events']) == len(wt['rows']) == 1
    assert wt['rows'][0]['track'] == 'Track'


def test_invalid_winning_time_does_not_mutate_s2(monkeypatch):
    import au_first_seen_builders as builder
    row = {'horse': 'A', 'observed_at_utc': '2026-12-01T00:00:00+00:00'}
    line = 'Track R1 2026-11-01 3000m cond:Good4 $10000 J (1) 58kg margin:1L RaceClass:[BM64] WinningTime:260'
    monkeypatch.setattr(builder, '_visible_lines', lambda *args: iter([(row, line)]))
    s2, wt = builder.build_tables('unused', '2026-12-02', datetime(2026, 12, 1, tzinfo=timezone.utc))
    assert not s2['events'] and not wt['rows']
    assert s2['audit']['unparseable_run_rows'] == 1


def test_trials_with_valid_time_are_excluded(monkeypatch):
    import au_first_seen_builders as builder
    row = {'horse': 'A', 'observed_at_utc': '2026-12-01T00:00:00+00:00'}
    base = 'Track R1 2026-11-01 1200m cond:Good4 $10000 J (1) 58kg margin:1L RaceClass:[BM64] WinningTime:70'
    for line in (base.replace('$10000', '$0'), base + ' JUMP OUT', base + ' ResultStatus:NON_STANDARD'):
        monkeypatch.setattr(builder, '_visible_lines', lambda *args: iter([(row, line)]))
        s2, wt = builder.build_tables('unused', '2026-12-02', datetime(2026, 12, 1, tzinfo=timezone.utc))
        assert not s2['events'] and not wt['rows']
    monkeypatch.setattr(builder, '_visible_lines', lambda *args: iter([(row, base)]))
    s2, wt = builder.build_tables('unused', '2026-12-02', datetime(2026, 12, 1, tzinfo=timezone.utc))
    assert len(s2['events']) == len(wt['rows']) == 1


def test_bad_margin_does_not_leave_empty_s2_event(monkeypatch):
    import au_first_seen_builders as builder
    row = {'horse': 'A', 'observed_at_utc': '2026-12-01T00:00:00+00:00'}
    line = 'Track R1 2026-11-01 1200m cond:Good4 $10000 J (1) 58kg margin:1..1L RaceClass:[BM64] WinningTime:70'
    monkeypatch.setattr(builder, '_visible_lines', lambda *args: iter([(row, line)]))
    s2, wt = builder.build_tables('unused', '2026-12-02', datetime(2026, 12, 1, tzinfo=timezone.utc))
    assert not s2['events'] and not wt['rows']


def test_bad_spaced_margin_does_not_leave_empty_event(monkeypatch):
    import au_first_seen_builders as builder
    row = {'horse': 'A', 'observed_at_utc': '2026-12-01T00:00:00+00:00'}
    line = 'Track R1 2026-11-01 1200m cond:Good4 $10000 J (1) 58kg margin: 1..1L RaceClass:[BM64] WinningTime:70'
    monkeypatch.setattr(builder, '_visible_lines', lambda *args: iter([(row, line)]))
    s2, wt = builder.build_tables('unused', '2026-12-02', datetime(2026, 12, 1, tzinfo=timezone.utc))
    assert not s2['events'] and not wt['rows']


def test_archived_result_line_reaches_first_seen_s2(tmp_path):
    path = tmp_path / 'old-guide.sqlite'
    with sqlite3.connect(path) as db:
        db.executescript('''CREATE TABLE formguide_versions (id INTEGER, observed_at_utc TEXT, meeting_date TEXT,
          venue TEXT, race_number TEXT, sha256 TEXT, content BLOB);
          CREATE TABLE formguide_history (version_id INTEGER, ordinal INTEGER, track TEXT, race_date TEXT,
          race_number TEXT, distance TEXT, horse TEXT, winning_time TEXT, margin TEXT, going TEXT, race_class TEXT);''')
        add(db, 1, '2026-12-01T00:00:00+00:00', 'Star Runner', '72')
        content, = db.execute('SELECT content FROM formguide_versions').fetchone()
        db.execute('UPDATE formguide_versions SET content=?', (content + b'1-Star Runner (58kg), 2-Starlet (57kg) 1L\n',))
    cutoff = datetime(2026, 12, 1, 12, tzinfo=timezone.utc)
    for _ in range(2):
        s2, wt = build_tables(path, '2026-12-02', cutoff)
        assert s2['events'][0]['rows'][0]['time'] == wt['rows'][0]['winning_time'] == 72
