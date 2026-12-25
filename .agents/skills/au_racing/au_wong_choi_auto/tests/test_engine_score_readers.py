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


READERS = {   # 每個讀者都要經共用 helper；有人改返直接讀就紅
    "au_wong_choi_auto/scripts/au_lpos_live_forward.py": "engine_score(auto)",
    "au_wong_choi_auto/scripts/au_h1_forward.py": "engine_score(p)",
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
