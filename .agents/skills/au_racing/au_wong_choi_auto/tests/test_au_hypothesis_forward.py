"""通用假設 forward（au_hypothesis_forward）：凍結、term 定義、盲測、判決、接駁。"""
from __future__ import annotations

import ast
import json
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pytest

HERE = Path(__file__).resolve()
SCRIPTS = HERE.parents[1] / "scripts"
DAILY = HERE.parents[2] / "au_daily_auto"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(DAILY))

import au_hypothesis_forward as F  # noqa: E402

H2, H3 = F.ARMS["EXP-20261126-01"], F.ARMS["EXP-20261126-02"]


@pytest.fixture(autouse=True)
def _locks_in_tmp(tmp_path, monkeypatch):
    monkeypatch.setattr(F, "verdict_path", lambda arm: tmp_path / "lock" / f"{arm.id}.json")
    monkeypatch.setattr(F, "family_lock_path", lambda: tmp_path / "lock" / f"{F.FAMILY_ID}.json")
    return tmp_path / "lock"


def _row(rng, i, k):
    return {"n": i + 1, "name": f"H{k}-{i}", "ability": float(rng.normal(60, 3)),
            "jockey_score": float(rng.normal(60, 5)), "trainer_score": float(rng.normal(60, 5)),
            "days_since_last": float(rng.choice([7, 21, 35, 120])),
            "trial_1_frac": [None, 0.2, 0.5, 1.0][int(rng.integers(4))], "sp": float(rng.uniform(2, 30))}


def _races(arm, start, days, per_day, seed=0, n=8):
    rng = np.random.default_rng(seed)
    w = F.load_frozen(arm)
    out = []
    for d in range(days):
        day = (date.fromisoformat(start) + timedelta(days=d)).isoformat()
        for k in range(1, per_day + 1):
            rows = [_row(rng, i, k) for i in range(n)]
            F.score_field(arm, rows, w)
            for x, p in zip(rows, rng.permutation(n) + 1):
                x["pos"] = int(p)
            out.append({"date": day, "meeting": f"{day} T", "race": k, "rows": rows, "source": F.SOURCE_TAG})
    return out


# 1. 凍結

@pytest.mark.parametrize("arm", list(F.ARMS.values()), ids=list(F.ARMS))
def test_every_arm_frozen_matches_sha_and_terms(arm):
    w = F.load_frozen(arm)
    frozen = json.loads(arm.frozen_path.read_text(encoding="utf-8"))
    assert set(w) == {t.key for t in arm.terms}
    assert frozen["experiment"] == arm.id and frozen["fit"]["until"] < arm.start
    for k in w:
        assert w[k] == pytest.approx(frozen["fit"]["beta"][k] / frozen["fit"]["alpha"])


def test_modified_frozen_is_refused(tmp_path, monkeypatch):
    bad = tmp_path / H2.frozen
    data = json.loads(H2.frozen_path.read_text(encoding="utf-8"))
    data["weights"]["jockey_score"] += 0.1
    bad.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(F, "PATCH_DIR", tmp_path)
    with pytest.raises(F.FrozenParamsChanged):
        F.load_frozen(H2)


def test_forward_engine_never_refits():
    tree = ast.parse((SCRIPTS / "au_hypothesis_forward.py").read_text(encoding="utf-8"))
    names = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)} | \
        {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    assert "_fit" not in names


def test_directions_match_hypotheses():
    w2, w3 = F.load_frozen(H2), F.load_frozen(H3)
    assert w2["jockey_score"] > 0 and w2["trainer_score"] > 0      # H2：騎練被低估
    assert w3["spell90"] < 0 and w3["backup14"] > 0                # H3：長休高估、快回低估


# 2. term 定義

def test_indicator_terms():
    spell, backup = H3.terms
    assert spell.indicator(90) == 1 and spell.indicator(89) == 0 and spell.indicator(None) == 0
    assert backup.indicator(14) == 1 and backup.indicator(1) == 1
    assert backup.indicator(0) == 0 and backup.indicator(15) == 0 and backup.indicator(None) == 0


def test_shift_is_computed_on_full_prerace_field():
    rows = [{"ability": 60.0, "days_since_last": d} for d in (7, 30, 120, None)]
    F.score_field(H3, rows, {"spell90": -2.0, "backup14": 1.0})
    assert [x["cand_ability"] for x in rows] == [61.0, 60.0, 58.0, 60.0]


TRIAL = F.ARMS["EXP-20261224-46"]


def _trial_horse(trials, last=""):
    return {"_data": {"fg_trials": trials, "fg_last_formal_date": last}}


@pytest.mark.parametrize("trials,last,want", [
    ([{"date": "2026-12-01", "finish_pos": 2, "starters": 8}], "2026-11-01", 0.25),
    ([{"date": "2026-10-01", "finish_pos": 2, "starters": 8}], "2026-11-01", None),          # 上一輪嘅試閘唔計
    ([{"date": "2026-11-01", "finish_pos": 2, "starters": 8}], "2026-11-01", None),          # 同日 = 唔係之後
    ([{"date": "2026-12-01", "finish_pos": 3, "starters": 6}], "", 0.5),                     # 初出馬
    ([{"date": "2026-11-20", "finish_pos": 1, "starters": 8},                                # 次序唔影響，揀最近一課
      {"date": "2026-12-01", "finish_pos": 6, "starters": 8}], "2026-11-01", 0.75),
    ([{"date": "2026-12-01", "finish_pos": None, "starters": 8},                             # 最近一課名次不明唔退去舊課
      {"date": "2026-11-20", "finish_pos": 1, "starters": 8}], "2026-11-01", None),
    ([{"date": "2026-12-01", "finish_pos": 9, "starters": 8}], "", None),
    ([{"date": "2026-12-01", "finish_pos": 1, "starters": None}], "", None),
    ([], "", None), (None, "", None), ("壞", "", None),
])
def test_trial_1_frac_field(trials, last, want):
    assert F._logic_value(_trial_horse(trials, last), "trial_1_frac") == want


def test_trial_gap_term_centres_on_horses_with_a_value():
    def shifts(values):
        rows = [{"ability": 60.0, "trial_1_frac": v} for v in values]
        F.score_field(TRIAL, rows, {"trial_1_frac": -10.0})
        return [round(x["cand_ability"] - 60.0, 9) for x in rows]
    assert shifts([0.2, None, 0.6]) == [2.0, 0.0, -2.0]          # 名次好加分；冇試閘嘅馬唔郁
    assert shifts([0.2, None, None]) == [0.0, 0.0, 0.0]          # 同場得一匹有值 = 冇得比
    assert shifts([None, None]) == [0.0, 0.0]


def test_trial_arm_registration_is_the_approved_plan():
    assert (TRIAL.start, TRIAL.target_days, TRIAL.target_races) == ("2026-12-26", 80, 2500)
    assert TRIAL.logic_fields == ("trial_1_frac",) and TRIAL.z_leaves == ()
    assert TRIAL.id not in F.CORRECTION_FAMILY and F.load_frozen(TRIAL)["trial_1_frac"] < 0


def test_trial_field_reads_what_the_engine_stores(tmp_path):
    """同引擎 `refresh_trial_runs` 接駁：今場當日／之後嘅試閘唔會入到嚟。"""
    from au_racing_engine import data_prep as D
    meeting = tmp_path / "2026-12-26 Test Race 1-1"
    meeting.mkdir()
    entries = [{"date": d, "finish_pos": f, "starters": 8, "is_trial": t} for d, f, t in
               [("2026-12-26", 1, True), ("2026-12-10", 4, True), ("2026-11-01", 5, False), ("2026-10-01", 1, True)]]
    (meeting / "12-26 Race 1 Formguide.md").write_text("[1] Horse A (1)\n", encoding="utf-8")
    doc = {"race_analysis": {"race_number": 1}, "horses": {"1": {"horse_number": 1}}}
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(D, "_parse_formguide_entries", lambda *a: entries)
        D.refresh_trial_runs(doc, meeting / "12-26 Race 1 Facts.md")
    (meeting / "Race_1_Logic.json").write_text(json.dumps(doc), encoding="utf-8")
    assert F.load_logic_fields(meeting, 1, TRIAL.logic_fields) == {1: {"trial_1_frac": 0.5}}


# 3. 盲測、計數

def test_status_blind_and_needs_days_and_races():
    w = F.load_frozen(H2)
    few_days = _races(H2, H2.start, H2.target_days - 1, 40)
    assert len(few_days) >= H2.target_races and not F.status(H2, few_days, {}, w)["ready"]
    enough = _races(H2, H2.start, H2.target_days, 40)
    st = F.status(H2, enough, {}, w)
    assert st["ready"] and st["outcomes_visible"] is False
    shuffled = [dict(r, rows=[dict(x, pos=len(r["rows"]) + 1 - x["pos"]) for x in r["rows"]]) for r in enough]
    strip = lambda s: {k: v for k, v in s.items() if k != "generated_at"}  # noqa: E731
    assert strip(F.status(H2, shuffled, {}, w)) == strip(st)
    for word in ("dlogloss", "gold", "auc", "verdict", "gap_change"):
        assert word not in json.dumps(st)


def test_pre_start_not_counted():
    st = F.status(H3, _races(H3, "2026-10-01", 50, 40), {}, F.load_frozen(H3))
    assert st["races_collected"] == 0 and not st["ready"]


# 4. 判決

def test_evaluate_rule_and_window(monkeypatch):
    import au_logloss_ruler as L
    import market_ruler as M
    races = _races(H2, "2026-10-20", 20, 5, seed=1) + _races(H2, H2.start, H2.target_days, 40, seed=2)
    seen = {}
    monkeypatch.setattr(L, "evaluate", lambda b, c, **k: seen.setdefault("days", sorted(L.calibrations(b, "v2"))) and {"verdict": "PASS"})
    monkeypatch.setattr(M, "evaluate", lambda *a, **k: seen.setdefault("mw", k["score_window"]) and {"paired": {}, "arms": {}})
    monkeypatch.setattr(F.H1, "windowed_gap_change", lambda b, c, lo, hi: {"dll_per_race": 0.0})
    ev = F.evaluate(H2, races)
    assert ev["verdict"] == "PASS" and min(seen["days"]) >= H2.start and seen["mw"][0] == H2.start
    monkeypatch.setattr(F.H1, "windowed_gap_change", lambda *a: {"dll_per_race": 0.0003})
    assert F.evaluate(H2, races)["verdict"] == "FAIL"
    with pytest.raises(ValueError):
        F.evaluate(H2, _races(H2, H2.start, 3, 5))


def test_verdict_lock_per_arm(monkeypatch, _locks_in_tmp):
    monkeypatch.setattr(F, "evaluate", lambda arm, rs, **k: {"verdict": "FAIL"})
    F.judge_once(H2, [])
    with pytest.raises(F.AlreadyJudged):
        F.judge_once(H2, [])
    F.judge_once(H3, [])           # 另一個 arm 唔受影響
    assert sorted(p.name for p in _locks_in_tmp.iterdir()) == [f"{H2.id}.json", f"{H3.id}.json"]


def test_real_rulers_small_sample(monkeypatch):
    import dataclasses
    small = dataclasses.replace(H3, target_days=20, target_races=100)
    races = _races(H3, "2026-10-20", 25, 6, seed=3) + _races(H3, H3.start, 22, 6, seed=4)
    ev = F.evaluate(small, races, nnull=5)
    assert ev["scored_days"][0] == H3.start and ev["scored_days"][2] == 20
    assert ev["ranking_ruler"]["races"] == 20 * 6 and ev["market_ruler"]["gap_change"]["races"] == 20 * 6


# 5. 快照讀取

class FakeCore:
    def __init__(self, snap):
        cut = datetime(2026, 12, 1, 0, 30, tzinfo=timezone.utc)
        self.snap = (snap, cut - timedelta(hours=2), cut)

    def find_existing_results_file(self, platform, m):
        return m / "r.json"

    def select_prerace_snapshot(self, m, platform):
        return self.snap

    def load_structured_results(self, platform, p):
        return {1: {"results": [{"horse_no": i, "placing": i, "odds": "4"} for i in (1, 2, 3)],
                    "scratched_horse_numbers": []}}

    def load_prediction_rows(self, d, platform):
        return {1: [{"horse_no": i, "horse_name": f"H{i}", "ability_score": 60.0 + i,
                     "factor_scores": {"jockey_score": 50.0 + i, "trainer_score": 55.0}} for i in (1, 2, 3, 4)]}


def test_collect_reads_logic_days_and_full_field(tmp_path):
    m = tmp_path / "2026-12-01 Randwick Race 1-8"
    m.mkdir()
    snap = tmp_path / "snap"
    snap.mkdir()
    horses = {str(i): {"horse_number": str(i), "python_auto": {"preparation_cycle": {"days_since_last_run": d}}}
              for i, d in zip((1, 2, 3, 4), (7, 100, "", 30))}
    (snap / "Race_1_Logic.json").write_text(json.dumps({"horses": horses}), encoding="utf-8")
    (r,), info = F.collect_meeting(H3, m, FakeCore(snap), {"spell90": -2.0, "backup14": 1.0})
    assert info["source"] == "snapshot" and [x["n"] for x in r["rows"]] == [1, 2, 3]   # 4 號冇賽果 → 只喺 join 剔走
    assert [x["cand_ability"] for x in r["rows"]] == [62.0, 60.0, 63.0]
    (snap / "Race_1_Logic.json").unlink()
    races, info = F.collect_meeting(H3, m, FakeCore(snap), {"spell90": -2.0, "backup14": 1.0})
    assert races == [] and info["skipped_races"] == 1                                 # 冇 Logic = 成場唔要
    (r2,), _ = F.collect_meeting(H2, m, FakeCore(snap), F.load_frozen(H2))            # H2 唔使 Logic
    assert len(r2["rows"]) == 3


def _trial_meeting(tmp_path):
    m = tmp_path / "2026-12-01 Randwick Race 1-8"
    snap = tmp_path / "snap"
    m.mkdir()
    snap.mkdir()
    horses = {str(i): dict(_trial_horse([{"date": "2026-11-20", "finish_pos": p, "starters": 10}] if p else []),
                           horse_number=str(i)) for i, p in zip((1, 2, 3, 4), (1, 5, None, 9))}
    (snap / "Race_1_Logic.json").write_text(json.dumps({"horses": horses}), encoding="utf-8")
    (snap / "manifest.json").write_text(json.dumps({"files": []}), encoding="utf-8")
    return m, snap


def test_trial_arm_uses_full_prerace_field(tmp_path):
    m, snap = _trial_meeting(tmp_path)
    (r,), _ = F.collect_meeting(TRIAL, m, FakeCore(snap), {"trial_1_frac": -10.0})
    # 4 號冇賽果，但同場平均（0.1、0.5、0.9 → 0.5）要計埋佢
    assert [round(x["cand_ability"], 6) for x in r["rows"]] == [65.0, 62.0, 63.0]


@pytest.mark.parametrize("start,kept", [
    ("2026-11-30T22:29:00+00:00", 0),           # 快照 22:30 UTC 發佈，已開跑
    ("2026-11-30T22:30:00+00:00", 0),           # 同一刻都唔收
    ("2026-11-30T22:31:00Z", 1),
    (1796077740, 0), ("1796077860", 1),         # 舊檔用 epoch 秒：22:29／22:31 UTC
    ("壞", 1), (None, 1),                        # 冇開跑時間 → 只靠 11:30 截止
])
def test_trial_arm_drops_races_already_started(tmp_path, start, kept):
    m, snap = _trial_meeting(tmp_path)
    (snap / "Race_Start_Times.sealed.json").write_text(json.dumps({"races": {"1": start}}), encoding="utf-8")
    races, info = F.collect_meeting(TRIAL, m, FakeCore(snap), {"trial_1_frac": -10.0})
    assert len(races) == kept and info["skipped_races"] == 1 - kept


def test_start_times_are_filled_race_by_race(tmp_path):
    m, snap = _trial_meeting(tmp_path)                             # 封存時間表得第 2 場，第 1 場要由場次資料夾補
    (snap / "Race_Start_Times.sealed.json").write_text(json.dumps({"races": {"2": "2026-12-01T01:00:00Z"}}), encoding="utf-8")
    (m / "Race_Start_Times.json").write_text(
        json.dumps({"races": {"1": "2026-11-30T22:00:00Z", "2": "2026-12-01T02:00:00Z"}}), encoding="utf-8")
    got = F.snapshot_start_times(snap, m)
    assert got[2].hour == 1 and got[1].hour == 22                  # 兩份都有就取最早
    races, info = F.collect_meeting(TRIAL, m, FakeCore(snap), {"trial_1_frac": -10.0})
    assert races == [] and info["skipped_races"] == 1


def test_wrong_day_start_time_does_not_hide_the_right_one(tmp_path):
    m, snap = _trial_meeting(tmp_path)
    (snap / "Race_Start_Times.sealed.json").write_text(json.dumps({"races": {}}), encoding="utf-8")
    (snap / "Race_Start_Times.json").write_text(json.dumps({"races": {"1": "2026-12-01T22:00:00Z"}}), encoding="utf-8")
    (m / "Race_Start_Times.json").write_text(json.dumps({"races": {"1": "2026-11-30T22:00:00Z"}}), encoding="utf-8")
    assert F.snapshot_start_times(snap, m)[1].day == 30            # 快照誤記翌日 → 用場次資料夾嗰個
    races, info = F.collect_meeting(TRIAL, m, FakeCore(snap), {"trial_1_frac": -10.0})
    assert races == [] and info["skipped_races"] == 1


@pytest.mark.parametrize("sealed,kept", [("2026-11-30T22:30:01+00:00", 1), ("2026-11-30T22:31:00+00:00", 0)])
def test_race_that_jumps_while_sealing_is_dropped(tmp_path, sealed, kept):
    m, snap = _trial_meeting(tmp_path)                             # 22:30 建立、22:31 開跑
    (snap / "manifest.json").write_text(json.dumps({"sealed_completed_at": sealed}), encoding="utf-8")
    (m / "Race_Start_Times.json").write_text(json.dumps({"races": {"1": "2026-11-30T22:31:00Z"}}), encoding="utf-8")
    races, info = F.collect_meeting(TRIAL, m, FakeCore(snap), {"trial_1_frac": -10.0})
    assert len(races) == kept and info["skipped_races"] == 1 - kept


def test_snapshot_sealed_after_the_cutoff_is_dropped(tmp_path):
    m, snap = _trial_meeting(tmp_path)                             # 冇開跑時間，淨係靠截止
    cutoff = FakeCore(snap).select_prerace_snapshot(m, "au")[2]
    for late, source in ((-1, "snapshot"), (0, "no_snapshot"), (1, "no_snapshot")):
        sealed = (cutoff + timedelta(seconds=late)).isoformat()
        (snap / "manifest.json").write_text(json.dumps({"sealed_completed_at": sealed}), encoding="utf-8")
        assert F.collect_meeting(TRIAL, m, FakeCore(snap), {"trial_1_frac": -10.0})[1]["source"] == source


def test_wrong_venue_time_does_not_hide_the_right_one(tmp_path):
    m, snap = _trial_meeting(tmp_path)                             # 快照誤用另一個馬場嘅下晝時間
    (snap / "Race_Start_Times.json").write_text(
        json.dumps({"venue": "Ascot", "races": {"1": "2026-12-01T05:00:00Z"}}), encoding="utf-8")
    (m / "Race_Start_Times.json").write_text(json.dumps({"races": {"1": "2026-11-30T22:00:00Z"}}), encoding="utf-8")
    races, info = F.collect_meeting(TRIAL, m, FakeCore(snap), {"trial_1_frac": -10.0})
    assert races == [] and info["skipped_races"] == 1


@pytest.mark.parametrize("name,value,hour", [
    ("2026-12-02 Ascot Race 1-8", "2026-12-02T13:30:00Z", 13),     # 柏斯夜場：當地仍係 12-02，悉尼已過午夜
    ("2026-12-02 Randwick Race 1-8", "2026-12-02T13:30:00Z", None),
    ("2026-12-02 Randwick Race 1-8", "2026-12-02T11:30:00", 0),    # 冇時區 = 當地時間
    ("2026-12-02 Ascot Race 1-8", "2026-12-02T11:30:00", 3),
    ("2026-12-02 Nowhere Race 1-8", "2026-12-02T03:00:00Z", 3),    # 認唔到馬場用悉尼
])
def test_start_times_use_the_track_local_day(tmp_path, name, value, hour):
    m = tmp_path / name
    m.mkdir()
    (m / "Race_Start_Times.json").write_text(json.dumps({"races": {"1": value}}), encoding="utf-8")
    got = F.snapshot_start_times(tmp_path / "none", m).get(1)
    assert (got and got.astimezone(F.timezone.utc).hour) == hour


def test_started_race_rule_does_not_touch_older_arms():
    assert [a.id for a in F.ARMS.values() if a.drop_started] == [TRIAL.id]


def test_short_calibration_refuses_to_judge():
    races = _races(TRIAL, TRIAL.start, 80, 32, seed=5)            # 夠 80 日／2,560 場，但冇 START 前校準日
    assert F.forward_counts(TRIAL, races)["cutoff"]
    with pytest.raises(AssertionError, match="校準資料不足|計分賽日"):
        F.evaluate(TRIAL, races)


def test_fit_cache_is_per_arm(monkeypatch):
    sys.path.insert(0, str(F.PATCH_DIR))
    import fit_frozen as X
    monkeypatch.setattr(X, "_CTX", {})
    monkeypatch.setattr(X, "_corpus_trials", lambda r, a: {1: {"trial_1_frac": 0.5}})
    monkeypatch.setattr(X, "_snapshot_logic", lambda r, a: {1: {"trip_cut": 1.0}})
    race = {"date": "2026-11-01", "meeting": "M", "race": 1, "rows": [{"n": 1, "ability": 60.0, "features": {}}]}
    assert X.field_rows(race, TRIAL)[0]["trial_1_frac"] == 0.5
    assert X.field_rows(race, F.ARMS["EXP-20261201-08"])[0]["trip_cut"] == 1.0


@pytest.mark.parametrize("order", [(0, 1), (1, 0)])
def test_fit_readers_work_in_either_order(tmp_path, monkeypatch, order):
    """唔 mock 兩個讀取函數：先試閘後快照（或者相反）都唔可以因為共用 cache 未開而炒。"""
    sys.path.insert(0, str(F.PATCH_DIR))
    import fit_frozen as X
    m, snap = _trial_meeting(tmp_path)
    monkeypatch.setattr(X, "_CTX", {"meetings": {m.name: m}})
    monkeypatch.setattr(F.H1, "_core", lambda: FakeCore(snap))
    race = {"date": "2026-12-01", "meeting": m.name, "race": 1, "rows": []}
    calls = [lambda: X._corpus_trials(race, TRIAL), lambda: X._snapshot_logic(race, TRIAL)]
    got = {i: calls[i]() for i in order}
    assert got[0] is None and got[1][1]["trial_1_frac"] == 0.1     # 冇 Formguide → 試閘重算唔用


# 6. 接駁

def test_every_arm_in_tracker_and_scheduler():
    import au_forward_tracker as T
    for arm in F.ARMS.values():
        hit = [t for t in T.FORWARD_TESTS if t.experiment == arm.id]
        assert len(hit) == 1 and hit[0].status_file == F.status_file_name(arm) and hit[0].ready_from_status
        assert hit[0].minimum == arm.target_races
    src = (DAILY / "au_daily_schedule.py").read_text(encoding="utf-8")
    fn = next(n for n in ast.parse(src).body if isinstance(n, ast.FunctionDef) and n.name == "step_hyp_forward")
    assert not [c for c in ast.walk(fn) if isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute)
                and c.func.attr == "warn"]
    assert "step_hyp_forward(runlog)" in src and '"nightly"' in ast.get_source_segment(src, fn)


def test_nightly_isolates_arm_failures(monkeypatch, tmp_path):
    calls = []

    def fake(arm, command, out, root, **kw):
        calls.append(arm.id)
        if arm.id == H2.id:
            raise RuntimeError("boom")
        return {"state": "collecting", "ready": False}
    monkeypatch.setattr(F, "run_arm", fake)
    assert F.main(["nightly", "--work-dir", str(tmp_path), "--data-root", str(tmp_path)]) == 1
    assert calls == list(F.ARMS)


# 7. Sol 覆核 2026-11-26 追加

def test_judging_needs_production_root(monkeypatch, tmp_path):
    st = {"ready": True, "state": "ready"}
    monkeypatch.setattr(F, "load_frozen", lambda arm: {})
    monkeypatch.setattr(F, "collect", lambda *a, **k: ([], {"offline": [], "meetings": {}, "skipped_races": 0}))
    monkeypatch.setattr(F, "status", lambda *a, **k: dict(st))
    monkeypatch.setattr(F, "judge_once", lambda *a, **k: pytest.fail("唔准封判決"))
    with pytest.raises(F.NonProductionJudge):
        F.run_arm(H2, "evaluate", tmp_path / "o.json", tmp_path / "other", production_root=tmp_path / "prod")
    with pytest.raises(F.NonProductionJudge):
        F.run_arm(H2, "evaluate", tmp_path / "o.json", tmp_path / "prod")      # 冇講生產語料 = 唔准
    monkeypatch.setattr(F, "judge_once", lambda *a, **k: {"verdict": "FAIL"})
    got = F.run_arm(H2, "evaluate", tmp_path / "o.json", tmp_path / "prod", production_root=tmp_path / "prod")
    assert got["state"] == "evaluated"


def test_output_cannot_target_lock_dir(_locks_in_tmp):
    with pytest.raises(ValueError):
        F.run_arm(H2, "status", _locks_in_tmp / "x.json", _locks_in_tmp)


class DupCore(FakeCore):
    def load_prediction_rows(self, d, platform):
        rows = super().load_prediction_rows(d, platform)
        rows[1][3] = dict(rows[1][2])          # 4 號變咗第二個 3 號；3 匹有賽果，筆數仍然夾
        return rows


def test_duplicate_horse_numbers_skip_race(tmp_path):
    m = tmp_path / "2026-12-01 Randwick Race 1-8"
    m.mkdir()
    races, info = F.collect_meeting(H2, m, DupCore(tmp_path), F.load_frozen(H2))
    assert races == [] and info["skipped_races"] == 1


class DnfCore(FakeCore):
    def __init__(self, snap, dnf):
        super().__init__(snap)
        self.dnf = dnf

    def load_structured_results(self, platform, p):
        res = [{"horse_no": i, "placing": (0 if i == self.dnf else i), "odds": "4"} for i in (1, 2, 3, 4)]
        return {1: {"results": res, "scratched_horse_numbers": []}}


def test_h2_z_uses_full_field_not_finishers(tmp_path):
    m = tmp_path / "2026-12-01 Randwick Race 1-8"
    m.mkdir()
    w = F.load_frozen(H2)
    (a,), _ = F.collect_meeting(H2, m, DnfCore(tmp_path, None), w)
    (b,), _ = F.collect_meeting(H2, m, DnfCore(tmp_path, 4), w)
    ca, cb = {x["n"]: x["cand_ability"] for x in a["rows"]}, {x["n"]: x["cand_ability"] for x in b["rows"]}
    assert 4 in ca and 4 not in cb and all(cb[n] == ca[n] for n in cb)
    wrong = [dict(x) for x in b["rows"]]
    F.score_field(H2, wrong, w)                  # 對照：喺完賽馬入面先計 z 會唔同
    assert any(abs(x["cand_ability"] - cb[x["n"]]) > 1e-9 for x in wrong)


# 7. 2026-12-01 四個修正 arm：欄位由原始快照欄位推導（唔讀 tags），同引擎標籤同一個函數

CORR = {i: F.ARMS[i] for i in ("EXP-20261201-05", "EXP-20261201-06", "EXP-20261201-07", "EXP-20261201-08")}


def test_correction_arms_registered_like_h3_target():
    assert list(CORR) == ["EXP-20261201-05", "EXP-20261201-06", "EXP-20261201-07", "EXP-20261201-08"]
    for arm in CORR.values():
        assert (arm.start, arm.target_days, arm.target_races) == ("2026-12-01", 60, 2000)
        assert len(arm.terms) == 1 and arm.terms[0].kind == "ind"
        assert arm.logic_fields == (arm.terms[0].name,) and arm.logic_fields[0] in F.LOGIC_FIELDS
        F.load_frozen(arm)                                              # sha256 對得上


def _horse(track_line=None, runs=None, prep=None):
    return {"_data": {k: v for k, v in (("track_stats_line", track_line), ("form_quality_runs", runs)) if v is not None},
            "python_auto": {"preparation_cycle": prep} if prep is not None else {}}


RACE = {"distance": "1200m", "track_profile": {"venue": "Randwick"}}


def test_venue_poor_field_uses_engine_tag_function_and_needs_raw_fields():
    from au_racing_engine import tags
    f = F.LOGIC_FIELDS["venue_poor"]
    assert f(_horse("3:0-0-0 | 同程: 1:0-0-0"), RACE) == 1.0              # ≥2 仗、0 上名
    assert f(_horse("1:0-0-0"), RACE) == 0.0                              # 只 1 仗 → 唔係
    assert f(_horse("4:1-1-0"), RACE) == 0.0                              # 有上名
    assert f(_horse("3:0-0-0"), {"distance": "1200m"}) is None            # 冇場名 → 冇值
    assert f(_horse(None), RACE) is None                                  # 冇紀錄行 → 冇值
    # 同標籤用同一個判斷
    assert tags.venue_poor_from_raw("3:0-0-0", "Randwick") is True and tags.venue_poor_from_raw("", "Randwick") is None


def test_trip_cut_field_matches_stability_trip_change():
    from au_racing_engine import stability
    f = F.LOGIC_FIELDS["trip_cut"]
    cut = _horse(runs=[{"distance": 1600}])
    assert f(cut, RACE) == 1.0                                            # 1600 → 1200 = −400m 縮程
    assert f(_horse(runs=[{"distance": 1200}]), RACE) == 0.0
    assert f(_horse(runs=[{"distance": 800}]), RACE) == 0.0               # 增程 ≠ 縮程
    assert f(_horse(runs=[{"distance": 1500}]), RACE) == 0.0              # 差 <400m
    assert f(_horse(runs=[]), RACE) is None and f(_horse(), RACE) is None  # 冇上仗路程 → 冇值
    assert f(cut, {"distance": ""}) is None                               # 冇今場路程 → 冇值
    assert stability.trip_change(1200.0, 1600.0)[1] == "縮程"


def test_third_up_field_equals_engine_preparation_cycle_label():
    from au_racing_engine.preparation_cycle import preparation_cycle
    f = lambda h, r: F._logic_value(h, "prep_runs", r)
    entries = [{"date": d} for d in ("2026-11-01", "2026-10-10", "2026-04-01")]   # 休 → 兩仗（今仗係第三仗）
    cyc = preparation_cycle(entries, "2026-12-01")
    assert cyc["label"] == "休後第三仗"
    assert f(_horse(prep=cyc), RACE) == 2.0 and CORR["EXP-20261201-06"].terms[0].indicator(2.0) == 1.0
    second = preparation_cycle(entries[1:], "2026-12-01")
    assert second["label"] != "休後第三仗" and CORR["EXP-20261201-06"].terms[0].indicator(f(_horse(prep=second), RACE)) == 0.0
    nothing = preparation_cycle([], "2026-12-01")                                              # 冇往績 → 冇值
    assert f(_horse(prep=nothing), RACE) is None and CORR["EXP-20261201-06"].terms[0].indicator(None) == 0.0
    assert f(_horse(), RACE) is None


def test_days36_89_term_uses_review_cohort_function():
    import post_review as PR
    from cohort_defs import days_bin
    t = CORR["EXP-20261201-07"].terms[0]
    for d in (None, 0, 1, 14, 15, 35, 35.5, 36, 60, 89, 90, 400):
        assert t.indicator(d) == (1.0 if PR._days_bin(d) == "隔 36–89 日" else 0.0), d
        assert PR._days_bin(d) == days_bin(d)
    assert (t.indicator(35), t.indicator(36), t.indicator(89), t.indicator(90)) == (0, 1, 1, 0)


def test_missing_fields_are_not_in_cohort_and_never_crash():
    horse = {"_data": "not a dict", "python_auto": None}
    for name in ("venue_poor", "trip_cut", "prep_runs"):
        assert F._logic_value(horse, name, {}) is None
    rows = [{"ability": 60.0, "venue_poor": v} for v in (1.0, 0.0, None)]
    F.score_field(CORR["EXP-20261201-05"], rows, {"venue_poor": -2.0})
    assert [x["cand_ability"] for x in rows] == [58.0, 60.0, 60.0]


def test_collect_reads_derived_fields_from_raw_snapshot(tmp_path):
    m = tmp_path / "2026-12-01 Randwick Race 1-8"
    m.mkdir()
    snap = tmp_path / "snap"
    snap.mkdir()
    horses = {"1": {"horse_number": "1", "_data": {"track_stats_line": "3:0-0-0", "form_quality_runs": [{"distance": 1600}]}},
              "2": {"horse_number": "2", "_data": {"track_stats_line": "3:1-0-0"}},
              "3": {"horse_number": "3"}, "4": {"horse_number": "4"}}
    (snap / "Race_1_Logic.json").write_text(json.dumps({"race_analysis": RACE, "horses": horses}), encoding="utf-8")
    for aid, w in (("EXP-20261201-05", {"venue_poor": -2.0}), ("EXP-20261201-08", {"trip_cut": -2.0})):
        races, info = F.collect_meeting(CORR[aid], m, FakeCore(snap), w)
        assert info["source"] == "snapshot"
        assert races == [] and info["skipped_races"] == 1  # 缺封存身分／見證，不能當 0


def test_backfill_form_quality_runs_keeps_persisted_horses(tmp_path):
    m = tmp_path / "2026-09-05 Randwick Race 1-8"
    m.mkdir()
    snap = tmp_path / "snap"
    snap.mkdir()
    horses = {"1": {"horse_number": "1", "_data": {"form_quality_runs": [{"distance": 1600}]}},
              "2": {"horse_number": "2", "_data": {}}}                    # 舊快照：冇存 form_quality_runs 嘅馬
    (snap / "Race_1_Logic.json").write_text(json.dumps({"race_analysis": RACE, "horses": horses}), encoding="utf-8")
    got = F.load_logic_fields(snap, 1, ("trip_cut",), m)                  # 冇 Formguide：補唔到 = 冇值，唔死
    assert got[1]["trip_cut"] is None and got[2]["trip_cut"] is None
    assert F.load_logic_fields(snap, 1, ("trip_cut",))[1]["trip_cut"] == 1.0   # 唔畀 meeting_dir = 唔補


def test_backfill_uses_snapshot_and_explicit_meeting_date(tmp_path, monkeypatch):
    from au_racing_engine import data_prep
    meeting = tmp_path / "2026-09-05 Randwick"
    snap = tmp_path / "offloaded" / "snapshot"
    meeting.mkdir()
    snap.mkdir(parents=True)
    (snap / "Race_1_Logic.json").write_text(json.dumps({"race_analysis": RACE, "horses": {"1": {}}}))
    (meeting / "09-05 Race 1 Formguide.md").write_text("1600")
    archived = snap / "09-05 Race 1 Formguide.md"
    archived.write_text("1600")

    def refresh(doc, facts, *, meeting_date):
        assert facts.parent == snap and meeting_date == "2026-09-05"
        source = facts.with_name(facts.name.replace("Facts", "Formguide"))
        doc["horses"]["1"]["_data"] = {"form_quality_runs": [{"distance": int(source.read_text())}] if source.exists() else []}
    monkeypatch.setattr(data_prep, "refresh_form_quality", refresh)
    read = lambda: F.load_logic_fields(snap, 1, ("trip_cut",), meeting)[1]["trip_cut"]
    assert read() is None
    (meeting / "09-05 Race 1 Formguide.md").write_text("1200")
    assert read() is None
    archived.unlink()
    assert read() is None


def test_fit_refuses_start_or_later_before_reading_source(tmp_path):
    script = F.REPO / "docs/experiments/patches/au_hyp_forward/fit_frozen.py"
    for until in ("2026-12-01", "2026-12-02"):
        result = subprocess.run([sys.executable, str(script), "--arm", "EXP-20261201-05", "--until", until,
                                 str(tmp_path / "missing.json"), str(tmp_path / "out.json")], capture_output=True, text=True)
        assert result.returncode != 0 and "必須早於 arm START" in result.stderr
        assert not (tmp_path / "out.json").exists()


def test_correction_arm_cannot_be_judged_alone():
    for arm in CORR.values():
        with pytest.raises(RuntimeError, match="judge_family"):
            F.judge_once(arm, [])


def test_holm_step_down_values():
    h = F.holm({"a": 0.01, "b": 0.02, "c": 0.03, "d": 0.04})
    assert [round(h[k]["p_holm"], 6) for k in "abcd"] == [0.04, 0.06, 0.06, 0.06]
    assert [h[k]["reject"] for k in "abcd"] == [True, False, False, False]
    h2 = F.holm({"a": 0.30, "b": 0.001})                     # 次序唔影響；m = 2
    assert h2["b"]["p_holm"] == 0.002 and h2["b"]["reject"] and not h2["a"]["reject"]


def _ev(p, verdict="PASS", gap=-0.001):
    return {"verdict": verdict, "ranking_ruler": {"verdict": verdict, "p_dlogloss_ge0_boot": p},
            "market_ruler": {"gap_change": {"dll_per_race": gap}}}


def test_family_verdict_needs_holm_and_arm_level_guard():
    ids = F.CORRECTION_FAMILY
    # 四個全部 arm 層 PASS，但 p 都係 0.03：未校正都過 0.05，Holm 之後最細 p×4 = 0.12 → 全部 FAIL（睇晒先揀一個 PASS 呢條路被綁死）
    v = F.family_verdicts({k: _ev(0.03) for k in ids})
    assert {x["verdict"] for x in v.values()} == {"FAIL"}
    assert all(x["arm_level_verdict"] == "PASS" and not x["family"]["holm_reject"] for x in v.values())
    # 一個 p 夠細（0.004×4 = 0.016）而且 arm 層 PASS → 只有佢 PASS
    evs = {k: _ev(0.5, "FAIL") for k in ids}
    evs[ids[0]] = _ev(0.004)
    v = F.family_verdicts(evs)
    assert v[ids[0]]["verdict"] == "PASS" and v[ids[0]]["family"]["p_holm"] == pytest.approx(0.016)
    assert all(v[k]["verdict"] == "FAIL" for k in ids[1:])
    # Holm 成立但 arm 層護欄／市場閘冇過 = FAIL
    evs[ids[0]] = _ev(0.004, "FAIL")
    assert F.family_verdicts(evs)[ids[0]]["verdict"] == "FAIL"
    with pytest.raises(ValueError):
        F.family_verdicts({ids[0]: _ev(0.01)})                   # 唔齊 = 唔判


def test_judge_family_waits_then_judges_once_for_all_four(tmp_path, monkeypatch):
    root = tmp_path / "au"
    root.mkdir()
    monkeypatch.setattr(F, "family_lock_path", lambda: tmp_path / "lock" / f"{F.FAMILY_ID}.json")
    monkeypatch.setattr(F, "load_frozen", lambda arm: {})
    monkeypatch.setattr(F.H1, "meeting_list", lambda r, s: [])
    ready = {"ids": set(F.CORRECTION_FAMILY[:3])}
    monkeypatch.setattr(F, "collect", lambda arm, m, w, core=None: ([{"arm": arm.id}], {"offline": []}))
    monkeypatch.setattr(F, "forward_counts", lambda arm, races: {"cutoff": "2027-02-01" if arm.id in ready["ids"] else None})
    monkeypatch.setattr(F, "evaluate", lambda arm, races, **kw: _ev(0.004 if arm.id.endswith("08") else 0.4,
                                                                    "PASS" if arm.id.endswith("08") else "FAIL"))
    with pytest.raises(F.NonProductionJudge):
        F.judge_family(root, tmp_path / "other")
    got = F.judge_family(root, root)
    assert got["state"] == "waiting_family" and got["waiting_for"] == [F.CORRECTION_FAMILY[3]]
    assert not any(F.verdict_path(F.ARMS[a]).exists() for a in F.CORRECTION_FAMILY)       # 未齊 = 一個都唔封
    ready["ids"] = set(F.CORRECTION_FAMILY)
    got = F.judge_family(root, root)
    assert got["state"] == "evaluated"
    assert F.family_lock_path().exists()
    assert all(F.load_verdict(F.ARMS[a])["evaluation"] == got["evaluations"][a] for a in F.CORRECTION_FAMILY)
    assert not any(F.verdict_path(F.ARMS[a]).exists() for a in F.CORRECTION_FAMILY)
    assert got["evaluations"]["EXP-20261201-08"]["verdict"] == "PASS"
    assert got["evaluations"]["EXP-20261201-05"]["verdict"] == "FAIL"
    with pytest.raises(F.AlreadyJudged):
        F.judge_family(root, root)


def test_ruler_reports_one_sided_bootstrap_p():
    import au_logloss_ruler as L
    rng = np.random.default_rng(3)
    races = []
    for d in range(45):
        for k in range(6):
            rows = [{"n": i + 1, "ability": float(rng.normal(60, 3)), "sp": float(rng.uniform(2, 30)), "pos": 0} for i in range(8)]
            for x, p in zip(rows, rng.permutation(8) + 1):
                x["pos"] = int(p)
            races.append({"date": (date(2026, 8, 5) + timedelta(days=d)).isoformat(), "meeting": f"m{d}", "race": k + 1, "rows": rows})
    cand = [dict(r, rows=[dict(x, ability=x["ability"] + 0.5 * (x["n"] == 1)) for x in r["rows"]]) for r in races]
    out = L.evaluate(races, cand, nnull=5, version="v2")
    assert 0 < out["p_dlogloss_ge0_boot"] <= 1


def test_family_interrupted_second_arm_write_can_retry(tmp_path, monkeypatch):
    root = tmp_path / "au"
    root.mkdir()
    monkeypatch.setattr(F, "load_frozen", lambda arm: {})
    monkeypatch.setattr(F.H1, "meeting_list", lambda r, s: [])
    monkeypatch.setattr(F, "collect", lambda arm, m, w: ([{}], {"offline": []}))
    monkeypatch.setattr(F, "forward_counts", lambda arm, races: {"cutoff": "2027-02-01"})
    monkeypatch.setattr(F, "evaluate", lambda arm, races, **kw: _ev(0.4, "FAIL"))
    original_dump = F.json.dump

    def fail_on_second_arm(doc, fh, **kwargs):
        fh.write(json.dumps({F.CORRECTION_FAMILY[0]: doc["arms"][F.CORRECTION_FAMILY[0]]}))
        fh.write('\n{"second_arm":')
        raise OSError("simulated second arm write failure")

    monkeypatch.setattr(F.json, "dump", fail_on_second_arm)
    with pytest.raises(OSError, match="second arm"):
        F.judge_family(root, root)
    assert not F.family_lock_path().exists()
    assert not list((tmp_path / "lock").iterdir())
    monkeypatch.setattr(F.json, "dump", original_dump)
    result = F.judge_family(root, root)
    assert result["state"] == "evaluated"
    assert all(F.load_verdict(F.ARMS[a])["evaluation"] == result["evaluations"][a] for a in F.CORRECTION_FAMILY)
    with pytest.raises(F.AlreadyJudged):
        F.judge_family(root, root)


def test_nonfinite_bootstrap_cannot_make_other_arm_pass(monkeypatch):
    import au_logloss_ruler as L
    race = {"date": "2026-12-01", "meeting": "m", "race": 1,
            "rows": [{"ability": float(i), "pos": i + 1} for i in range(4)]}
    bad = dict(race, rows=[dict(x) for x in race["rows"]])
    bad["rows"][0]["ability"] = float("nan")
    monkeypatch.setattr(L, "calibrations", lambda races, version: {race["date"]: (0, 1, 1)})
    monkeypatch.setattr(L, "BOOTSTRAP", 20)
    with np.errstate(invalid="ignore"):
        ranking = L.evaluate([race], [bad], nnull=1)
    assert ranking["verdict"] == "REJECT"
    assert ranking["p_dlogloss_ge0_boot"] is None
    ids = F.CORRECTION_FAMILY
    evs = {ids[0]: {"verdict": "FAIL", "ranking_ruler": ranking}, ids[1]: _ev(0.015),
           ids[2]: _ev(0.5, "FAIL"), ids[3]: _ev(0.6, "FAIL")}
    verdicts = F.family_verdicts(evs)
    assert verdicts[ids[0]]["family"]["p"] == 1
    assert verdicts[ids[1]]["family"]["m"] == 4
    assert verdicts[ids[1]]["verdict"] == "FAIL"
    assert verdicts[ids[1]]["family"]["p_holm"] == pytest.approx(0.06)
    for invalid in (float("nan"), float("inf"), -1, 2):
        evs[ids[0]] = _ev(invalid, "FAIL")
        assert F.family_verdicts(evs)[ids[1]]["verdict"] == "FAIL"


def test_registered_status_collection_uses_same_strict_candidates(monkeypatch, tmp_path):
    from dataclasses import replace
    arm = replace(H2, registered_at='2026-12-01T00:00:00+00:00', end_date='2027-12-01')
    base = object()
    monkeypatch.setattr(F.H1, '_core', lambda: base)
    checked = []
    def collect_meeting(_arm, _meeting, core, _weights):
        checked.append(core)
        return [], {'source': 'snapshot', 'skipped_races': 0}
    monkeypatch.setattr(F, 'collect_meeting', collect_meeting)
    F.collect(arm, [tmp_path], {})
    assert len(checked) == 1 and isinstance(checked[0], F.StrictJudgeCore)
    assert checked[0]._core is base


def test_strict_snapshot_uses_sealed_clock_after_old_1130_cutoff(tmp_path, monkeypatch):
    import hashlib
    import learning_snapshot_observer as observer
    meeting = tmp_path / '2026-12-08 Randwick Race 1-1'
    folder = meeting / '_prediction_snapshots' / '001'
    folder.mkdir(parents=True)
    timetable = json.dumps({'venue': 'Randwick', 'races': {'1': '2026-12-08T14:00:00+11:00'}}).encode()
    seal = json.dumps({'decision_at': '2026-12-08T01:00:00+00:00', 'missing': [],
                       'source': {'name': 'Race_Start_Times.json', 'sha256': hashlib.sha256(timetable).hexdigest()},
                       'tz_basis': {'state': 'NSW', 'timezone': 'Australia/Sydney', 'source': 'venue_state_exact'},
                       'races': {'1': '2026-12-08T03:00:00Z'}}).encode()
    files = {'Race_Start_Times.json': timetable, 'Race_Start_Times.sealed.json': seal,
             'Race_1_Auto_Scoring.csv': b'horse_no\n1\n'}
    for name, raw in files.items():
        (folder / name).write_bytes(raw)
    manifest = {'domain': 'au', 'event_id': meeting.name, 'append_only': True,
                'created_at': '2026-12-08T01:00:00+00:00',
                'files': [{'name': n, 'sha256': hashlib.sha256(b).hexdigest()} for n, b in files.items()]}
    (folder / 'manifest.json').write_text(json.dumps(manifest))
    monkeypatch.setattr(observer, 'first_observation', lambda *a, **k: None)
    class Core:
        SNAPSHOT_DIRS = ['_prediction_snapshots']
        def au_prerace_cutoff(self, _):
            raise AssertionError('live fallback clock must not be used')
    selected, _, cutoff = F.StrictJudgeCore(Core()).select_prerace_snapshot(meeting)
    assert selected == folder and cutoff == datetime(2026, 12, 8, 3, tzinfo=timezone.utc)


def test_registered_family_offline_clears_ready(monkeypatch, tmp_path):
    from dataclasses import replace
    arm = replace(H2, registered_at='2026-12-01T00:00:00+00:00', family_id='test')
    monkeypatch.setattr(F, 'registered_family_lock_path', lambda _: tmp_path / 'locks' / 'family.json')
    monkeypatch.setattr(F, 'production_learning_root', lambda: tmp_path / 'learning')
    monkeypatch.setattr(F, 'load_verdict', lambda _: None)
    monkeypatch.setattr(F, 'load_frozen', lambda _: {})
    monkeypatch.setattr(F.H1, 'meeting_list', lambda *a: [])
    monkeypatch.setattr(F, 'collect', lambda *a: ([], {'offline': []}))
    monkeypatch.setattr(F, 'status', lambda *a: {'ready': True, 'state': 'ready'})
    monkeypatch.setattr(F, 'judge_registered_family', lambda *a: {'state': 'blocked_offline', 'blocked': ['offline']})
    result = F.run_arm(arm, 'evaluate', tmp_path / 'status.json', tmp_path)
    assert result['state'] == 'blocked_offline' and result['ready'] is False


def test_strict_calibration_selects_latest_before_legacy_cutoff(tmp_path):
    import hashlib
    meeting = tmp_path / '2026-11-30 Randwick Race 1-1'
    for name, hour in [('early', 0), ('latest', 0), ('late', 2)]:
        folder = meeting / '_prediction_snapshots' / name
        folder.mkdir(parents=True)
        raw = b'horse_no\n1\n'
        (folder / 'Race_1_Auto_Scoring.csv').write_bytes(raw)
        minute = 20 if name == 'latest' else 0
        manifest = {'created_at': datetime(2026, 11, 30, hour, minute, tzinfo=timezone.utc).isoformat(),
                    'files': [{'name': 'Race_1_Auto_Scoring.csv', 'sha256': hashlib.sha256(raw).hexdigest()}]}
        (folder / 'manifest.json').write_text(json.dumps(manifest))
    class Core:
        SNAPSHOT_DIRS = ['_prediction_snapshots']
        def au_prerace_cutoff(self, _):
            return datetime(2026, 11, 30, 1, tzinfo=timezone.utc)
    core = F.StrictJudgeCore(Core())
    selected, _, _ = core.select_prerace_snapshot(meeting, calibration=True)
    assert selected.name == 'latest'
    assert core.select_prerace_snapshot(meeting)[0] is None


def test_run_arm_status_offline_clears_ready(monkeypatch, tmp_path):
    monkeypatch.setattr(F, 'production_learning_root', lambda: tmp_path / 'learning')
    monkeypatch.setattr(F, 'load_verdict', lambda _: None)
    monkeypatch.setattr(F, 'load_frozen', lambda _: {})
    monkeypatch.setattr(F.H1, 'meeting_list', lambda *a: [])
    monkeypatch.setattr(F, 'collect', lambda *a: ([], {'offline': ['missing meeting']}))
    monkeypatch.setattr(F, 'status', lambda *a: {'ready': True, 'state': 'ready'})
    result = F.run_arm(H2, 'status', tmp_path / 'status.json', tmp_path)
    assert result['state'] == 'blocked_offline'
    assert result['ready'] is False and result['blocked'] == ['missing meeting']


@pytest.mark.parametrize('failure_stage,error', [
    ('enumerate', OSError('inaccessible')),
    ('collect', OSError('unreadable')),
    ('collect', ValueError('invalid manifest')),
])
def test_registered_collection_failure_replaces_stale_ready(monkeypatch, tmp_path, failure_stage, error):
    from dataclasses import replace
    arm = replace(H2, registered_at='2026-12-01T00:00:00+00:00', end_date='2027-12-01', family_id='test-family')
    out = tmp_path / 'status.json'
    out.write_text('{"ready": true, "state": "ready"}')
    monkeypatch.setattr(F, 'production_learning_root', lambda: tmp_path / 'learning')
    monkeypatch.setattr(F, 'load_verdict', lambda _: None)
    monkeypatch.setattr(F, 'load_frozen', lambda _: {})
    def enumerate_meetings(*args):
        if failure_stage == 'enumerate': raise error
        return [tmp_path]
    def collect(*args):
        raise error
    monkeypatch.setattr(F, 'strict_meeting_list', enumerate_meetings)
    monkeypatch.setattr(F.H1, 'meeting_list', lambda *a: pytest.fail('must use strict enumeration'))
    monkeypatch.setattr(F, 'collect', collect)
    result = F.run_arm(arm, 'status', out, tmp_path)
    assert result['state'] == 'blocked_offline' and result['ready'] is False
    assert json.loads(out.read_text()) == result


def test_strict_manifest_rejects_fifo(tmp_path):
    import os
    os.mkfifo(tmp_path / 'manifest.json')
    with pytest.raises(ValueError):
        F.StrictJudgeCore(object())._verify(tmp_path)


def test_registered_selection_prefers_latest_witnessed_snapshot(tmp_path, monkeypatch):
    import hashlib
    import learning_sealed_extract as extract
    meeting = tmp_path / '2026-12-08 Randwick Race 1-1'
    for name, hour in [('old', 1), ('new', 2)]:
        folder = meeting / '_prediction_snapshots' / name
        folder.mkdir(parents=True)
        files = {'Race_1_Auto_Scoring.csv': b'horse_no\n1\n',
                 'Race_Start_Times.sealed.json': b'{"races":{"1":"x"}}'}
        for filename, raw in files.items():
            (folder / filename).write_bytes(raw)
        manifest = {'created_at': f'2026-12-08T0{hour}:00:00+00:00',
                    'files': [{'name': n, 'sha256': hashlib.sha256(raw).hexdigest()} for n, raw in files.items()]}
        (folder / 'manifest.json').write_text(json.dumps(manifest))
    def validate(*args, manifest_bytes, **kwargs):
        decision = json.loads(manifest_bytes)['created_at']
        return True, [], {'decision_at': decision, 'event_start': '2026-12-08T04:00:00+00:00',
                          'cutoff': '2026-12-08T04:00:00+00:00',
                          'observed_at': '2026-12-08T01:10:00+00:00' if 'T01:' in decision else None}
    monkeypatch.setattr(extract, 'validate_sealed_extract', validate)
    class Core:
        SNAPSHOT_DIRS = ['_prediction_snapshots']
    core = F.StrictJudgeCore(Core())
    selected, _, _ = core.select_prerace_snapshot(meeting, registered_at='2026-12-01T00:00:00+00:00')
    assert selected.name == 'old'
    assert len(core.snapshot_candidates(meeting)) == 2


def test_registered_sealed_and_fit_share_trip_and_require_venue_witness(tmp_path):
    from learning_sealed_extract import au_atom_value
    meeting = tmp_path / '2026-12-01 Randwick Race 1-8'
    meeting.mkdir()
    snap = tmp_path / 'snapshot'
    snap.mkdir()
    race = {'distance': '1200m', 'meeting_intelligence': {'date': '2026-12-01', 'venue': 'Randwick'}}
    horse = {'horse_number': 1, '_data': {'track_stats_line': '2:0-0-0',
             'form_quality_runs': [{'date': '2026-11-20', 'distance': 1600}]},
             'python_auto': {'preparation_cycle': {'as_of': '2026-12-01', 'evidence_dates': ['2026-11-20']}}}
    (snap / 'Race_1_Logic.json').write_text(json.dumps({'race_analysis': race, 'horses': {'1': horse}}))
    fields = ('trip_cut', 'venue_poor')
    result = F.load_logic_fields(snap, 1, fields, meeting)
    verified = F.load_logic_fields(snap, 1, fields, meeting, reader=lambda p, n: (p / n).read_bytes())
    assert result == verified == {1: {'trip_cut': 1.0, 'venue_poor': None}}
    assert au_atom_value(horse, race, meeting.name, 'trip:大幅縮程') is True
    assert au_atom_value(horse, race, meeting.name, 'venue:同場未上過名') is None
    assert F.load_logic_fields(snap, 1, fields, meeting, witnessed=True)[1]['venue_poor'] == 1.0
    del horse['_data']['form_quality_runs']
    (snap / 'Race_1_Logic.json').write_text(json.dumps({'race_analysis': race, 'horses': {'1': horse}}))
    assert F.load_logic_fields(snap, 1, fields, meeting)[1]['trip_cut'] is None


@pytest.mark.parametrize("mode", ["stable", "conflict", "offline", "new_observation"])
def test_venue_status_pins_witness_once_and_checks_again_before_writing(monkeypatch, tmp_path, mode):
    arm = CORR["EXP-20261201-05"]
    out = tmp_path / "status.json"
    out.write_text(json.dumps({"ready": True, "state": "ready"}))
    monkeypatch.setattr(F, "production_learning_root", lambda: tmp_path / "learning")
    monkeypatch.setattr(F, "load_verdict", lambda _: None)
    monkeypatch.setattr(F, "load_frozen", lambda _: {})
    monkeypatch.setattr(F.H1, "meeting_list", lambda *a: [])
    checks = []
    obs = F.observer
    def read(**kwargs):
        checks.append(True)
        if len(checks) == 2:
            if mode == "offline":
                raise obs.WitnessOffline("no heartbeat")
            if mode == "conflict":
                return [{"event": "conflict", "domain": "au", "path": "a", "manifest_sha256": "1"*64}]
            if mode == "new_observation":
                return [{"event": "observe", "domain": "au", "path": "a", "manifest_sha256": "1"*64,
                         "observed_at": "2026-12-01T05:00:00Z"}]
        return []
    monkeypatch.setattr(obs, "verified_observations", read)
    def collect(*args):
        for _ in range(20):
            assert obs.first_observation("au", "1"*64, "2026-12-01T06:00:00Z") is None
        return [], {"offline": []}
    monkeypatch.setattr(F, "collect", collect)
    monkeypatch.setattr(F, "status", lambda *args: {"ready": True, "state": "ready"})
    result = F.run_arm(arm, "status", out, tmp_path)
    assert len(checks) == 2
    ok = mode in {"stable", "new_observation"}
    assert result["ready"] is ok
    assert result["state"] == ("ready" if ok else "blocked_offline")
    assert json.loads(out.read_bytes()) == result
    assert obs._BATCH_ROWS.get() is None


def test_no_batch_when_evaluating_or_status_has_no_venue(monkeypatch, tmp_path):
    monkeypatch.setattr(F, "production_learning_root", lambda: tmp_path / "learning")
    monkeypatch.setattr(F, "load_verdict", lambda _: None)
    monkeypatch.setattr(F, "load_frozen", lambda _: {})
    monkeypatch.setattr(F.H1, "meeting_list", lambda *a: [])
    monkeypatch.setattr(F, "collect", lambda *a: ([], {"offline": []}))
    monkeypatch.setattr(F, "status", lambda *a: {"ready": False, "state": "collecting"})
    monkeypatch.setattr(F.observer, "observation_batch", lambda: pytest.fail("unexpected witness cache"))
    for arm, command in [(CORR["EXP-20261201-05"], "evaluate"), (H2, "status")]:
        result = F.run_arm(arm, command, tmp_path / "status.json", tmp_path)
        assert result["state"] == "collecting"


def test_witness_unavailable_is_not_a_horse_with_missing_venue(monkeypatch, tmp_path):
    m = tmp_path / "2026-12-01 Randwick Race 1-8"
    m.mkdir()
    snap = tmp_path / "snap"
    snap.mkdir()
    (snap / "manifest.json").write_text('{"files":[]}')
    def offline(*a, **kwargs):
        raise F.observer.WitnessOffline("lost heartbeat")
    monkeypatch.setattr(F.learning_sealed_extract, "validate_sealed_extract", offline)
    with pytest.raises(F.observer.WitnessOffline):
        F.collect_meeting(CORR["EXP-20261201-05"], m, FakeCore(snap), {})


def test_run_day_overrides_the_clock_across_midnight(monkeypatch):
    monkeypatch.setenv("WC_AU_RUN_DAY", "2026-12-23")
    assert F.sydney_today() == "2026-12-23"
