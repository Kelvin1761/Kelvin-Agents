"""覆盤 AI 調查員單元測試（全部用合成暫存目錄＋注入 runner，唔會呼叫真實 Gemini 或讀真實資料）。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[1]))

import review_investigator as RI  # noqa: E402


@pytest.fixture(autouse=True)
def isolate_control_state(tmp_path, monkeypatch):
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path / "control"))


def _make_au_meeting(root: Path, name: str = "2026-11-26 Hawkesbury Race 1-1", *, extra_text: str = "") -> Path:
    meeting = root / name
    snap = meeting / "_prediction_snapshots" / "20261126T100000+1100-abc"
    snap.mkdir(parents=True)
    (snap / "manifest.json").write_text(json.dumps({"created_at": "2026-11-26T10:00:00+11:00"}), encoding="utf-8")
    (snap / "Race_1_Auto_Scoring.csv").write_text(
        "race_number,horse_number,horse_name,rank,ability_score\n"
        "1,3,TopHorse,1,70.0\n"
        "1,5,Ruptured,2,67.0\n",
        encoding="utf-8",
    )
    logic = {
        "horses": {
            "3": {
                "horse_number": 3,
                "horse_name": "TopHorse",
                "python_auto": {
                    "rank": 1,
                    "final_rank_score": 70.0,
                    "ability_score": 70.0,
                    "matrix_scores": {"form": 74.0, "track": 60.0},
                    "feature_scores": {"form_quality_score": 76.0, "track_score": 60.0},
                    "score_provenance": {"form_quality_score": "observed", "track_score": "missing_neutral"},
                    "feature_evidence_state": {"form_quality_score": "observed", "track_score": "missing"},
                    "reason_codes": ["strong_form"],
                    "risk_flags": [],
                },
            },
            "5": {
                "horse_number": 5,
                "horse_name": "Ruptured",
                "python_auto": {
                    "rank": 2,
                    "final_rank_score": 67.0,
                    "ability_score": 67.0,
                    "matrix_scores": {"form": 60.0, "jockey": 72.0},
                    "feature_scores": {"form_quality_score": 60.0, "jockey_score": 72.0},
                    "score_provenance": {"form_quality_score": "missing_neutral", "jockey_score": "observed"},
                    "feature_evidence_state": {"form_quality_score": "missing", "jockey_score": "observed"},
                    "reason_codes": [],
                    "risk_flags": ["form_missing"],
                },
            },
        }
    }
    (snap / "Race_1_Logic.json").write_text(json.dumps(logic, ensure_ascii=False), encoding="utf-8")
    (snap / "11-26 Race 1 Facts.md").write_text(
        "# RACE 1 — 1200m | BM64\n"
        "步速預判：前速偏快，檔位內欄有利。\n\n"
        "### 馬匹 #3 TopHorse (檔位 1) | 騎師: A Rider | 練馬師: A Trainer | 負重: 58kg\n"
        "- 近績穩定，上仗 1200m 勝出。\n"
        f"{extra_text}\n"
        "### 馬匹 #5 Ruptured (檔位 2) | 騎師: B Rider | 練馬師: B Trainer | 負重: 59kg\n"
        "- 上仗喺同程軟地造出快末段，只輸 0.4L。\n"
        "- 試閘輕鬆追上跑第二。\n",
        encoding="utf-8",
    )
    (snap / "11-26 Race 1 Formguide.md").write_text(
        "RACE 1 — 1200m | BM64\n"
        "Track: Good | Weather: Fine\n"
        "============================================================\n"
        "[3] TopHorse (1)\n"
        "4yo | Sire: Fastnet | Dam: Demo\n"
        "1st Up: 2:1-0-0 | Distance: 4:1-1-0\n\n"
        "[5] Ruptured (2)\n"
        "5yo | Sire: Zoustar | Dam: Demo2\n"
        "1st Up: 3:2-1-0 | Distance: 5:2-1-1\n",
        encoding="utf-8",
    )
    (meeting / "Race_Results_Reflector.md").write_text(
        "## Race 1\n"
        "1st: #5 Ruptured (1.2L) SP$2.10\n"
        "2nd: #3 TopHorse (1.2L) SP$4.20\n",
        encoding="utf-8",
    )
    return meeting


def _make_hkjc_meeting(root: Path, name: str = "2026-11-26_HappyValley") -> Path:
    meeting = root / name
    snap = meeting / "Prediction_Snapshots" / "20261126T170000+0800-xyz"
    snap.mkdir(parents=True)
    (meeting / "2026-11-26 Race 1 排位表.md").write_text(
        "# Race 1\n開跑時間: 19:15\n",
        encoding="utf-8",
    )
    (snap / "manifest.json").write_text(json.dumps({"created_at": "2026-11-26T17:00:00+08:00"}), encoding="utf-8")
    (snap / "Race_1_Auto_Scoring.csv").write_text(
        "race_number,horse_number,horse_name,rank,ability_score\n"
        "1,2,高瞻遠矚,1,68.5\n"
        "1,4,豪邁先登,2,66.2\n",
        encoding="utf-8",
    )
    logic = {
        "horses": {
            "2": {
                "horse_number": 2,
                "horse_name": "高瞻遠矚",
                "python_auto": {
                    "rank": 1,
                    "ability_score_raw": 68.5,
                    "ability_score": 68.5,
                    "official_ranking_score": 68.5,
                    "matrix_scores": {"recent_form": 70.0},
                    "feature_scores": {"recent_form_score": 70.0},
                    "derived_feature_scores": {"trackwork_trend_score": 62.0},
                    "score_provenance": {"recent_form_score": "observed"},
                    "reason_codes": [],
                    "risk_flags": [],
                },
            },
            "4": {
                "horse_number": 4,
                "horse_name": "豪邁先登",
                "python_auto": {
                    "rank": 2,
                    "ability_score_raw": 66.2,
                    "ability_score": 66.2,
                    "official_ranking_score": 66.2,
                    "matrix_scores": {"recent_form": 60.0},
                    "feature_scores": {"recent_form_score": 60.0},
                    "derived_feature_scores": {"trackwork_trend_score": 64.0},
                    "score_provenance": {"recent_form_score": "missing_neutral"},
                    "reason_codes": ["debut_or_thin"],
                    "risk_flags": [],
                },
            },
        }
    }
    (snap / "Race_1_Logic.json").write_text(json.dumps(logic, ensure_ascii=False), encoding="utf-8")
    (snap / "11-26 Race 1 Facts.md").write_text(
        "# Race 1 沙田/跑馬地 1200m\n"
        "形勢分析：預計步速正常。\n\n"
        "### 馬號 2 — 高瞻遠矚 | 騎師: 潘頓 | 練馬師: 蔡約翰 | 負磅: 126 | 檔位: 4\n"
        "- 近三仗兩次入位。\n\n"
        "### 馬號 4 — 豪邁先登 | 騎師: 布文 | 練馬師: 呂健威 | 負磅: 124 | 檔位: 1\n"
        "- 上仗直路受阻仍追近第四。\n",
        encoding="utf-8",
    )
    (meeting / "2026-11-26 Race 1 晨操.md").write_text(
        "# 晨操資料 — Race 1\n"
        "數據範圍: 近 21 日\n\n"
        "### 馬號 2 — 高瞻遠矚 | 騎師: 潘頓 | 練馬師: 蔡約翰\n"
        "- 近21日: 快操 3、試閘 0\n\n"
        "### 馬號 4 — 豪邁先登 | 騎師: 布文 | 練馬師: 呂健威\n"
        "- 近21日: 快操 5、試閘 1、操練加強\n",
        encoding="utf-8",
    )
    (meeting / "2026-11-26_HappyValley_全日賽果.json").write_text(
        json.dumps(
            {
                "1": {
                    "race_no": 1,
                    "venue": "跑馬地",
                    "incident_report": "1 4 豪邁先登 (J104) 勝出。 4 2 高瞻遠矚 (H202) 末段受擠迫勒避。",
                    "results": [
                        {"pos": "1", "horse_no": "4", "horse_name": "豪邁先登 (J104)", "lbw": "-", "win_odds": "2.3", "finish_time": "1.09.50"},
                        {"pos": "4", "horse_no": "2", "horse_name": "高瞻遠矚 (H202)", "lbw": "2-1/4", "win_odds": "5.6", "finish_time": "1.09.88"},
                    ],
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return meeting


AU_CASE = {"meeting": "2026-11-26 Hawkesbury Race 1-1", "race": 1,
           "top_pick": {"no": 3, "name": "TopHorse", "rank": 1, "sp": 4.2, "pos": 2, "score": 70.0},
           "winner": {"no": 5, "name": "Ruptured", "rank": 2, "sp": 2.1, "pos": 1, "score": 67.0},
           "total_gap": 3.0, "top_reasons": [{"label": "近績質素分", "contribution": 4.8, "top_value": 76, "win_value": 60}],
           "against": [{"label": "騎師分", "contribution": -1.8}]}
HK_CASE = {"meeting": "2026-11-26_HappyValley", "race": 1,
           "top_pick": {"no": 2, "name": "高瞻遠矚", "rank": 1, "sp": 5.6, "pos": 4},
           "winner": {"no": 4, "name": "豪邁先登", "rank": 2, "sp": 2.3, "pos": 1}, "total_gap": 2.3}


def test_pre_packet_has_no_result_details_and_has_manifest(tmp_path):
    """賽前封包：只有快照入面嘅賽前資料；CASE 冇 SP／名次（防後見之明）；有檔案白名單；AU 冇賽後階段。"""
    m = _make_au_meeting(tmp_path / "au")
    pkt = RI.build_packet(AU_CASE, "au", m, tmp_path / "pkt", kind="a")
    pre = pkt / "pre"
    case = json.loads((pre / "CASE.json").read_text(encoding="utf-8"))
    text = json.dumps(case, ensure_ascii=False)
    assert "4.2" not in text and "2.1" not in text and '"pos"' not in text and '"sp"' not in text
    assert case["ranked_higher"]["no"] == 3 and case["ranked_lower"]["no"] == 5 and "大熱" in case["framing"]
    assert "步速預判" in (pre / "PRE_race.md").read_text(encoding="utf-8")
    h5 = (pre / "PRE_horse_5.md").read_text(encoding="utf-8")
    assert "### 馬匹 #5 Ruptured" in h5 and "1st Up: 3:2-1-0" in h5 and "TopHorse" not in h5
    manifest = set((pre / RI.MANIFEST).read_text(encoding="utf-8").split())
    assert {"CASE.json", "PRE_horse_5.md", "PRE_model_5.json"} <= manifest
    assert not (pkt / "post").exists()                      # AU 冇競賽報告 → 冇賽後階段


def test_au_packet_distinguishes_logic_going_from_speed_map_unknown(tmp_path):
    m = _make_au_meeting(tmp_path / "au")
    snap = next((m / "_prediction_snapshots").iterdir())
    path = snap / "Race_1_Logic.json"
    logic = json.loads(path.read_text(encoding="utf-8"))
    logic["race_analysis"] = {"prize": 27000, "meeting_intelligence": {"going": "Good 4"}, "speed_map": {"going": ""}}
    path.write_text(json.dumps(logic), encoding="utf-8")
    facts = snap / "11-26 Race 1 Facts.md"
    facts.write_text(facts.read_text(encoding="utf-8").replace("步速預判", "- **going:** 未知\n步速預判"), encoding="utf-8")
    pkt = RI.build_packet(AU_CASE, "au", m, tmp_path / "pkt")
    text = (pkt / "pre" / "PRE_race.md").read_text(encoding="utf-8")
    assert "場地分 Logic 地況輸入：Good 4" in text
    assert "**going:** 未知" in text
    assert "今場獎金：27000" in text
    # 逐場更新只喺覆盤 md 另列：就算已核實兼有變化，都唔開 AU 賽後 AI 階段（唔會每個案多叫一次 AI）
    change = {"no": 3, "before": {"name": "X", "jockey": None}, "after": {"name": "X", "jockey": "J"}, "status": "更新"}
    for update in (dict(baseline=snap.name, status="已核實", update="u", changes=[change]),
                   dict(baseline=snap.name, status="未有可核實嘅逐場更新")):
        RI.build_packet(dict(AU_CASE, race_update=update), "au", m, pkt)
        assert not (pkt / "post").exists()


def test_seal_date_uses_sydney_calendar():
    from datetime import datetime, timezone
    assert RI._sydney_date(datetime(2026, 12, 27, 20, 0, tzinfo=timezone.utc)) == "2026-12-28"   # 悉尼朝早 07:00
    assert RI._sydney_date(datetime(2026, 12, 27, 1, 0, tzinfo=timezone.utc)) == "2026-12-27"
    assert RI._sydney_date(datetime(2026, 12, 27, 23, 0)) == "2026-12-27"                         # 冇時區照原日期


def test_hkjc_trackwork_only_from_snapshot_and_post_phase_with_incidents(tmp_path):
    m = _make_hkjc_meeting(tmp_path / "hk")
    pkt = RI.build_packet(HK_CASE, "hkjc", m, tmp_path / "pkt", kind="a")
    assert not (pkt / "pre" / "PRE_trackwork_4.md").exists()     # 晨操只喺場次目錄（可以賽後重寫）→ 唔讀
    snap = next((m / "Prediction_Snapshots").iterdir())
    (snap / "2026-11-26 Race 1 晨操.md").write_text((m / "2026-11-26 Race 1 晨操.md").read_text(encoding="utf-8"),
                                                    encoding="utf-8")
    pkt2 = RI.build_packet(HK_CASE, "hkjc", m, tmp_path / "pkt2", kind="a")
    assert "快操 5、試閘 1" in (pkt2 / "pre" / "PRE_trackwork_4.md").read_text(encoding="utf-8")
    post = (pkt2 / "post" / "POST_result.md").read_text(encoding="utf-8")
    assert "末段受擠迫勒避" in post
    assert not any(n.startswith("POST_") for n in (pkt2 / "pre" / RI.MANIFEST).read_text(encoding="utf-8").split())


def test_case_b_uses_model4_and_remaining_placer(tmp_path):
    m = _make_au_meeting(tmp_path / "au")
    case_b = {"meeting": m.name, "race": 1, "field_size": 11,
              "remaining_placer": {"no": 5, "rank": 6}, "model_3": {"no": 9, "rank": 3}, "model_4": {"no": 3, "rank": 4},
              "pairs": [{"above": {"no": 9, "rank": 3}, "below": {"no": 5, "rank": 6}, "total_gap": 4.0},
                        {"above": {"no": 3, "rank": 4}, "below": {"no": 5, "rank": 6}, "total_gap": 3.0,
                         "top_reasons": [{"label": "近績質素分", "contribution": 3.1}]}]}
    assert RI._case_horse_numbers(case_b) == [3, 5]
    pkt = RI.build_packet(case_b, "au", m, tmp_path / "pkt", kind="b")
    case = json.loads((pkt / "pre" / "CASE.json").read_text(encoding="utf-8"))
    assert case["score_gap"] == 3.0 and case["what_pushed_ranked_higher"][0]["label"] == "近績質素分"
    assert (pkt / "pre" / "PRE_horse_5.md").is_file() and (pkt / "pre" / "PRE_horse_3.md").is_file()


def test_truncation_keeps_packet_under_budget(tmp_path):
    huge = "\n".join(f"- 測試超長往績紀錄第 {i} 行：場地 Good 1200m 時間 1:10.{i:03d}" for i in range(1200))
    m = _make_au_meeting(tmp_path / "big", extra_text=huge)
    pre = RI.build_packet(AU_CASE, "au", m, tmp_path / "pkt").joinpath("pre")
    assert sum(p.stat().st_size for p in pre.iterdir() if p.is_file() and p.name != RI.MANIFEST) <= RI.MAX_PACKET_BYTES
    assert "TRUNCATED" in (pre / "PRE_horse_3.md").read_text(encoding="utf-8")


def _verify_pkt(tmp_path):
    pkt = tmp_path / "v"
    pkt.mkdir()
    (pkt / "PRE_horse_5.md").write_text("### 馬匹 #5 Ruptured\n- 上仗喺同程軟地造出快末段，只輸 0.4L。\n- 試閘輕鬆追上跑第二。\n",
                                        encoding="utf-8")
    (pkt / "CASE.json").write_text('{"framing": "我哋將 #3 排喺 #5 前面"}\n', encoding="utf-8")
    (pkt / "POST_result.md").write_text("POST-RACE\n- #2 末段受擠迫勒避，損失位置\n", encoding="utf-8")
    (pkt / RI.MANIFEST).write_text("PRE_horse_5.md\nCASE.json\nPOST_result.md\n", encoding="utf-8")
    (pkt / "PRE_fake.md").write_text("上仗喺同程軟地造出快末段，只輸 0.4L。\n", encoding="utf-8")   # 唔喺白名單
    return pkt


def _f(t, file, line, quote, **kw):
    return dict({"type": t, "claim": "c", "evidence": [{"file": file, "line": line, "quote": quote}], "confidence": "high"}, **kw)


def test_verify_whitelist_quote_length_line_fix_and_phase(tmp_path):
    pkt = _verify_pkt(tmp_path)
    good = _f("pre_race_hint", "PRE_horse_5.md", 2, "上仗喺同程軟地造出快末段")
    near = _f("data_gap", "PRE_horse_5.md", 3, "上仗喺同程軟地造出快末段")          # 實際喺第 2 行 → 改正
    short = _f("pre_race_hint", "PRE_horse_5.md", 2, "軟地快末段")                  # 少過 10 字
    squash = _f("pre_race_hint", "PRE_horse_5.md", 2, "上仗喺同程軟地造出快末段只輸0.4L")  # 空白唔可以全刪去夾
    case_cite = _f("pre_race_hint", "CASE.json", 1, "我哋將 #3 排喺 #5 前面")
    not_listed = _f("pre_race_hint", "PRE_fake.md", 1, "上仗喺同程軟地造出快末段")
    post_in_pre = _f("post_race_explanation", "POST_result.md", 2, "末段受擠迫勒避，損失位置")
    weird = {"type": ["pre_race_hint"], "evidence": []}
    bad_conf = _f("pre_race_hint", "PRE_horse_5.md", 3, "- 試閘輕鬆追上跑第二。", confidence=["high"])
    kept, dropped = RI.verify([good, near, short, squash, case_cite, not_listed, post_in_pre, weird, bad_conf], pkt, "pre")
    assert [(k["type"], k["evidence"][0]["line"]) for k in kept] == [("pre_race_hint", 2), ("data_gap", 2), ("pre_race_hint", 3)]
    assert kept[2]["confidence"] == "low" and len(dropped) == 6
    hashy = _f("pre_race_hint", "PRE_horse_5.md", 1, "馬匹 5 Ruptured")         # 原文係「馬匹 #5」，唔准刪 # 去夾
    nothing = {"type": "nothing_found", "claim": "冇線索"}
    k2, d2 = RI.verify([hashy, nothing], pkt, "pre")
    assert [k["type"] for k in k2] == ["nothing_found"] and len(d2) == 1
    kept_post, _ = RI.verify([post_in_pre, good], pkt, "post")
    assert [k["type"] for k in kept_post] == ["post_race_explanation"]
    (pkt / RI.MANIFEST).unlink()
    assert RI.verify([good], pkt, "pre")[0] == []                        # 冇白名單一條都唔信


def _write_review(out: Path, day: str, cases: list, extra: dict | None = None):
    out.mkdir(parents=True, exist_ok=True)
    rv = {"date": day, "pair_autopsy": dict({"cases": cases}, **(extra or {}))}
    (out / f"{day}.json").write_text(json.dumps(rv, ensure_ascii=False), encoding="utf-8")


def test_investigate_day_racing_phases_checkpoint_idempotent_and_stops(tmp_path, monkeypatch):
    root = tmp_path / "data"
    _make_au_meeting(root)
    out = tmp_path / "out"
    swapped = dict(AU_CASE, top_pick=AU_CASE["winner"], winner=AU_CASE["top_pick"])
    _write_review(out, "2026-11-26", [AU_CASE, AU_CASE, swapped])        # 頭兩個重複 → 去重得 2 個
    seen = []

    def ok_runner(pkt_dir, timeout, task):
        seen.append((pkt_dir.name, "PRE" if "賽前" in task else "POST"))
        return {"findings": [_f("pre_race_hint", "PRE_horse_5.md", 2, "上仗喺同程軟地造出快末段")]}, ""

    r = RI.investigate_day("au", "2026-11-26", max_cases=2, out_dir=out, runner=ok_runner, data_root=root)
    assert r["status"] == "ok" and r["summary"]["cases"] == 2 and r["summary"]["with_findings"] == 2
    assert seen == [("pre", "PRE"), ("pre", "PRE")]                 # AU 冇賽後階段
    assert json.loads((out / "2026-11-26.investigate.json").read_text(encoding="utf-8"))["status"] == "ok"

    def boom(*_a, **_k):
        raise AssertionError("冪等跳過唔應該再叫 runner")
    assert RI.investigate_day("au", "2026-11-26", out_dir=out, runner=boom, data_root=root)["skipped"]

    calls = {"n": 0}

    def stop_second(pkt_dir, timeout, task):
        calls["n"] += 1
        return (None, "Gemini 429 quota") if calls["n"] == 2 else ({"findings": []}, "")
    r2 = RI.investigate_day("au", "2026-11-26", out_dir=out, runner=stop_second, data_root=root, force=True)
    assert r2["status"] == "stopped" and r2["summary"]["cases"] == 2

    monkeypatch.setattr(RI, "TIME_BUDGET_SECONDS", -1)
    r3 = RI.investigate_day("au", "2026-11-26", out_dir=out, runner=ok_runner, data_root=root, force=True)
    assert r3["stopped_reason"] == "time_budget" and r3["summary"]["cases"] == 0


def test_lock_is_token_guarded(tmp_path):
    out = tmp_path / "out"
    _write_review(out, "2026-11-26", [])
    lock = out / ".2026-11-26.investigate.lock"
    lock.write_text("someone-else", encoding="utf-8")
    assert RI.investigate_day("au", "2026-11-26", out_dir=out, runner=lambda *a: ({}, ""))["status"] == "busy"
    assert lock.read_text(encoding="utf-8") == "someone-else"       # 唔會刪人哋嘅鎖


def test_nba_pre_has_no_post_game_fields(tmp_path):
    combo = {"id": "c1", "event": "BKN @ MIL", "state": "lost", "diagnosis": {"busted_legs": 1, "one_leg_away": True},
             "legs": [{"selection": "A REB 4+", "player": "A", "line": 4, "side": "over", "state": "lost", "actual": 3,
                       "act_minutes": 12, "joined": True, "model_p": 0.7, "price": 1.3, "exp_minutes": 29,
                       "why": {"p_market": 0.77, "actual": 3, "expect": {"minutes": 29}}}]}
    pkt = RI.build_nba_packet(combo, combo["legs"][0], tmp_path / "n")
    pre_leg = json.loads((pkt / "pre" / "PRE_leg.json").read_text(encoding="utf-8"))
    assert "joined" not in pre_leg and "actual" not in pre_leg and "actual" not in pre_leg["why"]
    assert "act_minutes" not in json.dumps(pre_leg) and pre_leg["exp_minutes"] == 29
    assert "實際分鐘：12" in (pkt / "post" / "POST_box.md").read_text(encoding="utf-8")


def test_pytest_guard_and_run_hydrogen_subprocess(tmp_path, monkeypatch):
    out = tmp_path / "out"
    _write_review(out, "2026-11-26", [AU_CASE])
    with pytest.raises(RuntimeError):
        RI.investigate_day("au", "2026-11-26", out_dir=out)
    captured = {}

    class P:
        returncode = 0
        stdout = stderr = ""

    def fake_run(cmd, **_kwargs):
        captured["cmd"] = cmd
        Path(cmd[cmd.index("--out") + 1]).write_text('{"findings": []}', encoding="utf-8")
        return P()

    monkeypatch.setattr(RI.subprocess, "run", fake_run)
    with pytest.raises(RuntimeError):                                    # 直接叫都有 pytest guard
        RI.run_hydrogen(tmp_path, timeout=5, task=RI.POST_TASK)
    monkeypatch.setattr(RI.review_ai.codex_delegate, "automation_order", lambda xs: xs)
    monkeypatch.setattr(RI.review_ai, "_run_weekly_delegate", lambda *a, **k: ("", "mock unavailable"))
    monkeypatch.delenv("PYTEST_CURRENT_TEST")
    data, err = RI.run_hydrogen(tmp_path, timeout=5, task=RI.POST_TASK)
    assert data == {"findings": [], "_writer": "hydrogen"} and err == "" and captured["cmd"][3] == "third"


def test_run_hydrogen_falls_back_to_sonnet_read_only(tmp_path, monkeypatch):
    monkeypatch.setattr(RI.review_ai.codex_delegate, "automation_order", lambda xs: xs)
    monkeypatch.setattr(RI.review_ai, "_run_weekly_delegate", lambda *a, **k: ("", "mock unavailable"))
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setattr(RI, "_run_hydrogen_raw", lambda *a, **k: (None, "rc=3 gemini quota"))
    monkeypatch.setattr(RI, "_run_codex_packet", lambda *a, **k: (None, "codex stop"))
    monkeypatch.setattr(RI, "_run_colab_packet", lambda *a, **k: (None, "colab off"))
    seen = {}
    def fake_claude(prompt, model, timeout=600, read_dirs=()):
        seen.update(prompt=prompt, model=model, dirs=read_dirs)
        return json.dumps({"findings": []}), ""
    monkeypatch.setattr(RI.review_ai, "_claude", fake_claude)
    data, err = RI.run_hydrogen(tmp_path)
    assert not err and data["_writer"] == "sonnet" and seen["model"] == "sonnet"
    assert seen["dirs"] == (tmp_path.resolve(),) and str(tmp_path.resolve()) in seen["prompt"]


def test_run_hydrogen_success_never_calls_claude(tmp_path, monkeypatch):
    monkeypatch.setattr(RI.review_ai.codex_delegate, "automation_order", lambda xs: xs)
    monkeypatch.setattr(RI.review_ai, "_run_weekly_delegate", lambda *a, **k: ("", "mock unavailable"))
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setattr(RI, "_run_hydrogen_raw", lambda *a, **k: ({"findings": []}, ""))
    def boom(*a, **k):
        raise AssertionError("claude must not be called")
    monkeypatch.setattr(RI.review_ai, "_claude", boom)
    data, err = RI.run_hydrogen(tmp_path)
    assert not err and data["_writer"] == "hydrogen"


def test_run_hydrogen_both_fail_keeps_quota_signal(tmp_path, monkeypatch):
    monkeypatch.setattr(RI.review_ai.codex_delegate, "automation_order", lambda xs: xs)
    monkeypatch.setattr(RI.review_ai, "_run_weekly_delegate", lambda *a, **k: ("", "mock unavailable"))
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setattr(RI, "_run_hydrogen_raw", lambda *a, **k: (None, "rc=3 429"))
    monkeypatch.setattr(RI, "_run_codex_packet", lambda *a, **k: (None, "codex stop"))
    monkeypatch.setattr(RI, "_run_colab_packet", lambda *a, **k: (None, "colab off"))
    monkeypatch.setattr(RI.review_ai, "_claude", lambda *a, **k: ("", "claude down"))
    data, err = RI.run_hydrogen(tmp_path)
    assert data is None and RI._is_quota_stop(err)


def test_run_hydrogen_full_fallback_chain_luna_terra_colab(tmp_path, monkeypatch):
    monkeypatch.setattr(RI.review_ai.codex_delegate, "automation_order", lambda xs: xs)
    monkeypatch.setattr(RI.review_ai, "_run_weekly_delegate", lambda *a, **k: ("", "mock unavailable"))
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setattr(RI, "_run_hydrogen_raw", lambda *a, **k: (None, "429"))
    order = []

    def fake_codex(pkt, role="quick", label="Luna", **kw):
        order.append(role)
        if role == "quick":
            return None, "luna fail"
        return {"findings": []}, ""

    monkeypatch.setattr(RI, "_run_codex_packet", fake_codex)
    data, err = RI.run_hydrogen(tmp_path)
    assert not err and data["_writer"] == "terra" and order == ["quick", "analyze"]

    # 全部 AI 失敗 → Plan B-2 Colab LLM
    monkeypatch.setattr(RI, "_run_codex_packet", lambda *a, **k: (None, "codex stop"))
    monkeypatch.setattr(RI, "_run_sonnet_packet", lambda *a, **k: (None, "sonnet stop"))
    monkeypatch.setattr(RI, "_run_colab_packet", lambda *a, **k: ({"findings": []}, ""))
    data, err = RI.run_hydrogen(tmp_path)
    assert not err and data["_writer"] == "colab_llm"


def test_investigate_finds_archived_review(tmp_path):
    out = tmp_path / "reviews" / "au"
    out.mkdir(parents=True)
    arch = tmp_path / "reviews" / "_archive" / "au" / "2026-11"
    arch.mkdir(parents=True)
    (arch / "2026-11-05.json").write_text(json.dumps({"date": "2026-11-05", "pair_autopsy": {"cases": []}}))
    r = RI.investigate_day("au", "2026-11-05", out_dir=out, runner=lambda *a, **k: ("", ""))
    assert r.get("status") != "no_review"


def test_investigator_order_stops_on_success(monkeypatch, tmp_path):
    monkeypatch.delenv('PYTEST_CURRENT_TEST', raising=False)
    monkeypatch.setattr(RI.review_ai.codex_delegate, 'automation_order', lambda xs: ['terra', 'hydrogen'] + [x for x in xs if x not in ('terra', 'hydrogen')])
    calls = []
    monkeypatch.setattr(RI, '_run_codex_packet', lambda *a, **kw: (calls.append(kw['role']) or {'findings': []}, ''))
    monkeypatch.setattr(RI, '_run_hydrogen_raw', lambda *a: (_ for _ in ()).throw(AssertionError('must stop')))
    result, err = RI.run_hydrogen(tmp_path)
    assert result['_writer'] == 'terra' and not err and calls == ['analyze']


def _tennis_db(path):
    import sqlite3
    con = sqlite3.connect(path)
    con.executescript('''CREATE TABLE prop_tracker(id INTEGER, match_id INTEGER, match_date TEXT, match_label TEXT,
        market_key TEXT, selection TEXT, line REAL, side TEXT, decimal_odds REAL, model_prob_raw REAL,
        market_prob_fair REAL, priced_at TEXT, is_point_in_time INTEGER, pricing_evidence_json TEXT,
        result_status TEXT, actual_value REAL);
        CREATE TABLE featured_picks(id INTEGER, prop_id INTEGER, odds REAL, model_prob REAL, featured_at TEXT,
        frozen_evidence_json TEXT, run_id TEXT);
        CREATE TABLE market_odds_snapshots(id INTEGER, match_id INTEGER, market_key TEXT, market_name TEXT,
        selection_name TEXT, line REAL, bookmaker TEXT, source_provider TEXT, odds REAL, fetched_at TEXT, created_at TEXT);''')
    evidence = {"version": 1, "fixture": {"start_time_utc": "2026-12-09T12:00:00+00:00", "result": "LEAK"},
                "features": [{"player_id": 1, "created_at": "2026-12-09T09:00:00+00:00", "data_quality_score": 80,
                              "actual": "LEAK"}], "data_quality_score": 80, "quote": {"odds": 2.0, "market_key": "winner", "market_name": "Winner", "selection_name": "A", "line": None, "bookmaker": "SB", "source_provider": "sb"}}
    prop = {"id": 7, "match_label": "A v B", "market_key": "match_winner", "selection": "A", "line": 0,
            "side": "over", "decimal_odds": 2.0, "model_prob_raw": 0.7, "market_prob_fair": 0.5,
            "priced_at": "2026-12-09T10:00:00+00:00", "pricing_evidence_json": json.dumps(evidence),
            "actual_value": "LEAK"}
    con.execute('INSERT INTO prop_tracker VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                (7, 9, '2026-12-09', 'A v B', 'match_winner', 'A', 0, 'over', 8, .7, .5,
                 '2026-12-09T10:00:00+00:00', 1, json.dumps(evidence), 'LOST', 999))
    con.execute('INSERT INTO featured_picks VALUES (?,?,?,?,?,?,?)',
                (1, 7, 2, .7, '2026-12-09T10:30:00+00:00', json.dumps({'prop': prop}), 'r1'))
    con.execute('INSERT INTO featured_picks VALUES (?,?,?,?,?,?,?)',
                (2, 7, 9, .7, '2026-12-09T13:30:00+00:00', json.dumps({'prop': prop}), 'r2'))
    con.execute("INSERT INTO market_odds_snapshots VALUES (1,9,'winner','Winner','A',NULL,'SB','sb',2.0,'2026-12-09T10:00:00+00:00','2026-12-09T10:00:00+00:00')")
    con.commit(); con.close()


def test_tennis_packet_frozen_leakage_quote_and_cli(tmp_path, monkeypatch):
    db = tmp_path / 'tennis.db'; _tennis_db(db)
    monkeypatch.setenv('TENNIS_ANALYSIS_OUTPUT_ROOT', str(tmp_path / 'seals'))
    case = {'event': 'A v B', 'pick': '勝負：A', 'state': 'lost', 'miss': '模型判錯', 'actual': 'LEAK'}
    pkt = RI.build_tennis_packet(case, '2026-12-09', tmp_path / 'pkt', db)
    text = (pkt / 'pre' / 'PRE_pick.json').read_text()
    assert 'LEAK' not in text and '999' not in text and '"odds": 2.0' in text
    line = next(i for i, s in enumerate(text.splitlines(), 1) if 'match_label' in s)
    finding = _f('pre_race_hint', 'PRE_pick.json', line, '"match_label": "A v B"')
    assert len(RI.verify([finding], pkt / 'pre')[0]) == 1
    assert len(RI.verify([_f('pre_race_hint', 'PRE_pick.json', line, '"match_label": "wrong"')], pkt / 'pre')[1]) == 1
    out = tmp_path / 'reviews'; out.mkdir()
    (out / '2026-12-09.json').write_text(json.dumps({'featured': [case], 'confident_misses': [case]}))
    calls = []
    def runner(packet, timeout, task):
        calls.append(packet.name)
        return {'findings': []}, ''
    result = RI.investigate_day('tennis', '2026-12-09', out_dir=out, data_root=db, runner=runner)
    assert result['summary']['cases'] == 1 and calls == ['pre', 'post']
    monkeypatch.setattr(RI, 'investigate_day', lambda *a, **k: {'status': 'ok'})
    assert RI.main(['daily', '--domain', 'tennis', '--date', '2026-12-09']) == 0


def test_tennis_rejects_ambiguous_or_late_evidence(tmp_path, monkeypatch):
    import sqlite3
    db = tmp_path / 'tennis.db'; _tennis_db(db)
    monkeypatch.setenv('TENNIS_ANALYSIS_OUTPUT_ROOT', str(tmp_path / 'seals'))
    case = {'event': 'A v B', 'pick': '勝負：A'}
    con = sqlite3.connect(db)
    con.execute("UPDATE featured_picks SET featured_at='2026-12-09T13:00:00+00:00' WHERE id=1")
    con.commit(); con.close()
    with pytest.raises(RI.PacketBuildError):
        RI.build_tennis_packet(case, '2026-12-09', tmp_path / 'pkt', db)


def test_tennis_quote_timing_and_nonfeatured(tmp_path, monkeypatch):
    import sqlite3
    db = tmp_path / 'tennis.db'; _tennis_db(db)
    monkeypatch.setenv('TENNIS_ANALYSIS_OUTPUT_ROOT', str(tmp_path / 'seals'))
    case = {'event': 'A v B', 'pick': '勝負：A'}
    con = sqlite3.connect(db)
    con.execute("UPDATE market_odds_snapshots SET fetched_at='2026-12-09T12:01:00+00:00', created_at='2026-12-09T12:01:00+00:00'")
    con.commit()
    def packet():
        pkt = RI.build_tennis_packet(case, '2026-12-09', tmp_path / 'pkt', db)
        return json.loads((pkt / 'pre' / 'PRE_pick.json').read_text())
    assert 'odds' not in packet() and packet()['odds_status'] == '賠率時點未核實'
    con.execute("INSERT INTO market_odds_snapshots VALUES (2,9,'winner','Winner','A',NULL,'SB','sb',3.0,'2026-12-09T10:30:00+00:00','2026-12-09T10:30:00+00:00')")
    con.execute("INSERT INTO market_odds_snapshots VALUES (3,9,'winner','Winner','A',NULL,'SB','sb',4.0,'2026-12-09T09:30:00+00:00','2026-12-09T09:30:00+00:00')")
    con.commit()
    assert packet()['odds'] == 4.0
    con.execute('DELETE FROM featured_picks'); con.commit()
    assert 'odds' not in packet()
    case['decided_at'] = '2026-12-09T10:30:00+00:00'
    assert packet()['odds'] == 4.0
    con.close()


def test_tennis_budget_between_phases_and_case_cap(tmp_path, monkeypatch):
    out = tmp_path / 'reviews'; out.mkdir()
    cases = [{'event': str(i), 'pick': 'pick', 'state': 'lost'} for i in range(10)]
    (out / '2026-12-09.json').write_text(json.dumps({'featured': cases}))
    def build(case, day, path, db):
        (path / 'pre').mkdir(parents=True); (path / 'post').mkdir()
    monkeypatch.setattr(RI, 'build_tennis_packet', build)
    calls = []
    def runner(path, timeout, task):
        calls.append(path.name)
        return {'findings': []}, ''
    result = RI.investigate_day('tennis', '2026-12-09', out_dir=out, runner=runner)
    assert result['summary']['cases'] == 8 and len(calls) == 16
    now = [100.0]
    monkeypatch.setattr(RI.time, 'time', lambda: now[0])
    def slow(path, timeout, task):
        now[0] += RI.TIME_BUDGET_SECONDS + 1
        return {'findings': []}, ''
    result = RI.investigate_day('tennis', '2026-12-09', out_dir=out, runner=slow, force=True)
    assert result['status'] == 'partial' and result['stopped_reason'] == 'time_budget'
    assert result['cases'][0]['partial']


def test_tennis_review_archives_before_background_launch(monkeypatch, tmp_path):
    events = []
    monkeypatch.setattr(RI.review_ai, 'daily', lambda *a: {'status': 'ok'})
    monkeypatch.setattr(RI.review_ai, '_archive_after', lambda *a: events.append('archive'))
    monkeypatch.setattr(RI.review_ai.subprocess, 'Popen', lambda *a, **k: events.append('launch'))
    argv = ['daily', '--domain', 'tennis', '--date', '2026-12-09', '--output-dir', str(tmp_path)]
    assert RI.review_ai.main(argv) == 0
    assert events == ['archive']          # pytest 底下唔開背景程序
    monkeypatch.delenv('PYTEST_CURRENT_TEST')
    monkeypatch.delenv('WC_DISABLE_INVESTIGATOR', raising=False)
    events.clear()
    assert RI.review_ai.main(argv) == 0
    assert events == ['archive', 'launch']
    events.clear()
    monkeypatch.setenv('WC_DISABLE_INVESTIGATOR', '1')
    assert RI.review_ai.main(argv) == 0
    assert events == ['archive']


def test_tennis_budget_stops_fallbacks(monkeypatch, tmp_path):
    monkeypatch.delenv('PYTEST_CURRENT_TEST')
    now = [100.0]
    monkeypatch.setattr(RI.time, 'time', lambda: now[0])
    monkeypatch.setattr(RI.review_ai, '_safe_automation_order', lambda labels: ['hydrogen', 'luna'])
    def first(*args):
        now[0] = 111.0
        return None, 'failed'
    monkeypatch.setattr(RI, '_run_hydrogen_raw', first)
    monkeypatch.setattr(RI, '_run_codex_packet', lambda *a, **k: pytest.fail('late fallback started'))
    assert RI.run_hydrogen(tmp_path, deadline=110.0) == (None, 'time_budget')


# ---------------------------------------------------------------- 減噪音（2026-12-10）

def test_prompt_lists_known_definitions():
    for needle in ("加權分", "未觸發", "surface_transfer_unverified", "weight_score", "distance_score",
                   "sectional_score", "disabled_neutral", "檔位分", "TRACKWORK_SCORING", "policy_neutral", "devig_p",
                   "foreign_scored", "foreign_live"):
        assert needle in RI.PRE_TASK


def test_model_subset_includes_foreign_live_when_present():
    fl = {"switched_from_debut": True, "replaced_dimensions": ["stability", "distance_fit"]}
    sub = RI._model_subset({"horse_name": "VIS", "python_auto": {"rank": 1, "foreign_live": fl}}, 1)
    assert sub["foreign_live"] == fl
    local = RI._model_subset({"horse_name": "LOC", "python_auto": {"rank": 2}}, 2)
    assert "foreign_live" not in local


def test_extraction_error_needs_two_distinct_source_quotes(tmp_path):
    pkt = _verify_pkt(tmp_path)
    (pkt / "PRE_facts.md").write_text("- 上仗喺同程軟地造出快末段 共 3 次\n", encoding="utf-8")
    (pkt / RI.MANIFEST).write_text("PRE_horse_5.md\nPRE_facts.md\nCASE.json\nPOST_result.md\n", encoding="utf-8")
    one = _f("extraction_error", "PRE_horse_5.md", 2, "上仗喺同程軟地造出快末段")
    two = _f("extraction_error", "PRE_horse_5.md", 2, "上仗喺同程軟地造出快末段")
    two["evidence"].append({"file": "PRE_facts.md", "line": 1, "quote": "上仗喺同程軟地造出快末段 共 3 次"})
    kept, dropped = RI.verify([one, two], pkt, "pre")
    assert [k["type"] for k in kept] == ["extraction_error"] and len(kept[0]["evidence"]) == 2
    assert len(dropped) == 1 and "兩份" in dropped[0]["reason"]
    # 其他類型單一引文照收
    assert len(RI.verify([_f("model_misuse", "PRE_horse_5.md", 2, "上仗喺同程軟地造出快末段")], pkt, "pre")[0]) == 1


def _nba_pkt(tmp_path, leg_extra):
    combo = {"id": "c1", "event": "BKN @ MIL", "diagnosis": {}, "legs": []}
    leg = {"selection": "A REB 4+", "player": "A", "line": 4, "side": "over", "model_p": 0.7, "price": 1.5,
           "implied_p": 0.6667, "exp_minutes": 29}
    leg.update(leg_extra)
    return RI.build_nba_packet(combo, leg, tmp_path / "n") / "pre"


def test_nba_vigged_implied_gap_is_not_a_hint_but_devig_gap_is(tmp_path):
    pre = _nba_pkt(tmp_path / "a", {})
    data = json.loads((pre / "PRE_leg.json").read_text(encoding="utf-8"))
    assert "implied_p" not in data and data["implied_p_raw_vigged"] == 0.6667 and data["devig_p"] is None
    lines = (pre / "PRE_leg.json").read_text(encoding="utf-8").splitlines()
    n = next(i for i, l in enumerate(lines, 1) if "implied_p_raw_vigged" in l)
    hint = {"type": "pre_race_hint", "claim": "model_p 低過 implied_p", "field": "model_p", "confidence": "high",
            "evidence": [{"file": "PRE_leg.json", "line": n, "quote": '"implied_p_raw_vigged": 0.6667'}]}
    kept, dropped = RI.verify([hint], pre, "pre")
    assert kept == [] and "去水" in dropped[0]["reason"]
    # 有對面價 → devig_p 用現成 helper（1/1.5 對 1/2.5 → 0.625）
    pre2 = _nba_pkt(tmp_path / "b", {"complement_price": 2.5})
    d2 = json.loads((pre2 / "PRE_leg.json").read_text(encoding="utf-8"))
    assert d2["devig_p"] == pytest.approx(0.625)
    lines2 = (pre2 / "PRE_leg.json").read_text(encoding="utf-8").splitlines()
    n2 = next(i for i, l in enumerate(lines2, 1) if "devig_p" in l)
    ok = dict(hint, claim="model_p 高過去水機率", evidence=[{"file": "PRE_leg.json", "line": n2, "quote": '"devig_p": 0.625'}])
    assert len(RI.verify([ok], pre2, "pre")[0]) == 1


def test_merge_duplicate_findings_same_field_topic():
    ev = lambda n: [{"file": "PRE_a.md", "line": n, "quote": f"quote number {n} xx"}]
    f = lambda claim, field, n, t="data_gap", ph="pre": {"type": t, "phase": ph, "claim": claim, "field": field,
                                                          "evidence": ev(n), "confidence": "low"}
    items = [f("馬 3 段速缺失", "sectional_score", 1), f("馬 5 段速缺失", "sectional_score", 2),
             f("馬 3 班次缺", None, 3), f("馬 5 班次缺", None, 4), f("另一樣", "form_score", 5),
             {"type": "nothing_found", "phase": "pre", "claim": "x", "field": None, "evidence": [], "confidence": "low"}]
    out = RI.merge_duplicate_findings(items)
    assert [o["count"] for o in out if o["type"] != "nothing_found"] == [2, 2, 1]
    assert out[0]["merged_claims"] == ["馬 5 段速缺失"] and len(out[0]["evidence"]) == 2
    again = RI.merge_duplicate_findings(out)           # 冪等：再合併唔改 count
    assert [o.get("count") for o in again if o["type"] != "nothing_found"] == [2, 2, 1]
    # 不同 phase／類型唔合併
    assert len(RI.merge_duplicate_findings([f("a", "x", 1), f("a", "x", 2, t="model_misuse")])) == 2


@pytest.mark.parametrize('ftype', ['pre_race_hint', 'data_gap', 'model_misuse'])
@pytest.mark.parametrize('complement', [None, 2.5])
def test_nba_raw_implied_comparison_rejected_for_all_types(tmp_path, ftype, complement):
    pre = _nba_pkt(tmp_path / 'case', {'complement_price': complement})
    lines = (pre / 'PRE_leg.json').read_text(encoding='utf-8').splitlines()
    n = next(i for i, line in enumerate(lines, 1) if 'implied_p_raw_vigged' in line)
    finding = {'type': ftype, 'claim': 'model_p 低過 implied_p_raw_vigged', 'field': 'model_p',
               'evidence': [{'file': 'PRE_leg.json', 'line': n, 'quote': lines[n-1].strip()}]}
    kept, dropped = RI.verify([finding], pre, 'pre')
    assert not kept and '去水' in dropped[0]['reason']


def test_nba_unsealed_decision_context_is_explicit(tmp_path):
    packet = RI.build_nba_packet({'event': 'A @ B'}, {'player': 'A', 'opponent': 'LEAK', 'injury': 'LEAK'}, tmp_path)
    pre = json.loads((packet / 'pre' / 'PRE_leg.json').read_text())
    assert pre['decision_context'] == {'對手': '未封存', '傷兵': '未封存', '樣本明細': '未封存'}
    assert 'LEAK' not in json.dumps(pre)


def test_tennis_frozen_quote_requires_identity_and_predecision_times(tmp_path, monkeypatch):
    import sqlite3
    db = tmp_path / 'tennis.db'; _tennis_db(db)
    monkeypatch.setenv('TENNIS_ANALYSIS_OUTPUT_ROOT', str(tmp_path / 'seals'))
    con = sqlite3.connect(db)
    frozen = json.loads(con.execute('SELECT frozen_evidence_json FROM featured_picks WHERE id=1').fetchone()[0])
    prop = frozen['prop']
    prop.update(feed_market_key='winner', feed_market_name='Winner', feed_selection_name='A', feed_line=None)
    evidence = json.loads(prop['pricing_evidence_json'])
    evidence['quote'].update(match_id=9, fetched_at='2026-12-09T09:59:00Z', created_at='2026-12-09T10:00:00Z')
    prop['pricing_evidence_json'] = json.dumps(evidence)
    con.execute('UPDATE featured_picks SET frozen_evidence_json=? WHERE id=1', (json.dumps(frozen),))
    con.execute('DELETE FROM market_odds_snapshots'); con.commit()
    case = {'event': 'A v B', 'pick': '勝負：A'}
    def packet():
        return json.loads((RI.build_tennis_packet(case, '2026-12-09', tmp_path / 'pkt', db) / 'pre' / 'PRE_pick.json').read_text())
    assert packet()['odds'] == 2.0
    assert packet()['quality_details'] == '缺項及扣分明細未封存'
    evidence['quote']['created_at'] = '2026-12-09T11:00:00Z'
    prop['pricing_evidence_json'] = json.dumps(evidence)
    con.execute('UPDATE featured_picks SET frozen_evidence_json=? WHERE id=1', (json.dumps(frozen),)); con.commit()
    assert packet()['odds_status'] == '賠率時點未核實'
    con.close()


@pytest.mark.parametrize("heading,expected", [("班次", True), ("獎金升降（代理）", False)])
def test_verified_facts_header_drives_class_seed_on_rerun(tmp_path, heading, expected):
    import hashlib
    import problem_board_triage as triage
    cols = ['#', '類型／歷史HC', '日期', '場地', '路程', '場地狀況', '檔位', '名次', heading, '跑位軌跡',
            'PI', '段速', '早段步速', 'L600/RT', '走位跑法', '走位消耗', '備註', '寬恕認定', '獎金', 'Sportsbet原始班次']
    header = '| ' + ' | '.join(cols) + ' |'
    m = _make_au_meeting(tmp_path / 'au', extra_text=header)
    snap = next((m / '_prediction_snapshots').iterdir())
    facts = next(snap.glob('*Facts.md'))
    facts.write_text(facts.read_text() + '\n' + header + '\n')
    manifest = snap / 'manifest.json'
    meta = json.loads(manifest.read_text())
    def build_and_match():
        pre = RI.build_packet(AU_CASE, 'au', m, tmp_path / 'pkt').joinpath('pre')
        name = 'PRE_horse_3.md'
        lines = (pre / name).read_text().splitlines()
        f = dict(type='data_gap', claim='Facts 班次欄用獎金代理', field='class_score',
                 evidence=[dict(file=name, line=lines.index(header) + 1, quote=header)])
        kept, dropped = RI.verify([f], pre)
        assert len(kept) == 1 and not dropped
        finding = RI.relabel('au', kept[0])
        assert RI.relabel('au', finding) == finding
        single = (triage.match_bug(triage.SEEDS, 'au', finding) or {}).get('id')
        other = 'PRE_horse_5.md'
        other_line = (pre / other).read_text().splitlines().index(header) + 1
        both = dict(f, claim='#3 同 #5 嘅 Facts 班次欄用獎金代理',
                    evidence=f['evidence'] + [dict(file=other, line=other_line, quote=header)])
        checked, rejected = RI.verify([both], pre)
        assert not rejected
        assert (triage.match_bug(triage.SEEDS, 'au', RI.relabel('au', checked[0])) or {}).get('id') == single
        return single
    assert build_and_match() != 'AU-CLASS-LABEL'  # legacy manifest has no hashes
    meta['files'] = [dict(name=p.name, bytes=p.stat().st_size, sha256=hashlib.sha256(p.read_bytes()).hexdigest())
                     for p in snap.iterdir() if p != manifest]
    manifest.write_text(json.dumps(meta))
    for _ in range(2):
        assert (build_and_match() == 'AU-CLASS-LABEL') is expected
    facts = next(snap.glob('*Facts.md'))
    facts.write_text(facts.read_text().replace(heading, 'tampered'))
    from sealed_snapshot import SnapshotCorrupt
    with pytest.raises(SnapshotCorrupt):
        build_and_match()


def test_race_only_citation_requires_consistent_sealed_pace_for_compared_runners(tmp_path):
    pace = dict(leaders=[], predicted='未明', expected_pace='未明', confidence='Clear', expected='Clear')
    quote = '零領放，預計步速未明，跑法信心 Clear'
    finding = dict(type='data_gap', field='predicted_pace', claim=quote,
                   evidence=[dict(file='PRE_race.md', line=1, quote=quote)])
    for second, expected in ((pace, True), (dict(pace, confidence='Low'), False), ({}, False)):
        files = {'PRE_race.md': quote,
                 'PRE_model_1.json': RI._dump({'design_evidence': {'predicted_pace': pace}}),
                 'PRE_model_2.json': RI._dump({'design_evidence': {'predicted_pace': second}})}
        RI._write_phase(tmp_path, files)
        kept, dropped = RI.verify([finding], tmp_path, 'pre')
        assert not dropped and ('label' in RI.relabel('au', kept[0])) is expected
