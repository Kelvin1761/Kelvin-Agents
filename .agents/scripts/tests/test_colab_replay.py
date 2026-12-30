from __future__ import annotations

import csv
import datetime as dt
import gzip
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import colab_job  # noqa: E402
import colab_replay  # noqa: E402


def test_au_replay_bundle_reads_race_l600_for_pf_and_s2(tmp_path):
    bundle = tmp_path / "repo.tar.gz"
    colab_job.build_bundle(colab_replay.REPO_ROOT, colab_replay.AU_REPO_BUNDLE, bundle, allow_dirty=True)
    shutil.unpack_archive(bundle, tmp_path)
    scripts = tmp_path / colab_replay.AU_AUTO_SCRIPTS.relative_to(colab_replay.REPO_ROOT)
    meeting = tmp_path / "2026-08-07 Moe Race 1-1"
    meeting.mkdir()
    line = ("Moe R2 2026-08-06 1200m cond:Good margin:1L WinningTime:1:12.00 "
            "RaceL600:35.50 PF[Source: sportsbet_race_context L600 Delta: 0.4]")
    (meeting / "Race 1 Formguide.md").write_text("[1] Alpha (1)\n" + line)
    code = """
from pathlib import Path
from au_racing_engine.data_prep import refresh_pf_own_l600
from au_racing_engine.sb_full_time import block_runs

logic = {"horses": {"1": {}}}
assert refresh_pf_own_l600(logic, Path.cwd() / "Race 1 Facts.md") == 1
run, = logic["horses"]["1"]["_data"]["pf_metrics"]["pf_runs"]
assert (run["race_l600"], run["own_l600_delta"]) == (35.5, 0.57)
assert refresh_pf_own_l600(logic, Path.cwd() / "Race 1 Facts.md") == 0
guide = Path("Race 1 Formguide.md").read_text()
assert block_runs(guide, "2026-08-06") == []
assert block_runs(guide, "2026-08-07") == [("moe", "2026-08-06", 2, 1200)]
"""
    subprocess.run([sys.executable, "-B", "-c", code], cwd=meeting, check=True,
                   env=dict(os.environ, PYTHONPATH=str(scripts)))


def _dump(path: Path, races: list[dict]) -> Path:
    path.write_text(json.dumps({"races": races}), encoding="utf-8")
    return path


def _write_au_meeting(root: Path, day: str, venue: str = "Flemington", *, with_snapshot: bool = False) -> Path:
    mdir = root / f"{day} {venue} Race 1-1"
    mdir.mkdir(parents=True, exist_ok=True)
    horses = {
        str(i): {"horse_name": f"Runner {i}", "barrier": i}
        for i in range(1, 5)
    }
    logic = {
        "race_analysis": {
            "date": day,
            "race_number": 1,
            "venue": venue,
            "meeting_intelligence": {"venue": venue, "date": day},
            "full_time_speed": {
                "target_date": day,
                "bundle_file": "20260806T000000000000Z-snap.json",
            },
        },
        "horses": horses,
    }
    (mdir / "Race_1_Logic.json").write_text(json.dumps(logic), encoding="utf-8")
    (mdir / f"{day[5:]} Race 1 Formguide.md").write_text("# Formguide\n", encoding="utf-8")
    (mdir / f"{day[5:]} Race 1 Racecard.md").write_text("# Racecard\n", encoding="utf-8")
    (mdir / f"{day[5:]} Race 1 Facts.md").write_text("# Facts\n", encoding="utf-8")
    if with_snapshot:
        snap = mdir / "_prediction_snapshots"
        snap.mkdir()
        (snap / "snap.json").write_text('{"date": "' + day + '"}', encoding="utf-8")
        (mdir / "_prediction_snapshots.offloaded.json").write_text("{}", encoding="utf-8")
    return mdir


def _build_au_fixture(tmp_path: Path):
    au_root = tmp_path / "au_src"
    au_root.mkdir()
    te_dir = tmp_path / "AU_Racing_Time_Evidence"
    te_dir.mkdir()

    # 1 pre-clean date + 10 clean dates (2026-08-05..2026-08-14)
    # date_partitions(holdout=0.15): ceil(10 * 0.15) = 2 holdout dates -> 2026-08-13, 2026-08-14
    all_days = ["2026-07-20"] + [f"2026-08-{d:02d}" for d in range(5, 15)]
    for day in all_days:
        _write_au_meeting(au_root, day, with_snapshot=(day == "2026-08-05"))

    # 1. Historical results CSV (pre-dev + dev + holdout)
    csv_path = au_root / "AU_Historical_Raw_Race_Results.csv"
    with csv_path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["Date", "Track", "Race", "Horse", "Pos", "SP", "Barrier", "Condition"])
        w.writeheader()
        for day in all_days:
            for i in range(1, 5):
                w.writerow({
                    "Date": day,
                    "Track": "Flemington",
                    "Race": "1",
                    "Horse": f"Runner {i}",
                    "Pos": str(i),
                    "SP": str(2.0 + i),
                    "Barrier": str(i),
                    "Condition": "Good 4",
                })

    # 2. AU_Trainer_Residual with active version pointer
    versions = au_root / "AU_Trainer_Residual.versions"
    versions.mkdir()
    ver_file = versions / "AU_Trainer_Residual.v1.json"
    ver_payload = {
        "as_of": "2026-08-14",
        "built_at": "2026-08-14T10:00:00+00:00",
        "trainers": {
            "waller": [
                ["2026-08-06", 0.5, 4],
                ["2026-08-13", 1.2, 8],
            ],
            "holdoutonly": [["2026-08-14", 0.1, 1]],
        },
    }
    ver_bytes = json.dumps(ver_payload).encode("utf-8")
    ver_file.write_bytes(ver_bytes)
    (au_root / "AU_Trainer_Residual.active.json").write_text(
        json.dumps({
            "file": "AU_Trainer_Residual.versions/AU_Trainer_Residual.v1.json",
            "sha256": hashlib.sha256(ver_bytes).hexdigest(),
        }),
        encoding="utf-8",
    )
    (au_root / "AU_Trainer_Residual.json").write_text(json.dumps({"trainers": {}}), encoding="utf-8")

    # 3. AU_People_Prize.json
    (au_root / "AU_People_Prize.json").write_text(
        json.dumps({
            "built_at": "2026-08-14T10:00:00+00:00",
            "people": {
                "jockey|mcdonald": [
                    ["2026-07-15", 6.5],
                    ["2026-08-10", 6.6],
                    ["2026-08-13", 6.7],
                ]
            },
        }),
        encoding="utf-8",
    )

    # 4. AU_Speed_Reference.json
    (au_root / "AU_Speed_Reference.json").write_text(
        json.dumps({
            "generated_at": "2026-08-14T10:00:00+00:00",
            "rows": [
                {"date": "2026-07-01", "track": "Flemington", "distance": 1200, "time": 70.0},
                {"date": "2026-08-08", "track": "Flemington", "distance": 1200, "time": 70.2},
                {"date": "2026-08-13", "track": "Flemington", "distance": 1200, "time": 69.8},
            ],
        }),
        encoding="utf-8",
    )

    # 5. AU_SB_FullTime_Events.json.gz
    sb_payload = {
        "generated_at": "2026-08-14T10:00:00+00:00",
        "events": [
            {"key": ["flemington", "2026-07-10", 1, 1200], "date": "2026-07-10", "first_seen": "2026-08-14", "rows": []},
            {"key": ["flemington", "2026-08-09", 1, 1200], "date": "2026-08-09", "first_seen": "2026-08-10", "rows": []},
            {"key": ["flemington", "2026-08-14", 1, 1200], "date": "2026-08-14", "first_seen": "2026-08-14", "rows": []},
        ],
    }
    (au_root / "AU_SB_FullTime_Events.json.gz").write_bytes(
        gzip.compress(json.dumps(sb_payload).encode("utf-8"))
    )

    # 6. AU_Racing_Time_Evidence (latest.json captured on holdout + dev snapshot)
    for fname, cap, evs in (
        (
            "latest.json",
            "2026-08-14T02:00:00+00:00",
            [{"key": ["flem", "2026-08-08", 1, 1200], "date": "2026-08-08", "rows": []},
             {"key": ["flem", "2026-08-13", 1, 1200], "date": "2026-08-13", "rows": []}],
        ),
        (
            "20260806T000000000000Z-snap.json",
            "2026-08-06T00:00:00+00:00",
            [{"key": ["flem", "2026-08-05", 1, 1200], "date": "2026-08-05", "rows": []}],
        ),
    ):
        sha = hashlib.sha256(json.dumps(evs, separators=(",", ":"), sort_keys=True).encode()).hexdigest()
        (te_dir / fname).write_text(
            json.dumps({
                "model_version": "au-full-time/v1",
                "valid_from": "2026-08-05",
                "captured_at": cap,
                "events_sha256": sha,
                "events": evs,
            }),
            encoding="utf-8",
        )

    # 7. PF Historical Backfill cache
    (au_root / "AU_PF_Historical_Backfill_Cache_2026-07-13.json").write_text(
        json.dumps({
            "meetings": {
                "2026-07-01 Flemington": {
                    "target_date": "2026-07-01",
                    "races": {"1": {"1": {"runs": [{"run_date": "2026-06-15"}]}}},
                },
                "2026-08-14 Holdout": {
                    "target_date": "2026-08-14",
                    "races": {"1": {"1": {"runs": [{"run_date": "2026-08-13"}]}}},
                },
            }
        }),
        encoding="utf-8",
    )
    return au_root, te_dir


def test_compare_dev_only_and_tolerance(tmp_path):
    race = {"date": "2026-08-05", "rows": [{"n": 1, "score": 1.0}]}
    local = _dump(tmp_path / "local.json", [race, {"date": "2026-12-01"}])
    remote = _dump(
        tmp_path / "remote.json",
        [{"date": "2026-08-05", "rows": [{"n": 1, "score": 1.0 + 1e-10}]}],
    )
    res = colab_replay.compare(local, remote, {"2026-08-05"})
    assert res["races"] == 1
    assert res["max_abs_diff"] <= 1e-9
    _dump(remote, [{"date": "2026-08-05", "rows": [{"n": 1, "score": 1.0 + 1e-8}]}])
    with pytest.raises(ValueError, match="mismatch"):
        colab_replay.compare(local, remote, {"2026-08-05"})


def test_compare_rejects_non_dev_and_missing_rows(tmp_path):
    local = _dump(tmp_path / "local.json", [{"date": "2026-08-05", "rows": [1, 2]}])
    remote = _dump(tmp_path / "remote.json", [{"date": "2026-12-01"}])
    with pytest.raises(ValueError, match="non-dev"):
        colab_replay.compare(local, remote, {"2026-08-05"})
    _dump(remote, [{"date": "2026-08-05", "rows": [1]}])
    with pytest.raises(ValueError, match="mismatch"):
        colab_replay.compare(local, remote, {"2026-08-05"})


def test_au_dev_partition_uses_au_eval_date_partitions(tmp_path, monkeypatch):
    au_eval = colab_replay._import_au_eval()
    called = []
    real_dp = au_eval.date_partitions

    def spy_dp(races, *args, **kwargs):
        called.append(len(races))
        return real_dp(races, *args, **kwargs)

    monkeypatch.setattr(au_eval, "date_partitions", spy_dp)

    # 20 clean dates -> ceil(20 * 0.15) = 3 holdout dates, 17 dev dates
    races = [{"date": "2026-07-01", "meeting": "old", "race": 1}]
    for i in range(20):
        day = (dt.date(2026, 8, 5) + dt.timedelta(days=i)).isoformat()
        races.append({"date": day, "meeting": f"{day} M", "race": 1})
    dump_path = _dump(tmp_path / "dump.json", races)

    part = colab_replay.au_dev_partition(from_dump=dump_path)
    assert called == [20]
    assert len(part["dev_dates"]) == 17
    assert len(part["holdout_dates"]) == 3
    assert part["dev_start"] == "2026-08-05"
    assert part["dev_end"] == "2026-08-21"
    assert part["holdout_start"] == "2026-08-22"


def test_pack_au_filters_all_dependencies_and_excludes_holdout(tmp_path):
    data_root = tmp_path / "WongChoiData"
    data_root.mkdir()
    au_root, te_dir = _build_au_fixture(data_root)
    pack_dir = tmp_path / "pack_au"

    manifest = colab_replay.pack_au(pack_dir, data_root=au_root, time_evidence_dir=te_dir)
    assert manifest["platform"] == "au"
    assert manifest["dev_start"] == "2026-08-05"
    assert manifest["dev_end"] == "2026-08-12"
    assert manifest["holdout_start"] == "2026-08-13"
    assert manifest["dev_dates_count"] == 8
    assert manifest["holdout_dates_excluded_count"] == 2
    assert manifest["packed_meetings"] == 8
    assert manifest["has_gz_dependency"] is True

    au_packed = pack_dir / "corpus" / "au_dev_racing"
    # Holdout and pre-clean meetings excluded; snapshots never copied
    assert not (au_packed / "2026-07-20 Flemington Race 1-1").exists()
    assert not (au_packed / "2026-08-13 Flemington Race 1-1").exists()
    assert not (au_packed / "2026-08-14 Flemington Race 1-1").exists()
    assert not (au_packed / "2026-08-05 Flemington Race 1-1" / "_prediction_snapshots").exists()
    assert not (au_packed / "2026-08-05 Flemington Race 1-1" / "_prediction_snapshots.offloaded.json").exists()
    # Historical CSV preserves pre-dev (2026-07-20) + dev, drops >= 2026-08-13
    with (au_packed / "AU_Historical_Raw_Race_Results.csv").open(encoding="utf-8") as fh:
        csv_dates = {r["Date"] for r in csv.DictReader(fh)}
    assert "2026-07-20" in csv_dates
    assert "2026-08-12" in csv_dates
    assert "2026-08-13" not in csv_dates
    assert "2026-08-14" not in csv_dates

    # Trainer residual resolved from active version pointer and filtered
    tr = json.loads((au_packed / "AU_Trainer_Residual.json").read_text(encoding="utf-8"))
    assert list(tr["trainers"].keys()) == ["waller"]
    assert tr["trainers"]["waller"] == [["2026-08-06", 0.5, 4]]

    # People prize preserves pre-dev + dev, strips holdout
    pp = json.loads((au_packed / "AU_People_Prize.json").read_text(encoding="utf-8"))
    assert pp["people"]["jockey|mcdonald"] == [["2026-07-15", 6.5], ["2026-08-10", 6.6]]

    # Speed reference preserves pre-dev + dev, strips holdout
    sr = json.loads((au_packed / "AU_Speed_Reference.json").read_text(encoding="utf-8"))
    assert [r["date"] for r in sr["rows"]] == ["2026-07-01", "2026-08-08"]

    # SB full-time events strips holdout events AND holdout first_seen
    sb = json.loads(gzip.decompress((au_packed / "AU_SB_FullTime_Events.json.gz").read_bytes()))
    assert [e["date"] for e in sb["events"]] == ["2026-07-10", "2026-08-09"]
    assert "first_seen" not in sb["events"][0]
    assert sb["events"][1]["first_seen"] == "2026-08-10"

    # Time evidence latest.json and dev snapshot verified with valid events_sha256
    latest = json.loads((pack_dir / "corpus" / "AU_Racing_Time_Evidence" / "latest.json").read_text())
    assert latest["events"] == []
    assert latest["captured_at"] == "2026-08-12T23:59:59+00:00"
    assert latest["events_sha256"] == hashlib.sha256(b"[]").hexdigest()
    snap = json.loads((pack_dir / "corpus" / "AU_Racing_Time_Evidence" / "20260806T000000000000Z-snap.json").read_text())
    assert len(snap["events"]) == 1

    # PF backfill filtered
    pf = json.loads((au_packed / "AU_PF_Historical_Backfill_Cache_2026-07-13.json").read_text())
    assert list(pf["meetings"].keys()) == ["2026-07-01 Flemington"]


def test_copy_meetings_blocks_sensitive_names_under_allowed_data_root(tmp_path):
    meeting = tmp_path / "WongChoiData" / "2026-08-05 Flemington"
    meeting.mkdir(parents=True)
    (meeting / "Race_1_Logic.json").write_text("{}")
    (meeting / "Race_2_secret_Logic.json").write_text("{}")
    copied = colab_replay._copy_meeting_files(meeting, tmp_path / "out", ("Race_*_Logic.json",))
    assert copied == ["Race_1_Logic.json"]


def test_pack_au_rejects_empty_meetings(tmp_path, monkeypatch):
    au_root, te_dir = _build_au_fixture(tmp_path)
    monkeypatch.setattr(colab_replay, "_copy_meeting_files", lambda *args: [])
    with pytest.raises(ValueError, match="no meetings"):
        colab_replay.pack_au(tmp_path / "pack", data_root=au_root, time_evidence_dir=te_dir)


def test_fetch_rejects_empty_replay(tmp_path):
    dates = tmp_path / "dates.json"
    dates.write_text('["2026-08-05"]')
    def runner(cmd, **kwargs):
        if cmd[:2] == ["colab", "download"]:
            _dump(Path(cmd[-1]), [])
        return SimpleNamespace(returncode=0, stdout="", stderr="")
    with pytest.raises(ValueError, match="contains no dev races"):
        colab_replay.fetch(session="test", remote="/content/out.json", local_out=tmp_path / "out.json", dev_dates_path=dates, runner=runner)


def test_verify_pack_no_holdout_aborts_on_every_leak_type(tmp_path):
    cutoff = "2026-08-13"

    # 1. Holdout meeting directory
    c1 = tmp_path / "c1"
    (c1 / "2026-08-13 Flemington").mkdir(parents=True)
    with pytest.raises(colab_replay.HoldoutLeakError):
        colab_replay.verify_pack_no_holdout(c1, cutoff)

    # 2. Holdout CSV row
    c2 = tmp_path / "c2"
    c2.mkdir()
    (c2 / "results.csv").write_text("Date,Horse\n2026-08-12,A\n2026-08-13,B\n", encoding="utf-8")
    with pytest.raises(colab_replay.HoldoutLeakError):
        colab_replay.verify_pack_no_holdout(c2, cutoff)

    # 3. Holdout list-tuple JSON entry
    c3 = tmp_path / "c3"
    c3.mkdir()
    (c3 / "AU_Trainer_Residual.json").write_text(
        json.dumps({"trainers": {"t": [["2026-08-13", 0.1, 1]]}}), encoding="utf-8"
    )
    with pytest.raises(colab_replay.HoldoutLeakError):
        colab_replay.verify_pack_no_holdout(c3, cutoff)

    # 4. Holdout .json.gz event
    c4 = tmp_path / "c4"
    c4.mkdir()
    (c4 / "events.json.gz").write_bytes(
        gzip.compress(json.dumps({"events": [{"date": "2026-08-14"}]}).encode("utf-8"))
    )
    with pytest.raises(colab_replay.HoldoutLeakError):
        colab_replay.verify_pack_no_holdout(c4, cutoff)

    # 5. Holdout DD/MM/YYYY run in .jsonl.gz
    c5 = tmp_path / "c5"
    c5.mkdir()
    with gzip.open(c5 / "horses.jsonl.gz", "wt", encoding="utf-8") as fh:
        fh.write(json.dumps({"horse_id": "HK_2022_H001", "runs": [{"date": "11/10/2026"}]}) + "\n")
    with pytest.raises(colab_replay.HoldoutLeakError):
        colab_replay.verify_pack_no_holdout(c5, "2024-08-01")

    # 6. Blocked path name
    c6 = tmp_path / "c6"
    (c6 / "_prediction_snapshots").mkdir(parents=True)
    with pytest.raises(colab_replay.HoldoutLeakError):
        colab_replay.verify_pack_no_holdout(c6, cutoff)


HK_TABLE_ROWS = [["2023-11-12", 1.0], ["2024-08-01", 2.0], ["2026-10-11", 3.0]]


def _trial_row(day: str, full: bool = True) -> list:
    """試閘列：足格（≥11 格，有名次評語）或者六格舊格式（只有時間）。"""
    row = [day, 1, "ST", 1000, "好", 58.1]
    return row + [1, 8, "走得好", None, "第1組", None] if full else row


HK_TRIAL_ROWS = [_trial_row(d) for d in ("2023-11-12", "2024-08-01", "2026-10-11")]


def _write_trials(path: Path, rows: list) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"version": 1, "last_date": "2026-12-20", "trials": {"E001": rows}}), encoding="utf-8")
    return path


def _build_hkjc_fixture(tmp_path: Path):
    replay_root = tmp_path / "hkjc_replay"
    hk_root = tmp_path / "hk_src"
    horses_gz = tmp_path / "horses.jsonl.gz"

    for name in (
        "2020-05-01_ShaTin",      # burn-in (outside dev window)
        "2020-10-01_ShaTin",      # dev season 2020/21
        "2023-11-12_HappyValley", # dev season 2023/24
        "2024-09-08_ShaTin",      # holdout 2024/25
        "2026-10-11_ShaTin",      # forward holdout
    ):
        md = replay_root / name
        md.mkdir(parents=True)
        (md / "Race_1_Logic.json").write_text(
            json.dumps({"race_analysis": {"race_date": name[:10], "race_number": 1}, "horses": {}}),
            encoding="utf-8",
        )
        (md / f"{name}_全日賽果.json").write_text(
            json.dumps({"1": {"racedate": name[:10], "results": []}}), encoding="utf-8"
        )

    old_dir = hk_root / "_research_old_season_results"
    old_dir.mkdir(parents=True)
    for d in ("2020-05-01", "2023-11-12", "2024-09-08"):
        (old_dir / f"{d}.json").write_text(json.dumps({"1": {"racedate": d, "results": []}}), encoding="utf-8")

    sec_dir = hk_root / "HKJC_Sections"
    sec_dir.mkdir(parents=True)
    (sec_dir / "pit_sections.json").write_text(
        json.dumps({
            "standards": {"2020": {}, "2023": {}, "2024": {}, "2025": {}},
            "variant": {"2023-11-12|HV": {"first": 0.1}, "2024-09-08|ST": {"first": 0.2}},
        }),
        encoding="utf-8",
    )

    for name, key in colab_replay.HKJC_DATED_TABLES.items():
        rows = HK_TRIAL_ROWS if key == "trials" else HK_TABLE_ROWS
        body = rows if key == "events" else {"E001": rows, "Z999": rows[1:]}
        (sec_dir / name).write_text(json.dumps(
            {"version": 1, "last_date": "2026-12-20", "scraped": ["2026-12-20"], key: body}), encoding="utf-8")

    with gzip.open(horses_gz, "wt", encoding="utf-8") as fh:
        fh.write(
            json.dumps({
                "horse_id": "HK_2020_E001",
                "snapshot": {"現在位置 (到達日期)": "香港 (05/11/2026)", "現時評分": "80"},
                "runs": [
                    {"date": "01/05/2020", "pos": "1"},
                    {"date": "12/11/2023", "pos": "2"},
                    {"date": "08/09/2024", "pos": "3"},
                    {"date": "11/10/2026", "pos": "1"},
                ],
            })
            + "\n"
        )
    return replay_root, hk_root, horses_gz


def test_pack_hkjc_dev_four_seasons_excludes_holdout_and_forward_holdout(tmp_path):
    replay_root, hk_root, horses_gz = _build_hkjc_fixture(tmp_path)
    sec_dir = hk_root / "HKJC_Sections"
    pack_dir = tmp_path / "pack_hkjc"
    manifest = colab_replay.pack_hkjc(
        pack_dir, meeting_root=replay_root, data_root=hk_root, horses_archive=horses_gz
    )
    assert manifest["platform"] == "hkjc"
    assert manifest["dev_start"] == "2020-09-01"
    assert manifest["dev_end"] == "2024-07-31"
    assert manifest["holdout_start"] == "2024-08-01"
    assert manifest["packed_meetings"] == 2

    packed_replay = pack_dir / "corpus" / "replay"
    assert sorted(p.name for p in packed_replay.iterdir()) == [
        "2020-10-01_ShaTin",
        "2023-11-12_HappyValley",
    ]
    packed_old = pack_dir / "corpus" / "hk_dev_racing" / "_research_old_season_results"
    assert sorted(p.name for p in packed_old.iterdir()) == ["2020-05-01.json", "2023-11-12.json"]

    pit_sec = json.loads((pack_dir / "corpus" / "hk_dev_racing" / "HKJC_Sections" / "pit_sections.json").read_text())
    assert sorted(pit_sec["standards"].keys()) == ["2020", "2023"]
    assert list(pit_sec["variant"].keys()) == ["2023-11-12|HV"]

    with gzip.open(pack_dir / "corpus" / "hk_dev_racing" / "parsed" / "horses.jsonl.gz", "rt") as fh:
        rec = json.loads(fh.readline())
    assert [r["date"] for r in rec["runs"]] == ["01/05/2020", "12/11/2023"]
    assert "snapshot" not in rec  # 抓頁當日現況，遲過 holdout_start

    # Every table the live engine scores with travels, cut strictly before the holdout.
    for name, key in colab_replay.HKJC_DATED_TABLES.items():
        out = json.loads((pack_dir / "corpus" / "hk_dev_racing" / "HKJC_Sections" / name).read_text())
        rows = HK_TRIAL_ROWS if key == "trials" else HK_TABLE_ROWS
        assert out == {"version": 1, key: rows[:1] if key == "events" else {"E001": rows[:1]}}
    assert manifest["dependencies"]["HKJC_Sections/barrier_trials.json"]["scorable_rows"] == 1
    # A missing table would score as neutral, so packing must refuse.
    (sec_dir / "market_history.json").unlink()
    with pytest.raises(FileNotFoundError, match="market_history.json"):
        colab_replay.pack_hkjc(
            tmp_path / "pack2", meeting_root=replay_root, data_root=hk_root, horses_archive=horses_gz
        )


def test_pack_hkjc_refuses_old_format_only_trials(tmp_path):
    replay_root, hk_root, horses_gz = _build_hkjc_fixture(tmp_path)
    live = hk_root / "HKJC_Sections" / "barrier_trials.json"
    # 正式庫情況：截止日前全部六格舊格式；截止日後嘅足格列唔計數。
    _write_trials(live, [_trial_row("2023-11-12", full=False), _trial_row("2024-09-01")])
    with pytest.raises(ValueError, match="--hkjc-trials"):
        colab_replay.pack_hkjc(tmp_path / "pack", meeting_root=replay_root, data_root=hk_root, horses_archive=horses_gz)


def test_pack_hkjc_uses_full_trials_table_with_same_cutoff(tmp_path):
    replay_root, hk_root, horses_gz = _build_hkjc_fixture(tmp_path)
    _write_trials(hk_root / "HKJC_Sections" / "barrier_trials.json", [_trial_row("2023-11-12", full=False)])
    full = _write_trials(tmp_path / "full" / "barrier_trials.json", [
        _trial_row("2023-11-12"), _trial_row("2024-07-31"), _trial_row("2024-08-01"), _trial_row("2026-10-11")])
    pack_dir = tmp_path / "pack"
    manifest = colab_replay.pack_hkjc(
        pack_dir, meeting_root=replay_root, data_root=hk_root, horses_archive=horses_gz, trials_table=full)
    out = json.loads((pack_dir / "corpus" / "hk_dev_racing" / "HKJC_Sections" / "barrier_trials.json").read_text())
    assert out == {"version": 1, "trials": {"E001": [_trial_row("2023-11-12"), _trial_row("2024-07-31")]}}
    dep = manifest["dependencies"]["HKJC_Sections/barrier_trials.json"]
    assert dep == {"rows_kept": 2, "rows_dropped": 2, "source": str(full), "scorable_rows": 2}
    # 指定咗但檔唔存在 → 照樣拒絕
    with pytest.raises(FileNotFoundError, match="missing"):
        colab_replay.pack_hkjc(tmp_path / "pack2", meeting_root=replay_root, data_root=hk_root,
                               horses_archive=horses_gz, trials_table=tmp_path / "nope.json")


def test_hkjc_trials_flag_reaches_pack(monkeypatch, tmp_path):
    seen = {}
    monkeypatch.setattr(colab_replay, "pack_hkjc", lambda out, **kw: seen.update(kw) or {})
    args = colab_replay.build_parser().parse_args(
        ["pack", "--platform", "hkjc", "--out", str(tmp_path), "--hkjc-trials", "/x/trials.json"])
    assert colab_replay._cmd_pack(args) == 0
    assert seen["trials_table"] == "/x/trials.json"


def test_pack_au_unaffected_by_trials_check(tmp_path):
    au_root, te_dir = _build_au_fixture(tmp_path)
    manifest = colab_replay.pack_au(tmp_path / "pack_au", data_root=au_root, time_evidence_dir=te_dir)
    assert manifest["platform"] == "au"
    assert not list((tmp_path / "pack_au").rglob("barrier_trials.json"))


def test_hkjc_dated_table_refuses_undated_rows(tmp_path):
    src = tmp_path / "market_history.json"
    src.write_text(json.dumps({"horses": {"E001": [["2023-01-01", 1.0], ["?", 2.0]]}}), encoding="utf-8")
    with pytest.raises(ValueError, match="without a date"):
        colab_replay._filter_hkjc_dated_table(src, tmp_path / "out.json", "horses", "2024-08-01")


def test_hkjc_pack_covers_every_table_the_engine_reads():
    """A new `HKJC_Sections/*.json` reader must be packed (or listed as display-only) in the same change."""
    import re
    engine = Path(__file__).resolve().parents[3] / ".agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts/hkjc_racing_engine"
    read = set()
    for path in engine.glob("*.py"):
        read |= set(re.findall(r"""['"]HKJC_Sections['"]\s*/\s*['"]([\w.]+\.json)['"]""", path.read_text(encoding="utf-8")))
    assert "market_history.json" in read
    assert read <= set(colab_replay.HKJC_DATED_TABLES) | {"pit_sections.json", "battlefield.json"}  # latter: display-only


def test_build_job_and_mock_colab_execution(tmp_path, monkeypatch):
    from test_colab_job import finished
    au_root, te_dir = _build_au_fixture(tmp_path)
    pack_dir = tmp_path / "pack_au"
    job_dir = tmp_path / "job_au"
    colab_replay.pack_au(pack_dir, data_root=au_root, time_evidence_dir=te_dir)

    monkeypatch.setattr(colab_job.delegate, "control_root", lambda: tmp_path / "ctrl")
    monkeypatch.setattr(colab_job.delegate, "read_colab_usage", lambda runner=None: {"balance": 100.0})

    calls = []

    def fake_runner(cmd, **kwargs):
        calls.append(list(cmd))
        if cmd[:2] == ["colab", "download"]:
            local_dest = Path(cmd[-1])
            local_dest.parent.mkdir(parents=True, exist_ok=True)
            _dump(local_dest, [{"date": "2026-08-05", "meeting": "2026-08-05 Flemington Race 1-1", "race": 1, "rows": []}])
        return SimpleNamespace(returncode=0, stdout="ok", stderr="")

    spec = colab_replay.build_job(
        pack_dir,
        job_dir,
        gpu="none",
        allow_dirty=True,
        run=True,
        runner=finished(fake_runner),
    )
    assert Path(spec["remote_runner"]).is_file()
    compile(Path(spec["remote_runner"]).read_text(encoding="utf-8"), spec["remote_runner"], "exec")
    assert Path(spec["run_script"]).is_file()
    assert "--holdout-after 2026-08-12" in spec["colab_job_cmd"]
    assert "--allow-post-holdout" not in spec["colab_job_cmd"]

    verbs = [c[1] for c in calls if c and c[0] == "colab"]
    assert verbs[0] == "new"
    assert "upload" in verbs
    assert "exec" in verbs
    assert "download" in verbs
    assert verbs[-1] == "stop"
    assert spec["output_receipt"]["races"] == 1

    # Tampering pack with holdout file causes build_job to abort
    (pack_dir / "corpus" / "au_dev_racing" / "2026-08-13 Holdout").mkdir()
    with pytest.raises(colab_replay.HoldoutLeakError):
        colab_replay.build_job(pack_dir, tmp_path / "job_bad")


def test_fetch_with_mock_runner_and_holdout_rejection(tmp_path):
    job_dir = tmp_path / "job"
    job_dir.mkdir()
    dev_dates_path = tmp_path / "dev_dates.json"
    dev_dates_path.write_text(json.dumps(["2026-08-05", "2026-08-06"]), encoding="utf-8")
    out_file = tmp_path / "fetched.json"
    (job_dir / "job_spec.json").write_text(
        json.dumps({
            "platform": "au",
            "remote_output": "/content/au_dev_replay.json",
            "local_output": str(out_file),
            "dev_dates_file": str(dev_dates_path),
        }),
        encoding="utf-8",
    )

    calls = []

    def ok_runner(cmd, **kwargs):
        calls.append(list(cmd))
        if cmd[:2] == ["colab", "download"]:
            _dump(Path(cmd[-1]), [{"date": "2026-08-05", "rows": []}])
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    receipt = colab_replay.fetch(session="wc-sess1", job_dir=job_dir, stop=True, runner=ok_runner)
    assert receipt["races"] == 1
    assert receipt["stopped"] is True
    assert [c[:2] for c in calls] == [["colab", "download"], ["colab", "stop"]]

    # Rejects downloaded file containing a holdout date while still stopping VM
    calls.clear()

    def leaky_runner(cmd, **kwargs):
        calls.append(list(cmd))
        if cmd[:2] == ["colab", "download"]:
            _dump(Path(cmd[-1]), [{"date": "2026-08-05", "rows": []}, {"date": "2026-08-20", "rows": []}])
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    with pytest.raises(ValueError, match="non-dev"):
        colab_replay.fetch(session="wc-sess2", job_dir=job_dir, stop=True, runner=leaky_runner)
    assert [c[:2] for c in calls] == [["colab", "download"], ["colab", "stop"]]


def test_compare_hkjc_jsonl_and_au_dev_ruler_excludes_holdout(tmp_path):
    # HKJC JSONL 1e-9 parity
    hk_local = tmp_path / "hk_local.jsonl"
    hk_remote = tmp_path / "hk_remote.jsonl"
    hk_local.write_text(
        json.dumps({"date": "2023-11-12", "meeting": "2023-11-12_HV", "race": 1, "horses": [{"n": 1, "raw": 62.5}]})
        + "\n"
        + json.dumps({"date": "2024-09-08", "meeting": "2024-09-08_ST", "race": 1, "horses": [{"n": 1, "raw": 60.0}]})
        + "\n",
        encoding="utf-8",
    )
    hk_remote.write_text(
        json.dumps({"date": "2023-11-12", "meeting": "2023-11-12_HV", "race": 1, "horses": [{"n": 1, "raw": 62.5 + 1e-10}]})
        + "\n",
        encoding="utf-8",
    )
    res = colab_replay.compare(hk_local, hk_remote, {"2023-11-12"}, platform="hkjc")
    assert res["races"] == 1
    assert res["platform"] == "hkjc"

    # AU dev-only ruler: mutating holdout dates must not alter dev ruler output
    base_races = []
    cand_races_a = []
    cand_races_b = []
    for i in range(26):
        day = (dt.date(2026, 8, 5) + dt.timedelta(days=i)).isoformat()
        field_n = 6 if i % 2 == 0 else 8
        # Non-separable outcomes + varying field_n so logit(3/N) is full-rank for Newton fit
        perm = list(range(1, field_n + 1))
        if i % 3 == 0:
            perm[0], perm[3] = perm[3], perm[0]
        elif i % 3 == 1:
            perm[1], perm[4] = perm[4], perm[1]
        rows_b = [
            {
                "n": j,
                "name": f"H{j}",
                "pos": perm[j - 1],
                "sp": 2.0 + j * 1.1,
                "ability": 70.0 - j * 2.0 + (0.3 if i % 2 else -0.3),
            }
            for j in range(1, field_n + 1)
        ]
        rows_ca = [
            {**r, "ability": r["ability"] + (0.6 if r["pos"] <= 3 else -0.6)}
            for r in rows_b
        ]
        # Mutate ONLY the final 4 dates (holdout for 26 dates: ceil(26*0.15)=4)
        rows_cb = [
            {**r, "ability": 999.0 if i >= 22 else r["ability"]}
            for r in rows_ca
        ]
        base_races.append({"date": day, "meeting": f"{day} M", "race": 1, "rows": rows_b})
        cand_races_a.append({"date": day, "meeting": f"{day} M", "race": 1, "rows": rows_ca})
        cand_races_b.append({"date": day, "meeting": f"{day} M", "race": 1, "rows": rows_cb})

    p_base = _dump(tmp_path / "base.json", base_races)
    p_ca = _dump(tmp_path / "cand_a.json", cand_races_a)
    p_cb = _dump(tmp_path / "cand_b.json", cand_races_b)

    ruler_a = colab_replay.evaluate_dev_ruler(p_base, p_ca, platform="au", nnull=20)
    ruler_b = colab_replay.evaluate_dev_ruler(p_base, p_cb, platform="au", nnull=20)
    assert ruler_a["window"] == "dev"
    assert ruler_a["holdout_excluded"] is True
    assert ruler_a["split"]["dev_dates_count"] == 22
    assert ruler_a["split"]["holdout_dates_excluded_count"] == 4
    assert ruler_a["logloss_ruler"]["races"] == 2
    assert ruler_a == ruler_b


def test_compare_cli_auto_partition_and_dev_ruler(tmp_path, capsys):
    races = []
    for i in range(26):
        day = (dt.date(2026, 8, 5) + dt.timedelta(days=i)).isoformat()
        field_n = 6 if i % 2 == 0 else 8
        perm = list(range(1, field_n + 1))
        if i % 3 == 0:
            perm[0], perm[3] = perm[3], perm[0]
        rows = [
            {"n": j, "name": f"H{j}", "pos": perm[j - 1], "sp": 2.0 + j, "ability": 70.0 - j * 2.0}
            for j in range(1, field_n + 1)
        ]
        races.append({"date": day, "meeting": f"{day} M", "race": 1, "rows": rows})

    p_local = _dump(tmp_path / "local.json", races)
    # Remote only contains the 22 dev dates (ceil(26*0.15)=4 holdout excluded)
    p_remote = _dump(tmp_path / "remote.json", races[:22])
    p_cand = _dump(tmp_path / "cand.json", races)

    rc = colab_replay.main([
        "compare",
        "--platform", "au",
        "--local", str(p_local),
        "--remote", str(p_remote),
        "--cand", str(p_cand),
        "--nnull", "10",
    ])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["window"] == "dev"
    assert payload["races"] == 22
    assert payload["max_abs_diff"] == 0.0
    assert payload["dev_ruler"]["window"] == "dev"
    assert payload["dev_ruler"]["holdout_excluded"] is True


def test_compare_report_aggregates_all_mismatches_and_hints(tmp_path, capsys):
    def _race(day: str, venue: str, rno: int, pf0: float, pf_orig: float = 55.0, ability0: float = 65.0):
        return {
            "date": day,
            "meeting": f"{day} {venue} Race 1-8",
            "race": rno,
            "field": 2,
            "rows": [
                {
                    "n": 1,
                    "name": "Alpha",
                    "pos": 1,
                    "features": {"form_score": 60.0, "pace_figure_score": pf0},
                    "pf_original": pf_orig,
                    "ability": ability0,
                },
                {
                    "n": 2,
                    "name": "Beta",
                    "pos": 2,
                    "features": {"form_score": 58.0, "pace_figure_score": 60.0},
                    "pf_original": 60.0,
                    "ability": 61.0,
                },
            ],
        }

    local_races = [
        _race("2026-08-05", "Flemington", 1, 62.0),
        _race("2026-08-06", "Randwick", 1, 64.0),
        _race("2026-08-07", "Randwick", 2, 66.0),
        _race("2026-08-08", "Caulfield", 1, 68.0),
        # Holdout race in local dump must be ignored
        _race("2026-12-01", "HoldoutPark", 1, 70.0),
    ]
    # Simulate step-function S2 divergence starting on 2026-08-06 (pf_original unchanged)
    remote_races = [
        _race("2026-08-05", "Flemington", 1, 62.0),
        _race("2026-08-06", "Randwick", 1, 64.25, pf_orig=55.0, ability0=65.04),
        _race("2026-08-07", "Randwick", 2, 66.50, pf_orig=55.0, ability0=65.08),
        _race("2026-08-08", "Caulfield", 1, 68.10, pf_orig=55.0, ability0=65.02),
    ]
    dev_dates = ["2026-08-05", "2026-08-06", "2026-08-07", "2026-08-08"]
    p_local = _dump(tmp_path / "local.json", local_races)
    p_remote = _dump(tmp_path / "remote.json", remote_races)
    p_dates = tmp_path / "dev_dates.json"
    p_dates.write_text(json.dumps(dev_dates), encoding="utf-8")

    rep = colab_replay.compare_report(p_local, p_remote, dev_dates, max_samples=2)
    assert rep["ok"] is False
    assert rep["races"] == 4
    assert rep["matched_races"] == 1
    assert rep["mismatched_races"] == 3
    assert rep["mismatched_rows"] == 3
    assert rep["first_mismatch_date"] == "2026-08-06"
    assert rep["last_mismatch_date"] == "2026-08-08"

    pf = rep["by_field"]["features.pace_figure_score"]
    assert pf["races"] == 3
    assert pf["rows"] == 3
    assert pf["first_race_index"] == 1
    assert pf["first_date"] == "2026-08-06"
    assert pf["min_abs_diff"] == pytest.approx(0.10)
    assert pf["median_abs_diff"] == pytest.approx(0.25)
    assert pf["max_abs_diff"] == pytest.approx(0.50)
    assert len(pf["samples"]) == 2
    assert "pf_original" not in rep["by_field"]
    assert rep["by_venue"][0]["venue"] == "Randwick"
    assert rep["by_venue"][0]["mismatched_races"] == 2
    assert any("AU_SB_FullTime_Events.json.gz" in h for h in rep["diagnosis_hints"])
    assert any("2026-08-06" in h for h in rep["diagnosis_hints"])

    # CLI --report prints JSON and returns exit code 1 on mismatch
    rc = colab_replay.main([
        "compare",
        "--platform", "au",
        "--local", str(p_local),
        "--remote", str(p_remote),
        "--dev-dates", str(p_dates),
        "--report",
    ])
    assert rc == 1
    cli_out = json.loads(capsys.readouterr().out)
    assert cli_out["ok"] is False
    assert cli_out["report"]["mismatched_races"] == 3

    # Remote holdout date is still strictly rejected by compare_report
    p_leaky = _dump(tmp_path / "leaky.json", remote_races + [_race("2026-12-01", "HoldoutPark", 1, 70.0)])
    with pytest.raises(ValueError, match="non-dev"):
        colab_replay.compare_report(p_local, p_leaky, dev_dates)

    # Tiny <= 1e-5 S2 rounding diff triggers BLAS/round(z, 6) hint
    p_tiny = _dump(
        tmp_path / "tiny.json",
        [
            _race("2026-08-05", "Flemington", 1, 62.0),
            _race("2026-08-06", "Randwick", 1, 64.000005),
            _race("2026-08-07", "Randwick", 2, 66.0),
            _race("2026-08-08", "Caulfield", 1, 68.0),
        ],
    )
    tiny_rep = colab_replay.compare_report(p_local, p_tiny, dev_dates)
    assert tiny_rep["ok"] is False
    assert any("round(z, 6)" in h for h in tiny_rep["diagnosis_hints"])

    # Clean match returns ok=True and exit code 0
    p_clean = _dump(tmp_path / "clean.json", local_races[:4])
    rc_ok = colab_replay.main([
        "compare",
        "--platform", "au",
        "--local", str(p_local),
        "--remote", str(p_clean),
        "--dev-dates", str(p_dates),
        "--report",
    ])
    assert rc_ok == 0
    ok_out = json.loads(capsys.readouterr().out)
    assert ok_out["ok"] is True
    assert ok_out["report"]["mismatched_races"] == 0


def test_pf_backfill_strips_post_holdout_scrape_meta_and_keeps_dev_runs(tmp_path):
    src = tmp_path / "pf_src.json"
    dest = tmp_path / "pf_dest.json"
    src.write_text(
        json.dumps({
            "generated_at": "2026-08-20T05:00:00+00:00",
            "as_of": "2026-08-20",
            "meetings": {
                "2026-08-10 Flemington": {
                    "target_date": "2026-08-10",
                    "scraped_at": "2026-08-20T05:00:00+00:00",
                    "races": {
                        "1": {
                            "1": {
                                "fetched_at": "2026-08-20T05:00:00+00:00",
                                "runs": [
                                    {"run_date": "2026-08-01", "first_seen": "2026-08-20", "l600_delta": -0.5},
                                    {"run_date": "2026-08-14", "l600_delta": -0.9},
                                    {"run_date": "", "l600_delta": -0.1},
                                ],
                            }
                        }
                    },
                },
                "2026-08-14 Holdout": {
                    "target_date": "2026-08-14",
                    "races": {"1": {"1": {"runs": [{"run_date": "2026-08-01"}]}}},
                },
            },
        }),
        encoding="utf-8",
    )
    stats = colab_replay._filter_au_pf_backfill(src, dest, "2026-08-13", "2026-08-12")
    assert stats["kept_meetings"] == 1
    assert stats["dropped_meetings"] == 1
    assert stats["kept_runs"] == 1
    assert stats["dropped_runs"] == 2
    assert len(stats["source_sha256"]) == 64
    assert len(stats["packed_sha256"]) == 64

    colab_replay.verify_file_no_holdout(dest, "2026-08-13")
    out = json.loads(dest.read_text(encoding="utf-8"))
    assert out["generated_at"] == "2026-08-12T00:00:00+00:00"
    assert out["as_of"] == "2026-08-12"
    meeting = out["meetings"]["2026-08-10 Flemington"]
    assert "scraped_at" not in meeting
    entry = meeting["races"]["1"]["1"]
    assert "fetched_at" not in entry
    assert entry["runs"] == [{"run_date": "2026-08-01", "l600_delta": -0.5}]


def test_copy_meeting_files_case_insensitive_and_runner_tz(tmp_path):
    meeting = tmp_path / "2026-08-05 Flemington"
    meeting.mkdir()
    (meeting / "Race_1_Logic.json").write_text("{}", encoding="utf-8")
    (meeting / "08-05 Race 1 formguide.md").write_text("# fg", encoding="utf-8")
    (meeting / "08-05 Race 1 secret_formguide.md").write_text("# nope", encoding="utf-8")
    copied = colab_replay._copy_meeting_files(meeting, tmp_path / "out", colab_replay.AU_MEETING_FILE_PATTERNS)
    assert copied == ["08-05 Race 1 formguide.md", "Race_1_Logic.json"]

    au_runner = colab_replay._render_au_remote_runner(["2026-08-05"], "2026-08-13", "/content/out.json", {}, False)
    hk_runner = colab_replay._render_hkjc_remote_runner("2020-09-01", "2024-07-31", "2024-08-01", "/content/out.jsonl", {}, False)
    compile(au_runner, "au_remote_runner.py", "exec")
    compile(hk_runner, "hkjc_remote_runner.py", "exec")
    assert 'os.environ.setdefault("TZ", "Australia/Sydney")' in au_runner
    assert 'os.environ.setdefault("TZ", "Asia/Hong_Kong")' in hk_runner




def test_replay_input_guards(tmp_path, monkeypatch):
    root, evidence = _build_au_fixture(tmp_path)
    pack = tmp_path / "pack"
    colab_replay.pack_au(pack, data_root=root, time_evidence_dir=evidence)
    source = tmp_path / ".env"
    source.write_text("x = 1\n")
    with pytest.raises(ValueError):
        colab_replay.build_job(pack, tmp_path / "j1", arm=source)
    source = tmp_path / ".wongchoi_private.py"
    source.write_text("x = 1\n")
    with pytest.raises(ValueError):
        colab_replay.build_job(pack, tmp_path / "j2", arm=source)
    source = tmp_path / "candidate.py"
    for content in ('api_key = "abcdefghijklmnop"', 'root = "/Users/me/WongChoiData"', 'x = "sk-abcdefghijklmnop12345"'):
        source.write_text(content)
        with pytest.raises(ValueError):
            colab_replay.build_job(pack, tmp_path / "j3", arm=source)
    for env in ({"API_KEY": "abc"}, {"WC_AU_S2_LIVE": "sk-abcdefghijklmnop12345"}, {"WC_AU_S2_LIVE": "2"}):
        with pytest.raises(ValueError):
            colab_replay.build_job(pack, tmp_path / "j4", extra_env=env)
    monkeypatch.setenv("WONGCHOI_DATA_ROOT", "/custom/private-root")
    source.write_text('x = "/custom/private-root/racing"')
    with pytest.raises(ValueError):
        colab_replay.build_job(pack, tmp_path / "jroot", arm=source)
    source.write_text("def apply():\n    pass\n")
    spec = colab_replay.build_job(pack, tmp_path / "j5", arm=source, extra_env={"WC_AU_S2_LIVE": "0"})
    assert Path(spec["arm"]).is_file()
    assert "'WC_AU_S2_LIVE': '0'" in Path(spec["remote_runner"]).read_text()


def test_hkjc_static_metadata_scope(tmp_path):
    import io
    import tarfile

    archive = tmp_path / "repo.tar.gz"
    static = ".agents/scripts/hkjc_standard_times.json"

    def check(entries):
        with tarfile.open(archive, "w:gz") as tar:
            for name, payload in entries.items():
                raw = json.dumps(payload).encode()
                info = tarfile.TarInfo(name)
                info.size = len(raw)
                tar.addfile(info, io.BytesIO(raw))
        return colab_job.check_tar(archive, 100000, dt.date(2024, 7, 31), hkjc_static_metadata=True, scan_all_values=True)

    check({static: {"meta": {"update_date": "2026-01-01"}, "dates": ["2023-01-01"]}})
    for name, payload in [
        (static, {"meta": {"update_date": ["2023-01-01", "2026-01-01"]}}),
        (static, {"meta": {"update_date": "2023-01-01 2026-01-01"}}),
        (static, {"meta": {"update_date": "2026-01-01"}, "dates": ["2023-01-01", "2026-01-01"]}),
        ("elsewhere.json", {"meta": {"update_date": "2026-01-01"}}),
        (static, {"meta": [{"update_date": "2026-01-01"}]}),
        (static, {"meta": {"update_date": "2026-01-01"}, "meeting": "沙田 31/05/2026"}),
    ]:
        with pytest.raises(ValueError):
            check({name: payload})
    p = tmp_path / "array.json"
    p.write_text(json.dumps({"dates": ["2023-01-01", "2026-01-01"]}))
    with pytest.raises(colab_replay.HoldoutLeakError):
        colab_replay.verify_file_no_holdout(p, "2024-08-01")


def test_pit_refresh_metadata_removed(tmp_path):
    source, dest = tmp_path / "source.json", tmp_path / "out.json"
    source.write_text(json.dumps({"last_date": "2026-11-01", "standards": {"2023": {}, "2025": {}}, "variant": {"2023-01-01|ST": {}, "2025-01-01|ST": {}}}))
    colab_replay._filter_hkjc_pit_sections(source, dest, "2024-08-01")
    data = json.loads(dest.read_text())
    assert "last_date" not in data
    assert list(data["standards"]) == ["2023"]
    colab_replay.verify_file_no_holdout(dest, "2024-08-01")


@pytest.mark.parametrize("spec", [None, "{broken", '{"remote_output": "/content/out", "dev_dates_file": "/missing"}'])
def test_fetch_stops_on_configuration_error(tmp_path, spec):
    if spec is not None:
        (tmp_path / "job_spec.json").write_text(spec)
    calls = []
    def runner(cmd, **kwargs):
        calls.append(cmd)
        return SimpleNamespace(returncode=0, stdout="", stderr="")
    with pytest.raises((FileNotFoundError, ValueError)):
        colab_replay.fetch(session="wc-test", job_dir=tmp_path, stop=True, runner=runner)
    assert calls == [["colab", "stop", "-s", "wc-test"]]


@pytest.mark.parametrize("meeting,target,ok", [
    ("2026-08-10 Test", "2026-08-10", True),
    ("2026-08-10 Test", "", False),
    ("2026-08-10 Test", "2026-08-11", False),
    ("2026-08-10 Test", "2026-08-10T00:00:00", False),
    ("Test", "2026-08-10", False),
    ("2026-08-10 2026-07-01 Test", "2026-08-10", False),
    ("2026-02-31 Test", "2026-02-31", False),
    ("2026-08-12 Test", "2026-08-12", False),
])
def test_pf_dev_filter_uses_meeting_day_not_just_split(tmp_path, meeting, target, ok):
    runs = [{"run_date": d} for d in (
        "2026-08-09", "2026-08-10", "2026-08-11", "2026-02-30", "2026-07-01x", "0", None)]
    src = tmp_path / "source.json"
    dst = tmp_path / "result.json"
    record = {"target_date": target, "races": {"1": {"2": {"runs": runs}}}}
    src.write_text(json.dumps({"meetings": {meeting: record}}))
    stats = colab_replay._filter_au_pf_backfill(src, dst, "2026-08-13", "2026-08-11")
    result = json.loads(dst.read_text())["meetings"]
    if ok:
        assert result[meeting]["races"]["1"]["2"]["runs"] == runs[:1]
        assert stats["kept_runs"] == 1 and stats["dropped_runs"] == len(runs) - 1
    else:
        assert result == {} and stats["dropped_meetings"] == 1


def test_enqueue_rejects_au_before_queue(tmp_path):
    pack = tmp_path / 'pack'
    pack.mkdir()
    (pack / 'manifest.json').write_text(json.dumps({'platform': 'au'}))
    args = SimpleNamespace(pack=str(pack))
    with pytest.raises(ValueError, match='AU 回放暫時唔准入自動隊列'):
        colab_replay._cmd_enqueue(args)


GOOD = '{"date":"2024-01-01","meeting":"2024-01-01_ShaTin","race":1,"horses":[{"n":1,"raw":70.5}]}\n'


def test_collect_rejects_future_and_accepts_dev(tmp_path, monkeypatch):
    import colab_queue
    q = colab_queue.Queue(tmp_path / 'queue')
    monkeypatch.setattr(colab_queue, 'Queue', lambda: q)
    dates = tmp_path / 'dates.json'
    dates.write_text('["2024-01-01"]')
    script = tmp_path / 'runner.py'
    script.write_text('print(1)')
    q.add({'script': str(script), 'input': [str(dates)],
           'output': ['/content/hkjc_dev_replay.jsonl']}, 'replay', 0, 1, 2, 'replay')
    path, item = q.items('pending')[0]
    dest = q.root / 'results' / 'replay' / 'attempt-1' / 'hkjc_dev_replay.jsonl'
    dest.parent.mkdir(parents=True)
    dest.write_text('{"date":"2025-01-01"}\n')
    item['attempt_outputs'] = ['/content/hkjc_dev_replay.jsonl:' + str(dest)]
    item['outputs'] = [colab_job.inspect_result(dest, dest.parent)]
    q.move(path, 'done', item)
    output = tmp_path / 'out.jsonl'
    args = SimpleNamespace(id='replay', out=str(output))
    with pytest.raises(ValueError, match='non-dev'):
        colab_replay._cmd_collect(args)
    assert not output.exists()
    done = q.root / 'done' / 'replay.json'
    for bad in ('', '{"date":"2024-01-01","error":"failed"}\n',
                '{"date":"2024-01-01"}\n{"date":"2099-01-01","error":"bad"}\n', '[]\n',
                '{"date":"2024-01-01"}\n', GOOD.replace('[{"n":1,"raw":70.5}]', '[]'), GOOD + GOOD,
                *(GOOD.replace('70.5', raw) for raw in ('true', 'NaN', 'Infinity', '1e999')),
                *(GOOD.replace('"n":1', f'"n":{n}') for n in ('0', '-1', 'true')),
                GOOD.replace('{"n":1,"raw":70.5}', '{"n":1,"raw":70.5},{"n":1,"raw":60}'),
                GOOD.replace('2024-01-01_ShaTin', '2024-01-03_ShaTin')):
        dest.write_text(bad)
        item['outputs'] = [colab_job.inspect_result(dest, dest.parent)]
        colab_queue.atomic(done, item)
        with pytest.raises(ValueError):
            colab_replay._cmd_collect(args)
    dest.write_text(GOOD)
    item['outputs'] = [colab_job.inspect_result(dest, dest.parent)]
    colab_queue.atomic(done, item)
    assert colab_replay._cmd_collect(args) == 0
    assert output.read_text() == dest.read_text()


def test_enqueue_passes_structured_queue_job(tmp_path, monkeypatch):
    import colab_queue
    # I218：用固定路徑嘅 script 副本，工作區名有「token」都唔受上傳守門影響（守門本身照擋）
    script = tmp_path / 'replay.py'
    script.write_bytes(Path(colab_replay.__file__).read_bytes())
    blocked = tmp_path / 'ui-tokens' / 'replay.py'
    blocked.parent.mkdir()
    blocked.write_bytes(script.read_bytes())
    with pytest.raises(ValueError):
        colab_queue.hashes({'script': str(blocked)})
    monkeypatch.setattr(colab_replay, '__file__', str(script))
    pack = tmp_path / 'pack'
    pack.mkdir()
    corpus = tmp_path / 'corpus'
    corpus.mkdir()
    (pack / 'manifest.json').write_text(json.dumps({'platform': 'hkjc', 'corpus_dir': str(corpus)}))
    spec = {'corpus_dir': str(corpus), 'arm': '/tmp/arm.py', 'dev_dates_file': '/tmp/dates.json',
            'remote_runner': '/tmp/runner.py', 'repo_bundle': ['code'],
            'dev_end': '2024-07-31', 'platform': 'hkjc',
            'remote_output': '/content/hkjc_dev_replay.jsonl'}
    monkeypatch.setattr(colab_replay, 'build_job', lambda *a, **kw: spec)
    monkeypatch.setattr(colab_replay, '_pin_clean_head', lambda: 'b' * 40)
    observed = {}
    class FakeQueue:
        root = tmp_path / 'queue'
        def add(self, job, title, priority, est_cu, max_attempts, ident, expected_members=None):
            observed.update(job=job, title=title, est=est_cu, attempts=max_attempts, ident=ident)
            return 'abc'
    monkeypatch.setattr(colab_queue, 'Queue', FakeQueue)
    args = colab_replay.build_parser().parse_args(['enqueue', '--pack', str(pack), '--job-dir', str(tmp_path / 'job'), '--title', 'arm name'])
    assert colab_replay._cmd_enqueue(args) == 0
    assert observed['title'] == 'arm name'
    assert observed['job']['repo_commit'] == 'b' * 40
    assert observed['job']['hkjc_static_metadata'] is True
    assert 'allow_unscanned' not in observed['job']
    assert not observed['job'].get('split_input_dirs', False)
    assert observed['attempts'] == 2 and observed['job']['timeout'] == 14000


def test_pin_clean_head_rejects_dirty_code(monkeypatch):
    answers = {'status': b'', 'rev-parse': b'a' * 40 + b'\n'}
    monkeypatch.setattr(colab_job, 'git', lambda repo, command, *rest: answers[command])
    assert colab_replay._pin_clean_head() == 'a' * 40
    answers['status'] = b' M code.py\n'
    with pytest.raises(ValueError, match='未 commit'):
        colab_replay._pin_clean_head()


def test_active_trainer_pointer_fails_closed_and_revalidates(tmp_path):
    resolve = colab_replay._resolve_active_trainer_residual
    ptr = tmp_path / 'AU_Trainer_Residual.active.json'
    live = tmp_path / 'AU_Trainer_Residual.json'
    assert resolve(tmp_path) is None
    live.write_bytes(b'legacy')
    assert resolve(tmp_path) == live
    version = tmp_path / 'version.json'
    version.write_bytes(b'active')
    meta = {'file': version.name, 'sha256': hashlib.sha256(version.read_bytes()).hexdigest()}
    ptr.write_text(json.dumps(meta))
    assert resolve(tmp_path) == version
    for bad in ('[', '[]', '{}', json.dumps(dict(meta, file='absent')), json.dumps(dict(meta, sha256='bad'))):
        ptr.write_text(bad)
        with pytest.raises(ValueError, match=ptr.name):
            resolve(tmp_path)
    ptr.write_text(json.dumps(meta))
    assert resolve(tmp_path) == version
    version.write_bytes(b'changed')
    with pytest.raises(ValueError, match='sha256'):
        resolve(tmp_path)
    ptr.unlink()
    ptr.symlink_to(tmp_path / 'absent')
    with pytest.raises(ValueError, match=ptr.name):
        resolve(tmp_path)
    # pack must abort before discarding an existing dev corpus on retry.
    out = tmp_path / "output"
    corpus = out / "corpus"
    corpus.mkdir(parents=True)
    saved = corpus / "previous"
    saved.write_bytes(b"known good")
    with pytest.raises(ValueError, match=ptr.name):
        colab_replay.pack_au(out, data_root=tmp_path)
    assert saved.read_bytes() == b"known good"
