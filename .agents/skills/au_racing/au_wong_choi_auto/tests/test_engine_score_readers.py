"""紙上／前向測試一定要用純引擎分：同一場有混合同冇混合，讀出嚟要一模一樣。"""
import copy
import sys
from pathlib import Path

import pytest

SKILLS = Path(__file__).resolve().parents[3]
for p in (SKILLS / "au_racing/au_wong_choi_auto/scripts", SKILLS / "shared_racing/scripts",
          SKILLS / "shared_racing/race_reflector/scripts", SKILLS / "au_racing/au_daily_auto", SKILLS.parent.parent):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))
from engine_score import engine_races, engine_score  # noqa: E402

BLEND = {"1": 2.3457, "2": -3.1001, "3": 0.7544}
RAW = {"1": 66.1234, "2": 60.0, "3": 55.4321}


def logic(blended):
    horses = {}
    for n, raw in RAW.items():
        score = round(raw + BLEND[n], 4) if blended else raw
        auto = {"ability_score": score, "final_rank_score": score, "rank_score": score, "rank": int(n), "grade": "C",
                "score_pre_lpos": raw, "lpos_status": "no_history", "lpos_avg4": None, "lpos_adj": 0,
                "feature_scores": {"trial_score": 60, "preparation_score": 61, "pace_figure_score": 60}}
        if blended:
            auto.update(model_blend_delta=BLEND[n], model_blend_p=0.2)
        horses[n] = {"horse_number": n, "horse_name": f"Horse {'ABC'[int(n) - 1]}", "jockey": "J", "trainer": "T",
                     "python_auto": auto}
    return {"race_analysis": {"race_number": 1, "date": "2026-12-26", "venue": "Randwick"}, "horses": horses}


def csv_rows(tmp_path, blended):
    import unified_reflector_core as core
    from au_racing_engine.renderer import render_race_csv
    path = tmp_path / f"Race_1_{blended}.csv"
    path.write_text(render_race_csv(logic(blended)), encoding="utf-8")
    return {r["horse_no"]: r for r in core.prediction_rows_from_csvs([path])[1]}


def test_helper_restores_exact_engine_score():
    for n in RAW:
        assert engine_score(logic(True)["horses"][n]["python_auto"]) == RAW[n]
        assert engine_score(logic(True)["horses"][n]["python_auto"], "final_rank_score") == RAW[n]
    assert engine_score({"ability_score": "66.12345"}) == 66.12345          # 冇混合 = 原數，唔捨入
    assert engine_score({"ability_score": 5, "model_blend_delta": ""}) == 5


def test_scoring_csv_carries_delta_only_when_blended(tmp_path):
    plain, blended = csv_rows(tmp_path, False), csv_rows(tmp_path, True)
    assert all("model_blend_delta" not in r for r in plain.values())
    for n, r in blended.items():
        assert r["ability_score"] != plain[n]["ability_score"]               # 已發佈分照舊係混合分
        assert engine_score(r) == engine_score(plain[n]) == RAW[str(n)]


def test_calibration_races_and_benter_abilities(tmp_path):
    plain, blended = csv_rows(tmp_path, False), csv_rows(tmp_path, True)
    def race(rows):
        return {"date": "2026-12-26", "rows": [
            {"n": n, "ability": r["ability_score"], "pos": n,
             **({"model_blend_delta": r["model_blend_delta"]} if "model_blend_delta" in r else {})} for n, r in rows.items()]}
    before = race(plain)
    assert engine_races([before])[0] is before
    source = race(blended)
    kept = copy.deepcopy(source)
    assert engine_races([source]) == [before]
    assert source == kept


def _sectional(blended):
    import au_sectional_audit
    return au_sectional_audit._rows(logic(blended), "2026-12-26", "Randwick", 1)


def test_sectional_audit_rows():
    assert _sectional(True) == _sectional(False)


def test_collect_meeting_marks_blended_rows(tmp_path, monkeypatch):
    """`model_probability.collect_meeting`：已發佈分照留，但帶住 delta 畀紙上測試扣返。"""
    import model_probability as M

    class Core:
        def __init__(self, rows):
            self.rows = rows

        def find_existing_results_file(self, *_):
            return tmp_path / "r.json"

        def select_prerace_snapshot(self, *_):
            from datetime import datetime, timezone
            return tmp_path, datetime(2026, 12, 26, tzinfo=timezone.utc), datetime(2026, 12, 27, tzinfo=timezone.utc)

        def load_structured_results(self, *_):
            return {1: {"results": [{"horse_no": n, "placing": n, "odds": 3} for n in (1, 2, 3)]}}

        def load_prediction_rows(self, *_):
            return {1: list(self.rows.values())}

    meeting = tmp_path / "2026-12-26 Randwick Race 1-8"
    plain, _ = M.collect_meeting("au", meeting, Core(csv_rows(tmp_path, False)))
    blended, _ = M.collect_meeting("au", meeting, Core(csv_rows(tmp_path, True)))
    assert plain and all("model_blend_delta" not in x for x in plain[0]["rows"])
    assert blended[0]["rows"][0]["ability"] != plain[0]["rows"][0]["ability"]
    assert engine_races(blended)[0]["rows"] == plain[0]["rows"]


def test_broken_delta_is_never_read_as_an_engine_score(tmp_path):
    import unified_reflector_core as core
    from au_racing_engine.renderer import render_race_csv
    path = tmp_path / "Race_1.csv"
    path.write_text(render_race_csv(logic(True)).replace("2.3457", "abc"), encoding="utf-8")
    rows = {r["horse_no"]: r for r in core.prediction_rows_from_csvs([path])[1]}
    for bad in (rows[1], {"ability_score": 60, "model_blend_delta": "nan"}, {"ability_score": 60, "model_blend_delta": "abc"}):
        with pytest.raises(ValueError):
            engine_score(bad)
    assert engine_score(rows[2]) == RAW["2"]


def _hyp_rows(tmp_path, blended, broken=None):
    """真 `collect_meeting`＋真評分表：登記 arm（`au_registered_arm`）都係行呢條路。"""
    import json
    import au_hypothesis_forward as F
    import test_au_hypothesis_forward as T
    snap = tmp_path / f"snap{blended}"
    snap.mkdir()
    doc = logic(blended)
    if broken is not None:
        doc["horses"]["2"]["python_auto"]["model_blend_delta"] = broken
    for i, h in enumerate(doc["horses"].values(), 1):
        h["python_auto"]["feature_scores"].update(jockey_score=50 + i, trainer_score=55 - i, trial_score=60 + i, preparation_score=61)
    from au_racing_engine.renderer import render_race_csv
    (snap / "Race_1_Logic.json").write_text(json.dumps(doc))
    (snap / "Race_1_Auto_Scoring.csv").write_text(render_race_csv(doc))
    (snap / "manifest.json").write_text('{"files": []}')
    import unified_reflector_core as core

    class Core(T.FakeCore):
        def load_structured_results(self, *_a):
            return {1: {"results": [{"horse_no": i, "placing": i, "odds": "4"} for i in (1, 2, 3)], "scratched_horse_numbers": []}}

        def load_prediction_rows(self, *_a):
            return core.prediction_rows_from_csvs([snap / "Race_1_Auto_Scoring.csv"])
    meeting = tmp_path / "2026-12-01 Randwick Race 1-8"
    meeting.mkdir(exist_ok=True)
    out = {}
    for arm in F.ARMS.values():
        races, _info = F.collect_meeting(arm, meeting, Core(snap), F.load_frozen(arm))
        out[arm.id] = [r["rows"] for r in races]
    return out


def test_hypothesis_arms_are_identical_with_and_without_blend(tmp_path, monkeypatch):
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import au_hypothesis_forward as F
    monkeypatch.setattr(F.learning_sealed_extract, "validate_sealed_extract", lambda *a, **k: (True, None, {"observed_at": "x"}))
    plain = _hyp_rows(tmp_path, False)
    assert sum(bool(v) for v in plain.values()) >= 2
    assert all(x["ability"] == RAW[str(x["n"])] for rows in plain.values() for race in rows for x in race)
    assert _hyp_rows(tmp_path, True) == plain


def _review_world(tmp_path, monkeypatch, blended):
    """真 `model_probability`＋真 `post_review`：25 日、每日一場，最後五日先開混合。"""
    import model_probability as M
    import numpy as np
    rng = np.random.default_rng(4)
    races, detail = [], {}
    for day, race in ((d, r) for d in range(25) for r in range(1, 5)):
        date, size = f"2026-12-{day + 1:02d}", int(rng.integers(6, 13))
        raw = [round(float(x), 4) for x in rng.normal(60, 6, size)]
        delta = [round(float(x), 4) for x in rng.normal(0, 8, size)]
        order = np.argsort(-(np.array(raw) * .15 + rng.gumbel(size=size)))
        on = blended and day >= 20
        rows = [{"n": i + 1, "name": f"H{i}", "ability": round(raw[i] + (delta[i] if on else 0), 4), "sp": 3.0 + i,
                 "pos": int(np.where(order == i)[0][0]) + 1, "model_id": None, **({"model_blend_delta": delta[i]} if on else {})}
                for i in range(size)]
        races.append({"date": date, "meeting": f"{date} T", "race": race, "rows": rows, "published_at": f"{date}T01:00:00+00:00"})
        engine = M.engine_ranks({r["n"]: r for r in rows}, "ability")
        for rank, r in enumerate(sorted(rows, key=lambda r: -r["ability"]), 1):
            detail[(f"{date} T", race, r["n"])] = {"rank": rank, "tags": [], "cohorts": ["tag:濕地好手"], **({"engine_rank": engine[r["n"]]} if on else {})}
    monkeypatch.setattr(M, "collect", lambda *a, **k: (races, {}))
    monkeypatch.setattr(M, "meeting_list", lambda *a: [tmp_path / m for m in dict.fromkeys(r["meeting"] for r in races)])
    import post_review as P
    monkeypatch.setattr(P, "_core", lambda: type("C", (), {"au_prerace_cutoff": staticmethod(lambda m: 1), "first_post_time": staticmethod(lambda m: 1)}))
    monkeypatch.setattr(P, "meeting_detail", lambda _p, m, *_a, **_k: (
        {(r, n): v for (name, r, n), v in detail.items() if name == m.name}, {"meeting": m.name, "results_races": 4, "detail_races": 4, "reason": None}))
    monkeypatch.setattr(P, "_meetings", lambda *a: [])
    monkeypatch.setattr(P, "_pair_autopsy", lambda *a: None)
    return M, P


def test_review_cohorts_and_hypothesis_judge_are_identical_with_and_without_blend(tmp_path, monkeypatch):
    """濕地好手 forward 食覆盤嘅 cohorts；L3 判決同季度篩選食 `racing_rows`。"""
    sys.path.insert(0, str(SKILLS / "shared_wong_choi"))
    import hypothesis_judge as J
    got = []
    for blended in (False, True):
        M, P = _review_world(tmp_path, monkeypatch, blended)
        review = P._build("au", "2026-12-25", tmp_path)
        got.append((review["cohorts"], review["probability"], review["summary"]["model_logloss_top3"],
                    J.racing_rows("au", "2026-12-20", "2026-12-25")))
        if blended:
            assert M.is_blended(M.collect()[0][-1]["rows"])
    assert any("濕地好手" in c["cohort"] for c in got[0][0]) and got[0][3]
    assert got[0] == got[1]


def test_wet_cohort_forward_reads_the_same_numbers(tmp_path, monkeypatch):
    import json
    import au_cohort_residual_forward as W
    out = []
    for blended in (False, True):
        _M, P = _review_world(tmp_path, monkeypatch, blended)
        folder = tmp_path / str(blended)
        folder.mkdir()
        review = P._build("au", "2026-12-25", tmp_path)
        (folder / "2026-12-25.json").write_text(json.dumps({"cohorts": review["cohorts"], "reconciliation": {"ok": True}}))
        out.append(W.read_days(folder))
    assert out[0] and out[0] == out[1]


def test_engine_rank_ignores_the_blend():
    from engine_score import engine_ranks, is_blended
    rows = {int(n): {"ability_score": round(RAW[n] + d, 4), "model_blend_delta": d} for n, d in {"1": -9.0, "2": 4.0, "3": 5.0}.items()}
    assert is_blended(rows.values()) and engine_ranks(rows) == {1: 1, 2: 2, 3: 3}
    assert not is_blended([{"ability_score": 1, "model_blend_delta": ""}, {"ability_score": 1}])


READERS = {   # 每個讀者都要經共用 helper；有人改返直接讀就紅
    "au_wong_choi_auto/scripts/au_lpos_live_forward.py": "engine_score(auto)",
    "au_wong_choi_auto/scripts/au_h1_forward.py": "engine_score(p)",
    "au_wong_choi_auto/scripts/au_hypothesis_forward.py": "engine_score(p)",
    "au_wong_choi_auto/scripts/au_speed_recency_shadow.py": "engine_score(score_row",
    "au_wong_choi_auto/scripts/au_speed_venue_audit.py": "engine_score(score_row",
    "au_wong_choi_auto/scripts/au_feature_ab.py": "engine_score(row",
    "au_wong_choi_auto/scripts/au_benter_stage2.py": "engine_score(by_name[n])",
    "au_wong_choi_auto/scripts/au_benter_preview.py": "b.engine_score(x)",
    "au_wong_choi_auto/scripts/au_exotic_probability.py": "engine_races(got)",
    "au_wong_choi_auto/scripts/au_fit_calibration_forward.py": "engine_races(races)",
    "au_wong_choi_auto/scripts/au_sectional_audit.py": "engine_score(auto)",
    "au_wong_choi_auto/scripts/au_trainer_residual_table.py": "engine_score(auto)",
    "au_daily_auto/au_tabicl_paper.py": "engine_score(pa)",
}


@pytest.mark.parametrize("name", READERS)
def test_reader_uses_shared_helper(name):
    text = (SKILLS / "au_racing" / name).read_text(encoding="utf-8")
    assert READERS[name] in text
    for bad in ('float(auto["ability_score"])', "float(auto['ability_score'])", '["ability_score"])', "['ability_score'])",
                'float(score_row["final_rank_score"])', 'float(row["final_rank_score"])'):
        assert bad not in text


def test_missing_delta_in_blended_race_is_rejected(tmp_path):
    import csv
    import unified_reflector_core as core
    from engine_score import engine_ranks
    from au_racing_engine.renderer import render_race_csv
    path = tmp_path / 'Race_1_Auto_Scoring.csv'
    path.write_text(render_race_csv(logic(True)), encoding='utf-8')
    with path.open(encoding='utf-8', newline='') as f:
        reader = csv.DictReader(f)
        fields, rows = reader.fieldnames, list(reader)
    rows[0]['model_blend_delta'] = ''
    with path.open('w', encoding='utf-8', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    parsed = {r['horse_no']: r for r in core.prediction_rows_from_csvs([path])[1]}
    with pytest.raises(ValueError):
        engine_ranks(parsed)


@pytest.mark.parametrize("broken", ["", "abc"])
def test_hypothesis_skips_incomplete_or_invalid_blended_race(tmp_path, monkeypatch, broken):
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import au_hypothesis_forward as F
    monkeypatch.setattr(F.learning_sealed_extract, "validate_sealed_extract", lambda *a, **k: (True, None, {"observed_at": "x"}))
    assert not any(_hyp_rows(tmp_path, True, broken).values())
