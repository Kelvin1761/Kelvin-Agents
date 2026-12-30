"""I436／I407：混合排名逐場用量（唯讀），同撤回監察分類（只列唔改）。"""
from __future__ import annotations

import json
import shutil
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[1]))
sys.path.insert(0, str(HERE.parents[3] / "shared_racing/tests"))
import au_blend_usage as U  # noqa: E402
import blend_fixture as BF  # noqa: E402

NOW = datetime(2026, 12, 26, 22, tzinfo=timezone.utc)
CUTOFF = NOW + timedelta(hours=1)


def _world(tmp_path, monkeypatch):
    import corpus_exclusions
    import corpus_paths
    import live_record_exclusions
    import unified_reflector_core as core

    live = tmp_path / "AU_Racing"
    blended = live / "2026-12-27 Randwick Race 1-3"
    BF.blended_meeting(blended, now=NOW, start=NOW + timedelta(hours=3), races=(1, 2, 3))
    snap = tmp_path / "snap" / blended.name
    shutil.copytree(blended, snap)                         # 晚更全場快照：三場都有收據
    (blended / BF.R.receipt_name(2)).unlink()              # 之後 R2 收據冇咗（排程記錄寫住預算唔夠）
    (snap / BF.R.receipt_name(2)).unlink()
    stale = BF.logic(3, scores=(70.0, 62.5, 58.0, 50.0))    # 早更重評：R3 收據失效
    BF.write_race(blended, stale)

    per_race = live / "2026-12-28 Flemington Race 1-1"
    per_race.mkdir(parents=True)
    BF.write_race(per_race, BF.logic(1))
    sealed = per_race / "_prediction_snapshots" / "one"
    sealed.mkdir(parents=True)
    (sealed / "manifest.json").write_text(json.dumps({"created_at": "2026-12-28T10:00:00+11:00"}))
    (sealed / "Race_Snapshot_Scope.json").write_text('{"scope":"per_race"}')

    excluded = live / "2026-12-28 Albany Race 1-1"
    excluded.mkdir(parents=True)
    BF.write_race(excluded, BF.logic(1))
    dropped = live / "2026-12-29 Ascot Race 1-1"
    dropped.mkdir(parents=True)
    BF.write_race(dropped, BF.logic(1))
    old = live / "2026-12-26 Old Race 1-1"
    old.mkdir(parents=True)
    BF.write_race(old, BF.logic(1))

    every = [blended, per_race, excluded, dropped, old]
    monkeypatch.setattr(corpus_paths, "meeting_dirs",
                        lambda root, include_excluded=False: every if include_excluded else every[:3] + every[4:])
    monkeypatch.setattr(corpus_exclusions, "load_exclusions",
                        lambda domain="au": {dropped.name: {"meeting": dropped.name, "reason": "results_mismatch"}})
    monkeypatch.setattr(live_record_exclusions, "exclusion",
                        lambda platform, meeting, path=None: {"reason": "x", "detail": "人手剔走"}
                        if Path(str(meeting)).name == excluded.name else None)
    monkeypatch.setattr(core, "select_prerace_snapshot",
                        lambda meeting, *a, **k: (snap, NOW, CUTOFF) if meeting == blended else (None, None, CUTOFF))

    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "run-morning-20261227T100000.json").write_text(json.dumps({"steps": [
        {"step": "model-blend", "meeting": blended.name, "result": "budget", "wanted": [2], "used": [],
         "fallback": {"budget": [2]}}]}))
    (logs / "run-evening-20261220T223000.json").write_text(json.dumps({"steps": [      # 太舊，唔讀
        {"step": "model-blend", "meeting": blended.name, "result": "error", "wanted": [1], "used": [], "fallback": {}}]}))
    (logs / "run-evening-20261227T223000.json").write_text("{broken")
    return live, logs, [p.read_bytes() for p in sorted(blended.iterdir()) if p.is_file()], blended


def test_per_race_usage_reasons_and_forward_classes(tmp_path, monkeypatch):
    live, logs, before, blended = _world(tmp_path, monkeypatch)
    rows = U.collect(live, log_dir=logs)
    got = {(r["meeting"][11:], r["race"]): (r["used"], r["fallback"], r["forward_text"]) for r in rows}
    assert got == {
        ("Randwick Race 1-3", 1): (True, None, "全場快照有有效混合收據（未核對賽果）"),
        ("Randwick Race 1-3", 2): (False, "今班混合時間預算不足", "全場快照冇收據（純引擎，唔計）"),
        ("Randwick Race 1-3", 3): (False, "重評後收據失效", "全場快照有有效混合收據（未核對賽果）"),
        ("Flemington Race 1-1", 1): (False, U.fallback_text(U.NO_REQUEST), "只有逐場快照"),
        ("Albany Race 1-1", 1): (False, U.fallback_text(U.NO_REQUEST), "刻意剔走（人手剔走）"),
        ("Ascot Race 1-1", 1): (False, U.fallback_text(U.NO_REQUEST), "刻意剔走（語料剔除）（results_mismatch）"),
    }
    assert [p.read_bytes() for p in sorted(blended.iterdir()) if p.is_file()] == before      # 只讀
    total = U.summarise(rows)
    assert total["races"] == 6 and total["used"] == 1 and total["engine_only"] == 5


def test_review_block_today_and_total_and_markdown(tmp_path, monkeypatch):
    live, logs, _, _ = _world(tmp_path, monkeypatch)
    block = U.review_block(live, "2026-12-28", log_dir=logs)
    assert block["today"]["races"] == 2 and block["total"]["races"] == 5 and block["total"]["used"] == 1
    text = "\n".join(U.render_md(block, "2026-12-28"))
    assert "用到混合 1" in text and "只有逐場快照 1" in text and "刻意剔走（人手剔走） 1" in text
    assert U.review_block(live, "2026-12-26", log_dir=logs) is None          # 開始日之前唔顯示


def test_post_review_shows_block_and_survives_errors(tmp_path, monkeypatch):
    sys.path.insert(0, str(HERE.parents[3] / "shared_racing/scripts"))
    import post_review as P
    monkeypatch.setattr(U, "review_block", lambda root, day: {"since": "2026-12-27", "note": "n",
                        "today": U.summarise([]), "total": U.summarise([])})
    assert P._blend_usage("2026-12-28", tmp_path)["since"] == "2026-12-27"

    def boom(root, day):
        raise OSError("disk")
    monkeypatch.setattr(U, "review_block", boom)
    usage = P._blend_usage("2026-12-28", tmp_path)
    assert usage == {"error": "OSError: disk"}
    rv = {"platform": "au", "date": "2026-12-28", "reconciliation": {"missing_races": 0}, "rules": "",
          "summary": {"races": 0}, "meetings": [], "cohorts": [], "blend_usage": usage}
    assert "混合排名用量出錯：OSError: disk" in P.render_md(rv)
    rv["blend_usage"] = {"since": "2026-12-27", "note": "n", "today": U.summarise([]), "total": U.summarise([])}
    assert "## 混合排名用量" in P.render_md(rv)


def test_snapshot_receipt_is_not_claimed_as_counted_without_results(tmp_path, monkeypatch):
    live, logs, _, _ = _world(tmp_path, monkeypatch)
    block = U.review_block(live, "2026-12-28", log_dir=logs)
    text = "\n".join(U.render_md(block, "2026-12-28"))
    assert "全場快照有有效混合收據" in text
    assert "：計入撤回監察" not in text
    assert "未核對賽果" in text


def test_json_uses_valid_receipt_not_counted(tmp_path, monkeypatch, capsys):
    live, logs, _, _ = _world(tmp_path, monkeypatch)
    assert U.main(["--data-root", str(live), "--log-dir", str(logs), "--json"]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert rows[0]["forward"] == "valid_receipt"
    assert all(row["forward"] != "counted" for row in rows)
