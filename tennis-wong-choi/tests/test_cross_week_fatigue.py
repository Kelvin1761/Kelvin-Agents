import json
import math
import sqlite3

import pytest

from tennis_wc.model.features import cross_week_fatigue as fatigue


@pytest.fixture
def db():
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    c.executescript("""
    CREATE TABLE player_match_history (id INTEGER PRIMARY KEY, player_id, opponent_id,
      match_date, source_provider, history_status, created_at, tournament_external_id);
    CREATE TABLE history_observations (id INTEGER PRIMARY KEY, history_id, observation_kind,
      observed_at, payload_json);
    """)
    yield c
    c.close()


DAY = '2026-11-30'
CUT = '2026-11-29T12:00:00Z'
START = '2026-11-30T12:00:00Z'


def history(db, ident, me=1, day='2026-11-27', seen='2026-11-28T00:00:00Z',
            station='previous', games=8, retired=None, receipt=True, opponent=9):
    row = dict(id=ident, player_id=me, opponent_id=opponent, match_date=day,
               tournament_external_id=station, service_games_played=games,
               deciding_set_won=0, tour='ATP', tournament_level='CHALLENGER',
               history_status='ACTIVE', created_at=seen, source_provider='tennismylife_history')
    db.execute('INSERT INTO player_match_history VALUES (?,?,?,?,?,?,?,?)', (
        ident, me, opponent, day, row['source_provider'], 'SUPERSEDED' if retired else 'ACTIVE', seen, station))
    if receipt:
        db.execute("INSERT INTO history_observations VALUES(NULL,?,'CREATED',?,?)", (ident, seen, json.dumps(row)))
    if retired:
        db.execute("INSERT INTO history_observations VALUES(NULL,?,'SUPERSEDED',?,?)", (ident, retired, json.dumps(row)))


def pair(db, a=1, b=2, cut=CUT, start=START, station=('tennismylife_history','current')):
    return list(fatigue.for_fixture(db, a, b, DAY, cut, start, station=station).values())


def test_first_seen_strictly_before_price_and_generation_replay(db):
    history(db, 1, retired='2026-11-29T13:00:00Z')
    history(db, 2, seen='2026-11-29T13:00:00Z', games=30)
    history(db, 3, day='2026-10-31', seen=CUT)  # old enough for 14-day proxy, still unseen
    history(db, 4, me=2, day='2026-10-30')
    history(db, 5, station='current')
    history(db, 6, day=DAY)
    history(db, 7, receipt=False)
    history(db, 8, opponent=1)
    before = pair(db)
    assert before == pytest.approx([math.log(4)-math.log(32), math.log(2), math.log(9), math.log(2)])
    assert pair(db, 2, 1) == pytest.approx([-x for x in before])
    assert pair(db, cut='2026-11-29T14:00:00Z')[2] == pytest.approx(math.log(39))
    assert pair(db) == before


def test_unknown_station_time_or_stats(db):
    history(db, 1, games=-2)
    assert pair(db)[2] is None
    assert pair(db, station=None) == [None]*4  # recent edition cannot be ruled out
    for cut, start in [(START, START), (None, START), ('bad', START), (CUT, None)]:
        assert pair(db, cut=cut, start=start) == [None]*4


def test_window_edges_and_empty_history(db):
    assert pair(db) == [None, 0., 0., 0.]
    history(db, 1, day='2026-10-31')
    history(db, 2, me=2, day='2025-12-01')
    assert pair(db) == pytest.approx([math.log(31)-math.log(91), math.log(2), math.log(9), math.log(2)])


def test_live_entry_collects_only_when_enabled(monkeypatch, db):
    from datetime import date
    from tennis_wc.model import ml_alone
    from tennis_wc.model.features import feature_builder as fb, ml_inputs

    monkeypatch.setattr(ml_alone, 'active', lambda: True)
    # _ml_alone_inputs owns the connection; keep this memory DB open across retries.
    class Borrowed:
        execute = db.execute
        def close(self):
            pass
    monkeypatch.setattr(fb, 'get_connection', Borrowed)
    monkeypatch.setattr(ml_inputs, 'table_row', lambda *args, **kw: {'date': DAY})
    db.execute('CREATE TABLE tournaments (id, external_id, source_provider, created_at, updated_at)')
    db.execute("INSERT INTO tournaments VALUES (3,'current','tennismylife_history','2026-10-01','2026-12-02')")
    match = dict(player_a_id=1, player_b_id=2, tournament_id=3)
    ctx = dict(surface='clay', level='CHALLENGER', start_time_utc=START)
    def read():
        return fb._ml_alone_inputs(match, ctx, date.fromisoformat(DAY), as_of=CUT)
    history(db, 1)
    baseline = {'date': DAY, 'surface_source': 'match_context'}
    monkeypatch.delenv(ml_alone.FATIGUE_SWITCH, raising=False)
    assert read() == baseline
    monkeypatch.setenv(ml_alone.FATIGUE_SWITCH, '1')
    on = read()
    assert [on[k] for k in fatigue.COLUMNS] == pair(db)
    assert on['fatigue_as_of'] == CUT
    assert read() == on
    db.execute('DROP TABLE history_observations')
    error = read()
    assert 'history_observations' in error['fatigue_error']
    assert error['date'] == DAY and 'missing' not in error
    monkeypatch.setenv(ml_alone.FATIGUE_SWITCH, '0')
    assert read() == baseline


def test_conflicting_first_receipts_and_times_are_not_witnesses(db):
    history(db, 1)
    db.execute("INSERT INTO history_observations(history_id,observation_kind,observed_at,payload_json) "
               "SELECT history_id,observation_kind,observed_at,payload_json FROM history_observations")
    history(db, 2, day='2026-11-29', seen='2026-11-25T00:00:00Z')
    assert pair(db, cut='2026-11-28T12:00:00Z') == [None, 0., 0., 0.]
    assert pair(db, cut='2026-11-29') == [None]*4
    assert pair(db, cut='2026-11-29T14:00:00+02:00') == pair(db)


def test_conflicting_tiers_do_not_prove_a_different_edition(db):
    history(db, 1)
    assert fatigue.fixture_tier('ITF W50', 'ATP_250') is None
    assert fatigue.fixture_tier('ATP Challenger 50', 'CHALLENGER') == 'CHALLENGER'
    safe = fatigue.for_fixture(db, 1, 2, DAY, CUT, START, tier='ITF')
    assert safe['z_fatigue_svg30'] == pytest.approx(math.log(9))


def test_other_public_provider_edition_number_is_not_proof():
    row = dict(source_provider='tennismylife_history', tournament_external_id='2026-321',
               match_date='2026-11-27', tournament_level='CHALLENGER')
    assert fatigue.station_relation(row, DAY, ('jeff_sackmann','2026-123'), 'CHALLENGER') is None
    assert fatigue.station_relation(row, DAY, ('tennismylife_history','2026-123'), 'CHALLENGER') is True


def test_identity_repair_never_backdates_the_new_player(db):
    history(db, 1, me=1)
    db.execute('UPDATE player_match_history SET player_id=3 WHERE id=1')
    history(db, 2, me=1)
    db.execute('UPDATE player_match_history SET opponent_id=4 WHERE id=2')
    assert pair(db, a=3) == [None, 0., 0., 0.]
    assert pair(db, a=1) == [None, 0., 0., 0.]
