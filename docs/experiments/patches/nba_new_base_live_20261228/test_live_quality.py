import importlib.util
import json
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("nba_live_quality", Path(__file__).with_name("live_quality.py"))
quality = importlib.util.module_from_spec(spec)
spec.loader.exec_module(quality)


def test_fixed_decision_requires_pooled_margin_and_half_days():
    daily = [-.001] * 9 + [0.] * 9
    assert quality.eligible(-.0003, daily)
    assert not quality.eligible(-.0002999, daily)
    assert not quality.eligible(-.004, [0.] + daily[1:])


def test_snapshot_uses_exact_production_time_and_rejects_conflicting_evidence(tmp_path):
    d, at = "2026-11-11", "2026-11-10T21:01:00.020000+11:00"
    directory = quality.prediction_snapshot_dir(tmp_path / f"{d} NBA Analysis")
    def put(name, stamp, role):
        p = directory / name
        p.mkdir(parents=True)
        (p / "manifest.json").write_text(json.dumps({"created_at": stamp, "snapshot_role": role, "target_date": d}))
        return p
    put("20261110-210000-000000", at, "warmup")
    correct = put("20261110-210059-990000", at, "production")
    late = put("20261111-210000-000000", at, "production")
    (late / "manifest.json").write_text("must never read later file")
    assert all(quality.snapshot(tmp_path, d, at)[0] == correct for _ in range(2))
    put("20261110-210100-010000", at, "production")
    with pytest.raises(ValueError, match="found 2"):
        quality.snapshot(tmp_path, d, at)
    with pytest.raises(ValueError, match="found 0"):
        quality.snapshot(tmp_path, d, "2026-11-10T20:59:00+11:00")


def test_archived_leg_uses_checked_dev_m3_and_game_fallback():
    from types import SimpleNamespace
    leg = SimpleNamespace(stat="PTS", price=1.9, p_new_base=.4, p_official=.8,
                          official_source="legacy", official_reason="not_m3:m2")
    verified_legacy = .55
    assert quality.dev_probability(leg, verified_legacy) == (
        quality.model.ms2_prob("PTS", 1.9, .4), "new_base", None)
    leg.p_new_base = None
    leg.official_reason = "game_missing_features"
    assert quality.dev_probability(leg, verified_legacy) == (
        verified_legacy, "legacy", "game_missing_features")
