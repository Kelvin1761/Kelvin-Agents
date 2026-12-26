"""HKJC 預計跑法 label：直接讀引擎嘅 python_auto.run_style（Wong Choi 唯一跑法標準，Kelvin 2026-11-16）。"""
import json
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))
ENGINE = BACKEND.parents[1] / ".agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts"
if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

from hkjc_racing_engine import run_style as engine  # noqa: E402
from services.hkjc_insights import run_style as live_run_style  # noqa: E402
from services.parser_hkjc import parse_hkjc_analysis  # noqa: E402

OUTLOOK = {"label": "後上", "code": "B", "habit": 0.607, "consistency": "多變", "same": 2, "hit_rate": 52.0,
           "runs": [{"date": "2026-10-19", "frac": 0.583, "style": "守中"}, {"date": "2026-02-19", "frac": 0.786, "style": "後上"}]}


def test_live_insights_use_the_engine_standard():
    names = {"front": "放頭", "middle": "守中", "back": "後上"}
    for field in range(5, 15):
        for first in range(1, field + 1):
            assert names[live_run_style(first, field)] == engine.classify(engine.fraction(first, field))
    assert live_run_style(None, 12) is None


def _race(tmp_path: Path, horses: dict) -> Path:
    analysis = tmp_path / "Race_1_Auto_Analysis.md"
    analysis.write_text(
        "## 第1場\n\n**【No.1】 馬甲** | 騎師:潘頓 | 練馬師:蔡約翰 | 負磅:126 | 檔位:2\n\n"
        "#### 🧮 7D 評分矩陣逐項拆解\n\n內容。\n\n---\n\n"
        "**【No.2】 馬2** | 騎師:田泰安 | 練馬師:告東尼 | 負磅:124 | 檔位:5\n\n"
        "#### 🧮 7D 評分矩陣逐項拆解\n\n內容。\n",
        encoding="utf-8")
    (tmp_path / "Race_1_Logic.json").write_text(json.dumps({"horses": horses}, ensure_ascii=False), encoding="utf-8")
    return analysis


def test_parser_reads_engine_run_style(tmp_path: Path):
    analysis = _race(tmp_path, {"1": {"horse_name": "馬甲", "python_auto": {"run_style": OUTLOOK}},
                                "2": {"horse_name": "馬2", "python_auto": {"run_style": None},
                                      "_data": {"position_window": "第1仗(01/10/2026 沙田 1200): 沿途位=1-1-1 | "
                                                                   "第2仗(01/09/2026 沙田 1200): 沿途位=1-1-1"}}})
    race = parse_hkjc_analysis(str(analysis))
    by_no = {h.horse_number: h for h in race.horses}
    assert by_no[1].run_style_outlook == OUTLOOK
    # 冇引擎跑法（舊 Logic）→ 唔出 label，唔准退返用另一套計法
    assert by_no[2].run_style_outlook is None


def test_prerace_odds_use_last_snapshot_still_selling(tmp_path: Path):
    """Kelvin 2026-11-17：排名表顯示開跑前最後一個賠率（純參考，唔入評分）。"""
    from services.parser_hkjc import _load_prerace_odds
    snaps = [{"captured_at": "2026-11-18T18:00:00+08:00", "races": {"3": {"pre_race": True, "runners": {"8": {"win": 3.1, "place": 1.4}}}}},
             {"captured_at": "2026-11-18T19:30:00+08:00", "races": {"3": {"pre_race": True, "runners": {"8": {"win": 2.8, "place": 1.3}}}}},
             {"captured_at": "2026-11-18T19:45:00+08:00", "races": {"3": {"pre_race": False, "runners": {"8": {"win": 2.5, "place": 1.2}}}}}]
    (tmp_path / "HKJC_Odds_History.json").write_text(json.dumps({"snapshots": snaps}), encoding="utf-8")
    odds, at = _load_prerace_odds(tmp_path / "Race_3_Auto_Analysis.md", 3)
    assert odds == {8: (2.8, 1.3)} and at.startswith("2026-11-18T19:30")
    assert _load_prerace_odds(tmp_path / "Race_3_Auto_Analysis.md", 4) == ({}, None)


def test_parser_attaches_logic_summary_without_csv(tmp_path: Path):
    summary = {"plus": [{"label": "騎練訊號", "impact": 4.5, "why": "組合表現"}]}
    guest = {"low_record": True, "class": "strong"}
    analysis = _race(tmp_path, {"1": {"python_auto": {"summary": summary, "guest_jockey": guest}}})
    horse = parse_hkjc_analysis(str(analysis)).horses[0]
    assert horse.analysis_summary["plus"] == summary["plus"]
    assert horse.guest_jockey == guest


def test_no_csv_rankings_match_origin_main(tmp_path: Path):
    """Compare the same synthetic snapshot with the origin parser, horse by horse."""
    import subprocess
    import types

    analysis = _race(tmp_path, {
        "1": {"python_auto": {"summary": {"plus": [{"label": "訊號"}]}, "guest_jockey": {"low_record": True}}},
        "2": {"python_auto": {"summary": {"plus": [{"label": "訊號"}]}}},
        "3": {"python_auto": {"guest_jockey": {"low_record": True}}},
    })
    text = analysis.read_text(encoding="utf-8")
    text = text.replace("## 第1場\n", "## 第1場\n[第一部分]\n| 排名 | 馬號 | 馬名 | 綜合戰力分 | Grade | 信心 | 風險 |\n| --- | --- | --- | --- | --- | --- | --- |\n| 1 | 2 | 馬2 | 75.9 | A | 70 | 20 |\n| 2 | 1 | 馬甲 | 71.4 | B | 65 | 25 |\n[第二部分]\n")
    analysis.write_text(text, encoding="utf-8")
    source = subprocess.check_output(["git", "show", "origin/main:Horse_Racing_Dashboard/backend/services/parser_hkjc.py"], text=True)
    original = types.ModuleType("origin_parser_hkjc")
    exec(compile(source, "origin_parser_hkjc.py", "exec"), original.__dict__)
    before = original.parse_hkjc_analysis(str(analysis)).model_dump(mode="json")
    after = parse_hkjc_analysis(str(analysis)).model_dump(mode="json")
    def projection(race):
        return {"horses": {h["horse_number"]: (h["rank"], h["ability_score"], h["final_grade"]) for h in race["horses"]},
                "top_picks": [(h["horse_number"], h["rank"], h["grade"]) for h in race["top_picks"]],
                "battlefield_overview": race["battlefield_overview"]}
    assert projection(before) == projection(after)
    assert projection(after)["top_picks"] == [(2, 1, "A"), (1, 2, "B")]
    def ranking_rows(race):
        rows = [line.strip("| ").split("|") for line in race["battlefield_overview"].splitlines() if line.startswith("|")]
        return {int(c[1]): (int(c[0]), float(c[3]), c[4].strip()) for c in rows if c[0].strip().isdigit()}
    assert ranking_rows(before) == ranking_rows(after) == {2: (1, 75.9, "A"), 1: (2, 71.4, "B") }
    assert all(h["analysis_summary"] for h in after["horses"])
    assert len(after["horses"]) == 2


def test_malformed_csv_does_not_break_logic_fallback(tmp_path):
    analysis = _race(tmp_path, {"1": {"python_auto": {"official_ranking_score": 72}}})
    (tmp_path / "Race_1_Auto_Scoring.csv").write_text("horse_number,rank\n1,1,extra\n", encoding="utf-8")
    race = parse_hkjc_analysis(str(analysis))
    assert race.horses[0].official_ranking_score == 72


def test_missing_score_does_not_trigger_rich_ranking():
    import subprocess
    template = (BACKEND.parent / 'static_template.html').read_text(encoding='utf-8')
    start = template.index('  const richRanking = analysis && horses.some(')
    line = template[start:template.index('\n', start)]
    js = "const analysis = {}; let horses = [{analysis_summary: {}, ability_score: null}];\n" + line + "\nconsole.log(Boolean(richRanking));"
    assert subprocess.check_output(['node', '-e', js], text=True).strip() == 'false'


def test_no_csv_rejects_contradictory_logic_horse_name(tmp_path):
    analysis = _race(tmp_path, {"1": {"horse_name": "另一匹", "python_auto": {"official_ranking_score": 72, "summary": {"plus": [{"label": "訊號"}]}}}})
    horse = parse_hkjc_analysis(str(analysis)).horses[0]
    assert horse.official_ranking_score is None
    assert horse.analysis_summary is None


def test_nonfinite_csv_distance_does_not_abort_logic(tmp_path):
    analysis = _race(tmp_path, {"1": {"horse_name": "馬甲", "python_auto": {"official_ranking_score": 72}}})
    csv = tmp_path / "Race_1_Auto_Scoring.csv"
    for value in ("NaN", "inf", "-inf"):
        csv.write_text(f"horse_number,same_distance_starts\n1,{value}\n", encoding="utf-8")
        assert parse_hkjc_analysis(str(analysis)).horses[0].official_ranking_score == 72


def test_future_dated_odds_snapshot_is_ignored(tmp_path):
    from services.parser_hkjc import _load_prerace_odds
    snaps = [{'captured_at': at, 'races': {'1': {'pre_race': True, 'runners': {'1': {'win': price}}}}}
             for at, price in [('2026-01-02T12:00:00+08:00', 2), ('2099-01-01T12:00:00+08:00', 9)]]
    (tmp_path / 'HKJC_Odds_History.json').write_text(json.dumps({'snapshots': snaps}), encoding='utf-8')
    odds, at = _load_prerace_odds(tmp_path / 'Race_1_Auto_Analysis.md', 1)
    assert odds[1][0] == 2 and at.startswith('2026-01-02')
