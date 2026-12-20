from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dev_ou_calibration as code


def game(day, *, y=0, model=.7, market=.5):
    clock = code.schedule.nba_schedule.SYDNEY
    t = datetime.combine(day, datetime.min.time(), tzinfo=clock)
    return dict(day=day, at=t - timedelta(hours=3), rows=[dict(y=y, stat="pts", version="a",
                model=model, market=market, selected="under", done=t + timedelta(hours=14))])


def test_same_date_and_late_label_do_not_influence_scoring():
    day = date(2026, 11, 18)
    a = game(day)
    b = game(day, y=1)
    c = game(day + timedelta(days=1))
    b["rows"][0]["done"] = c["at"]
    weights = [g["weight"] for g in code.scored([c, a, b])]
    assert weights[:2] == [.5, .5]
    assert weights[2] == pytest.approx(.025 / .29)
    x = deepcopy(a)
    x["rows"] *= 15
    assert code.scored([x, c])[-1]["weight"] == pytest.approx(weights[2])
    assert code.scored([a])[0]["rows"][0]["cal"] == .6
    with pytest.raises(ValueError):
        code.scored([game(date(2026,12,1))])


def test_average_game_and_no_intervals_for_sparse_pick_days():
    day = date(2026, 11, 18)
    rows = [game(day), game(day, y=1)]
    rows[0]["rows"] *= 4
    result = code.evaluate(rows, {2026:[day]}, {})
    assert result["overall"]["all"]["mean"]["y"] == .5
    assert result["overall"]["all"]["actual_under"] == 1
    assert all(x is None for x in result["simultaneous"].values())
    assert result["overall"]["over"]["lines"] == 0


def test_candidates_do_not_use_both_sides_twice_or_guess_availability():
    leg = dict(player="Test", side="over", market="pts", team="BOS", line=25, p_final=.33,
               availability="ok", probability_model_id="x")
    side = dict(legs=[leg], away="BOS", home="NYK")
    odds = dict(player_props_two_way={"points": {"Test": {"24.5": {"over":1.9, "under":1.9}}}})
    entry, = code.predictions(side, odds)
    assert (entry["model"], entry["selected"], entry["key"][-1]) == (.67, "under", 25)
    leg["p_final"] = .7
    assert code.predictions(side, odds)[0]["selected"] == "over"
    del odds["player_props_two_way"]["points"]["Test"]["24.5"]["over"]
    assert code.predictions(side, odds) == []
    del leg["availability"]
    with pytest.raises(ValueError):
        code.predictions(side, odds)


def test_verified_box_and_settled_time_must_agree():
    tag = "A_B"
    r = dict(key=("Jack Jr.", "pts", 25), team="A")
    p = dict(team="A", name="Jack Jr.", PTS=24, MIN=12)
    box = dict(players=[p])
    tip = datetime(2026, 11, 12, tzinfo=timezone.utc)
    result = dict(actual=24, outcome="miss", y=0, results_sha256="f" * 64)
    done = tip + timedelta(hours=3)
    settled = {(tag, *r["key"]): [(result, done)]}
    assert code.outcome(r, tag, box, settled, tip) == ("closed", (1, done))
    assert code.outcome(r, tag, box, settled, done)[0] == "unverified"
    p["PTS"] = 25
    assert code.outcome(r, tag, box, settled, tip)[0] == "stat_conflict"
    p["MIN"] = 0
    assert code.outcome(r, tag, box, settled, tip)[0] == "no_minutes"
    p["team"] = "B"
    assert code.outcome(r, tag, box, settled, tip)[0] == "no_unique_box_match"


def test_pair_callback_runs_before_results_and_reconciles(monkeypatch, tmp_path):
    from collections import Counter
    day = date(2026, 11, 12)
    clock = code.schedule.nba_schedule.SYDNEY
    tip = datetime(2026, 11, 12, 14, tzinfo=clock)
    at = tip - timedelta(hours=17)
    tag = 'BOS_NYK'
    monkeypatch.setattr(code.schedule, '_inventory', lambda *args: {(day, tag): ('1', 2, tip)})
    monkeypatch.setattr(code.schedule, '_snapshots', lambda *args: [(tag, (at, tmp_path))])
    monkeypatch.setattr(code.schedule, '_inspect', lambda *args: 'sealed_zoned')
    monkeypatch.setattr(code, 'available_inputs', lambda *args: ({}, {}))
    entries = [dict(key=('P','ast',6), team='BOS', selected=None, model=.6, market=.5, version='x')]
    monkeypatch.setattr(code, 'predictions', lambda *args: entries)
    called = []
    def pair(d, side, odds, rows, counts):
        called.append('pair')
        rows[0]['comparison'] = dict(ms=.6, ms2=.55, selected_ms='under', selected_ms2=None)
        return rows
    def settlements(*args):
        assert called == ['pair']
        return {}, set()
    monkeypatch.setattr(code, 'settlements', settlements)
    monkeypatch.setattr(code.schedule, '_json', lambda *args: {'date': tip.astimezone(code.schedule.US).date().isoformat(), 'teams':['BOS','NYK'], 'players':[]})
    monkeypatch.setattr(code, 'outcome', lambda *args: ('closed', (1, tip + timedelta(hours=3))))
    cohort, _, details = code.collect(tmp_path, tmp_path, tmp_path, pair=pair, windows=((day, day),))
    assert cohort[0]['rows'][0]['ms2'] == .55
    assert details[2026]['counts']['line_closed'] == 1
    with pytest.raises(ValueError, match='two pregame paths'):
        code.collect(tmp_path, tmp_path, tmp_path, pair=pair, before_results=lambda *a: None)
