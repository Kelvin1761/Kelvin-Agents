import json
import sqlite3
import sys
from pathlib import Path

import numpy as np
import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import replay
import refreeze


def test_first_prematch_ticket_rejects_conflict_and_retries():
    c = sqlite3.connect(':memory:')
    c.row_factory = sqlite3.Row
    c.executescript("""
        CREATE TABLE predictions (id,match_id,created_at,pricing_json);
        CREATE TABLE match_results(match_id,created_at);
        CREATE TABLE fixture_observations (id,match_id,observed_at,fixture_json,observation_kind);
        CREATE TABLE tournaments (id,external_id,source_provider,created_at);
        INSERT INTO tournaments VALUES(2,'competition-itf-heraklion','sportsbet','2026-11-10');
    """)
    fixture = dict(id=11, player_a_id=2, player_b_id=3, match_date='2026-11-24',
                   fixture_status='ACTIVE', start_time_utc='2026-11-24T12:00:00Z')
    c.execute("INSERT INTO fixture_observations VALUES (1,11,?,?,'CREATED')",
              ('2026-11-23T12:00:00Z', json.dumps(dict(fixture, tournament_id=2, tour='ATP'))))
    for i, cut, data in [(1,'09:00',dict(fixture,player_b_id=5)), (2,'10:00',fixture),
                         (3,'11:00',fixture), (4,'12:00',fixture)]:
        c.execute('INSERT INTO predictions VALUES (?,11,?,?)', (i,'2026-11-24T'+cut+':00Z',
                                                                json.dumps(dict(fixture_at_prediction=data))))
    c.execute("INSERT INTO predictions VALUES (0,11,'2026-11-24T08:00:00Z',NULL)")
    chosen = list(replay.decisions(c))
    assert [f['prediction_id'] for f in chosen] == [2] and chosen[0]['tier'] == 'ITF'
    assert list(replay.decisions(c)) == chosen
    c.execute("INSERT INTO match_results VALUES (11,'2026-11-24T10:00:00Z')")
    assert not list(replay.decisions(c))
    c.execute('DELETE FROM match_results')
    c.execute("INSERT INTO fixture_observations VALUES (2,11,?,?, 'REFRESH')",
              ('2026-11-24T10:00:00Z', json.dumps(dict(fixture, tournament_id=2, tour='ATP'))))
    assert [r['prediction_id'] for r in replay.decisions(c)] == [3]
    c.execute("DELETE FROM predictions WHERE id IN (2,3)")
    assert not list(replay.decisions(c))
    c.close()


def test_freeze_rejects_wrong_identity_and_creates_no_artifact(tmp_path, monkeypatch):
    table = tmp_path/'table.csv'
    table.write_text('not the repaired I476 population')
    db = tmp_path/'snapshot.db'
    db.write_text('pre-repair')
    out = tmp_path/'candidate'
    with pytest.raises(ValueError, match='post-repair'):
        refreeze.build(db, table, out)
    monkeypatch.setattr(refreeze, 'I476_AFTER', refreeze.hashlib.sha256(table.read_bytes()).hexdigest())
    with pytest.raises(ValueError, match='after-image'):
        refreeze.build(db, table, out)
    assert not out.exists()


def test_frozen_wiring_uses_32_columns_and_live_scorer():
    # Exercise the original phase-2 fit and I476 serializer with synthetic data only.
    import pandas as pd
    from tennis_wc.model import ml_alone
    rng = np.random.default_rng(516)
    n = 600
    base = {col:rng.normal(size=n) for col in ml_alone.manifest()['columns'] if col.startswith('z_')}
    extra = {col:rng.normal(size=n) for col in replay.fatigue.COLUMNS}
    raw = pd.DataFrame(dict(base, **extra))
    raw['y'] = (raw[replay.fatigue.COLUMNS[0]] > 0).astype(int)
    raw.loc[::10, list(extra)] = np.nan
    raw = raw.assign(match_id=np.arange(n), date=np.repeat(pd.date_range('2025-03-01',periods=30)
                              .strftime('%Y-%m-%d'),20), tour='ATP', surface='hard', tier='CHALLENGER')
    fitted = refreeze.fit(raw, rounds=3)
    base_model, candidate = [json.loads(fitted[k]) for k in ('A','add_fatigue')]
    assert candidate['columns'] == base_model['columns'] + list(extra)
    changed = raw.iloc[0].to_dict()
    changed[replay.fatigue.COLUMNS[0]] = -5.
    first = ml_alone.score(ml_alone.features(changed,candidate),candidate)
    changed[replay.fatigue.COLUMNS[0]] = 5.
    assert ml_alone.score(ml_alone.features(changed,candidate),candidate) != first
    assert fitted == refreeze.fit(raw, rounds=3)
    with pytest.raises(ValueError, match='constant'):
        refreeze.fit(raw.assign(z_fatigue_days_gap=np.nan), rounds=3)
    with pytest.raises(ValueError, match='dev population'):
        refreeze.fit(raw.assign(date='2026-12-01'), rounds=3)


def test_availability_denominator_uses_census_edition_and_any_prior_round(monkeypatch):
    c = sqlite3.connect(':memory:')
    cutoff = c.execute("SELECT julianday('2026-11-20')").fetchone()[0]
    monkeypatch.setattr(replay, 'decisions', lambda conn: [
        dict(match_date='2026-11-21', decision='2026-11-20', start_time_utc='2026-11-21',
             tier='ITF', name='ITF', level='ITF', tour='UNKNOWN', tournament_id=1,
             player_a_id=1, player_b_id=2)])
    def version(day, station, seen, retired=None):
        return dict(match_date=day,tournament_external_id=station,tournament_level='CHALLENGER',
                    seen=cutoff+seen,retired=cutoff+retired if retired is not None else None)
    def history(conn, side, day, at):
        return [] if side == 2 else [
            version('2026-11-02','previous',-2),
            version('2026-11-03','previous',2),
            version('2026-11-04','erroneous',3,4)]
    monkeypatch.setattr(replay.fatigue, 'generations', history)
    monkeypatch.setattr(replay.fatigue, 'forecast_fields', lambda *args:dict.fromkeys(replay.fatigue.COLUMNS))
    monkeypatch.setattr(replay.fatigue, 'public_station', lambda *args:None)
    monkeypatch.setattr(replay, 'delays', lambda conn:{})
    rows = replay.audit(c)['forecast']['ITF']
    assert (rows['matches'], rows['previous_sides'], rows['visible_sides']) == (1,1,1)
    c.close()


def test_replay_refuses_wrong_player_and_preserves_orientation(monkeypatch):
    original = {k:i+.5 for i,k in enumerate(replay.fatigue.COLUMNS)}
    snapshot = dict(original, fatigue_as_of='cut')
    monkeypatch.setattr(replay.ml_alone, 'with_fatigue', lambda *args:snapshot)
    fixture = dict(name=None,level=None,match_date='day',decision='cut',start_time_utc='start',
                   player_a_id=1,player_b_id=2)
    assert replay.oriented_live(None, dict(subject_id=1,other_id=2), fixture) == original
    assert replay.oriented_live(None, dict(subject_id=2,other_id=1), fixture) == {k:-v for k,v in original.items()}
    with pytest.raises(ValueError, match='sides disagree'):
        replay.oriented_live(None, dict(subject_id=3,other_id=2), fixture)


def test_lag14_reuses_public_quartet_at_exact_boundary(monkeypatch):
    monkeypatch.syspath_prepend(str(HERE.parent / 'tennis_factors_20261228'))
    import lag14
    history = [dict(match_date='2026-11-16',service_games_played=9,deciding_set_won=0),
               dict(match_date='2026-11-17',service_games_played=15,deciding_set_won=None)]
    assert lag14.facts(history, 'clay', '2026-11-30', 14) == replay.fatigue.facts(history[:1], '2026-11-30')
    assert lag14.facts(history, 'clay', '2026-11-30', 0) == replay.fatigue.facts(history, '2026-11-30')


def test_candidate_builder_retains_unwitnessed_rows_as_missing(tmp_path, monkeypatch):
    # Tiny stand-ins for the two pinned I476 files. The separate LightGBM test checks real fits.
    table = tmp_path/'table.csv'
    table.write_text('match_id,date\n1,2026-11-01\n2,2026-11-02\n')
    db = tmp_path/'corrected.db'
    sqlite3.connect(db).close()
    for key, path in [('I476_AFTER',table),('AFTER_IMAGE',db)]:
        monkeypatch.setattr(refreeze, key, refreeze.hashlib.sha256(path.read_bytes()).hexdigest())
    monkeypatch.setattr(refreeze, 'aligned', lambda *args, **kwargs:[({'match_id':1}, 'edition', {})])
    observed = dict(zip(replay.fatigue.COLUMNS, (None,0.,1.,0.)))
    monkeypatch.setattr(refreeze, 'oriented_live', lambda *args:observed)

    def check_matrix(raw):
        assert raw.match_id.tolist() == [1,2]
        assert raw.z_fatigue_m30.iloc[0] == 0. and raw.z_fatigue_svg30.iloc[0] == 1.
        assert raw[list(observed)].iloc[1].isna().all()
        return {'A':b'{}', 'add_fatigue':b'{}'}

    monkeypatch.setattr(refreeze, 'fit', check_matrix)
    out = tmp_path/'offline'
    refreeze.build(db, table, out)
    first = (out/'receipt.json').read_bytes()
    assert json.loads(first)['witnessed'] == 1
    with pytest.raises(ValueError, match='already exists'):
        refreeze.build(db, table, out)
    assert (out/'receipt.json').read_bytes() == first
