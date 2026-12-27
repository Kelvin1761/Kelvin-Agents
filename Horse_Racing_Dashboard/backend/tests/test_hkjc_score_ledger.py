import csv
import json
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from services.parser_hkjc import parse_hkjc_analysis


def test_hkjc_parser_carries_full_score_ledger(tmp_path: Path) -> None:
    analysis = tmp_path / "Race_1_Auto_Analysis.md"
    analysis.write_text(
        """## 第1場

**【No.1】 馬甲** | 騎師:潘頓 | 練馬師:蔡約翰 | 負磅:126 | 檔位:2

#### 🧮 7D 評分矩陣逐項拆解

內容。

---

**【No.2】 馬乙** | 騎師:田泰安 | 練馬師:告東尼 | 負磅:124 | 檔位:5

#### 🧮 7D 評分矩陣逐項拆解

內容。
""",
        encoding="utf-8",
    )
    scoring = tmp_path / "Race_1_Auto_Scoring.csv"
    fields = [
        "race_number", "horse_number", "horse_name", "rank", "ability_score",
        "official_ranking_score", "ability_percentile", "distance_suitability_adjustment",
        "distance_suitability_signal", "same_distance_starts", "same_distance_places",
        "distance_score", "form_score", "matrix_stability", "matrixdisp_stability",
        "confidence_score", "risk_score", "grade", "model_pick_status",
    ]
    with scoring.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerow({
            "race_number": 1, "horse_number": 1, "horse_name": "馬甲", "rank": 1,
            "ability_score": 72.4, "official_ranking_score": 72.4,
            "ability_percentile": 100,
            "distance_suitability_adjustment": 0.43,
            "distance_suitability_signal": "same_distance_placed",
            "same_distance_starts": 6, "same_distance_places": 2,
            "distance_score": 72, "form_score": 68,
            "matrix_stability": 65, "matrixdisp_stability": 70,
            "confidence_score": 83, "risk_score": 70, "grade": "B+",
            "model_pick_status": "MODEL_TOP_PICK",
        })
        writer.writerow({
            "race_number": 1, "horse_number": 2, "horse_name": "馬乙", "rank": 2,
            "ability_score": 65, "confidence_score": 83, "risk_score": 60, "grade": "B",
        })

    logic = {
        "race_analysis": {"race_number": 1, "venue": "沙田"},
        "horses": {
            "1": {"horse_name": "馬甲", "python_auto": {
                "rank": 1, "ability_score": 72.4, "ability_score_raw": 66.2,
                "official_ranking_score": 72.4, "ability_percentile": 100,
                "feature_scores": {"form_score": 68, "distance_score": 72},
                "derived_feature_scores": {"same_distance_signal_score": 72},
                "matrix_scores": {"stability": 65},
                "matrix_scores_display": {"stability": 70},
                "distance_suitability_adjustment": {
                    "raw_adjustment": 0.43, "signal": "same_distance_placed",
                    "same_distance_starts": 6, "same_distance_places": 2,
                },
            }},
            "2": {"horse_name": "馬乙", "python_auto": {"rank": 2, "ability_score": 65}},
        },
    }
    (tmp_path / "Race_1_Logic.json").write_text(json.dumps(logic, ensure_ascii=False), encoding="utf-8")

    race = parse_hkjc_analysis(str(analysis))
    horse = next(item for item in race.horses if item.horse_number == 1)
    assert horse.ability_score == 72.4
    assert horse.official_ranking_score == 72.4
    assert horse.ability_percentile == 100
    assert horse.distance_score == 72
    assert horse.distance_suitability_adjustment == 0.43
    assert horse.same_distance_starts == 6
    assert horse.scoring_breakdown["matrix_display"]["stability"] == 70
    assert "complete_strength" not in horse.scoring_breakdown


def test_guest_jockey_logic_parser(tmp_path):
    import json
    from services.parser_hkjc import _load_logic_scoring_map
    analysis = tmp_path / 'Race_1_Auto_Analysis.md'
    guest = {'low_record': True, 'class': 'strong', 'rides_365': 8, 'past_rides': 10, 'top3_rate': 20.0}
    (tmp_path / 'Race_1_Logic.json').write_text(json.dumps({'horses': {'1': {'python_auto': {'ability_score': 60, 'guest_jockey': guest}}}}))
    assert _load_logic_scoring_map(analysis)[1]['guest_jockey'] == guest


def test_logic_score_survives_missing_csv_and_reparse(tmp_path):
    analysis = tmp_path / 'Race_1_Auto_Analysis.md'
    analysis.write_text('## 第1場\n\n**【No.1】 馬甲** | 騎師:潘頓 | 練馬師:蔡約翰 | 負磅:126 | 檔位:2\n\n#### 🧮 7D 評分矩陣逐項拆解\n\n內容。\n\n---\n\n**【No.2】 馬乙** | 騎師:田泰安 | 練馬師:告東尼 | 負磅:124 | 檔位:5\n\n#### 🧮 7D 評分矩陣逐項拆解\n\n內容。\n', encoding='utf-8')
    logic = tmp_path / 'Race_1_Logic.json'
    logic.write_text(json.dumps({'horses': {'1': {'python_auto': {
        'official_ranking_score': 72, 'feature_scores': {'distance_score': 68}}}}}))
    horse = parse_hkjc_analysis(str(analysis)).horses[0]
    assert horse.official_ranking_score == 72
    assert horse.distance_score == 68
    (tmp_path / 'Race_1_Auto_Scoring.csv').write_text('horse_number,rank\n2,1\n')
    horse = parse_hkjc_analysis(str(analysis)).horses[0]
    assert horse.official_ranking_score == 72


def test_unreadable_scoring_csv_warns(tmp_path, caplog):
    from services.parser_hkjc import _load_auto_scoring_map
    (tmp_path / 'Race_1_Auto_Scoring.csv').mkdir()
    assert _load_auto_scoring_map(tmp_path / 'Race_1_Auto_Analysis.md') == {}
    assert 'Failed to read HKJC scoring CSV' in caplog.text


def test_conflicting_scoring_identity_is_rejected(tmp_path):
    import pytest
    analysis = tmp_path / 'Race_1_Auto_Analysis.md'
    analysis.write_text('## 第1場\n\n**【No.1】 新星** | 騎師:潘頓 | 練馬師:蔡約翰 | 負磅:126 | 檔位:2\n\n內容。\n\n**【No.2】 馬乙** | 騎師:田泰安 | 練馬師:告東尼 | 負磅:124 | 檔位:5\n', encoding='utf-8')
    (tmp_path / 'Race_1_Auto_Scoring.csv').write_text(
        'horse_number,horse_name,rank,ability_score\n1,舊星,1,95\n', encoding='utf-8')
    with pytest.raises(ValueError, match='identity'):
        parse_hkjc_analysis(str(analysis))


def test_logic_identity_mismatch_rejected(tmp_path):
    import pytest
    analysis = tmp_path / 'Race_1_Auto_Analysis.md'
    analysis.write_text('## 第1場\n\n**【No.1】 新星** | 騎師:潘頓 | 練馬師:蔡約翰 | 負磅:126 | 檔位:2\n\n內容。\n\n---\n\n**【No.2】 馬乙** | 騎師:田泰安 | 練馬師:告東尼 | 負磅:124 | 檔位:5\n', encoding='utf-8')
    (tmp_path / 'Race_1_Logic.json').write_text(json.dumps({'horses': {'1': {'horse_name': '舊星', 'python_auto': {'official_ranking_score': 94}}}}, ensure_ascii=False), encoding='utf-8')
    with pytest.raises(ValueError, match='identity mismatch'):
        parse_hkjc_analysis(str(analysis))


def test_logic_picks_must_match_report(tmp_path):
    import pytest
    from types import SimpleNamespace
    from models.race import Region
    from services.meeting_detector import load_meeting_races
    analysis = tmp_path / 'Race_1_Auto_Analysis.md'
    analysis.write_text('## 第1場\n\n**【No.1】 新星** | 騎師:潘頓 | 練馬師:蔡約翰 | 負磅:126 | 檔位:2\n\n內容。\n\n---\n\n**【No.2】 馬乙** | 騎師:田泰安 | 練馬師:告東尼 | 負磅:124 | 檔位:5\n', encoding='utf-8')
    (tmp_path / 'Race_1_Logic.json').write_text(json.dumps({'horses': {'1': {'horse_name': '新星'}}, 'python_auto_verdict': {'top4': [{'horse_number': 8, 'horse_name': '不存在'}]}}, ensure_ascii=False), encoding='utf-8')
    meeting = SimpleNamespace(region=Region.HKJC, venue='沙田', folder_paths={'Kelvin': str(tmp_path)})
    with pytest.raises(ValueError, match='identity mismatch'):
        load_meeting_races(meeting)


def test_conflicting_logic_score_rejected_blank_legacy_name_allowed(tmp_path):
    import pytest
    analysis = tmp_path / 'Race_1_Auto_Analysis.md'
    analysis.write_text('## 第1場\n\n**【No.1】 新星** | 騎師:潘頓 | 練馬師:蔡約翰 | 負磅:126 | 檔位:2\n\n內容。\n\n---\n\n**【No.2】 馬乙** | 騎師:田泰安 | 練馬師:告東尼 | 負磅:124 | 檔位:5\n', encoding='utf-8')
    csv_path = tmp_path / 'Race_1_Auto_Scoring.csv'
    logic_path = tmp_path / 'Race_1_Logic.json'
    csv_path.write_text('horse_number,horse_name,rank,ability_score\n1,新星,1,72\n', encoding='utf-8')
    logic_path.write_text(json.dumps({'horses': {'01': {'horse_name': '新星', 'python_auto': {'rank': 2, 'ability_score': 94}}}}, ensure_ascii=False), encoding='utf-8')
    with pytest.raises(ValueError):
        parse_hkjc_analysis(str(analysis))
    logic_path.write_text(json.dumps({'horses': {'1': {'horse_name': '新星', 'python_auto': {'rank': 1, 'ability_score': 94}}}}, ensure_ascii=False), encoding='utf-8')
    with pytest.raises(ValueError, match='ability_score'):
        parse_hkjc_analysis(str(analysis))
    # 舊格式 Logic 冇 horse_name：分數一致就照讀，唔誤拒
    logic_path.write_text(json.dumps({'horses': {'1': {'python_auto': {'rank': 1, 'ability_score': 72}}}}), encoding='utf-8')
    assert parse_hkjc_analysis(str(analysis)).horses[0].ability_score == 72
    logic_path.write_text(json.dumps({'horses': {'1': {'horse_name': '新星', 'python_auto': {'rank': 1, 'ability_score': 72}}}}, ensure_ascii=False), encoding='utf-8')
    assert parse_hkjc_analysis(str(analysis)).horses[0].ability_score == 72
