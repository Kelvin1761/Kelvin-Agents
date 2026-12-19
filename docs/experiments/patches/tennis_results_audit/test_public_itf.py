from datetime import date, datetime, timezone
import hashlib
from pathlib import Path
import sqlite3
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import public_itf as audit

DAY = date(2026, 12, 17)
CUTOFF = datetime(2026, 12, 20, tzinfo=timezone.utc)
URL = audit.SITE + DAY.isoformat() + '/'
HTML = f"""<link rel="canonical" href="{URL}">
<h1>Tennis results for Thu 17 Dec 2026</h1>
<section class="card"><div><a class="match">M15 Ten Town</a><span class="mut">1 match</span></div>
<div><table><tr><th>Rd</th><th>Winner</th><th>Opponent</th><th>Score</th><th></th></tr>
<tr><td>SF</td><td><a href="/player/jane-first/">Jane First</a></td>
<td><a href="/player/sam-second/">Sam Second</a></td><td>6-7(3) 7-5 6-2</td>
<td><a href="/jane-first-vs-sam-second-prediction-and-stats/?d=2026-12-17">match</a></td>
</tr></table></div></section>"""


def parse(html=HTML, **values):
    page = html.encode()
    receipt = {'url': URL, 'sha': hashlib.sha256(page).hexdigest(), 'at': CUTOFF.isoformat(), **values}
    return audit.scoreboard(page, receipt, CUTOFF)


@pytest.mark.parametrize("score", ['6-2', '7-4 6-3', '6-7 3-6', '7-5 6-2 3-6', '2-2 6-0 6-0',
                                   '6-2 4-6 10-7', '6-2 6-6', '6-1 ret.', 'w/o', '6-4(3) 6-1', None])
def test_incomplete_walkover_tiebreak_and_bad_order_do_not_confirm(score):
    assert not audit.complete(score)


def test_valid_loser_first_set_and_both_href_dates_required():
    assert audit.complete('6-0 6-3')
    row, = parse()
    assert row.sets == ((6, 7), (7, 5), (6, 2)) and row.valid
    assert not parse(HTML.replace('?d=2026-12-17', '?d=2026-12-18'))[0].valid
    assert not parse(HTML.replace('/player/sam-second/', '/player/jane-first/'))[0].valid
    assert not parse(HTML.replace('>SF<', '>Q2<'))[0].valid


@pytest.mark.parametrize('data', [{'url': 'https://other.example/2026-12-17/'}, {'sha': '0'*64},
                                  {'at': '2026-12-20T10:00:00+00:00'}, {'at': '2026-12-16T12:00:00+00:00'},
                                  {'at': '2026-12-18T00:00:00'}])
def test_receipt_problems(data):
    with pytest.raises(ValueError):
        parse(**data)


@pytest.mark.parametrize(('old', 'new'), [('results', 'predictions'), ('17 Dec', '18 Dec'),
                                        ('1 match', '2 matches'), ('Winner', 'Server'), ('M15', 'UTR')])
def test_invalid_layout_or_page_date(old, new):
    with pytest.raises(ValueError):
        parse(HTML.replace(old, new))


def fixture(day='2026-12-18', start='2026-12-17T14:00:00Z', duplicate=False, have_result=False, other=False):
    db = sqlite3.connect(":memory:")
    db.executescript("""
        CREATE TABLE matches(id INTEGER,player_a_id INTEGER,player_b_id INTEGER,tournament_id INTEGER,
          match_date TEXT,start_time_utc TEXT,fixture_status TEXT);
        CREATE TABLE tournaments(id INTEGER,name TEXT);
        CREATE TABLE players(id INTEGER,name TEXT);
        CREATE TABLE prop_tracker(match_id INTEGER,match_date TEXT,result_status TEXT);
        CREATE TABLE match_results(match_id INTEGER,source_provider TEXT,winner_player_id INTEGER,score_json TEXT);
        INSERT INTO players VALUES(1,'Sam Second'),(2,'Jane First');
        INSERT INTO tournaments VALUES(1,'ITF M15 Ten Town AUS');
        INSERT INTO prop_tracker VALUES(4,'2026-12-18','PENDING'),(4,'2026-12-18','PENDING');
    """)
    db.execute('INSERT INTO matches VALUES(4,1,2,1,?,?,"NOT_LISTED")', (day, start))
    if duplicate:
        db.execute('INSERT INTO matches VALUES(5,2,1,1,?,?,"ACTIVE")', (day, start))
    if have_result:
        grid = {"sets": [{"player_a_games": p, "player_b_games": q} for p,q in [(7,6), (5,7), (2,6)]]}
        if other:
            for row in grid["sets"]:
                row["player_a_games"], row["player_b_games"] = row["player_b_games"], row["player_a_games"]
        db.execute("INSERT INTO match_results VALUES(4,'tennisexplorer',?,?)",
                   (1 if other else 2, audit.json.dumps(grid)))
    db.commit()
    db.execute("PRAGMA query_only=ON")
    db.execute("BEGIN")
    return db


@pytest.mark.parametrize(("options", "reason"), [
    ({}, "possible_adjacent_day"), ({"day": "2026-12-17"}, 'fixture_changed'),
    ({"start": "2026-12-17T07:00:00Z"}, 'time_unverified'),
    ({"start": "2026-12-17T14:00:00"}, 'time_unverified'),
    ({"duplicate": True}, "ambiguous"), ({"have_result": True}, "existing_result")])
def test_multiple_props_and_no_name_only_acceptance(options, reason):
    db = fixture(**options)
    result = audit.coverage(db, '2026-12-18', parse())
    assert result['allow_settlement'] is False
    assert result['rows'] == {reason: 2} and result['matches'] == {reason: 1}
    assert 'Sam' not in str(result)
    db.close()


def test_conflicting_pages_suppress_both_and_writable_connection_fails():
    db = fixture()
    assert audit.coverage(db, '2026-12-18', parse()*2)['rows'] == {'ambiguous': 2}
    db.rollback()
    with pytest.raises(ValueError):
        audit.coverage(db, '2026-12-18', parse())
    db.close()


def test_historical_reorientation_and_conflict_counts():
    for conflict in (False, True):
        db = fixture(have_result=True, other=conflict)
        d = [date(2026, 12, 18)]
        ref = audit.historical(db, d, parse())
        assert ref['counts'] == {('winner_conflict' if conflict else 'agree'): 1}
        if not conflict:
            changed = parse(HTML.replace('7-5', '7-6'))
            assert audit.historical(db, d, changed)['counts'] == {'score_conflict': 1}
        db.close()


def test_inconsistent_winner_is_not_a_source_conflict():
    db = fixture(have_result=True)
    db.rollback()
    db.execute('PRAGMA query_only=OFF')
    db.execute("UPDATE match_results SET winner_player_id=1")
    db.commit()
    db.execute('PRAGMA query_only=ON')
    db.execute('BEGIN')
    report = audit.historical(db, [date(2026, 12, 18)], parse(), include_scope=True)
    assert report['counts'] == {'old_score_unverified': 1} and not report['first_set_scope']
    db.close()


def test_scope_only_counts_verified_binary_first_set_rows_and_returns_no_ids():
    db = fixture(have_result=True, other=True)
    db.rollback()
    db.execute('PRAGMA query_only=OFF')
    db.executescript("""
        DROP TABLE prop_tracker;
        CREATE TABLE prop_tracker(id, match_id, match_date, prop_scope, subject_player_id,
                                  side, line, result_status, actual_value);
        CREATE TABLE featured_picks(match_id, prop_id);
        CREATE TABLE featured_shadow_picks(match_id, prop_id);
        INSERT INTO featured_picks VALUES (4,10),(5,11);
        INSERT INTO featured_shadow_picks VALUES (4,12);
        INSERT INTO prop_tracker VALUES
            (10,4,'2026-12-18','player_first_set',2,'over',0.5,'WON',1),
            (11,4,'2026-12-18','player_first_set',2,'under',0.5,'LOST',1),
            (12,4,'2026-12-18','player_first_set',1,'over',0.5,'LOST',0),
            (13,4,'2026-12-18','player_first_set',2,'over',0.5,'WON',0),
            (14,4,'2026-12-18','player_first_set',2,'over',1.5,'LOST',1),
            (15,4,'2026-12-18','player_first_set',1,'under',0.5,'PENDING',NULL),
            (16,4,'2026-12-17','player_first_set',2,'over',0.5,'WON',1),
            (17,4,'2026-12-18','match_winner',2,'over',0.5,'WON',1);
    """)
    db.execute('PRAGMA query_only=ON')
    db.execute('BEGIN')
    original = db.total_changes
    result = audit.historical(db, [date(2026, 12, 18)], parse(), include_scope=True)
    assert not result['allow_settlement'] and result['counts'] == {'winner_conflict': 1}
    assert result['first_set_scope'] == dict(
        conflict_matches=1, different_first_winner=1, first_set_rows=6,
        different_if_alternate=3, currently_won=1, currently_lost=2,
        affected_featured=1, affected_shadow=1, unverified_tracker=3)
    assert db.total_changes == original and 'Jane' not in str(result) and 'Sam' not in str(result)
    db.close()
