"""Colab gate tests for AU TabICL pre-race category (`au_tabicl_prerace`)."""
from __future__ import annotations

import csv
import gzip
import hashlib
import json
import sys
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills/au_racing/au_daily_auto"))

import au_tabicl_features as feat  # noqa: E402
import au_tabicl_paper as au_paper  # noqa: E402
import colab_job as job  # noqa: E402
import colab_queue as queue  # noqa: E402
from au_racing_engine.matrix_mapper import MATRIX_KEYS  # noqa: E402
from au_racing_engine.scoring import FEATURE_KEYS  # noqa: E402

SYD = ZoneInfo("Australia/Sydney")
NOW = datetime(2026, 12, 22, 22, 45, tzinfo=SYD)
START = datetime(2026, 12, 23, 13, 0, tzinfo=SYD).astimezone(ZoneInfo("UTC")).isoformat()
START_EPOCH = int(datetime(2026, 12, 23, 13, 0, tzinfo=SYD).timestamp())


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_au_meeting(root: Path, day: str = "2026-12-23", start_epoch: int = START_EPOCH) -> Path:
    meeting = root / f"{day} Randwick Race 1-1"
    meeting.mkdir(parents=True, exist_ok=True)
    (meeting / "Race_Start_Times.json").write_text(
        json.dumps({"source": "sportsbet-allracing", "venue": "Randwick", "races": {"1": start_epoch}, "abandoned": []}),
        encoding="utf-8",
    )
    horses = {
        str(i): {
            "horse_name": f"Horse {i}",
            "barrier": str(i),
            "weight": "56.0",
            "python_auto": {
                "ability_score": 70.0 - i,
                "matrix_scores": {k: 60.0 for k in MATRIX_KEYS},
                "feature_scores": {"form_score": 60.0 + i},
            },
        }
        for i in range(1, 5)
    }
    (meeting / "Race_1_Logic.json").write_text(
        json.dumps({"race_analysis": {"race_number": 1, "date": day, "distance": "1200m"}, "horses": horses}),
        encoding="utf-8",
    )
    return meeting


@pytest.fixture
def au_data(tmp_path: Path, monkeypatch):
    script = tmp_path / "au_tabicl_cloud.py"
    script.write_text("print('au')\n", encoding="utf-8")
    cols = feat.feature_columns(MATRIX_KEYS, FEATURE_KEYS)
    feat_gz = tmp_path / "features_part_001.csv.gz"
    with gzip.open(feat_gz, "wt", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        row = {c: 60.0 for c in cols}
        row.update({"race_id": "2026-08-10|Dev|1", "date": "2026-08-10", "horse_no": 1, "horse": "D1",
                    "ability": 70.0, "barrier": 1, "weight_kg": 56.0, "distance_m": 1200, "field_size": 4})
        w.writerow(row)
    lbl_gz = tmp_path / "train_labels.csv.gz"
    with gzip.open(lbl_gz, "wt", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["race_id", "horse_no", "finish_pos"])
        w.writeheader()
        w.writerow({"race_id": "2026-08-10|Dev|1", "horse_no": 1, "finish_pos": 1})

    au_root = tmp_path / "au_root"
    meeting = _write_au_meeting(au_root)
    monkeypatch.setattr(job.wongchoi_paths, "AU_RACING", au_root)

    frozen = {
        "experiment": "EXP-20261222-43",
        "version": 1,
        "frozen": True,
        "engine_weight": 1.0,
        "blend_weights": [0.5, 0.5],
        "input_columns": cols,
        "training_columns": ["race_id", "horse_no", "finish_pos"],
        "model": {"name": "TabICLv2", "random_state": 20261222, "n_estimators": 2},
        "training_sha256": {"features_part_001.csv.gz": digest(feat_gz), "train_labels.csv.gz": digest(lbl_gz)},
        "cloud_sha256": digest(script),
    }
    resource = tmp_path / "au_frozen.json"
    resource.write_text(json.dumps(frozen, sort_keys=True), encoding="utf-8")
    monkeypatch.setattr(au_paper, "FROZEN", resource)
    monkeypatch.setattr(job, "AU_TABICL_RESOURCE", resource)
    monkeypatch.setattr(job, "AU_TABICL_RESOURCE_SHA256", digest(resource))

    out = tmp_path / "prepared"
    au_paper.prepare([meeting], out, clock=lambda: NOW)
    current = out / "prerace.csv"
    return script, feat_gz, lbl_gz, current, resource, meeting


def _args(au_data, start=START):
    script, feat_gz, lbl_gz, current, _res, _m = au_data
    return {
        "script": str(script),
        "input": [str(feat_gz), str(lbl_gz), str(current)],
        "job_category": job.AU_TABICL_CATEGORY,
        "first_race_start": start,
        "prepare_manifest": str(current.parent / "manifest.json"),
    }


def test_au_valid_queue_and_dry_run(au_data, tmp_path):
    q = queue.Queue(tmp_path / "queue", clock=lambda: NOW)
    ident = q.add(_args(au_data), "au test", 0, 1, 1)
    item = q.items("pending")[0][1]
    assert item["id"] == ident
    options = SimpleNamespace(**{**item["args"], "dry_run": True, "output": [], "clock": lambda: NOW,
                                 "expected_hashes": item["hashes"]})
    assert job.run_job(options) == 0


def test_au_rejects_sp_in_train_labels(au_data, monkeypatch):
    script, feat_gz, lbl_gz, current, res, _m = au_data
    with gzip.open(lbl_gz, "wt", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["race_id", "horse_no", "finish_pos", "sp"])
        w.writeheader()
        w.writerow({"race_id": "2026-08-10|Dev|1", "horse_no": 1, "finish_pos": 1, "sp": 3.5})
    frozen = json.loads(res.read_text(encoding="utf-8"))
    frozen["training_sha256"]["train_labels.csv.gz"] = digest(lbl_gz)
    res.write_text(json.dumps(frozen, sort_keys=True), encoding="utf-8")
    monkeypatch.setattr(job, "AU_TABICL_RESOURCE_SHA256", digest(res))
    with pytest.raises(ValueError, match="train_labels"):
        job.validate_au_tabicl(script, [feat_gz, lbl_gz, current], START,
                               manifest_path=current.parent / "manifest.json", clock=lambda: NOW)


def test_au_rejects_odds_column_and_tampered_csv(au_data):
    script, feat_gz, lbl_gz, current, _res, _m = au_data
    current.write_text(current.read_text() + "", encoding="utf-8")
    # Extra odds column
    lines = current.read_text(encoding="utf-8").splitlines()
    lines[0] += ",odds"
    lines[1:] = [line + ",5.0" for line in lines[1:]]
    current.write_text("\n".join(lines) + "\n", encoding="utf-8")
    manifest_p = current.parent / "manifest.json"
    manifest = json.loads(manifest_p.read_text(encoding="utf-8"))
    manifest["prerace_sha256"] = digest(current)
    manifest_p.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="manifest"):
        job.validate_au_tabicl(script, [feat_gz, lbl_gz, current], START, manifest_path=manifest_p, clock=lambda: NOW)


def test_au_rejects_started_and_out_of_window_and_untrusted_root(au_data, monkeypatch, tmp_path):
    script, feat_gz, lbl_gz, current, _res, _m = au_data
    mp = current.parent / "manifest.json"
    late = datetime(2026, 12, 23, 14, 0, tzinfo=SYD)
    with pytest.raises(ValueError, match="already started"):
        job.validate_au_tabicl(script, [feat_gz, lbl_gz, current], START, manifest_path=mp, clock=lambda: late)

    too_early = datetime(2026, 12, 18, 12, 0, tzinfo=SYD)
    with pytest.raises(ValueError, match="Sydney meeting window"):
        job.validate_au_tabicl(script, [feat_gz, lbl_gz, current], START, manifest_path=mp, clock=lambda: too_early)

    monkeypatch.setattr(job.wongchoi_paths, "AU_RACING", tmp_path / "other_root")
    with pytest.raises(ValueError, match="trusted AU"):
        job.validate_au_tabicl(script, [feat_gz, lbl_gz, current], START, manifest_path=mp, clock=lambda: NOW)


def test_au_rejects_unfrozen_and_bad_resource_sha(au_data, monkeypatch):
    script, feat_gz, lbl_gz, current, res, _m = au_data
    mp = current.parent / "manifest.json"
    monkeypatch.setattr(job, "AU_TABICL_RESOURCE_SHA256", "0" * 64)
    with pytest.raises(ValueError, match="resource hash"):
        job.validate_au_tabicl(script, [feat_gz, lbl_gz, current], START, manifest_path=mp, clock=lambda: NOW)

    frozen = json.loads(res.read_text(encoding="utf-8"))
    frozen["frozen"] = False
    res.write_text(json.dumps(frozen, sort_keys=True), encoding="utf-8")
    monkeypatch.setattr(job, "AU_TABICL_RESOURCE_SHA256", digest(res))
    with pytest.raises(ValueError, match="not frozen"):
        job.validate_au_tabicl(script, [feat_gz, lbl_gz, current], START, manifest_path=mp, clock=lambda: NOW)


def test_hkjc_gate_unchanged(au_data):
    base = dict(input_dir=[], repo_bundle=[], split_input_dirs=False, allow_dirty=False,
                allow_unscanned=False, allow_post_holdout=False, first_race_start="")
    assert job.tabicl_options(SimpleNamespace(**base, job_category=job.TABICL_CATEGORY)) is True
    assert job.tabicl_options(SimpleNamespace(**base, job_category=job.AU_TABICL_CATEGORY)) is False
    assert job.prerace_category(SimpleNamespace(**base, job_category=job.TABICL_CATEGORY)) == job.TABICL_CATEGORY
    assert job.prerace_category(SimpleNamespace(**base, job_category=job.AU_TABICL_CATEGORY)) == job.AU_TABICL_CATEGORY
    with pytest.raises(ValueError, match="unknown job category"):
        job.tabicl_options(SimpleNamespace(**base, job_category="something_else"))
    with pytest.raises(ValueError, match="disallows"):
        job.tabicl_options(SimpleNamespace(**{**base, "allow_post_holdout": True}, job_category=job.AU_TABICL_CATEGORY))
