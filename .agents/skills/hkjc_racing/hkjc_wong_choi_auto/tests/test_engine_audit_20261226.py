"""2026-12-26 香港評分引擎唯讀審計：逐項重現測試（#1、#3、#4、#7、#8、#9、#10；#5／#6 喺各自組件測試檔）。

#2（TabICL 往績退出）唔改：EXP-20261222-36 修訂 1 已登記「照訓練檔保留退出列」，
由 hkjc_daily_auto/tests/test_tabicl_paper.py::test_retains_withdrawn_history 鎖住。
"""
from __future__ import annotations

import copy
import sys
import tempfile
from datetime import date
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[5]
SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
for path in (SCRIPTS, ROOT / ".agents" / "scripts"):
    sys.path.insert(0, str(path))

import hkjc_auto_orchestrator as orch  # noqa: E402
import hkjc_shadow_monitor as monitor  # noqa: E402
from hkjc_racing_engine import draw_style, foreign_shadow, scoring, surface_move  # noqa: E402
from hkjc_racing_engine.engine_core import RacingEngine, scoring_run_contract  # noqa: E402
from hkjc_racing_engine.matrix_mapper import (  # noqa: E402
    DEBUT_MATRIX_FORMULAS, debut_matrix_formula_manifest, map_features_to_matrix_scores)
from hkjc_racing_engine.validation import validate_logic_data  # noqa: E402
from hkjc_racing_engine.venue_names import canonical_venue  # noqa: E402
from hkjc_racing_engine.renderer import _track_label  # noqa: E402


# ---------------------------------------------------------------- #1 換馬身份

def _logic_horse(horse_id):
    return {"horse_name": "退出馬", "hkjc_horse_id": horse_id, "jockey": "潘頓", "trainer": "蔡約翰",
            "weight": "126", "barrier": "2", "last_6_finishes": "1-1-1-1", "_data": {}}


def _align(horse, card_id):
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        logic_path = folder / "Race_1_Logic.json"
        (folder / "12-26 Race 1 排位表.md").write_text(
            f"班次: 第四班\n馬號: 1\n馬名: 後備馬\nHKJC馬匹ID: {card_id}\n負磅: 126\n"
            "騎師: 潘頓\n檔位: 3\n練馬師: 蔡約翰\n評分: 60\n", encoding="utf-8")
        horses = {"1": horse}
        orch._align_runner_headers(logic_path, {"race_number": 1, "venue": "沙田"}, horses)
        return horses["1"]


def test_reserve_runner_with_new_id_refuses_to_inherit_scratched_form():
    with pytest.raises(ValueError, match="runner identity changed"):
        _align(_logic_horse("HK_2023_J100"), "HK_2024_K200")


def test_same_runner_and_legacy_logic_without_id_still_align():
    same = _align(_logic_horse("HK_2024_K200"), "HK_2024_K200")
    assert same["horse_name"] == "後備馬"
    legacy = _logic_horse(None)
    legacy.pop("hkjc_horse_id")
    with pytest.raises(ValueError, match="runner identity changed"):
        _align(legacy, "HK_2024_K200")


# ---------------------------------------------------------------- #3 有港績馬嘅同日／未來海外列

def _local_with_overseas(rows):
    return {
        "horse_name": "本地有港績", "horse_code": "K301", "jockey": "未知騎師ABC", "trainer": "未知練馬師ABC",
        "hk_starts": 2, "career_race_starts": 2, "is_debut": False, "career_tag": "ESTABLISHED",
        "last_6_finishes": "5-6", "_data": {"hk_starts": 2, "pdf_overseas_races": copy.deepcopy(rows)},
    }


def test_local_horse_future_and_same_day_overseas_rows_do_not_score():
    ctx = {"distance": "2000m", "race_date": "2026-12-26", "venue": "沙田"}
    past = [{"date": "2026-10-15", "rank": "4/12", "class_level": "G3", "distance": "2000", "margin": "2.5"}]
    leaked = [{"date": "2026-12-27", "rank": "1/12", "class_level": "G1", "distance": "2000", "margin": "0"},
              {"date": "2026-12-26", "rank": "1/12", "class_level": "G1", "distance": "2000", "margin": "0"}]
    clean, polluted = {"1": _local_with_overseas(past)}, {"1": _local_with_overseas(past + leaked)}
    foreign_shadow.truncate_foreign_overseas_rows(clean, "2026-12-26")
    foreign_shadow.truncate_foreign_overseas_rows(polluted, "2026-12-26")
    assert polluted["1"]["_data"]["pdf_overseas_races"] == past
    a = RacingEngine(clean["1"], ctx).analyze_horse()
    b = RacingEngine(polluted["1"], ctx).analyze_horse()
    assert b["feature_scores"] == a["feature_scores"]
    assert b["ability_score_raw"] == a["ability_score_raw"]


def test_local_horse_undated_overseas_rows_excluded():
    undated = [{"date": "", "rank": "1/12", "class_level": "G1", "distance": "2000", "margin": "0"}]
    field = {"1": _local_with_overseas(undated)}
    foreign_shadow.truncate_foreign_overseas_rows(field, "2026-12-26")
    assert field["1"]["_data"]["pdf_overseas_races"] == []


# ---------------------------------------------------------------- #4 馬匹頁回空、舊檔未來往績

def _stale_history_horse():
    return {"hkjc_horse_id": "HK_2024_A001", "horse_name": "舊檔馬", "_data": {
        "hk_history": [
            {"date": "2026-12-27", "surface": "谷草", "distance": 1200, "placing": 1},
            {"date": "2026-11-29", "surface": "田草", "distance": 1400, "placing": 5},
        ],
        "prev_distance": 1200,
    }}


@pytest.mark.parametrize("reader", [lambda _hid: {}, lambda _hid: {"entries": []}, lambda _hid: 1 / 0])
def test_empty_or_failed_profile_still_drops_future_fallback_history(reader):
    horse = _stale_history_horse()
    orch._enrich_profile_history({"1": horse}, as_of_date=date(2026, 12, 26), reader=reader)
    assert [row["date"] for row in horse["_data"]["hk_history"]] == ["2026-11-29"]
    assert horse["_data"]["prev_distance"] == 1400
    # 上仗唔再係未來嗰場谷草：沙田草地今仗唔應有「跑馬地轉沙田草地」旗
    assert not surface_move.flags(horse, "田草")["hv_to_st"]


def test_no_profile_scraper_still_drops_future_fallback_history(monkeypatch):
    monkeypatch.setattr(orch, "_get_profile_scraper", lambda: None)
    horse = _stale_history_horse()
    orch._enrich_profile_history({"1": horse}, as_of_date=date(2026, 12, 26))
    assert len(horse["_data"]["hk_history"]) == 1


def test_only_future_fallback_history_leaves_no_prev_distance():
    horse = _stale_history_horse()
    horse["_data"]["hk_history"] = horse["_data"]["hk_history"][:1]
    orch._enrich_profile_history({"1": horse}, as_of_date=date(2026, 12, 26), reader=lambda _hid: {})
    assert horse["_data"]["hk_history"] == []
    assert "prev_distance" not in horse["_data"]


# ---------------------------------------------------------------- #7 場地英文代碼

@pytest.mark.parametrize("venue", ["跑馬地", "HV", "HappyValley", "Happy Valley"])
def test_happy_valley_codes_share_one_reading(venue):
    ctx = {"venue": venue, "track": "Turf", "distance": "1000m"}
    assert canonical_venue(venue) == "跑馬地"
    assert draw_style.group(ctx) == "HVS"
    assert surface_move.today_surface(ctx) == "谷草"


def test_sha_tin_codes_and_unknown_venue():
    assert draw_style.group({"venue": "ST", "track": "Turf", "distance": "1000m"}) == "STRS"
    assert surface_move.today_surface({"venue": "ShaTin", "track": "Turf"}) == "田草"
    assert draw_style.group({"venue": "", "track": "Turf", "distance": "1000m"}) is None
    assert draw_style.group({"venue": "", "track": "全天候跑道", "distance": "1200m"}) == "AWTS"


# ---------------------------------------------------------------- #8 路程影子漏馬

def test_distance_v2_shadow_keeps_runner_without_v2_data():
    horse = {"horse_name": "冇V2", "jockey": "潘頓", "trainer": "蔡約翰", "weight": "126", "barrier": "2",
             "last_6_finishes": "3-4-5", "season_stats": "季內 (0-1-1-3)", "trackwork": {}, "_data": {}}
    engine = RacingEngine(horse, {"venue": "沙田", "distance": "1200m", "race_date": "2026-12-26"})
    base = engine.analyze_horse()
    shadow = engine.build_shadow_profile("distance_suitability_v2", base_auto=base)
    assert shadow is not None and shadow["applied"] is False
    assert shadow["ability_score_raw"] == pytest.approx(base["ability_score_raw"], abs=1e-4)
    assert shadow["ability_score"] == base["ability_score"]


def test_monitor_does_not_settle_shadow_with_missing_runners(tmp_path):
    import json
    from test_hkjc_shadow_monitor import _fixture
    meeting = _fixture(tmp_path)
    logic_path = next((meeting / "Prediction_Snapshots").glob("*/Race_1_Logic.json"))
    logic = json.loads(logic_path.read_text(encoding="utf-8"))
    for verdict in logic["python_auto_shadow_verdicts"].values():
        verdict["ranking"] = [row for row in verdict["ranking"] if row["horse_number"] != "3"]
    logic_path.write_text(json.dumps(logic), encoding="utf-8")
    manifest_path = logic_path.parent / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    import hashlib
    manifest["files"][0].update(size=logic_path.stat().st_size,
                                sha256=hashlib.sha256(logic_path.read_bytes()).hexdigest())
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    assert monitor.settle_meeting(meeting) == []


# ---------------------------------------------------------------- #9 封頂同步影子同顯示

def _capped_field():
    horses = {}
    for number, shape in enumerate((40.0, 60.0, 60.0, 90.0), start=1):
        matrix = {key: 60.0 for key in scoring.MATRIX_KEYS_ALL}
        matrix["race_shape"] = shape
        raw = sum(matrix[k] * w for k, w in scoring.MATRIX_WEIGHTS.items())
        score = orch.to_display_scale(raw)
        display = {k: round(scoring.to_dimension_display(k, v), 2) for k, v in matrix.items()}
        horses[str(number)] = {"python_auto": {
            "matrix_scores": matrix, "ability_score_raw": raw, "ability_score": score,
            "grade": scoring.compute_grade(score), "reason_codes": [],
            "matrix_scores_display": dict(display),
            "matrix": {k: scoring.score_band(v) for k, v in display.items()},
            "matrix_reasoning": {"race_shape": {"score": display["race_shape"], "score_raw": shape,
                                                "symbol": scoring.score_band(display["race_shape"]), "text": "x" * 20}},
            "shadow_profiles": {"incident_reliability": {
                "profile": "incident_reliability", "applied": False, "ability_score_raw": round(raw, 2),
                "ability_score": round(score, 2), "grade": scoring.compute_grade(score), "ability_delta": 0.0,
                "matrix_scores": dict(matrix)}},
        }}
    return horses


def test_unapplied_shadow_follows_official_shape_cap_and_display_syncs():
    horses = _capped_field()
    orch.HKJCAutoOrchestrator._apply_mainline_shape_robustness(horses)
    for horse in horses.values():
        auto = horse["python_auto"]
        shadow = auto["shadow_profiles"]["incident_reliability"]
        assert shadow["ability_score_raw"] == pytest.approx(auto["ability_score_raw"], abs=0.01)
        assert shadow["ability_delta"] == pytest.approx(0.0, abs=0.01)
        expected = round(scoring.to_dimension_display("race_shape", auto["matrix_scores"]["race_shape"]), 2)
        assert auto["matrix_scores_display"]["race_shape"] == expected
        assert auto["matrix"]["race_shape"] == scoring.score_band(expected)
        assert auto["matrix_reasoning"]["race_shape"]["symbol"] == scoring.score_band(expected)
    assert horses["4"]["python_auto"]["matrix_scores"]["race_shape"] < 90.0


def test_weight_shadow_cap_stays_valid_and_rollback_stays_uncapped():
    horse = {"horse_name": "形勢極端", "jockey": "潘頓", "trainer": "蔡約翰", "weight": "126", "barrier": "2",
             "last_6_finishes": "1-2-3", "season_stats": "季內 (1-1-1-3)", "trackwork": {}, "_data": {}}
    ctx = {"venue": "沙田", "distance": "1200m", "race_date": "2026-12-26"}
    horses = {}
    for number in ("1", "2", "3"):
        engine = RacingEngine(copy.deepcopy(horse), ctx)
        auto = engine.analyze_horse()
        auto["matrix_scores"]["race_shape"] = {"1": 40.0, "2": 60.0, "3": 90.0}[number]
        auto["ability_score_raw"] = round(engine._ability_score(auto["matrix_scores"]), 4)
        auto["ability_score"] = round(orch.to_display_scale(auto["ability_score_raw"]), 2)
        auto["shadow_profiles"] = {
            name: engine.build_shadow_profile(name, base_auto=auto)
            for name in ("weight_refit_t02", "race_shape_legacy_unbounded")
        }
        horses[number] = {"python_auto": auto}
    orch.HKJCAutoOrchestrator._apply_mainline_shape_robustness(horses)
    auto = horses["3"]["python_auto"]
    assert auto["shadow_profiles"]["weight_refit_t02"]["matrix_scores"]["race_shape"] == auto["matrix_scores"]["race_shape"]
    assert auto["shadow_profiles"]["race_shape_legacy_unbounded"]["matrix_scores"]["race_shape"] == 90.0
    from hkjc_racing_engine.validation import _validate_weight_race_shape_shadow
    errors = []
    for number, h in horses.items():
        a = h["python_auto"]
        errors += _validate_weight_race_shape_shadow(number, a, a["shadow_profiles"]["weight_refit_t02"])
    assert not [e for e in errors if "SHADOW-024" in e or "SHADOW-027" in e]


# ---------------------------------------------------------------- #10 初出馬契約

def test_contract_carries_debut_leaf_mix_and_reproduces_debut_class_advantage():
    contract = scoring_run_contract()
    assert contract["debut_matrix_formulas"] == debut_matrix_formula_manifest()
    features = {"class_score": 60.0, "weight_score": 64.0}
    debut_value = map_features_to_matrix_scores(features, debut=True)["class_advantage"]
    from_contract = sum(features[c["feature"]] * c["weight"]
                        for c in contract["debut_matrix_formulas"]["class_advantage"])
    assert from_contract == pytest.approx(debut_value, abs=0.01)
    assert len(DEBUT_MATRIX_FORMULAS["class_advantage"]) == len(contract["debut_matrix_formulas"]["class_advantage"])


def test_validation_rejects_tampered_debut_formula_but_accepts_legacy_contract():
    def errors_for(contract):
        return [e for e in validate_logic_data({"python_auto_run_contract": contract, "horses": {}})
                if e.startswith("SCHEMA-017")]
    contract = scoring_run_contract()
    assert errors_for(contract) == []
    legacy = dict(contract)
    legacy.pop("debut_matrix_formulas")
    assert errors_for(legacy) == []
    contract["debut_matrix_formulas"]["class_advantage"][0]["weight"] = 999
    assert errors_for(contract)


def test_reserve_runner_trackwork_identity_and_conflicting_ids():
    horse = _logic_horse(None)
    horse['trackwork'] = {'horseid': 'HK_2023_J100'}
    with pytest.raises(ValueError, match='runner identity changed'):
        _align(horse, 'HK_2024_K200')
    horse = _logic_horse('HK_2024_K200')
    horse['trackwork'] = {'horseid': 'HK_2023_J100'}
    with pytest.raises(ValueError, match='runner identity changed'):
        _align(horse, 'HK_2024_K200')


def test_fallback_mixed_date_formats_do_not_promote_future_start():
    horse = {"_data": {"prev_distance": 1600, "hk_history": [
        {"date": "2024-01-28", "distance": 1600},
        {"date": "2024/01/07", "distance": 1200},
        {"date": "2023-12-10", "distance": 1400},
    ]}}
    orch._filter_fallback_history(horse, date(2023, 12, 26))
    assert horse["_data"]["prev_distance"] == 1400
    assert len(horse["_data"]["hk_history"]) == 1
    orch._filter_fallback_history(horse, date(2023, 12, 26))
    assert horse["_data"]["prev_distance"] == 1400


@pytest.mark.parametrize("context", [
    {"venue": "ST", "track": "All Weather"},
    {"venue": "沙田全天候"},
])
def test_all_weather_context_is_not_turf(context):
    assert surface_move.today_surface(context) == "泥地"

@pytest.mark.parametrize('future', ['20240107', ' 2024-01-07', '2024/01/07'])
def test_fallback_future_formats_cannot_become_previous_distance(future):
    horse = {'_data': {'prev_distance': 1600, 'hk_history': [
        {'date': '2024-01-28', 'distance': 1600},
        {'date': future, 'distance': 1200},
        {'date': '2023-12-10', 'distance': 1400},
    ]}}
    for _ in range(2):
        orch._filter_fallback_history(horse, date(2023, 12, 26))
        assert horse['_data']['prev_distance'] == 1400
        assert len(horse['_data']['hk_history']) == 1

@pytest.mark.parametrize('venue', ['沙田 AWT', '沙田全天候'])
def test_embedded_all_weather_remains_consistent(venue):
    ctx = {'venue': canonical_venue(venue), 'distance': '1200m'}
    assert surface_move.today_surface(ctx) == '泥地'
    assert draw_style.group(ctx) == 'AWTS'
    assert not RacingEngine({}, ctx)._is_sha_tin_turf_context()

def test_shape_cap_rebuilds_real_explanation_and_adjustment():
    horse = {'horse_name': '測試', 'barrier': '12', '_data': {}}
    ctx = {'venue': '沙田', 'distance': '1200m', 'race_date': '2023-12-26'}
    auto = RacingEngine(horse, ctx).analyze_horse()
    auto['matrix_scores']['race_shape'] = 30.0
    auto['matrix_reasoning']['race_shape']['text'] = RacingEngine(horse, ctx)._describe_race_shape_matrix(
        scoring.to_dimension_display('race_shape', 30), auto['feature_scores'], '')
    horses = _capped_field()
    horses['1'] = dict(horse, python_auto=auto)
    orch.HKJCAutoOrchestrator._apply_mainline_shape_robustness(horses)
    reasoning = auto['matrix_reasoning']['race_shape']
    assert f"{reasoning['score']:.0f}分" in reasoning['text']
    assert '矩陣後調整' in reasoning['adjustment']

def test_unknown_date_cannot_be_promoted_after_future_row_is_dropped():
    horse = {'_data': {'prev_distance': 1600, 'hk_history': [
        {'date': '2024-01-28', 'distance': 1600},
        {'date': '', 'distance': 1200},
        {'date': '2023-12-10', 'distance': 1400},
    ]}}
    orch._filter_fallback_history(horse, date(2023, 12, 26))
    assert horse['_data']['prev_distance'] == 1400

@pytest.mark.parametrize('unknown', ['20240107T120000', '07-01-2024', '2024.01.07', ''])
def test_future_unparsed_history_cannot_become_previous_surface(unknown):
    horse = {'_data': {'hk_history': [
        {'date': '2024-01-28', 'surface': '田草', 'distance': 1600},
        {'date': unknown, 'surface': '谷草', 'distance': 1200},
        {'date': '2023-12-10', 'surface': '田草', 'distance': 1400}]}}
    orch._filter_fallback_history(horse, date(2023, 12, 26))
    assert not surface_move.flags(horse, '田草')['hv_to_st']
    assert horse['_data']['prev_distance'] == 1400


def test_compact_future_foreign_row_cannot_enter_form():
    rows = [{'date': '2024-01-28', 'rank': '5/12'},
            {'date': '20240107', 'rank': '1/12'},
            {'date': '2023-12-10', 'rank': '5/12'}]
    field = {'1': _local_with_overseas(rows)}
    foreign_shadow.truncate_foreign_overseas_rows(field, '2023-12-26')
    assert field['1']['_data']['pdf_overseas_races'] == rows[-1:]


def test_shape_cap_refreshes_summary_table():
    horse = {'horse_name': '測試', 'barrier': '12', '_data': {}}
    ctx = {'venue': '沙田', 'distance': '1200m', 'race_date': '2023-12-26'}
    auto = RacingEngine(horse, ctx).analyze_horse()
    horses = _capped_field()
    horses['1'] = dict(horse, python_auto=auto)
    auto['matrix_scores']['race_shape'] = 30.0
    orch.HKJCAutoOrchestrator._apply_mainline_shape_robustness(horses)
    orch._refresh_grade_transparency(horses)
    row = next(r for r in auto['grade_transparency']['rows'] if r['key'] == 'race_shape')
    line = next(line for line in auto['grade_transparency']['summary'].splitlines() if line.startswith('| 檔位與走位 |'))
    assert f"| {row['score']:.1f} |" in line
    assert f"最終原始分 = {auto['ability_score_raw']:.2f} 分" in auto["grade_transparency"]["summary"]


def test_audit_measure_refuses_unsafe_replay(monkeypatch, tmp_path):
    import hkjc_audit_20261226_measure as measure
    monkeypatch.setattr(sys, "argv", ["measure", "--root", str(tmp_path)])
    with pytest.raises(RuntimeError, match='未隔離'):
        measure.main()

@pytest.mark.parametrize('bad', ['20240107T120000', '07-01-2024', '2024.01.07', ''])
def test_fallback_unknown_without_other_future_is_excluded(bad):
    horse = {'_data': {'prev_distance': 1200, 'hk_history': [
        {'date': bad, 'surface': '谷草', 'distance': 1200},
        {'date': '2023-12-10', 'surface': '田草', 'distance': 1400}]}}
    orch._filter_fallback_history(horse, date(2023, 12, 26))
    assert horse['_data']['prev_distance'] == 1400
    assert len(horse['_data']['hk_history']) == 1

@pytest.mark.parametrize('bad', ['20240107T120000', '07-01-2024', '2024.01.07'])
def test_local_foreign_unknown_dates_excluded(bad):
    rows = [{'date': bad, 'rank': '1/12'}, {'date': '2023-12-10', 'rank': '5/12'}]
    field = {'1': _local_with_overseas(rows)}
    foreign_shadow.truncate_foreign_overseas_rows(field, '2023-12-26')
    assert field['1']['_data']['pdf_overseas_races'] == rows[-1:]

@pytest.mark.parametrize('name', ['Sha Tin Racecourse', 'Sha Tin Turf'])
def test_shatin_extended_names(name):
    from hkjc_racing_engine.venue_names import canonical_venue
    assert canonical_venue(name) == '沙田'

def test_summary_refresh_recomputes_display_grade_and_weights():
    horse = {'horse_name': '測試', 'barrier': '12', '_data': {}}
    auto = RacingEngine(horse, {'venue': '沙田', 'distance': '1200m'}).analyze_horse()
    auto['matrix_scores']['race_shape'] = 30.0
    row = next(r for r in auto['grade_transparency']['rows'] if r['key'] == 'race_shape')
    row['weight'] = 0.2451
    orch._refresh_grade_transparency({'1': dict(horse, python_auto=auto)})
    tr = auto['grade_transparency']
    assert f"換算顯示尺 = {auto['ability_score']:.2f} 分 → 評級 [{auto['grade']}]" in tr['summary']
    line = next(line for line in tr['summary'].splitlines() if line.startswith('| 檔位與走位 |'))
    assert '24.5%' in line

@pytest.mark.parametrize('value', ['26/12/2023', '2023-12-26T15:00:00+08:00'])
def test_meeting_date_formats_and_missing_fail_closed(value):
    assert orch._meeting_date_for_logic(Path('replay/Race_1_Logic.json'), {'race_date': value}) == date(2023, 12, 26)
    with pytest.raises(ValueError):
        orch._meeting_date_for_logic(Path('replay/Race_1_Logic.json'), {'race_date': 'unknown'})

@pytest.mark.parametrize('bad', ['20240107T120000Z', '2024年1月7日'])
def test_unparseable_overseas_never_enters_window(bad):
    rows = [{'date': bad, 'rank': '1'}, {'date': '2023-12-10', 'rank': '5'}]
    assert foreign_shadow._drop_same_day_and_future(rows, '2023-12-26') == rows[1:]

@pytest.mark.parametrize('name', ['Sha Tin AWT', 'Sha Tin All Weather'])
def test_english_awt_survives_normalisation(name):
    assert surface_move.today_surface({'venue': canonical_venue(name)}) == '泥地'

def test_summary_uses_engine_grade_and_zero_weight():
    horse = {'horse_name': '測試', 'barrier': '12', '_data': {}}
    auto = RacingEngine(horse, {'venue': '沙田', 'distance': '1200m'}).analyze_horse()
    auto['ability_score'], auto['grade'] = 67.98, 'B-'
    row = next(r for r in auto['grade_transparency']['rows'] if not r.get('retired'))
    row['weight'] = 0.0
    orch._refresh_grade_transparency({'1': dict(horse, python_auto=auto)})
    summary = auto['grade_transparency']['summary']
    assert '67.98 分 → 評級 [B-]' in summary
    line = next(line for line in summary.splitlines() if line.startswith('| ' + row['label'] + ' |'))
    assert '0.0%' in line

@pytest.mark.parametrize('bad', ['231126', '202312', '2023123', '2023-11-26garbage'])
def test_incomplete_dates_fail_closed(bad):
    assert foreign_shadow._parse_race_date(bad) is None
    with pytest.raises(ValueError):
        orch._meeting_date_for_logic(Path('replay/Race_1_Logic.json'), {'race_date': bad})
    rows = [{'date': '2023-11-25'}, {'date': bad}, {'date': '2023-11-26'}, {'date': '2023-11-27'}]
    assert foreign_shadow.pre_race_rows(rows, '2023-11-26') == rows[:1]

@pytest.mark.parametrize('bad', ['202312', '2023123', '2023-12-27junk'])
def test_malformed_foreign_result_does_not_change_scoring(bad):
    ctx = {'distance': '2000m', 'race_date': '2023-11-26', 'venue': '沙田'}
    past = [{'date': '2023-10-15', 'rank': '4/12', 'class_level': 'G3', 'distance': '2000', 'margin': '2'}]
    extra = {'date': bad, 'rank': '1/12', 'class_level': 'G1', 'distance': '2000', 'margin': '0'}
    results = []
    for rows in (past, past + [extra]):
        field = {'1': _local_with_overseas(rows)}
        for _ in range(2):
            foreign_shadow.truncate_foreign_overseas_rows(field, ctx['race_date'])
        assert field['1']['_data']['pdf_overseas_races'] == past
        results.append(RacingEngine(field['1'], ctx).analyze_horse())
    assert results[0]['feature_scores'] == results[1]['feature_scores']
    assert results[0]['ability_score_raw'] == results[1]['ability_score_raw']


def test_hong_kong_timestamp_boundary_and_pdf_dates():
    assert foreign_shadow._parse_race_date('2023-11-23T00:30:00+11:00') == date(2023, 11, 22)
    assert foreign_shadow._parse_race_date('2023-11-21T16:00:00Z') == date(2023, 11, 22)
    assert foreign_shadow._parse_race_date('20/7/2024') == date(2024, 7, 20)
    rows = [{'date': '20/7/2024'}, {'date': '2023-11-21T16:00:00Z'}]
    assert foreign_shadow.pre_race_rows(rows, '2023-11-22') == []
    assert len(foreign_shadow.pre_race_rows(rows, '2024-07-31')) == 2


@pytest.mark.parametrize('extra_date', ['2023-11-21T16:00:00Z', '2023-11-23T00:30:00+11:00'])
def test_hong_kong_same_day_timestamp_does_not_change_score(extra_date):
    ctx = {'distance': '2000m', 'race_date': '2023-11-22', 'venue': '沙田'}
    past = [{'date': '15/10/2023', 'rank': '4/12', 'class_level': 'G3', 'distance': '2000', 'margin': '2'}]
    extra = {'date': extra_date, 'rank': '1/12', 'class_level': 'G1', 'distance': '2000', 'margin': '0'}
    results = []
    for rows in (past, past + [extra]):
        field = {'1': _local_with_overseas(rows)}
        for _ in range(2):
            foreign_shadow.truncate_foreign_overseas_rows(field, ctx['race_date'])
        assert field['1']['_data']['pdf_overseas_races'] == past
        results.append(RacingEngine(field['1'], ctx).analyze_horse())
    assert results[0]['feature_scores'] == results[1]['feature_scores']
    assert results[0]['ability_score_raw'] == results[1]['ability_score_raw']

@pytest.mark.parametrize('extra', [None, '2023-11-22', '2023-11-23', 'bad date', '99/99/9999'])
def test_fallback_clean_history_future_append_full_score_invariant(extra):
    horse = _local_with_overseas([])
    horse['_data']['hk_history'] = [{'date': '2023-11-01', 'distance': 1200, 'surface': '谷草'}]
    if extra:
        horse['_data']['hk_history'].insert(0, {'date': extra, 'distance': 2000, 'surface': '田草'})
    orch._enrich_profile_history({'1': horse}, as_of_date=date(2023, 11, 22), reader=lambda _: {})
    clean = _local_with_overseas([])
    clean['_data']['hk_history'] = [{'date': '2023-11-01', 'distance': 1200, 'surface': '谷草'}]
    orch._enrich_profile_history({'1': clean}, as_of_date=date(2023, 11, 22), reader=lambda _: {})
    ctx = {'distance': '1650m', 'race_date': '2023-11-22', 'venue': '跑馬地'}
    assert horse['_data']['prev_distance'] == 1200
    assert RacingEngine(horse, ctx).analyze_horse() == RacingEngine(clean, ctx).analyze_horse()
    orch._filter_fallback_history(horse, date(2023, 11, 22))
    assert horse['_data']['prev_distance'] == 1200


def test_fallback_missing_history_clears_unverified_distance():
    horse = {'_data': {'prev_distance': 1200}}
    orch._filter_fallback_history(horse, date(2023, 11, 22))
    assert 'prev_distance' not in horse['_data']


def test_profile_replaces_fallback_only_with_valid_prior_start():
    horse = {'hkjc_horse_id': 'HK_2024_A001', '_data': {
        'hk_history': [{'date': '2023-11-01', 'distance': 1200, 'surface': '谷草'}]}}
    withdrawn = {'date': '2023-11-10', 'distance': 1400, 'venue_track': '沙田', 'placing_raw': 'WV'}
    valid = {'date': '2023-11-11', 'distance': 1600, 'venue_track': '沙田', 'placing': 2}
    for _ in range(2):
        orch._enrich_profile_history({'1': horse}, as_of_date=date(2023, 11, 22),
                                     reader=lambda _: {'entries': [withdrawn]})
        assert horse['_data']['prev_distance'] == 1200
    orch._enrich_profile_history({'1': horse}, as_of_date=date(2023, 11, 22),
                                 reader=lambda _: {'entries': [withdrawn, valid]})
    assert horse['_data']['prev_distance'] == 1600
    assert horse['_data']['hk_history'][0]['date'] == '2023-11-11'


def test_mixed_sha_tin_all_weather_keeps_surface():
    venue = canonical_venue('Sha Tin 全天候')
    assert venue == '沙田全天候'
    assert surface_move.today_surface({'venue': venue, 'distance': '1200m'}) == '泥地'

@pytest.mark.parametrize('reader', [lambda _: {}, lambda _: {'entries': [{'date': '2023-11-22'}]},
                                    lambda _: 1 / 0])
def test_fallback_display_history_excludes_unverified_rows_and_summaries(reader):
    prior = {'date': '01/11/2023', 'race_date_full': '2023/11/01', 'placing_raw': '2'}
    horse = {'hkjc_horse_id': 'HK_2024_A001', '_data': {
        'profile_runs': [prior, {'date': '22/11/2023'}, {'date': '23/11/2023'},
                         {'date': 'bad date'}, {'date': '01/11/2023', 'race_date_full': '2023/11/23'}],
        'class_perf_3s': '第五班 平均1.0名（1場）', 'rating_high_3s': 61,
        'rating_low_3s': 61, 'rating_season_start': 61}}
    for _ in range(2):
        orch._enrich_profile_history({'1': horse}, as_of_date=date(2023, 11, 22), reader=reader)
        assert horse['_data']['profile_runs'] == [prior]
        assert not any(k in horse['_data'] for k in ('class_perf_3s', 'rating_high_3s',
                                                       'rating_low_3s', 'rating_season_start'))


@pytest.mark.parametrize('placing', [1, 10])
def test_new_profile_conflicting_dates_cannot_change_full_score(placing):
    valid = {'date': '01/11/2023', 'race_date_full': '2023/11/01',
             'distance': 1200, 'venue_track': '跑馬地', 'placing': 2}
    bad = {'date': '2023/11/01', 'race_date_full': '2023/11/23',
           'distance': 1650, 'venue_track': '沙田', 'placing': placing, 'rating': 90}
    results = []
    for entries in ([valid], [bad, valid]):
        horse = _local_with_overseas([])
        horse['hkjc_horse_id'] = 'HK_2024_K301'
        for _ in range(2):
            orch._enrich_profile_history({'1': horse}, as_of_date=date(2023, 11, 22),
                                         reader=lambda _: {'entries': entries})
        assert len(horse['_data']['profile_runs']) == 1
        results.append(RacingEngine(horse, {'distance': '1650m', 'race_date': '2023-11-22',
                                           'venue': '跑馬地'}).analyze_horse())
    assert results[0] == results[1]


@pytest.mark.parametrize('venue', ['沙田全天候', '沙田 AWT'])
def test_all_weather_track_label_has_one_surface_name(venue):
    assert _track_label({'venue': venue}) == '沙田全天候跑道'


@pytest.mark.parametrize(('row', 'expected'), [
    ({'date': '01/11/2023', 'race_date_full': '2023/11/01'}, True),
    ({'date': '2023/11/01'}, True),
    ({}, False),
    ({'date': '01/11/2023', 'race_date_full': 'bad'}, False),
    ({'date': '01/11/2023', 'race_date_full': '2023/11/23'}, False),
    ({'date': '2023/11/22'}, False),
    ({'date': '2023/11/23'}, False),
])
def test_profile_date_confirmation(row, expected):
    assert orch._confirmed_prior_profile_row(row, date(2023, 11, 22)) is expected
