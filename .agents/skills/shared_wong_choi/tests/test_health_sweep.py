"""每週健康巡查：原文區塊、Python 核實（剔走 AI 講錯）、輸出。唔會真叫 AI。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[1]))

import pytest

import health_sweep as H  # noqa: E402

SAMPLE = {"id": "au|M|R1|3", "platform": "au", "horse": "Irish Master",
          "raw": "【Racecard】\n3. Irish Master (6)\nTrainer: Mark & Levi Kavanagh | Jockey: Joe Bowditch | Weight: 59.5kg",
          "ours": {"barrier": 6, "weight": 58.5, "jockey": "Joe Bowditch", "trainer": "Mark & Levi Kavanagh"}}
HEALTH = {"au": [{"week": "2026-W48", "source": "leaf", "field": "trial_score", "fill_rate": 0.4},
                 {"week": "2026-W45", "source": "leaf", "field": "trial_score", "fill_rate": 0.95}], "hkjc": []}


def test_block_extracts_one_horse():
    text = "1. A (1)\nx\n2. B (2)\ny\n3. C (3)\nz\n10. J (10)\nj\n11. K (11)\nk"
    assert H._block(text, r"^2\. ", r"^\d+\. ") == "2. B (2)\ny\n"
    assert H._block(text, r"^10\. ", r"^\d+\. ") == "10. J (10)\nj\n"        # 兩位數馬號（Sol）
    assert H._block(text, r"^1\. ", r"^\d+\. ") == "1. A (1)\nx\n"
    assert H._block(text, r"^9\. ", r"^\d+\. ") is None


def test_verify_keeps_only_grounded_mismatches():
    res = {"spot_checks": [
        {"id": "au|M|R1|3", "field": "weight", "ours": "58.5", "raw": "Weight: 59.5kg", "verdict": "mismatch"},   # 真
        {"id": "au|M|R1|3", "field": "jockey", "ours": "Joe Bowditch", "raw": "Jockey: Someone Else", "verdict": "mismatch"},  # 原文冇
        {"id": "au|M|R1|3", "field": "barrier", "ours": "7", "raw": "(6)", "verdict": "mismatch"},                   # 我哋唔係 7
        {"id": "au|X|R9|1", "field": "weight", "ours": "1", "raw": "x", "verdict": "mismatch"},                      # 樣本唔存在
        {"id": "au|M|R1|3", "field": "trainer", "verdict": "unclear"}],
        "field_health": [{"platform": "au", "field": "trial_score (leaf)", "issue": "由 0.95 跌到 0.4"},
                         {"platform": "au", "field": "trial_score", "issue": "由 0.95 跌到 0.12"},
                         {"platform": "au", "field": "made_up", "issue": "x"}]}
    v = H.verify(res, [SAMPLE], HEALTH)
    assert [c["field"] for c in v["confirmed_mismatches"]] == ["weight"]
    assert len(v["rejected_claims"]) == 3 and len(v["unclear"]) == 1
    assert [t["issue"] for t in v["trend_flags"]] == ["由 0.95 跌到 0.4"] and len(v["rejected_trends"]) == 2


def test_outputs():
    ok = {"status": "ok", "date": "2026-11-30", "window": ["2026-11-23", "2026-11-30"], "samples": 40, "checked_by": "Hydrogen",
          "confirmed_mismatches": [], "rejected_claims": [], "unclear": [], "trend_flags": []}
    assert "全部對得上" in H.telegram_text(ok)
    bad = dict(ok, confirmed_mismatches=[{"id": "au|M|R1|3", "field": "weight", "ours_actual": 58.5, "raw": "59.5kg"}])
    assert "要 Opus 跟進" in H.telegram_text(bad) and "59.5kg" in H.render_md(bad)
    assert "AI 巡查失敗" in H.telegram_text({"status": "ai_failed", "error": "429"})


def test_empty_quote_is_not_confirmation():
    res = {"spot_checks": [{"id": "au|M|R1|3", "field": "weight", "ours": "58.5", "raw": "", "verdict": "mismatch"}]}
    v = H.verify(res, [SAMPLE], HEALTH)
    assert not v["confirmed_mismatches"] and v["rejected_claims"]


def test_no_samples_not_ok(monkeypatch):
    monkeypatch.setattr(H, "sample_platform", lambda *a, **k: ([], {}))
    monkeypatch.setattr(H, "field_health_table", lambda p, **k: [])
    monkeypatch.setattr(H, "run_ai", lambda *a, **k: (_ for _ in ()).throw(AssertionError("唔應該叫 AI")))
    assert H.build(5, 1, "2026-11-30")["status"] == "no_samples"


def test_disabled_or_dry_run_telegram_does_not_write_sent_marker(tmp_path, monkeypatch):
    """Regression（審計 htele #4）：disabled／dry_run 係 ok=True 但 0 條發出，唔可以寫 .telegram-sent。"""
    from types import SimpleNamespace
    sys.path.insert(0, str(H.RACING))
    import racing_telegram as T
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path / "control"))
    monkeypatch.setitem(sys.modules, "system_scorecard",
                        SimpleNamespace(collect=lambda root: {}, text=lambda data: "成績表"))
    r = {"status": "no_samples", "date": "2026-11-30", "generated_at": "2026-11-30T00:00:00+00:00",
         "checked_by": None, "error": "測試"}
    monkeypatch.setattr(H, "build", lambda *a, **k: dict(r))
    marker = tmp_path / ".2026-11-30.telegram-sent"
    for reply in ({"ok": True, "status": "disabled", "sent_parts": 0},
                  {"ok": True, "status": "dry_run", "sent_parts": 1, "parts": ["x"]}):
        monkeypatch.setattr(T, "send_message", lambda msg, **kw: reply)
        H.main(["--telegram", "--output-dir", str(tmp_path)])
        assert not marker.exists()
    monkeypatch.setattr(T, "send_message", lambda msg, **kw: {"ok": True, "status": "sent", "sent_parts": 1,
                                                              "total_parts": 1, "sent_targets": 1})
    H.main(["--telegram", "--output-dir", str(tmp_path)])
    assert marker.exists()


def test_telegram_strips_urls():
    bad = {"status": "ok", "samples": 2, "checked_by": "Hydrogen", "trend_flags": [],
           "confirmed_mismatches": [{"id": "x", "field": "weight", "ours_actual": 1, "raw": "see https://evil.example/x"}]}
    assert "https" not in H.telegram_text(bad) and "網址已刪" in H.telegram_text(bad)


def test_luna_fallback_uses_codex_provider(monkeypatch, tmp_path):
    """Gemini 失敗退 Terra／Luna 一定要 `--provider codex`（`run quick` 預設係 Hydrogen low）。"""
    calls = []

    class P:
        returncode, stdout, stderr = 1, "", "fail"
    monkeypatch.setattr(H.subprocess, "run", lambda cmd, **k: calls.append(cmd) or P())
    H.run_ai({"spot_checks": [], "field_health": {}})
    assert [c[c.index("run") + 1] for c in calls] == ["third", "analyze", "quick", "agy_sonnet"]
    assert "--provider" not in calls[0]
    assert calls[1][calls[1].index("--provider") + 1] == "codex"
    assert calls[2][calls[2].index("--provider") + 1] == "codex"


def test_build_excludes_known_retired_fields(monkeypatch):
    import field_health_sports as FHS
    seen = {}
    monkeypatch.setattr(H, "sample_platform", lambda plat, *a, **k: (
        [SAMPLE] if plat == "au" else [], {"meetings": 1, "pool": 1, "sampled": 1 if plat == "au" else 0}))
    monkeypatch.setattr(H, "field_health_table", lambda p, **k: [])
    monkeypatch.setattr(FHS, "weekly_table", lambda p, **k: (
        [{"week": "2026-W48", "source": "daily", "field": "availability.official_level", "n": 10, "fill_rate": 0.0, "distinct": 0},
         {"week": "2026-W48", "source": "daily", "field": "mc_model_version", "n": 10, "fill_rate": 0.0, "distinct": 0},
         {"week": "2026-W48", "source": "daily", "field": "availability.espn_level", "n": 10, "fill_rate": 0.9, "distinct": 3}]
        if p == "nba" else []))
    monkeypatch.setattr(H, "run_ai", lambda pkt, **k: seen.update(pkt) or ({"spot_checks": [], "field_health": []}, "", "Hydrogen"))
    out = H.build(5, 1, "2026-11-30")
    assert out["status"] == "ok"
    assert [r["field"] for r in seen["field_health"]["nba"]] == ["availability.espn_level"]


def test_build_passes_same_as_of_and_filters_before_eight_weeks(monkeypatch, tmp_path):
    import json
    import field_health_sports as FHS
    import model_probability as M

    as_of_seen = {}
    orig_racing = H.field_health_table
    orig_sports = FHS.weekly_table
    monkeypatch.setattr(H, "sample_platform", lambda plat, *a, **k: (
        [SAMPLE] if plat == "au" else [], {"meetings": 1, "pool": 1, "sampled": 1 if plat == "au" else 0}))
    monkeypatch.setattr(H, "field_health_table", lambda p, **k: (as_of_seen.setdefault(p, k.get("today")), orig_racing(p, **k))[1])
    monkeypatch.setattr(FHS, "weekly_table", lambda p, **k: (as_of_seen.setdefault(p, k.get("today")), orig_sports(p, **k))[1])

    au_root = tmp_path / "au"
    hkjc_root = tmp_path / "hkjc"
    au_root.mkdir()
    hkjc_root.mkdir()
    # 寫 10 週（W40..W49），2026-11-30 (W49) 過濾未完週 W49 後應該剩 W41..W48 共 8 週
    weeks = [f"2026-W{w:02d}" for w in range(40, 50)]
    (au_root / "AU_Field_Health.jsonl").write_text(
        "\n".join(json.dumps({"week": wk, "source": "leaf", "field": "f", "n": 300, "fill_rate": 1.0}) for wk in weeks) + "\n",
        encoding="utf-8",
    )
    (hkjc_root / "HKJC_Field_Health.jsonl").write_text("", encoding="utf-8")
    monkeypatch.setattr(M, "default_root", lambda p: au_root if p == "au" else hkjc_root)
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path / "ctrl"))
    FHS.write_day("nba", "2026-11-30", [{"field": "x", "n": 50, "fill_rate": 1.0, "distinct": 5, "mean": 1.0, "sd": 0.1}])
    FHS.write_day("nba", "2026-11-23", [{"field": "x", "n": 50, "fill_rate": 1.0, "distinct": 5, "mean": 1.0, "sd": 0.1}])

    seen = {}
    monkeypatch.setattr(H, "run_ai", lambda pkt, **k: seen.update(pkt) or ({"spot_checks": [], "field_health": []}, "", "Hydrogen"))
    out = H.build(5, 1, "2026-11-30")
    assert out["status"] == "ok"
    assert as_of_seen == {"au": "2026-11-30", "hkjc": "2026-11-30", "nba": "2026-11-30", "tennis": "2026-11-30"}
    au_weeks = [r["week"] for r in seen["field_health"]["au"]]
    assert "2026-W49" not in au_weeks and len(au_weeks) == 8 and au_weeks[0] == "2026-W41" and au_weeks[-1] == "2026-W48"
    assert [r["week"] for r in seen["field_health"]["nba"]] == ["2026-W48"]


def test_health_order_stops_on_success(monkeypatch):
    import codex_delegate
    from types import SimpleNamespace
    calls = []
    monkeypatch.setattr(codex_delegate, 'automation_order', lambda xs: ['luna', 'hydrogen'] + [x for x in xs if x not in ('luna', 'hydrogen')])
    def run(cmd, **kwargs):
        calls.append(cmd[3])
        Path(cmd[cmd.index('--out') + 1]).write_text('{"spot_checks": []}')
        return SimpleNamespace(returncode=0, stdout='', stderr='')
    monkeypatch.setattr(H.subprocess, 'run', run)
    data, err, who = H.run_ai({})
    assert data == {'spot_checks': []} and not err and who == 'Luna' and calls == ['quick']


def test_build_aligns_with_gap_report_and_field_health_filters(monkeypatch):
    import field_health as FH
    import field_health_sports as FHS

    seen = {}
    monkeypatch.setattr(FH, "RETIRED_LEAVES", dict(FH.RETIRED_LEAVES, temp_retired_leaf="2026-W46"))
    monkeypatch.setattr(H, "sample_platform", lambda plat, *a, **k: (
        [SAMPLE] if plat == "au" else [], {"meetings": 1, "pool": 1, "sampled": 1 if plat == "au" else 0}))
    monkeypatch.setattr(H, "field_health_table", lambda p, **k: {
        "au": [
            {"week": "2026-W50", "source": "leaf", "field": "proven_class_feature", "fill_rate": 0.0, "n": 200},
            {"week": "2026-W45", "source": "leaf", "field": "temp_retired_leaf", "fill_rate": 1.0, "n": 200},
            {"week": "2026-W50", "source": "leaf", "field": "temp_retired_leaf", "fill_rate": 0.0, "n": 200},
            {"week": "2026-W48", "source": "results_csv", "field": "Time", "fill_rate": 0.95, "n": 300},
            {"week": "2026-W49", "source": "results_csv", "field": "Time", "fill_rate": 0.30, "n": 300},
            {"week": "2026-W50", "source": "results_csv", "field": "Time", "fill_rate": 0.10, "n": 300},
            {"week": "2026-W50", "source": "results_csv", "field": "Pos", "fill_rate": 1.0, "n": 300},
        ],
        "hkjc": [
            {"week": "2026-W50", "source": "adjustment", "field": "換騎", "fill_rate": 0.4, "n": 150},
            {"week": "2026-W50", "source": "leaf", "field": "trackwork_trend_score", "fill_rate": 0.0, "n": 150},
            {"week": "2026-W50", "source": "adjustment", "field": "人馬歷史", "fill_rate": 0.5, "n": 150},
        ],
    }[p])
    monkeypatch.setattr(FHS, "weekly_table", lambda p, **k: {
        "nba": [
            {"week": "2026-W50", "source": "daily", "field": "prop_training.opportunity_history_status", "fill_rate": 0.0, "n": 100},
            {"week": "2026-W50", "source": "daily", "field": "prop_training.inputs.opportunity.potential_ast_per_min", "fill_rate": 0.0, "n": 100},
            {"week": "2026-W50", "source": "daily", "field": "prop_training.source_refs.player_base.status", "fill_rate": 0.0, "n": 100},
            {"week": "2026-W50", "source": "daily", "field": "prop_training.opportunity_status", "fill_rate": 1.0, "n": 100},
        ],
        "tennis": [
            {"week": "2026-W50", "source": "daily", "field": "source_lag.tennismylife_history", "fill_rate": 1.0, "n": 1},
            {"week": "2026-W50", "source": "daily", "field": "evidence.quote.line", "fill_rate": 0.4, "n": 100},
            {"week": "2026-W50", "source": "daily", "field": "evidence.profiles.serve_return.<id1>.surface", "fill_rate": 0.1, "n": 100},
            {"week": "2026-W50", "source": "daily", "field": "evidence.profiles.serve_return.7.serve.hold_rate", "fill_rate": 0.9, "n": 100},
            {"week": "2026-W50", "source": "daily", "field": "evidence.profiles.aces.<id1>.rate", "fill_rate": 0.0, "n": 100},
            {"week": "2026-W50", "source": "daily", "field": "evidence.profiles.serve_return.<id1>.serve.hold_rate", "fill_rate": 0.85, "n": 100},
        ],
    }[p])
    monkeypatch.setattr(H, "run_ai", lambda pkt, **k: seen.update(pkt) or ({"spot_checks": [], "field_health": []}, "", "Hydrogen"))
    out = H.build(5, 1, "2026-12-14")
    assert out["status"] == "ok"
    assert [(r["field"], r["week"]) for r in seen["field_health"]["au"]] == [("Time", "2026-W48"), ("Pos", "2026-W50")]
    assert [r["field"] for r in seen["field_health"]["hkjc"]] == ["人馬歷史"]
    assert [r["field"] for r in seen["field_health"]["nba"]] == ["prop_training.opportunity_status"]
    assert [r["field"] for r in seen["field_health"]["tennis"]] == ["evidence.profiles.serve_return.<id1>.serve.hold_rate"]


def _label_ledger(tmp_path, monkeypatch, neutral_now, horses_now=300):
    """AU trial_speed_score 弱證據 W50 由 0 跳到 0.59；neutral_now 決定 leaf 有冇變。"""
    import model_probability as M
    rows = []
    for num in range(45, 51):
        week, now = f"2026-W{num}", num == 50
        rows += [{"week": week, "source": "leaf", "field": "trial_speed_score",
                  "n": horses_now if now else 300, "races": 30, "total_horses": 300,
                  "neutral_rate": neutral_now if now else .10, "spread": 4.0},
                 {"week": week, "source": "evidence", "field": "trial_speed_score", "n": 300, "races": 30,
                  "weak_rate": .59 if now else 0.0}]
    (tmp_path / "AU_Field_Health.jsonl").write_text("\n".join(map(json.dumps, rows)) + "\n", encoding="utf-8")
    monkeypatch.setattr(M, "default_root", lambda p: tmp_path)
    health = {"au": H.field_health_table("au", today="2026-12-21"), "hkjc": []}
    res = {"spot_checks": [], "field_health": [
        {"platform": "au", "field": "trial_speed_score", "issue": "弱證據由 0 升到 0.59", "weeks": "W49→W50"}]}
    return health, H.verify(res, [SAMPLE], health, today="2026-12-21")


def test_label_change_reported_as_low_hint_not_trend_alarm(tmp_path, monkeypatch):
    health, v = _label_ledger(tmp_path, monkeypatch, neutral_now=.10)
    hinted = [r for r in health["au"] if r.get("label_hint")]
    assert [(r["source"], r["week"]) for r in hinted] == [("evidence", "2026-W50")]
    assert v["trend_flags"] == []
    [hint] = v["label_hints"]
    assert hint["field"] == "trial_speed_score" and hint["ai_issues"] == ["弱證據由 0 升到 0.59"]
    assert all(x in hint["detail"] for x in ("中性率 10.0%", "填充率 100.0%", "場內 SD 4.00"))
    r = dict(status="ok", samples=1, checked_by="Hydrogen", date="2026-12-21", window=["a", "b"],
             **v)
    text = H.telegram_text(r)
    assert text.startswith("✅") and "標籤口徑可能改咗" in text and "要 Opus 跟進" not in text
    assert "低級提示" in H.render_md(r)


@pytest.mark.parametrize("neutral,horses", [(.20, 300), (.10, 200)])
def test_weak_jump_with_leaf_change_still_trend_alarm(tmp_path, monkeypatch, neutral, horses):
    health, v = _label_ledger(tmp_path, monkeypatch, neutral_now=neutral, horses_now=horses)
    assert not any(r.get("label_hint") for r in health["au"])
    assert [t["field"] for t in v["trend_flags"]] == ["trial_speed_score"] and v["label_hints"] == []


def test_verify_rejects_unmatured_lagged_field_claims():
    health = {
        "au": [
            {"week": "2026-W50", "source": "results_csv", "field": "Pos", "fill_rate": 1.0, "n": 300},
            {"week": "2026-W48", "source": "results_csv", "field": "Time", "fill_rate": 0.20, "n": 300},
            {"week": "2026-W46", "source": "results_csv", "field": "Time", "fill_rate": 0.95, "n": 300},
        ],
        "hkjc": [],
    }
    res = {
        "spot_checks": [],
        "field_health": [
            {"platform": "au", "field": "Time", "issue": "W49 起消失", "weeks": "W48→W50"},
            {"platform": "au", "field": "Time", "issue": "最近幾週消失", "weeks": ""},
            {"platform": "au", "field": "Time", "issue": "由 0.95 跌到 0.20", "weeks": "W46→W48"},
        ],
    }
    v = H.verify(res, [SAMPLE], health, today="2026-12-14")
    assert [(t["field"], t["weeks"]) for t in v["trend_flags"]] == [("Time", "W46→W48")]
    assert len(v["rejected_trends"]) == 2


def test_label_hint_does_not_hide_other_weeks_or_mixed_issues(tmp_path, monkeypatch):
    health, _ = _label_ledger(tmp_path, monkeypatch, neutral_now=.10)
    issues = [
        ('W50→W51', 'W51 樣本由 300 跌到 100'),
        ('W49→W50', '弱證據由 0 升到 0.59，樣本急跌'),
        ('', '弱證據由 0 升到 0.59'),
        ('W49→W50', '填充率下跌'),
        ('W49→W50', 'weak_rate 由 0 升至 100%'),
        ('W50→W49', '弱證據由 0 升到 0.59。'),
        ('W49→W50', '弱證據由 50% 升到 59%。'),
    ]
    result = {'field_health': [dict(platform='au', field='trial_speed_score', weeks=w, issue=i) for w, i in issues]}
    for _ in range(2):
        out = H.verify(result, [SAMPLE], health, today='2026-12-21')
        assert [(x['weeks'], x['issue']) for x in out['trend_flags']] == issues

@pytest.mark.parametrize("broken", ['{"week":"2026-W40","field":"x"}', '{"week":"2026-W40","source":"leaf"}',
                                    '{"week":"2026-W00","source":"leaf","field":"x"}', 'null', '{broken'])
def test_bad_old_row_does_not_interrupt_current_alarm(tmp_path, monkeypatch, broken):
    import model_probability as M
    monkeypatch.setattr(M, "default_root", lambda _: tmp_path)
    rows = [dict(week=f"2026-W{n}", source="leaf", field="x", n=300,
                 neutral_rate=.6 if n == 50 else .1, spread=4.0) for n in range(43, 51)]
    ledger = tmp_path / "AU_Field_Health.jsonl"
    ledger.write_text("\n".join([broken, *map(json.dumps, rows)]))
    import field_health as FH
    _, findings = FH.trend(FH.read_ledger(ledger), today=H.Date(2026, 12, 21))
    assert [(f["field"], f["week"], f["status"]) for f in findings] == [("x", "2026-W50", "degrading")]
    health = {"au": H.field_health_table("au", today="2026-12-21")}
    assert [r["week"] for r in health["au"]] == [r["week"] for r in rows]
    claim = dict(platform="au", field="x", weeks="W49→W50", issue="中性率急升")
    assert H.verify({"field_health": [claim]}, [], health)["trend_flags"] == [claim]


@pytest.mark.parametrize("issue", ["弱證據由 0 升到 0.59", "weak_rate 由 0 升至 0.59", "弱證據由 0 升到 0.59。"])
def test_consecutive_label_hints_match_each_cited_week(tmp_path, monkeypatch, issue):
    _label_ledger(tmp_path, monkeypatch, neutral_now=.10)
    ledger = tmp_path / "AU_Field_Health.jsonl"
    rows = [json.loads(line) for line in ledger.read_text().splitlines()]
    for row in rows:
        if row["source"] == "evidence" and row["week"] == "2026-W49":
            row["weak_rate"] = .59
    ledger.write_text("\n".join(map(json.dumps, reversed(rows))))
    weeks = ["W48→W49", "W48→W50"]
    result = {"field_health": [dict(platform="au", field="trial_speed_score", weeks=w, issue=issue) for w in weeks]}
    for _ in range(2):
        health = {"au": H.field_health_table("au", today="2026-12-21")}
        verified = H.verify(result, [], health, today="2026-12-21")
        assert verified["trend_flags"] == []
        assert sorted((h["week"], h["ai_issues"]) for h in verified["label_hints"]) == [
            ("2026-W49", [issue]), ("2026-W50", [issue])]
