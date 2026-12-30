"""Package the formal and --pit-only-control replays as eight Colab CPU queue jobs (four seasons each).

Reuses colab_replay's pack gate, colab_job's bundle builder and colab_queue.validate_job; it never
enqueues, uploads or opens Colab. Any refusal names the file and the reason and exits 2.
Reads every source once, streaming; nothing loads four seasons of replay output.
"""

import argparse
import csv
import datetime as dt
import gzip
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zlib
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import rebuild as r  # noqa: E402  (also puts the HKJC script folders on sys.path)
import replay_worker as worker  # noqa: E402
import replay  # noqa: E402

sys.path.insert(0, str(r.REPO / ".agents/scripts"))
import colab_job  # noqa: E402
import colab_replay  # noqa: E402

OUT = r.OUT / "replay-jobs"
GROUPS = {"formal": "正式組", "control": "PIT 對照組"}
TIMEOUT = 5400  # 90 分鐘
# 12-23 實跑：同一批四季 3,323 場 CPU 82 分鐘（≈1.5 秒／場連開機）。replay.py 每場多抄檔同核賽果，加三成；
# 開機、上載 corpus、解壓、讀 PIT 另計 15 分鐘。係估計，唔係實測。
SETUP_MIN, SEC_PER_RACE = 15, 1.5 * 1.3
_HK = ".agents/skills/hkjc_racing/"
_SW = ".agents/skills/shared_wong_choi/"
EXTRA_BUNDLE = (
    worker.PATCH + "/replay.py",
    worker.PATCH + "/rebuild.py",
    worker.PATCH + "/replay_worker.py",
    _HK + "hkjc_daily_auto/hkjc_tabicl_features.py",
    _HK + "hkjc_daily_auto/hkjc_tabicl_paper.py",
    _HK + "hkjc_race_extractor/scripts/hkjc_pit_sections_build.py",
    _HK + "hkjc_reflector/scripts/hkjc_history_replay_build.py",
    # learning_racing_time 係 replay 用嘅；其餘係 shared_wong_choi/__init__.py import 時一定要有嘅。
    *(
        _SW + name + ".py"
        for name in (
            "__init__", "contracts", "control", "registry", "adapters", "command_adapter", "process_runner",
            "run_log", "au_adapter", "hkjc_adapter", "nba_adapter", "tennis_adapter", "schedule_policy",
            "operational", "runtime_launchd", "learning_racing_time",
        )
    ),
)
BUNDLE = (*colab_replay.HKJC_REPO_BUNDLE, *EXTRA_BUNDLE)
# (upload name, path replay.py reads under work/)
SOURCES = {
    "base": ("base.jsonl", "base.jsonl"),
    "market": ("market_complete.json", "history/market_complete.json"),
    "pit_clean": ("pit_clean.csv.gz", "history/pit_rows_dev.csv.gz"),
    "pit_original": ("pit_original.csv.gz", "original/pit_rows_dev.csv.gz"),
    "run_style": ("run_style_complete.json", "auxiliary/run_style_complete.json"),
    # 解壓後 26MB，超過隊列文字掃描上限：由 corpus 抽出嚟拆件，worker 放返原位（路徑由 content 計）。
    "horses": ("horses.jsonl.gz", "corpus/hk_dev_racing/parsed/horses.jsonl.gz"),
}


class Refused(ValueError):
    """A gate refused an input; the coordinator decides what happens next."""


def source_paths(corpus):
    return dict(
        horses=corpus / "hk_dev_racing/parsed/horses.jsonl.gz",
        base=r.ROOT / "results/base.jsonl",
        market=r.OUT / "history/market_complete.json",
        pit_clean=r.OUT / "history/pit_rows_dev.csv.gz",
        pit_original=r.DATA / "pit_rows_dev.csv.gz",
        run_style=r.OUT / "auxiliary/run_style_complete.json",
    )


def text_size(path):
    """Bytes the queue's sensitive scan reads (decompressed for .gz)."""
    if not path.name.endswith(".gz"):
        return path.stat().st_size
    with gzip.open(path, "rb") as stream:
        return sum(len(b) for b in iter(lambda: stream.read(1 << 20), b""))


def gzip_level(src):
    """Header and zlib level that rebuild `src` byte for byte, so Colab can restore it from text parts."""
    with src.open("rb") as stream:
        head = stream.read(1 << 16)
        header = head[: worker.gzip_header(head)]
        stream.seek(len(header))
        z, tail = zlib.decompressobj(-zlib.MAX_WBITS), b""
        for block in iter(lambda: stream.read(1 << 20), b""):
            if z.eof:
                tail += block
            else:
                z.decompress(block)
    if not z.eof or len(z.unused_data + tail) != 8:
        raise Refused(f"{src}: 唔係單一 gzip member，冇法由文字分件還原")
    want = bytes.fromhex(r.digest(src))
    hint = {2: 9, 4: 1}.get(head[8], 6)
    for level in dict.fromkeys([hint, *range(10)]):
        sink = worker.Hashing()
        with gzip.open(src, "rb") as text:
            worker.deflate(iter(lambda: text.read(1 << 20), b""), header, level, sink)
        if sink.sha.digest() == want:
            return header, level
    raise Refused(f"{src}: 用 zlib 重壓唔返同一個檔，Colab 冇法還原原檔雜湊（replay.py 會記錯 PIT 指紋）")


def stage(src, name, target, dest, limit=None):
    """Upload copy of one replay input, split into ≤limit text parts if needed, proven by the worker's rebuild."""
    limit = limit or worker.LIMIT
    src = Path(src)
    spec = dict(target=target, sha256=worker.b32(bytes.fromhex(r.digest(src))), name=None, parts=None)
    spec.update(repeat_header=False, gzip=None)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        build = Path(tmp) / dest.name
        build.mkdir()
        if text_size(src) <= limit:
            spec["name"] = name
            shutil.copyfile(src, build / name)
        else:
            if src.name.endswith((".csv.gz", ".jsonl.gz")):
                header, level = gzip_level(src)
                csv = src.name.endswith(".csv.gz")
                spec.update(repeat_header=csv, gzip=dict(header=worker.b32(header), level=level))
                opener, ext = gzip.open, ".csv" if csv else ".jsonl"
            elif src.suffix == ".jsonl":
                opener, ext = open, ".jsonl"
            else:
                raise Refused(f"{src}: 解壓後超過 {limit} bytes，又唔係逐行格式（.jsonl／.csv.gz），拆唔到")
            parts, out, used = [], None, 0
            with opener(src, "rb") as stream:
                head = stream.readline() if spec["repeat_header"] else b""
                for line in stream:
                    if len(head) + len(line) > limit:
                        raise Refused(f"{src}: 單一行超過 {limit} bytes")
                    if out is None or used + len(line) > limit:
                        if out:
                            out.close()
                        parts.append(f"{name.split('.')[0]}.part{len(parts):02d}{ext}")
                        out = (build / parts[-1]).open("xb")
                        out.write(head)
                        used = len(head)
                    out.write(line)
                    used += len(line)
            if out is None:
                raise Refused(f"{src}: 冇資料行")
            out.close()
            spec["parts"] = parts
        # Exactly what Colab does: rebuild from the staged files and compare with the source digest.
        with tempfile.TemporaryDirectory(dir=tmp) as check:
            worker.materialize(spec, build, Path(check))
        r.publish_dir(build, dest)
    files = [dest / spec["name"]] if spec["parts"] is None else [dest / p for p in spec["parts"]]
    return spec, files


def season_keys(tables):
    """Races per contract season, from the same runner_keys table assemble.py checks coverage against."""
    from hkjc_replay_compare_v5 import season

    manifest = json.loads((tables / "manifest.json").read_text())
    path = tables / "runner_keys.csv.gz"
    if r.digest(path) != manifest["sha256"][path.name]:
        raise Refused(f"{path}: 雜湊同 tables/manifest.json 唔一致")
    seasons, seen = defaultdict(list), set()
    with gzip.open(path, "rt", newline="") as stream:
        for row in csv.DictReader(stream):
            day = r.dev(row["date"])
            key = (row["meeting"], int(row["number"]))
            if row["meeting"][:10] != day:
                raise Refused(f"{path}: {key} 日期同場次唔夾")
            if key not in seen:
                seen.add(key)
                seasons[season(day)].append(key)
    return dict(sorted(seasons.items()))


def bounds(year):
    return max(f"{year}-09-01", r.START), min(f"{year + 1}-08-31", r.END)


def pack_gate(corpus):
    """colab_replay's own checks on the already verified pack: manifest window, per-file holdout scan, tables."""
    manifest = json.loads((corpus.parent / "manifest.json").read_text())
    window = (manifest.get("platform"), manifest.get("dev_start"), manifest.get("dev_end"), manifest.get("holdout_start"))
    if manifest.get("schema") != "wc-colab-replay-pack/v1" or window != (
        "hkjc", r.START, r.END, colab_replay.HKJC_HOLDOUT_START
    ):
        raise Refused(f"{corpus.parent / 'manifest.json'}: 唔係 HKJC dev 包（{window}）")
    if Path(manifest["corpus_dir"]).resolve() != corpus.resolve() or corpus.name != "corpus":
        raise Refused(f"{corpus}: 同 manifest 嘅 corpus_dir 唔一致")
    dates = set(json.loads(Path(manifest["dev_dates_file"]).read_text()))
    checked = colab_replay.verify_pack_no_holdout(
        corpus, manifest["holdout_start"], meeting_parent=corpus / "replay", allowed_meeting_dates=dates
    )
    hk = corpus / "hk_dev_racing"
    needed = [hk / "HKJC_Sections" / n for n in (*colab_replay.HKJC_DATED_TABLES, "pit_sections.json")]
    absent = [str(p) for p in needed + [hk / "parsed/horses.jsonl.gz"] if not p.is_file()]
    if absent:
        raise Refused("HKJC 包唔齊：" + "、".join(absent))
    return manifest, checked


def strip_snapshot(src, dest):
    """Horse histories without `snapshot`: page-day status dated after dev that the replay never reads."""
    import io

    raw = io.BytesIO()
    with gzip.open(src, "rt", encoding="utf-8") as rows, gzip.GzipFile(fileobj=raw, mode="wb", filename="", mtime=0) as out:
        for line in rows:
            row = json.loads(line)
            row.pop("snapshot", None)
            out.write((json.dumps(row, ensure_ascii=False) + "\n").encode())
        out.flush()  # worker 重壓時收檔前一樣 flush 一次
    return write_once(dest, raw.getvalue())


NONCE = re.compile(rb'\s*"_validation_nonce": "\w*",')  # 多行同單行兩種寫法


def drop_nonces(root):
    """Remove the random skeleton nonce: nothing reads it and the gate reads 8-digit runs in its hex as dates."""
    for path in root.glob("replay/*/Race_*_Logic.json"):
        data = path.read_bytes()
        clean = NONCE.sub(b"", data)
        want = json.loads(data)
        for horse in (want.get("horses") or {}).values():
            horse.pop("_validation_nonce", None)
        if b"_validation_nonce" in clean or json.loads(clean) != want:
            raise Refused(f"{path}: 剷走隨機碼之後內容唔一致")
        path.write_bytes(clean)


def upload_corpus(corpus, out):
    """Copy of the verified pack minus the horses file (sent in scanned parts) and the random nonces."""
    dest = out / "upload/corpus"
    names = lambda root: {str(p.relative_to(root)) for p in root.rglob("*") if p.is_file()}  # noqa: E731
    skip = "hk_dev_racing/parsed/horses.jsonl.gz"
    if not dest.exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:  # 未做完唔會留低半份
            copy = Path(tmp) / "corpus"
            subprocess.run(["cp", "-cR", str(corpus), str(copy)], check=True)
            (copy / skip).unlink()
            drop_nonces(copy)
            copy.rename(dest)
    if names(dest) != names(corpus) - {skip}:
        raise Refused(f"{dest}: 同原包差嘅唔止馬匹往績檔")
    return dest


def _blob(data):
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def _extract(archive, dest):
    with tarfile.open(archive, "r:gz") as tar:
        try:
            tar.extractall(dest, filter="data")
        except TypeError:  # Python < 3.12 冇 filter；成員已經過 check_tar（冇絕對路徑、..、連結）
            tar.extractall(dest)


def bundle_gate(commit, dest):
    """Build the exact queue bundle, prove it differs from the commit only by the sanitizer, record fingerprints."""
    import engine_fingerprint

    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise Refused("--repo-commit 要 40 位 commit SHA")
    drift = colab_job.git(r.REPO, "diff", "--name-only", commit, "--", *BUNDLE).decode().splitlines()
    drift += colab_job.git(r.REPO, "ls-files", "--others", "--exclude-standard", "--", *BUNDLE).decode().splitlines()
    if drift:
        raise Refused(f"工作區同 {commit[:12]} 唔同（{'、'.join(drift[:10])}）：Colab 行 commit 版，本機行工作區版")
    listing = colab_job.git(r.REPO, "ls-tree", "-r", "-z", commit, "--", *BUNDLE).decode().split("\0")
    blobs = {path: meta.split()[2] for meta, path in (x.split("\t", 1) for x in listing if x)}
    dest.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest) as tmp:
        archive, sanitized = Path(tmp) / "repo.tar.gz", []
        colab_job.build_bundle(r.REPO, BUNDLE, archive, False, commit, hkjc_static_metadata=True, sanitized=sanitized)
        colab_job.check_tar(
            archive, colab_job.BUNDLE_MAX, dt.date.fromisoformat(r.END),
            hkjc_static_metadata=True, scan_all_values=True, strict_formats=True,
        )
        tree = Path(tmp) / "repo"
        _extract(archive, tree)
        files = {p.relative_to(tree).as_posix(): _blob(p.read_bytes()) for p in tree.rglob("*") if p.is_file()}
        changed = sorted(k for k in files.keys() & blobs.keys() if blobs[k] != files[k])
        missing, extra = sorted(blobs.keys() - files.keys()), sorted(files.keys() - blobs.keys())
        if missing or extra or changed != sorted(c["path"] for c in sanitized):
            raise Refused(
                f"上傳封包同 commit 嘅分別唔止清理器列明嘅註解欄：改 {changed[:10]}、少 {missing[:10]}、多 {extra[:10]}"
            )
        engine = dict(colab=engine_fingerprint.local(tree), local=engine_fingerprint.local())
        r.publish_dir(tree, dest / "repo")
    return engine, sanitized


def job_args(script, inputs, corpus, commit, outputs, timeout):
    if len(inputs) + 1 > 20:  # 連 corpus 資料夾計
        raise Refused(f"一張單 {len(inputs) + 1} 個輸入，超過 20 個")
    return dict(
        script=str(script),
        input=[str(p) for p in inputs],
        input_dir=[str(corpus)],
        repo_bundle=list(BUNDLE),
        repo_commit=commit,
        holdout_after=r.END,
        hkjc_static_metadata=True,
        output=["/content/" + name for name in outputs],
        gpu="none",
        timeout=timeout,
    )


def write_once(path, data):
    data = data.encode() if isinstance(data, str) else data
    if path.exists():
        if path.read_bytes() != data:
            raise Refused(f"{path} 已經存在而內容唔同；要重打就先人手移走成個 replay-jobs 目錄")
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return path


def make(a):
    import colab_queue

    out, corpus = a.out, a.corpus.absolute()
    manifest, checked = pack_gate(corpus)
    print("pack gate", checked, "files", flush=True)
    engine, sanitized = bundle_gate(a.repo_commit, out / "bundle" / a.repo_commit)
    print("bundle", engine, "sanitized", [c["path"] for c in sanitized], flush=True)
    seasons = season_keys(r.OUT / "tables")
    if list(seasons) != [2020, 2021, 2022, 2023]:
        raise Refused(f"dev 季數唔係四季：{list(seasons)}")
    columns = json.loads(r.FROZEN.read_text())["training_columns"]
    sources = source_paths(corpus)
    sources["horses"] = strip_snapshot(sources["horses"], out / "derived/horses.jsonl.gz")
    upload = upload_corpus(corpus, out)
    specs, files = {}, {}
    for key, src in sources.items():
        specs[key], files[key] = stage(src, *SOURCES[key], out / "inputs" / key)
        print("staged", key, [p.name for p in files[key]], flush=True)
    reduced = {k: manifest[k] for k in ("platform", "dev_start", "dev_end")}
    reduced = write_once(out / "inputs/manifest/manifest.json", json.dumps(reduced, sort_keys=True) + "\n")
    script = write_once(out / "replay_worker.py", (HERE / "replay_worker.py").read_bytes())
    if colab_job.git(r.REPO, "show", f"{a.repo_commit}:{worker.PATCH}/replay_worker.py") != script.read_bytes():
        raise Refused("replay_worker.py 同 commit 版本唔同")
    colab_job.scan_sensitive_file(script)
    cutoff = dt.date.fromisoformat(r.END)
    for path in [reduced, *(p for fs in files.values() for p in fs)]:
        colab_replay.verify_file_no_holdout(path, manifest["holdout_start"])
        if text_size(path) > worker.LIMIT:
            raise Refused(f"{path}: 解壓後超過 10MB")
        colab_job.validate_queue_member(path, cutoff, scan_all_values=True)
    est_cu = round((a.timeout + 600) / 3600 * colab_queue.RATES["none"], 3)
    jobs = []
    for group, label in GROUPS.items():
        pit = "pit_clean" if group == "formal" else "pit_original"
        keys_used = ["base", "market", "horses", pit] + (["run_style"] if group == "formal" else [])
        for year, keys in seasons.items():
            ident = f"hkclean-{group}-{year}"
            since, until = bounds(year)
            config = dict(
                schema=worker.SCHEMA,
                job_id=ident,
                group=group,
                season=year,
                since=since,
                until=until,
                replay_output=f"replay-{group}-{year}.jsonl",
                complete_output=f"replay-{group}-{year}.complete.json",
                expected_races=[list(k) for k in keys],
                training_columns=columns,
                files={k: specs[k] for k in keys_used},
            )
            job_dir = out / ident
            config_path = write_once(job_dir / worker.JOB, json.dumps(config, ensure_ascii=False, indent=1))
            colab_job.validate_queue_member(config_path, cutoff, scan_all_values=True)
            inputs = [config_path, reduced, *(p for k in keys_used for p in files[k])]
            names = [p.name for p in inputs]
            if len(names) != len(set(names)):
                raise Refused(f"{ident}: 上傳檔名重複")
            args = job_args(script, inputs, upload, a.repo_commit, [config["replay_output"], config["complete_output"]], a.timeout)
            title = f"EXP-20261229-08 香港乾淨回放 {label} {year}/{(year + 1) % 100:02d}"
            cwd = Path.cwd()
            try:
                os.chdir(r.REPO)  # validate_job 用 cwd 搵 git repo
                colab_queue.validate_job(args, title, 0, est_cu, 2, scan_directories=not jobs)
            finally:
                os.chdir(cwd)
            job_path = write_once(job_dir / "job.json", json.dumps(args, ensure_ascii=False, indent=1) + "\n")
            minutes = round(SETUP_MIN + len(keys) * SEC_PER_RACE / 60)
            add = ["python3", ".agents/scripts/colab_queue.py", "add", "--job-json", str(job_path)]
            add += ["--title", title, "--est-cu", str(est_cu), "--id", ident]
            jobs.append(
                dict(
                    id=ident, group=group, season=year, since=since, until=until, races=len(keys),
                    est_minutes=minutes, est_cu=est_cu, timeout=a.timeout, title=title,
                    job_json=str(job_path), config=str(config_path), outputs=args["output"],
                    inputs=[dict(path=str(p), sha256=r.digest(p), bytes=p.stat().st_size) for p in inputs],
                    enqueue="cd " + shlex.quote(str(r.REPO)) + " && " + shlex.join(add),
                )
            )
            print(ident, len(keys), "races, about", minutes, "min", flush=True)
    summary = dict(
        schema="hkclean-replay-jobs/v1",
        commit=a.repo_commit,
        engine=engine,
        sanitized=sanitized,
        corpus=str(corpus),
        upload_corpus=str(upload),
        pack_files_checked=checked,
        script=dict(path=str(script), sha256=r.digest(script)),
        sources={k: dict(path=str(p), sha256=r.digest(p)) for k, p in sources.items()},
        bundle=list(BUNDLE),
        jobs=jobs,
    )
    write_once(out / "jobs.json", json.dumps(summary, ensure_ascii=False, indent=1, sort_keys=True) + "\n")
    return summary


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--repo-commit", required=True, help="commit containing every bundled file (non-main WIP commit)")
    p.add_argument("--corpus", type=Path, default=r.PACK.parent)
    p.add_argument("--out", type=Path, default=OUT)
    p.add_argument("--timeout", type=int, default=TIMEOUT)
    a = p.parse_args()
    if not r.ARCHIVE.parent.is_mount():
        raise RuntimeError("external archive is offline")
    try:
        summary = make(a)
    except Refused as exc:
        print("⛔ 守門拒收，停低交總指揮：", exc, file=sys.stderr)
        return 2
    for job in summary["jobs"]:
        print(job["enqueue"])
    if summary["engine"]["colab"] != summary["engine"]["local"]:
        print(
            f"⚠️ 上傳清理改咗計指紋嘅資源檔（{[c['path'] for c in summary['sanitized']]}），Colab 指紋 "
            f"{summary['engine']['colab']} ≠ 本機 {summary['engine']['local']}：collect.py 須先核對抽樣，合格先交等值證據畀 assemble.py。",
            file=sys.stderr,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
