"""練馬師剩餘表現表版本化＋shadow＋自動回退（EXP-20261125-08）。"""
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import au_residual_shadow as shadow  # noqa: E402
import au_residual_versions as V  # noqa: E402
from au_racing_engine import people_overlays as P  # noqa: E402


def _payload(table, as_of, built="x"):
    return json.dumps({"experiment": "EXP-20261122-02", "built_at": built, "as_of": as_of, "trainers": table},
                      ensure_ascii=False).encode("utf-8")


T1 = {"jackbruce": [["2026-11-01", 5.0, 50]], "bob": [["2026-11-01", -2.0, 40]]}
T2 = {"jackbruce": [["2026-11-01", 5.0, 50], ["2026-11-02", 6.0, 55]], "bob": [["2026-11-01", -2.0, 40]]}   # 純追加
T2_REWRITE = {"jackbruce": [["2026-11-01", 9.0, 50], ["2026-11-02", 6.0, 55]], "bob": [["2026-11-01", -2.0, 40]]}
NOW1 = datetime(2026, 11, 1, 12, tzinfo=timezone.utc)   # 悉尼 11-01 晚
NOW2 = datetime(2026, 11, 2, 12, tzinfo=timezone.utc)


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.delenv("WC_AU_TRAINER_RESIDUAL_TABLE", raising=False)
    monkeypatch.setattr(P, "_data_root", lambda: tmp_path)
    P._resolve_pointer.cache_clear()
    return tmp_path


def _write_live(root, data):
    live = root / P.TABLE_NAME
    live.write_bytes(data)
    return live


# ── 指針解析 ／ 向後兼容 ──

def test_no_pointer_reads_live_file_exactly_as_before(root):
    live = _write_live(root, _payload(T1, "2026-11-01"))
    assert P.default_table_path() == live
    assert P.load_table() == T1


def test_env_override_ignores_pointer(root, tmp_path, monkeypatch):
    live = _write_live(root, _payload(T1, "2026-11-01"))
    V.commit(live, live.read_bytes(), as_of="2026-11-01", now=NOW1)
    other = tmp_path / "other.json"
    monkeypatch.setenv("WC_AU_TRAINER_RESIDUAL_TABLE", str(other))
    assert P.default_table_path() == other


def test_pointer_resolves_to_version_with_identical_bytes(root):
    data = _payload(T1, "2026-11-01")
    live = _write_live(root, data)
    out = V.commit(live, data, as_of="2026-11-01", now=NOW1)
    assert out["action"] == "activated"
    resolved = P.default_table_path()
    assert resolved != live and resolved.read_bytes() == data == live.read_bytes()
    ptr = json.loads((root / "AU_Trainer_Residual.active.json").read_text())
    assert ptr["sha256"] == hashlib.sha256(data).hexdigest() and ptr["version"].startswith("2026-11-01-")


def test_bad_sha_or_missing_file_falls_back_to_live(root):
    data = _payload(T1, "2026-11-01")
    live = _write_live(root, data)
    V.commit(live, data, as_of="2026-11-01", now=NOW1)
    ptr_path = root / "AU_Trainer_Residual.active.json"
    ptr = json.loads(ptr_path.read_text())
    ptr["sha256"] = "0" * 64
    ptr_path.write_text(json.dumps(ptr))
    P._resolve_pointer.cache_clear()
    assert P.default_table_path() == live
    ptr_path.write_text("{not json")
    P._resolve_pointer.cache_clear()
    assert P.default_table_path() == live


def test_same_bytes_is_noop_and_append_is_not_shadowed(root):
    d1, d2 = _payload(T1, "2026-11-01"), _payload(T2, "2026-11-02")
    live = _write_live(root, d1)
    V.commit(live, d1, as_of="2026-11-01", now=NOW1)
    assert V.commit(live, d1, as_of="2026-11-01", now=NOW1)["action"] == "unchanged"
    out = V.commit(live, d2, as_of="2026-11-02", now=NOW2)
    assert out["history_rewritten"] is False
    ptr = V.load_pointer(live)
    assert ptr["history"][-1]["shadow"] == "not_needed" and ptr["previous"]["as_of"] == "2026-11-01"


def test_rewrite_is_flagged_for_shadow(root):
    d1, d2 = _payload(T1, "2026-11-01"), _payload(T2_REWRITE, "2026-11-02")
    live = _write_live(root, d1)
    V.commit(live, d1, as_of="2026-11-01", now=NOW1)
    assert V.commit(live, d2, as_of="2026-11-02", now=NOW2)["history_rewritten"] is True
    assert V.load_pointer(live)["history"][-1]["shadow"] == "pending"


def test_prune_keeps_n_and_protected(root):
    live = root / P.TABLE_NAME
    for i in range(20):
        t = {"a": [[f"2026-10-{j + 1:02d}", float(j), j] for j in range(i + 1)]}
        V.commit(live, _payload(t, f"2026-10-{i + 1:02d}"), as_of=f"2026-10-{i + 1:02d}", now=NOW1, keep=5)
    files = list((root / "AU_Trainer_Residual.versions").glob("*.json"))
    assert len(files) == 5
    ptr = V.load_pointer(live)
    names = {f.name for f in files}
    assert Path(ptr["file"]).name in names and Path(ptr["previous"]["file"]).name in names


def test_rollback_flips_pointer_pins_and_never_deletes(root):
    d1, d2, d3 = _payload(T1, "2026-11-01"), _payload(T2_REWRITE, "2026-11-02"), _payload(T2_REWRITE, "2026-11-03", "y")
    live = _write_live(root, d1)
    v1 = V.commit(live, d1, as_of="2026-11-01", now=NOW1)["version"]
    V.commit(live, d2, as_of="2026-11-02", now=NOW2)
    before = sorted(p.name for p in (root / "AU_Trainer_Residual.versions").iterdir())
    V.rollback(live, to_version=v1, reason="test")
    P._resolve_pointer.cache_clear()
    assert P.default_table_path().read_bytes() == d1
    assert sorted(p.name for p in (root / "AU_Trainer_Residual.versions").iterdir()) == before
    assert V.commit(live, d3, as_of="2026-11-03", now=NOW2)["action"] == "saved_while_pinned"
    P._resolve_pointer.cache_clear()
    assert P.default_table_path().read_bytes() == d1      # 鎖定：新重建唔啟用
    events = [json.loads(x)["event"] for x in (root / "AU_Trainer_Residual.events.jsonl").read_text().splitlines()]
    assert "rollback" in events and "saved_while_pinned" in events
    assert V.unpin(live, actor="t")["action"] == "unpinned"
    assert V.load_pointer(live)["pinned"] is False


# ── 判法（合成數據） ──

def _w(version, prev, pt, lo):
    return {"version": version, "previous": {"version": prev}, "result": {"dlogloss": [pt, lo, lo + 0.01]}}


def approve_history(monkeypatch, version, previous):
    key = "trainer_residual_autorollback"
    record = dict(key=key, experiment=shadow.EXPERIMENT, metric="dlogloss_per_runner", harm="above",
                  version=f"{version}/{previous}", commit=shadow.rollback.MODEL_COMMIT, estimate=.02,
                  ci95=[.01, .03], corpus="synthetic", date_range=["2026-01-01", "2026-01-10"])
    monkeypatch.setattr(shadow.rollback, "load_history", lambda _: [record])


def test_decide_ci_lower_above_zero(monkeypatch):
    w = _w("v2", "v1", .002, .0005)
    since = "2026-12-01"
    assert "未有歷史重跑" in shadow.decide([w], since)["warning"]
    approve_history(monkeypatch, "v2", "wrong")
    assert "to" not in shadow.decide([w], since)
    approve_history(monkeypatch, "v2", "v1")
    assert shadow.decide([w], since)["to"] == "v1"
    assert shadow.decide([_w("v2", "v1", .002, -.0005)], since) is None


def test_decide_three_consecutive_points():
    ws = [_w("v2", "v1", .001, -.001), _w("v2", "v1", .001, -.001), _w("v3", "v2", .001, -.001)]
    since = "2026-12-01"
    check = shadow.decide(ws, since)
    assert "連續三個窗口" in check["warning"] and "to" not in check
    assert shadow.decide(ws[:2], since) is None
    assert shadow.decide([ws[0], _w("v2", "v1", -.001, -.002), *ws[1:]], since) is None
    empty = {"version": "v9", "previous": {"version": "v8"}, "result": {"dlogloss": None}}
    assert shadow.decide([ws[0], empty, *ws[1:]], since) == check
    assert shadow.decide([dict(w, result=dict(w["result"], acted=True)) for w in ws], since) is None


def test_window_days_strictly_after_activation():
    races = [{"date": d} for d in ("2026-11-01", "2026-11-02", "2026-11-03", "2026-11-05")]
    assert shadow.window_days(races, "2026-11-02", 7) == ["2026-11-03", "2026-11-05"]


def test_overlay_matches_engine_and_ignores_future_entries():
    table = {"jackbruce": [["2026-11-01", 5.0, 50], ["2026-11-10", 999.0, 51]], "bob": [["2026-11-01", -2.0, 40]]}
    field = ["jackbruce", "bob"]
    assert shadow.overlay("jackbruce", field, "2026-11-10", table) == P.trainer_feature("jackbruce", field, "2026-11-10", table)
    clean = {"jackbruce": [["2026-11-01", 5.0, 50]], "bob": table["bob"]}
    # 賽日（11-10）同日或之後嘅紀錄唔准用：有冇嗰筆未來紀錄，結果一樣
    assert shadow.overlay("jackbruce", field, "2026-11-10", table) == shadow.overlay("jackbruce", field, "2026-11-10", clean)


def _race(date, i, good):
    # 三匹入三甲；good 練馬師嗰兩匹入，bad 嗰兩匹唔入
    rows = []
    for j, (tr, pos) in enumerate((("good", 1), ("good", 2), ("mid", 3), ("bad", 4), ("bad", 5))):
        rows.append({"live": 50.0 - j * 0.5, "tres": 0.0, "trainer": tr, "pos": pos, "ability": 50.0})
    return {"date": date, "meeting": f"m{date}", "race": i, "rows": rows}


def test_evaluate_window_detects_clearly_worse_table():
    races = [_race(f"2026-11-{d:02d}", i, True) for d in range(3, 10) for i in range(1, 9)]
    cal = {r["date"]: (-0.4, 0.3, 1.0) for r in races}
    right = {"good": [["2026-11-01", 20.0, 50]], "bad": [["2026-11-01", -20.0, 50]], "mid": [["2026-11-01", 0.0, 50]]}
    wrong = {"good": [["2026-11-01", -20.0, 50]], "bad": [["2026-11-01", 20.0, 50]], "mid": [["2026-11-01", 0.0, 50]]}
    res = shadow.evaluate_window(races, cal, wrong, right)
    assert res["races_differ"] == len(races) and res["dlogloss"][1] > 0
    assert "未有歷史重跑" in shadow.decide([{"version": "new", "previous": {"version": "old"}, "result": res}], races[0]["date"])["warning"]
    same = shadow.evaluate_window(races, cal, right, right)
    assert same["races_differ"] == 0 and same["dlogloss"] is None


def test_run_end_to_end_rolls_back_rewrite_after_window(root, monkeypatch):
    right = {"good": [["2026-08-01", 20.0, 50]], "bad": [["2026-08-01", -20.0, 50]], "mid": [["2026-08-01", 0.0, 50]]}
    wrong = {"good": [["2026-08-01", -20.0, 50]], "bad": [["2026-08-01", 20.0, 50]], "mid": [["2026-08-01", 0.0, 50]]}
    d1, d2 = _payload(right, "2026-08-01"), _payload(wrong, "2026-08-01", "y")
    live = _write_live(root, d1)
    v1 = V.commit(live, d1, as_of="2026-08-01", now=datetime(2026, 9, 20, 12, tzinfo=timezone.utc))["version"]
    V.commit(live, d2, as_of="2026-08-01", now=datetime(2026, 9, 30, 12, tzinfo=timezone.utc))   # 改寫 → pending
    # warm-up／校準賽日＋啟用後賽日；啟用日（09-30 悉尼晚）當日同之前嘅唔入窗口
    days = [f"2026-08-{d:02d}" for d in range(5, 32)] + [f"2026-09-{d:02d}" for d in range(1, 31)] \
        + [f"2026-10-{d:02d}" for d in range(1, 9)]
    races = [_race(d, i, True) for d in days for i in range(1, 9)]
    for r in races:     # 令校準有變化
        r["rows"][3]["live"] += 1.0
    approve_history(monkeypatch, V.load_pointer(live)["version"], v1)
    status = shadow.run(live, races, apply=True)
    ev = status["evaluations"][-1]
    assert ev["window"][0] == "2026-10-01" and len(ev["window"]) == 7
    assert status["rollback_now"]["to"] == v1 and status["rollback_now"]["applied"]
    P._resolve_pointer.cache_clear()
    assert P.default_table_path().read_bytes() == d1 and V.load_pointer(live)["pinned"] is True
    assert V.load_pointer(live)["history"][-2]["windows"][0]["acted"] is True
    again = shadow.run(live, races, apply=True)     # 已鎖定 → 唔再回退
    assert again["rollback_now"] is None and again["state"] == "pinned"


def test_run_without_apply_does_not_touch_pointer(root):
    d1 = _payload(T1, "2026-11-01")
    live = _write_live(root, d1)
    V.commit(live, d1, as_of="2026-11-01", now=NOW1)
    before = (root / "AU_Trainer_Residual.active.json").read_bytes()
    status = shadow.run(live, [], apply=False, collect=lambda: [])
    assert status["state"] == "ok" and (root / "AU_Trainer_Residual.active.json").read_bytes() == before


def test_failed_rollback_remains_retryable(root, monkeypatch):
    live = root / P.TABLE_NAME
    ptr = {"version": "new", "history": [{"version": "new", "previous": {"version": "old"},
           "windows": [{"dlogloss": [0.1, 0.01, 0.2]}]}]}
    approve_history(monkeypatch, "new", "old")
    entry = ptr["history"][0]
    entry["history_rewritten"] = True
    result = entry["windows"][0]
    result["window"] = ["2026-12-01"]
    result["rollback_check"] = shadow.decide([{**entry, "result": result}], result["window"][0])
    monkeypatch.setattr(V, "load_pointer", lambda _live: ptr)
    written = []
    monkeypatch.setattr(V, "_write_pointer", lambda *args: written.append(args))
    def fail(*args, **kwargs):
        raise OSError("unreadable")
    monkeypatch.setattr(V, "rollback", fail)
    status = shadow.run(live, [], apply=True)
    assert status["rollback_now"]["applied"] is False
    assert status["state"] != "rolled_back"
    assert not ptr["history"][0]["windows"][0].get("acted")
    assert not written


def test_missing_table_remains_pending_for_retry(root, monkeypatch):
    d1, d2 = _payload(T1, "2026-11-01"), _payload(T2_REWRITE, "2026-11-02")
    live = _write_live(root, d1)
    V.commit(live, d1, as_of="2026-11-01", now=NOW1)
    V.commit(live, d2, as_of="2026-11-02", now=NOW2)
    monkeypatch.setattr(V, "read_table", lambda *args: None)
    status = shadow.run(live, [], apply=True)
    assert status["pending"] == 1
    assert V.load_pointer(live)["history"][-1]["shadow"] == "pending"


def test_rollback_pointer_and_acted_are_one_atomic_write(root, monkeypatch):
    d1, d2 = _payload(T1, '2026-11-01'), _payload(T2_REWRITE, '2026-11-02')
    live = _write_live(root, d1)
    v1 = V.commit(live, d1, as_of='2026-11-01', now=NOW1)['version']
    V.commit(live, d2, as_of='2026-11-02', now=NOW2)
    ptr = V.load_pointer(live)
    ptr['history'][-1]['windows'] = [{'dlogloss': [0.1, 0.01, 0.2]}]
    entry = ptr["history"][-1]
    approve_history(monkeypatch, entry["version"], v1)
    result = entry["windows"][0]
    result["window"] = ["2026-12-01"]
    result["rollback_check"] = shadow.decide([{**entry, "result": result}], result["window"][0])
    V._write_pointer(live, ptr, V.load_pointer(live))
    before = V._paths(live)[1].read_bytes()
    monkeypatch.setattr(V, '_write_pointer', lambda *a: (_ for _ in ()).throw(OSError('write failed')))
    result = shadow.run(live, [], apply=True)
    assert not result['rollback_now']['applied']
    assert V._paths(live)[1].read_bytes() == before
    assert V.load_pointer(live)['version'] != v1


def test_rollback_succeeds_when_event_log_write_fails_even_with_new_window(root, monkeypatch, capsys):
    """Sol #6：指針寫入成功後 write_event 拋 OSError，即使當輪有新窗口令 changed=True，亦唔會覆蓋回退且 applied=True。"""
    right = {"good": [["2026-08-01", 20.0, 50]], "bad": [["2026-08-01", -20.0, 50]], "mid": [["2026-08-01", 0.0, 50]]}
    wrong = {"good": [["2026-08-01", -20.0, 50]], "bad": [["2026-08-01", 20.0, 50]], "mid": [["2026-08-01", 0.0, 50]]}
    d1, d2 = _payload(right, "2026-08-01"), _payload(wrong, "2026-08-01", "y")
    live = _write_live(root, d1)
    v1 = V.commit(live, d1, as_of="2026-08-01", now=datetime(2026, 9, 20, 12, tzinfo=timezone.utc))["version"]
    V.commit(live, d2, as_of="2026-08-01", now=datetime(2026, 9, 30, 12, tzinfo=timezone.utc))
    days = [f"2026-08-{d:02d}" for d in range(5, 32)] + [f"2026-09-{d:02d}" for d in range(1, 31)] \
        + [f"2026-10-{d:02d}" for d in range(1, 9)]
    races = [_race(d, i, True) for d in days for i in range(1, 9)]
    for r in races:
        r["rows"][3]["live"] += 1.0

    def fail_event(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(V, "write_event", fail_event)
    approve_history(monkeypatch, V.load_pointer(live)["version"], v1)
    status = shadow.run(live, races, apply=True)
    assert status["rollback_now"]["applied"] is True
    assert status["rollback_now"]["to"] == v1
    assert "OSError: disk full" in status["rollback_now"]["event_log_error"]
    assert "warning" in status["rollback_now"]
    assert status["state"] == "rolled_back"
    assert "OSError: disk full" in capsys.readouterr().err
    # 指針已真正指返 v1、鎖定、同標記 acted，冇被舊 ptr 覆蓋
    ptr = V.load_pointer(live)
    assert ptr["version"] == v1 and ptr["pinned"] is True
    assert ptr["history"][-2]["windows"][0]["acted"] is True
    P._resolve_pointer.cache_clear()
    assert P.default_table_path().read_bytes() == d1


def test_rollback_survives_event_log_and_stderr_double_failure(root, monkeypatch):
    """Sol #6：事件日誌同 stderr 都寫唔到，rollback 都唔拋錯、回傳 event_log_error，shadow applied=True。"""
    right = {"good": [["2026-08-01", 20.0, 50]], "bad": [["2026-08-01", -20.0, 50]], "mid": [["2026-08-01", 0.0, 50]]}
    wrong = {"good": [["2026-08-01", -20.0, 50]], "bad": [["2026-08-01", 20.0, 50]], "mid": [["2026-08-01", 0.0, 50]]}
    d1, d2 = _payload(right, "2026-08-01"), _payload(wrong, "2026-08-01", "y")
    live = _write_live(root, d1)
    v1 = V.commit(live, d1, as_of="2026-08-01", now=datetime(2026, 9, 20, 12, tzinfo=timezone.utc))["version"]
    V.commit(live, d2, as_of="2026-08-01", now=datetime(2026, 9, 30, 12, tzinfo=timezone.utc))

    class BadErr:
        def write(self, *a):
            raise OSError("stderr closed")

        def flush(self):
            raise OSError("stderr closed")

    def fail_event(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(V, "write_event", fail_event)
    monkeypatch.setattr(V.sys, "stderr", BadErr())
    ptr = V.rollback(live, to_version=v1, reason="t")
    assert "disk full" in ptr["event_log_error"]
    loaded = V.load_pointer(live)
    assert loaded["version"] == v1 and loaded["pinned"] is True


def test_shadow_run_survives_event_log_and_stderr_double_failure_with_new_window(root, monkeypatch):
    """Sol #6 建議：shadow.run() 喺當輪新窗口＋事件日誌＋stderr 全部寫失敗下，仍然 applied、鎖定、窗口標記已處理。"""
    right = {"good": [["2026-08-01", 20.0, 50]], "bad": [["2026-08-01", -20.0, 50]], "mid": [["2026-08-01", 0.0, 50]]}
    wrong = {"good": [["2026-08-01", -20.0, 50]], "bad": [["2026-08-01", 20.0, 50]], "mid": [["2026-08-01", 0.0, 50]]}
    d1, d2 = _payload(right, "2026-08-01"), _payload(wrong, "2026-08-01", "y")
    live = _write_live(root, d1)
    v1 = V.commit(live, d1, as_of="2026-08-01", now=datetime(2026, 9, 20, 12, tzinfo=timezone.utc))["version"]
    V.commit(live, d2, as_of="2026-08-01", now=datetime(2026, 9, 30, 12, tzinfo=timezone.utc))
    days = [f"2026-08-{d:02d}" for d in range(5, 32)] + [f"2026-09-{d:02d}" for d in range(1, 31)] \
        + [f"2026-10-{d:02d}" for d in range(1, 9)]
    races = [_race(d, i, True) for d in days for i in range(1, 9)]
    for r in races:
        r["rows"][3]["live"] += 1.0

    class BadErr:
        def write(self, *a):
            raise OSError("stderr closed")

        def flush(self):
            raise OSError("stderr closed")

    def fail_event(*args, **kwargs):
        raise OSError("disk full")

    writes = []
    write_pointer = V._write_pointer

    def record_pointer(*args, **kwargs):
        writes.append(1)
        return write_pointer(*args, **kwargs)

    monkeypatch.setattr(V, "write_event", fail_event)
    monkeypatch.setattr(V.sys, "stderr", BadErr())
    monkeypatch.setattr(V, "_write_pointer", record_pointer)
    approve_history(monkeypatch, V.load_pointer(live)["version"], v1)
    status = shadow.run(live, races, apply=True)
    assert status["rollback_now"]["applied"] is True
    assert "disk full" in status["rollback_now"]["event_log_error"]
    assert len(writes) == 1
    ptr = V.load_pointer(live)
    assert ptr["version"] == v1 and ptr["pinned"] is True
    assert ptr["history"][-2]["windows"][0]["acted"] is True


@pytest.mark.parametrize("dlogloss,expected", [([.002, -.001, .003], "連續三個"), ([.002, .001, .003], "未有歷史重跑")])
def test_apply_without_history_freezes_warning_and_preserves_pointer_target(root, monkeypatch, dlogloss, expected):
    import au_logloss_ruler as ruler
    live = _write_live(root, _payload(T1, "2026-11-01"))
    v1 = V.commit(live, live.read_bytes(), as_of="2026-11-01", now=NOW1)["version"]
    v2 = V.commit(live, _payload(T2_REWRITE, "2026-11-02"), as_of="2026-11-02", now=NOW2)["version"]
    monkeypatch.setattr(ruler, "eligible", lambda r: r)
    monkeypatch.setattr(ruler, "calibrations", lambda *a: {})
    monkeypatch.setattr(shadow, "evaluate_window", lambda *a: {"dlogloss": dlogloss})
    races = [{"date": f"2026-11-{d:02d}", "rows": []} for d in range(3, 24)]
    got = shadow.run(live, races, apply=True)
    assert expected in got["window_warnings"][f"{v2}/3/2026-11-23"] and got["rollback_now"] is None
    ptr = V.load_pointer(live)
    assert ptr["version"] == v2 and ptr["pinned"] is False
    before = V._paths(live)[1].read_bytes()
    approve_history(monkeypatch, v2, v1)
    again = shadow.run(live, races, apply=True)
    assert again["window_warnings"] == got["window_warnings"] and again["rollback_now"] is None
    assert V._paths(live)[1].read_bytes() == before


def test_manual_pin_during_window_cannot_be_undone_by_shadow(root, monkeypatch):
    import au_logloss_ruler as ruler
    live = _write_live(root, _payload(T1, "2026-11-01"))
    old = V.commit(live, live.read_bytes(), as_of="2026-11-01", now=NOW1)["version"]
    V.commit(live, _payload(T2_REWRITE, "2026-11-02"), as_of="2026-11-02", now=NOW2)
    monkeypatch.setattr(ruler, "eligible", lambda r: r)
    monkeypatch.setattr(ruler, "calibrations", lambda *a: {})
    def concurrent_pin(*a):
        V.rollback(live, to_version=old, reason="manual")
        return {"dlogloss": [.01, -.01, .02]}
    monkeypatch.setattr(shadow, "evaluate_window", concurrent_pin)
    with pytest.raises(ValueError, match="指針已變"):
        shadow.run(live, [{"date": f"2026-11-{d:02d}", "rows": []} for d in range(3, 10)], apply=True)
    latest = V.load_pointer(live)
    assert latest["pinned"] and latest["version"] == old and latest["rollback"]["reason"] == "manual"
