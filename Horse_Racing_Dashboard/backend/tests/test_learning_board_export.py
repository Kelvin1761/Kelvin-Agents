"""自學面板匯出：抄檔唔重計、精簡、冇檔照列。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from services.learning_board_export import export_learning_board  # noqa: E402


def test_export(tmp_path):
    r = tmp_path / "reviews" / "hkjc"
    r.mkdir(parents=True)
    rv = {"date": "2026-11-25", "summary": {"races": 9, "slots": 27, "model_top3_hits": 12}, "reconciliation": {"ok": True},
          "cohorts": [{"label": "A", "today_n": 5, "today_hits": 3, "today_resid_pp": 10, "trail_model_ci_pp": [1, 2],
                       "reading": "跨日同方向"}, {"label": "B", "today_n": 5, "trail_model_ci_pp": None}],
          "meetings": [{"meeting": "2026-11-25_HappyValley", "labels": {"Miss": 1}, "races": [
              {"race": 2, "label": "Miss", "over": [{"name": "X", "rank": 1, "pos": 9, "why": ["a"], "incident": {"labels": ["受阻"]}}],
               "under": []}, {"race": 3, "label": "Good", "over": [], "under": []}]}]}
    (r / "2026-11-25.json").write_text(json.dumps(rv, ensure_ascii=False), encoding="utf-8")
    (r / "2026-11-25.ai.json").write_text(json.dumps({"status": "ok", "narrative": "今晚…", "dropped_sentences": ["x"],
                                                      "hypotheses": [{"title": "T", "cohort": ["tag:A"], "direction": "model_under",
                                                                      "review": {"leak": False, "worth": True}}]}, ensure_ascii=False))
    (tmp_path / "learning").mkdir()
    (tmp_path / "learning" / "hypotheses.jsonl").write_text(json.dumps({"id": "H", "domain": "hkjc", "state": "watching"}) + "\n")
    (tmp_path / "learning" / "gap_report.json").write_text(json.dumps({"date": "2026-11-26", "domains": {"au": {"gaps": [{"field": "Time"}] * 20, "gaps_total": 20}}}))
    b = export_learning_board(tmp_path)
    day = b["domains"]["hkjc"]["days"][0]
    assert [c["label"] for c in day["cohorts"]] == ["A"]                 # 冇 CI 嘅唔帶
    assert day["misses"][0]["over"][0]["incident"] == ["受阻"] and len(day["misses"]) == 1
    assert day["ai"]["hypotheses"][0]["verdict"] == "值得驗證" and day["ai"]["dropped"] == 1
    assert b["domains"]["au"]["days"] == [] and b["hypotheses"][0]["id"] == "H"
    assert len(b["gap_report"]["domains"]["au"]["gaps"]) == 8 and b["health_sweep"] is None


def test_reviewer_export_and_old_fallback():
    from services.learning_board_export import _day
    review = {"date": "2026-11-25"}
    assert _day("nba", review, {"status": "ok", "reviewer": "sol"})["ai"]["reviewer"] == "sol"
    assert _day("nba", review, {"status": "ok"})["ai"]["reviewer"] == "sonnet"
    assert _day("nba", review, {"status": "partial", "reviewer": None})["ai"]["reviewer"] is None


def test_fav_second_export():
    """深入覆盤 L1.5 個案 a：計數、每場拆分、證據薄旗；出錯照報；舊覆盤（冇 pair_autopsy）= None。"""
    from services.learning_board_export import _day, _fav_second
    ev_weak, ev_ok = {"weak": True, "default_60": True}, {"weak": False}
    part = {"kind": "leaf", "key": "form_quality_score", "label": "近績質素分", "contribution": 7.764,
            "top_value": 80, "win_value": 60, "top_evidence": ev_ok, "win_evidence": ev_weak}
    rv = {"date": "2026-11-26", "pair_autopsy": {"counters": {"fav_won": 15, "fav_won_rank1": 10, "fav_won_rank2": 3,
                                                               "fav_won_rank3plus": 2, "notes": ["x"]},
          "cases": [{"meeting": "2026-11-26 Mornington Race 1-8", "race": 1, "field_size": 10,
                     "top_pick": {"name": "A", "sp": 5.0, "pos": 4, "score": 70}, "winner": {"name": "B", "sp": 2.5},
                     "total_gap": 4.756, "swap": None, "leaf_level_valid": True, "unexplained": False,
                     "top_reasons": [part], "against": [], "weak_evidence_reasons": [part], "parts": [part] * 40}]}}
    fs = _fav_second(rv)
    assert fs["counters"]["fav_won_rank2"] == 3 and "notes" not in fs["counters"]
    c = fs["cases"][0]
    assert c["gap"] == 4.76 and "parts" not in c and c["top_reasons"][0]["contribution"] == 7.76
    assert c["top_reasons"][0]["win_weak"] is True and c["top_reasons"][0]["top_weak"] is False
    assert _fav_second({"pair_autopsy": {"error": "OSError: /Users/imac/private/manifest.json"}}) == {"error": "深入覆盤失敗，請查看內部記錄"}
    assert _fav_second({}) is None
    assert _day("au", rv, None)["fav_second"]["cases"][0]["winner"]["name"] == "B"
    assert "fav_second" not in _day("nba", rv, None)


def test_sgm_export():
    from services.learning_board_export import _day, _sgm
    leg = {"selection": "A REB 4+", "state": "lost", "actual": 3, "line": 4, "model_p": 0.7, "exp_minutes": 29.2,
           "act_minutes": 31, "miss": "模型判錯", "why": {"big": "x"}}
    rv = {"date": "2026-11-26", "sgm": {"trail_days": 30, "day_summary": {"combos": 1, "won": 0, "lost": 1, "roi": -1.0},
          "trailing_summary": {"combos": 5, "formal": {"combos": 2}, "research": {"combos": 3}},
          "combos": [{"event": "BKN @ MIL", "kind_label": "紙上", "state": "lost", "odds": 3.0, "legs": [leg] * 3,
                      "diagnosis": {"one_leg_away": False, "bust_was_weakest_link": False}}] * 20}}
    s = _sgm(rv)
    assert s["day"]["lost"] == 1 and s["trail_research"]["combos"] == 3 and len(s["combos"]) == 12
    assert "why" not in s["combos"][0]["legs"][0] and s["combos"][0]["legs"][0]["miss"] == "模型判錯"
    assert _sgm({}) is None and _day("nba", rv, None)["sgm"]["day"]["combos"] == 1 and "sgm" not in _day("au", rv, None)


def test_deep_bc_export():
    """L1.5 P2：個案 b／c、反事實、部件分母（唔帶 parts，leaf 唔入分母表，單獨決定錯多過啱排先）。"""
    from services.learning_board_export import _day, _deep_bc
    ev = {"weak": True}
    cand = {"key": "form_quality_score", "label": "近績質素分", "feasible": True, "current_value": 60.0,
            "needed_value": 73.9, "current_evidence": ev}
    pair = {"total_gap": 4.68, "top_reasons": [{"label": "騎師分", "contribution": 2.0}], "against": [], "parts": [1] * 50}
    rv = {"pair_autopsy": {
        "case_b": {"counters": {"b_races": 30, "b_top2_placed": 8, "b_third_rank5plus": 4},
                   "cases": [{"meeting": "2026-11-26 Geraldton Race 1-8", "race": 1, "field_size": 11,
                              "remaining_placer": {"name": "Cavalleria", "rank": 5, "sp": 3.6, "pos": 3},
                              "model_4": {"name": "N", "rank": 4}, "pairs": [pair, pair],
                              "counterfactual": {"gap_to_target": 4.68, "top_feasible": [cand], "cheapest_is_weak_evidence": True}}]},
        "case_c": {"counters": {"c_longshot_placers": 5, "c_in_top4": 1, "c_missed": 4},
                   "cases": [dict(pair, below={"name": "Far"}, above={"name": "Near"}, counterfactual={"gap_to_target": 30}),
                             dict(pair, below={"name": "Close"}, above={"name": "X"},
                                  counterfactual={"gap_to_target": 1.2, "top_feasible": [cand], "cheapest_is_weak_evidence": True})]},
        "component_ledger": {"pairs": 100, "right": 65, "components": {
            "stability": {"label": "近績穩定性", "kind": "dimension", "helped_right": 60, "helped_wrong": 20, "decisive_right": 9, "decisive_wrong": 5},
            "draw_feature": {"label": "大場次檔位", "kind": "overlay", "helped_right": 30, "helped_wrong": 20, "decisive_right": 4, "decisive_wrong": 9},
            "form_quality_score": {"label": "近績質素分", "kind": "leaf", "helped_right": 60, "helped_wrong": 20}}}}}
    d = _deep_bc(rv)
    assert d["b"]["cases"][0]["cf"]["fixes"][0] == {"label": "近績質素分", "from": 60.0, "to": 73.9, "weak": True}
    assert "parts" not in d["b"]["cases"][0]["vs_4"]
    assert [x["below"]["name"] for x in d["c"]["cases"]] == ["Close", "Far"] and d["c"]["weak_cheapest"] == 1
    assert [r["label"] for r in d["ledger"]["rows"]] == ["大場次檔位", "近績穩定性"]
    assert _deep_bc({}) is None and _day("hkjc", rv, None)["deep_bc"]["ledger"]["pairs"] == 100


def test_investigate_export_keeps_only_verified_findings():
    from services.learning_board_export import _investigate
    inv = {"status": "ok", "version": "review-investigator-v3", "summary": {"cases": 2, "dropped": 1}, "cases": [
        {"case_ref": {"kind": "a", "meeting": "2026-11-26 Mornington Race 1-8", "race": 1},
         "findings_kept": [{"type": "extraction_error", "claim": "強組比例 9/7", "confidence": "high",
                            "evidence": [{"file": "PRE_horse_7.md", "line": 34, "quote": "x"}]},
                           {"type": "nothing_found", "claim": "-", "evidence": []}],
         "findings_dropped": [{"reason": "quote"}]},
        {"case_ref": {"event": "BKN @ MIL", "leg": "A REB 4+"}, "findings_kept": [{"type": "nothing_found"}]}]}
    out = _investigate(inv)
    assert len(out["cases"]) == 1 and out["cases"][0]["findings"][0]["type"] == "抽取錯誤"
    assert out["cases"][0]["findings"][0]["evidence"] == ["PRE_horse_7.md:34"]
    assert _investigate(None) is None and _investigate({"cases": "x"}) is None
    assert _investigate(dict(inv, version="review-investigator-v1")) is None      # 舊版核實較鬆，唔顯示


def test_export_reads_archived_reviews_and_dedupes(tmp_path):
    """歸檔（reviews/_archive）後 Dashboard 歷史唔縮短；同日兩邊都有就只出一次（原目錄優先）。"""
    live = tmp_path / "reviews" / "hkjc"
    live.mkdir(parents=True)
    arch = tmp_path / "reviews" / "_archive" / "hkjc" / "2026-11"
    arch.mkdir(parents=True)
    for i in range(1, 9):                                  # 8 日全部喺歸檔
        (arch / f"2026-11-{i:02d}.json").write_text(json.dumps({"date": f"2026-11-{i:02d}", "summary": {"races": i}}))
    (arch / "2026-11-08.ai.json").write_text(json.dumps({"status": "ok", "narrative": "歸檔版"}))
    (live / "2026-11-08.json").write_text(json.dumps({"date": "2026-11-08", "summary": {"races": 99}}))   # 同日重複
    (live / "2026-11-20.json").write_text(json.dumps({"date": "2026-11-20", "summary": {"races": 20}}))
    days = export_learning_board(tmp_path)["domains"]["hkjc"]["days"]
    dates = [d["date"] for d in days]
    assert dates == ["2026-11-20", "2026-11-08", "2026-11-07", "2026-11-06", "2026-11-05", "2026-11-04", "2026-11-03"]
    assert len(dates) == len(set(dates))
    d8 = days[1]
    assert d8["summary"]["races"] == 99                    # 原目錄優先
    assert d8["ai"] is not None                            # 歸檔入面嘅 .ai.json 照讀


def test_daily_problem_board_dates_evidence_and_review(tmp_path):
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo

    today = datetime.now(ZoneInfo('Australia/Sydney')).date()
    r = tmp_path / 'reviews' / 'au'
    r.mkdir(parents=True)
    day = today.isoformat()
    (r / f'{day}.json').write_text('{}')
    (r / f'{today - timedelta(days=7)}.json').write_text('{}')
    (r / f'{day}.investigate.json').write_text(json.dumps({'version': 'review-investigator-v3', 'cases': [
        {'findings_kept': [{'type': 'extraction_error', 'claim': 'x' * 300, 'evidence': [{'file': 'PRE.md', 'line': 3}]}] * 9}]}))
    (r / f'{day}.ai.json').write_text(json.dumps({'reviewer': 'sol', 'hypotheses': [
        {'title': 'A', 'direction': 'model_under', 'review': {'worth': True, 'arm': 'a'}},
        {'title': 'B', 'review': {'done_before': 'EXP-1'}},
        {'title': 'C', 'review': {'worth': False, 'note': '不足'}}],
        'rejected_hypotheses': [{'title': 'D', 'rejected': '錯誤'}]}))
    learning = tmp_path / 'learning'
    learning.mkdir()
    (learning / 'hypotheses.jsonl').write_text(json.dumps({'domain': 'au', 'source_day': day, 'title': 'A', 'state': 'covered', 'arm': 'a'}) + '\n')
    board = export_learning_board(tmp_path)['daily_problem_board']['domains']
    assert board['hkjc']['days'] == []
    assert len(board['au']['days']) == 1
    items = board['au']['days'][0]['items']
    assert len(items) == 9 and len(items[0]['text']) == 200
    assert items[0]['evidence'] == ['PRE.md:3'] and items[0]['source'].endswith('.investigate.json')
    assert [i['verdict'] for i in items[5:]] == ['值得驗證；未確認登記 forward', '重複舊實驗：EXP-1', '拒絕：不足', '拒絕：錯誤']


def test_broken_files_and_ledger_are_isolated(tmp_path, monkeypatch):
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo
    today = datetime.now(ZoneInfo("Australia/Sydney")).date()
    r = tmp_path / "reviews" / "nba"
    r.mkdir(parents=True)
    for offset in range(3):
        date = str(today - timedelta(days=offset))
        (r / f"{date}.json").write_text(json.dumps({"date": date}))
    (r / f"{today}.ai.json").write_text(json.dumps({"status": "ok", "hypotheses": [{"review": "bad"}]}))
    yesterday = today - timedelta(days=1)
    (r / f"{yesterday}.investigate.json").write_text("{")
    ledger = tmp_path / "learning" / "hypotheses.jsonl"
    ledger.mkdir(parents=True)  # directory produces an OSError on read
    board = export_learning_board(tmp_path)
    assert board["hypotheses_error"] == "假設帳讀取失敗"
    days = board["domains"]["nba"]["days"]
    assert "error" in days[0] and "error" in days[1] and "error" not in days[2]
    problem = board["daily_problem_board"]["domains"]["nba"]["days"]
    assert [d["investigate_status"] for d in problem] == ["missing", "error", "missing"]
    assert board["generated_at"]


def test_matching_uses_mechanism_and_verified_arm(tmp_path, monkeypatch):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from shared_wong_choi import review_ai
    monkeypatch.setattr(review_ai, "registered_arm_specs", lambda domain: {"a": (["tag:A"], "model_under")})
    day = datetime.now(ZoneInfo("Australia/Sydney")).date().isoformat()
    r = tmp_path / "reviews" / "au"
    r.mkdir(parents=True)
    (r / f"{day}.json").write_text("{}")
    (r / f"{day}.ai.json").write_text(json.dumps({"reviewer": "sol", "hypotheses": [
        {"title": "same", "cohort": ["tag:A"], "direction": "model_under", "review": {"worth": True}},
        {"title": "same", "cohort": ["tag:B"], "direction": "model_under", "review": {"worth": True}},
        {"title": "same", "cohort": ["tag:A"], "direction": "model_over", "review": {"worth": True}}],
        "rejected_hypotheses": [{"title": "bad", "rejected": "規則"}]}))
    ledger = tmp_path / "learning" / "hypotheses.jsonl"
    ledger.parent.mkdir()
    ledger.write_text(json.dumps({"domain": "au", "cohort": ["tag:A"], "direction": "model_under", "state": "covered", "arm": "a"}))
    items = export_learning_board(tmp_path)["daily_problem_board"]["domains"]["au"]["days"][0]["items"]
    assert items[0]["verdict"] == "已登記 forward arm：a"
    assert all("未確認" in x["verdict"] for x in items[1:3])
    assert items[3]["reviewer"] == "Python 規則"
    monkeypatch.setattr(review_ai, "registered_arm_specs", lambda domain: {})
    assert "未確認" in export_learning_board(tmp_path)["daily_problem_board"]["domains"]["au"]["days"][0]["items"][0]["verdict"]


def test_investigation_per_category_and_empty(tmp_path):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    day = datetime.now(ZoneInfo("Australia/Sydney")).date().isoformat()
    r = tmp_path / "reviews" / "au"
    r.mkdir(parents=True)
    (r / f"{day}.json").write_text("{}")
    inv = r / f"{day}.investigate.json"
    inv.write_text(json.dumps({"version": "review-investigator-v3", "cases": [{"findings_kept":
        [{"type": "extraction_error", "claim": "x"}] * 9 + [{"type": "data_gap", "claim": "y"}] * 9}]}))
    result = export_learning_board(tmp_path)["daily_problem_board"]["domains"]["au"]["days"][0]
    assert len(result["items"]) == 10 and result["investigate_status"] == "available"
    inv.write_text(json.dumps({"version": "review-investigator-v3", "cases": []}))
    result = export_learning_board(tmp_path)["daily_problem_board"]["domains"]["au"]["days"][0]
    assert result["items"] == [] and result["investigate_status"] == "available"


def test_partial_investigation_and_broken_ai_are_isolated(tmp_path):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    day = datetime.now(ZoneInfo('Australia/Sydney')).date().isoformat()
    r = tmp_path / 'reviews' / 'au'
    r.mkdir(parents=True)
    (r / f'{day}.json').write_text('{}')
    (r / f'{day}.investigate.json').write_text(json.dumps({'version': 'review-investigator-v3', 'status': 'ok', 'cases': [
        {'error': '搵唔到場次'}, {'findings_kept': [{'type': 'data_gap', 'claim': '已核實'}]}]}))
    (r / f'{day}.ai.json').write_text(json.dumps({'hypotheses': [{'review': '壞資料'}]}))
    result = export_learning_board(tmp_path)['daily_problem_board']['domains']['au']['days'][0]
    assert result['investigate_status'] == 'partial' and result['investigate_failed_cases'] == 1
    assert [i['text'] for i in result['items']] == ['已核實']
    assert result['ai_status'] == 'error'


def test_fallback_and_investigation_counts_shared(tmp_path):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    day = datetime.now(ZoneInfo('Australia/Sydney')).date().isoformat()
    r = tmp_path / 'reviews' / 'au'
    r.mkdir(parents=True)
    (r / f'{day}.json').write_text('{}')
    (r / f'{day}.ai.json').write_text(json.dumps({'status': 'fallback', 'writer': 'python_fallback', 'hypotheses': []}))
    (r / f'{day}.investigate.json').write_text(json.dumps({'version': 'review-investigator-v3', 'cases': [{'error': 'failed'}, {'findings_kept': []}]}))
    board = export_learning_board(tmp_path)
    problem = board['daily_problem_board']['domains']['au']['days'][0]
    legacy = board['domains']['au']['days'][0]
    assert problem['ai_status'] == 'python_fallback'
    for key in ('investigate_status', 'investigate_failed_cases', 'investigate_read_cases'):
        assert problem[key] == legacy[key]
    assert problem['investigate_read_cases'] == 1 and problem['investigate_failed_cases'] == 1


def test_broken_gap_nested_data_only_degrades_gap(tmp_path):
    learning = tmp_path / 'learning'
    learning.mkdir()
    path = learning / 'gap_report.json'
    for bad in (['bad'], {'au': []}, {'au': {'gaps': [{'ongoing_experiments': 'bad'}]}}):
        path.write_text(json.dumps({'domains': bad}))
        board = export_learning_board(tmp_path)
        assert board['status'] == 'valid' and board['daily_problem_board']
        assert any(d.get('error') for d in board['gap_report']['domains'].values())


def test_hypothesis_status_export(tmp_path):
    learning = tmp_path / 'learning'
    learning.mkdir()
    (learning / 'hypotheses.jsonl').write_text(json.dumps({'state': 'watching', 'domain': 'au', 'progress': {'n': 3, 'need_n': 200, 'days': 1, 'need_days': 30}}))
    h = export_learning_board(tmp_path)['hypotheses'][0]
    assert h['progress']['n'] == 3 and h['next_gate'] == 'L3 夠數判'
    assert '等數據' in h['blocked_reason'] and isinstance(h['prior_experiments'], list)


def test_proposals_and_quota_export(tmp_path):
    import sqlite3
    folder = tmp_path / 'learning' / 'proposals' / '2027Q1' / 'au'
    folder.mkdir(parents=True)
    (folder / 'one.json').write_text(json.dumps({'quarter': '2027Q1', 'domain': 'au', 'arm_id': 'one', 'status': 'queued_power'}))
    with sqlite3.connect(tmp_path / 'learning' / 'registrations.sqlite') as db:
        db.execute('CREATE TABLE slots (month TEXT, domain TEXT, arm_id TEXT, manifest_sha256 TEXT, registered_at TEXT)')
        db.execute('INSERT INTO slots VALUES (?,?,?,?,?)', ('2026-12', 'au', 'one', 'a' * 64, 'now'))
    summary = export_learning_board(tmp_path)['proposal_summary']
    assert summary['proposals'][0]['status'] == 'queued_power'
    assert summary['quota']['committed'][0]['arm_id'] == 'one'


def test_problem_board_separates_design_before_limiting(tmp_path):
    import json
    from backend.services.learning_board_export import export_learning_board
    from datetime import datetime
    from zoneinfo import ZoneInfo
    # 問題板只收悉尼最近 7 日；寫死日期會隨時間失效（2026-12-16 鎖住 release）
    day = datetime.now(ZoneInfo('Australia/Sydney')).date().isoformat()
    r = tmp_path / 'reviews' / 'au'
    r.mkdir(parents=True)
    (r / (day + '.json')).write_text(json.dumps({'date': day, 'meetings': []}))
    findings = [{'type': 'data_gap', 'field': 'trial_score', 'claim': '舊報告只有 disabled_neutral 60，缺少結構化資料'}]
    findings.append({'type': 'data_gap', 'field': 'performance_quality_score', 'claim': 'consistency_fallback'})
    findings += [{'type': 'data_gap', 'field': 'other', 'claim': str(i)} for i in range(7)]
    (r / (day + '.investigate.json')).write_text(json.dumps({'version': 'review-investigator-v3', 'status': 'ok', 'cases': [{'findings_kept': findings}]}))
    result = export_learning_board(tmp_path)['daily_problem_board']['domains']['au']['days'][0]
    assert result['total'] == 8 and result['counts']['數據缺口'] == 8 and len(result['items']) == 5
    assert result['design_count'] == 1 and result['design_items'][0]['reason'] == '沿用穩定性'


def test_dimension_check_is_read_directly_and_trimmed(tmp_path):
    folder = tmp_path / 'learning' / 'dimension_checks'
    folder.mkdir(parents=True)
    path = folder / 'hkjc.json'
    path.write_text(json.dumps({'races': 9, 'leaves': [1], 'dimensions': [{'label': '檔位', 'conclusion': '有用', 'removal': {}}]}))
    board = export_learning_board(tmp_path)['dimension_check']
    assert board['races'] == 9 and 'leaves' not in board
    assert board['dimensions'] == [{'label': '檔位', 'conclusion': '有用', 'multiplier': None, 'venue': None}]
    assert board['daily'] == []
    daily = folder / 'hkjc_daily' / 'r1'
    daily.mkdir(parents=True)
    (daily / '_last.json').write_text(json.dumps({'day': 'x', 'conclusion': '唔應該出'}))
    for name, day in (('a', '2026-12-24'), ('b', '2026-12-25')):
        (daily / f'{name}.json').write_text(json.dumps({'label': name, 'conclusion': '未證實', 'finished': day, 'total': 8, 'checks': {}}))
    rows = export_learning_board(tmp_path)['dimension_check']['daily']
    assert [r['label'] for r in rows] == ['b', 'a'] and 'checks' not in rows[0] and rows[0]['platform'] == '香港馬'
    au = folder / 'au_daily' / 'a1'
    au.mkdir(parents=True)
    (au / 'c.json').write_text(json.dumps({'label': 'c', 'conclusion': '有線索', 'finished': '2026-12-26', 'total': 9}))
    assert [(r['platform'], r['label']) for r in export_learning_board(tmp_path)['dimension_check']['daily']][-1] == ('澳洲馬', 'c')
    (au / 'c.json').unlink()
    path.write_text('壞咗')
    assert len(export_learning_board(tmp_path)['dimension_check']['daily']) == 2
    for f in daily.glob('*.json'):
        f.unlink()
    assert export_learning_board(tmp_path)['dimension_check'] is None


def test_colab_next_steps_card_rows(tmp_path):
    path = tmp_path / 'learning' / 'colab_next_steps.json'
    path.parent.mkdir(parents=True)
    assert export_learning_board(tmp_path)['colab_next_steps'] == []
    path.write_text(json.dumps({'seen': ['x'], 'items': [{'title': str(i), 'next': 'drop', 'next_text': '放低', 'by': 'python'} for i in range(20)]}))
    rows = export_learning_board(tmp_path)['colab_next_steps']
    assert len(rows) == 12 and rows[0]['title'] == '0' and 'by' not in rows[0]
    path.write_text('[]')
    assert export_learning_board(tmp_path)['colab_next_steps'] == []


def test_weekly_scorecards_latest_six_and_bad_files_skipped(tmp_path):
    folder = tmp_path / 'learning' / 'weekly_scorecards'
    folder.mkdir(parents=True)
    assert export_learning_board(tmp_path)['weekly_scorecards'] == []
    for i in range(1, 9):
        (folder / f'2026-12-0{i}.json').write_text(json.dumps({'day': f'2026-12-0{i}', 'name': '香港馬', 'ok': i != 6, 'notify': 'pending' if i == 7 else 'sent', 'sections': [['線索', ['甲']]] + (['bad'] if i == 5 else []), 'todo': [], 'gap': {}}))
    (folder / '2026-12-08.json').write_text('[]')
    (folder / '_warned.json').write_text('{}')
    rows = export_learning_board(tmp_path)['weekly_scorecards']
    assert [r['day'][-1] for r in rows] == list('87654321') and rows[0]['todo'] == ['檔案損壞，要重新產生'] and rows[0]['ok'] is False
    assert rows[1]['sections'] == [['線索', ['甲']]] and 'gap' not in rows[1]
    assert [(r['ok'], r['todo']) for r in rows[1:4]] == [(False, ['Telegram 通知未確認送到']), (False, ['檢查未過，睇下面內容']), (False, ['檔案損壞，要重新產生'])]
    assert (rows[4]['ok'], rows[4]['todo']) == (True, [])


def test_text_the_dashboard_cannot_write_is_treated_as_unreadable(tmp_path):
    bad = tmp_path / "x.json"
    bad.write_text('{"name": "\\ud800"}')
    from services import learning_board_export as board
    assert board._read(bad) is None


def test_rebuilt_scorecard_preserves_observation_time(tmp_path):
    folder = tmp_path / 'learning' / 'weekly_scorecards'
    folder.mkdir(parents=True)
    card = {'day': '2026-12-21', 'name': '香港馬', 'ok': True, 'notify': 'sent', 'sections': [], 'todo': [], 'rebuilt': True, 'generated_at': '2026-12-23T01:00:00+11:00'}
    (folder / '2026-12-21.json').write_text(json.dumps(card))
    row = export_learning_board(tmp_path)['weekly_scorecards'][0]
    assert row['rebuilt'] is True and row['generated_at'] == card['generated_at']
def test_racing_reconciliation_meetings_are_exported():
    from services.learning_board_export import _day
    rv = {'reconciliation': {'ok': False, 'meetings': [
        {'meeting': 'Kilcoy', 'missing': 7, 'reason_text': '全場快照遲過截止（最早 11:39）'},
        {'meeting': '其他', 'missing': 0, 'reason_text': '預測唔齊'},
    ]}}
    result = _day('au', rv, None)
    assert result['reconciliation_meetings'] == [
        {'meeting': 'Kilcoy', 'missing': 7, 'reason_text': '全場快照遲過截止（最早 11:39）'}]


def test_reconciliation_export_legacy_and_private_errors():
    from services.learning_board_export import _day
    rv = {'reconciliation': {'meetings': [
        {'meeting': 'old', 'missing': 1, 'reason': 'no_snapshot'},
        {'meeting': 'broken', 'missing': 1, 'reason': '封存快照壞咗：/Users/imac/private/manifest.json',
         'reason_text': '封存快照壞咗：/Users/imac/private/manifest.json'},
    ]}}
    rows = _day('au', rv, None)['reconciliation_meetings']
    assert rows[0]['reason_text'] == '未有合資格快照（舊覆盤未細分）'
    assert rows[1]['reason_text'] == '封存快照損壞／讀取失敗'


def test_export_shows_no_result_coverage_and_hides_outdated_ai(tmp_path):
    folder = tmp_path / "reviews" / "au"
    folder.mkdir(parents=True)
    day = "2027-01-01"
    (folder / f"{day}.json").write_text(json.dumps({"date": day, "reconciliation": {
        "ok": True, "meetings": [{"meeting": "Example", "missing": 0, "reason": "no_results"}]}}))
    (folder / f"{day}.ai.json").write_text(json.dumps({"status": "ok", "narrative": "舊數字",
                                                       "review_sha256": "old"}))
    row = export_learning_board(tmp_path)["domains"]["au"]["days"][0]
    assert row["reconciliation_ok"] is True
    assert row["result_coverage"] == ["Example（冇賽果，原因未能核實）"]
    assert "ai" not in row and "待更新" in row["error"]


def test_unreadable_review_cannot_borrow_another_days_ai_digest(tmp_path):
    import hashlib
    folder = tmp_path / "reviews" / "au"
    folder.mkdir(parents=True)
    contents = '{"date":"2027-01-02"}'
    (folder / "2027-01-02.json").write_text(contents)
    (folder / "2027-01-01.json").write_text("{")
    (folder / "2027-01-01.ai.json").write_text(json.dumps({
        "status": "ok", "narrative": "另一日", "review_sha256": hashlib.sha256(contents.encode()).hexdigest()}))
    rows = export_learning_board(tmp_path)["domains"]["au"]["days"]
    failed = next(row for row in rows if row["date"] == "2027-01-01")
    assert "ai" not in failed and "覆盤檔" in failed["error"]
