"""晚更重試（I241）：今晚已分析好嘅場次只核對同補賠率；有任何唔肯定就照舊重做。"""
import json
import os
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import au_daily_schedule as S  # noqa: E402

DAY, REVIEW = "2026-12-27", date(2026, 12, 26)
VENUES = ("Randwick", "Flemington")
FIELD = {"1": ("Alpha", "J One", "3"), "2": ("Bravo", "J Two", "1")}


def _state(going="Good 4", field=FIELD):
    return {"going": going, "scratched": [], "field": sorted(field),
            "jockeys": {n: j for n, (_, j, _b) in field.items()},
            "barriers": {n: b for n, (_, _j, b) in field.items()}}


class Night:
    def __init__(self, root, monkeypatch):
        self.root, self.logs, self.patch = root / "AU", root / "logs", monkeypatch
        self.logs.mkdir()
        self.first = datetime.now().astimezone() - timedelta(hours=3)
        self.live = {}
        self.redone, self.completed, self.odds_calls = [], [], []
        self.unpriced = {}
        self.folders = {venue: self.root / f"{DAY} {venue} Race 1-2" for venue in VENUES}
        for venue, folder in self.folders.items():
            folder.mkdir(parents=True)
            self.live[folder.name] = {1: _state(), 2: _state()}
            for race in (1, 2):
                rows = "".join(f"{n}. {h} ({b})\n" for n, (h, _, b) in FIELD.items())
                (folder / f"12-27 Race {race} Racecard.md").write_text(rows)
                (folder / f"Race_{race}_Auto_Analysis.md").write_text("# ok")
                (folder / f"Race_{race}_Auto_Scoring.csv").write_text("horse,score\nAlpha,1\n")
                (folder / f"Race_{race}_Logic.json").write_text(json.dumps({
                    "race_analysis": {"going": "Good 4"},
                    "horses": {n: {"horse_name": h, "jockey": j, "barrier": b} for n, (h, j, b) in FIELD.items()}}))
        self.previous = {
            "mode": "evening", "review_day": REVIEW.isoformat(), "status": "partial",
            "started_at": (self.first + timedelta(minutes=1)).isoformat(),
            "code_version": {"commit": "abc1234", "engine_dirty": None},
            "meetings_processed": [{"meeting": f.name, "status": "analysed"} for f in self.folders.values()],
            "steps": [{"step": "ingest-results", "status": "start"}, {"step": "ingest-results", "status": "ok"},
                      *({"step": "ra-ratings", "status": "ok", "meeting": f.name} for f in self.folders.values())]}
        monkeypatch.setenv("WC_AU_EVENING_ATTEMPT", "2")
        monkeypatch.setenv("WC_AU_EVENING_FIRST_START", self.first.isoformat())
        for name, value in {
                "AU_RACING": self.root, "ARCHIVE_ROOT": self.root / "Archive",
                "ensure_mapping": lambda *_a: None, "mapping_key_for": lambda f: f.name,
                "record_race_start_times": lambda *_a: True, "alert_now": lambda *_a: None,
                "record_betfair_prices": lambda *_a: 0, "lpos_races_needing_rescore": lambda _f: [],
                "odds_unobtainable": lambda *_a: False,
                "live_race_state": self._live, "record_odds_from_cache": self._odds,
                "analyse_one_meeting": self._analyse,
                "_discover_target_day_plan": lambda *_a, **_k: {
                    "target": DAY, "first_starts": {}, "race_starts": {},
                    "planned": [{"slug": v.lower(), "venue": v, "meetingId": v, "races": ["a", "b"], "going": "Good 4"}
                                for v in VENUES]}}.items():
            monkeypatch.setattr(S, name, value)

    def _live(self, _log, folder):
        state = self.live[folder.name]
        if isinstance(state, Exception):
            raise state
        return state, "Good 4"

    def _odds(self, log, folder, _key, label):
        self.odds_calls.append((folder.name, label))
        path = folder / S.ODDS_HISTORY
        history = json.loads(path.read_text()) if path.exists() else {}
        races = {1, 2} - set(self.unpriced.get(folder.name, ()))
        for race in races:
            history.setdefault(str(race), {})[f"{datetime.now().isoformat()}|{label}"] = {"1": ["2.0", "1.3"]}
        path.write_text(json.dumps(history))
        if races:
            log.step("odds-snapshot", "ok", meeting=folder.name, races=len(races), label=label)
        return len(races)

    def _analyse(self, log, day, plan, *, force_reanalyse=False):
        assert force_reanalyse is True
        folder = self.folders[plan["venue"]]
        self.redone.append(plan["venue"])
        log.meeting(folder.name, "analysed", races=[1, 2])
        return folder, True, True

    def run(self, steps=()):
        if self.previous is not None:
            (self.logs / "run-evening-20261226T223100.json").write_text(json.dumps(self.previous))
        self.log = S.RunLog("evening", REVIEW, self.logs / "run-evening-20261227T010000.json", notify=False)
        self.log.data["code_version"] = {"commit": "abc1234", "engine_dirty": None}
        self.log.data["steps"].extend(steps)
        out = S.step_analyse_next_day(self.log, REVIEW, force_reanalyse=True, force_index=True,
                                      on_complete=lambda f: self.completed.append(f.name))
        assert sorted(f.name for f in out) == sorted(f.name for f in self.folders.values())
        assert sorted(self.completed) == sorted(f.name for f in self.folders.values())   # 沿用都要封存同發佈
        return self.redone

    def reason(self, venue):
        return next(s["reason"] for s in self.log.data["steps"]
                    if s["step"] == "evening-retry" and s["meeting"] == self.folders[venue].name)


@pytest.fixture
def night(tmp_path, monkeypatch):
    return Night(tmp_path, monkeypatch)


def test_everything_ready_is_reused_and_still_priced(night):
    assert night.run() == []
    assert sorted(night.odds_calls) == sorted((f.name, "analysis") for f in night.folders.values())
    assert [r["reused"] for r in night.log.data["races_added"]] == [True, True]
    assert not S._failed_meeting_keys(night.log)
    assert S.finish_run(night.log, True, False) == S.EXIT_OK


def test_missing_prices_alone_never_rescore_and_stay_partial(night):
    name = night.folders["Randwick"].name
    night.unpriced[name] = {2}
    assert night.run() == []
    assert S.finish_run(night.log, True, False) == S.EXIT_TEMPORARY
    assert night.log.data["steps"][-1]["reasons"] == ["odds_missing"]


@pytest.mark.parametrize("live", [
    _state(field={"1": FIELD["1"]}),                                   # 退出馬
    _state(field={**FIELD, "3": ("Cee", "J Three", "2")}),             # 後備入替
    _state(field={**FIELD, "2": ("Bravo", "J New", "1")}),             # 換騎師
    _state(field={**FIELD, "2": ("Bravo", "J Two", "5")}),             # 換檔
])
def test_changed_field_is_rescored_but_the_other_meeting_is_not(night, live):
    night.live[night.folders["Randwick"].name][2] = live
    assert night.run() == ["Randwick"]
    assert night.reason("Randwick").startswith("有變")


def test_changed_official_going_is_rescored(night):
    plan = S._discover_target_day_plan()
    plan["planned"][0]["going"] = "Soft 6"
    night.patch.setattr(S, "_discover_target_day_plan", lambda *_a, **_k: plan)
    assert night.run() == ["Randwick"]


def test_without_official_going_the_page_decides(night):
    plan = S._discover_target_day_plan()
    for row in plan["planned"]:
        row["going"] = ""
    night.patch.setattr(S, "_discover_target_day_plan", lambda *_a, **_k: plan)
    night.live[night.folders["Randwick"].name][1] = _state(going="Heavy 8")
    night.live[night.folders["Flemington"].name][1] = _state(going="")
    assert sorted(night.run()) == ["Flemington", "Randwick"]


@pytest.mark.parametrize("official, redone", [("Good 4", ["Randwick"]), ("Synthetic", []), ("Heavy 8", ["Randwick"])])
def test_synthetic_track_is_compared_the_way_scoring_stores_it(night, official, redone):
    for race in (1, 2):
        path = night.folders["Randwick"] / f"Race_{race}_Logic.json"
        path.write_text(path.read_text().replace("Good 4", "Synthetic"))
    plan = S._discover_target_day_plan()
    plan["planned"][0]["going"] = official
    night.patch.setattr(S, "_discover_target_day_plan", lambda *_a, **_k: plan)
    assert night.run() == redone


@pytest.mark.parametrize("status", ["failed", "pending_extraction", "analysed_partial"])
def test_failed_meeting_is_redone(night, status):
    night.previous["meetings_processed"].append({"meeting": night.folders["Randwick"].name, "status": status})
    assert night.run() == ["Randwick"]


def _break_pending(n, folder): (folder / S.ANALYSIS_PENDING).write_text("x")
def _break_prewarm(n, folder): (folder / S.PREWARM_ONLY).write_text("x")
def _break_missing(n, folder): (folder / "Race_2_Auto_Analysis.md").unlink()
def _break_old(n, folder): os.utime(folder / "Race_2_Auto_Analysis.md", (time.time() - 5 * 3600,) * 2)
def _break_page(n, folder): n.live[folder.name] = S.TemporaryFailure("site refused")
def _break_short_page(n, folder): n.live[folder.name] = {1: _state()}
def _break_blank(n, folder): n.live[folder.name][1]["jockeys"]["1"] = ""
def _break_draw(n, folder): n.live[folder.name][1]["barriers"]["1"] = ""
def _break_rejected(n, folder): n.previous["publication_rejected"] = {folder.name: "bad"}
def _break_ra(n, folder): n.previous["steps"] = [s for s in n.previous["steps"] if s.get("meeting") != folder.name]
def _break_people(n, folder):
    n.previous["steps"].append({"step": "warm-people", "status": "partial", "meeting": f"{DAY} Randwick"})


@pytest.mark.parametrize("damage", [_break_pending, _break_prewarm, _break_missing, _break_old, _break_page,
                                    _break_short_page, _break_rejected, _break_ra, _break_people,
                                    _break_blank, _break_draw])
def test_any_doubt_redoes_only_that_meeting(night, damage):
    damage(night, night.folders["Randwick"])
    assert night.run() == ["Randwick"]


def _no_env(n): n.patch.delenv("WC_AU_EVENING_FIRST_START")
def _bad_env(n): n.patch.setenv("WC_AU_EVENING_FIRST_START", "tonight")
def _future_env(n): n.patch.setenv("WC_AU_EVENING_FIRST_START", (datetime.now().astimezone() + timedelta(hours=1)).isoformat())
def _stale_env(n): n.patch.setenv("WC_AU_EVENING_FIRST_START", (n.first - timedelta(hours=20)).isoformat())
def _first_attempt(n): n.patch.setenv("WC_AU_EVENING_ATTEMPT", "1")
def _bad_attempt(n): n.patch.setenv("WC_AU_EVENING_ATTEMPT", "two")
def _no_log(n): n.previous = None
def _other_day(n): n.previous["review_day"] = "2026-12-25"
def _new_code(n): n.previous["code_version"]["commit"] = "def5678"
def _bad_table(n): n.previous["steps"].append({"step": "ingest-results", "status": "partial"})


@pytest.mark.parametrize("damage", [_no_env, _bad_env, _future_env, _stale_env, _first_attempt, _bad_attempt,
                                    _no_log, _other_day, _new_code, _bad_table])
def test_unproven_night_redoes_everything(night, damage):
    damage(night)
    assert sorted(night.run()) == sorted(VENUES)


def test_third_attempt_with_empty_middle_log_redoes(night):
    second = {**night.previous, "started_at": (night.first + timedelta(hours=1)).isoformat(), "steps": [],
              "meetings_processed": [{"meeting": f.name, "status": S._REUSED} for f in night.folders.values()]}
    (night.logs / "run-evening-20261226T233100.json").write_text(json.dumps(second))
    night.patch.setenv("WC_AU_EVENING_ATTEMPT", "3")
    assert sorted(night.run()) == sorted(VENUES)


def test_third_attempt_with_completed_middle_ingest_can_reuse(night):
    second = {**night.previous, "started_at": (night.first + timedelta(hours=1)).isoformat(),
              "steps": [{"step": "ingest-results", "status": "ok"}],
              "meetings_processed": [{"meeting": f.name, "status": S._REUSED} for f in night.folders.values()]}
    (night.logs / "run-evening-20261226T233100.json").write_text(json.dumps(second))
    night.patch.setenv("WC_AU_EVENING_ATTEMPT", "3")
    assert night.run() == []


def test_missing_middle_attempt_cannot_reuse(night):
    night.patch.setenv("WC_AU_EVENING_ATTEMPT", "3")
    assert sorted(night.run()) == sorted(VENUES)


def test_interrupted_middle_ingest_cannot_reuse(night):
    second = {**night.previous, "started_at": (night.first + timedelta(hours=1)).isoformat(),
              "steps": [{"step": "ingest-results", "status": "start"}], "meetings_processed": []}
    (night.logs / "run-evening-20261226T233100.json").write_text(json.dumps(second))
    night.patch.setenv("WC_AU_EVENING_ATTEMPT", "3")
    assert sorted(night.run()) == sorted(VENUES)


TABLE_CHANGES = [{"step": "ingest-results", "status": "ok", "rows_added": 120},
                 {"step": "ingest-results", "status": "ok", "rows_added": 0, "times_filled": 3},
                 {"step": "trainer-residual-shadow", "status": "x", "rollback": True}]


@pytest.mark.parametrize("step", TABLE_CHANGES)
def test_scoring_tables_changed_by_this_retry_redo_everything(night, step):
    assert sorted(night.run([step])) == sorted(VENUES)


@pytest.mark.parametrize("step", TABLE_CHANGES)
def test_scoring_tables_changed_by_a_middle_attempt_redo_everything(night, step):
    middle = {**night.previous, "started_at": (night.first + timedelta(hours=1)).isoformat(),
              "steps": [{"step": "ingest-results", "status": "ok"}, step], "meetings_processed": []}
    night.patch.setenv("WC_AU_EVENING_ATTEMPT", "3")
    (night.logs / "run-evening-20261226T233100.json").write_text(json.dumps(middle))
    assert sorted(night.run()) == sorted(VENUES)


def test_rows_added_before_the_original_analysis_do_not_matter(night):
    night.previous["steps"].append(TABLE_CHANGES[0])
    assert night.run([{"step": "ingest-results", "status": "ok", "rows_added": 0}]) == []


def test_price_error_does_not_lose_a_checked_meeting(night):
    def broken(*_a):
        raise OSError("disk")
    night.patch.setattr(S, "record_odds_from_cache", broken)
    assert night.run() == []
    assert not any((f / S.ANALYSIS_PENDING).exists() for f in night.folders.values())
    assert S.finish_run(night.log, True, False) == S.EXIT_TEMPORARY


def test_first_log_same_second_as_manifest_is_found(night):
    night.previous["started_at"] = night.first.replace(microsecond=0).isoformat()
    assert night.run() == []


def test_malformed_meeting_log_falls_back_to_rescoring(night):
    night.previous["meetings_processed"].append("bad entry")
    assert sorted(night.run()) == sorted(VENUES)


def test_code_version_preserves_porcelain_leading_space(monkeypatch):
    import subprocess
    def git(command, **_kwargs):
        output = " M .agents/skills/au_racing/example.py\n" if "status" in command else "abc\n"
        return subprocess.CompletedProcess(command, 0, output, "")
    monkeypatch.setattr(subprocess, "run", git)
    assert S.code_version()["engine_dirty"] == [".agents/skills/au_racing/example.py"]


def test_code_version_status_failure_is_unknown(monkeypatch):
    import subprocess
    def git(command, **_kwargs):
        return subprocess.CompletedProcess(command, 1 if "status" in command else 0, "abc\n", "")
    monkeypatch.setattr(subprocess, "run", git)
    assert S.code_version()["engine_dirty"]


def test_timetable_write_failure_cannot_reuse(night):
    night.patch.setattr(S, "record_race_start_times", lambda *_args: False)
    assert sorted(night.run()) == sorted(VENUES)
    assert not night.odds_calls


def test_malformed_publication_rejected_redoes_instead_of_crashing(night):
    night.previous["publication_rejected"] = True
    assert sorted(night.run()) == sorted(VENUES)


def test_missing_scoring_csv_requires_redo(night):
    for folder in night.folders.values():
        for race in (1, 2):
            (folder / f"Race_{race}_Auto_Scoring.csv").write_text("horse,score\nAlpha,1\n")
    (night.folders["Randwick"] / "Race_2_Auto_Scoring.csv").unlink()
    assert night.run() == ["Randwick"]


def test_future_log_cannot_replace_missing_middle_attempt(night):
    future = {**night.previous, "started_at": (datetime.now().astimezone() + timedelta(hours=1)).isoformat(),
              "steps": [{"step": "ingest-results", "status": "ok"}], "meetings_processed": []}
    (night.logs / "run-evening-future.json").write_text(json.dumps(future))
    night.patch.setenv("WC_AU_EVENING_ATTEMPT", "3")
    assert sorted(night.run()) == sorted(VENUES)
