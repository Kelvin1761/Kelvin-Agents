"""AI 覆盤解讀（L2）：抽 JSON、Python 核事實、假設語法、入帳狀態、輸出。唔會真叫 Gemini／Claude。"""
from __future__ import annotations

import json
import sys
import pytest
from pathlib import Path

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[1]))

import review_ai as R  # noqa: E402

@pytest.fixture(autouse=True)
def isolate_control_state(tmp_path, monkeypatch):
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path / "control"))
    monkeypatch.setattr(R.codex_delegate, "automation_order", lambda xs: xs)
    monkeypatch.setattr(R, "_run_agy_writer", lambda *a: (None, "agy unavailable"))
    monkeypatch.setattr(R, "_delegate_review", lambda *a, **k: ([], "agy unavailable"))

REVIEW = {"summary": {"races": 9, "slots": 27, "model_top3_hits": 12, "market_top3_hits": 13, "model_top1_wins": 1,
                      "fav_wins": 2, "winner_in_model_top5": 4, "model_logloss_top3": 0.5478},
          "meetings": [{"races": [{"under": [{"name": "合夥飛馳", "rank": 10, "pos": 1}]}], "over_total": 15,
                        "over_with_incident": 5}],
          "cohorts": [{"cohort": "tag:騎師此程弱", "today_hits": 9, "today_n": 19, "today_resid_pp": 27.8,
                       "trail_model_resid_pp": -2.1},
                      {"cohort": "days:休 ≥90 日", "today_hits": 1, "today_n": 6},
                      {"cohort": "model:模型獨家睇好（模型頭三、SP 第 6+；用賽後 SP 分組，只做評估）", "today_hits": 1,
                       "today_n": 5}]}


def test_json_from_handles_fences_and_noise():
    assert R._json_from('```json\n{"a": 1}\n```') == {"a": 1}
    assert R._json_from('好嘅：{"a": 2} 完') == {"a": 2}
    assert R._json_from("冇 JSON") is None


def test_fact_check_drops_invented_numbers_and_names():
    text = ("今晚模型頭三入前三 12/27，市場 13/27。「合夥飛馳」由第 10 跑出贏。"
            "「騎師此程弱」組別今晚偏差 +27.8pp。「虛構馬」其實好勁。模型 log-loss 0.9999 好差。")
    kept, dropped = R.fact_check(text, REVIEW)
    assert "12/27" in kept and "合夥飛馳" in kept and "+27.8pp" in kept
    assert len(dropped) == 2 and any("虛構馬" in d for d in dropped) and any("0.9999" in d for d in dropped)


def test_hypothesis_grammar():
    hyps = [{"title": "a", "cohort": ["tag:騎師此程弱"], "direction": "model_under"},
            {"title": "b", "cohort": ["tag:唔存在"], "direction": "model_under"},
            {"title": "c", "cohort": ["model:模型獨家睇好（模型頭三、SP 第 6+；用賽後 SP 分組，只做評估）"], "direction": "model_over"},
            {"title": "d", "cohort": ["tag:騎師此程弱", "days:休 ≥90 日", "tag:x"], "direction": "model_over"}]
    ok, bad = R.check_hypotheses(hyps, REVIEW)
    assert [h["title"] for h in ok] == ["a"]
    assert {h["title"]: h["rejected"] for h in bad} == {"b": "條件唔喺當日組別清單", "c": "用賽後 SP 分組（洩漏）"}
    ok, bad = R.check_hypotheses([{"title": "e", "cohort": ["tag:騎師此程弱"], "direction": "sideways"}], REVIEW)
    assert not ok and bad[0]["rejected"] == "方向唔合法"


def test_register_states_and_dedupe(tmp_path, monkeypatch):
    monkeypatch.setattr(R, "ledger_path", lambda: tmp_path / "learning" / "hypotheses.jsonl")
    hyps = [{"title": "new", "cohort": ["tag:騎師此程弱"], "direction": "model_under",
             "review": {"leak": False, "worth": True, "done_before": None}},
            {"title": "old", "cohort": ["days:休 ≥90 日"], "direction": "model_over",
             "review": {"leak": False, "worth": True, "done_before": "EXP-20261126-02"}},
            {"title": "leaky", "cohort": ["tag:x"], "direction": "model_over", "review": {"leak": True, "worth": True}},
            {"title": "meh", "cohort": ["tag:y"], "direction": "model_over", "review": {"leak": False, "worth": False}}]
    assert R.register("hkjc", "2026-11-25", hyps) == 2
    rows = [json.loads(x) for x in (tmp_path / "learning" / "hypotheses.jsonl").read_text().splitlines()]
    assert {r["title"]: r["state"] for r in rows} == {"new": "watching", "old": "watching"}
    assert R.register("hkjc", "2026-11-26", hyps) == 0          # 同條件唔重複入帳


def test_render_and_telegram():
    r = {"domain": "hkjc", "date": "2026-11-25", "narrative": "今晚一般。", "dropped_sentences": ["x"], "registered": 1,
         "hypotheses": [{"title": "騎師此程弱被低估", "cohort": ["tag:騎師此程弱"], "direction": "model_under",
                         "review": {"leak": False, "worth": True, "done_before": None, "note": "值得"}}]}
    md = R.render_md(r)
    assert "🤖 AI 解讀" in md and "核實刪咗 1 句" in md and "✅ 值得驗證" in md and "模型低估" in md
    tg = R.telegram_text(r)
    assert "香港賽馬 AI 覆盤解讀" in tg and "值得之後驗證：騎師此程弱被低估" in tg


def test_daily_gemini_failure_falls_back_to_python_summary(tmp_path, monkeypatch):
    (tmp_path / "2026-11-25.json").write_text(json.dumps(REVIEW, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(R, "run_gemini", lambda d, p, timeout=600: (None, "429"))
    r = R.daily("hkjc", "2026-11-25", out_dir=tmp_path)
    assert r["status"] == "fallback" and r["writer"] == "python_fallback" and r["writer_pending"] is True
    assert "Python 確定性摘要" in r["narrative"] and "12/27" in r["narrative"]
    assert (tmp_path / "2026-11-25.ai.json").exists()


def test_spawn_is_off_under_pytest(monkeypatch):
    called = []
    monkeypatch.setattr(R.subprocess, "Popen", lambda *a, **k: called.append(a))
    R.spawn_daily("au", "2026-11-25")
    assert called == []


def test_weekly_job_registered():
    root = HERE.parents[4]
    fresh = (root / ".agents/scripts/job_freshness.py").read_text(encoding="utf-8")
    assert '"central-wong-choi.review-weekly"' in fresh
    assert (root / ".agents/skills/central_wong_choi/launchd/com.antigravity.central-wong-choi.review-weekly.plist.template").exists()


# Sol 覆核 2026-11-26 追加

def test_fact_check_sign_and_urls():
    review = dict(REVIEW, cohorts=REVIEW["cohorts"] + [{"cohort": "tag:x", "today_hits": 1, "today_n": 2, "trail_model_resid_pp": -5.9}])
    kept, dropped = R.fact_check("跨日 -5.9pp。跌咗 5.9pp。跨日 +5.9pp。詳情 https://evil.example。", review)
    assert "-5.9pp" in kept and "跌咗 5.9pp" in kept
    assert any("+5.9pp" in d for d in dropped) and any("https" in d for d in dropped)


def test_cohort_must_be_list():
    ok, bad = R.check_hypotheses([{"title": "s", "cohort": "tag:騎師此程弱", "direction": "model_under"},
                                  {"title": "m", "cohort": ["tag:騎師此程弱", 3], "direction": "model_under"}], REVIEW)
    assert not ok and {b["rejected"] for b in bad} == {"條件格式唔啱（要字串清單）"}


def test_register_needs_explicit_verdict_and_born_is_registration_day(tmp_path, monkeypatch):
    monkeypatch.setattr(R, "ledger_path", lambda: tmp_path / "hypotheses.jsonl")
    hyps = [{"title": "no-leak-field", "cohort": ["tag:a"], "direction": "model_under", "review": {"worth": True}},
            {"title": "ok", "cohort": ["tag:b"], "direction": "model_under", "review": {"leak": False, "worth": True}}]
    assert R.register("au", "2026-11-01", hyps, today="2026-11-26") == 1
    row = json.loads((tmp_path / "hypotheses.jsonl").read_text())
    assert row["born"] == "2026-11-26" and row["source_day"] == "2026-11-01" and row["id"] == "H-au-2026-11-01-1"


def test_daily_lock_and_done_skip(tmp_path, monkeypatch):
    (tmp_path / "2026-11-25.json").write_text(json.dumps(REVIEW, ensure_ascii=False), encoding="utf-8")
    (tmp_path / ".2026-11-25.ai.lock").write_text("")
    assert R.daily("hkjc", "2026-11-25", out_dir=tmp_path)["status"] == "busy"
    (tmp_path / ".2026-11-25.ai.lock").unlink()
    (tmp_path / "2026-11-25.ai.json").write_text(json.dumps({"status": "ok"}))
    monkeypatch.setattr(R, "run_gemini", lambda *a, **k: (_ for _ in ()).throw(AssertionError("唔應該再跑")))
    assert "skipped" in R.daily("hkjc", "2026-11-25", out_dir=tmp_path)


def test_weekly_failure_is_not_fresh(tmp_path, monkeypatch):
    monkeypatch.setattr(R.PR, "output_dir", lambda d: tmp_path / "reviews" / d)
    monkeypatch.setattr(R, "_claude", lambda *a, **k: ("", "quota"))
    R.weekly(today="2026-11-30")
    assert not list((tmp_path / "reviews" / "weekly").glob("*.json"))
    assert (tmp_path / "reviews" / "weekly" / "2026-11-30.failed.log").exists()


def test_claude_is_locked_down(monkeypatch):
    seen = {}

    class P:
        returncode, stdout, stderr = 0, json.dumps({"result": "{}"}), ""
    monkeypatch.setattr(R.shutil, "which", lambda *a, **k: "/bin/claude")
    monkeypatch.setattr(R.subprocess, "run", lambda cmd, **k: seen.update(cmd=cmd, cwd=k.get("cwd")) or P())
    R._claude("hi", "sonnet", read_dirs=(Path("/repo/docs/experiments"),))
    cmd = seen["cmd"]
    assert "--strict-mcp-config" in cmd and cmd[cmd.index("--tools") + 1:cmd.index("--tools") + 4] == ["Read", "Grep", "Glob"]
    assert "--add-dir" in cmd and "Bash" in cmd[cmd.index("--disallowedTools"):]
    assert "review_ai_claude_" in seen["cwd"]                     # 唔喺 repo 入面跑


def test_spawn_launches_when_scheduled(monkeypatch, tmp_path):
    called = []
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.delenv("WC_DISABLE_REVIEW_AI", raising=False)
    monkeypatch.setattr(R.PR, "output_dir", lambda d: tmp_path / d)
    monkeypatch.setattr(R.subprocess, "Popen", lambda cmd, **k: called.append((cmd, k.get("start_new_session"))))
    R.spawn_daily("nba", "2026-11-25")
    (cmd, detached), = called
    assert cmd[-6:] == ["daily", "--domain", "nba", "--date", "2026-11-25", "--telegram"] and detached


def test_weekly_runs_judge_then_gap_report(monkeypatch, tmp_path):
    order = []
    import hypothesis_judge as HJ
    import gap_report as GR
    monkeypatch.setattr(R.PR, "output_dir", lambda d: tmp_path / "reviews" / d)
    monkeypatch.setattr(HJ, "run", lambda today, telegram=False: order.append(("judge", today)) or {"judged": []})
    monkeypatch.setattr(GR, "build", lambda today: order.append(("gap", today)) or {})
    monkeypatch.setattr(GR, "write", lambda r: tmp_path / "gap.json")
    monkeypatch.setattr(R, "_claude", lambda prompt, *a, **k: (order.append(("opus", "改善空間" in prompt)) or ("總結", "")))
    R.weekly(today="2026-11-30")
    assert order == [("judge", "2026-11-30"), ("gap", "2026-11-30"), ("opus", True)]


def test_sol_and_fallback_subprocess(monkeypatch):
    h = {"cohort": ["tag:x"], "direction": "model_under"}
    answer = json.dumps({"reviews": [{"i": 0, "leak": False, "worth": True}]})
    calls = []
    class P:
        returncode, stdout, stderr = 0, "", ""
    def run(cmd, **kwargs):
        calls.append(cmd)
        Path(cmd[cmd.index("--out") + 1]).write_text(answer)
        assert "不可信資料" in Path(cmd[cmd.index("--prompt-file") + 1]).read_text()
        return P()
    monkeypatch.setattr(R.subprocess, "run", run)
    reviewed, reviewer, err = R.review_hypotheses("au", "2026-11-26", [h])
    assert reviewer == "sol" and not err and reviewed[0]["review"]["worth"]
    assert calls[0][calls[0].index("--cd") + 1] != str(R.REPO)
    monkeypatch.setattr(R, "sol_review", lambda *a: ([], "quota"))
    monkeypatch.setattr(R, "_claude", lambda *a, **k: (answer, ""))
    reviewed, reviewer, err = R.review_hypotheses("au", "2026-11-26", [h])
    assert reviewer == "sonnet" and not err and reviewed[0]["review"]["worth"]


def test_daily_pending_and_retry_old_file(tmp_path, monkeypatch):
    root = tmp_path / "reviews"
    monkeypatch.setattr(R.PR, "output_dir", lambda domain: root / domain)
    monkeypatch.setattr(R, "ledger_path", lambda: tmp_path / "hypotheses.jsonl")
    out = root / "hkjc"
    out.mkdir(parents=True)
    (out / "2026-11-25.json").write_text(json.dumps(REVIEW))
    hyp = {"title": "x", "cohort": ["tag:騎師此程弱"], "direction": "model_under"}
    monkeypatch.setattr(R, "run_gemini", lambda *a: ({"hypotheses": [hyp]}, ""))
    monkeypatch.setattr(R, "sol_review", lambda *a: ([], "sol failed"))
    monkeypatch.setattr(R, "sonnet_review", lambda *a: ([], "sonnet failed"))
    result = R.daily("hkjc", "2026-11-25", out_dir=out)
    assert result["status"] == "partial" and result["review_pending"] and result["hypotheses"] == [hyp]
    path = out / "2026-11-25.ai.json"
    old = json.loads(path.read_text())
    old.pop("review_pending")
    old["sonnet_error"] = "usage_limit_reached"
    path.write_text(json.dumps(old))
    monkeypatch.setattr(R, "sol_review", lambda d, day, hs: ([dict(h, review={"leak": False, "worth": True}) for h in hs], ""))
    assert R.retry_pending(today="2026-11-27", root=out)["healed"] == 1
    assert R.retry_pending(today="2026-11-27", root=out)["retried"] == 0
    assert json.loads(path.read_text())["reviewer"] == "sol"
    entries = [json.loads(x) for x in (tmp_path / "hypotheses.jsonl").read_text().splitlines()]
    assert len(entries) == 1 and entries[0]["source"] == "gemini+sol"


def test_void_locked_and_judge_skips(tmp_path, monkeypatch):
    import hypothesis_judge as J
    path = tmp_path / "hypotheses.jsonl"
    path.write_text(json.dumps({"id": "H-nba-2026-11-26-1", "state": "watching", "domain": "nba", "born": "2026-11-26"}) + "\n")
    monkeypatch.setattr(R, "ledger_path", lambda: path)
    monkeypatch.setattr(J, "ledger_path", lambda: path)
    assert R.void_hypothesis("H-nba-2026-11-26-1", "收盤價洩漏")
    assert json.loads(path.read_text())["void_reason"] == "收盤價洩漏"
    assert J.run("2026-11-27", rows_fn=lambda *a: (_ for _ in ()).throw(AssertionError()))["watching"] == 0


def test_pending_persisted_before_reviewer_and_force_failure(tmp_path, monkeypatch):
    day = "2026-11-25"
    (tmp_path / f"{day}.json").write_text(json.dumps(REVIEW))
    hyp = {"cohort": ["tag:騎師此程弱"], "direction": "model_under"}
    monkeypatch.setattr(R, "run_gemini", lambda *a: ({"hypotheses": [hyp]}, ""))
    def interrupt(*args):
        assert json.loads((tmp_path / f"{day}.ai.json").read_text())["review_pending"]
        raise RuntimeError("interrupted")
    monkeypatch.setattr(R, "review_hypotheses", interrupt)
    import pytest
    with pytest.raises(RuntimeError):
        R.daily("hkjc", day, out_dir=tmp_path)
    monkeypatch.setattr(R, "retry_pending", lambda **kwargs: {})
    monkeypatch.setattr(R, "run_gemini", lambda *a: (None, "failed"))
    assert R.daily("hkjc", day, out_dir=tmp_path, force=True)["status"] == "partial"


def test_retry_legacy_isolation_and_limits(tmp_path, monkeypatch):
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path))
    monkeypatch.setattr(R.PR, "output_dir", lambda d: (_ for _ in ()).throw(AssertionError("production path")))
    monkeypatch.setattr(R, "ledger_path", lambda: tmp_path / "ledger.jsonl")
    calls = []
    monkeypatch.setattr(R, "sol_review", lambda d, day, hs: (calls.extend(hs) or [], "failed"))
    monkeypatch.setattr(R, "sonnet_review", lambda *a: ([], "failed"))
    for day, cohort in [("2026-11-20", "fav:old"), ("2026-11-21", "family:x"), ("2026-11-22", "family:y"), ("2026-10-01", "family:z")]:
        (tmp_path / f"{day}.ai.json").write_text(json.dumps({"domain": "tennis", "status": "partial", "hypotheses": [{"cohort": [cohort], "direction": "model_under"}]}))
    counts = R.retry_pending(today="2026-11-27", root=tmp_path, max_files=2)
    assert counts["retried"] == 2 and len(calls) == 1 and counts["too_old"]
    assert json.loads((tmp_path / "2026-11-20.ai.json").read_text())["rejected_hypotheses"][0]["rejected"] == "舊版組別可能用咗賽後價"
    assert R.retry_pending(today="2026-11-27")["retried"] == 0


def test_register_dedupes_cohort_elements(tmp_path, monkeypatch):
    monkeypatch.setattr(R, "ledger_path", lambda: tmp_path / "ledger")
    h = {"cohort": ["tag:a", "tag:a"], "direction": "model_under", "review": {"leak": False, "worth": True}}
    assert R.register("au", "2026-11-25", [h]) == 1
    assert R.register("au", "2026-11-25", [dict(h, cohort=["tag:a"])]) == 0
    assert json.loads((tmp_path / "ledger").read_text())["cohort"] == ["tag:a"]


def test_sol_receives_only_sanitized_fields(monkeypatch):
    class P:
        returncode, stdout, stderr = 0, "", ""
    def run(cmd, **kwargs):
        work = Path(cmd[cmd.index("--cd") + 1])
        assert work != R.REPO and (work / "docs/experiments/INDEX.md").is_file()
        prompt = Path(cmd[cmd.index("--prompt-file") + 1]).read_text()
        assert "SECRET_EXTRA" not in prompt and "X" * 81 not in prompt and "Y" * 301 not in prompt
        Path(cmd[cmd.index("--out") + 1]).write_text(json.dumps({"reviews": [{"i": 0, "leak": False, "worth": True}]}))
        return P()
    monkeypatch.setattr(R.subprocess, "run", run)
    hyp = {"cohort": ["tag:a"], "direction": "model_under", "title": "X" * 100, "why": "Y" * 400, "extra": "SECRET_EXTRA"}
    assert not R.sol_review("au", "2026-11-25", [hyp])[1]


def test_unknown_cohort_cannot_reach_reviewer(monkeypatch):
    monkeypatch.setattr(R, "sol_review", lambda *a: (_ for _ in ()).throw(AssertionError("leak")))
    reviewed, _, error = R.review_hypotheses("tennis", "2026-11-25", [{"cohort": ["close:price"]}])
    assert not error and reviewed[0]["review"]["leak"] is True


def test_registered_arm_and_mechanism_evidence(tmp_path, monkeypatch):
    path = tmp_path / "ledger.jsonl"
    monkeypatch.setattr(R, "ledger_path", lambda: path)
    assert "max_disagree20" in R.registered_arms("tennis")
    au_arms = R.registered_arms("au")
    assert {"EXP-20261126-01", "EXP-20261126-02", "l600_recency"} <= au_arms
    assert "l600_recency" in R.registry_description("au")

    def hyp(cohort, direction="model_over", arm=None):
        return {"title": "market", "cohort": cohort, "direction": direction, "why": "10/20",
                "review": {"leak": False, "worth": True, "arm": arm}}

    # 冇登記 cohort/direction 嘅真 arm（max_disagree20 / l600_recency）只可以入 watching
    assert R.register("tennis", "2026-11-25", [hyp(["gap:模型高過市場 ≥10pp"], arm="max_disagree20")]) == 1
    assert R.register("au", "2026-11-25", [hyp(["tag:末段弱"], arm="l600_recency")]) == 1
    # 網球 gap: / fav: / featured: 唔可以互相合併；同 cohort 唔同方向亦唔可以合併
    assert R.register("tennis", "2026-11-26", [hyp(["fav:市場熱門（≥50%）"], arm="max_disagree20")]) == 1
    assert R.register("tennis", "2026-11-26", [hyp(["gap:模型高過市場 ≥10pp"], direction="model_under")]) == 1
    # 只有正規化 cohort 相同＋方向相同先會合併入 evidence
    assert R.register("tennis", "2026-11-27", [hyp(["gap: 模型高過市場  ≥10pp"], direction="model_over")]) == 0
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 4
    assert all(r["state"] == "watching" and r["arm"] is None for r in rows)
    assert rows[0]["evidence"][0]["date"] == "2026-11-27" and rows[0]["evidence"][0]["why"] == "10/20"


def test_arm_covers_requires_matching_cohort_and_direction(tmp_path, monkeypatch):
    reg = tmp_path / "tracker.py"
    reg.write_text(
        'FORWARD_TESTS = (\n'
        '    ForwardTest("a1", "t", "EXP-1", "k", 10, cohort=("tag:A", "days:休 ≥90 日"), direction="model_over"),\n'
        '    ForwardTest("a2", "t", "EXP-2", "k", 10),\n'
        ')\n',
        encoding="utf-8",
    )
    monkeypatch.setitem(R.REGISTRIES, "hkjc", ((reg, "FORWARD_TESTS"),))
    path = tmp_path / "ledger.jsonl"
    monkeypatch.setattr(R, "ledger_path", lambda: path)
    hyps = [
        {"title": "wrong-dir", "cohort": ["tag:A", "days:休 ≥90 日"], "direction": "model_under",
         "review": {"leak": False, "worth": True, "arm": "a1"}},
        {"title": "wrong-cohort", "cohort": ["tag:A"], "direction": "model_over",
         "review": {"leak": False, "worth": True, "arm": "a1"}},
        {"title": "no-spec", "cohort": ["tag:B"], "direction": "model_over",
         "review": {"leak": False, "worth": True, "arm": "a2"}},
        {"title": "exact", "cohort": ["days:休 ≥90 日", "tag:A"], "direction": "model_over",
         "review": {"leak": False, "worth": True, "arm": "a1"}},
    ]
    assert R.register("hkjc", "2026-11-28", hyps) == 4
    by_title = {r["title"]: r for r in (json.loads(x) for x in path.read_text(encoding="utf-8").splitlines())}
    for title in ("wrong-dir", "wrong-cohort", "no-spec"):
        assert by_title[title]["state"] == "watching" and by_title[title]["arm"] is None
    assert by_title["exact"]["state"] == "covered" and by_title["exact"]["arm"] == "a1"


def test_legacy_covered_row_without_valid_arm_is_revalidated(tmp_path, monkeypatch):
    reg = tmp_path / "tracker.py"
    reg.write_text('FORWARD_TESTS = (ForwardTest("a1", "t", "EXP-1", "k", 10, cohort=("tag:A",), direction="model_over"),)\n',
                   encoding="utf-8")
    monkeypatch.setitem(R.REGISTRIES, "hkjc", ((reg, "FORWARD_TESTS"),))
    path = tmp_path / "ledger.jsonl"
    monkeypatch.setattr(R, "ledger_path", lambda: path)
    legacy = {"id": "H-hkjc-1", "domain": "hkjc", "born": "2026-11-20", "cohort": ["tag:B"],
              "direction": "model_over", "state": "covered", "arm": None}
    good = {"id": "H-hkjc-2", "domain": "hkjc", "born": "2026-11-20", "cohort": ["tag:A"],
            "direction": "model_over", "state": "covered", "arm": "a1"}
    path.write_text("".join(json.dumps(r) + "\n" for r in (legacy, good)), encoding="utf-8")
    assert R.effective_state(legacy) == "watching" and R.effective_state(good) == "covered"
    assert R.effective_state(dict(good, arm="nope")) == "watching"
    hyp = lambda cohort: {"title": "t", "cohort": cohort, "direction": "model_over", "why": "w",
                          "review": {"leak": False, "worth": True, "arm": None}}
    # 舊 covered(arm=None) 當 watching：同條件會合併入 evidence，唔開新列
    assert R.register("hkjc", "2026-11-28", [hyp(["tag:B"]), hyp(["tag:A"])]) == 0
    rows = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 2 and rows[0]["evidence"] and rows[1]["evidence"]
def test_archive_old_reviews_moves_protects_and_is_idempotent(tmp_path):
    au = tmp_path / "reviews" / "au"
    hk = tmp_path / "reviews" / "hkjc"
    wk = tmp_path / "reviews" / "weekly"
    for d in (au, hk, wk, tmp_path / "learning"):
        d.mkdir(parents=True)

    # 2026-11-30 基準：14 日內保留（2026-11-16 age=14），>14 日歸檔（2026-11-15 age=15）
    for ext in ("json", "md", "ai.json", "investigate.json"):
        (au / f"2026-11-15.{ext}").write_text(f"old-{ext}", encoding="utf-8")
        (au / f"2026-11-16.{ext}").write_text(f"keep-{ext}", encoding="utf-8")
    (au / "review_ai.log").write_text("log", encoding="utf-8")
    (au / ".2026-11-15.telegram-sent").write_text("sent", encoding="utf-8")

    # 假設帳例外：watching／未判 source_day 唔搬；已判／covered／void／其他 domain 照搬
    for ext in ("json", "ai.json"):
        (au / f"2026-11-01.{ext}").write_text("watching", encoding="utf-8")
        (au / f"2026-11-02.{ext}").write_text("unjudged", encoding="utf-8")
        (au / f"2026-11-03.{ext}").write_text("rejected", encoding="utf-8")
        (hk / f"2026-11-01.{ext}").write_text("other-domain", encoding="utf-8")
    (tmp_path / "learning" / "hypotheses.jsonl").write_text(
        "\n".join([
            json.dumps({"id": "H1", "domain": "au", "state": "watching", "born": "2026-11-10", "source_day": "2026-11-01"}),
            json.dumps({"id": "H2", "domain": "au", "source_day": "2026-11-02"}),
            json.dumps({"id": "H3", "domain": "au", "state": "rejected", "judged_at": "2026-11-29", "source_day": "2026-11-03"}),
            "{bad-json",
        ]) + "\n",
        encoding="utf-8",
    )

    # weekly 留 8 週（56 日）：2026-10-05 age=56 保留；2026-10-04 age=57 歸檔
    (wk / "2026-10-05.json").write_text("wk-keep", encoding="utf-8")
    (wk / "2026-10-04.json").write_text("wk-old", encoding="utf-8")
    (wk / "2026-10-04.failed.log").write_text("wk-log", encoding="utf-8")

    # 同名唔覆蓋：目的地已有同名檔
    conflict_dest = tmp_path / "reviews" / "_archive" / "au" / "2026-10" / "2026-10-10.json"
    conflict_dest.parent.mkdir(parents=True)
    conflict_dest.write_text("existing-archive", encoding="utf-8")
    (au / "2026-10-10.json").write_text("new-source", encoding="utf-8")

    res1 = R.archive_old_reviews(tmp_path, keep_days=14, today="2026-11-30")
    assert res1["moved_count"] == 10  # 4 (au 11-15) + 2 (au 11-03) + 2 (hk 11-01) + 2 (weekly 10-04)

    # 11-15 搬入 _archive/au/2026-11/，11-16 同 log／marker 留原位
    for ext in ("json", "md", "ai.json", "investigate.json"):
        assert not (au / f"2026-11-15.{ext}").exists()
        assert (tmp_path / "reviews" / "_archive" / "au" / "2026-11" / f"2026-11-15.{ext}").read_text() == f"old-{ext}"
        assert (au / f"2026-11-16.{ext}").exists()
    assert (au / "review_ai.log").exists() and (au / ".2026-11-15.telegram-sent").exists()

    # 假設帳例外留原位，非例外／其他 domain 已搬
    assert (au / "2026-11-01.json").exists() and (au / "2026-11-02.json").exists()
    assert not (au / "2026-11-03.json").exists()
    assert (tmp_path / "reviews" / "_archive" / "au" / "2026-11" / "2026-11-03.json").exists()
    assert not (hk / "2026-11-01.json").exists()
    assert (tmp_path / "reviews" / "_archive" / "hkjc" / "2026-11" / "2026-11-01.json").exists()

    # weekly 保留 8 週
    assert (wk / "2026-10-05.json").exists()
    assert not (wk / "2026-10-04.json").exists() and not (wk / "2026-10-04.failed.log").exists()
    assert (tmp_path / "reviews" / "_archive" / "weekly" / "2026-10" / "2026-10-04.json").exists()

    # 同名唔覆蓋
    assert conflict_dest.read_text() == "existing-archive"
    assert (au / "2026-10-10.json").read_text() == "new-source"
    assert len(res1["skipped_conflict"]) == 1

    # manifest 記錄原路徑 -> 新路徑，且再跑一次冪等
    manifest = tmp_path / "reviews" / "_archive" / "manifest.jsonl"
    rows1 = [json.loads(line) for line in manifest.read_text(encoding="utf-8").splitlines()]
    assert len(rows1) == 10
    assert all(Path(r["source"]).name == Path(r["destination"]).name and Path(r["destination"]).exists() for r in rows1)

    res2 = R.archive_old_reviews(tmp_path, keep_days=14, today="2026-11-30")
    assert res2["moved_count"] == 0 and len(res2["skipped_conflict"]) == 1
    assert len(manifest.read_text(encoding="utf-8").splitlines()) == 10


def test_archive_after_warns_on_error_and_daily_wires_it(tmp_path, monkeypatch):
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setattr(R.PR, "output_dir", lambda d: tmp_path / "reviews" / d)
    seen = []
    monkeypatch.setattr(R, "archive_old_reviews", lambda root, **k: seen.append(root) or {"moved_count": 0})
    monkeypatch.setattr(R, "daily", lambda *a, **k: {"status": "ok"})
    monkeypatch.setattr(R, "_investigate_after", lambda *a, **k: None)
    assert R.main(["daily", "--domain", "au", "--date", "2026-11-30"]) == 0
    assert seen == [tmp_path]

    monkeypatch.setattr(R, "archive_old_reviews", lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.warns(RuntimeWarning, match="archive_old_reviews 失敗"):
        R._archive_after(None)


def _write_review(tmp_path, day="2026-11-25"):
    p = tmp_path / f"{day}.json"
    p.write_text(json.dumps(REVIEW, ensure_ascii=False), encoding="utf-8")
    return p


def test_writer_falls_back_to_sonnet_when_hydrogen_and_codex_fail(tmp_path, monkeypatch):
    p = _write_review(tmp_path)
    monkeypatch.setattr(R, "_run_hydrogen_writer", lambda d, rp, timeout=600: (None, "429 quota"))
    monkeypatch.setattr(R, "_run_gemini_api_writer", lambda *a, **k: (None, ""))
    monkeypatch.setattr(R, "_run_codex_writer", lambda *a, **k: (None, "codex stop"))
    monkeypatch.setattr(R, "_run_colab_writer", lambda *a, **k: (None, ""))
    seen = {}
    def fake_claude(prompt, model, timeout=600, read_dirs=()):
        seen.update(prompt=prompt, model=model, dirs=read_dirs)
        return json.dumps({"narrative": "覆盤。", "hypotheses": []}), ""
    monkeypatch.setattr(R, "_claude", fake_claude)
    data, err = R.run_gemini("hkjc", p)
    assert not err and data["_writer"] == "sonnet" and seen["model"] == "sonnet"
    assert "review.json" in seen["prompt"]


def test_writer_hydrogen_success_never_calls_claude(tmp_path, monkeypatch):
    p = _write_review(tmp_path)
    monkeypatch.setattr(R, "_run_hydrogen_writer", lambda d, rp, timeout=600: ({"narrative": "x"}, ""))
    def boom(*a, **k):
        raise AssertionError("claude must not be called")
    monkeypatch.setattr(R, "_claude", boom)
    data, err = R.run_gemini("hkjc", p)
    assert not err and data["_writer"] == "hydrogen"


def test_writer_all_fail_reports_combined_errors(tmp_path, monkeypatch):
    p = _write_review(tmp_path)
    monkeypatch.setattr(R, "_run_hydrogen_writer", lambda d, rp, timeout=600: (None, "429"))
    monkeypatch.setattr(R, "_run_gemini_api_writer", lambda *a, **k: (None, ""))
    monkeypatch.setattr(R, "_run_codex_writer", lambda *a, **k: (None, "codex down"))
    monkeypatch.setattr(R, "_claude", lambda *a, **k: ("", "claude down"))
    monkeypatch.setattr(R, "_run_colab_writer", lambda *a, **k: (None, "colab down"))
    data, err = R.run_gemini("hkjc", p)
    assert data is None and "429" in err and "codex down" in err and "claude down" in err and "colab down" in err


def test_writer_chain_terra_luna_colab_and_backfill(tmp_path, monkeypatch):
    p = _write_review(tmp_path)
    monkeypatch.setattr(R, "_run_hydrogen_writer", lambda *a, **k: (None, "429"))
    monkeypatch.setattr(R, "_run_gemini_api_writer", lambda *a, **k: (None, ""))
    seen_roles = []

    def fake_codex(domain, review_path, role="analyze", label="Terra", timeout=600):
        seen_roles.append(role)
        if role == "analyze":
            return None, "terra over budget"
        return {"narrative": "Luna 覆盤。", "hypotheses": []}, ""

    monkeypatch.setattr(R, "_run_codex_writer", fake_codex)
    data, err = R.run_gemini("hkjc", p)
    assert not err and data["_writer"] == "luna" and seen_roles == ["analyze", "quick"]

    # 三邊失敗 → Plan B-2 Colab LLM
    monkeypatch.setattr(R, "_run_codex_writer", lambda *a, **k: (None, "stop"))
    monkeypatch.setattr(R, "_run_sonnet_writer", lambda *a, **k: (None, "claude stop"))
    monkeypatch.setattr(R, "_run_colab_writer", lambda *a, **k: ({"narrative": "Colab 覆盤。", "hypotheses": []}, ""))
    data, err = R.run_gemini("hkjc", p)
    assert not err and data["_writer"] == "colab_llm"

    # retry_pending 自動補寫 fallback 日期
    (tmp_path / "2026-11-25.md").write_text("# 覆盤\n", encoding="utf-8")
    monkeypatch.setattr(R, "run_gemini", lambda *a, **k: (None, "all down"))
    r = R.daily("hkjc", "2026-11-25", out_dir=tmp_path)
    assert r["status"] == "fallback" and r["writer_pending"] is True

    monkeypatch.setattr(R, "run_gemini", lambda *a, **k: ({"narrative": "補跑模型頭三入前三 12/27。", "hypotheses": [], "_writer": "hydrogen"}, ""))
    monkeypatch.setattr(R, "reviewers_unavailable", lambda: False)
    healed = R.retry_pending(today="2026-11-27", root=tmp_path)
    assert healed["writer_healed"] == 1 and healed["healed"] == 1
    saved = json.loads((tmp_path / "2026-11-25.ai.json").read_text(encoding="utf-8"))
    assert saved["status"] == "ok" and saved["writer"] == "hydrogen" and saved["writer_pending"] is False
    assert "補跑模型頭三入前三 12/27" in (tmp_path / "2026-11-25.md").read_text(encoding="utf-8")


def test_daily_records_sonnet_writer_in_ai_json_and_ledger(tmp_path, monkeypatch):
    _write_review(tmp_path)
    hyp = {"title": "t", "cohort": ["tag:騎師此程弱"], "direction": "model_under", "why": "w"}
    monkeypatch.setattr(R, "_run_hydrogen_writer", lambda d, rp, timeout=600: (None, "quota"))
    monkeypatch.setattr(R, "_run_gemini_api_writer", lambda *a, **k: (None, ""))
    monkeypatch.setattr(R, "_run_codex_writer", lambda *a, **k: (None, "codex stop"))
    monkeypatch.setattr(R, "_run_colab_writer", lambda *a, **k: (None, ""))
    monkeypatch.setattr(R, "_claude", lambda *a, **k: (json.dumps({"narrative": "覆盤。", "hypotheses": [hyp]}), ""))
    monkeypatch.setattr(R, "review_hypotheses",
                        lambda d, day, hs: ([dict(h, review={"leak": False, "worth": True}) for h in hs], "sol", ""))
    r = R.daily("hkjc", "2026-11-25", out_dir=tmp_path)
    saved = json.loads((tmp_path / "2026-11-25.ai.json").read_text(encoding="utf-8"))
    assert r["writer"] == "sonnet" and saved["writer"] == "sonnet"
    rows = [json.loads(x) for x in R.ledger_path().read_text(encoding="utf-8").splitlines()]
    assert rows and rows[0]["source"] == "sonnet+sol"


def test_review_file_falls_back_to_archive(tmp_path):
    out = tmp_path / "reviews" / "au"
    out.mkdir(parents=True)
    arch = tmp_path / "reviews" / "_archive" / "au" / "2026-10"
    arch.mkdir(parents=True)
    (arch / "2026-10-01.json").write_text("{}")
    assert R.review_file(out, "2026-10-01.json") == arch / "2026-10-01.json"
    (out / "2026-10-01.json").write_text("{}")             # 原目錄優先
    assert R.review_file(out, "2026-10-01.json") == out / "2026-10-01.json"
    assert R.review_file(out, "2026-10-02.json") == out / "2026-10-02.json"   # 兩邊都冇 = 原位（報冇檔）


def test_daily_rerun_reads_archived_review(tmp_path, monkeypatch):
    """指定日重跑：覆盤檔已歸檔都搵到，唔報 FileNotFoundError。"""
    out = tmp_path / "reviews" / "au"
    out.mkdir(parents=True)
    arch = tmp_path / "reviews" / "_archive" / "au" / "2026-11"
    arch.mkdir(parents=True)
    (arch / "2026-11-05.json").write_text(json.dumps(REVIEW, ensure_ascii=False))
    seen = []
    monkeypatch.setattr(R, "run_gemini", lambda d, p, *a, **k: seen.append(p) or (None, "stop"))
    try:
        R._daily("au", "2026-11-05", False, out)
    except Exception:   # noqa: BLE001 —— 之後嘅步驟唔係今次測試重點
        pass
    assert seen == [arch / "2026-11-05.json"]


def test_writer_obeys_automation_order(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(R.codex_delegate, 'automation_order', lambda xs: ['luna', 'hydrogen'] + [x for x in xs if x not in ('luna', 'hydrogen')])
    monkeypatch.setattr(R, '_run_codex_writer', lambda *a, **kw: (calls.append(kw['role']) or {'narrative': 'ok'}, ''))
    monkeypatch.setattr(R, '_run_hydrogen_writer', lambda *a: (_ for _ in ()).throw(AssertionError('must stop')))
    data, err = R.run_gemini('au', tmp_path / 'x')
    assert data['_writer'] == 'luna' and not err and calls == ['quick']


def test_hypothesis_order_and_stop(monkeypatch):
    calls = []
    monkeypatch.setattr(R.codex_delegate, 'automation_order', lambda xs: ['neon', 'sol', 'agy_opus', 'sonnet'])
    monkeypatch.setattr(R, '_delegate_review', lambda *a, **kw: (calls.append(kw['role']) or [dict(a[2][0], review={})], ''))
    monkeypatch.setattr(R, 'sol_review', lambda *a: (_ for _ in ()).throw(AssertionError('must stop')))
    _, who, err = R.review_hypotheses('au', '2026-01-01', [{'cohort': ['tag:x']}])
    assert who == 'neon' and not err and calls == ['b_review']


def test_weekly_uses_agy_opus_first(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(R.PR, 'output_dir', lambda d: tmp_path / 'reviews' / d)
    monkeypatch.setattr(R, 'ledger_path', lambda: tmp_path / 'ledger')
    monkeypatch.setattr(R.codex_delegate, 'automation_order', lambda xs: list(reversed(xs)))
    monkeypatch.setattr(R, '_run_weekly_delegate', lambda role, *a, **k: (calls.append(role) or '週報', ''))
    monkeypatch.setattr(R, '_claude', lambda *a, **k: (_ for _ in ()).throw(AssertionError('must stop')))
    result = R.weekly(today='2026-11-30')
    assert result['writer'] == 'agy_opus' and calls == ['agy_opus']


def test_weekly_sorts_fallback_after_agy_opus(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(R.PR, 'output_dir', lambda d: tmp_path / 'reviews' / d)
    monkeypatch.setattr(R, 'ledger_path', lambda: tmp_path / 'ledger')
    monkeypatch.setattr(R.codex_delegate, 'automation_order', lambda xs: ['sonnet'] + [x for x in xs if x != 'sonnet'])
    monkeypatch.setattr(R, '_run_weekly_delegate', lambda role, *a, **k: (calls.append(role) or '', 'unavailable'))
    monkeypatch.setattr(R, '_claude', lambda prompt, model, **kw: (calls.append(model) or '週報', ''))
    result = R.weekly(today='2026-11-30')
    assert result['writer'] == 'sonnet' and calls == ['agy_opus', 'sonnet']


def test_order_exception_daily_reaches_python(tmp_path, monkeypatch, capsys):
    (tmp_path / "2026-11-25.json").write_text(json.dumps(REVIEW, ensure_ascii=False), encoding="utf-8")
    def fail(_):
        raise RuntimeError("quota reader failed")
    monkeypatch.setattr(R.codex_delegate, "automation_order", fail)
    for name in ("_run_agy_writer", "_run_hydrogen_writer", "_run_gemini_api_writer", "_run_codex_writer", "_run_sonnet_writer", "_run_colab_writer"):
        if hasattr(R, name):
            monkeypatch.setattr(R, name, lambda *a, **k: (None, "unavailable"))
    monkeypatch.setattr(R, "_gemini_api_writer", lambda *a, **k: (None, "unavailable"), raising=False)
    r = R.daily("hkjc", "2026-11-25", out_dir=tmp_path)
    assert r["writer"] == "python_fallback"
    assert "quota reader failed" in capsys.readouterr().err


def test_weekly_prompt_defers_retired_fields_to_gap_report():
    assert "gap_report.json" in R.OPUS_WEEKLY and "known_retired_fields" in R.OPUS_WEEKLY
    rendered = R.OPUS_WEEKLY.format(reviews_dir="r", since="2026-12-07", until="2026-12-14",
                                    ledger="l", sweep_dir="s", gap_report="g")
    assert "唔准當異常重報" in rendered


def test_forward_dedup_keeps_ledger_and_appends_evidence_once(tmp_path, monkeypatch):
    path = tmp_path / 'ledger.jsonl'
    monkeypatch.setattr(R, 'ledger_path', lambda: path)
    row = {'id': 'H-1', 'domain': 'au', 'state': 'forward', 'cohort': ['tag:a'], 'direction': 'model_over'}
    original = json.dumps(row) + '\n'
    path.write_text(original)
    h = {'cohort': ['tag:a'], 'direction': 'model_over', 'why': 'observation',
         'review': {'leak': False, 'worth': True}}
    assert R.register('au', '2026-12-20', [h], today='2026-12-20') == 0
    assert R.register('au', '2026-12-20', [h], today='2026-12-20') == 0
    assert path.read_text() == original
    evidence = [json.loads(x) for x in (tmp_path / 'hypothesis_evidence.jsonl').read_text().splitlines()]
    assert len(evidence) == 1 and evidence[0]['hypothesis_id'] == 'H-1'
    assert R.register('au', '2026-12-20', [dict(h, direction='model_under')], today='2026-12-20') == 1


@pytest.mark.parametrize("fallback", [False, True])
def test_ai_retry_delivery_after_disabled(tmp_path, monkeypatch, fallback):
    import racing_telegram as T
    day = "2026-11-25"
    _write_review(tmp_path, day)
    monkeypatch.setattr(R, "retry_pending", lambda **k: {})
    monkeypatch.setattr(R, "review_hypotheses", lambda *a: ([], None, ""))
    response = (None, "unavailable") if fallback else ({"narrative": "解讀。", "hypotheses": []}, "")
    monkeypatch.setattr(R, "run_gemini", lambda *a: response)
    statuses = iter(["disabled", "sent"])
    def send(text, *, audience):
        assert audience == "content"
        return {"ok": True, "status": next(statuses)}
    monkeypatch.setattr(T, "send_message", send)
    for delivered in [False, True, True]:
        R.daily("hkjc", day, telegram=True, out_dir=tmp_path)
        assert (tmp_path / f".{day}.ai-telegram-sent").exists() is delivered


def test_regenerated_review_markdown_tracks_confirmed_input(tmp_path, monkeypatch):
    day = "2026-11-25"
    path = _write_review(tmp_path, day)
    md = path.with_suffix(".md")
    md.write_text("# 日報")
    monkeypatch.setattr(R, "retry_pending", lambda **k: {})
    calls = []
    def writer(*args):
        calls.append(1)
        return {"narrative": "解讀。" + "新" * len(calls), "hypotheses": []}, ""
    monkeypatch.setattr(R, "run_gemini", writer)
    monkeypatch.setattr(R, "review_hypotheses", lambda *a: ([], None, ""))
    R.daily("hkjc", day, out_dir=tmp_path)
    for i in range(2):
        path.write_text(json.dumps(dict(REVIEW, generated_at=str(i))))
        md.write_text("# 重建")
        R.daily("hkjc", day, out_dir=tmp_path)
        assert len(calls) == 1 and md.read_text().count("## 🤖 AI 解讀") == 1
        assert "解讀。新" in md.read_text()
    path.write_text(json.dumps(dict(REVIEW, cohorts=[])))
    R.daily("hkjc", day, out_dir=tmp_path)
    assert len(calls) == 2 and "解讀。新新" in md.read_text()


@pytest.mark.parametrize("domain", ["au", "nba", "tennis"])
def test_manual_report_rebuild_keeps_ai_without_starting_writer(tmp_path, monkeypatch, domain):
    import post_review_sports as sports
    day = "2026-11-25"
    report = {"date": day, "summary": {"races": 1, "legs": 2}, "reconciliation": {"ok": True}}
    module, flag = (R.PR, "--platform") if domain == "au" else (sports, "--domain")
    monkeypatch.setattr(module, "build", lambda *args: report)
    monkeypatch.setattr(module, "render_md", lambda *args: "# 日報\n")
    args = [flag, domain, "--date", day, "--output-dir", str(tmp_path)]
    assert module.main(args) == 0
    monkeypatch.setattr(R, "run_gemini", lambda *a: ({"narrative": "上次解讀。", "hypotheses": []}, ""))
    monkeypatch.setattr(R, "review_hypotheses", lambda *a: ([], None, ""))
    R._daily_locked(domain, day, False, tmp_path, False)
    assert module.main(args) == 0
    md = tmp_path / f"{day}.md"
    assert "上次解讀。" in md.read_text()
    report["summary"]["legs"] += 1
    assert module.main(args) == 0
    assert "上次解讀。" not in md.read_text() and "待更新" in md.read_text()


def test_manual_review_projection_uses_json_keys_and_keeps_reviewed_hypotheses(tmp_path):
    day = "2026-11-25"
    report = {"race_updates": {"M": {1: {}, "status": "partial"}}}
    stored = json.loads(json.dumps(report))
    result = {"review_sha256": R.review_digest(stored), "status": "ok", "narrative": "",
              "hypotheses": [{"title": "測試假設", "cohort": [], "direction": "model_under"}]}
    (tmp_path / f"{day}.ai.json").write_text(json.dumps(result))
    R.PR.write_review(tmp_path, day, report, "# 日報")
    assert "測試假設" in (tmp_path / f"{day}.md").read_text()
