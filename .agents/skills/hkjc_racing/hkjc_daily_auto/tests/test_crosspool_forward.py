"""EXP-20270101-06. All prices, fields, dividends and decision dates here are synthetic."""
import copy
import itertools
import json
import math
import sys
from dataclasses import replace
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import hkjc_forward_tracker as tracker
import hkjc_crosspool_forward as cross

DAY = "2027-01-06"
POST = DAY + "T19:00:00+08:00"


@pytest.fixture(autouse=True)
def synthetic_clock(monkeypatch):
    monkeypatch.setattr(cross, "hk_today", lambda: cross.date(2027, 1, 31))


def at(time):
    return DAY + "T" + time + "+08:00"


def write(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")


@pytest.fixture
def meeting(tmp_path):
    folder = tmp_path / (DAY + "_ShaTin")
    folder.mkdir()
    card = folder / "01-06 Race 1 排位表.md"
    card.write_text(f"日期: {DAY}\n地點: 沙田\n場次: 第1場\n時間: 19:00\n" +
                    "".join(f"馬號: {n}\n馬名: 馬{n}\n" for n in range(1, 8)))
    identity = cross.source.exotic_identity(DAY, "ShaTin", "ST")
    stamp = at("18:59:00")
    pairs = {f"{a:02},{b:02}": 30.0 for a, b in itertools.combinations(range(1, 8), 2)}
    ex = {k: {"status": "START_SELL", "oddsLastUpdateTime": stamp, "odds": pairs.copy()}
          for k in ("QIN", "QPL")}
    win = {"win_status": "START_SELL", "win_updated": stamp, "pre_race": True,
           "runners": {str(n): {"win": 7} for n in range(1, 8)}, "scratched": []}
    snap = lambda race: [{"captured_at": stamp, "races": {"1": race}}]
    ordinary = dict(identity, source=cross.source.SOURCE, snapshots=snap(win))
    exotic = dict(identity, snapshots=snap(ex))
    entries = [{"horse_no": str(n), "horse_name": f"馬{n}", "pos": str(n) if n < 7 else "PU"}
               for n in range(1, 8)]
    dividends = {kind: [{"combination": pair, "dividend_hkd_per_10": value} for pair, value in rows]
                 for kind, rows in [("QIN", [("1,2", 210)]), ("QPL", [("1,2", 45), ("1,3", 50), ("2,3", 55)])]}
    result = {"1": {"race_no": 1, "venue": "沙田", "racedate": DAY, "results": entries,
                    "dividends": dividends}}
    def save():
        write(folder / cross.source.ODDS_HISTORY, ordinary)
        write(folder / cross.source.EXOTIC_HISTORY, exotic)
        write(folder / "測試全日賽果.json", result)
    save()
    return folder, ordinary, exotic, result, save


def smoke(folder):
    return cross.eligibility(folder.parent, DAY, DAY)


@pytest.mark.parametrize("case,reason", [
    ("too_old", "stale_snapshot"), ("at_post", "at_or_after_post"),
    ("late_win", "at_or_after_post"),
    ("gap", "update_gap"), ("exotic_gap", "update_gap"), ("closed", "not_selling"),
    ("missing_win", "field_mismatch"), ("replacement", "field_mismatch"),
    ("extra_pool_runner", "field_mismatch"), ("small", "small_field"),
    ("scratch_conflict", "field_mismatch"), ("dead_heat", "top_two_dead_heat"),
    ("unknown_finish", "unknown_finish"), ("no_qin", "winning_pair_unpriced"),
    ("no_dividend", "missing_dividend"), ("partial_qpl", "missing_dividend"),
    ("bad_payout", "dividend_mismatch"), ("missing_time", "missing_post_time"),
    ("missing_history", "missing_win_history"), ("missing_result", "missing_result"),
    ("provisional", "unconfirmed_result"),
])
def test_excluded_with_reason(meeting, case, reason):
    folder, ordinary, exotic, result, save = meeting
    w, x = ordinary["snapshots"][0], exotic["snapshots"][0]
    win, ex = w["races"]["1"], x["races"]["1"]
    race = result["1"]
    if case in ("too_old", "at_post"):
        stamp = at("18:49:59") if case == "too_old" else POST
        w["captured_at"] = x["captured_at"] = stamp
    elif case == "late_win":
        w["captured_at"] = at("19:00:01")
    elif case == "gap":
        win["win_updated"] = at("18:58:14")
    elif case == "exotic_gap":
        win["win_updated"] = at("18:58:30")
        ex["QPL"]["oddsLastUpdateTime"] = at("18:58:14")
    elif case == "closed":
        ex["QPL"]["status"] = "STOP_SELL"
    elif case == "missing_win":
        del win["runners"]["6"]
    elif case == "extra_pool_runner":
        ex["QPL"]["odds"]["01,08"] = 3.0
    elif case == "replacement":
        race["results"][-1]["horse_name"] = "後備馬"
    elif case == "small":
        win["runners"].pop("7")
        race["results"].pop()
        for pool in ex.values():
            pool["odds"] = {k: v for k, v in pool["odds"].items() if "07" not in k}
    elif case == "scratch_conflict":
        win["scratched"] = ["7"]
    elif case == "dead_heat":
        for n in [1, 2]:
            race["results"][n]["pos"] = "2 平頭馬"
    elif case == "unknown_finish":
        race["results"][-1]["pos"] = "???"
    elif case == "no_qin":
        del ex["QIN"]["odds"]["01,02"]
    elif case == "no_dividend":
        del race["dividends"]["QIN"]
    elif case == "partial_qpl":
        race["dividends"]["QPL"].pop()
    elif case == "bad_payout":
        race["dividends"]["QIN"].append({"combination": "6,7", "dividend_hkd_per_10": 5})
    elif case == "provisional":
        race["provisional"] = True
    save()
    if case == "missing_time":
        next(folder.glob("*.md")).unlink()
    elif case == "missing_history":
        (folder / cross.source.ODDS_HISTORY).unlink()
    elif case == "missing_result":
        next(folder.glob("*全日賽果.json")).unlink()
    assert smoke(folder) == {"count": 0, "rejected": {reason: 1}}


def test_boundaries_latest_and_smoke_never_scores(meeting, monkeypatch):
    folder, w, x, result, save = meeting
    monkeypatch.setattr(cross, "_judge", lambda *a: pytest.fail("unexpected interim judgment"))
    monkeypatch.setattr(cross, "_score", lambda *a: pytest.fail("smoke calculated outcomes"))
    for history in (w, x):
        snap = history["snapshots"][0]
        snap["captured_at"] = at("18:50:45")
    w["snapshots"][0]["races"]["1"]["win_updated"] = at("18:50:00")
    for pool in x["snapshots"][0]["races"]["1"].values():
        pool["oddsLastUpdateTime"] = at("18:50:45")
    save()
    assert smoke(folder) == {"count": 1, "rejected": {}}
    assert cross.evaluate(folder.parent, DAY)["decisions"] == {}
    later = copy.deepcopy(w["snapshots"][0])
    later["captured_at"] = at("18:51:01")
    later["races"]["1"]["runners"].pop("7")
    w["snapshots"].insert(0, later)
    save()
    assert smoke(folder)["rejected"] == {"field_mismatch": 1}
    # Later official timetable, same quotes now too old.
    card = next(folder.glob("*.md"))
    card.write_text(card.read_text().replace("19:00", "19:03"))
    assert smoke(folder)["rejected"] == {"stale_snapshot": 1}


@pytest.mark.parametrize("filename", ["HKJC_Odds_History.json", "HKJC_Exotic_Odds_History.json",
                                     "測試全日賽果.json", "Race_1_results.html"])
def test_broken_input_is_error_not_zero(meeting, filename):
    folder = meeting[0]
    path = folder / filename
    path.write_bytes(b"{")
    with pytest.raises(ValueError):
        cross.evaluate(folder.parent, DAY)


def test_known_prices_dividends_and_third_dead_heat(meeting):
    folder, w, x, result, save = meeting
    race = result["1"]
    for i in (2, 3):
        race["results"][i]["pos"] = "3DH"
    for i in (1, 2):
        race["dividends"]["QPL"].append({"combination": f"{i},4", "dividend_hkd_per_10": 80})
    save()
    rows, skipped = cross._meeting(folder)
    assert not skipped and len(rows) == 1
    delta, bets = cross._score(rows[0])
    assert delta == pytest.approx([0] * 4, abs=1e-14)
    # All 21 pairs meet the frozen thresholds with uniform WIN and odds 30.
    assert len(bets["QIN"]) == len(bets["QPL"]) == 21
    assert sum(b[0] for b in bets["QIN"]) == 1
    assert sum(b[1] for b in bets["QIN"]) == 21  # $210 / $10, including stake
    assert sum(b[0] for b in bets["QPL"]) == 5
    judged = cross._judge({DAY: rows, "2027-01-10": rows}, 150)
    paper = judged["paper"]["QIN"]
    assert (paper["bets"], paper["hits"], paper["roi"], paper["ci95"]) == (42, 2, 0, [0, 0])
    assert paper["mean_ev"] == pytest.approx(30 / 21 - 1)


@pytest.mark.parametrize("bad", [0, 1, 2, 3, None])
def test_all_four_t_bounds_must_pass(monkeypatch, bad):
    # Paired-day sums [1,3], not means over individual races.
    monkeypatch.setattr(cross, "_score", lambda row: (row, {"QIN": [], "QPL": []}))
    day1, day2 = [[1.] * 4], [[1.] * 4] * 3
    if bad is not None:
        day1[0][bad] = -10
    # Constant sums on the other exponents, one with a wide interval.
    day1[0] = [3 if i != bad else v for i, v in enumerate(day1[0])]
    report = cross._judge({"2027-01-06": day1, "2027-01-10": day2}, 150)
    assert report["passed"] is (bad is None)
    if bad is not None:
        assert report["lower"][bad] == pytest.approx(-3.5 - 63.6567411629 * 6.5, rel=1e-9)
    assert all(report["lower"][i] == 3 for i in range(4) if i != bad)
    assert report["paper"]["QIN"]["roi"] is None


def test_whole_day_two_frozen_looks_and_delivery_retry(tmp_path, monkeypatch):
    entry = next(t for t in tracker.FORWARD_TESTS if t.key == "crosspool_qin")
    assert entry.minimum == 150 and entry.since == "2027-01-02"
    entry = replace(entry, since="")   # inactive state must not open data
    monkeypatch.setattr(tracker, "FORWARD_TESTS", (entry,))
    monkeypatch.setattr(tracker, "_registered_child", lambda timeout: ({}, [], {}))
    def remind(send):
        tracker.remind(state, root=tmp_path, ledger_path=None, notify=send, persist=lambda: None)
    state, sent, calls = {}, [], []
    def judged(days, minimum):
        calls.append((minimum, sum(map(len, days.values())), max(days)))
        return {"count": calls[-1][1], "until": max(days), "passed": False,
                "lower": [-.01] * 4, "paper": {}, "line": str(calls[-1])}
    monkeypatch.setattr(cross, "_judge", judged)
    def broken(*a):
        raise AssertionError("inactive tracker opened data")
    monkeypatch.setattr(cross, "_meeting", broken)
    (tmp_path / (DAY + "_ShaTin")).mkdir()
    remind(lambda m: pytest.fail(m))
    assert not tracker.refresh_errors(state)
    assert tracker.progress(entry, root=tmp_path, ledger={}, state=state)["count"] is None
    entry = replace(entry, since=DAY)
    monkeypatch.setattr(tracker, "FORWARD_TESTS", (entry,))
    dates = ["2027-01-06", "2027-01-10", "2027-01-13", "2027-01-17", "2027-01-20"]
    counts = dict(zip(dates, [149, 3, 1047, 8, 20]))
    monkeypatch.setattr(cross, "_meeting", lambda path: ([None] * counts[path.name[:10]], {}))
    remind(lambda m: pytest.fail(m))
    assert not calls
    (tmp_path / (dates[1] + "_ShaTin")).mkdir()
    remind(lambda m: False)
    assert calls == [(150, 152, dates[1])]
    remind(lambda m: sent.append(m) or True)
    assert len(sent) == 1 and tracker.progress(entry, root=tmp_path, ledger={}, state=state)["minimum"] == 1200
    for day in dates[2:]:
        (tmp_path / (day + "_ShaTin")).mkdir()
    remind(lambda m: sent.append(m) or True)
    assert calls == [(150, 152, dates[1]), (1200, 1207, dates[3])]
    assert len(sent) == 2
    monkeypatch.setattr(cross, "_meeting", broken)
    remind(lambda m: pytest.fail(m))
    final = tracker.progress(entry, root=tmp_path, ledger={}, state=state)
    assert final["status"] == "decided" and final["count"] == 1207
    assert not tracker.refresh_errors(state)


def test_exploratory_period_forbidden_even_on_manual_replay(tmp_path):
    with pytest.raises(ValueError):
        cross.evaluate(tmp_path, "2027-01-01")
    with pytest.raises(OSError):
        cross.evaluate(tmp_path / "absent", DAY)


def test_strict_ev_threshold_at_equal_prices(meeting):
    race = cross._meeting(meeting[0])[0][0]
    _, prices, _, _ = race
    for pool, boundary in [("QIN", 25.2), ("QPL", 8.4)]:
        prices[pool] = dict.fromkeys(prices[pool], boundary)
    deltas, tickets = cross._score(race)
    assert deltas == [0.] * 4
    assert tickets == {"QIN": [], "QPL": []}
    for pool in cross.POOLS:
        prices[pool][1, 2] += .001
        prices[pool][1, 3] -= .001
    _, tickets = cross._score(race)
    assert all(len(bets) == 1 and bets[0][0] for bets in tickets.values())


def test_nonuniform_harville_and_partial_book_measured_independently(meeting):
    win, prices, winner, payouts = cross._meeting(meeting[0])[0][0]
    del prices["QIN"][2, 7]
    for n in win:
        win[n] = 2 + n * n
    for pair in prices["QIN"]:
        prices["QIN"][pair] = 5 + math.prod(pair)
    p = {n: o ** -1.085 for n, o in win.items()}
    total = sum(p.values())
    p = {n: value / total for n, value in p.items()}
    def first_two(i, j):
        return p[i] * p[j] ** .81 / sum(v ** .81 for k, v in p.items() if k != i)
    def first_three(i, j, k):
        return first_two(i, j) * p[k] ** .65 / sum(v ** .65 for m, v in p.items() if m not in (i, j))
    ordered = [(set(order), first_three(*order)) for order in itertools.permutations(p, 3)]
    predicted = {pair: first_two(*pair) + first_two(*reversed(pair)) for pair in prices["QIN"]}
    qp = {pair: sum(v for order, v in ordered if set(pair) <= order) for pair in prices["QPL"]}
    observed, tickets = cross._score((win, prices, winner, payouts))
    expected = []
    for e in [1, 1.05, 1.10, 1.15]:
        q = {pair: o ** -e for pair, o in prices["QIN"].items()}
        z = sum(q.values())
        q = {pair: v / z for pair, v in q.items()}
        m = {pair: math.sqrt(v * q[pair]) for pair, v in predicted.items()}
        expected.append(math.log(m[winner] / sum(m.values()) / q[winner]))
    assert observed == pytest.approx(expected, abs=1e-12)
    for pool, probabilities, cutoff in [("QIN", predicted, .02), ("QPL", qp, .05)]:
        expected_ev = sorted(p * prices[pool][pair] - 1 for pair, p in probabilities.items()
                             if p >= cutoff and p * prices[pool][pair] - 1 > .2)
        assert sorted(b[2] for b in tickets[pool]) == pytest.approx(expected_ev, abs=1e-12)


def test_tracker_read_error_visible_retry_then_recover(meeting, monkeypatch):
    folder, _, _, _, save = meeting
    entry = replace(next(t for t in tracker.FORWARD_TESTS if t.key == "crosspool_qin"), since=DAY)
    monkeypatch.setattr(tracker, "FORWARD_TESTS", (entry,))
    monkeypatch.setattr(tracker, "_registered_child", lambda timeout: ({}, [], {}))
    state = {}
    args = dict(root=folder.parent, ledger_path=None, notify=lambda m: pytest.fail(m))
    (folder / cross.source.EXOTIC_HISTORY).write_text("{")
    tracker.remind(state, **args)
    progress = lambda: tracker.progress(entry, root=folder.parent, ledger={}, state=state)
    assert entry.key in tracker.refresh_errors(state)
    assert progress()["count"] is None and progress()["status"] == "error"
    save()
    tracker.remind(state, **args)
    assert progress()["count"] == 1 and not tracker.refresh_errors(state)


def test_partial_meeting_at_threshold_waits_for_rest_of_raceday(tmp_path, monkeypatch):
    dates = ["2027-01-06", "2027-01-10"]
    for day in dates:
        (tmp_path / (day + "_ShaTin")).mkdir()
    monkeypatch.setattr(cross, "_meeting", lambda p: (([None] * 148, {}) if p.name.startswith(DAY)
                                                     else ([None] * 3, {p.name + "/R4": "missing_result"})))
    monkeypatch.setattr(cross, "_judge", lambda *a: pytest.fail("froze unfinished race day"))
    monkeypatch.setattr(cross, "hk_today", lambda: cross.date.fromisoformat(dates[1]))
    assert cross.evaluate(tmp_path, DAY)["decisions"] == {}


def test_aliases_and_unconfirmed_dividends_do_not_count(meeting):
    folder, win, _, result, save = meeting
    win["snapshots"][0]["races"]["1"]["runners"]["01"] = {"win": 8}
    save()
    assert smoke(folder)["rejected"] == {"field_mismatch": 1}
    del win["snapshots"][0]["races"]["1"]["runners"]["01"]
    result["1"]["dividends_verified"] = False
    save()
    assert smoke(folder)["rejected"] == {"missing_dividend": 1}


def test_first_look_survives_corrupt_later_day_and_notification_failure(meeting, monkeypatch):
    folder = meeting[0]
    rows, _ = cross._meeting(folder)
    for day in ["2027-01-10", "2027-01-13"]:
        (folder.parent / (day + "_ShaTin")).mkdir()
    def collect(path):
        if "01-13" in path.name:
            raise ValueError("corrupt later history")
        return rows * 76, {}
    monkeypatch.setattr(cross, "_meeting", collect)
    test = replace(next(t for t in tracker.FORWARD_TESTS if t.key == "crosspool_qin"), since=DAY)
    monkeypatch.setattr(tracker, "FORWARD_TESTS", (test,))
    monkeypatch.setattr(tracker, "_registered_child", lambda timeout: ({}, [], {}))
    state, sent = {}, []
    def offline(message):
        sent.append(message)
        raise OSError("mock unsent")
    args = dict(root=folder.parent, ledger_path=None, persist=lambda: None)
    tracker.remind(state, notify=offline, **args)
    assert test.key in tracker.refresh_errors(state)
    frozen = state[tracker.STATE_KEY]["crosspool_judgments"]["150"]
    assert frozen["count"] == 152 and frozen["until"] == "2027-01-10"
    assert len(sent) == 1 and not frozen.get("notified")
    monkeypatch.setattr(cross, "_judge", lambda *a: pytest.fail("rejudged"))
    tracker.remind(state, notify=lambda m: sent.append(m) or True, **args)
    assert sent == [sent[0], sent[0]] and frozen["notified"]


def test_html_fallback_and_conflicting_sources(meeting):
    folder, _, _, result, save = meeting
    structured = result["1"].pop("dividends")
    save()
    rows = "".join(f"<tr><td>{title}</td><td>{e['combination']}</td><td>{e['dividend_hkd_per_10']}</td></tr>"
                   for title, key in [("連贏", "QIN"), ("位置Q", "QPL")] for e in structured[key])
    html = (f'<div class="raceMeeting_select">賽事日期：06/01/2027 沙田</div><div class="race_tab">第1場</div>'
            f'<div class="dividend_tab"><table><thead><tr><th>勝出組合</th></tr></thead><tbody>{rows}</tbody></table></div>')
    path = folder / "Race_1_results.html"
    path.write_text(html)
    assert smoke(folder)["count"] == 1
    result["1"]["dividends"] = structured
    save()
    path.write_text(html.replace(">210<", ">211<"))
    with pytest.raises(ValueError, match="conflicting"):
        smoke(folder)


@pytest.mark.parametrize("kind", ["at_cutoff", "late_sell", "legacy_clock", "future_update", "ambiguous", "unchanged_quotes"])
def test_capture_precision_and_latest_usable_pair(meeting, kind):
    folder, ordinary, exotic, _, save = meeting
    for doc in (ordinary, exotic):
        snap = doc["snapshots"][0]
        snap["captured_at"] = at("18:50:00")
    ordinary["snapshots"][0]["races"]["1"]["win_updated"] = at("18:50:00")
    for pool in exotic["snapshots"][0]["races"]["1"].values():
        pool["oddsLastUpdateTime"] = at("18:50:00")
    if kind == "unchanged_quotes":  # In-window capture; all three prices last changed 1s before the window.
        ordinary["snapshots"][0]["races"]["1"]["win_updated"] = at("18:49:59")
        for pool in exotic["snapshots"][0]["races"]["1"].values():
            pool["oddsLastUpdateTime"] = at("18:49:59")
    if kind in ("late_sell", "ambiguous"):
        snap = copy.deepcopy(ordinary["snapshots"][0])
        if kind == "late_sell":
            snap["captured_at"] = POST
        snap["races"]["1"]["runners"]["1"]["win"] = 9
        ordinary["snapshots"].append(snap)
    elif kind in ("legacy_clock", "future_update"):
        snap = exotic["snapshots"][0]
        if kind == "future_update":
            snap["captured_at"] = at("18:50:00.000000")
        snap["races"]["1"]["QIN"]["oddsLastUpdateTime"] = at("18:50:00.500")
    save()
    reason = {"future_update": "future_update", "ambiguous": "ambiguous_snapshot"}.get(kind)
    assert smoke(folder) == ({"count": 0, "rejected": {reason: 1}} if reason else {"count": 1, "rejected": {}})


def test_final_alpha_and_paper_bootstrap_cover_whole_days(monkeypatch):
    monkeypatch.setattr(cross, "_score", lambda d: ([d] * 4, {"QIN": [], "QPL": []}))
    record = cross._judge({DAY: [1], "2027-01-10": [3]}, 1200)
    assert record["alpha"] == .02
    # t(df=1) is Cauchy; mean=2, standard error=1.
    assert record["lower"] == pytest.approx([2 - 1 / math.tan(math.pi * .02)] * 4)
    paper = cross._paper([[(True, 3., .25)], [(False, 0., .3)] * 3, []])
    assert paper["roi"] == -.25 and paper["profit_u"] == -1 and paper["mean_ev"] == pytest.approx(.2875)
    assert paper["ci95"] == [-1., 2.]


def test_missing_dividend_value_is_a_race_exclusion(meeting):
    folder, _, _, result, save = meeting
    result["1"]["dividends"]["QIN"][0]["dividend_hkd_per_10"] = None
    save()
    assert smoke(folder)["rejected"] == {"missing_dividend": 1}


def test_third_dead_heat_settles_from_retained_official_page(meeting):
    import gzip
    import hashlib
    folder, _, _, result, save = meeting
    race = result["1"]
    for i in (2, 3):
        race["results"][i]["pos"] = "3DH"
    race["dividends"] = {"WIN": [{"combination": "1", "dividend_hkd_per_10": 70}]}
    pairs = [("連贏", "1,2")] + [("位置Q", pair) for pair in ("1,2", "1,3", "1,4", "2,3", "2,4")]
    table = "".join(f"<tr><td>{title}</td><td>{pair}</td><td>50</td></tr>" for title, pair in pairs)
    raw = (f'<div class="raceMeeting_select">賽事日期：06/01/2027 沙田</div><div class="race_tab">第1場</div>'
           f'<div class="dividend_tab"><table><thead><tr><th>勝出組合</th></tr></thead><tbody>{table}</tbody>'
           '</table></div>').encode()
    digest = hashlib.sha256(raw).hexdigest()
    race["result_page_sha256"] = digest
    save()
    directory = folder / "_official_results"
    directory.mkdir()
    page = directory / f"{digest}.html.gz"
    page.write_bytes(gzip.compress(raw))
    assert smoke(folder) == {"count": 1, "rejected": {}}
    page.write_bytes(gzip.compress(raw + b"x"))
    with pytest.raises(ValueError):
        smoke(folder)


def test_rejected_race_is_traceable_and_eligible_after_repair(meeting):
    folder, ordinary, _, _, save = meeting
    win = ordinary["snapshots"][0]["races"]["1"]
    win["win_status"] = "STOP_SELL"
    save()
    item = cross.evaluate(folder.parent, DAY)
    assert item["excluded_races"] == {folder.name + "/R1": "not_selling"}
    win["win_status"] = "START_SELL"
    save()
    result = cross.evaluate(folder.parent, DAY)
    assert result["count"] == 1 and result["excluded_races"] == {}


@pytest.mark.parametrize("reason", ["missing_result", "missing_dividend"])
@pytest.mark.parametrize("age,judged", [(0, False), (2, False), (3, True)])
def test_late_evidence_delays_freeze_for_three_days_only(tmp_path, monkeypatch, reason, age, judged):
    monkeypatch.setattr(cross, "_days", lambda *a: iter([("2027-01-06", [None] * 150, {"x/R9": reason})]))
    monkeypatch.setattr(cross, "_judge", lambda days, minimum: {"minimum": minimum})
    monkeypatch.setattr(cross, "hk_today", lambda: cross.date(2027, 1, 6) + cross.timedelta(days=age))
    assert bool(cross.evaluate(tmp_path, "2027-01-02")["decisions"]) is judged


def test_empty_waiting_day_blocks_later_day(tmp_path, monkeypatch):
    days = [("2027-03-01", [None] * 149, {}), ("2027-03-03", [], {"x/R1": "missing_result"}), ("2027-03-05", [None] * 8, {})]
    monkeypatch.setattr(cross, "_days", lambda *a: iter(days))
    monkeypatch.setattr(cross, "_judge", lambda *a: pytest.fail("froze around a waiting day"))
    monkeypatch.setattr(cross, "hk_today", lambda: cross.date(2027, 3, 5))
    assert cross.evaluate(tmp_path, "2027-01-02")["count"] == 157
