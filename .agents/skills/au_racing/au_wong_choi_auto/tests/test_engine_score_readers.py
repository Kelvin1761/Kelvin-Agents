"""紙上／前向測試一定要用純引擎分（收據式，K187）。

引擎檔永遠純引擎；混合只喺 `blend_receipt` 收據同 `overlay` 嘅記憶體結果出現。
所以：(1) `engine_score` 係恆等；(2) 見到混合欄位就拋錯；(3) 同一份快照有冇收據，紙上讀者讀出嚟一模一樣。
"""
import datetime as dt
import json
import sys
from pathlib import Path

import pytest

SKILLS = Path(__file__).resolve().parents[3]
for p in (SKILLS / "au_racing/au_wong_choi_auto/scripts", SKILLS / "shared_racing/scripts",
          SKILLS / "shared_racing/race_reflector/scripts", SKILLS / "au_racing/au_daily_auto", SKILLS / "shared_racing/tests",
          SKILLS.parent.parent):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))
from engine_score import engine_races, engine_ranks, engine_score, is_blended, require_complete_delta  # noqa: E402

RAW = {"1": 66.1234, "2": 60.0, "3": 55.4321}
NOW = dt.datetime(2026, 12, 26, 0, tzinfo=dt.timezone.utc)


def logic():
    horses = {}
    for n, raw in RAW.items():
        auto = {"ability_score": raw, "final_rank_score": raw, "rank_score": raw, "rank": int(n), "grade": "C",
                "score_pre_lpos": raw, "lpos_status": "no_history", "lpos_avg4": None, "lpos_adj": 0,
                "feature_scores": {"trial_score": 60, "preparation_score": 61, "pace_figure_score": 60}}
        horses[n] = {"horse_number": n, "horse_name": f"Horse {'ABC'[int(n) - 1]}", "jockey": "J", "trainer": "T",
                     "barrier": int(n), "weight": 56.0, "python_auto": auto}
    return {"race_analysis": {"race_number": 1, "date": "2026-12-26", "venue": "Randwick"}, "horses": horses}


def receipt_for(doc, meeting="2026-12-01 Randwick Race 1-8", probs=None):
    import blend_fixture as BF
    pred = BF.prediction(meeting, {1: doc}, generated=NOW - dt.timedelta(minutes=5), start=NOW + dt.timedelta(hours=2),
                         probs=probs or {"1": 0.05, "2": 0.15, "3": 0.80})
    return BF.R.build(doc, pred, 1, NOW, meeting=meeting)


def test_helper_is_identity_on_pure_rows():
    for n in RAW:
        assert engine_score(logic()["horses"][n]["python_auto"]) == RAW[n]
        assert engine_score(logic()["horses"][n]["python_auto"], "final_rank_score") == RAW[n]
    assert engine_score({"ability_score": "66.12345"}) == 66.12345          # 原數，唔捨入
    assert engine_score({"ability_score": 5, "model_blend_delta": ""}) == 5  # 空欄（舊 CSV 表頭）唔算混合
    rows = {int(n): h["python_auto"] for n, h in logic()["horses"].items()}
    assert not is_blended(rows.values()) and engine_ranks(rows) == {1: 1, 2: 2, 3: 3}
    race = {"rows": [{"n": 1, "ability": 60.0}]}
    assert engine_races([race])[0] is race
    require_complete_delta([{"model_blend_p": "", "model_blend_delta": ""}])


@pytest.mark.parametrize("row", [
    {"ability_score": 60, "model_blend_delta": 1.5},
    {"ability_score": 60, "model_blend_delta": "nan"},
    {"ability_score": 60, "model_blend_p": "0.2"},
    {"ability_score": 60, "engine_ability_score": 58.5},
    {"ability_score": 60, "model_blend_applied": True},
])
def test_any_blend_field_is_refused(row):
    with pytest.raises(ValueError):
        engine_score(row)
    with pytest.raises(ValueError):
        is_blended([row])
    with pytest.raises(ValueError):
        require_complete_delta([row])
    with pytest.raises(ValueError):
        engine_ranks({1: row, 2: {"ability_score": 50}})
    with pytest.raises(ValueError):
        engine_races([{"rows": [row]}])


def test_official_overlay_rows_cannot_leak_into_a_paper_reader(tmp_path):
    """official 排名（overlay 後）帶住 engine_ability_score／model_blend_*：紙上讀者一食就拋錯。"""
    import blend_fixture as BF
    import unified_reflector_core as core
    folder = tmp_path / "2026-12-01 Randwick Race 1-8"
    folder.mkdir()
    doc = logic()
    BF.write_race(folder, doc)
    BF.R.write_atomic(folder, receipt_for(doc, folder.name))
    pure = core.load_prediction_rows(folder, "au")[1]
    assert engine_ranks({r["horse_no"]: r for r in pure}) == {1: 1, 2: 2, 3: 3}
    official = BF.R.overlay(pure, BF.R.official(folder, 1))
    assert official is not pure and official[0]["horse_no"] == 3          # 收據將 3 號推上首選
    with pytest.raises(ValueError):
        engine_ranks({r["horse_no"]: r for r in official})
    assert core.load_prediction_rows(folder, "au")[1] == pure              # overlay 唔改來源


def test_rendered_engine_csv_has_no_blend_columns():
    from au_racing_engine.renderer import render_race_csv
    text = render_race_csv(logic())
    assert "model_blend" not in text and "engine_ability_score" not in text


def test_sectional_audit_rows_ignore_a_receipt(tmp_path):
    import au_sectional_audit
    doc = logic()
    before = au_sectional_audit._rows(doc, "2026-12-26", "Randwick", 1)
    receipt_for(doc)                                                       # 起收據唔會改 Logic
    assert doc == logic() and au_sectional_audit._rows(doc, "2026-12-26", "Randwick", 1) == before


def _hyp_rows(tmp_path, with_receipt):
    """真 `collect_meeting`＋真評分表：登記 arm（`au_registered_arm`）都係行呢條路。"""
    import au_hypothesis_forward as F
    import test_au_hypothesis_forward as T
    import blend_fixture as BF
    from au_racing_engine.renderer import render_race_csv
    import unified_reflector_core as core
    snap = tmp_path / f"snap{with_receipt}"
    snap.mkdir()
    doc = logic()
    for i, h in enumerate(doc["horses"].values(), 1):
        h["python_auto"]["feature_scores"].update(jockey_score=50 + i, trainer_score=55 - i, trial_score=60 + i, preparation_score=61)
    (snap / "Race_1_Logic.json").write_text(json.dumps(doc))
    (snap / "Race_1_Auto_Scoring.csv").write_text(render_race_csv(doc))
    (snap / "manifest.json").write_text('{"files": []}')
    if with_receipt:
        BF.R.write_atomic(snap, receipt_for(doc))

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


def test_hypothesis_arms_are_identical_with_and_without_receipt(tmp_path, monkeypatch):
    """D10 唔改：同一份快照多咗收據，登記 arm 讀出嚟一模一樣。"""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import au_hypothesis_forward as F
    monkeypatch.setattr(F.learning_sealed_extract, "validate_sealed_extract", lambda *a, **k: (True, None, {"observed_at": "x"}))
    plain = _hyp_rows(tmp_path, False)
    assert sum(bool(v) for v in plain.values()) >= 2
    assert all(x["ability"] == RAW[str(x["n"])] for rows in plain.values() for race in rows for x in race)
    assert _hyp_rows(tmp_path, True) == plain


def test_benter_refuses_rows_with_blend_fields_before_reading_prices():
    import au_benter_stage2 as b
    race = {'rows': [{'horse_name': 'A', 'ability_score': 60, 'engine_ability_score': 58},
                     {'horse_name': 'B', 'ability_score': 55}]}
    out = b.compute_stage2('sb_early', {'day': '2026-12-26'}, race, None)
    assert out['source']['skip_reason'] == 'invalid_engine_scores'
    assert out['pi'] is None


# au_hypothesis_forward.py（D10 凍結檔）唔改，直接讀引擎檔；由上面「有冇收據一模一樣」嗰條測試把關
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
    assert "blend_receipt" not in text and "official_prediction_rows" not in text      # 紙上讀者唔准讀正式排名
