"""Unified HKJC eval harness: paired compare must produce a Stage 4 verdict and
drop meetings whose leaves were dead (e.g. 2026-04 speed_score)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

import hkjc_eval_harness as harness  # noqa: E402


def _rows(path: Path, good_flip: bool, dead_first: bool):
    lines = []
    for day_index in range(10):
        day = f"2026-09-{day_index + 1:02d}"
        for race in range(1, 4):
            good = bool((race + day_index) % 2) if not good_flip else True
            lines.append(json.dumps({
                "arm": "x", "date": day, "meeting": f"{day}_ShaTin", "race": race,
                "venue": "沙田", "awt": False, "distance": 1200, "field": 12,
                "picks": [1, 2, 3], "gold": good, "gold_strict": good, "good_positional": good,
                "champion": good, "top3_capture_at5": 0.6, "ndcg_at5": 0.5,
                "competitive_recall_at5": 0.5, "mean_top3_model_rank": 4.0,
                "meeting_dead_fields": ["speed_score"] if dead_first and day_index == 0 else [],
            }))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_compare_produces_verdict_and_excludes_dead_meetings(tmp_path, capsys):
    base, cand = tmp_path / "b.jsonl", tmp_path / "c.jsonl"
    _rows(base, good_flip=False, dead_first=True)
    _rows(cand, good_flip=False, dead_first=True)
    out = tmp_path / "r.json"
    assert harness.main(["compare", str(base), str(cand), "--leakage-audit-passed",
                         "--stage4", "fixed_rule", "--out", str(out)]) == 0
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["races"] == 27            # first meeting (3 races) dropped: dead speed_score
    assert report["races_with_ranking_change"] == 0
    assert report["verdict"]["verdict"] == "REJECT"   # identical arms cannot win


def test_meeting_pattern_ignores_analyst_copies():
    assert harness.MEETING_RE.match("2026-10-07_HappyValley")
    assert not harness.MEETING_RE.match("2026-04-01_ShaTin (Kelvin)")


def test_replay_formline_cutoff_and_instance_isolation(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    import hkjc_auto_orchestrator as orch

    facts = tmp_path / "facts.md"
    legacy = """### 馬號 1 — 測試
🔗 **賽績線:**
| # | 日期 | 賽事 | 我嘅名次 | 對手 | 後續比賽Class | 對手後續成績 | 強度評估 |
|---|---|---|---|---|---|---|---|
| 1 | 2026/11/01 | 田 R1 | 4 | [1] 甲 (頭馬) | 第四班 | 出 1 次: 1 勝 | ✅ 強組 |
"""
    facts.write_text(legacy, encoding="utf-8")
    monkeypatch.setattr(orch, "_facts_path_for_logic", lambda *_: facts)
    folder = tmp_path / "2026-12-09_ShaTin"
    folder.mkdir()
    race_file = folder / "Race_1_Logic.json"
    def policy(logic_day):
        race_file.write_text(json.dumps({"race_analysis": {"race_date": logic_day}}))
        return harness._replay_formline_policy(orch, race_file, "2026-12-09")

    assert policy("2026-12-09") == (True, False)
    assert policy("2026-12-11") == (False, True)
    assert policy("2026-12-08") == (False, True)
    assert harness._replay_formline_policy(orch, race_file, "2026-12-08") == (True, False)
    assert policy("2026-12-11")[0] is False
    assert harness._replay_formline_policy(orch, race_file, "2026-12-11") == (False, False)

    replay = orch.HKJCAutoOrchestrator(folder, trust_legacy_formline_facts=True)
    live = orch.HKJCAutoOrchestrator(folder)
    def load(instance):
        return orch._load_formline_opponent_summaries(
            race_file, {"race_date": "2026-12-09", "race_class": "第四班"}, {"1": {}},
            trust_legacy=instance.trust_legacy_formline_facts)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(load, [replay, live] * 30))
    assert all(results[::2]) and not any(results[1::2])
    assert orch.TRUST_LEGACY_FORMLINE_FACTS is False
    facts.write_text(legacy.replace("🔗 **賽績線:**", "🔗 **賽績線:**\n  **後續賽績截點（不含）:** 2026-12-09"), encoding="utf-8")
    assert load(live)


def test_dead_fields_respect_engine_policy(monkeypatch):
    from hkjc_racing_engine import scoring

    rows = [{"_leaf_values": {"track_going_score": [60, 60],
                              "trackwork_trend_score": [60, 60],
                              "speed_score": [60, 60]},
             "_provenance": [{"track_going_score": "policy_neutral"}] * 2}]
    monkeypatch.setattr(scoring, "TRACKWORK_SCORING", "off")
    assert harness._meeting_dead_fields(rows) == ["speed_score"]
    monkeypatch.setattr(scoring, "TRACKWORK_SCORING", "on")
    assert harness._meeting_dead_fields(rows) == ["speed_score", "trackwork_trend_score"]
    rows[0]["_provenance"][0] = {"track_going_score": "actual_data"}
    assert harness._meeting_dead_fields(rows) == ["speed_score", "track_going_score", "trackwork_trend_score"]


def test_concurrent_production_scoring_never_inherits_replay_trust(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    import hkjc_auto_orchestrator as orch
    from hkjc_racing_engine import joint_lock2

    monkeypatch.setattr(joint_lock2, "ENABLED", False)
    for name in ("_align_runner_headers", "_enrich_profile_history", "_attach_upcoming_entries", "_attach_past_runs"):
        monkeypatch.setattr(orch, name, lambda *args, **kwargs: None)
    barrier = Barrier(2)
    class Captured(Exception):
        pass
    def capture(*args, trust_legacy):
        barrier.wait(timeout=5)
        raise Captured(trust_legacy, orch.TRUST_LEGACY_FORMLINE_FACTS)
    monkeypatch.setattr(orch, "_load_formline_opponent_summaries", capture)
    replay = orch.HKJCAutoOrchestrator(tmp_path, trust_legacy_formline_facts=True)
    live = orch.HKJCAutoOrchestrator(tmp_path)
    def score(instance):
        try:
            instance.score_logic_data(tmp_path / "Race_1_Logic.json", {"race_analysis": {"race_date": "2026-12-09"}, "horses": {}})
        except Captured as exc:
            return exc.args
        raise AssertionError("scoring did not reach formline loader")
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert list(pool.map(score, (replay, live))) == [(True, False), (False, False)]
    assert orch.TRUST_LEGACY_FORMLINE_FACTS is False
