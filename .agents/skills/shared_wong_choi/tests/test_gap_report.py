"""改善空間清單：欄缺口、已停用／一直空分開、舊 REJECT 去重、觀察中假設。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[1]))

import gap_report as G  # noqa: E402


def _rows(field, fills, src="leaf", weak=None):
    return [{"week": f"2026-W{40 + i}", "source": src, "field": field, "fill_rate": f, "n": 100,
             **({"weak_rate": weak} if weak is not None else {})} for i, f in enumerate(fills)]


def test_field_gaps_classifies():
    rows = (_rows("ok", [1, 1, 1, 1, 1]) + _rows("low", [0.5] * 5) + _rows("dropped", [1, 1, 0.9, 0.7, 0.6])
            + _rows("retired", [1, 1, 0, 0, 0]) + _rows("never", [0] * 5) + _rows("weak", [1] * 5, src="evidence", weak=0.7))
    g = G.field_gaps(rows, [{"field": "retired", "reason": "r", "exp": "EXP-1"}])
    names = [x["field"] for x in g["gaps"]]
    assert set(names) == {"low", "dropped", "weak", "never"}                    # 一直空都係缺口
    assert g["known_retired_hidden"] == ["retired"]                              # 只有確認清單先隱藏
    g2 = G.field_gaps(rows)
    assert "retired" in [x["field"] for x in g2["gaps"]]                        # 冇登記 = 照報


def test_known_list_wildcard_and_file():
    assert G._is_known("season_rate_v2_prob_S", [{"field": "season_rate_*"}])
    assert not G._is_known("availability.espn_level", G.known_retired("nba"))
    assert G._is_known("availability.official_level", G.known_retired("nba"))   # EXP-20261127-02 量度後確認停用
    assert G._is_known("proven_class_feature", G.known_retired("au"))           # EXP-20261113-22 退役
    assert G._is_known("evidence.profiles.aces.<id1>.ace_rate", G.known_retired("tennis"))
    assert not G._is_known("evidence.profiles.serve_return.<id1>.serve.ace_count", G.known_retired("tennis"))
    assert G._is_known("prop_training.opportunity_history_status", G.known_retired("nba"))
    assert G._is_known("prop_training.inputs.opportunity.potential_ast_per_min", G.known_retired("nba"))
    assert G._is_known("prop_training.source_refs.player_base.status", G.known_retired("nba"))
    assert not G._is_known("prop_training.opportunity_status", G.known_retired("nba"))
    assert not G._is_known("prop_training.source.artifact", G.known_retired("nba"))
    for field in ("p_3pm_bb", "p_3pm_bb_reason", "p_3pm_bb_formula", "fg3m.p_3pm_bb", "fg3m.p_3pm_bb_formula"):
        assert G._is_known(field, G.known_retired("nba"))                        # EXP-20261212-02 停（D13）
    assert not G._is_known("p_final", G.known_retired("nba"))
    for dom in ("au", "hkjc", "nba", "tennis"):
        known = G.known_retired(dom)
        assert known and all(k.get("reason") and k.get("exp") for k in known)   # 讀唔到唔可以 all([]) 過關


def test_field_missing_in_latest_week_is_gap():
    rows = _rows("vanished", [1, 1, 1, 1]) + _rows("ok", [1, 1, 1, 1, 1])
    g = G.field_gaps(rows)
    assert [x["field"] for x in g["gaps"]] == ["vanished"] and "冇咗" in g["gaps"][0]["why"]


def test_old_rejects_dedupe_and_domain(tmp_path):
    idx = tmp_path / "INDEX.md"
    idx.write_text("\n".join([
        "- [EXP-20260801-01](x.md) — AU 某某（REJECT）",
        "| [EXP-20260801-01](x.md) | 2026-08-01 | AU | 某某 | **REJECT** |",
        "- [EXP-20260802-02](y.md) — Tennis 某某 REJECT",
        "- [EXP-20261120-03](z.md) — HKJC 太新 REJECT",
        "- [EXP-20260803-04](w.md) — AU KEEP 唔係 reject"]), encoding="utf-8")
    r = G.old_rejects("2026-11-26", idx)
    assert [x["id"] for x in r["au"]] == ["EXP-20260801-01"] and [x["id"] for x in r["tennis"]] == ["EXP-20260802-02"]
    assert "hkjc" not in r


def test_old_rejects_hides_recently_reevaluated(tmp_path):
    idx = tmp_path / "INDEX.md"
    idx.write_text("\n".join([
        "| [EXP-20261127-30](a.md) | 2026-11-27 | AU | 重評 EXP-20260801-01、EXP-20260801-02 | **REJECT 維持**：交 EXP-20260801-03 forward |",
        "| [EXP-20260801-01](x.md) | 2026-08-01 | AU | 甲 | **REJECT** |",
        "| [EXP-20260801-02](y.md) | 2026-08-01 | AU | 乙 | **REJECT** |",
        "| [EXP-20260801-03](z.md) | 2026-08-01 | AU | 丙 | **REJECT** |",
        "| [EXP-20260701-09](o.md) | 2026-07-01 | AU | 重評 EXP-20260601-05 | **REJECT** |",
        "| [EXP-20260601-05](p.md) | 2026-06-01 | AU | 丁 | **REJECT** |"]), encoding="utf-8")
    ids = [x["id"] for x in G.old_rejects("2026-11-27", idx)["au"]]
    assert "EXP-20260801-01" not in ids and "EXP-20260801-02" not in ids    # 60 日內重評過
    assert "EXP-20260801-03" in ids                                         # 只係判決欄提到，唔算重評
    assert "EXP-20260601-05" in ids and "EXP-20260701-09" in ids             # 重評本身都舊咗 = 照列


def test_build_handles_domain_errors(monkeypatch, tmp_path):
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path))
    monkeypatch.setattr(G, "_racing_rows", lambda p: (_ for _ in ()).throw(OSError("no disk")))
    seen = []
    monkeypatch.setattr(G, "_sports_rows", lambda d, t: seen.append(t) or _rows("x", [0.3] * 3))
    (tmp_path / "learning").mkdir()
    (tmp_path / "learning" / "hypotheses.jsonl").write_text(json.dumps({"id": "H1", "state": "watching", "domain": "au"}) + "\n"
                                                           + json.dumps({"id": "H2", "state": "covered"}) + "\n")
    r = G.build("2026-11-26")
    assert "error" in r["domains"]["au"] and r["domains"]["nba"]["gaps_total"] == 1
    assert [h["id"] for h in r["watching_hypotheses"]] == ["H1"]
    assert "唔准講" in r["rule"]
    assert seen == ["2026-11-26", "2026-11-26"] and r["date"] == "2026-11-26"   # 補跑舊日期：sports 都用同一個 today


def test_old_rejects_ignores_reevaluation_after_today(tmp_path):
    idx = tmp_path / "INDEX.md"
    idx.write_text("\n".join([
        "| [EXP-20261127-30](a.md) | 2026-11-27 | AU | 重評 EXP-20260801-01 | **REJECT** |",
        "| [EXP-20260801-01](x.md) | 2026-08-01 | AU | 甲 | **REJECT** |"]), encoding="utf-8")
    assert [x["id"] for x in G.old_rejects("2026-11-26", idx)["au"]] == ["EXP-20260801-01"]   # 重評喺 today 之後
    assert "au" not in G.old_rejects("2026-11-27", idx)


def test_source_lag_is_gap():
    rows = [{"week": "2026-W48", "source": "daily", "field": "source_lag.tml", "n": 1, "fill_rate": 1.0, "mean": 31.0},
            {"week": "2026-W48", "source": "daily", "field": "source_lag.te", "n": 1, "fill_rate": 1.0, "mean": 1.0}]
    g = G.field_gaps(rows)
    assert [x["field"] for x in g["gaps"]] == ["source_lag.tml"] and "31 日" in g["gaps"][0]["why"]


def _wk(week, field, fill, src="results_csv"):
    return {"week": week, "source": src, "field": field, "fill_rate": fill, "n": 100}


def test_current_unfinished_week_is_ignored():
    # 2026-11-30 係週一 = W49 未完；W49 得部分欄 → 唔可以當「冇咗」
    rows = [_wk(w, f, 1.0) for w in ("2026-W47", "2026-W48") for f in ("Horse", "Pos")] + [_wk("2026-W49", "Horse", 1.0)]
    g = G.field_gaps(rows, today="2026-11-30")
    assert g["week"] == "2026-W48" and g["gaps"] == []
    assert G.field_gaps(rows, today="2026-12-07")["gaps_total"] == 1               # W49 完結後 Pos 真係冇咗 → 報


def test_lagged_time_only_judged_three_weeks_back():
    # 2026-11-30 週一：field_health 成熟週 = 今週一往前 3 週 = W46
    rows = [_wk(w, "Time", 1.0 if w <= "2026-W46" else 0.2) for w in ("2026-W43", "2026-W44", "2026-W45", "2026-W46", "2026-W47", "2026-W48")]
    rows += [_wk(w, "Pos", 1.0) for w in ("2026-W43", "2026-W44", "2026-W45", "2026-W46", "2026-W47", "2026-W48")]
    assert G.field_gaps(rows, today="2026-11-30")["gaps"] == []                    # 最近 W47–48 未補齊唔算
    rows2 = [_wk(w, "Time", 0.2) for w in ("2026-W43", "2026-W44", "2026-W45", "2026-W46", "2026-W47", "2026-W48")]
    assert [x["field"] for x in G.field_gaps(rows2, today="2026-11-30")["gaps"]] == ["Time"]   # ≥3 週前仍低 = 真缺口


def test_numeric_id_segments_never_reported():
    f = "evidence.profiles.serve_return.7.serve.hold_rate"
    rows = [_wk("2026-W46", f, 0.9, "daily"), _wk("2026-W47", f, 0.9, "daily"), _wk("2026-W47", "x", 1, "daily"), _wk("2026-W48", "x", 1, "daily")]
    assert G.field_gaps(rows, today="2026-11-30")["gaps"] == []
    g = G.field_gaps([_wk("2026-W47", "evidence.profiles.serve_return.<id1>.hold", 0.5, "daily")], today="2026-11-30")
    assert g["gaps_total"] == 1                                                    # 正規化後嘅 <id1> 欄照報


def test_event_and_conditional_fields_not_gaps():
    rows = (_rows("換騎", [0.5] * 5, src="adjustment") + _rows("人馬歷史", [0.5] * 5, src="adjustment")
            + _rows("evidence.quote.line", [0.4] * 5, src="daily") + _rows("real", [0.5] * 5, src="adjustment"))
    # 人馬歷史唔係事件欄：只睇近 6 場係窗口設計，係真缺口（Opus 2026-11-30；A/B 補緊）
    assert sorted(x["field"] for x in G.field_gaps(rows, today="2026-11-30")["gaps"]) == ["real", "人馬歷史"]


def test_lagged_time_disappearing_in_mature_week_is_reported_not_masked_by_older_week():
    """Sol：成熟週 W46（同 field_health.trend 一樣計）整欄 Time 消失，唔准退返舊週當健康 → 列未判。"""
    weeks = ("2026-W43", "2026-W44", "2026-W45", "2026-W46", "2026-W47", "2026-W48")
    rows = [_wk(w, "Time", 1.0) for w in ("2026-W43", "2026-W44", "2026-W45")]   # W46 起 Time 完全冇紀錄
    rows += [_wk(w, "Pos", 1.0) for w in weeks]
    g = G.field_gaps(rows, today="2026-11-30")
    assert [x["field"] for x in g["gaps"]] == ["Time"] and "未判（缺 2026-W46 資料）" in g["gaps"][0]["why"]
    assert "results_csv:Time" not in g["healthy"]
    # 成熟週有 Time 就照舊唔報；從來冇過 Time 都唔當消失
    ok = rows + [_wk("2026-W46", "Time", 0.95)]
    assert G.field_gaps(ok, today="2026-11-30")["gaps"] == []
    assert G.field_gaps([r for r in rows if r["field"] != "Time"], today="2026-11-30")["gaps"] == []


def test_lagged_mature_week_wholly_missing_is_unjudged_not_older_week():
    """成熟週 W46 全域冇資料（所有欄都冇）：以前會退去 W45 當健康；而家同 field_health 一樣判 W46 → 未判。"""
    weeks = ("2026-W43", "2026-W44", "2026-W45", "2026-W47", "2026-W48")
    rows = [_wk(w, f, 1.0) for w in weeks for f in ("Time", "Pos")]
    gap, = G.field_gaps(rows, today="2026-11-30")["gaps"]
    assert gap["field"] == "Time" and "未判（缺 2026-W46 資料）" in gap["why"]
    import field_health as FH
    assert FH._expected_check_week("2026-W48", "results_csv", "Time", G.Date(2026, 11, 30)) == "2026-W46"


def test_related_experiments_require_field_and_ongoing_overrides_reject(tmp_path):
    (tmp_path / 'EXP-20260801-01-reject.md').write_text('HKJC 人馬歷史 REJECT', encoding='utf-8')
    (tmp_path / 'EXP-20260801-02-unrelated.md').write_text('HKJC 場地偏差 REJECT', encoding='utf-8')
    ongoing = tmp_path / 'EXP-20261201-20-current.md'
    ongoing.write_text('# HKJC 人馬歷史\n- **狀態**：NEEDS MORE TESTING。\n', encoding='utf-8')
    domains = {'hkjc': {'gaps': [{'field': '人馬歷史'}, {'field': 'other'}]}}
    rejects = {'hkjc': [{'id': 'EXP-20260801-01'}, {'id': 'EXP-20260801-02'}]}
    G.attach_experiments(domains, rejects, tmp_path)
    a, b = domains['hkjc']['gaps']
    assert a['ongoing_experiments'] == ['EXP-20261201-20'] and 'related_rejects' not in a
    assert 'related_rejects' not in b
    ongoing.unlink()
    G.attach_experiments(domains := {'hkjc': {'gaps': [{'field': '人馬歷史'}]}}, rejects, tmp_path)
    assert domains['hkjc']['gaps'][0]['related_rejects'] == ['EXP-20260801-01']
    assert G._experiment_status('狀態：REJECT；進行中') is None
    assert G._experiment_status('正文提及 NEEDS MORE TESTING') is None
    assert not G._field_mentioned('trial_score_extra', 'trial_score')


def test_tennis_surface_is_inferred_information_and_id2_explained():
    surface = 'evidence.profiles.serve_return.<id1>.surface'
    missing = 'evidence.profiles.serve_return.<id2>.serve.hold_rate'
    rows = [_wk('2026-W49', surface, 0.04, 'daily'), _wk('2026-W49', missing, 0.33, 'daily')]
    g = G.field_gaps(rows, today='2026-12-07')
    assert [x['field'] for x in g['gaps']] == [missing]
    assert 'TML 只有 ATP（含 Challenger），冇 WTA／ITF' in g['gaps'][0]['why']
    assert g['information'][0]['fallback_rate_inferred'] == 0.96
    assert '冇指定場地' in g['information'][0]['why']


def test_tml_freshness_uses_success_not_content_or_failed_run(tmp_path):
    import sqlite3
    db = tmp_path / 'tennis.db'
    with sqlite3.connect(db) as con:
        con.execute('CREATE TABLE player_match_history (source_provider TEXT, match_date TEXT)')
        con.execute("INSERT INTO player_match_history VALUES ('tennismylife_history', '2026-11-23')")
    folder = tmp_path / 'runs' / 'tennis' / '2026-12-07' / 'daily' / 'run1'
    folder.mkdir(parents=True)
    def manifest(name, stamp, status):
        (folder / name).write_text(json.dumps({'completed_at': stamp, 'analysis': {'stage_timings': [
            {'stage': 'history_lowtier', 'status': status}]} }))
    manifest('attempt-1.json', '2026-12-07T07:00:00Z', 'ok')
    manifest('attempt-2.json', '2026-12-07T08:00:00Z', 'failed')
    manifest('attempt-3.json', '2026-12-08T08:00:00Z', 'ok')
    (folder / 'attempt-4.json').write_text(json.dumps({'completed_at': None}))
    (folder / 'attempt-5.json').write_text(json.dumps({'completed_at': '2026-12-07T07:30:00Z', 'analysis': {
        'stage_timings': [{'stage': 'history_lowtier', 'status': 'ok'}], 'warnings': [
            {'source': 'history_lowtier', 'warning': 'identity_conflicts_summary', 'held_identity_conflicts': 7},
            {'source': 'history_lowtier', 'warning': 'identity_conflict_held'}]}}))
    info = G.tml_freshness('2026-12-07', tmp_path, db)
    assert info['lag_days'] == 0 and info['latest_content_date'] == '2026-11-23'
    assert info['last_success_at'].startswith('2026-12-07T07:30')
    assert info['held_identity_conflicts'] == 7
    assert G.tml_freshness('2026-12-06', tmp_path, db)['lag_days'] is None
    g = G.field_gaps([_wk('2026-W49', info['field'], 1, 'daily') | {'mean': 12}], today='2026-12-07')
    assert g['gaps_total'] == 0


def test_tennis_profile_breakdown_counts_distinct_players_and_id2(tmp_path, monkeypatch):
    import sqlite3
    import sys
    import types
    db = tmp_path / 'tennis.db'
    ev = {'profiles': {'serve_return': {
        '10': {'surface': 'Hard', 'serve': {'hold_rate': .8, 'ace_count': 3}},
        '2': {'surface': None, 'serve': {'hold_rate': None, 'ace_count': None}}}}}
    with sqlite3.connect(db) as con:
        con.execute('CREATE TABLE prop_tracker (id INTEGER, match_id INTEGER, match_date TEXT, priced_at TEXT, pricing_evidence_json TEXT)')
        for i in (1, 2):
            con.execute('INSERT INTO prop_tracker VALUES (?, 5, ?, ?, ?)',
                        (i, '2026-12-01', '2026-11-30T00:00:00Z', json.dumps(ev)))
    fake = types.ModuleType('tennis_wc.pricing.props')
    fake._match_meta = lambda *args: {'surface': 'Hard', 'tournament_name': 'X', 'tournament_level': 'X'}
    fake.tier_of = lambda *args: 'CHALLENGER'
    monkeypatch.setitem(sys.modules, 'tennis_wc.pricing.props', fake)
    result = G.tennis_profile_breakdown('2026-W49', db)['by_tier']['CHALLENGER']
    assert result['players'] == 2 and result['id2_players'] == 1
    assert result['id2_hold_available'] == 1
    assert result['fixture_surface_known'] == 2 and result['used_surface'] == 1
    assert result['insufficient_surface_samples'] == 1


def test_gap_marks_missing_applicable_days_and_does_not_compare_denominators():
    rows = _rows("p_3pm_bb", [1.0, .5], src="daily")
    rows[-1].update(scope="fg3m", scope_missing_dates=["2026-10-09"])
    gap, = G.field_gaps(rows, today="2026-12-20")["gaps"]
    assert "10-09" in gap["why"] and "三分球" in gap["why"]
    assert "跌到" not in gap["why"]
    rows[0]["scope"] = "fg3m"
    gap, = G.field_gaps(rows, today="2026-12-20")["gaps"]
    assert "跌到" not in gap["why"]
    rows[-1].update(fill_rate=None, n=0)
    gap, = G.field_gaps(rows, today="2026-12-20")["gaps"]
    assert gap["fill_rate"] is None and "三分球" in gap["why"]


def test_first_same_scope_week_can_report_drops_before_eight_weeks():
    rows = _rows("p_3pm_bb", [.15, None, .99, .94, .6], src="daily")
    for r in rows[1:]:
        r["scope"] = "fg3m"
    gap, = G.field_gaps(rows[::-1], today="2026-12-20")["gaps"]
    assert "跌到" not in gap["why"]
    assert "2026-W40" not in gap["why"]


def test_drop_uses_exact_eight_week_baseline_and_matching_scope():
    rows = [dict(week=w, field='f', source='s', fill_rate=v, weak_rate=0, n=100, scope=s)
            for w, v, s in [('2026-W36', .99, 'a'), ('2026-W43', .90, 'a'), ('2026-W51', .72, 'a')]]
    result = G.field_gaps(rows, today='2026-12-26')
    gap, = result['gaps']
    assert '填充率' in gap['why'] and '跌到' not in gap['why']
    rows[1]['fill_rate'] = .95
    assert '2026-W43' in G.field_gaps(rows, today='2026-12-26')['gaps'][0]['why']
    rows[1]['scope'] = 'b'
    gap, = G.field_gaps(rows, today='2026-12-26')['gaps']
    assert '跌到' not in gap['why']
    assert G.field_gaps(rows, today='2026-12-26')['baseline_missing']['s:f'] == '2026-W43'
    assert G.field_gaps(rows[::-1], today='2026-12-26') == G.field_gaps(rows, today='2026-12-26')
