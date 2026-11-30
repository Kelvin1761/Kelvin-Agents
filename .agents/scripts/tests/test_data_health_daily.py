"""每日數據健康總檢（2026-11-30）：脈搏判死／休季、Telegram 只報新嘢同恢復。"""
import json
import sqlite3
import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import data_health_daily as D  # noqa: E402

NOW = 1_800_000_000.0
H = 3600.0


def src(domain, name, age_h, max_h, pulse=False):
    ts = None if age_h is None else NOW - age_h * H
    return D.Source(domain, name, max_h, lambda: ts, pulse=pulse)


def test_pulse_fresh_and_source_stale_is_dead():
    rows = D.check_sources([src("tennis", "盤口", 1, 30, pulse=True), src("tennis", "WTA 發球", 600, 30)], NOW)
    assert [r["status"] for r in rows] == ["ok", "dead"]


def test_pulse_stale_means_dormant_not_dead():
    # 休季：脈搏都過期 → 唔嗌
    rows = D.check_sources([src("nba", "盤口", 200, 30, pulse=True), src("nba", "ESPN", 200, 30)], NOW)
    assert [r["status"] for r in rows] == ["dormant", "dormant"]


def test_never_seen_source_is_dead_when_domain_active():
    rows = D.check_sources([src("au", "排位", 2, 30, pulse=True), src("au", "新來源", None, 30)], NOW)
    assert rows[1]["status"] == "dead" and rows[1]["age_h"] is None


def test_reader_exception_does_not_block_others():
    def boom():
        raise OSError("disk")
    rows = D.check_sources([src("au", "排位", 2, 30, pulse=True), D.Source("au", "壞", 30, boom)], NOW)
    assert rows[1]["status"] == "dead" and "OSError" in rows[1]["error"]


def test_tennis_provider_last_ignores_errors(tmp_path):
    db = tmp_path / "t.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE raw_api_responses (provider_name TEXT, endpoint TEXT, status_code INT, fetched_at TEXT)")
    con.executemany("INSERT INTO raw_api_responses VALUES (?,?,?,?)", [
        ("wta_official_stats", "/x", 200, "2026-11-05T07:01:28Z"),
        ("wta_official_stats", "/x", 500, "2026-11-29T07:00:00Z"),   # 失敗唔算
    ])
    con.commit()
    con.close()
    ts = D.tennis_provider_last("wta_official_stats", db=db)
    assert ts == D._iso_ts("2026-11-05T07:01:28Z")


def _rep(dead_names):
    return {"date": "2026-11-30", "summary": {"dead_sources": len(dead_names), "dormant_domains": [], "field_alerts": 0,
                                               "stale_jobs": 0, "ok": not dead_names},
            "sources": [{"domain": "tennis", "source": n, "status": "dead", "pulse": False, "model_input": True,
                         "max_age_h": 30, "age_h": 600, "note": ""} for n in dead_names],
            "field_alerts": {}, "coverage_gaps": {}, "stale_jobs": []}


def test_telegram_only_new_and_healed(tmp_path, monkeypatch):
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path))
    sent = []
    fake = types.SimpleNamespace(send_message=lambda msg, audience: sent.append((msg, audience)) or {"ok": True})
    monkeypatch.setitem(sys.modules, "racing_telegram", fake)
    D.write_and_notify(_rep(["WTA 發球"]), telegram=True)
    assert len(sent) == 1 and sent[0][1] == "primary"
    D.write_and_notify(_rep(["WTA 發球"]), telegram=True)          # 同一件事：唔再報
    assert len(sent) == 1
    D.write_and_notify(_rep([]), telegram=True)                    # 恢復：報一次
    assert len(sent) == 2 and "已恢復" in sent[1][0]
    assert json.loads((tmp_path / "data_health" / "latest.json").read_text())["date"] == "2026-11-30"


def test_every_source_has_known_domain_and_one_pulse():
    srcs = D.build_sources()
    domains = {s.domain for s in srcs}
    assert domains == {"au", "hkjc", "nba", "tennis"}
    for d in domains:
        assert sum(s.pulse for s in srcs if s.domain == d) == 1, d


def test_registered_in_job_freshness():
    import job_freshness as J
    assert "central-wong-choi.data-health" in J.REGISTRY
