"""Unit tests for AU TabICL replay_features.py (no external volume needed)."""
from __future__ import annotations

import csv
import gzip
import importlib.util
import json
from pathlib import Path

import pytest

PATCH_DIR = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("au_replay_features", PATCH_DIR / "replay_features.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


def test_forbidden_feature_column_check():
    mod.check_forbidden_feature_columns([
        "race_id", "date", "horse_no", "horse", "ability",
        "m_pace_perf", "f_trial_speed_score", "barrier", "weight_kg", "distance_m", "field_size",
    ])
    for bad in ("sp", "win_odds", "place_odds", "current_market_low", "finish_pos", "result", "margin", "sp_rank"):
        with pytest.raises(ValueError):
            mod.check_forbidden_feature_columns(["ability", bad])


def test_strip_current_market_and_results_preserves_prior_form():
    raw = {
        "python_auto_verdict": {"ranking": []},
        "market_reference": {"priced": 8},
        "race_analysis": {
            "distance": "1200m",
            "odds_history": [{"a": 1}],
            "win_odds": 3.5,
            "result": "1-2-3",
        },
        "horses": {
            "1": {
                "horse_name": "Alpha",
                "barrier": 4,
                "weight": 57.5,
                "win_odds": 3.5,
                "place_odds": 1.6,
                "sp": 3.8,
                "finish_pos": 1,
                "python_auto": {"ability_score": 71.2, "matrix_scores": {"stability": 65.0}},
                "_data": {
                    "current_market_line": "3.5 -> 3.8",
                    "current_market_low": 3.5,
                    "win_odds": 3.5,
                    "place_odds": 1.6,
                    "flucs": "3.50/3.80",
                    "form_entries": [{"date": "2026-07-01", "finish_pos": 2, "margin": 0.5}],
                    "facts_section": "WinOdds: 3.50\nFlucs: 3.50 -> 3.80\n| 2026-07-01 | 2nd | 1200m |\n",
                },
            }
        },
    }
    cleaned, stored_matrix = mod.strip_current_market_and_results(raw)
    assert "python_auto_verdict" not in cleaned
    assert "market_reference" not in cleaned
    assert "odds_history" not in cleaned["race_analysis"]
    assert "result" not in cleaned["race_analysis"]
    h = cleaned["horses"]["1"]
    assert "python_auto" not in h
    assert "win_odds" not in h and "sp" not in h and "finish_pos" not in h
    assert "current_market_line" not in h["_data"]
    assert "flucs" not in h["_data"]
    assert "WinOdds:" not in h["_data"]["facts_section"]
    assert "Flucs:" not in h["_data"]["facts_section"]
    assert "| 2026-07-01 | 2nd | 1200m |" in h["_data"]["facts_section"]
    # Prior-run history untouched
    assert h["_data"]["form_entries"][0]["finish_pos"] == 2
    assert stored_matrix == {"1": {"stability": 65.0}}
    # Source dict untouched
    assert "win_odds" in raw["horses"]["1"]


def test_load_dev_dates_and_holdout_guard(tmp_path):
    (tmp_path / "dev_dates.json").write_text(json.dumps(["2026-08-05", "2026-11-23"]), encoding="utf-8")
    assert mod.load_dev_dates(tmp_path) == {"2026-08-05", "2026-11-23"}

    (tmp_path / "dev_dates.json").write_text(json.dumps(["2026-08-05", "2026-11-24"]), encoding="utf-8")
    with pytest.raises(RuntimeError):
        mod.load_dev_dates(tmp_path)


def test_discover_meeting_dirs_guards_holdout_and_nondev(tmp_path):
    au_root = tmp_path / "au_dev_racing"
    (au_root / "2026-08-05 Flemington Race 1-8").mkdir(parents=True)
    (au_root / "Archive" / "2026-08-06 Randwick Race 1-8").mkdir(parents=True)
    dev_dates = {"2026-08-05", "2026-08-06"}
    found = mod.discover_meeting_dirs(au_root, dev_dates)
    assert [p.name for p in found] == [
        "2026-08-05 Flemington Race 1-8",
        "2026-08-06 Randwick Race 1-8",
    ]

    (au_root / "2026-08-07 Caulfield Race 1-8").mkdir(parents=True)
    with pytest.raises(ValueError):
        mod.discover_meeting_dirs(au_root, dev_dates)

    (au_root / "2026-08-07 Caulfield Race 1-8").rmdir()
    (au_root / "2026-11-24 Rosehill Race 1-8").mkdir(parents=True)
    with pytest.raises(RuntimeError):
        mod.discover_meeting_dirs(au_root, dev_dates)


def test_check_results_csv_no_holdout(tmp_path):
    ok = tmp_path / "ok.csv"
    ok.write_text("Date,Track,Race,Horse,Pos,SP\n2026-11-23,Flemington,1,Alpha,1,3.5\n", encoding="utf-8")
    assert mod.check_results_csv_no_holdout(ok) == 1

    bad = tmp_path / "bad.csv"
    bad.write_text("Date,Track,Race,Horse,Pos,SP\n2026-11-24,Flemington,1,Alpha,1,3.5\n", encoding="utf-8")
    with pytest.raises(RuntimeError):
        mod.check_results_csv_no_holdout(bad)


def test_replay_meeting_and_merge_with_fake_engine(tmp_path):
    meeting = tmp_path / "2026-08-05 Flemington Race 1-8"
    meeting.mkdir()
    horses = {
        str(i): {
            "horse_name": f"Horse{i}",
            "barrier": i,
            "weight": 55.0 + i,
            "win_odds": 2.0 + i,
            "python_auto": {"ability_score": 70 - i, "matrix_scores": {"stability": 60.0 + i}},
            "_data": {"facts_section": "WinOdds: 2.5\n"},
        }
        for i in range(1, 6)
    }
    logic = {
        "race_analysis": {"race_number": 1, "distance": "1200m", "venue": "Flemington", "date": "2026-08-05"},
        "horses": horses,
    }
    (meeting / "Race_1_Logic.json").write_text(json.dumps(logic), encoding="utf-8")

    class FakeEngine:
        def __init__(self, hd, ctx, facts_section="", facts_path=""):
            self.hd = hd
            # Assert current market keys were stripped before reaching the engine.
            assert "win_odds" not in hd
            assert "WinOdds:" not in facts_section

        def analyze_horse(self):
            n = int(self.hd["horse_number"])
            return {
                "ability_score": 70.0 - n,
                "matrix_scores": {"stability": 60.0 + n},
                # Ensure 0.0 is preserved (never turned into blank/60).
                "feature_scores": {"form_score": 0.0 if n == 1 else 60.0 + n, "trial_score": None},
                "pace_perf_detail": {"pace": {"state": "ok"}},
            }

    deps = {
        "parse_int": lambda v, d=None: int(v) if str(v).isdigit() else d,
        "parse_float": lambda v, d=None: float(v) if v not in (None, "") else d,
        "detect_meeting_date": lambda p: p.name[:10],
        "detect_meeting_track": lambda p, s: "Flemington",
        "choose_track_rows": lambda rows, track: rows,
        "get_true_horse_name": lambda h: h["horse_name"],
        "normalize_horse_name": lambda n: n.lower(),
        "canonicalize_matrix_scores": lambda m: dict(m),
        "build_field_summary": lambda h: {},
        "RacingEngine": FakeEngine,
        "backfill_pf_metrics": None,
        "refresh_pf_own_l600": None,
        "backfill_prize_column": lambda *a: 0,
        "refresh_career_starts": lambda *a: 0,
        "refresh_form_quality": lambda *a: 0,
        "refresh_trial_runs": lambda *a: 0,
        "fts_prepare_field": lambda *a: None,
        "wts_prepare_field": lambda *a: None,
        "s2_prepare_field": lambda *a: None,
    }
    results = {
        ("2026-08-05", 1): [
            {"horse_slug": f"horse{i}", "pos": i, "sp": 2.0 + i} for i in range(1, 6)
        ]
    }
    matrix_keys = ("stability",)
    feature_keys = ("form_score", "trial_score")
    feat_cols = mod.feature_columns(matrix_keys, feature_keys)

    frows, lrows, stats = mod.replay_meeting(
        meeting,
        dev_dates={"2026-08-05"},
        exclusions={},
        results=results,
        feat_cols=feat_cols,
        matrix_keys=matrix_keys,
        feature_keys=feature_keys,
        deps=deps,
    )
    assert stats["races_kept"] == 1
    assert stats["runners_kept"] == 5
    assert frows[0]["f_form_score"] == 0.0
    assert frows[0]["f_trial_score"] == ""
    assert frows[0]["race_id"] == "2026-08-05|2026-08-05 Flemington Race 1-8|1"
    assert lrows[0] == {
        "race_id": "2026-08-05|2026-08-05 Flemington Race 1-8|1",
        "horse_no": 1,
        "finish_pos": 1,
        "sp": 3.0,
    }

    # Test shard merge & missing_rate reporting
    out_dir = tmp_path / "out"
    shard_dir = out_dir / "_shards"
    shard_dir.mkdir(parents=True)
    mod._atomic_write_gzip_csv(shard_dir / f"{meeting.name}.features.csv.gz", feat_cols, frows)
    mod._atomic_write_gzip_csv(shard_dir / f"{meeting.name}.labels.csv.gz", mod.LABEL_COLUMNS, lrows)
    mod._atomic_write_text(shard_dir / f"{meeting.name}.done.json", json.dumps(stats))

    summary = mod._merge_shards(
        [meeting], shard_dir, out_dir, feat_cols, matrix_keys,
        dev_dates={"2026-08-05"}, meetings_total=1, limit_meetings=None,
        results_csv_name="AU_Historical_Raw_Race_Results.csv", resumed_count=0,
    )
    assert summary["forbidden_check_passed"] is True
    assert summary["missing_rate"]["f_form_score"] == 0.0
    assert summary["missing_rate"]["f_trial_score"] == 1.0
    assert summary["matrix_replay_consistency"]["stability"]["exact_001_rate"] == 1.0
    with gzip.open(out_dir / "features.csv.gz", "rt", encoding="utf-8") as fh:
        header = next(csv.reader(fh))
    assert header == feat_cols
