"""SL-PR3c-2：自學登記 arm 盲跑、共用清單、通知、家族 Holm 判決（全部合成資料，唔讀生產登記）。"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve()
SCRIPTS = HERE.parents[1] / "scripts"
DAILY = HERE.parents[2] / "au_daily_auto"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(DAILY))
sys.path.insert(0, str(HERE.parents[3] / "shared_wong_choi"))

import au_hypothesis_forward as F  # noqa: E402
import au_registered_arm as R  # noqa: E402

_REAL_LOCK_PATH = F.registered_family_lock_path
REG_AT = "2026-12-10T03:00:00+00:00"          # 悉尼 2026-12-10 14:00
FAMILY = "au-L4-2026Q4"


def _manifest(aid, *, end="2027-06-30"):
    return {"arm_id": aid, "hypothesis_id": "H-x", "registered_at": REG_AT, "family_id": FAMILY,
            "dsl": {"domain": "au", "direction": "model_over", "N": 3, "min_days": 2, "end_date": end,
                    "family": FAMILY, "cohort": ["days:隔 36–89 日"], "template_id": "days_ind", "params": {}},
            "power_report": {"frozen": {"sha256": hashlib.sha256(aid.encode()).hexdigest()}}}


@pytest.fixture
def learn(tmp_path, monkeypatch):
    """假 registry：每個 arm 一份 frozen 檔；registered_arms 回指定 good／rejected。"""
    import learning_snapshot_observer as observer
    monkeypatch.setattr(observer, "first_observation", lambda *a, decision_at, **kw: decision_at)
    monkeypatch.setattr(observer, "verified_observations", lambda **kw: [])
    root = tmp_path / "control"
    monkeypatch.setattr(observer, "WITNESS_ROOT", root)
    (root / "learning").mkdir(parents=True)
    state = {"good": [], "rejected": [], "error": None, "closures": [], "chain_extra": []}

    def add(aid, **kw):
        m = _manifest(aid, **kw)
        sha = m["power_report"]["frozen"]["sha256"]
        doc = json.dumps({"weights": {"days36_89": -1.5}}).encode()
        sha = hashlib.sha256(doc).hexdigest()
        m["power_report"]["frozen"]["sha256"] = sha
        folder = root / "learning" / "frozen" / aid
        folder.mkdir(parents=True, exist_ok=True)
        (folder / (sha + ".json")).write_bytes(doc)
        state["good"].append({"manifest": m, "family": {"members": [["a"], ["b"], ["c"]], "alpha": 0.05,
                                                        "quarter": "2026Q4", "sha256": "f" * 64},
                              "compiled": R.CompiledArm(aid, F.Term("days36_89", "ind", "days_since_last",
                                                                    bin="隔 36–89 日"), "EXP-20261201-07")})
        return m

    def fake(r):
        if state["error"]:
            raise ValueError(state["error"])
        return list(state["good"]), list(state["rejected"])
    monkeypatch.setattr(R, "registered_arms", fake)
    import learning_registry as registry

    def chain_members(r, fid):         # 鏈上本家族全體（chain_extra = 已登記但而家被隔離）
        return sorted([g["manifest"]["arm_id"] for g in state["good"] if g["manifest"]["family_id"] == fid]
                      + list(state["chain_extra"]))
    monkeypatch.setattr(registry, "family_members", chain_members)

    def run_if_unchanged(r, fid, expect, fn):
        if chain_members(r, fid) != sorted(expect):
            return False
        fn()
        return True
    monkeypatch.setattr(registry, "run_if_family_unchanged", run_if_unchanged)

    def fake_close(r, fid, now=None, expect_seq=None, expect_members=None):   # 真 close_family 喺 test_learning_registry 測
        existing = registry.read_family_closure(r, fid)
        if existing:
            return existing
        members = chain_members(r, fid)
        if state.get("insert_before_close"):                   # 模擬鎖內先見到本家族新登記
            state["insert_before_close"]()
            state["insert_before_close"] = None
            return None
        if expect_members is not None and members != sorted(expect_members):
            return None
        doc = {"family_id": fid, "closed_at": "x", "chain_seq": 0, "members": members}
        path = registry.family_closed_path(r, fid)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(doc))
        state["closures"].append(fid)
        return doc
    monkeypatch.setattr(registry, "close_family", fake_close)
    monkeypatch.setattr(F, "production_learning_root", lambda: root)
    monkeypatch.setattr(F, "learning_root", lambda: root)
    monkeypatch.setattr(F, "registered_family_lock_path", lambda fid: tmp_path / "lock" / f"learning-{fid}.json")
    monkeypatch.setattr(F, "verdict_path", lambda arm: tmp_path / "lock" / f"{arm.id}.json")
    return root, state, add


def _seal(row, raw):
    sources = {}
    if raw is not None:
        doc = json.loads(raw)
        # Complete source timetable and timezone provenance, as captured by the sealer.
        races = doc['races']
        for n in ('1', '2', '3'):
            races.setdefault(n, next(iter(races.values())))
        venue = row['meeting'][11:].rsplit(' Race 1-', 1)[0]
        table = json.dumps({'venue': venue, 'races': races}).encode()
        sources['Race_Start_Times.json'] = table
        doc['source'] = {'name': 'Race_Start_Times.json', 'sha256': hashlib.sha256(table).hexdigest()}
        doc['tz_basis'] = {'timezone': 'Australia/Sydney', 'state': 'NSW', 'source': 'venue_state_exact'}
        sources['Race_Start_Times.sealed.json'] = json.dumps(doc).encode()
    manifest = {"domain": "au", "event_id": row["meeting"], "append_only": True,
                "created_at": row["published_at"], "files": [
                    {"name": name, "sha256": hashlib.sha256(data).hexdigest()} for name, data in sources.items()]}
    row["sealed_sources"] = sources
    row["manifest_bytes"] = json.dumps(manifest).encode()
    row["manifest_sha256"] = hashlib.sha256(row["manifest_bytes"]).hexdigest()
    return row


def _race(date, race, pub, meeting="Randwick"):
    row = {"date": date, "meeting": f"{date} {meeting} Race 1-3", "race": race, "source": F.SOURCE_TAG,
           "published_at": pub, "rows": [{"n": i, "ability": 60.0 - i, "pos": i, "sp": 2.0 * i} for i in (1, 2, 3, 4)]}
    return _seal(row, json.dumps({"decision_at": pub, "missing": [], "races": {"1": date + "T10:00:00+00:00", str(race): date + "T10:00:00+00:00"}}).encode())


# 1. 載入、隔離、撞舊 ID、斷鏈

def test_registered_arms_load_with_frozen_weights_and_isolation(learn):
    root, state, add = learn
    add("L-au-1")
    state["rejected"].append({"arm_id": "L-bad", "reason": "manifest hash mismatch"})
    arms, rejected, error = F.registered()
    assert error is None and list(arms) == ["L-au-1"]
    arm = arms["L-au-1"]
    assert arm.registered and arm.start == "2026-12-10" and arm.target_races == 3 and arm.target_days == 2
    assert F.load_frozen(arm) == {"days36_89": -1.5}
    assert [r["arm_id"] for r in rejected] == ["L-bad"]
    assert set(F.all_arms()) == set(F.ARMS) | {"L-au-1"}


def test_registered_cannot_shadow_static_arm(learn):
    _root, _state, add = learn
    add("EXP-20261201-07")
    arms, rejected, _ = F.registered()
    assert "EXP-20261201-07" not in arms and rejected and "撞" in rejected[0]["reason"]
    assert F.all_arms()["EXP-20261201-07"] is F.ARMS["EXP-20261201-07"]


def test_frozen_byte_change_fails_closed(learn):
    root, _state, add = learn
    m = add("L-au-1")
    arm = F.registered()[0]["L-au-1"]
    sha = m["power_report"]["frozen"]["sha256"]
    path = root / "learning" / "frozen" / "L-au-1" / (sha + ".json")
    path.write_bytes(path.read_bytes() + b" ")
    with pytest.raises(F.FrozenParamsChanged):
        F.load_frozen(arm)


def test_broken_chain_stops_registry_only(learn, tmp_path, capsys):
    _root, state, add = learn
    add("L-au-1")
    state["error"] = "truncated chain"
    arms, _rej, error = F.registered()
    assert arms == {} and "truncated chain" in error
    assert F.main(["list", "--work-dir", str(tmp_path / "w")]) == 0
    doc = json.loads(capsys.readouterr().out.splitlines()[0])
    assert doc["arms"] == list(F.ARMS) and "truncated chain" in doc["registry_error"]     # 靜態照跑
    listed = json.loads((tmp_path / "w" / F.REGISTERED_LIST_FILE).read_text())
    assert listed["arms"] == [] and listed["registry_error"]


# 2. 盲跑：登記後先計、去重、到期日

def test_only_post_registration_snapshots_count_and_dedup(learn):
    _root, _state, add = learn
    add("L-au-1")
    arm = F.registered()[0]["L-au-1"]
    races = [_race("2026-12-01", 1, "2026-12-01T00:00:00+00:00"),          # start 前：只做校準，唔計 forward
             _race("2026-12-10", 1, "2026-12-10T02:00:00+00:00"),          # 登記前發佈 = 唔計
             _race("2026-12-10", 2, "2026-12-10T04:00:00+00:00"),
             _race("2026-12-10", 2, "2026-12-10T04:00:00+00:00"),          # 同一場兩次 = 一次
             _race("2026-12-11", 1, "2026-12-11T01:00:00+00:00"),
             _race("2026-12-12", 1, "bad")]                                 # 冇時間 = 唔計
    kept = F._after_registration(arm, races)
    assert [(r["date"], r["race"]) for r in kept] == [("2026-12-01", 1), ("2026-12-10", 2), ("2026-12-11", 1)]
    c = F.forward_counts(arm, races)
    assert c["races"] == 2 and c["days"] == 2 and c["cutoff"] is None              # 要 3 場
    c = F.forward_counts(arm, races + [_race("2026-12-11", 2, "2026-12-11T01:00:00+00:00")])
    assert c["cutoff"] == "2026-12-11"


def test_first_cutoff_is_scoped_to_meeting_date_and_venue(learn):
    _, _, add = learn
    add('L-au-1')
    arm = F.registered()[0]['L-au-1']
    early = _race('2026-12-10', 1, '2026-12-10T04:00:00+00:00')
    _seal(early, json.dumps({'decision_at': early['published_at'], 'missing': [],
                            'races': {'1': '2026-12-10T05:00:00+00:00'}}).encode())
    other_venue = _race('2026-12-10', 1, '2026-12-10T06:00:00+00:00', 'Warwick Farm')
    next_day = _race('2026-12-11', 1, '2026-12-11T06:00:00+00:00')
    kept, excluded = F._registration_sample(arm, [early, other_venue, next_day])
    assert len(kept) == 3 and not excluded


def test_races_after_end_date_do_not_count(learn, monkeypatch):
    _root, _state, add = learn
    add("L-au-1", end="2026-12-10")
    arm = F.registered()[0]["L-au-1"]
    races = [_race("2026-12-10", 2, "2026-12-10T04:00:00+00:00")] + \
        [_race("2026-12-11", k, "2026-12-11T01:00:00+00:00") for k in (1, 2, 3)]
    assert F.forward_counts(arm, races)["cutoff"] is None
    monkeypatch.setattr(F, "sydney_today", lambda: "2026-12-11")
    st = F.status(arm, races, {}, {"days36_89": -1.5})
    assert st["expired"] is True and st["state"] == "expired" and st["ready"] is False


def test_static_arms_unchanged_by_registration_filter():
    arm = F.ARMS["EXP-20261201-07"]
    races = [_race("2026-12-10", 1, "bad"), _race("2026-12-10", 1, "bad")]
    assert F._after_registration(arm, races) is races


# 3. 家族 Holm：季尾、到期未定、未登記 p=1、封一次

def _patch_collect(monkeypatch, ready_ids):
    monkeypatch.setattr(F.H1, "meeting_list", lambda r, s: [])
    monkeypatch.setattr(F, "strict_meeting_list", lambda r, s: [])
    monkeypatch.setattr(F, "collect", lambda arm, m, w, core=None: ([{"arm": arm.id}], {"offline": []}))
    monkeypatch.setattr(F, "forward_counts",
                        lambda arm, races: {"cutoff": "2027-02-01" if arm.id in ready_ids else None})


def _ev(p, verdict):
    return {"verdict": verdict, "ranking_ruler": {"p_dlogloss_ge0_boot": p}}


def test_family_waits_for_quarter_end_then_window_then_seals_once(learn, tmp_path, monkeypatch):
    _root, _state, add = learn
    add("L-au-1"); add("L-au-2", end="2027-01-31")
    prod = tmp_path / "au"
    prod.mkdir()
    ready = {"L-au-1"}
    _patch_collect(monkeypatch, ready)
    monkeypatch.setattr(F, "evaluate", lambda arm, races, **kw: _ev(0.001, "PASS"))
    with pytest.raises(F.NonProductionJudge):
        F.judge_registered_family(FAMILY, prod, tmp_path / "other")
    got = F.judge_registered_family(FAMILY, prod, prod, today="2026-12-31")
    assert got["state"] == "waiting_family" and got["waiting_for"][0].startswith("quarter_end")
    got = F.judge_registered_family(FAMILY, prod, prod, today="2027-01-15")
    assert got == {"state": "waiting_family", "waiting_for": ["L-au-2"]}
    got = F.judge_registered_family(FAMILY, prod, prod, today="2027-02-01")          # L-au-2 到期仍缺數
    assert got["state"] == "evaluated"
    e1, e2 = got["evaluations"]["L-au-1"], got["evaluations"]["L-au-2"]
    assert e2["verdict"] == "UNDETERMINED" and e2["family"]["p"] == 1.0
    # m = 3（一個成員未登記，計 p=1），Holm：0.001×3 = 0.003 ≤ 0.05
    assert e1["family"]["m"] == 3 and e1["family"]["unregistered_members"] == 1
    assert e1["verdict"] == "PASS" and e1["family"]["holm_reject"]
    with pytest.raises(F.AlreadyJudged):
        F.judge_registered_family(FAMILY, prod, prod, today="2027-02-01")
    arm = F.registered()[0]["L-au-1"]
    assert F.load_verdict(arm)["evaluation"] == e1
    assert not F.verdict_path(arm).exists()                                           # 唔會單獨封


def test_family_holm_counts_missing_members_as_p1(learn, tmp_path, monkeypatch):
    _root, _state, add = learn
    add("L-au-1")
    prod = tmp_path / "au"
    prod.mkdir()
    _patch_collect(monkeypatch, {"L-au-1"})
    monkeypatch.setattr(F, "evaluate", lambda arm, races, **kw: _ev(0.02, "PASS"))
    got = F.judge_registered_family(FAMILY, prod, prod, today="2027-02-01")
    e = got["evaluations"]["L-au-1"]
    # 單獨睇 0.02 < 0.05 會過；m=3 Holm 0.06 > 0.05 → FAIL，arm 層照記 PASS
    assert e["family"]["p_holm"] == pytest.approx(0.06) and e["verdict"] == "FAIL" and e["arm_level_verdict"] == "PASS"


def test_family_arm_level_fail_never_passes(learn, tmp_path, monkeypatch):
    _root, _state, add = learn
    add("L-au-1")
    prod = tmp_path / "au"
    prod.mkdir()
    _patch_collect(monkeypatch, {"L-au-1"})
    monkeypatch.setattr(F, "evaluate", lambda arm, races, **kw: _ev(0.0001, "FAIL"))
    got = F.judge_registered_family(FAMILY, prod, prod, today="2027-02-01")
    assert got["evaluations"]["L-au-1"]["verdict"] == "FAIL"


def test_registered_arm_cannot_be_judged_alone(learn):
    _root, _state, add = learn
    add("L-au-1")
    with pytest.raises(RuntimeError, match="judge_registered_family"):
        F.judge_once(F.registered()[0]["L-au-1"], [])


# 4. runner 同 tracker 共讀同一份清單；通知送達先記帳

def test_tracker_reads_same_list_and_notifies_once(learn, tmp_path, capsys):
    import au_forward_tracker as T
    _root, _state, add = learn
    add("L-au-1")
    work = tmp_path / "w"
    assert F.main(["list", "--work-dir", str(work)]) == 0
    listing = json.loads(capsys.readouterr().out.splitlines()[0])
    tests, problem = T.registered_tests(work)
    assert problem == "" and [t.experiment for t in tests] == [a for a in listing["arms"] if a not in F.ARMS]
    arm = F.registered()[0]["L-au-1"]
    assert tests[0].status_file == F.status_file_name(arm) and tests[0].ready_from_status
    (work / tests[0].status_file).write_text(json.dumps({"races_collected": 3, "target_races": 3, "ready": True}))
    sent = []
    T.check(work_dir=work, push=lambda text: sent.append(text) and False, tests=tests)     # 送唔到
    state = json.loads((work / T.STATE_FILE).read_text())
    assert len(sent) == 1 and tests[0].key not in state["notified"]                      # 唔記帳，下次再試
    T.check(work_dir=work, push=lambda text: sent.append(text) or True, tests=tests)
    T.check(work_dir=work, push=lambda text: sent.append(text) or True, tests=tests)
    assert len(sent) == 2                                                                # 成功之後唔再推


def test_tracker_default_includes_registered_and_reports_chain_error(learn, tmp_path, monkeypatch):
    import au_forward_tracker as T
    _root, state, add = learn
    add("L-au-1")
    work = tmp_path / "w"
    work.mkdir()
    F.write_registered_list(work, F.registered()[0], [], None)
    seen = []
    monkeypatch.setattr(T, "progress", lambda t, **kw: seen.append(t.key) or
                        {"count": 0, "minimum": t.minimum, "ready": False, "done": False, "error": ""})
    T.check(work_dir=work, push=lambda text: True)
    assert len(seen) == len(T.FORWARD_TESTS) + 1 and seen[-1].startswith("learn_L-au-1_")
    F.write_registered_list(work, {}, [], "truncated chain")
    assert T.registered_tests(work) == ((), "登記鏈：truncated chain")


def test_runner_parses_listing_and_alerts_once(tmp_path, monkeypatch):
    import au_daily_schedule as S
    monkeypatch.setattr(S, "WORK_DIR", tmp_path)
    assert S._hyp_listing("$ cmd\nnoise\n" + json.dumps({"arms": ["EXP-1", "L-2"]})) == {"arms": ["EXP-1", "L-2"]}
    assert S._hyp_listing("EXP-1\nEXP-2") is None
    sent = []
    monkeypatch.setattr(S, "alert_now", lambda runlog, text: sent.append(text) or len(sent) > 1)
    listing = {"arms": ["EXP-1"], "registry_error": "truncated chain", "rejected": []}
    S._hyp_registry_alert(None, listing)          # 第一次送唔到
    S._hyp_registry_alert(None, listing)          # 再試，成功
    S._hyp_registry_alert(None, listing)          # 已送達，唔再推
    assert len(sent) == 2 and "truncated chain" in sent[0]


# 5. Sol r1 追加：截冊、生產登記根、到期唔翻案、壞清單、第 11 項通知

def test_closure_freezes_members_late_arm_excluded(learn, tmp_path, monkeypatch):
    _root, state, add = learn
    add("L-au-1")
    prod = tmp_path / "au"
    prod.mkdir()
    _patch_collect(monkeypatch, {"L-au-1", "L-au-late"})
    monkeypatch.setattr(F, "evaluate", lambda arm, races, **kw: _ev(0.001, "PASS"))
    # 截冊前：成員夠數 → 先截冊再判；之後登記嘅 arm 唔入呢個家族判決
    got = F.judge_registered_family(FAMILY, prod, prod, today="2027-02-01")
    assert got["state"] == "evaluated" and state["closures"] == [FAMILY]
    add("L-au-late")
    with pytest.raises(F.AlreadyJudged):
        F.judge_registered_family(FAMILY, prod, prod, today="2027-02-02")
    assert set(got["evaluations"]) == {"L-au-1"}


def test_closure_members_waiting_after_close_stays_closed(learn, tmp_path, monkeypatch):
    import learning_registry as registry
    root, state, add = learn
    add("L-au-1")
    registry.close_family(root, FAMILY)                 # 例如另一個 arm 之前已經觸發截冊
    add("L-au-2")                                       # 截冊後先出現 = 唔計
    prod = tmp_path / "au"
    prod.mkdir()
    _patch_collect(monkeypatch, set())
    got = F.judge_registered_family(FAMILY, prod, prod, today="2027-01-15")
    assert got == {"state": "waiting_family", "waiting_for": ["L-au-1"], "closed": True}


def test_judge_needs_production_learning_root(learn, tmp_path):
    _root, _state, add = learn
    add("L-au-1")
    prod = tmp_path / "au"
    prod.mkdir()
    with pytest.raises(F.NonProductionJudge, match="登記根"):
        F.judge_registered_family(FAMILY, prod, prod, learning=tmp_path / "elsewhere", today="2027-02-01")


def test_expiry_is_sealed_blind_and_cannot_flip(learn, tmp_path, monkeypatch):
    _root, _state, add = learn
    add("L-au-1", end="2027-01-10"); add("L-au-2")
    prod = tmp_path / "au"
    prod.mkdir()
    ready = set()
    _patch_collect(monkeypatch, ready)
    got = F.judge_registered_family(FAMILY, prod, prod, today="2027-01-20")
    assert got == {"state": "waiting_family", "waiting_for": ["L-au-2"]}
    arm = F.registered()[0]["L-au-1"]
    assert F.registered_expiry_path(arm).exists()                     # 到期即刻盲封
    ready |= {"L-au-1", "L-au-2"}                                     # 遲到數據令 L-au-1「夠數」
    monkeypatch.setattr(F, "evaluate", lambda arm, races, **kw: _ev(0.001, "PASS"))
    got = F.judge_registered_family(FAMILY, prod, prod, today="2027-02-01")
    assert got["evaluations"]["L-au-1"]["verdict"] == "UNDETERMINED"  # 唔准翻案
    assert got["evaluations"]["L-au-2"]["verdict"] == "PASS"


def test_evaluate_uses_same_sample_as_counts(learn, monkeypatch):
    _root, _state, add = learn
    add("L-au-1")
    arm = F.registered()[0]["L-au-1"]
    seen = {}
    monkeypatch.setattr(F, "forward_counts", lambda a, rs: seen.setdefault("n", len(rs)) and {"cutoff": None})
    races = [_race("2026-12-10", 1, "2026-12-10T02:00:00+00:00"), _race("2026-12-11", 1, "2026-12-11T01:00:00+00:00")]
    with pytest.raises(ValueError, match="未夠數"):
        F.evaluate(arm, races)
    assert seen["n"] == 1                                             # 登記前嗰場喺判決樣本都唔見


def test_tracker_bad_listing_keeps_static_running(tmp_path, monkeypatch):
    import au_forward_tracker as T
    work = tmp_path / "w"
    work.mkdir()
    for bad in ([1, 2], {"arms": [{"id": "../x"}]}, {"arms": "x"},
                {"arms": [{"id": "EXP-20261201-07", "frozen_sha256": "a" * 64}]}):
        (work / T.REGISTERED_LIST_FILE).write_text(json.dumps(bad))
        tests, problem = T.registered_tests(work)
        assert tests == () and problem
    seen = []
    monkeypatch.setattr(T, "progress", lambda t, **kw: seen.append(t.key) or
                        {"count": 0, "minimum": t.minimum, "ready": False, "done": False, "error": ""})
    T.check(work_dir=work, push=lambda text: True)
    assert len(seen) == len(T.FORWARD_TESTS)


def test_undetermined_is_not_announced_as_enough(tmp_path):
    import au_forward_tracker as T
    t = T.ForwardTest("learn_k", "lbl", "L-1", "status_file", 3, "場", "act", status_file="s.json", ready_from_status=True)
    (tmp_path / "s.json").write_text(json.dumps({"races_collected": 1, "ready": False, "outcomes_visible": True,
                                                  "evaluation": {"verdict": "UNDETERMINED"}}))
    sent = []
    T.check(work_dir=tmp_path, push=lambda text: sent.append(text) or True, tests=(t,))
    assert len(sent) == 1 and "未定" in sent[0] and "夠數：" not in sent[0]


def test_runner_reports_more_than_ten_problems(tmp_path, monkeypatch):
    import au_daily_schedule as S
    monkeypatch.setattr(S, "WORK_DIR", tmp_path)
    sent = []
    monkeypatch.setattr(S, "alert_now", lambda runlog, text: sent.append(text) or True)
    rejected = [{"arm_id": f"L-{i}", "reason": "bad"} for i in range(13)]
    S._hyp_registry_alert(None, {"arms": [], "rejected": rejected})
    assert all(f"L-{i} " in sent[0] for i in range(13))
    S._hyp_registry_alert(None, {"arms": [], "rejected": rejected})
    assert len(sent) == 1


# 6. Sol r2 追加

def test_new_registration_during_check_blocks_closure(learn, tmp_path, monkeypatch):
    import learning_registry as registry
    _root, state, add = learn
    add("L-au-1")
    prod = tmp_path / "au"
    prod.mkdir()
    _patch_collect(monkeypatch, {"L-au-1"})
    monkeypatch.setattr(F, "evaluate", lambda arm, races, **kw: _ev(0.001, "PASS"))
    monkeypatch.setattr(registry, "close_family", lambda r, fid, now=None, **kw: None)   # 鎖內次次見到本家族變咗
    got = F.judge_registered_family(FAMILY, prod, prod, today="2027-02-01")
    assert got == {"state": "waiting_family", "waiting_for": ["registrations_changed"]}
    assert not F.registered_family_lock_path(FAMILY).exists()


def test_default_trusted_roots_refuse_other_corpus(learn, tmp_path):
    _root, _state, add = learn
    add("L-au-1")
    with pytest.raises(F.NonProductionJudge):
        F.judge_registered_family(FAMILY, tmp_path / "test-corpus")          # 冇傳 production_root = 用寫死可信根
    assert F.production_au_root() == Path.home() / "WongChoiData" / "Wong Choi Horse Race Analysis" / "AU_Racing"


def test_family_judgement_holds_family_lock(learn, tmp_path, monkeypatch):
    import fcntl
    _root, _state, add = learn
    add("L-au-1")
    prod = tmp_path / "au"
    prod.mkdir()
    seen = {}

    def probe(*a, **k):
        path = F.registered_family_lock_path(FAMILY).with_suffix(".lock")
        with open(path, "a") as h:
            try:
                fcntl.flock(h, fcntl.LOCK_EX | fcntl.LOCK_NB)
                seen["free"] = True
            except BlockingIOError:
                seen["free"] = False
        return {"state": "x"}
    monkeypatch.setattr(F, "_judge_registered_family_locked", probe)
    F.judge_registered_family(FAMILY, prod, prod)
    assert seen["free"] is False


def test_tracker_isolates_malformed_status_and_keeps_static_wording(tmp_path):
    import au_forward_tracker as T
    bad = T.ForwardTest("learn_x", "壞", "L-x", "status_file", 3, "場", "a", status_file="bad.json", ready_from_status=True)
    static = T.ForwardTest("st", "靜態", "EXP-1", "status_file", 3, "場", "a", status_file="ok.json")
    (tmp_path / "bad.json").write_text("[1, 2]")
    (tmp_path / "ok.json").write_text(json.dumps({"races_collected": 5, "outcomes_visible": True,
                                                   "evaluation": {"verdict": "PASS"}}))
    sent = []
    report = T.check(work_dir=tmp_path, push=lambda text: sent.append(text) or True, tests=(bad, static))
    assert report["learn_x"]["error"] and not report["learn_x"]["ready"]
    assert len(sent) == 1 and sent[0].startswith("🧪 Forward 測試夠數：靜態")


def test_notify_hard_splits_long_block():
    import au_notify
    text = "\n".join(f"自學 arm L-{i} 被隔離：" + "x" * 300 for i in range(15))       # 冇空行，~4.6k 字
    parts = au_notify.split_blocks(text)
    assert len(parts) >= 2 and all(len(p) <= au_notify.LIMIT + 20 for p in parts)
    assert all(f"L-{i} " in "".join(parts) for i in range(15))
    one = au_notify.split_blocks("y" * 9000)
    assert all(len(p) <= au_notify.LIMIT + 20 for p in one) and "".join(x.split("\n\n（")[0] for x in one) == "y" * 9000


# 7. Sol r3 追加

def test_lock_dir_is_trusted_root_not_data_root(monkeypatch, tmp_path):
    monkeypatch.setenv("WONGCHOI_DATA_ROOT", str(tmp_path / "other"))
    monkeypatch.setattr(F, "production_learning_root", lambda: tmp_path / "trusted")
    assert _REAL_LOCK_PATH(FAMILY) == tmp_path / "trusted" / "forward_verdicts" / f"learning-{FAMILY}.json"


def test_output_cannot_target_registered_lock_dir(learn, tmp_path):
    _root, _state, add = learn
    add("L-au-1")
    arm = F.registered()[0]["L-au-1"]
    lock_dir = F.registered_family_lock_path(FAMILY).parent
    lock_dir.mkdir(parents=True, exist_ok=True)
    with pytest.raises(ValueError, match="判決鎖目錄"):
        F.run_arm(arm, "status", lock_dir / "x.json", tmp_path)


def test_scan_failure_never_seals_expiry(learn, tmp_path, monkeypatch):
    _root, _state, add = learn
    add("L-au-1", end="2027-01-10")
    prod = tmp_path / "au"
    prod.mkdir()
    _patch_collect(monkeypatch, set())

    def boom(root, since):
        raise PermissionError("Archive")
    monkeypatch.setattr(F, "strict_meeting_list", boom)
    got = F.judge_registered_family(FAMILY, prod, prod, today="2027-02-01")
    assert got["state"] == "blocked_offline" and "corpus_scan_failed" in got["blocked"][0]
    assert not F.registered_expiry_path(F.registered()[0]["L-au-1"]).exists()


def test_strict_meeting_list_raises_on_archive_or_listing_error(tmp_path, monkeypatch):
    import corpus_paths as CP
    monkeypatch.setattr(F, "strict_catalog_meetings", lambda: [])
    monkeypatch.setattr(CP, "_exclusions_for_root", lambda root: {"2026-12-02 Skip": {}})
    for name in ("2026-12-01 A", "2026-12-02 Skip", "2026-11-01 Old"):
        (tmp_path / name).mkdir()
    (tmp_path / "Archive" / "2026-12-03 B").mkdir(parents=True)
    got = [m.name for m in F.strict_meeting_list(tmp_path, "2026-12-01")]
    assert got == ["2026-12-03 B", "2026-12-01 A"]
    real_stat = F.os.stat

    def bad_stat(path, *a, **k):
        if str(path).endswith("Archive"):
            raise PermissionError("denied")
        return real_stat(path, *a, **k)
    monkeypatch.setattr(F.os, "stat", bad_stat)
    with pytest.raises(PermissionError):
        F.strict_meeting_list(tmp_path, "2026-12-01")          # Archive 探查唔准吞錯


def test_status_after_sealed_expiry_never_reports_ready(learn, monkeypatch):
    _root, _state, add = learn
    add("L-au-1", end="2027-01-10")
    arm = F.registered()[0]["L-au-1"]
    F.seal_expiry(arm, {"races": 1, "days": 1})
    monkeypatch.setattr(F, "forward_counts", lambda a, rs: {"races": 9, "days": 9, "cutoff": "2027-01-05",
                                                             "races_at_cutoff": 9, "days_at_cutoff": 9})
    monkeypatch.setattr(F, "sydney_today", lambda: "2027-01-05")
    st = F.status(arm, [], {}, {"days36_89": -1.5})
    assert st["ready"] is False and st["expired"] is True and st["state"] == "expired"


def test_tracker_rejects_malformed_learned_evaluation_but_keeps_static(tmp_path):
    import au_forward_tracker as T
    learned = T.ForwardTest("learn_x", "自學", "L-x", "status_file", 3, "場", "a", status_file="l.json", ready_from_status=True)
    static = T.ForwardTest("st", "靜態", "EXP-1", "status_file", 3, "場", "a", status_file="s.json")
    (tmp_path / "l.json").write_text(json.dumps({"races_collected": 1, "ready": False, "evaluation": "bogus"}))
    (tmp_path / "s.json").write_text(json.dumps({"races_collected": 1, "evaluation": {"delta": 0.1}}))  # 舊格式冇 verdict
    sent = []
    report = T.check(work_dir=tmp_path, push=lambda text: sent.append(text) or True, tests=(learned, static))
    assert report["learn_x"]["error"] and not report["learn_x"]["done"]
    assert report["st"]["done"] and len(sent) == 1 and "靜態" in sent[0]


# 8. Sol r4 追加

def test_static_output_cannot_target_trusted_lock_dir(monkeypatch, tmp_path):
    monkeypatch.setattr(F, "production_learning_root", lambda: tmp_path / "trusted")
    monkeypatch.setattr(F, "verdict_path", lambda arm: tmp_path / "elsewhere" / f"{arm.id}.json")   # 換咗根
    (tmp_path / "trusted" / "forward_verdicts").mkdir(parents=True)
    with pytest.raises(ValueError, match="判決鎖目錄"):
        F.run_arm(F.ARMS["EXP-20261126-01"], "status", tmp_path / "trusted" / "forward_verdicts" / "x.json", tmp_path)


def test_rereading_undetermined_stays_not_ready(learn, tmp_path):
    _root, _state, add = learn
    add("L-au-1")
    arm = F.registered()[0]["L-au-1"]
    lock = F.registered_family_lock_path(FAMILY)
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text(json.dumps({"arms": {"L-au-1": {"frozen_sha256": arm.sha256,
                                                     "evaluation": {"verdict": "UNDETERMINED"}}}}))
    st = F.run_arm(arm, "status", tmp_path / "w" / "o.json", tmp_path)
    assert st["ready"] is False and st["expired"] is True and st["outcomes_visible"] is True


def test_tracker_null_verdict_does_not_burn_notification(tmp_path):
    import au_forward_tracker as T
    t = T.ForwardTest("learn_x", "自學", "L-x", "status_file", 3, "場", "a", status_file="l.json", ready_from_status=True)
    (tmp_path / "l.json").write_text(json.dumps({"races_collected": 1, "ready": False, "outcomes_visible": True,
                                                  "evaluation": None}))
    sent = []
    report = T.check(work_dir=tmp_path, push=lambda text: sent.append(text) or True, tests=(t,))
    assert report["learn_x"]["error"] and not report["learn_x"]["done"] and sent == []


# 9. Sol r5 追加

def test_output_guard_uses_real_write_location(monkeypatch, tmp_path):
    monkeypatch.setattr(F, "production_learning_root", lambda: tmp_path / "trusted")
    locked = tmp_path / "trusted" / "forward_verdicts"
    locked.mkdir(parents=True)
    link = tmp_path / "w"
    link.symlink_to(locked)                                   # 經 symlink 目錄寫入正式鎖目錄
    with pytest.raises(ValueError, match="判決鎖目錄"):
        F.run_arm(F.ARMS["EXP-20261126-01"], "status", link / "x.json", tmp_path)


def test_catalog_uses_trusted_root_and_strict_listing(monkeypatch, tmp_path):
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path / "env-root"))
    monkeypatch.setattr(F, "production_learning_root", lambda: tmp_path / "trusted")
    assert F.strict_catalog_meetings() == []                  # 冇 records = 冇 catalog
    records = tmp_path / "trusted" / "storage" / "catalog" / "records"
    records.mkdir(parents=True)
    (records / "a.json").write_text(json.dumps({"schema_version": "wong-choi-artifact/v1", "domain": "au"}))
    (records / "b.json").write_text(json.dumps({"schema_version": "other"}))
    seen = {}
    import shared_wong_choi.corpus_catalog as C
    monkeypatch.setattr(C, "resolve_catalog_artifacts", lambda **kw: seen.update(kw) or {"artifacts": []})
    monkeypatch.setattr(C, "_load_records", lambda root: pytest.fail("唔准再 glob"))
    assert F.strict_catalog_meetings() == []
    assert seen["catalog_root"] == tmp_path / "trusted" / "storage" / "catalog"
    assert [p.name for p, _ in seen["loaded_records"]] == ["a.json"]       # 用嚴格列舉嗰批
    (records / "c.json").write_text("{bad")
    with pytest.raises(ValueError):
        F.strict_catalog_meetings()                                         # 壞記錄唔准吞


def test_catalog_resolver_accepts_preloaded_records(tmp_path):
    import shared_wong_choi.corpus_catalog as C
    rep = C.resolve_catalog_artifacts(catalog_root=tmp_path, domain="au", loaded_records=[])
    assert rep["known_artifacts"] == 0 and rep["status"] == "hot_only_unregistered"


@pytest.mark.parametrize("verdict", ["", "PENDING", None, 1])
def test_tracker_accepts_only_final_verdicts(tmp_path, verdict):
    import au_forward_tracker as T
    t = T.ForwardTest("learn_x", "自學", "L-x", "status_file", 3, "場", "a", status_file="l.json", ready_from_status=True)
    (tmp_path / "l.json").write_text(json.dumps({"races_collected": 1, "ready": False, "outcomes_visible": True,
                                                  "evaluation": {"verdict": verdict}}))
    sent = []
    report = T.check(work_dir=tmp_path, push=lambda text: sent.append(text) or True, tests=(t,))
    assert report["learn_x"]["error"] and sent == []


# 10. Sol r6 追加：判決路徑讀唔到 ≠ 缺數

def _snapshot(meeting, created="2026-12-11T09:00:00+11:00", name="s1"):
    import hashlib as h
    snap = meeting / "_prediction_snapshots" / name
    snap.mkdir(parents=True)
    files = {"Race_1_Auto_Scoring.csv": "x\n", "Race_1_Logic.json": "{}"}
    for n, c in files.items():
        (snap / n).write_text(c)
    (snap / "manifest.json").write_text(json.dumps({"created_at": created, "files": [
        {"name": n, "sha256": h.sha256(c.encode()).hexdigest()} for n, c in files.items()]}))
    return snap


def test_strict_core_matches_core_and_verifies_snapshot(tmp_path):
    core = F.H1._core()
    meeting = tmp_path / "2026-12-11 Randwick"
    meeting.mkdir()
    (meeting / "Race_Results_1.json").write_text("{}")
    snap = _snapshot(meeting)
    strict = F.StrictJudgeCore(core)
    assert strict.find_existing_results_file("au", meeting) == core.find_existing_results_file("au", meeting)
    assert strict.select_prerace_snapshot(meeting, "au", calibration=True) == core.select_prerace_snapshot(meeting, "au")
    (snap / "Race_1_Logic.json").write_text("{ }")                         # 改一個 byte
    with pytest.raises(ValueError, match="hash mismatch"):
        F.StrictJudgeCore(core).select_prerace_snapshot(meeting, "au", calibration=True)     # 新判決：揀嗰陣已拋
    with pytest.raises(ValueError, match="驗證後被改"):
        strict.read_verified(snap, "Race_1_Logic.json")                    # 同一判決（有緩存）：讀嗰陣拋
    empty = tmp_path / "2026-12-12 Flemington"
    empty.mkdir()
    assert strict.select_prerace_snapshot(empty, "au")[0] is None          # 真係冇快照 = 冇（唔係錯）


def test_strict_core_raises_on_unreadable_listing(tmp_path, monkeypatch):
    meeting = tmp_path / "2026-12-11 Randwick"
    meeting.mkdir()
    _snapshot(meeting)
    strict = F.StrictJudgeCore(F.H1._core())
    real = F.os.scandir

    def bad(path):
        if str(path).endswith("_prediction_snapshots") or str(path).endswith("Randwick"):
            raise PermissionError("denied")
        return real(path)
    monkeypatch.setattr(F.os, "scandir", bad)
    with pytest.raises(PermissionError):
        strict.find_existing_results_file("au", meeting)
    with pytest.raises(PermissionError):
        strict.select_prerace_snapshot(meeting, "au")


def test_io_error_in_collection_blocks_instead_of_sealing(learn, tmp_path, monkeypatch):
    _root, _state, add = learn
    add("L-au-1", end="2027-01-10")
    prod = tmp_path / "au"
    prod.mkdir()
    monkeypatch.setattr(F, "strict_meeting_list", lambda r, s: [])

    def boom(arm, m, w, core=None):
        assert isinstance(core, F.StrictJudgeCore)
        raise PermissionError("results")
    monkeypatch.setattr(F, "collect", boom)
    got = F.judge_registered_family(FAMILY, prod, prod, today="2027-02-01")
    assert got["state"] == "blocked_offline" and got["blocked"][0].startswith("io_error:L-au-1")
    assert not F.registered_expiry_path(F.registered()[0]["L-au-1"]).exists()


# 11. Sol r7 追加：揀快照唔准回退、讀 CSV 用已驗清單

def test_strict_select_never_falls_back_on_bad_newer_snapshot(tmp_path):
    meeting = tmp_path / "2026-12-11 Randwick"
    meeting.mkdir()
    _snapshot(meeting, created="2026-12-11T08:00:00+11:00")             # 舊快照（好）
    newer = meeting / "_prediction_snapshots" / "s2"
    newer.mkdir()
    (newer / "manifest.json").write_text("{bad")                       # 新快照 manifest 壞
    strict = F.StrictJudgeCore(F.H1._core())
    with pytest.raises(ValueError):
        strict.select_prerace_snapshot(meeting, "au")
    (newer / "manifest.json").unlink()                                  # 冇 manifest 一樣唔准跳過
    with pytest.raises(FileNotFoundError):
        strict.select_prerace_snapshot(meeting, "au")


def test_strict_select_missing_listed_csv_blocks(tmp_path):
    meeting = tmp_path / "2026-12-11 Randwick"
    meeting.mkdir()
    snap = _snapshot(meeting)
    (snap / "Race_1_Auto_Scoring.csv").unlink()                         # manifest 有列、檔唔見
    with pytest.raises((ValueError, OSError)):
        F.StrictJudgeCore(F.H1._core()).select_prerace_snapshot(meeting, "au")


def test_strict_prediction_rows_use_verified_manifest_list(tmp_path, monkeypatch):
    import hashlib as h
    snap = tmp_path / "s"
    snap.mkdir()
    csv = "race_number,horse_number,ability_score\n1,1,60\n1,2,55\n"
    (snap / "Race_1_Auto_Scoring.csv").write_text(csv)
    (snap / "manifest.json").write_text(json.dumps({"created_at": "2026-12-11T08:00:00+11:00", "files": [
        {"name": "Race_1_Auto_Scoring.csv", "sha256": h.sha256(csv.encode()).hexdigest()}]}))
    core = F.H1._core()
    strict = F.StrictJudgeCore(core)
    with pytest.raises(ValueError, match="未經"):
        strict.load_prediction_rows(snap, "au")                                  # 未驗唔准讀
    strict._verified[str(snap)] = strict._verify(snap)[1]
    assert strict.load_prediction_rows(snap, "au") == core.load_prediction_rows(snap, "au")
    monkeypatch.setattr(type(snap), "glob", lambda self, pat: iter([]))          # glob 失靈都唔影響
    assert len(strict.load_prediction_rows(snap, "au")[1]) == 2
    (snap / "Race_1_Auto_Scoring.csv").write_text(csv + "1,3,50\n")             # 驗完先換檔
    with pytest.raises(ValueError, match="驗證後被改"):
        strict.load_prediction_rows(snap, "au")


# 12. Sol r8 追加

@pytest.mark.parametrize("files", [[], "x", [{"name": "a"}], None])
def test_newer_snapshot_with_bad_files_list_blocks(tmp_path, files):
    meeting = tmp_path / "2026-12-11 Randwick"
    meeting.mkdir()
    _snapshot(meeting, created="2026-12-11T08:00:00+11:00")
    newer = meeting / "_prediction_snapshots" / "s2"
    newer.mkdir()
    (newer / "Race_1_Auto_Scoring.csv").write_text("x\n")
    (newer / "manifest.json").write_text(json.dumps({"created_at": "2026-12-11T09:30:00+11:00", "files": files}))
    with pytest.raises(ValueError):
        F.StrictJudgeCore(F.H1._core()).select_prerace_snapshot(meeting, "au")


def test_unlisted_csv_in_snapshot_blocks(tmp_path):
    meeting = tmp_path / "2026-12-11 Randwick"
    meeting.mkdir()
    snap = _snapshot(meeting)
    (snap / "Race_2_Auto_Scoring.csv").write_text("x\n")                      # 實際有、清單冇
    with pytest.raises(ValueError, match="唔一致"):
        F.StrictJudgeCore(F.H1._core()).select_prerace_snapshot(meeting, "au")


def test_logic_read_through_verified_bytes(tmp_path):
    meeting = tmp_path / "2026-12-11 Randwick"
    meeting.mkdir()
    snap = _snapshot(meeting)
    strict = F.StrictJudgeCore(F.H1._core())
    assert strict.select_prerace_snapshot(meeting, "au", calibration=True)[0] == snap
    assert F.load_logic_fields(snap, 1, ("days_since_last",), meeting, reader=strict.read_verified) == {}
    (snap / "Race_1_Logic.json").write_text('{"horses": {}}')                  # 驗完先換
    with pytest.raises(ValueError, match="驗證後被改"):
        F.load_logic_fields(snap, 1, ("days_since_last",), meeting, reader=strict.read_verified)
    with pytest.raises(ValueError, match="驗證後被改"):
        F.load_logic_fields(snap, 1, ("trip_cut",), meeting, reader=strict.read_verified)


# 13. Sol r9 追加：每場快照判決期間固定；全家族冇離線先封到期

def test_pinned_snapshot_never_falls_back_when_newest_vanishes(tmp_path):
    import shutil
    meeting = tmp_path / "2026-12-11 Randwick"
    meeting.mkdir()
    _snapshot(meeting, created="2026-12-11T08:00:00+11:00", name="s1")
    newest = _snapshot(meeting, created="2026-12-11T09:00:00+11:00", name="s2")
    strict = F.StrictJudgeCore(F.H1._core())
    first = strict.select_prerace_snapshot(meeting, "au", calibration=True)
    assert first[0] == newest
    assert strict.select_prerace_snapshot(meeting, "au", calibration=True) == first          # 重用同一個選擇
    shutil.rmtree(newest)
    assert F.StrictJudgeCore(F.H1._core()).select_prerace_snapshot(meeting, "au", calibration=True)[0].name == "s1"  # 新核心會回退
    with pytest.raises(OSError):
        strict.select_prerace_snapshot(meeting, "au", calibration=True)                      # 同一判決：擋住，唔回退


def test_pinned_snapshot_changed_during_judgement_blocks(tmp_path):
    import hashlib as h
    meeting = tmp_path / "2026-12-11 Randwick"
    meeting.mkdir()
    snap = _snapshot(meeting)
    strict = F.StrictJudgeCore(F.H1._core())
    strict.select_prerace_snapshot(meeting, "au", calibration=True)
    (snap / "Race_1_Logic.json").write_text("[]")
    m = json.loads((snap / "manifest.json").read_text())
    for item in m["files"]:
        if item["name"] == "Race_1_Logic.json":
            item["sha256"] = h.sha256(b"[]").hexdigest()
    (snap / "manifest.json").write_text(json.dumps(m))                     # 連 manifest 一齊換
    with pytest.raises(ValueError, match="判決期間被改"):
        strict.select_prerace_snapshot(meeting, "au", calibration=True)


def test_judgement_shares_one_strict_core_across_closure(learn, tmp_path, monkeypatch):
    _root, _state, add = learn
    add("L-au-1", end="2027-01-10")
    prod = tmp_path / "au"
    prod.mkdir()
    cores = []
    real = F._family_window

    def spy(members, root, today, strict_core=None, **kw):
        cores.append(strict_core)
        return real(members, root, today, strict_core, **kw)
    monkeypatch.setattr(F, "_family_window", spy)
    monkeypatch.setattr(F, "strict_meeting_list", lambda r, s: [])
    monkeypatch.setattr(F, "collect", lambda arm, m, w, core=None: ([], {"offline": []}))
    F.judge_registered_family(FAMILY, prod, prod, today="2027-02-01")
    assert len(cores) == 2 and cores[0] is cores[1] and isinstance(cores[0], F.StrictJudgeCore)


def test_expiry_not_sealed_if_another_member_offline(learn, tmp_path, monkeypatch):
    _root, _state, add = learn
    add("L-au-1", end="2027-01-10")
    add("L-au-2", end="2027-01-10")
    prod = tmp_path / "au"
    prod.mkdir()
    monkeypatch.setattr(F, "strict_meeting_list", lambda r, s: [])

    def collect(arm, m, w, core=None):
        if arm.id == "L-au-2":
            raise PermissionError("results")
        return [], {"offline": []}                                         # L-au-1：到期缺數
    monkeypatch.setattr(F, "collect", collect)
    got = F.judge_registered_family(FAMILY, prod, prod, today="2027-02-01")
    assert got["state"] == "blocked_offline"
    arms = F.registered()[0]
    assert not F.registered_expiry_path(arms["L-au-1"]).exists()           # 唔准先封
    assert not F.registered_expiry_path(arms["L-au-2"]).exists()


# 14. Sol r10 追加：截冊前唔封；場次路徑同賽果檔成次判決固定

def test_expiry_not_sealed_before_closure_when_later_window_offline(learn, tmp_path, monkeypatch):
    _root, _state, add = learn
    add("L-au-1", end="2027-01-10")
    add("L-au-2", end="2027-01-10")
    prod = tmp_path / "au"
    prod.mkdir()
    monkeypatch.setattr(F, "strict_meeting_list", lambda r, s: [])
    calls = {"L-au-2": 0}

    def collect(arm, m, w, core=None):
        if arm.id == "L-au-2":
            calls["L-au-2"] += 1
            if calls["L-au-2"] > 1:                  # 截冊後嗰輪先讀唔到
                raise PermissionError("results")
        return [], {"offline": []}
    monkeypatch.setattr(F, "collect", collect)
    got = F.judge_registered_family(FAMILY, prod, prod, today="2027-02-01")
    assert got["state"] == "blocked_offline" and calls["L-au-2"] == 2
    arms = F.registered()[0]
    assert not F.registered_expiry_path(arms["L-au-1"]).exists()
    assert not F.registered_expiry_path(arms["L-au-2"]).exists()


def test_meeting_moving_to_archive_during_judgement_blocks(tmp_path):
    import shutil
    meeting = tmp_path / "2026-12-11 Randwick"
    meeting.mkdir()
    (meeting / "Race_Results_1.json").write_text("{}")
    _snapshot(meeting)
    strict = F.StrictJudgeCore(F.H1._core())
    strict.find_existing_results_file("au", meeting)
    strict.select_prerace_snapshot(meeting, "au")
    moved = tmp_path / "Archive" / meeting.name
    moved.parent.mkdir()
    shutil.move(str(meeting), str(moved))
    with pytest.raises(ValueError, match="轉咗路徑"):
        strict.find_existing_results_file("au", moved)
    with pytest.raises(ValueError, match="轉咗路徑"):
        strict.select_prerace_snapshot(moved, "au")


def test_results_file_change_or_loss_during_judgement_blocks(tmp_path):
    meeting = tmp_path / "2026-12-11 Randwick"
    meeting.mkdir()
    res = meeting / "Race_Results_1.json"
    res.write_text("{}")
    strict = F.StrictJudgeCore(F.H1._core())
    assert strict.find_existing_results_file("au", meeting) == res
    res.write_text('{"1": {}}')
    with pytest.raises(ValueError, match="賽果檔判決期間變咗"):
        strict.find_existing_results_file("au", meeting)
    with pytest.raises(ValueError, match="賽果檔判決期間變咗"):
        strict.load_structured_results("au", res)
    res.unlink()
    with pytest.raises(ValueError, match="賽果檔判決期間變咗"):
        strict.find_existing_results_file("au", meeting)      # 消失都擋，唔當「冇賽果」跳過


def test_meeting_list_enumerated_once_per_judgement(learn, tmp_path, monkeypatch):
    _root, _state, add = learn
    add("L-au-1", end="2027-01-10")
    prod = tmp_path / "au"
    prod.mkdir()
    n = []
    monkeypatch.setattr(F, "strict_meeting_list", lambda r, s: n.append(1) or [])
    monkeypatch.setattr(F, "collect", lambda arm, m, w, core=None: ([], {"offline": []}))
    F.judge_registered_family(FAMILY, prod, prod, today="2027-02-01")
    assert len(n) == 1


# 15. Sol r11 追加：賽果同一份 bytes 核完即解析；截冊只睇本家族

def test_results_parsed_from_the_verified_bytes(tmp_path, monkeypatch):
    meeting = tmp_path / "2026-12-11 Randwick"
    meeting.mkdir()
    res = meeting / "Race_Results_1.json"
    good = json.dumps({"results": {"1": [{"finish_position": 1, "competitor_number": 3}]}})
    res.write_text(good)
    strict = F.StrictJudgeCore(F.H1._core())
    strict.find_existing_results_file("au", meeting)
    real_read = type(res).read_bytes
    reads = []

    def swap_after_read(self):                       # A→(讀)→換 B：解析必須係已核嘅 A
        out = real_read(self)
        reads.append(1)
        res.write_text(json.dumps({"results": {"1": [{"finish_position": 1, "competitor_number": 9}]}}))
        return out
    monkeypatch.setattr(type(res), "read_bytes", swap_after_read)
    got = strict.load_structured_results("au", res)
    assert len(reads) == 1 and got[1]["results"][0]["horse_no"] == 3


def test_same_family_registration_rechecks_with_pinned_evidence(learn, tmp_path, monkeypatch):
    _root, state, add = learn
    add("L-au-1", end="2027-01-10")
    prod = tmp_path / "au"
    prod.mkdir()
    cores = []
    monkeypatch.setattr(F, "strict_meeting_list", lambda r, s: [])

    def collect(arm, m, w, core=None):
        cores.append(core)
        return [], {"offline": []}
    monkeypatch.setattr(F, "collect", collect)
    state["insert_before_close"] = lambda: add("L-au-2", end="2027-01-10")
    got = F.judge_registered_family(FAMILY, prod, prod, today="2027-02-01")
    assert got["state"] != "waiting_family"                                     # 重驗後截冊、判埋
    assert len({id(c) for c in cores}) == 1                                     # 全程同一份固定證據
    arms = F.registered()[0]
    assert all(F.registered_expiry_path(arms[a]).exists() for a in ("L-au-1", "L-au-2"))


# 16. Sol r12 追加：家族有被隔離 arm 照截冊

def test_family_with_quarantined_member_still_closes_and_judges(learn, tmp_path, monkeypatch):
    _root, state, add = learn
    add("L-au-1")
    state["chain_extra"].append("L-au-bad")                                  # 登記咗、而家被隔離
    state["rejected"].append({"arm_id": "L-au-bad", "reason": "manifest hash mismatch"})
    prod = tmp_path / "au"
    prod.mkdir()
    _patch_collect(monkeypatch, {"L-au-1"})
    monkeypatch.setattr(F, "evaluate", lambda arm, races, **kw: _ev(0.001, "PASS"))
    got = F.judge_registered_family(FAMILY, prod, prod, today="2027-02-01")
    assert got["state"] == "evaluated" and list(got["evaluations"]) == ["L-au-1"]
    fam = got["evaluations"]["L-au-1"]["family"]
    assert fam["m"] == 3 and fam["unregistered_members"] == 2                # 隔離 arm 唔評、Holm 照當 p=1


# 17. Sol r13 追加：兩次讀取之間加入嘅未夠數 arm 唔准入截冊

def test_arm_added_between_reads_cannot_be_closed_unchecked(learn, tmp_path, monkeypatch):
    import learning_registry as registry
    _root, state, add = learn
    add("L-au-1")
    prod = tmp_path / "au"
    prod.mkdir()
    _patch_collect(monkeypatch, {"L-au-1"})                                 # L-au-new 未夠數
    real_registered = F.registered
    fired = []

    def registered_then_add(*a, **k):
        out = real_registered(*a, **k)
        if not fired:                                                        # registered() 讀完先加入
            fired.append(1)
            add("L-au-new")
        return out
    monkeypatch.setattr(F, "registered", registered_then_add)
    got = F.judge_registered_family(FAMILY, prod, prod, today="2027-02-01")
    assert got["state"] == "waiting_family" and "L-au-new" in got["waiting_for"]
    assert registry.read_family_closure(_root, FAMILY) is None               # 冇截冊


def test_arm_added_after_chain_read_forces_recheck(learn, tmp_path, monkeypatch):
    import learning_registry as registry
    _root, state, add = learn
    add("L-au-1")
    prod = tmp_path / "au"
    prod.mkdir()
    _patch_collect(monkeypatch, {"L-au-1"})
    real_members = registry.family_members
    fired = []

    def members_then_add(r, fid):
        out = real_members(r, fid)
        if not fired:                                                        # 鏈讀完、registered() 之前加入
            fired.append(1)
            add("L-au-new")
        return out
    monkeypatch.setattr(registry, "family_members", members_then_add)
    got = F.judge_registered_family(FAMILY, prod, prod, today="2027-02-01")
    assert got["state"] == "waiting_family" and "L-au-new" in got["waiting_for"]
    assert registry.read_family_closure(_root, FAMILY) is None


# 18. Sol r14 追加：唔截冊嗰次盲封前都要鎖內核對本家族

def test_waiting_branch_rechecks_new_member_before_sealing(learn, tmp_path, monkeypatch):
    _root, state, add = learn
    add("L-au-1", end="2027-01-10")                                         # 到期缺數
    add("L-au-2")                                                           # 仲等緊
    prod = tmp_path / "au"
    prod.mkdir()
    monkeypatch.setattr(F, "strict_meeting_list", lambda r, s: [])

    def collect(arm, m, w, core=None):
        if arm.id == "L-au-3":
            raise PermissionError("results")                                # 新 arm 讀唔到
        return [], {"offline": []}
    monkeypatch.setattr(F, "collect", collect)
    real_registered = F.registered
    fired = []

    def registered_then_add(*a, **k):
        out = real_registered(*a, **k)
        if not fired:
            fired.append(1)
            add("L-au-3")
        return out
    monkeypatch.setattr(F, "registered", registered_then_add)
    got = F.judge_registered_family(FAMILY, prod, prod, today="2027-01-20")
    assert got["state"] == "blocked_offline" and got["blocked"][0].startswith("io_error:L-au-3")
    assert not F.registered_expiry_path(real_registered()[0]["L-au-1"]).exists()   # 舊 arm 冇被盲封


def test_registered_excludes_missing_seal_and_pre_registration_start(learn):
    _, _, add = learn
    add("L-au-1")
    arm = F.registered()[0]["L-au-1"]
    missing = _race("2026-12-10", 1, "2026-12-10T04:00:00+00:00")
    _seal(missing, None)
    early = _race("2026-12-10", 2, "2026-12-10T04:00:00+00:00")
    _seal(early, json.dumps({"decision_at": early["published_at"], "missing": [], "races": {"1": "2026-12-10T02:00:00+00:00", "2": "2026-12-10T02:00:00+00:00"}}).encode())
    counts = F.forward_counts(arm, [missing, early])
    assert counts["races"] == 0
    assert counts["excluded"] == {"no_seal": 1, "order": 1}
    assert F.status(arm, [missing, early], {}, {})["excluded"] == counts["excluded"]


def test_sealed_start_file_changed_after_verification_fails(tmp_path):
    snap = tmp_path / "snapshot"
    snap.mkdir()
    path = snap / "Race_Start_Times.sealed.json"
    path.write_bytes(b"original")
    strict = F.StrictJudgeCore(F.H1._core())
    strict._verified[str(snap)] = {path.name: hashlib.sha256(b"original").hexdigest()}
    path.write_bytes(b"changed")
    with pytest.raises(ValueError, match="驗證後被改"):
        strict.read_verified(snap, path.name)


def test_changed_seal_blocks_family_without_expiry(learn, tmp_path, monkeypatch):
    _, _, add = learn
    add("L-au-1")
    arm = F.registered()[0]["L-au-1"]
    snap = tmp_path / "snapshot"
    snap.mkdir()
    path = snap / "Race_Start_Times.sealed.json"
    path.write_bytes(b"changed")
    strict = F.StrictJudgeCore(F.H1._core())
    strict._verified[str(snap)] = {path.name: hashlib.sha256(b"original").hexdigest()}
    monkeypatch.setattr(strict, "meetings", lambda *a: [])
    def collect(*args, **kwargs):
        strict.read_verified(snap, path.name)
        raise AssertionError("unreachable")
    monkeypatch.setattr(F, "collect", collect)
    monkeypatch.setattr(F, "registered_expiry_path", lambda a: tmp_path / "expiry")
    monkeypatch.setattr(F, "seal_expiry", lambda *a: pytest.fail("must not seal"))
    per, waiting, offline = F._family_window([arm], tmp_path, "2028-01-01", strict)
    assert not per and offline and not (tmp_path / "expiry").exists()


def test_unlisted_seal_is_missing_for_strict_reader(tmp_path):
    snap = tmp_path / "snapshot"
    snap.mkdir()
    (snap / "Race_1_Logic.json").write_bytes(b"{}")
    (snap / "Race_Start_Times.sealed.json").write_bytes(b"unlisted")
    (snap / "manifest.json").write_text(json.dumps({"created_at": "2026-12-10T04:00:00+00:00", "files": [
        {"name": "Race_1_Logic.json", "sha256": hashlib.sha256(b"{}").hexdigest()}]}))
    strict = F.StrictJudgeCore(F.H1._core())
    _, listed = strict._verify(snap)
    strict._verified[str(snap)] = listed
    assert strict.read_verified(snap, "Race_Start_Times.sealed.json") is None


def test_registered_requires_witness_and_quarantines_both_time_conflicts(learn, monkeypatch):
    import learning_snapshot_observer as observer
    _, _, add = learn
    add("L-au-1")
    arm = F.registered()[0]["L-au-1"]
    row = _race("2026-12-11", 2, "2026-12-11T01:00:00+00:00")
    monkeypatch.setattr(observer, "first_observation", lambda *a, **k: None)
    assert F._registration_sample(arm, [row])[1] == {"no_witness": 1}
    other = dict(row)
    doc = json.loads(row["sealed_sources"]["Race_Start_Times.sealed.json"])
    doc["races"]["1"] = "2026-12-11T09:00:00+00:00"
    _seal(other, json.dumps(doc).encode())
    assert F._registration_sample(arm, [row, other])[1] == {"conflict": 2}


def test_forward_uses_batch_extractor_and_reports_exclusions(learn, monkeypatch):
    _, _, add = learn
    add("L-au-1")
    arm = F.registered()[0]["L-au-1"]
    row = _race("2026-12-11", 1, "2026-12-11T01:00:00+00:00")
    calls = []
    def extract(domain, atom, snapshots, *, registered_at):
        calls.append((domain, atom, snapshots, registered_at))
        return {"samples": [], "excluded": {"conflict": 1}}
    monkeypatch.setattr(F.learning_sealed_extract, "extract_racing_samples", extract)
    status = F.status(arm, [row], {}, {})
    assert status["excluded"] == {"conflict": 1}
    import au_forward_tracker as tracker
    test = tracker.ForwardTest("learn_x", "自學", "L-x", "status_file", 3, "場", "a", status_file="status.json", ready_from_status=True)
    path = Path(learn[0]) / "status.json"
    path.write_text(json.dumps(status))
    assert tracker.progress(test, work_dir=path.parent)["excluded"] == {"conflict": 1}
    assert calls and calls[0][0:2] == ("au", None)
    assert calls[0][2][0]["manifest_bytes"] == row["manifest_bytes"]


def test_rescheduled_old_snapshot_is_compared_past_live_cutoff(learn, tmp_path, monkeypatch):
    from datetime import datetime
    _, _, add = learn
    add("L-au-1")
    arm = F.registered()[0]["L-au-1"]
    meeting = tmp_path / "2026-12-11 Randwick Race 1-3"
    meeting.mkdir()
    def snapshot(name, published, first):
        row = _race("2026-12-11", 1, published)
        _seal(row, json.dumps({"decision_at": published, "missing": [], "races": {"1": first}}).encode())
        folder = meeting / "_prediction_snapshots" / name
        folder.mkdir(parents=True)
        sources = dict(row["sealed_sources"])
        sources["Race_1_Auto_Scoring.csv"] = b"x\n"
        manifest = json.loads(row["manifest_bytes"])
        manifest["files"] = [{"name": n, "sha256": hashlib.sha256(v).hexdigest()} for n, v in sources.items()]
        for n, v in sources.items():
            (folder / n).write_bytes(v)
        (folder / "manifest.json").write_text(json.dumps(manifest))
        return folder
    chosen = snapshot("new", "2026-12-11T04:00:00+00:00", "2026-12-11T08:00:00+00:00")
    old = snapshot("old", "2026-12-11T06:00:00+00:00", "2026-12-11T09:00:00+00:00")
    (old / "Race_1_Auto_Scoring.csv").unlink()
    manifest = json.loads((old / "manifest.json").read_text())
    manifest["files"] = [x for x in manifest["files"] if x["name"] != "Race_1_Auto_Scoring.csv"]
    (old / "manifest.json").write_text(json.dumps(manifest))
    core = F.H1._core()
    monkeypatch.setattr(core, "au_prerace_cutoff", lambda _: datetime.fromisoformat("2026-12-11T05:00:00+00:00"))
    strict = F.StrictJudgeCore(core)
    assert strict.select_prerace_snapshot(meeting)[0] == chosen
    candidates = strict.snapshot_candidates(meeting)
    assert len(candidates) == 2
    rows = []
    for when, manifest, sources in candidates:
        row = _race("2026-12-11", 1, when.isoformat())
        row.update(manifest_bytes=manifest, sealed_sources=sources,
                   manifest_sha256=hashlib.sha256(manifest).hexdigest(), selected=when.hour == 4)
        rows.append(row)
    assert F.status(arm, rows, {}, {})["excluded"] == {"conflict": 2}


def test_broken_witness_blocks_empty_family_before_expiry(learn, tmp_path, monkeypatch):
    import learning_snapshot_observer as observer
    _, _, add = learn
    add("L-au-1")
    arm = F.registered()[0]["L-au-1"]
    def broken(**kwargs):
        raise observer.WitnessOffline("corrupt")
    monkeypatch.setattr(observer, "verified_observations", broken)
    monkeypatch.setattr(F, "seal_expiry", lambda *a: pytest.fail("must not seal"))
    per, waiting, offline = F._family_window([arm], tmp_path, "2028-01-01")
    assert not per and waiting == [arm.id] and offline[0].startswith("witness_offline:")


def test_judge_returns_blocked_when_witness_goes_offline(tmp_path, monkeypatch):
    from contextlib import contextmanager
    import learning_snapshot_observer as observer
    @contextmanager
    def fixed():
        yield
    monkeypatch.setattr(observer, 'fixed_observations', fixed)
    monkeypatch.setattr(F, '_judge_registered_family_locked', lambda *a, **k: (_ for _ in ()).throw(observer.WitnessOffline('lost')))
    from contextlib import nullcontext
    monkeypatch.setattr(F, 'registered_family_lock', lambda *a: nullcontext())
    result = F.judge_registered_family('family', tmp_path, production_root=tmp_path)
    assert result['state'] == 'blocked_offline'


def test_run_arm_reports_witness_offline_before_family(learn, tmp_path, monkeypatch):
    import learning_snapshot_observer as observer
    _root, _state, add = learn
    add('L-au-1')
    arm = F.registered()[0]['L-au-1']
    monkeypatch.setattr(F.H1, 'meeting_list', lambda *a: [])
    def offline(*args, **kwargs):
        raise observer.WitnessOffline('down')
    monkeypatch.setattr(F, 'collect', offline)
    result = F.run_arm(arm, 'evaluate', tmp_path / 'work' / 'status.json', tmp_path)
    assert result['state'] == 'blocked_offline'
    assert json.loads((tmp_path / 'work' / 'status.json').read_text())['state'] == 'blocked_offline'


def test_changed_witness_prevents_family_closure(learn, tmp_path, monkeypatch):
    from contextlib import contextmanager
    import learning_snapshot_observer as observer
    _root, state, add = learn
    add('L-au-1')
    prod = tmp_path / 'au'
    prod.mkdir()
    _patch_collect(monkeypatch, {'L-au-1'})
    @contextmanager
    def changed():
        raise observer.WitnessChanged('conflict added')
        yield
    monkeypatch.setattr(observer, 'unchanged_observations', changed)
    result = F.judge_registered_family(FAMILY, prod, prod, today='2027-02-01')
    assert result == {'state': 'waiting_family', 'waiting_for': ['witness_changed']}
    assert not state['closures']
    assert not F.registered_family_lock_path(FAMILY).exists()


def test_run_arm_status_witness_failure_is_blocked(learn, tmp_path, monkeypatch):
    import learning_snapshot_observer as observer
    _root, _state, add = learn
    add('L-au-1')
    arm = F.registered()[0]['L-au-1']
    monkeypatch.setattr(F.H1, 'meeting_list', lambda *a: [])
    monkeypatch.setattr(F, 'collect', lambda *a: ([], {}))
    def offline(*args):
        raise observer.WitnessOffline('down')
    monkeypatch.setattr(F, 'status', offline)
    path = tmp_path / 'work' / 'status.json'
    result = F.run_arm(arm, 'status', path, tmp_path)
    assert result['state'] == 'blocked_offline' and result['ready'] is False
    assert json.loads(path.read_text()) == result

@pytest.mark.parametrize('failure', ['corrupt', 'sha', 'judge'])
def test_run_arm_overwrites_stale_ready_on_verdict_failure(learn, tmp_path, monkeypatch, failure):
    _root, _state, add = learn
    add('L-au-1')
    arm = F.registered()[0]['L-au-1']
    path = tmp_path / 'work' / 'status.json'
    path.parent.mkdir()
    path.write_text('{"ready": true}')
    if failure == 'corrupt':
        monkeypatch.setattr(F, 'load_verdict', lambda _: (_ for _ in ()).throw(ValueError('bad JSON')))
    elif failure == 'sha':
        monkeypatch.setattr(F, 'load_verdict', lambda _: {'frozen_sha256': 'wrong', 'evaluation': {'verdict': 'PASS'}})
    else:
        monkeypatch.setattr(F, 'load_verdict', lambda _: None)
        monkeypatch.setattr(F, 'load_frozen', lambda _: {})
        monkeypatch.setattr(F, 'strict_meeting_list', lambda *a: [])
        monkeypatch.setattr(F, 'collect', lambda *a: ([], {'offline': []}))
        monkeypatch.setattr(F, 'status', lambda *a: {'ready': True})
        monkeypatch.setattr(F, 'judge_registered_family', lambda *a: (_ for _ in ()).throw(ValueError('bad verdict')))
    result = F.run_arm(arm, 'evaluate', path, tmp_path)
    assert result['state'] == 'blocked_offline' and result['ready'] is False
    assert json.loads(path.read_text()) == result
