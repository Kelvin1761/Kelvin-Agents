#!/usr/bin/env python3
"""將資料根入面嘅舊檔原地轉做 APFS 透明壓縮。

點解：2026-11-01 Mac 內置碟淨 4.8GB。prediction snapshot 同場次檔大部分係
JSON／markdown，壓縮後細 ~78%，而 APFS 透明壓縮令路徑、內容、mtime 全部唔變 ——
讀檔嘅 code 一行都唔使改，manifest 嘅 sha256 照對得上。

逐個檔做：aa 去同一 volume 嘅 staging → 核對 sha256 →
os.replace 換入原位（原子操作，冇「檔案暫時唔見咗」嘅空窗）。
會原地寫嘅檔（DB、append log、lock）唔郁；啱啱寫完嘅檔（< --min-age-days）唔郁；
hardlink 唔郁。冇寫入端共鎖：最後檢查同換檔之間仍有競態，
可能覆蓋同時寫入；換檔後檢查只可盡量偵測，唔保證防止資料流失。

  python3 compress_data_root.py ~/WongChoiData               # 真做
  python3 compress_data_root.py ~/WongChoiData --dry-run     # 只數
"""
from __future__ import annotations

import argparse
import fcntl
from datetime import date, datetime, timezone
import hashlib
import json
import os
import platform
import re
import shutil
import stat
import subprocess
import time
import tempfile
from pathlib import Path

UF_COMPRESSED = 0x20  # sys/stat.h；os.stat 冇匯出呢個常數
MIN_BYTES = 16 * 1024
STAGING_NAME = ".compress-staging"
SKIP_SUFFIXES = {".db", ".sqlite", ".sqlite3", ".jsonl", ".log", ".lock", ".pid", ".tmp"}
SKIP_NAME_ENDINGS = ("-wal", "-shm", "-journal")
# TODO: Sportsbet 寫入端共用鎖完成之前，唔可以壓縮其 cache。
SKIP_DIRS = {".git", STAGING_NAME, "__pycache__", ".venv", ".sportsbet_cache"}
# 例外：寫入端會 flock 同名 `.lock` 嘅追加式 JSONL（NBA 市場評估帳，`nba_market_ledger.append_rows`）。
# 壓縮期間揸住同一把鎖，寫入端就唔會喺複製同換檔之間追加（2026-12-12，1.6GB、gzip 約 50 倍）。
LOCKED_JSONL_PARENTS = {("NBA_Market_Eval", "ledger")}


def _locked_jsonl(path: Path) -> bool:
    # 按路徑分流（唔睇 .lock 存唔存在）：鎖檔唔見咗都照用同一路徑開／建鎖，永遠唔會行無鎖換檔（Sol 12-12）。
    return path.suffix.lower() == ".jsonl" and (path.parent.parent.name, path.parent.name) in LOCKED_JSONL_PARENTS


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _eligible(path: Path, st: os.stat_result, cutoff: float, *, locked_append_logs: bool = False) -> bool:
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
        return False
    if st.st_size < MIN_BYTES or st.st_flags & UF_COMPRESSED or st.st_mtime > cutoff:
        return False
    name = path.name
    if _locked_jsonl(path):
        return (locked_append_logs and st.st_mtime <= time.time() - 7 * 86400
                and path.stem != date.today().isoformat())
    return (path.suffix.lower() not in SKIP_SUFFIXES and not name.endswith(SKIP_NAME_ENDINGS)
            and not re.search(r"\.tmp\d+$", name))


def candidates(root: Path, cutoff: float, *, locked_append_logs: bool = False):
    cache = os.environ.get("WC_SB_CACHE")
    cache_path = Path(cache).expanduser().resolve() if cache else None
    for dirpath, dirnames, filenames in os.walk(root):
        if cache_path and Path(dirpath).resolve().is_relative_to(cache_path):
            dirnames[:] = []
            continue
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS
                       and (not cache_path or not (Path(dirpath) / d).resolve().is_relative_to(cache_path))]
        for name in filenames:
            path = Path(dirpath) / name
            try:
                st = path.lstat()
            except OSError:
                continue
            if _eligible(path, st, cutoff, locked_append_logs=locked_append_logs):
                yield path, st


def _aa_copy(path: Path, dest: Path) -> bool:
    """Stream an archive into same-volume extraction; never overwrite source."""
    try:
        with tempfile.TemporaryDirectory(dir=dest) as extracted:
            archive = subprocess.Popen(["aa", "archive", "-d", str(path.parent),
                                        "-include-path", path.name], stdout=subprocess.PIPE,
                                       stderr=subprocess.DEVNULL)
            try:
                result = subprocess.run(["aa", "extract", "-d", extracted, "-afsc-all"],
                                        stdin=archive.stdout, stdout=subprocess.DEVNULL,
                                        stderr=subprocess.DEVNULL)
            finally:
                archive.stdout.close()
            if archive.wait() != 0 or result.returncode != 0:
                return False
            os.replace(Path(extracted) / path.name, dest / "result")
            return True
    except OSError:
        return False


def _xattrs(path: Path) -> dict[str, bytes]:
    names = subprocess.run(["/usr/bin/xattr", str(path)], capture_output=True, check=True).stdout
    return {name: bytes.fromhex(subprocess.run(
        ["/usr/bin/xattr", "-px", name, str(path)], capture_output=True, check=True
    ).stdout.decode("ascii")) for name in names.decode("utf-8").splitlines()}


# `aa extract` 會為新檔寫系統管理嘅 provenance 屬性（記錄邊個程式寫檔，唔影響內容，
# 用戶程式改唔到）。2026-12-11 首次真跑：10,384／20,684 檔因 aa 加咗佢而被放棄；
# 原檔本身已有 provenance 嘅，值（寫檔程式）同 aa 寫嘅唔同，抽樣仍約 3% 失敗。
# 資料檔唔靠佢，所以兩邊都唔比。
SYSTEM_XATTRS = {"com.apple.provenance"}


def _xattrs_match(compressed: Path, source: Path) -> bool:
    new, old = _xattrs(compressed), _xattrs(source)
    for name in SYSTEM_XATTRS:
        new.pop(name, None)
        old.pop(name, None)
    return new == old


def _acl(path: Path) -> bytes:
    output = subprocess.run(["/bin/ls", "-lde", str(path)], capture_output=True, check=True).stdout
    return b"\n".join(output.splitlines()[1:])


def _line_count(path: Path) -> int:
    with path.open("rb") as handle:
        return sum(chunk.count(b"\n") for chunk in iter(lambda: handle.read(1 << 20), b""))


def compress_file(path: Path, before: os.stat_result, staging: Path, *, check_lines: bool = False) -> tuple[str, int]:
    """Verify content and metadata before replacing a still-unchanged source."""
    with tempfile.TemporaryDirectory(dir=staging) as work:
        work = Path(work)
        try:
            if not _aa_copy(path, work):
                return "failed", 0
            tmp = work / "result"
            after = tmp.lstat()
            if not after.st_flags & UF_COMPRESSED:
                return "incompressible", 0
            if (after.st_size != before.st_size or after.st_mtime_ns != before.st_mtime_ns
                    or stat.S_IMODE(after.st_mode) != stat.S_IMODE(before.st_mode)
                    or (after.st_uid, after.st_gid) != (before.st_uid, before.st_gid)
                    or (after.st_flags & ~UF_COMPRESSED) != (before.st_flags & ~UF_COMPRESSED)
                    or _acl(tmp) != _acl(path) or not _xattrs_match(tmp, path)
                    or _sha256(tmp) != _sha256(path)
                    or (check_lines and _line_count(tmp) != _line_count(path))):
                return "failed", 0
            original = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
            try:
                now = path.lstat()
                if (now.st_ino, now.st_size, now.st_mtime_ns, now.st_ctime_ns, now.st_nlink) != (
                    before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns, before.st_nlink):
                    return "changed", 0
                os.replace(tmp, path)
                replaced = path.lstat()
                # APFS 取代時會更新被移除 inode 的 ctime，不能用作換檔後比較。
                old = os.fstat(original)
                if ((replaced.st_dev, replaced.st_ino) != (after.st_dev, after.st_ino)
                        or old.st_mtime_ns != now.st_mtime_ns):
                    return "changed", 0
                return "compressed", after.st_blocks * 512
            finally:
                os.close(original)
        except (OSError, subprocess.CalledProcessError):
            return "failed", 0


def _compress_locked(path: Path, before: os.stat_result, staging: Path) -> tuple[str, int]:
    """揸住寫入端同一把 flock 先壓；鎖住緊（有人寫）就當 changed，下晚再試。"""
    try:
        with path.with_suffix(".lock").open("a+") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return "busy", 0   # 寫入端揸住鎖：下晚再試；唔算「被改寫」
            return compress_file(path, before, staging, check_lines=True)
    except OSError:
        return "failed", 0


def aa_compresses(staging: Path) -> bool:
    """Test actual filesystem compression, not just tool exit status."""
    try:
        with tempfile.TemporaryDirectory(dir=staging) as work:
            work = Path(work)
            src = work / "probe.json"
            src.write_bytes(b'{"probe": "compressible"}\n' * 4096)
            out = work / "out"
            out.mkdir()
            return _aa_copy(src, out) and bool((out / "result").lstat().st_flags & UF_COMPRESSED)
    except OSError:
        return False


def run(root: Path, *, min_age_days: float, time_budget: float, dry_run: bool, locked_append_logs: bool = False) -> dict:
    root = root.expanduser().resolve()
    summary = {"timestamp": datetime.now(timezone.utc).isoformat(), "root": str(root), "dry_run": dry_run, "compressed": 0, "incompressible": 0,
               "changed": 0, "busy": 0, "failed": 0, "bytes_before": 0, "bytes_after": 0, "budget_exhausted": False}
    if platform.system() != "Darwin" or shutil.which("aa") is None:
        summary["skipped"] = "needs macOS aa"
        return summary
    cutoff = time.time() - min_age_days * 86400
    deadline = time.monotonic() + time_budget
    staging = root / STAGING_NAME
    if not dry_run:
        staging.mkdir(exist_ok=True)
        if not aa_compresses(staging):
            shutil.rmtree(staging, ignore_errors=True)
            summary["skipped"] = "aa compression probe failed"
            return summary
    try:
        for path, st in candidates(root, cutoff, locked_append_logs=locked_append_logs):
            if time.monotonic() > deadline:
                summary["budget_exhausted"] = True
                break
            if dry_run:
                summary["compressed"] += 1
                summary["bytes_before"] += st.st_blocks * 512
                continue
            if _locked_jsonl(path):
                outcome, allocated = _compress_locked(path, st, staging)
            else:
                outcome, allocated = compress_file(path, st, staging)
            summary[outcome] += 1
            if outcome == "compressed":
                summary["bytes_before"] += st.st_blocks * 512
                summary["bytes_after"] += allocated
    finally:
        if not dry_run:
            shutil.rmtree(staging, ignore_errors=True)
    if dry_run:
        summary["eligible_gib"] = round(summary["bytes_before"] / 2**30, 2)
    else:
        summary["saved_gib"] = round((summary["bytes_before"] - summary["bytes_after"]) / 2**30, 2)
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("root", type=Path, nargs="+")
    parser.add_argument("--min-age-days", type=float, default=7)
    parser.add_argument("--time-budget", type=float, default=1800, help="秒；夠鐘就停，下次續做")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--locked-append-logs", action="store_true", help="opt in to NBA ledger files under the writer lock")
    args = parser.parse_args()
    failed = False
    for root in args.root:
        if not root.expanduser().is_dir():
            print(json.dumps({"timestamp": datetime.now(timezone.utc).isoformat(), "root": str(root.expanduser().resolve()), "skipped": "missing"}))
            continue
        resolved = str(root.expanduser().resolve())
        print(json.dumps({"timestamp": datetime.now(timezone.utc).isoformat(), "root": resolved,
                          "skipped": "run started but did not finish"}), flush=True)
        try:
            summary = run(root, min_age_days=args.min_age_days, time_budget=args.time_budget, dry_run=args.dry_run, locked_append_logs=args.locked_append_logs)
        except OSError as exc:
            summary = {"timestamp": datetime.now(timezone.utc).isoformat(), "root": resolved,
                       "failed": str(exc)}
        print(json.dumps(summary, ensure_ascii=False), flush=True)
        failed |= bool(summary.get("failed") or summary.get("skipped"))
    return int(failed)



if __name__ == "__main__":
    raise SystemExit(main())
