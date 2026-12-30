import csv
import datetime as dt
import gzip
import io
import json
import random
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_jobs  # noqa: E402
import collect  # noqa: E402
import colab_job  # noqa: E402
import colab_replay  # noqa: E402
import make_jobs as mj  # noqa: E402
import replay_worker as worker  # noqa: E402

DAY = "2021-02-03"
MEETING = DAY + "_ShaTin"
LATER = "2021-09-05_ShaTin"


def race(meeting, number, engine="colab", raw=60.0):
    stamp = dict(engine=engine, feature_version="v", market="m", run_style="s", pit="p", base="b")
    return dict(stamp, date=meeting[:10], meeting=meeting, number=number, card_sha256="c", horses=[dict(n=1, raw=raw)])


def test_split_gzip_csv_rebuilds_exact_bytes_and_rejects_changed_parts(tmp_path):
    src = tmp_path / "pit_rows_dev.csv.gz"
    rows = "Date,HorseID,Odds\n" + "".join(f"{DAY},A{i:03d},{i % 9 + 1.5}\n" for i in range(300))
    pd.read_csv(io.StringIO(rows)).to_csv(src, index=False, compression={"method": "gzip", "mtime": 0})  # 同 rebuild.py 一樣
    staged = tmp_path / "staged"
    spec, files = mj.stage(src, "pit_clean.csv.gz", "history/pit_rows_dev.csv.gz", staged, limit=2000)
    assert len(files) > 2 and all(f.stat().st_size <= 2000 for f in files)
    assert all(f.read_text().startswith("Date,HorseID,Odds\n") for f in files)
    assert worker.materialize(spec, staged, tmp_path / "work").read_bytes() == src.read_bytes()
    assert mj.stage(src, "pit_clean.csv.gz", "history/pit_rows_dev.csv.gz", staged, limit=2000)[0] == spec
    text = files[1].read_text()
    files[1].write_text(text.replace("A1", "B1", 1))
    with pytest.raises(ValueError, match="differs from the local source"):
        worker.materialize(spec, staged, tmp_path / "work2")
    with pytest.raises(ValueError, match="existing output differs"):
        mj.stage(src, "pit_clean.csv.gz", "history/pit_rows_dev.csv.gz", staged, limit=2000)
    files[1].write_text(text.replace("Date,", "Day,", 1))
    with pytest.raises(ValueError, match="header differs"):
        worker.materialize(spec, staged, tmp_path / "work3")


def test_stage_small_file_as_is_splits_jsonl_and_refuses_unsplittable_inputs(tmp_path):
    small = tmp_path / "market.json"
    small.write_text('{"version": 2}')
    spec, files = mj.stage(small, "market_complete.json", "history/market_complete.json", tmp_path / "a", limit=1000)
    assert spec["parts"] is None and files[0].read_bytes() == small.read_bytes()
    big = tmp_path / "big.json"
    big.write_text(json.dumps({"horses": {f"A{i}": [[DAY, 3.0]] for i in range(200)}}))
    with pytest.raises(mj.Refused, match="拆唔到"):
        mj.stage(big, "market_complete.json", "history/market_complete.json", tmp_path / "b", limit=1000)
    assert not (tmp_path / "b").exists()
    base = tmp_path / "base.jsonl"
    base.write_text("".join(json.dumps(dict(date=DAY, race=i)) + "\n" for i in range(100)))
    spec, files = mj.stage(base, "base.jsonl", "base.jsonl", tmp_path / "c", limit=500)
    assert len(files) > 1 and worker.materialize(spec, tmp_path / "c", tmp_path / "w").read_bytes() == base.read_bytes()
    two = tmp_path / "two.csv.gz"
    two.write_bytes(gzip.compress(b"Date\n" + f"{DAY}\n".encode() * 20, mtime=0) + gzip.compress(b"x\n", mtime=0))
    with pytest.raises(mj.Refused, match="gzip member"):
        mj.stage(two, "pit_clean.csv.gz", "history/pit_rows_dev.csv.gz", tmp_path / "d", limit=50)


def test_upload_digests_pass_the_queue_date_scan_where_hex_would_not(tmp_path):
    cutoff = dt.date(2024, 7, 31)
    raw = bytes.fromhex("20250101" + "ab" * 28)
    page = tmp_path / "job.json"
    page.write_text(json.dumps(dict(since=DAY, sha256=worker.b32(raw))))
    colab_job.check_dates(page, cutoff, scan_all_values=True)
    page.write_text(json.dumps(dict(since=DAY, sha256=raw.hex())))
    with pytest.raises(ValueError, match="超出日期限制"):
        colab_job.check_dates(page, cutoff, scan_all_values=True)
    rng = random.Random(0)
    for _ in range(2000):
        raw = bytes(rng.getrandbits(8) for _ in range(32))
        text = worker.b32(raw)
        assert worker.unb32(text) == raw
        assert all(colab_job._parse_date(m) is None for m in colab_job._EMBEDDED_DATE_RE.findall(text))


def test_worker_marker_needs_every_race_once_with_one_stamp(tmp_path):
    config = dict(job_id="j", group="formal", season=2020, expected_races=[[MEETING, 1], [MEETING, 2]])
    out = tmp_path / "replay.jsonl"

    def write(*races):
        out.write_text("".join(json.dumps(x) + "\n" for x in races))

    write(race(MEETING, 1), race(MEETING, 2))
    marker = worker.check_output(out, config)
    assert (marker["races"], marker["horses"], marker["engine"], marker["sample"]) == (2, 2, "colab", False)
    for races, error in [
        ((race(MEETING, 1),), "1 missing"),
        ((race(MEETING, 1), race(MEETING, 1)), "repeated"),
        ((race(MEETING, 1), race(MEETING, 2, engine="other")), "stamp changed"),
        ((race(MEETING, 1), race(MEETING, 2), race(MEETING, 3)), "does not belong"),
    ]:
        write(*races)
        with pytest.raises(ValueError, match=error):
            worker.check_output(out, config)
    write(race(MEETING, 2))
    assert worker.check_output(out, config, (MEETING, 2))["sample"]
    with pytest.raises(ValueError, match="missing"):
        worker.check_output(out, config, (MEETING, 1))


def test_worker_ignores_notebook_arguments():
    a = worker.options(["-f", "/root/.local/share/jupyter/runtime/kernel-1.json"])
    assert a.content == Path("/content") and a.sample_race is None
    a = worker.options(["--content", "/tmp/c", "--sample-race", MEETING, "4", "--unknown"])
    assert a.content == Path("/tmp/c") and a.sample_race == [MEETING, "4"]


def test_seasons_follow_runner_keys_and_refuse_a_changed_table(tmp_path):
    tables = tmp_path / "tables"
    tables.mkdir()
    path = tables / "runner_keys.csv.gz"

    def write(rows):
        with gzip.open(path, "wt", newline="") as stream:
            w = csv.DictWriter(stream, ["race", "date", "meeting", "number", "n", "id", "status", "sp"])
            w.writeheader()
            w.writerows(dict(race=1, n=n, id="H", status="1", sp=2.0, date=m[:10], meeting=m, number=k) for m, k, n in rows)
        (tables / "manifest.json").write_text(json.dumps({"sha256": {path.name: mj.r.digest(path)}}))

    write([("2021-08-31_ShaTin", 1, 1), ("2021-08-31_ShaTin", 1, 2), (LATER, 1, 1)])
    assert mj.season_keys(tables) == {2020: [("2021-08-31_ShaTin", 1)], 2021: [(LATER, 1)]}
    assert mj.bounds(2020) == ("2020-09-01", "2021-08-31") and mj.bounds(2023) == ("2023-09-01", "2024-07-31")
    manifest = (tables / "manifest.json").read_text()
    write([(LATER, 2, 1)])
    (tables / "manifest.json").write_text(manifest)
    with pytest.raises(mj.Refused, match="雜湊"):
        mj.season_keys(tables)
    write([("2021-09-05_HappyValley", 1, 1)])
    rows = gzip.decompress(path.read_bytes()).decode().replace("2021-09-05_Happy", "2021-09-06_Happy")
    path.write_bytes(gzip.compress(rows.encode()))
    (tables / "manifest.json").write_text(json.dumps({"sha256": {path.name: mj.r.digest(path)}}))
    with pytest.raises(mj.Refused, match="唔夾"):
        mj.season_keys(tables)


def test_job_arguments_cap_inputs_and_bundle_the_replay_code(tmp_path):
    inputs = [tmp_path / f"f{i}.json" for i in range(19)]
    args = mj.job_args("w.py", inputs, tmp_path / "corpus", "a" * 40, ["x.jsonl", "x.complete.json"], 5400)
    assert len(args["input"]) + len(args["input_dir"]) == 20
    assert (args["gpu"], args["hkjc_static_metadata"], args["holdout_after"]) == ("none", True, "2024-07-31")
    assert args["output"] == ["/content/x.jsonl", "/content/x.complete.json"]
    with pytest.raises(mj.Refused, match="20"):
        mj.job_args("w.py", inputs + [tmp_path / "g.json"], tmp_path / "corpus", "a" * 40, [], 5400)
    assert set(colab_replay.HKJC_REPO_BUNDLE) <= set(mj.BUNDLE)
    assert {worker.PATCH + "/replay.py", worker.PATCH + "/rebuild.py"} <= set(mj.BUNDLE)
    assert worker.FROZEN not in mj.BUNDLE  # 凍結檔有實驗編號，守門會當日期拒收
    path = mj.write_once(tmp_path / "once.json", "a")
    assert mj.write_once(path, "a") == path
    with pytest.raises(mj.Refused, match="已經存在"):
        mj.write_once(path, "b")


def test_collect_streams_seasons_and_refuses_duplicate_marker_and_engine_problems(tmp_path):
    def season(job, keys, engine="colab"):
        config = dict(job_id=job, group="formal", season=2020, expected_races=[list(k) for k in keys])
        replay = tmp_path / f"{job}.jsonl"
        replay.write_text("".join(json.dumps(race(*k, engine=engine)) + "\n" for k in keys))
        marker = tmp_path / f"{job}.complete.json"
        marker.write_text(json.dumps(worker.check_output(replay, config)))
        return replay, marker, config

    a = season("a", [(MEETING, 1), (MEETING, 2)])
    b = season("b", [(LATER, 1)])
    seen, keep, out = set(), {(MEETING, 2): None}, io.BytesIO()
    collect.read_job(*a, "colab", seen, out, keep)
    collect.read_job(*b, "colab", seen, out, keep)
    assert out.getvalue() == a[0].read_bytes() + b[0].read_bytes()
    assert keep[(MEETING, 2)]["number"] == 2 and len(seen) == 3
    with pytest.raises(ValueError, match="重覆"):
        collect.read_job(*a, "colab", seen, io.BytesIO(), {})
    with pytest.raises(ValueError, match="指紋"):
        collect.read_job(*a, "local", set(), io.BytesIO(), {})
    marker = json.loads(a[1].read_text())
    for change in (dict(sample=True), dict(races=1), dict(job_id="b")):
        a[1].write_text(json.dumps(dict(marker, **change)))
        with pytest.raises(ValueError):
            collect.read_job(*a, "colab", set(), io.BytesIO(), {})
    a[1].write_text(json.dumps(marker))
    a[0].write_text(a[0].read_text().replace("60.0", "61.0", 1))
    with pytest.raises(ValueError, match="唔一致"):
        collect.read_job(*a, "colab", set(), io.BytesIO(), {})


def test_compare_allows_only_the_recorded_engine_stamps():
    engine = dict(colab="c", local="l")
    packed, direct = race(MEETING, 1, engine="c"), race(MEETING, 1, engine="l")
    assert check_jobs.compare(packed, direct, engine) == []
    assert any("raw" in d for d in check_jobs.compare(packed, race(MEETING, 1, engine="l", raw=60.0000001), engine))
    assert check_jobs.compare(packed, dict(direct, horses=direct["horses"] * 2), engine)
    assert check_jobs.compare(dict(packed, engine="l"), direct, engine)
    assert check_jobs.compare(packed, dict(direct, pit="other"), engine)
    keys = [[MEETING, i] for i in range(1, 11)]
    picked = check_jobs.pick(keys, 3)
    assert picked == [(MEETING, 2), (MEETING, 6), (MEETING, 9)]
    with pytest.raises(ValueError):
        check_jobs.pick(keys[:2], 3)


def engine_check_fixture(tmp_path, count=24):
    jobs = [dict(id=f"hkclean-{g}-{y}") for g in ("formal", "control") for y in (2020, 2021, 2022, 2023)]
    summary = dict(commit="c" * 40, engine=dict(colab="colab", local="packed"), jobs=jobs)
    samples = []
    for i in range(count):
        job = jobs[i % len(jobs)]
        stored = tmp_path / "direct" / f"{i}.jsonl"
        stored.parent.mkdir(parents=True, exist_ok=True)
        stored.write_text(json.dumps(race(MEETING, i + 1, engine="packed")) + "\n")
        samples.append(dict(job=job["id"], group=job["id"].split("-")[1], season=int(job["id"][-4:]),
                            meeting=MEETING, number=i + 1, direct=str(stored), ok=True))
    report = dict(commit=summary["commit"], engine=summary["engine"], ok=True, samples=samples)
    report_path = tmp_path / "report.json"
    report_path.write_text(json.dumps(report))
    return summary, report, report_path


def rerun_with(tmp_path, engine="now", change=None):
    def rerun(s):
        line = race(s["meeting"], s["number"], engine=engine, raw=61.0 if change == s["number"] else 60.0)
        path = tmp_path / "new" / f"{s['number']}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(line) + "\n")
        return path
    return rerun


def test_engine_receipt_written_only_when_every_sample_matches(tmp_path, monkeypatch):
    import check_engine as ce

    monkeypatch.setattr(ce.r, "OUT", tmp_path)
    summary, report, report_path = engine_check_fixture(tmp_path)
    rows, problems = ce.verify(report, summary, "now", rerun_with(tmp_path))
    assert not problems and len(rows) == 24 and all(x["differences"] == 0 for x in rows)
    path = ce.write_receipt(ce.build_receipt(report_path, summary, "now", rows))
    info = json.loads(path.read_text())
    assert path == tmp_path / "engine-equivalence/now.json"
    assert (info["packed_local"], info["engine"], info["sampled_races"], info["differences"]) == ("packed", "now", 24, 0)
    assert info["report_sha256"] == mj.r.digest(report_path) and len(info["races"]) == 24
    assert ce.write_receipt(ce.build_receipt(report_path, summary, "now", rows)) == path  # 重跑同一結果
    for rerun in (rerun_with(tmp_path, change=5), rerun_with(tmp_path, engine="packed"), lambda s: None):
        rows, problems = ce.verify(report, summary, "later", rerun)
        assert problems
        with pytest.raises(ValueError, match="唔寫收據"):
            ce.write_receipt(ce.build_receipt(report_path, summary, "later", rows))
        assert not (tmp_path / "engine-equivalence/later.json").exists()


def test_engine_receipt_refuses_short_or_foreign_reports(tmp_path):
    import check_engine as ce

    summary, report, _ = engine_check_fixture(tmp_path, count=23)
    with pytest.raises(ValueError, match="抽樣唔夠"):
        ce.verify(report, summary, "now", rerun_with(tmp_path))
    summary, report, _ = engine_check_fixture(tmp_path)
    for change in (dict(ok=False), dict(commit="d" * 40), dict(engine=dict(colab="x", local="packed"))):
        with pytest.raises(ValueError, match="報告"):
            ce.verify(dict(report, **change), summary, "now", rerun_with(tmp_path))
    report["samples"][0]["ok"] = False
    with pytest.raises(ValueError, match="未一致"):
        ce.verify(report, summary, "now", rerun_with(tmp_path))
    report["samples"][0].update(ok=True, number=2)  # 同一場抽兩次
    with pytest.raises(ValueError, match="重覆"):
        ce.verify(report, summary, "now", rerun_with(tmp_path))


def test_horses_leave_the_upload_corpus_and_come_back_byte_for_byte(tmp_path):
    corpus = tmp_path / "pack/corpus"
    horses = corpus / "hk_dev_racing/parsed/horses.jsonl.gz"
    horses.parent.mkdir(parents=True)
    with gzip.open(horses, "wt", encoding="utf-8") as stream:  # 同 colab_replay 打包一樣
        stream.writelines(json.dumps({"id": f"A{i:03d}", "名": "馬"}, ensure_ascii=False) + "\n" for i in range(300))
    (corpus / "other.json").write_text("{}")
    upload = mj.upload_corpus(corpus, tmp_path / "out")
    assert [p.name for p in upload.rglob("*") if p.is_file()] == ["other.json"] and horses.is_file()
    spec, files = mj.stage(horses, *mj.SOURCES["horses"], tmp_path / "staged", limit=2000)
    assert len(files) > 2
    assert worker.materialize(spec, tmp_path / "staged", tmp_path / "content").read_bytes() == horses.read_bytes()
    (upload / "other.json").unlink()
    with pytest.raises(mj.Refused, match="唔止"):
        mj.upload_corpus(corpus, tmp_path / "out")


def test_strip_snapshot_changes_nothing_else_and_can_be_staged(tmp_path):
    src = tmp_path / "horses.jsonl.gz"
    rows = [{"horse_id": f"A{i}", "snapshot": {"到達日期": "05/11/2026"}, "runs": [{"date": "01/01/2022"}]} for i in range(200)]
    with gzip.open(src, "wt", encoding="utf-8") as stream:
        stream.writelines(json.dumps(x, ensure_ascii=False) + "\n" for x in rows)
    dest = mj.strip_snapshot(src, tmp_path / "out/horses.jsonl.gz")
    kept = [json.loads(x) for x in gzip.decompress(dest.read_bytes()).decode().splitlines()]
    assert kept == [{k: v for k, v in x.items() if k != "snapshot"} for x in rows]
    spec, files = mj.stage(dest, *mj.SOURCES["horses"], tmp_path / "staged", limit=2000)
    assert worker.materialize(spec, tmp_path / "staged", tmp_path / "content").read_bytes() == dest.read_bytes()


def test_drop_nonces_removes_only_the_random_code(tmp_path):
    path = tmp_path / "replay/2020-09-09_HappyValley/Race_5_Logic.json"
    path.parent.mkdir(parents=True)
    race = {"horses": {"1": {"_locked": True, "_validation_nonce": "SKEL_a95160919b", "horse_name": "甲"}}}
    for indent in (2, None):  # 真包有 92 個檔係單行
        path.write_text(json.dumps(race, ensure_ascii=False, indent=indent))
        mj.drop_nonces(tmp_path)
        assert json.loads(path.read_text()) == {"horses": {"1": {"_locked": True, "horse_name": "甲"}}}
    path.write_text(json.dumps(race, ensure_ascii=False, separators=(",", ":")))  # 唔係預期格式：寧願停
    with pytest.raises(mj.Refused, match="隨機碼"):
        mj.drop_nonces(tmp_path)
