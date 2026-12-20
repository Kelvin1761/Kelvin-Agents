"""Tests for NBA ledger/postgame in-run memoization and per-day persistent cache."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

AUTO_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = AUTO_DIR.parents[3]
BACKEND_DIR = REPO_ROOT / "Horse_Racing_Dashboard" / "backend"
for _p in (str(AUTO_DIR), str(AUTO_DIR.parent), str(BACKEND_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import nba_ledger_cache as cache_mod  # noqa: E402
import nba_market_ledger as ledger  # noqa: E402
from services import nba_tracking  # noqa: E402

DAY = "2026-12-15"
DAY2 = "2026-12-16"
SHA = "a" * 64


def _load_script(rel: str):
    path = REPO_ROOT / rel
    spec = importlib.util.spec_from_file_location(f"test_cache_{path.parent.name}", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    return mod


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows), encoding="utf-8")


def _sample_day_rows(day: str, *, y: int = 1, settled_at: str = "2026-12-15T06:00:00+00:00",
                     outcome: str | None = None, p_final: float = 0.65,
                     model_id: str = "nba_engine:ms2m2:test123") -> list[dict]:
    outcome = outcome or ("hit" if y == 1 else "miss")
    verify_status = "✅ HIT" if y == 1 else "❌ MISS"
    actual = 25 if y == 1 else 15
    return [
        {
            "row_type": "price_obs", "target_date": day, "game_tag": "BOS_LAL",
            "player": "Jayson Tatum", "market": "pts", "line": 20.0, "side": "over",
            "price": 1.80, "complement_price": None, "price_source": "milestone_one_sided",
            "captured_at": f"{day}T01:00:00+00:00", "recorded_at": f"{day}T01:01:00+00:00",
            "post_tip": False, "late_write": False, "tip_unknown": False,
            "season_phase": "REGULAR_SEASON",
        },
        {
            "row_type": "price_obs", "target_date": day, "game_tag": "BOS_LAL",
            "player": "Jayson Tatum", "market": "pts", "line": 20.0, "side": "over",
            "price": 1.75, "complement_price": 2.05, "ou_line": 19.5, "price_source": "ou_two_way",
            "captured_at": f"{day}T01:30:00+00:00", "recorded_at": f"{day}T01:31:00+00:00",
            "post_tip": False, "late_write": False, "tip_unknown": False,
            "season_phase": "REGULAR_SEASON",
        },
        {
            "row_type": "model_obs", "target_date": day, "game_tag": "BOS_LAL",
            "player": "Jayson Tatum", "team": "BOS", "market": "pts", "line": 20.0, "side": "over",
            "snapshot_id": f"snap_{day}", "snapshot_role": "production",
            "snapshot_created_at": f"{day}T01:05:00+00:00",
            "odds_captured_at": f"{day}T01:00:00+00:00",
            "recorded_at": f"{day}T01:06:00+00:00",
            "tip_off": f"{day}T03:00:00+00:00", "tip_source": "official_schedule",
            "post_tip": False, "late_write": False, "tip_unknown": False,
            "price_at_model": 1.80, "p_final": p_final, "p_s2": 0.50, "p_ms2": 0.62, "p_ms3": p_final,
            "p_ms2_m2": 0.63, "p_ms4": p_final, "pool_persist": 25.0,
            "first_game_out_pool": 10.0, "returning_pool": 0.0,
            "picked": True, "probability_model_id": model_id,
            "season_phase": "REGULAR_SEASON",
        },
        {
            "row_type": "settlement", "target_date": day, "game_tag": "BOS_LAL",
            "player": "Jayson Tatum", "market": "pts", "line": 20.0, "side": "over",
            "outcome": outcome, "y": y, "actual": actual, "minutes": 34.0,
            "verify_status": verify_status, "results_sha256": SHA,
            "settled_at": settled_at,
        },
    ]


def _canonical_sha256(report: dict) -> str:
    stripped = {k: v for k, v in report.items() if k != "generated_at"}
    return hashlib.sha256(
        json.dumps(stripped, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()


# ── Core cache primitive tests ──────────────────────────────────────────────

def test_in_run_cache_nesting_and_stat_invalidation(tmp_path):
    p = tmp_path / "sample.json"
    p.write_text('{"v": 1}', encoding="utf-8")
    assert cache_mod.active_run_cache() is None
    with cache_mod.in_run_cache() as outer:
        assert cache_mod.read_json_cached(p) == {"v": 1}
        assert len(outer.json_docs) == 1
        with cache_mod.in_run_cache() as inner:
            assert inner is outer
            assert cache_mod.read_json_cached(p) == {"v": 1}
        # Still active inside outer scope; rewrite invalidates immediately.
        p.write_text('{"v": 22}', encoding="utf-8")
        assert cache_mod.read_json_cached(p) == {"v": 22}
    assert cache_mod.active_run_cache() is None


def test_fingerprint_detects_same_size_same_mtime_edit(tmp_path):
    p = tmp_path / "data.jsonl"
    p.write_text('{"y": 1}\n', encoding="utf-8")
    fp = cache_mod.file_fingerprint(p)
    assert fp is not None
    assert cache_mod.fingerprint_matches(p, fp)
    st = p.stat()
    # Rewrite with exact same byte length and restore exact original mtime.
    p.write_text('{"y": 0}\n', encoding="utf-8")
    os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns))
    assert p.stat().st_size == fp["size"]
    assert p.stat().st_mtime_ns == fp["mtime_ns"]
    assert not cache_mod.fingerprint_matches(p, fp)


def test_day_cache_corrupt_entry_recovers_cleanly(tmp_path):
    src = tmp_path / "input.jsonl"
    src.write_text("abc\n", encoding="utf-8")
    dc = cache_mod.DayCache(tmp_path / "cache", "unit_v1")
    code_ver = cache_mod.code_fingerprint("unit_v1", version="1")
    dc.put("2026-12-15", {"ledger": src}, code_ver, {"ok": True})
    assert dc.get("2026-12-15", {"ledger": src}, code_ver) == ({}, {"ok": True})
    # Corrupt cache file on disk -> treated as miss, no exception.
    (tmp_path / "cache" / "unit_v1" / "2026-12-15.json").write_text("{broken", encoding="utf-8")
    assert dc.get("2026-12-15", {"ledger": src}, code_ver) is None


# ── nba_market_ledger.evaluate() cache & invalidation tests ─────────────────

def test_market_ledger_evaluate_cache_parity_and_invalidation(tmp_path, monkeypatch):
    root = tmp_path / "market"
    monkeypatch.setenv(ledger.ENV_ROOT, str(root))
    path1 = ledger.ledger_path(root, DAY)
    path2 = ledger.ledger_path(root, DAY2)
    _write_jsonl(path1, _sample_day_rows(DAY, y=1, settled_at=f"{DAY}T06:00:00+00:00"))
    _write_jsonl(path2, _sample_day_rows(DAY2, y=0, settled_at=f"{DAY2}T06:00:00+00:00"))

    compute_calls = []
    real_compute = ledger._compute_evaluation_day

    def spy_compute(r, day, **kw):
        compute_calls.append(day)
        return real_compute(r, day, **kw)

    monkeypatch.setattr(ledger, "_compute_evaluation_day", spy_compute)

    # 1. Cold run populates cache without touching reports/.
    cold = ledger.evaluate(root=root)
    assert compute_calls == [DAY, DAY2]
    assert not (root / "reports").exists()
    assert (root / "cache" / "ledger_eval_v1" / f"{DAY}.reg.json").is_file()

    # 2. Warm run hits cache (0 recomputes) and matches bit-for-bit (excluding generated_at).
    compute_calls.clear()
    warm = ledger.evaluate(root=root)
    assert compute_calls == []
    assert _canonical_sha256(warm) == _canonical_sha256(cold)

    # 3. Result correction on DAY (same byte size + same mtime!) invalidates ONLY DAY.
    st = path1.stat()
    orig_text = path1.read_text(encoding="utf-8")
    # Replace "y": 1 -> "y": 0 (exact same byte count!) and restore mtime.
    corrected = orig_text.replace('"y": 1', '"y": 0').replace('"actual": 25', '"actual": 15')
    assert len(corrected.encode("utf-8")) == st.st_size
    path1.write_text(corrected, encoding="utf-8")
    os.utime(path1, ns=(st.st_atime_ns, st.st_mtime_ns))

    compute_calls.clear()
    after_edit = ledger.evaluate(root=root)
    assert compute_calls == [DAY]
    assert after_edit["overall"]["variants"]["p_final"]["market_raw_close"]["brier_model"] != \
        cold["overall"]["variants"]["p_final"]["market_raw_close"]["brier_model"]

    # 4. Code version change invalidates ALL cached days.
    compute_calls.clear()
    monkeypatch.setattr(ledger, "EVAL_CACHE_VERSION", "2")
    after_code = ledger.evaluate(root=root)
    assert compute_calls == [DAY, DAY2]
    assert _canonical_sha256(after_code) == _canonical_sha256(after_edit)


def test_market_ledger_evaluate_skips_cache_for_future_settlement(tmp_path, monkeypatch):
    root = tmp_path / "market"
    monkeypatch.setenv(ledger.ENV_ROOT, str(root))
    future = (datetime.now(timezone.utc) + timedelta(hours=4)).isoformat()
    _write_jsonl(ledger.ledger_path(root, DAY), _sample_day_rows(DAY, y=1, settled_at=future))

    compute_calls = []
    real_compute = ledger._compute_evaluation_day

    def spy_compute(r, day, **kw):
        compute_calls.append(day)
        return real_compute(r, day, **kw)

    monkeypatch.setattr(ledger, "_compute_evaluation_day", spy_compute)
    ledger.evaluate(root=root)
    ledger.evaluate(root=root)
    assert compute_calls == [DAY, DAY]


# ── nba_tracking settlement cache tests ─────────────────────────────────────

def test_tracking_settlement_cache_invalidation_and_corrupt_preserved(tmp_path, monkeypatch):
    root = tmp_path / "market"
    path = root / "ledger" / f"{DAY}.jsonl"
    _write_jsonl(path, _sample_day_rows(DAY, y=1, settled_at=f"{DAY}T06:00:00+00:00"))
    day_cache = cache_mod.DayCache(root / "cache", "tracking_settlements_v1")
    code_ver = cache_mod.code_fingerprint(
        "tracking_settlements_v1", Path(nba_tracking.__file__), version=str(nba_tracking.TRACKING_CACHE_VERSION)
    )

    s1, a1, e1 = nba_tracking._load_day_settlements(root, DAY, day_cache=day_cache, code_version=code_ver)
    assert len(s1) == 1
    assert not (root / "reports").exists()

    # Warm hit matches identically.
    s2, a2, e2 = nba_tracking._load_day_settlements(root, DAY, day_cache=day_cache, code_version=code_ver)
    assert (s2, a2, e2) == (s1, a1, e1)

    # Same-size + same-mtime settlement change invalidates cache.
    st = path.stat()
    modified = path.read_text(encoding="utf-8").replace('"actual": 25', '"actual": 29')
    assert len(modified.encode("utf-8")) == st.st_size
    path.write_text(modified, encoding="utf-8")
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
    s3, _, _ = nba_tracking._load_day_settlements(root, DAY, day_cache=day_cache, code_version=code_ver)
    assert next(iter(s3.values()))["actual"] == 29

    # Corrupt file raises ValueError and is never cached.
    bad_day = "2026-12-17"
    (root / "ledger" / f"{bad_day}.jsonl").write_text("corrupt\n", encoding="utf-8")
    with pytest.raises(ValueError):
        nba_tracking._load_day_settlements(root, bad_day, day_cache=day_cache, code_version=code_ver)
    assert not (root / "cache" / "tracking_settlements_v1" / f"{bad_day}.json").exists()


# ── Forward evaluator cache parity & invalidation tests ─────────────────────

def test_market_residual_observes_result_correction(tmp_path):
    ev = _load_script("docs/experiments/patches/nba_market_residual/evaluate.py")
    root = tmp_path / "market"
    lpath = root / "ledger" / f"{DAY}.jsonl"
    rows = [
        {
            "row_type": "ou_model_obs", "target_date": DAY, "game_tag": "BOS_LAL",
            "player": "Jayson Tatum", "market": "ast", "line": 4.5, "side": "over",
            "snapshot_id": "s1", "snapshot_role": "production",
            "snapshot_created_at": f"{DAY}T01:00:00+00:00",
            "post_tip": False, "late_write": False, "tip_unknown": False,
            "p_final": 0.55,
        },
        {
            "row_type": "settlement", "target_date": DAY, "game_tag": "BOS_LAL",
            "player": "Jayson Tatum", "market": "ast", "line": 4.5, "side": "over",
            "outcome": "hit", "y": 1, "actual": 6, "results_sha256": SHA,
            "settled_at": f"{DAY}T06:00:00+00:00",
        },
    ]
    _write_jsonl(lpath, rows)

    cold = ev.legs(root / "ledger")
    warm = ev.legs(root / "ledger")
    assert cold == warm and len(cold) == 1
    # The frozen evaluator must see a result correction.
    rows[1]["y"] = 0
    rows[1]["outcome"] = "miss"
    _write_jsonl(lpath, rows)
    updated = ev.legs(root / "ledger")
    assert updated[0]["y"] == 0


def test_frozen_evaluators_observe_result_correction(tmp_path):
    root = tmp_path / "market"
    lpath = root / "ledger" / f"{DAY}.jsonl"
    rows = _sample_day_rows(DAY, y=1, settled_at=f"{DAY}T06:00:00+00:00", model_id="nba_engine:ms2m2:abc")
    rows.append({
        "row_type": "model_obs", "target_date": DAY, "game_tag": "BOS_LAL",
        "player": "Jayson Tatum", "team": "BOS", "market": "fg3m", "line": 3.0, "side": "over",
        "snapshot_id": "s1", "snapshot_role": "production",
        "recorded_at": f"{DAY}T01:06:00+00:00", "post_tip": False, "late_write": False,
        "tip_unknown": False, "p_final": 0.52, "p_3pm_bb": 0.56,
    })
    rows.append({
        "row_type": "settlement", "target_date": DAY, "game_tag": "BOS_LAL",
        "player": "Jayson Tatum", "market": "fg3m", "line": 3.0, "side": "over",
        "outcome": "hit", "y": 1, "actual": 4, "results_sha256": SHA,
        "settled_at": f"{DAY}T06:00:00+00:00",
    })
    _write_jsonl(lpath, rows)

    ev_3pm = _load_script("docs/experiments/patches/nba_3pm_bb/evaluate.py")
    ev_m2 = _load_script("docs/experiments/patches/nba_minutes_m2_forward/evaluate.py")
    ev_m3 = _load_script("docs/experiments/patches/nba_minutes_m3_forward/evaluate.py")
    ev_dis = _load_script("docs/experiments/patches/nba_featured_disagree/evaluate.py")
    ev_ms2 = _load_script("docs/experiments/patches/nba_ms2_profit/evaluate.py")

    # Cold vs warm parity across all five evaluators.
    assert ev_3pm.load(root / "ledger") == ev_3pm.load(root / "ledger")
    m2_cold = ev_m2.rows(root / "ledger")
    assert m2_cold == ev_m2.rows(root / "ledger") and m2_cold[0]["d"] < 0
    assert ev_m3.rows(root / "ledger", version="nba_engine:ms2m2:abc") == \
        ev_m3.rows(root / "ledger", version="nba_engine:ms2m2:abc")
    dis_cold = ev_dis.load_ledger(root / "ledger")
    dis_warm = ev_dis.load_ledger(root / "ledger")
    assert dis_cold["obs"] == dis_warm["obs"]
    assert dict(dis_cold["minutes"]) == dict(dis_warm["minutes"])
    assert ev_ms2.settlements(root / "ledger", DAY) == ev_ms2.settlements(root / "ledger", DAY)

    # Result corrections remain visible to the frozen evaluators.
    rows[3]["outcome"] = "miss"
    rows[3]["y"] = 0
    rows[3]["actual"] = 12
    rows[5]["outcome"] = "miss"
    rows[5]["y"] = 0
    _write_jsonl(lpath, rows)

    assert ev_3pm.load(root / "ledger")[0]["y"] == 0
    assert ev_m2.rows(root / "ledger")[0]["d"] > 0
    assert ev_ms2.settlements(root / "ledger", DAY)[("BOS_LAL", "Jayson Tatum", "pts", 20.0)]["y"] == 0

