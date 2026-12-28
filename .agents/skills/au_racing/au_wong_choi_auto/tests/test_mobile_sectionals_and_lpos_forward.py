"""手機逐駒分段 parser／抓取守則，同 Lpos forward（EXP-20261116-20）凍結規格。"""
from __future__ import annotations

import gzip
import json
import statistics
import sys
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))
import au_lpos_forward as fwd  # noqa: E402
import au_lpos_common as common  # noqa: E402
import au_mobile_sectionals as ams  # noqa: E402


def _cell(label, secs, kmh):
    return (f'<div class="sectionals__speed-label">{label}</div> <div class="sectionals__speed-data">{secs}</div> '
            f'<div class="sectionals__speed-data">{kmh}</div>')


PAGE = ("<html>" + "x" * 100 + ' <div data-component="mobile-sectional-times"> '
        '<a class="sectionals__runner"> <div class="sectionals__runner-number">3</div> '
        '<div class="sectionals__runner-info">Fast &amp; Free (5)</div> '
        '<div class="sectionals__event-row"> <span class="sectionals__finishing-num">2</span> '
        '<span class="sectionals__finishing-starters"> of 10</span> '
        '<div class="sectionals__event-name">Moe</div> <div class="sectionals__track-conditions" x="y">Good 4</div> '
        '<div class="sectionals__event-info-row"> 03/11/2026, 1200m, 71.20s</div> '
        + _cell("400m", "11.5", "62.61") + " " + _cell("200m", "11.6", "62.07") + " " + _cell("Fnsh", "12.1", "59.50")
        + " " + _cell("1000m", "-", "-") +
        ' </div> </a> <script id="template-mobile-sectional-times"> {{x}} </script></html>')


def test_parse_reads_runner_run_and_cells():
    runners = ams.parse(PAGE)
    assert len(runners) == 1
    r = runners[0]
    assert (r["number"], r["name"], r["barrier"]) == (3, "Fast & Free", 5)
    run = r["runs"][0]
    assert run["date"] == "2026-11-03" and run["distance"] == 1200 and run["time"] == 71.20
    assert run["kmh"]["Fnsh"] == 59.50 and run["split"]["1000m"] is None
    expected = 200 * 3.6 / 62.61 + 200 * 3.6 / 62.07 + 200 * 3.6 / 59.50
    assert abs(ams.own_l600(run) - expected) < 1e-9


def test_own_l600_needs_all_three_cells():
    run = {"kmh": {"400m": 60.0, "200m": None, "Fnsh": 60.0}}
    assert ams.own_l600(run) is None


class _Resp:
    def __init__(self, code, body=b"", payload=None):
        self.status_code, self.content, self._payload = code, body, payload

    def json(self):
        return self._payload


class _Session:
    def __init__(self, responses):
        self.responses, self.urls = list(responses), []

    def get(self, url, timeout=0):
        self.urls.append(url)
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


ALLR = {"dates": [{"sections": [{"raceType": "horse", "meetings": [
    {"name": "Moe", "regionName": "Australia", "events": [{"id": 11, "raceNumber": 1}, {"id": 12, "raceNumber": 2}]},
    {"name": "Ascot", "regionName": "UK", "events": [{"id": 99, "raceNumber": 1}]}]}]}]}
GOOD = PAGE.encode() + b" " * ams.MIN_BYTES
EARLY = lambda: datetime(2026, 11, 20, 4, 30)  # noqa: E731


def test_fetch_stops_on_first_bad_page_without_retry(tmp_path):
    sleeps = []
    s = _Session([_Resp(200, payload=ALLR), _Resp(200, GOOD), _Resp(403, b"no")])
    st = ams.fetch(days_back=1, max_pages=50, today=date(2026, 11, 20), session=s, sleep=sleeps.append,
                   now=EARLY, root=tmp_path, log=lambda *_: None)
    assert st["state"] == "stopped" and "403" in st["stop_reason"] and st["fetched"] == 1
    assert len(s.urls) == 3 and all(x >= 25 for x in sleeps) and len(sleeps) == 2
    saved = json.loads(gzip.decompress((tmp_path / "AU_Mobile_Sectionals" / "2026-11-19" / "11.json.gz").read_bytes()))
    assert saved["venue"] == "Moe" and saved["race"] == 1 and saved["runners"][0]["name"] == "Fast & Free"


def test_coverage_interrupted_union_and_backfill(tmp_path):
    payload = json.loads(json.dumps(ALLR))
    events = payload["dates"][0]["sections"][0]["meetings"][0]["events"]
    for event in events:
        event["statusCode"] = "R"
    session = _Session([_Resp(200, payload=payload), _Resp(200, GOOD), _Resp(403)])
    kwargs = dict(days_back=1, max_pages=50, today=date(2026, 11, 20), root=tmp_path,
                  sleep=lambda _: None, now=EARLY, log=lambda *_: None)
    ams.fetch(session=session, **kwargs)
    path = tmp_path / "AU_Mobile_Sectionals" / "_coverage" / "2026-11-19.json"
    first = json.loads(path.read_text())
    assert first["interrupted"] and len(first["expected"]) == 2
    assert [e["event_id"] for e in first["missing"]] == [12]
    assert first["missing_rate_denominator"] == 1 and first["missing_rates"]["split.Fnsh"] == 0
    assert first["missing_rates"]["split.1000m"] == 1
    session = _Session([_Resp(200, GOOD)])
    ams.fetch(session=session, days=["2026-11-19"], coverage_only=True, **kwargs)
    assert len(session.urls) == 1 and session.urls[0].endswith("/mobile/12/1/")
    done = json.loads(path.read_text())
    assert not done["interrupted"] and done["coverage"] == 1 and not done["missing"]
    assert len(done["captured"]) == 2
    # A later incomplete API response cannot erase earlier expected races.
    ams.write_coverage(path.parent.parent, "2026-11-19", [done["expected"][0]], 0, "run", False)
    assert len(json.loads(path.read_text())["expected"]) == 2


def test_result_event_status_is_explicit():
    payload = json.loads(json.dumps(ALLR))
    events = payload["dates"][0]["sections"][0]["meetings"][0]["events"]
    events[0]["statusCode"] = "R"
    events[1]["statusCode"] = "B"
    selected, unknown = ams.result_events(payload)
    assert [e["event_id"] for e in selected] == [11] and unknown == 0
    del events[1]["statusCode"]
    assert ams.result_events(payload)[1] == 1


def test_fetch_stops_on_timeout_and_short_body(tmp_path):
    s = _Session([_Resp(200, payload=ALLR), TimeoutError("t")])
    st = ams.fetch(days_back=1, max_pages=50, today=date(2026, 11, 20), session=s, sleep=lambda _x: None,
                   now=EARLY, root=tmp_path, log=lambda *_: None)
    assert st["state"] == "stopped" and "TimeoutError" in st["stop_reason"]
    s = _Session([_Resp(200, payload=ALLR), _Resp(200, b"tiny")])
    st = ams.fetch(days_back=1, max_pages=50, today=date(2026, 11, 20), session=s, sleep=lambda _x: None,
                   now=EARLY, root=tmp_path, log=lambda *_: None)
    assert st["state"] == "stopped" and st["fetched"] == 0


def test_fetch_refuses_outside_window_and_respects_cap_and_existing(tmp_path):
    s = _Session([])
    st = ams.fetch(days_back=1, max_pages=50, today=date(2026, 11, 20), session=s, sleep=lambda _x: None,
                   now=lambda: datetime(2026, 11, 20, 22, 30), root=tmp_path)
    assert st["state"] == "outside_window" and s.urls == []
    day = tmp_path / "AU_Mobile_Sectionals" / "2026-11-19"
    day.mkdir(parents=True)
    (day / "11.json.gz").write_bytes(gzip.compress(b"{}"))
    s = _Session([_Resp(200, payload=ALLR), _Resp(200, GOOD)])
    st = ams.fetch(days_back=1, max_pages=1, today=date(2026, 11, 20), session=s, sleep=lambda _x: None,
                   now=EARLY, root=tmp_path, log=lambda *_: None)
    assert st["skipped_existing"] == 1 and st["fetched"] == 1 and st["state"] == "ok"


def test_fetch_never_goes_before_forward_start(tmp_path):
    s = _Session([])
    st = ams.fetch(days_back=8, max_pages=50, today=date(2026, 11, 17), session=s, sleep=lambda _x: None,
                   now=EARLY, root=tmp_path)
    assert s.urls == [] and st["fetched"] == 0


def test_lpos_spec_is_frozen():
    assert fwd.EXPERIMENT_ID == "EXP-20261116-20" and fwd.WEIGHT == 0.10 and fwd.TARGET_RACES == 2500
    assert fwd.START_DATE == "2026-11-17" and fwd.LAST_N == 4
    assert (fwd.LPOS_A, fwd.LPOS_B) == (-1.1008497873571432, -0.10976351609298357)


def test_prerace_snapshot_requires_identity_and_strict_pre_score_capture():
    score = datetime.fromisoformat("2026-12-16T10:00:00+11:00")
    jump = datetime.fromisoformat("2026-12-16T13:00:00+11:00")
    record = {"event_id": 11, "day": "2026-12-16", "fetched_at": "2026-12-16T04:30:00+11:00", "runners": []}
    check = lambda rec, **kw: common.valid_prerace_snapshot(  # noqa: E731
        rec, event_id=11, race_day="2026-12-16", scored_at=kw.get("score", score), jump_at=kw.get("jump", jump))
    assert check(record)
    assert not check({**record, "fetched_at": score.isoformat()})
    assert not check({**record, "fetched_at": "2026-12-16T04:30:00"})
    assert not check({**record, "event_id": 12})
    assert not check({**record, "day": "2026-12-15"})
    assert not check({**record, "fetched_at": "2026-12-16T14:00:00+11:00"})
    assert not check(record, score=datetime.fromisoformat("2026-12-16T14:00:00+11:00"))
    assert not check(record, score=score.replace(tzinfo=None))


def test_run_lpos_formula_and_avg4_uses_only_prior_runs():
    run = {"date": "2026-11-01", "kmh": {"400m": 60.0, "200m": 60.0, "Fnsh": 60.0}}  # 本駒 L600 = 36.0
    fg = {"race_l600": 35.5, "pos800": 3, "starters": 9}
    expected = -(36.0 - 35.5) - (fwd.LPOS_A + fwd.LPOS_B * (2 / 8))
    assert abs(fwd.run_lpos(run, fg) - expected) < 1e-9
    assert fwd.run_lpos(run, {"race_l600": None, "pos800": 3, "starters": 9}) is None
    runs = [dict(run, date=d) for d in ("2026-11-20", "2026-11-01", "2026-10-01", "2026-09-01", "2026-08-01", "2026-07-01")]
    fgs = {d: fg for d in ("2026-11-20", "2026-11-01", "2026-10-01", "2026-09-01", "2026-08-01", "2026-07-01")}
    assert abs(fwd.lpos_avg4(runs, fgs, "2026-11-20") - expected) < 1e-9   # 同日嗰仗唔計，最多 4 仗


def test_candidate_is_baseline_when_no_feature_and_moves_by_weight_sd():
    bases = [70.0, 65.0, 60.0, 55.0]
    assert fwd.candidate_scores(bases, [None] * 4) == bases
    cand = fwd.candidate_scores(bases, [1.0, None, None, -1.0])
    sd = statistics.pstdev(bases)
    assert abs(cand[0] - (70.0 + 0.10 * sd * 1.0)) < 1e-9 and cand[1] == 65.0 and abs(cand[3] - (55.0 - 0.10 * sd)) < 1e-9


def test_formguide_runs_reads_race_l600_and_position_skipping_trials():
    text = ("[3] Fast & Free (5)\n"
            "Moe R2 2026-11-01 1200m cond:Good $32000 J Doe (4) 58.0kg 3rd@800m 2nd@400m. margin:0.5L starters:9 "
            "finish:2/9 RaceClass:[MDN] WinningTime:1:11.200 RaceL600:35.500 PF[Source: sportsbet_race_context L600 Delta: 0.4]\n"
            "Moe **(TRIAL)** R9 2026-10-20 800m cond:None $0 starters:8 finish:3/8 RaceL600:34.000\n")
    fg = fwd.formguide_runs(text)
    (name, runs), = fg.items()
    assert runs == {"2026-11-01": {"race_l600": 35.5, "pos800": 3, "starters": 9}}


def test_bad_race_l600_is_local_to_one_run(caplog):
    from au_racing_engine.data_prep import _formguide_run_context

    run = "Moe R2 2026-11-01 1200m cond:Good 3rd@800m starters:9"
    broken = run + " RaceL600:34..5"
    other = run.replace("11-01", "10-01") + " RaceL600:35.50"
    text = "[1] Alpha (1)\n" + broken + "\n" + other + "\n[2] Beta (2)\n" + run
    expected = {"race_l600": None, "pos800": 3, "starters": 9}
    for _ in range(2):
        rows = fwd.formguide_runs(text)
        assert rows["alpha"] == {"2026-11-01": expected, "2026-10-01": dict(expected, race_l600=35.5)}
        assert rows["beta"] == {"2026-11-01": expected}
    assert "34..5" in caplog.text and "RaceL600" in caplog.text
    assert "race_l600" not in _formguide_run_context(broken)
    assert _formguide_run_context(other)["race_l600"] == 35.5


# ---------------------------------------------------------------- EXP-20261120-87 回填
def _meeting(root, day, venue, races):
    d = root / f"{day} {venue} Race 1-{max(races)}"
    d.mkdir(parents=True)
    for r in races:
        (d / f"Race_{r}_Logic.json").write_text("{}")


def test_backfill_only_fetches_analysed_races_and_lists_events(tmp_path):
    _meeting(tmp_path, "2026-08-10", "Moe", [2])
    s = _Session([_Resp(200, payload=ALLR), _Resp(200, GOOD)])
    st = ams.fetch(days_back=0, max_pages=50, today=date(2026, 11, 20), session=s, sleep=lambda _x: None,
                   now=EARLY, root=tmp_path, log=lambda *_: None, days=["2026-08-09", "2026-08-10"],
                   only_analysed=True)
    assert st["state"] == "ok" and st["fetched"] == 1
    assert s.urls[0].endswith("/2026-08-10") and s.urls[1].endswith("/mobile/12/1/")   # 08-09 冇分析 → 唔問
    listed = json.loads((tmp_path / "AU_Mobile_Sectionals" / "2026-08-10" / "_events.json").read_text())
    assert [e["event_id"] for e in listed] == [12]
    s2 = _Session([])                                   # 已列齊又抓齊 → 連 AllRacing 都唔再問
    st2 = ams.fetch(days_back=0, max_pages=50, today=date(2026, 11, 20), session=s2, sleep=lambda _x: None,
                    now=EARLY, root=tmp_path, days=["2026-08-10"], only_analysed=True)
    assert s2.urls == [] and st2["skipped_existing"] == 1


def test_fetch_stops_when_window_closes_mid_run(tmp_path):
    times = iter([datetime(2026, 11, 20, 8, 59), datetime(2026, 11, 20, 8, 59), datetime(2026, 11, 20, 9, 0)])
    s = _Session([_Resp(200, payload=ALLR), _Resp(200, GOOD)])
    st = ams.fetch(days_back=1, max_pages=50, today=date(2026, 11, 20), session=s, sleep=lambda _x: None,
                   now=lambda: next(times, datetime(2026, 11, 20, 9, 1)), root=tmp_path, log=lambda *_: None)
    assert st["state"] == "window_closed" and st["fetched"] <= 1


def test_venue_prefix_match():
    wanted = {("sandown", 3), ("pakenhamsynthetic", 1)}
    assert ams.matches_analysed({"venue": "Sandown Hillside", "race": 3}, wanted)
    assert ams.matches_analysed({"venue": "Pakenham Synthetic", "race": 1}, wanted)
    assert not ams.matches_analysed({"venue": "Sandown Hillside", "race": 4}, wanted)
    assert not ams.matches_analysed({"venue": "Moe", "race": 3}, wanted)


def test_backfill_range_excludes_weight_fitting_window():
    days = ams.backfill_days()
    assert days[0] == "2026-08-05" and days[-1] == "2026-11-05" and len(days) == 93


def test_backfill_status_does_not_look_at_results_until_complete(tmp_path, monkeypatch):
    import au_lpos_backfill as B
    _meeting(tmp_path, "2026-08-10", "Moe", [1, 2])
    called = []
    monkeypatch.setattr(B.fwd, "evaluate", lambda races: called.append(1) or {"verdict": "X"})
    monkeypatch.setattr(B, "collect", lambda root: ([], {}))
    monkeypatch.setattr(B.ams, "backfill_days", lambda: ["2026-08-10"])
    out = tmp_path / "status.json"
    B.main(["--data-root", str(tmp_path), "--output", str(out)])
    st = json.loads(out.read_text())
    assert st["state"] == "collecting" and "evaluation" not in st and called == []
    assert st["target_races"] == 2 and st["races_collected"] == 0
    day = tmp_path / "AU_Mobile_Sectionals" / "2026-08-10"
    day.mkdir(parents=True)
    (day / "_events.json").write_text(json.dumps([{"event_id": 1}, {"event_id": 2}]))
    for e in (1, 2):
        (day / f"{e}.json.gz").write_bytes(gzip.compress(b"{}"))
    B.main(["--data-root", str(tmp_path), "--output", str(out)])
    st = json.loads(out.read_text())
    assert st["state"] == "evaluated" and st["evaluation"] == {"verdict": "X"} and called == [1]
    B.main(["--data-root", str(tmp_path), "--output", str(out)])        # 凍結：唔會再判
    assert called == [1]


def test_coverage_failures_are_advisory(tmp_path, monkeypatch):
    folder = tmp_path / "AU_Mobile_Sectionals" / "2026-11-19"
    folder.mkdir(parents=True)
    (folder / "999.json.gz").write_bytes(gzip.compress(b"{}")[:-3])
    (folder / "998.json.gz").write_bytes(gzip.compress(b"broken json"))
    warnings = []
    s = _Session([_Resp(200, payload=ALLR), _Resp(200, GOOD), _Resp(200, GOOD)])
    monkeypatch.setattr(ams, "write_coverage", lambda *a: (_ for _ in ()).throw(OSError("disk")))
    st = ams.fetch(days_back=1, max_pages=5, today=date(2026, 11, 20), session=s,
                   sleep=lambda _: None, now=EARLY, root=tmp_path, log=warnings.append)
    assert st["state"] == "ok" and st["fetched"] == 2
    assert any("coverage" in x for x in warnings)
    assert len(ams.load_day("2026-11-19", tmp_path)) == 2


def test_backfill_rejects_wrong_day_and_preserves_existing_pages(tmp_path):
    base = tmp_path / "AU_Mobile_Sectionals"
    folder = base / "2026-11-19"
    folder.mkdir(parents=True)
    coverage = base / "_coverage" / "2026-11-19.json"
    coverage.parent.mkdir()
    events = [{"event_id": n, "venue": "Moe", "race": n} for n in (11, 12, 13)]
    data = {"day": "2026-11-18", "missing": events, "expected": events, "unknown_status_count": 0}
    coverage.write_text(json.dumps(data))
    kwargs = dict(days_back=1, max_pages=5, today=date(2026, 11, 20), root=tmp_path,
                  days=["2026-11-19"], coverage_only=True, sleep=lambda _: None, now=EARLY)
    s = _Session([])
    assert ams.fetch(session=s, **kwargs)["state"] == "ok" and not s.urls
    data["day"] = "2026-11-19"
    coverage.write_text(json.dumps(data))
    (folder / "11.json.gz").write_bytes(b"existing")
    (folder / "12.html.gz").write_bytes(b"existing html")
    s = _Session([_Resp(200, GOOD)])
    assert ams.fetch(session=s, **kwargs)["fetched"] == 1
    assert (folder / "11.json.gz").read_bytes() == b"existing"
    assert (folder / "12.html.gz").read_bytes() == b"existing html"
    assert "/13/" in s.urls[0]


def test_result_events_excludes_trials_and_unknown_codes(tmp_path):
    payload = json.loads(json.dumps(ALLR))
    meeting = payload["dates"][0]["sections"][0]["meetings"][0]
    meeting["events"] = [{"id": 1, "raceNumber": 1, "statusCode": "R", "name": "Barrier Trial"},
                         {"id": 2, "raceNumber": 2, "statusCode": "X"},
                         {"id": 3, "raceNumber": 3, "statusCode": "B"}]
    assert ams.result_events(payload) == ([], 1)
    ams.write_coverage(tmp_path, "2026-12-16", [], 1, "run", False)
    assert json.loads((tmp_path / "_coverage/2026-12-16.json").read_text())["expected_unknown"]


def test_coverage_union_is_locked_across_processes(tmp_path):
    import multiprocessing
    processes = [multiprocessing.Process(target=ams.write_coverage,
                  args=(tmp_path, "2026-12-16", [{"event_id": n}], 0, "run", False))
                 for n in range(12)]
    for process in processes:
        process.start()
    for process in processes:
        process.join()
        assert process.exitcode == 0
    data = json.loads((tmp_path / "_coverage/2026-12-16.json").read_text())
    assert len(data["expected"]) == 12


def test_corrupt_previous_coverage_is_not_overwritten(tmp_path):
    path = tmp_path / "AU_Mobile_Sectionals/_coverage/2026-11-19.json"
    path.parent.mkdir(parents=True)
    path.write_text("broken")
    s = _Session([_Resp(200, payload=ALLR), _Resp(200, GOOD), _Resp(200, GOOD)])
    logs = []
    st = ams.fetch(days_back=1, max_pages=5, today=date(2026, 11, 20), session=s,
                   sleep=lambda _: None, now=EARLY, root=tmp_path, log=logs.append)
    assert st["state"] == "ok" and st["fetched"] == 2
    assert path.read_text() == "broken" and any("coverage" in x for x in logs)


def test_empty_current_list_is_unknown_even_with_full_old_union(tmp_path):
    ams.write_coverage(tmp_path, "2026-12-16", [{"event_id": 1}], 0, "run", False)
    ams.write_coverage(tmp_path, "2026-12-16", [], 0, "run", False)
    assert json.loads((tmp_path / "_coverage/2026-12-16.json").read_text())["expected_unknown"]


def test_backfill_skips_malformed_missing_entries(tmp_path):
    base = tmp_path / "AU_Mobile_Sectionals"
    (base / "2026-11-19").mkdir(parents=True)
    coverage = base / "_coverage" / "2026-11-19.json"
    coverage.parent.mkdir()
    coverage.write_text(json.dumps({"day": "2026-11-19", "missing": [{}], "expected": [], "unknown_status_count": 0}))
    logs, s = [], _Session([])
    st = ams.fetch(days_back=1, max_pages=5, today=date(2026, 11, 20), root=tmp_path, days=["2026-11-19"],
                   coverage_only=True, sleep=lambda _: None, now=EARLY, session=s, log=logs.append)
    assert st["state"] == "ok" and not s.urls and any("coverage" in x for x in logs)


def test_prerace_cache_cap_no_overwrite_and_strict_cutoff(tmp_path, monkeypatch):
    from zoneinfo import ZoneInfo
    monkeypatch.setattr(ams, "PRERACE_MAX_PAGES", 1)
    today = date(2026, 11, 20)
    folder = tmp_path / "AU_Mobile_Sectionals/_prerace/2026-11-20"
    folder.mkdir(parents=True)
    original = gzip.compress(b'{"fetched_at":"2026-11-20T04:00:00+11:00"}')
    (folder / "11.json.gz").write_bytes(original)
    payload = json.loads(json.dumps(ALLR))
    events = payload["dates"][0]["sections"][0]["meetings"][0]["events"]
    events.extend([{"id": 13, "raceNumber": 3}, {"id": 14, "raceNumber": 4, "isTrial": True}])
    s = _Session([_Resp(200, payload={"dates": []}), _Resp(200, payload=payload), _Resp(200, GOOD)])
    sleeps = []
    st = ams.fetch(days_back=1, max_pages=1, today=today, session=s, sleep=sleeps.append,
                   now=EARLY, root=tmp_path, log=lambda *_: None)
    assert st["state"] == "ok" and st["fetched"] == 0
    assert (folder / "11.json.gz").read_bytes() == original
    assert (folder / "12.json.gz").exists() and not (folder / "13.json.gz").exists()
    assert not (tmp_path / "AU_Mobile_Sectionals/2026-11-20").exists()
    assert sleeps == [25.0, 25.0]
    cutoff = datetime(2026, 11, 20, 4, 30, tzinfo=ZoneInfo("Australia/Sydney"))
    assert len(ams.load_prerace(today.isoformat(), cutoff, tmp_path)) == 1
    assert len(ams.load_prerace(today.isoformat(), cutoff.replace(minute=31), tmp_path)) == 2


def test_prerace_failure_and_disabled_preserve_forward_status(tmp_path, monkeypatch):
    import time
    monkeypatch.setattr(time, "time", lambda: 1_800_000_000)

    # The coverage writer calls datetime.now directly for updated_at.
    # Freeze it too so both snapshots are byte-identical across a second boundary.
    class CoverageClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return EARLY().replace(tzinfo=tz)

    monkeypatch.setattr(ams, "datetime", CoverageClock)
    payload = {"dates": []}
    args = dict(days_back=1, max_pages=10, today=date(2026, 11, 20), sleep=lambda _: None, now=EARLY)
    logs = []
    enabled = _Session([_Resp(200, payload=payload), _Resp(403)])
    st = ams.fetch(root=tmp_path / "on", session=enabled, log=logs.append, **args)
    assert st["state"] == "ok" and any("HTTP 403" in x for x in logs)
    monkeypatch.setattr(ams, "PRERACE_FETCH", False)
    disabled = _Session([_Resp(200, payload=payload)])
    other = ams.fetch(root=tmp_path / "off", session=disabled, log=lambda *_: None, **args)
    assert json.dumps(st).encode() == json.dumps(other).encode()
    assert len(disabled.urls) == 1
    assert (tmp_path / "on/AU_Mobile_Sectionals/_coverage/2026-11-19.json").read_bytes() == (tmp_path / "off/AU_Mobile_Sectionals/_coverage/2026-11-19.json").read_bytes()
