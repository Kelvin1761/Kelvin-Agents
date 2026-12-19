#!/usr/bin/env python3
"""Wong Choi 異地加密備份（系統升級第 2 項，2026-11-25）。

點解：GitHub 只有 code。賽前快照、BSP 記錄、ROI 帳、網球帳全部只喺部 Mac 同屋企個外置碟，
屋企出事 = 全部冇咗，而且好多來源（Sportsbet 只留 ~11 日）冇得重抓。

做法：
  * 資料分「組」（頂層資料夾；大過 GROUP_SPLIT_BYTES 嘅再按子資料夾名頭 7 個字 —— 通常係 YYYY-MM —— 分）。
  * 每組 fingerprint = (相對路徑, 大細, mtime) 排序後 sha256。同上一代一樣就重用上一代嘅 object，唔重新上傳。
  * 變咗嘅組：tar → zstd → openssl AES-256-CBC（PBKDF2 20 萬次，鑰匙檔）→ 切 PART_BYTES 一舊 → 上傳。
  * 每代一份 manifest（記每組嘅 object、sha256、檔案清單），本身都加密上傳；保留最近 KEEP_GENERATIONS 代。
  * `drill` = 還原演練：隨機揀組，下載、核 sha256、解密、解壓，對返來源檔案大細同內容。

後端：`local:<資料夾>`（測試／第二隻碟）、`rclone:<remote>:<資料夾>`（例 `rclone:gdrive:WongChoiBackup` —— Google Drive
經 API，**唔經** `~/Library/CloudStorage`，launchd 唔會卡死；Kelvin 2026-11-25 揀做主異地備份）、或 `r2:<bucket>`。
設定：`~/.wongchoi_offsite.json` {"backend": "...", "key_file": "~/.wongchoi_offsite.key"}。
⚠️ 鑰匙一定要另外抄一份去密碼管理器 —— 部 Mac 冇咗而鑰匙得一份 = 個備份解唔返。

    python3 offsite_backup.py init --backend r2:wongchoi-offsite     # 開鑰匙＋設定（唔會自己開 bucket）
    python3 offsite_backup.py run [--dry-run]
    python3 offsite_backup.py drill [--groups 3]
    python3 offsite_backup.py restore --dest <空資料夾> [--group <組名>] [--generation G]   # 新機都用得：只要 backend＋鑰匙
    python3 offsite_backup.py status

安全（Sol 覆核 2026-11-25）：
  * 任何一個來源唔存在（例如外置碟冇插）→ 成次 run 停，唔寫新一代 —— 否則嗰啲組會喺新 manifest 消失，
    7 代之後佢哋嘅遠端副本就會被保留規則刪走。
  * `flock` 鎖：兩個 run 唔可以同時跑（同時清理會刪咗對方仲用緊嘅 object）。
  * 每代上傳 `manifests/LATEST`（明文代號），還原／演練由遠端讀，唔靠本機 state —— 部 Mac 冇咗都還原到。
  * 分段 sha256 記喺加密 manifest 入面，下載後先核對先解密（CBC 本身冇驗證，靠呢個）。
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import random
import secrets
import shlex
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager, ExitStack
from datetime import datetime, timezone
from pathlib import Path

HOME = Path.home()
REPO = Path(__file__).resolve().parents[2]
CONFIG = Path(os.environ.get("WC_OFFSITE_CONFIG", HOME / ".wongchoi_offsite.json"))
STATE = Path(os.environ.get("WC_OFFSITE_STATE",
                            HOME / "WongChoiData" / "WongChoiControl" / "offsite_backup_state.json"))
ARCHIVE = Path("/Volumes/Kelvin Hardisk 1/WongChoi-Archive")
SCRATCH = ARCHIVE / "scratch" / "offsite-backup"
PART_BYTES = 128 * 1024 * 1024          # 細舊 = 一舊慢或者卡住只輸少少（wrangler r2 上限 ~300MB）
# 每舊上傳 timeout = 底 + size / 最低速度（家用上行保守 200KB/s）：128MB ≈ 840+600 秒，卡死 20 分鐘內就重試，
# 唔會再似之前成個鐘先死（固定 3600 秒）。上限仲係 1 個鐘。
MIN_UPLOAD_BPS = 200 * 1024
TIMEOUT_BASE_S = 600
TIMEOUT_CAP_S = 3600


def upload_timeout(size_bytes: int) -> int:
    return int(min(TIMEOUT_CAP_S, TIMEOUT_BASE_S + size_bytes / MIN_UPLOAD_BPS))
GROUP_SPLIT_BYTES = 1024 ** 3
KEEP_GENERATIONS = 7
PBKDF2_ITER = 200_000
STALE_HOURS = 30                        # 健康檢查：超過呢個鐘數冇成功 = 警號

# (組名前綴, 來源)。外置碟獨有嘅嘢都要包：佢同部 Mac 喺同一間屋。
SOURCES = [
    ("data", HOME / "WongChoiData"),
    ("betfair-log", ARCHIVE / "betfair-market-log"),
    ("pred-snapshots", ARCHIVE / "prediction-snapshots"),
    # Google Drive 退役（2026-11-21）之後，舊 Drive 資料**只有**呢份（外置碟）；唔變，上傳一次之後每代重用
    ("gdrive-export", ARCHIVE / "gdrive-export-20261121"),
    # Kelvin 2026-11-25「whole wong choi system should be backed up in google drive」：外置碟獨有嘅研究語料都包
    ("hkjc-history", ARCHIVE / "hkjc-history"),
    ("archive-tennis", ARCHIVE / "tennis"),
]

# 系統狀態（git 冇、換機要嘅嘢）。(標籤, 基礎路徑, glob 列表)。每次 run 用 copy2（保留 mtime）抄去暫存再打包，
# 冇變就重用上一代。`place` 會按 `_manifest.json` 放返原位（新機用戶名唔同都得：/Users/<舊> → $HOME）。
# ⚠️ 加密鑰匙（~/.wongchoi_offsite.key）**唔包** —— 包咗就冇意義；Kelvin 要另外存（Apple「密碼」app）。
SCHEDULER = Path("/Users/imac/wongchoi-scheduler")
PRIMARY_REPO = REPO if REPO.name == "Antigravity-repo" else Path.home() / "Antigravity-repo"
# work/：只要頂層狀態檔（forward 狀態、追蹤 state）；work/progressive/ 同 merge-*.json 係發佈暫存（3GB，會重砌）
_STATE_GLOBS = [".agents/skills/*/*/state/**/*", ".agents/skills/*/*/work/*.json", ".agents/skills/*/*/work/*.jsonl",
                ".wongchoi_*root",
                "tennis-wong-choi/.env", "tennis-wong-choi/data/runtime/**/*", "tennis-wong-choi/data/logs/*.json",
                ".agents/skills/au_racing/.sb_horse_index.json"]
SYSTEM_ITEMS = [
    ("home", HOME, [".wongchoi_au_data_root", ".wongchoi_betfair.env", ".wongchoi_betfair_session.json",
                    ".wongchoi_notify.env", ".wongchoi_tennis_db", ".wongchoi_offsite.json"]),
    ("launchagents", HOME / "Library" / "LaunchAgents", ["com.antigravity.*.plist"]),
    ("paused-launchd", HOME / "WongChoiData" / "WongChoiControl" / "paused-launchd", ["*.plist"]),
    ("wrangler", HOME / "Library" / "Preferences" / ".wrangler", ["config/*.toml"]),
    ("rclone", HOME / ".config" / "rclone", ["rclone.conf"]),
    ("claude-memory", HOME / ".claude" / "projects" / "-Users-imac-Antigravity-repo" / "memory", ["*.md"]),
    ("scheduler-state", SCHEDULER, _STATE_GLOBS),
    ("repo-state", PRIMARY_REPO, _STATE_GLOBS),
]
SYSTEM_MAX_FILE = 200 * 1024 * 1024     # 大過呢個（例如網球 DB）另外處理
SYSTEM_MAX_STAGE = 1024 ** 3 - 1
LOCAL_RESERVE = 10 * 1024 ** 3
LOCAL_PRIVATE_TMP = Path('/private/tmp')
LOCAL_DEVICE_ANCHOR = Path('/System/Volumes/Data')
EXTERNAL_VOLUME = Path('/Volumes/Kelvin Hardisk 1')


def stage_system(work: Path, items=None, *, max_bytes: int | None = None) -> Path | None:
    """將系統狀態抄去 work/system/<標籤>/...，寫 `_manifest.json`。→ 暫存根目錄（冇嘢就 None）。"""
    items = SYSTEM_ITEMS if items is None else items
    root = work / "system"
    manifest = {"home": str(HOME), "items": {}}
    copied = 0
    copied_bytes = 0
    for label, base, globs in items:
        if not base.is_dir():
            continue
        seen = set()
        for pattern in globs:
            for src in sorted(base.glob(pattern)):
                if not src.is_file() or src.is_symlink() or src in seen:
                    continue
                if src.stat().st_size > SYSTEM_MAX_FILE or src.name.endswith(SKIP_SUFFIXES) or src.name in SKIP_NAMES:
                    continue
                if "__pycache__" in src.parts or "worktrees" in src.parts or src.name.startswith("merge-"):
                    continue
                seen.add(src)
                dst = root / label / src.relative_to(base)
                dst.parent.mkdir(parents=True, exist_ok=True)
                if max_bytes is None:
                    shutil.copy2(src, dst)
                else:
                    copied_bytes += _copy_system_bounded(src, dst, max_bytes - copied_bytes)
                copied += 1
        if seen:
            manifest["items"][label] = str(base)
    if not copied:
        return None
    manifest_text = json.dumps(manifest, ensure_ascii=False, indent=1)
    if max_bytes is not None and copied_bytes + len(manifest_text.encode('utf-8')) > max_bytes:
        raise BackupError('系統暫存超出本機安全上限')
    if max_bytes is not None and shutil.disk_usage(root).free - len(manifest_text.encode('utf-8')) < LOCAL_RESERVE:
        raise BackupError('本機系統暫存空間不足')
    (root / "_manifest.json").write_text(manifest_text, encoding="utf-8")
    os.utime(root / "_manifest.json", (0, 0))     # 固定 mtime：內容唔變就唔令成組重傳
    return root


def _copy_system_bounded(src: Path, dst: Path, remaining: int) -> int:
    """Copy no more than the remaining local-only budget, rejecting races."""
    fd = os.open(src, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode) or before.st_size > remaining:
            raise BackupError('系統暫存超出本機安全上限或來源無效')
        total = 0
        with os.fdopen(fd, 'rb', closefd=False) as reader, dst.open('xb') as writer:
            while True:
                chunk = reader.read(min(1024 * 1024, remaining - total + 1))
                if not chunk:
                    break
                total += len(chunk)
                if total > remaining:
                    raise BackupError('系統暫存超出本機安全上限')
                if shutil.disk_usage(dst.parent).free - len(chunk) < LOCAL_RESERVE:
                    raise BackupError('本機系統暫存空間不足')
                writer.write(chunk)
        after = os.fstat(fd)
        current = os.stat(src, follow_symlinks=False)
        identity = lambda x: (x.st_dev, x.st_ino, x.st_size, x.st_mtime_ns, x.st_ctime_ns)
        if total != before.st_size or identity(before) != identity(after) or identity(after) != identity(current):
            raise BackupError('系統暫存來源在複製期間改變')
        shutil.copystat(src, dst, follow_symlinks=False)
        return total
    finally:
        os.close(fd)


def place_system(restored: Path, *, overwrite: bool = False, dry_run: bool = False) -> dict:
    """`restore` 出嚟嘅 `system/` → 放返原位。舊 home（/Users/<舊>）會換做而家嘅 $HOME。預設唔覆蓋現有檔。"""
    root = restored / "system" if (restored / "system" / "_manifest.json").exists() else restored
    manifest = json.loads((root / "_manifest.json").read_text(encoding="utf-8"))
    old_home = manifest.get("home") or ""
    placed, skipped = [], []
    for label, base in manifest["items"].items():
        target_base = Path(str(base).replace(old_home, str(HOME), 1) if old_home else base)
        for src in sorted((root / label).rglob("*")):
            if not src.is_file():
                continue
            dst = target_base / src.relative_to(root / label)
            if dst.exists() and not overwrite:
                skipped.append(str(dst))
                continue
            if not dry_run:
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
                if label in ("home", "wrangler", "rclone"):
                    os.chmod(dst, 0o600)
            placed.append(str(dst))
    return {"placed": len(placed), "skipped_existing": len(skipped), "dry_run": dry_run,
            "placed_files": placed[:50], "skipped_files": skipped[:50]}
TENNIS_DB_POINTER = HOME / ".wongchoi_tennis_db"
SKIP_NAMES = {".DS_Store", "__pycache__", ".pytest_cache", "Dashboard_Snapshot", ".compress-staging"}
SKIP_SUFFIXES = (".db-wal", ".db-shm", ".pyc", ".tmp")


class BackupError(RuntimeError):
    pass


class SourceChanged(BackupError):
    """The original archive listing is no longer valid; do not publish this generation."""


# ---------------------------------------------------------------- 設定

def load_config() -> dict:
    try:
        cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise BackupError(f"未設定：{CONFIG}（先跑 init）") from exc
    cfg["key_file"] = str(Path(cfg.get("key_file") or HOME / ".wongchoi_offsite.key").expanduser())
    if not Path(cfg["key_file"]).exists():
        raise BackupError(f"鑰匙檔唔存在：{cfg['key_file']}")
    return cfg


def _write_private(path: Path, text: str) -> None:
    """一開始就係 0600（唔係先寫後改權限）。"""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.chmod(path, 0o600)


def cmd_init(backend: str, key_file: Path) -> dict:
    key_file = key_file.expanduser()
    backend_for(backend)                      # 唔識嘅 backend 即刻報錯
    if not key_file.exists():
        _write_private(key_file, secrets.token_urlsafe(48) + "\n")
        created = True
    else:
        created = False
    _write_private(CONFIG, json.dumps({"backend": backend, "key_file": str(key_file)}, indent=1))
    return {"config": str(CONFIG), "key_file": str(key_file), "key_created": created}


# ---------------------------------------------------------------- 後端

class LocalBackend:
    def __init__(self, root: str):
        self.root = Path(root).expanduser()

    def put(self, key: str, path: Path) -> None:
        dest = self.root / key
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(dest.suffix + ".partial")
        shutil.copyfile(path, tmp)
        tmp.replace(dest)

    def get(self, key: str, path: Path) -> None:
        src = self.root / key
        if not src.exists():
            raise BackupError(f"object 唔存在：{key}")
        shutil.copyfile(src, path)

    def delete(self, key: str) -> None:
        try:
            (self.root / key).unlink()
        except FileNotFoundError:
            pass


class R2Backend:
    """Cloudflare R2，經 wrangler（版本跟 Horse_Racing_Dashboard/package.json，同 deploy 一樣釘死）。"""

    def __init__(self, bucket: str):
        self.bucket = bucket
        pkg = json.loads((REPO / "Horse_Racing_Dashboard" / "package.json").read_text(encoding="utf-8"))
        self.version = pkg["devDependencies"]["wrangler"]

    def _run(self, *args: str) -> None:
        cmd = ["npx", "--yes", f"wrangler@{self.version}", "r2", "object", *args, "--remote"]
        for attempt in range(3):
            proc = subprocess.run(cmd, cwd=REPO / "Horse_Racing_Dashboard", capture_output=True,
                                  encoding="utf-8", errors="replace", timeout=1800)
            if proc.returncode == 0:
                return
            time.sleep(5 * (attempt + 1))
        raise BackupError(f"wrangler {' '.join(args[:2])} 失敗：{(proc.stderr or proc.stdout)[-400:]}")

    def put(self, key: str, path: Path) -> None:
        self._run("put", f"{self.bucket}/{key}", "--file", str(path))

    def get(self, key: str, path: Path) -> None:
        self._run("get", f"{self.bucket}/{key}", "--file", str(path))

    def delete(self, key: str) -> None:
        self._run("delete", f"{self.bucket}/{key}")


class RcloneBackend:
    """rclone（例 Google Drive API）。`remote` = `gdrive:WongChoiBackup`。launchd PATH 好細，所以搵埋 Homebrew 位置。"""

    def __init__(self, remote: str):
        self.remote = remote.rstrip("/")
        self.bin = shutil.which("rclone") or next(
            (p for p in ("/opt/homebrew/bin/rclone", "/usr/local/bin/rclone") if Path(p).exists()), None)
        if not self.bin:
            raise BackupError("搵唔到 rclone（brew install rclone，再 rclone config 授權 Google Drive）")

    # Google Drive 大檔：--drive-chunk-size 64M（預設 8M，resumable upload 每 chunk 一次來回，細 chunk 喺高延遲線慢好多；
    # 64M × 同時 4 個 transfer 以內都唔食記憶體問題）；--timeout 係「閒置」timeout（連線冇數據 2 分鐘即斷開重試），
    # 令真正卡死嘅連線由 rclone 自己斷，而唔係傻等到整個 subprocess timeout。
    TRANSFER_FLAGS = ("--drive-chunk-size=64M", "--timeout=2m", "--contimeout=30s")

    def _run(self, *args: str, timeout: int = 600, flags: tuple = ()) -> subprocess.CompletedProcess:
        last = None
        err = ""
        for attempt in range(3):
            try:
                last = subprocess.run([self.bin, *args, "--retries", "3", "--low-level-retries", "10", *flags],
                                      capture_output=True, encoding="utf-8", errors="replace", timeout=timeout)
            except subprocess.TimeoutExpired:
                last = None
                err = f"{timeout} 秒內冇完成（第 {attempt + 1} 次）"
            else:
                if last.returncode == 0:
                    return last
                err = (last.stderr or last.stdout)[-400:]
            time.sleep(5 * (attempt + 1))
        raise BackupError(f"rclone {args[0]} 失敗：{err}")

    def put(self, key: str, path: Path) -> None:
        self._run("copyto", str(path), f"{self.remote}/{key}",
                  timeout=upload_timeout(path.stat().st_size), flags=self.TRANSFER_FLAGS)

    def get(self, key: str, path: Path) -> None:
        self._run("copyto", f"{self.remote}/{key}", str(path), timeout=3600, flags=self.TRANSFER_FLAGS)

    def delete(self, key: str) -> None:
        try:
            self._run("deletefile", f"{self.remote}/{key}", timeout=300)
        except BackupError as exc:
            if "not found" not in str(exc).lower():
                raise


def backend_for(spec: str):
    kind, _, arg = spec.partition(":")
    if kind == "local" and arg:
        return LocalBackend(arg)
    if kind == "r2" and arg:
        return R2Backend(arg)
    if kind == "rclone" and ":" in arg:
        return RcloneBackend(arg)
    raise BackupError(f"唔識嘅 backend：{spec}（用 local:<路徑>、rclone:<remote>:<資料夾> 或者 r2:<bucket>）")


# ---------------------------------------------------------------- 分組

def _walk(root: Path):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_NAMES)
        for name in sorted(filenames):
            if name in SKIP_NAMES or name.endswith(SKIP_SUFFIXES):
                continue
            p = Path(dirpath) / name
            if p.is_symlink() or not p.is_file():
                continue
            yield p


def _size(path: Path) -> int:
    if path.is_file():
        return path.stat().st_size
    return sum(p.stat().st_size for p in _walk(path))


def plan_groups(sources=None) -> list[dict]:
    """→ [{"name", "base", "members": [相對 base 嘅路徑]}]。"""
    groups = []
    for prefix, root in (SOURCES if sources is None else sources):
        if not root.exists():
            continue
        for entry in sorted(root.iterdir()):
            if entry.name in SKIP_NAMES or entry.is_symlink():
                continue
            if entry.is_dir() and _size(entry) > GROUP_SPLIT_BYTES:
                buckets: dict[str, list[str]] = {}
                for child in sorted(entry.iterdir()):
                    if child.name in SKIP_NAMES or child.is_symlink():
                        continue
                    buckets.setdefault(child.name[:7], []).append(f"{entry.name}/{child.name}")
                for tag, members in buckets.items():
                    groups.append({"name": _safe(f"{prefix}/{entry.name}/{tag}"), "base": str(root), "members": members, "source_dev": root.stat().st_dev})
            else:
                groups.append({"name": _safe(f"{prefix}/{entry.name}"), "base": str(root), "members": [entry.name], "source_dev": root.stat().st_dev})
    return groups


def _safe(name: str) -> str:
    return "".join(c if c.isalnum() or c in "-_./" else "_" for c in name)


def file_list(group: dict) -> list[list]:
    base = Path(group["base"])
    out = []
    for m in group["members"]:
        p = base / m
        files = [p] if p.is_file() else list(_walk(p))
        for f in files:
            st = f.stat()
            out.append([f.relative_to(base).as_posix(), st.st_size, st.st_mtime_ns])
    return sorted(out)


def fingerprint(files: list[list]) -> str:
    return hashlib.sha256(json.dumps(files, separators=(",", ":")).encode()).hexdigest()


# ---------------------------------------------------------------- 加密打包

def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _zstd() -> str:
    """zstd 絕對路徑。launchd PATH 好細（冇 Homebrew），淨係寫 `zstd` 會 command not found（2026-11-26～29 備份連續失敗）。"""
    found = shutil.which("zstd") or next(
        (p for p in ("/opt/homebrew/bin/zstd", "/usr/local/bin/zstd") if os.access(p, os.X_OK)), None)
    if not found:
        raise BackupError("搵唔到 zstd（brew install zstd）")
    return shlex.quote(found)


def _missing_member(group: dict, relative: str, *, is_file: bool) -> SourceChanged:
    """Give operators a reproducible clue without emitting private file names."""
    parts = Path(relative).parts
    if 'AU_Racing_Time_Evidence' in parts:
        area = 'au_time_evidence'
    elif 'AU_Racing' in parts:
        area = 'au_archive' if 'Archive' in parts else 'au_active'
    else:
        area = 'other'
    name = Path(relative).name
    # Classification only. Resolve the folder vocabulary from the archive
    # writer so the hint does not become a second snapshot discovery path.
    from offload_prediction_snapshots import PLATFORMS, HKJC_LEGACY
    prediction = any(p.name in parts for p in (*PLATFORMS.values(), HKJC_LEGACY))
    kind = ('member' if not is_file else
            'prediction' if prediction else
            'working_name' if name.startswith(('.', 'tmp')) else 'regular_name')
    # Hint only. A name that looks temporary is still a hard failure.
    token = hashlib.sha256(os.fsencode(relative)).hexdigest()[:16]
    reason = '來源清單包含不存在的檔案' if is_file else '來源清單為空或缺少組別'
    return SourceChanged(f"{reason}：{group['name']} [{area}/{kind} ref={token}]")


def _validate_group(group: dict, files: list[list]) -> None:
    base = Path(group["base"])
    if not base.is_dir() or ("source_dev" in group and base.stat().st_dev != group["source_dev"]):
        raise BackupError(f"來源消失或卸載：{group['name']}")
    if not files:
        raise BackupError(f"來源清單為空或缺少組別：{group['name']}")
    for member in group.get("members", []):
        if not (base / member).exists():
            raise _missing_member(group, member, is_file=False)
    for f in files:
        if not (base / f[0]).is_file():
            raise _missing_member(group, f[0], is_file=True)


def pack(group: dict, files: list[list], key_file: str, workdir: Path) -> list[Path]:
    """tar（只包 file_list 列出嘅檔）→ zstd → openssl → 切舊。→ 每舊嘅路徑。"""
    _validate_group(group, files)
    listing = workdir / "files.txt"
    listing.write_bytes(b"".join(f[0].encode("utf-8") + b"\0" for f in files))   # NUL 分隔：檔名有換行都唔會錯
    prefix = workdir / "part."
    pipeline = (
        f"tar -C {shlex.quote(group['base'])} --null -cf - -T {shlex.quote(str(listing))} --"
        f" | {_zstd()} -q -T0 -10"
        f" | openssl enc -aes-256-cbc -pbkdf2 -iter {PBKDF2_ITER} -salt -pass file:{shlex.quote(key_file)}"
        f" | split -b {PART_BYTES} -a 3 - {shlex.quote(str(prefix))}"
    )
    def check_retry_snapshot():
        try:
            _validate_group(group, files)
            if "members" in group and file_list(group) != files:
                raise SourceChanged(f"重試期間來源清單改變：{group['name']}")
        except (OSError, BackupError) as exc:
            raise SourceChanged(f"重試期間來源清單改變：{group['name']}") from exc

    for attempt in range(2):
        proc = subprocess.run(["/bin/bash", "-o", "pipefail", "-c", pipeline], capture_output=True,
                              encoding="utf-8", errors="replace")
        if proc.returncode == 0:
            if attempt:
                check_retry_snapshot()
            else:
                _validate_group(group, files)
            break
        transient = "cannot stat" in proc.stderr.lower() or "file changed" in proc.stderr.lower()
        if not transient or attempt:
            listing_present = listing.is_file()
            listing.unlink(missing_ok=True)
            if transient and listing_present:
                raise SourceChanged(f"打包 {group['name']} 失敗：{proc.stderr[-400:]}")
            raise BackupError(f"打包 {group['name']} 失敗：{proc.stderr[-400:]}")
        for part in workdir.glob("part.*"):
            part.unlink(missing_ok=True)
        check_retry_snapshot()
    listing.unlink(missing_ok=True)
    return sorted(workdir.glob("part.*"))


def unpack(parts: list[Path], key_file: str, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    cat = " ".join(shlex.quote(str(p)) for p in parts)
    pipeline = (f"cat {cat} | openssl enc -d -aes-256-cbc -pbkdf2 -iter {PBKDF2_ITER} -pass file:{shlex.quote(key_file)}"
                f" | {_zstd()} -q -d | tar -C {shlex.quote(str(dest))} -xf -")
    proc = subprocess.run(["/bin/bash", "-o", "pipefail", "-c", pipeline], capture_output=True,
                          encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise BackupError(f"解包失敗：{proc.stderr[-400:]}")


def _encrypt_json(obj: dict, key_file: str, path: Path, attempts: int = 2) -> None:
    """2026-12-01：12-01 04:00 run 上載完 4 個鐘後喺呢度失敗，但舊 code 吞咗 openssl 錯誤，查唔到原因。
    而家：喺內置碟細暫存檔加密（manifest 細，唔依賴長時間 run 之後嘅外置碟），失敗重試一次，錯誤保留 stderr＋退出碼。"""
    raw = json.dumps(obj, ensure_ascii=False).encode()
    path = Path(path)
    errors = []
    for attempt in range(1, attempts + 1):
        with tempfile.TemporaryDirectory(prefix="offsite-manifest-") as tmp:
            out = Path(tmp) / "manifest.enc"
            try:
                proc = subprocess.run(["openssl", "enc", "-aes-256-cbc", "-pbkdf2", "-iter", str(PBKDF2_ITER), "-salt",
                                       "-pass", f"file:{key_file}", "-out", str(out)],
                                      input=raw, capture_output=True, timeout=300)
            except (OSError, subprocess.TimeoutExpired) as exc:
                errors.append(f"第 {attempt} 次：{type(exc).__name__}: {exc}")
                continue
            if proc.returncode == 0 and out.exists() and out.stat().st_size > 0:
                try:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(out, path)
                    return
                except OSError as exc:
                    errors.append(f"第 {attempt} 次：寫去 {path} 失敗：{exc}")
                    continue
            err = (proc.stderr or b"").decode("utf-8", "replace").strip()[-300:]
            errors.append(f"第 {attempt} 次：openssl rc={proc.returncode}：{err or '（冇 stderr）'}")
    raise BackupError("manifest 加密失敗：" + "；".join(errors))


def _decrypt_json(path: Path, key_file: str) -> dict:
    proc = subprocess.run(["openssl", "enc", "-d", "-aes-256-cbc", "-pbkdf2", "-iter", str(PBKDF2_ITER),
                           "-pass", f"file:{key_file}", "-in", str(path)], capture_output=True)
    if proc.returncode != 0:
        raise BackupError("manifest 解唔到（鑰匙錯？）")
    # 錯鑰匙大約 1/256 機會過到 CBC padding 檢查、openssl 照 rc=0 出亂碼 → 一定要當解唔到，唔好拋
    # UnicodeDecodeError／JSONDecodeError（2026-11-27 Tennis session 撞到 flaky 測試）。
    try:
        out = json.loads(proc.stdout.decode("utf-8"))
    except ValueError as exc:      # 包埋 UnicodeDecodeError 同 JSONDecodeError
        raise BackupError("manifest 解唔到（鑰匙錯？解出嚟唔係 JSON）") from exc
    if not isinstance(out, dict):
        raise BackupError("manifest 解唔到（鑰匙錯？內容唔係 manifest）")
    return out


# ---------------------------------------------------------------- 狀態

def _object_once(items):
    obj = dict(items)
    if len(obj) != len(items):
        raise ValueError('duplicate state member')
    return obj


def _check_index(index: dict, *, allow_intent: bool = True) -> None:
    """A damaged reference list must never authorise object deletion."""
    if not isinstance(index, dict) or not index:
        raise ValueError('empty index')
    gens = index.get('generations', [])
    references = index.get('gen_objects', {})
    objects = index.get('all_objects', [])
    if (not isinstance(gens, list) or not all(isinstance(g, str) and g for g in gens)
            or len(set(gens)) != len(gens) or not isinstance(references, dict)
            or set(gens) != set(references) or not isinstance(objects, list)
            or not all(isinstance(part, list) for part in references.values())
            or not isinstance(index.get('pending', {}), dict)):
        raise ValueError('incomplete index')
    live = {key for group in references.values() for key in group}
    if set(objects) != live or not all(isinstance(k, str) and k for k in live):
        raise ValueError('generation references differ')
    if gens:
        current = {o['key'] for g in index['last_manifest_groups'] for o in g['objects']}
        if current != set(references[gens[-1]]):
            raise ValueError('manifest references differ')
    elif index.get('last_manifest_groups') or index.get('last_success'):
        raise ValueError('generation history missing')
    if 'publication' in index:
        if not allow_intent:
            raise ValueError('recursive intent')
        intent = index['publication']
        _check_index(intent['index'], allow_intent=False)
        if intent['index']['generations'] != (gens + [intent['generation']])[-KEEP_GENERATIONS:]:
            raise ValueError('inconsistent publication')
    if index.get('last_drill') is not None and not isinstance(index['last_drill'], dict):
        raise ValueError('invalid drill')


def _verified_state(doc):
    if not isinstance(doc, dict) or not doc:
        raise ValueError('invalid state')
    if 'profiles' not in doc and 'profile_id' not in doc:
        # Legacy state has no authenticated profile. The caller quarantines it.
        if not (doc.get('generations') or doc.get('pending') or doc.get('last_drill')):
            raise ValueError('unrecognised legacy index')
        return doc
    profiles = doc['profiles']
    if not isinstance(profiles, dict) or not profiles:
        raise ValueError('missing backup profiles')
    if 'profile_id' in doc:
        mirror = {k: v for k, v in doc.items() if k not in ('profile_id', 'profiles')}
        if mirror != profiles[doc['profile_id']]:
            raise ValueError('profile mismatch')
    elif set(doc) != {'profiles'}:
        raise ValueError('unidentified backup profile')
    for key, profile in profiles.items():
        if key != 'legacy_unverified':
            _check_index(profile)
    return doc


def read_state() -> dict:
    # A clean first run is distinct from a partial write, an unreadable disk,
    # an invalid object, and a symlink pointing to a missing file.
    try:
        fd = os.open(STATE, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return {}
    except OSError as exc:
        raise BackupError('讀唔到備份狀態，保留現有世代') from exc
    try:
        with os.fdopen(fd, 'r', encoding='utf-8') as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise ValueError('not a regular file')
            def invalid_number(_):
                raise ValueError('invalid state number')
            doc = json.load(stream, object_pairs_hook=_object_once, parse_constant=invalid_number)
        return _verified_state(doc)
    except (OSError, ValueError, TypeError, KeyError, RecursionError, IndexError) as exc:
        raise BackupError('備份狀態檔不完整或讀取失敗，保留現有世代') from exc


def write_state(state: dict) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=STATE.parent, prefix='.backup-state-', suffix='.tmp')
    tmp = Path(name)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as output:
            json.dump(state, output, ensure_ascii=False, indent=1)
            output.flush()
            os.fsync(output.fileno())
        tmp.replace(STATE)
        parent = os.open(STATE.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(parent)
        finally:
            os.close(parent)
    finally:
        tmp.unlink(missing_ok=True)


def _workroot(estimated_bytes: int | None = None) -> Path:
    """Large work requires the designated mounted external volume."""
    # Historical inspection API only. All writers pass an explicit estimate.
    if estimated_bytes is None:
        return Path(tempfile.gettempdir())
    if type(estimated_bytes) is not int or estimated_bytes < 0:
        raise BackupError('無效暫存空間估算')
    local = Path(tempfile.gettempdir())
    if estimated_bytes > 1024**3 or shutil.disk_usage(local).free - estimated_bytes < LOCAL_RESERVE:
        if EXTERNAL_VOLUME.is_symlink() or not os.path.ismount(EXTERNAL_VOLUME):
            raise BackupError("暫存空間不足，外置碟未掛載")
        volume_dev = EXTERNAL_VOLUME.stat().st_dev
        if volume_dev == LOCAL_DEVICE_ANCHOR.stat().st_dev:
            raise BackupError('外置暫存與本機在同一裝置')
        try:
            relative = SCRATCH.relative_to(EXTERNAL_VOLUME)
        except ValueError as exc:
            raise BackupError('外置暫存路徑無效') from exc
        current = EXTERNAL_VOLUME
        for part in relative.parts:
            if part in ('.', '..'):
                raise BackupError('外置暫存路徑無效')
            if not os.path.ismount(EXTERNAL_VOLUME) or EXTERNAL_VOLUME.stat().st_dev != volume_dev:
                raise BackupError('外置碟已卸載或更換')
            current = current / part
            if current.is_symlink():
                raise BackupError('外置暫存路徑不可是 symlink')
            current.mkdir(exist_ok=True)
            if current.is_symlink() or current.stat().st_dev != volume_dev:
                raise BackupError('外置暫存裝置不符')
        if shutil.disk_usage(SCRATCH).free < estimated_bytes:
            raise BackupError('外置暫存空間不足')
        return SCRATCH
    return local


def _system_workroot() -> tuple[Path, int]:
    """A fixed local-only root; never consult TMPDIR for credential staging."""
    root = LOCAL_PRIVATE_TMP
    if (root.is_symlink() or not root.is_dir() or root.stat().st_dev != LOCAL_DEVICE_ANCHOR.stat().st_dev
            or root.stat().st_dev != HOME.stat().st_dev):
        raise BackupError('系統暫存目錄非可信本機裝置')
    info = root.stat()
    if info.st_uid not in (0, os.geteuid()) or (info.st_mode & stat.S_IWOTH and not info.st_mode & stat.S_ISVTX):
        raise BackupError('系統暫存目錄權限不安全')
    available = shutil.disk_usage(root).free - LOCAL_RESERVE
    if available <= 0:
        raise BackupError('本機系統暫存空間不足')
    return root, min(available, SYSTEM_MAX_STAGE)


def _check_external_work(root: Path, device: int | None) -> None:
    if device is None:
        return
    if (EXTERNAL_VOLUME.is_symlink() or not os.path.ismount(EXTERNAL_VOLUME) or EXTERNAL_VOLUME.stat().st_dev != device
            or root.is_symlink() or root.stat().st_dev != device):
        raise BackupError('外置暫存已卸載或更換')
    try:
        parts = root.relative_to(EXTERNAL_VOLUME).parts
    except ValueError as exc:
        raise BackupError('外置暫存路徑無效') from exc
    current = EXTERNAL_VOLUME
    for part in parts:
        if part in ('.', '..'):
            raise BackupError('外置暫存路徑無效')
        current = current / part
        if current.is_symlink() or current.stat().st_dev != device:
            raise BackupError('外置暫存路徑已改變')


@contextmanager
def _private_work(estimate: int):
    """Never send plaintext SQLite, extracted contents or file lists to bare removable storage."""
    root = _workroot(estimate)
    if root == SCRATCH:
        from offsite_scratch import ScratchError, encrypted_workspace
        device = EXTERNAL_VOLUME.stat().st_dev
        try:
            with encrypted_workspace(root, estimate, lambda p: _check_external_work(p, device)) as pair:
                yield pair
        except ScratchError as exc:
            raise BackupError(str(exc)) from exc
        return
    if (root.is_symlink() or not root.is_dir() or root.stat().st_dev != HOME.stat().st_dev
            or estimate > 1024**3):
        raise BackupError('本機暫存位置不安全')
    folder = Path(tempfile.mkdtemp(prefix='offsite-', dir=root))
    identity = folder.stat()

    def verify():
        current = folder.lstat()
        if (not stat.S_ISDIR(current.st_mode) or not os.path.samestat(identity, current)
                or current.st_uid != os.geteuid() or stat.S_IMODE(current.st_mode) != 0o700
                or current.st_dev != HOME.stat().st_dev):
            raise BackupError('本機暫存位置已更換')

    try:
        verify()
        yield folder, verify
    finally:
        verify()
        shutil.rmtree(folder)


def _recovery_bytes(groups, *, drill):
    """One group at a time. Only drills unpack plaintext in temporary storage."""
    def required(group):
        sizes = [o['bytes'] for o in group['objects']]
        if drill:
            sizes += [row[1] for row in group['files']]
        if any(type(n) is not int or n < 0 for n in sizes):
            raise BackupError('還原清單容量無效')
        return sum(sizes) + 1024**2

    return max((required(g) for g in groups), default=0)


def _download_parts(be, group, work, check):
    check()
    folder = work / 'dl'
    folder.mkdir()
    parts = []
    for i, obj in enumerate(group['objects']):
        check()
        part = folder / f'part.{i:03d}'
        be.get(obj['key'], part)
        check()
        if _sha256(part) != obj['sha256'] or part.stat().st_size != obj['bytes']:
            raise BackupError(f"{obj['key']} sha256 或容量對唔上")
        parts.append(part)
    return folder, parts


def _tennis_snapshot(workdir: Path) -> Path | None:
    """網球 DB 每日寫緊：用 sqlite backup API 攞一致快照，唔直接抄（會抄到寫一半）。"""
    try:
        db = Path(TENNIS_DB_POINTER.read_text(encoding="utf-8").strip())
    except OSError:
        return None
    if not db.exists():
        return None
    out = workdir / "tennis-db"
    out.mkdir(parents=True, exist_ok=True)
    target = out / "tennis_wc.db"
    with ExitStack() as stack:
        src = sqlite3.connect(db.resolve().as_uri() + '?mode=ro', uri=True)
        stack.callback(src.close)
        dst = sqlite3.connect(target)
        stack.callback(dst.close)
        with dst:
            src.backup(dst)
    return out


# ---------------------------------------------------------------- run

def _lock(wait: bool = False):
    path = STATE.with_suffix(".lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    fh = open(path, "w")
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
    except BlockingIOError as exc:
        fh.close()
        raise BackupError("另一個異地備份 run 進行緊") from exc
    return fh


def cmd_run(dry_run: bool = False, cfg: dict | None = None, sources=None) -> dict:
    started = datetime.now().astimezone().replace(microsecond=0)
    attempt = None
    record = {"started_at": started.isoformat(), "state": "running", "status": "running", "pid": os.getpid()}
    if not dry_run:
        root = Path(os.environ.get("WONGCHOI_CONTROL_STATE_ROOT", HOME / "WongChoiData" / "WongChoiControl"))
        directory = root / "runs" / "central" / started.strftime("%Y-%m-%d") / "offsite-backup"
        directory.mkdir(parents=True, exist_ok=True)
        number = 1
        while True:
            attempt = directory / f"attempt-{number}.json"
            try:
                with attempt.open("x", encoding="utf-8") as f:
                    json.dump(record, f)
                break
            except FileExistsError:
                number += 1
        print(f"== {started.strftime('%Y-%m-%d %H:%M:%S')} offsite backup", file=sys.stderr, flush=True)
    try:
        cfg = cfg or load_config()
        be = backend_for(cfg["backend"])
        lock = _lock()
        try:
            result = _run_locked(dry_run, cfg, be, sources)
        finally:
            lock.close()
        failures = result.get("failed_groups") or []
        record.update(state="failed" if failures else "ok", error=failures if failures else None)
        if failures:
            print(f"❌ 異地備份部分失敗：{failures}", file=sys.stderr, flush=True)
        return result
    except BaseException as exc:
        record.update(state="failed", error=f"{type(exc).__name__}: {exc}")
        if isinstance(exc, SourceChanged):
            record['source_changed'] = True
        print(f"❌ {exc}", file=sys.stderr, flush=True)
        raise
    finally:
        if attempt is not None:
            record["completed_at"] = datetime.now().astimezone().isoformat()
            record["status"] = record["state"]
            error_text = json.dumps(record.get("error"), ensure_ascii=False)
            record["error_class"] = ("storageQuotaExceeded" if "storageQuotaExceeded" in error_text
                                     else "backup_failed" if record["state"] == "failed" else None)
            tmp = attempt.with_suffix(".tmp")
            tmp.write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(attempt)


def _key_fingerprint(key_file: str | Path) -> str:
    return _sha256(Path(key_file))[:16]


def _latest_key(key_file: str | Path) -> str:
    return f"manifests/LATEST.{_key_fingerprint(key_file)}"


def _retired_key(key: str) -> bool:
    """Only generation manifests and numbered payload parts may be retired."""
    if not isinstance(key, str) or chr(92) in key or any(ord(ch) < 32 for ch in key):
        return False
    parts = key.split("/")
    if any(p in ("", ".", "..") for p in parts):
        return False
    base, dot, suffix = parts[-1].rpartition(".")
    if not dot or not base or base in (".", "..", "LATEST"):
        return False
    if parts[0] == "manifests":
        return len(parts) == 2 and suffix == "enc"
    return (parts[0] == "objects" and len(parts) >= 3 and len(suffix) >= 3
            and suffix.isascii() and suffix.isdigit())


def _resume_publication(be, cfg, state, work, *, dry_run):
    """Complete an interrupted pointer update before considering another generation.

    The durable intent pins the encrypted manifest and the exact replacement
    index. Never reuse the old index while a newer profile pointer may be live.
    This function does no retirement; a subsequent successful generation will
    compute the protected set again, taking all profiles into account.
    """
    if "publication" not in state:
        return state
    if dry_run:
        raise BackupError("上一次備份尚待核對發布狀態，試算不會改動指標")
    intent = state["publication"]
    if not isinstance(intent, dict) or not isinstance(intent.get("index"), dict):
        raise BackupError("備份發布日誌無效")
    index = intent["index"]
    gen = intent.get("generation")
    before = state.get("generations") or []
    if (not isinstance(gen, str) or not _retired_key(f"manifests/{gen}.enc")
            or not gen.isascii() or not gen.replace("-", "").isalnum()
            or not isinstance(before, list) or index.get("backend") != cfg["backend"]
            or index.get("generations") != (before + [gen])[-KEEP_GENERATIONS:]
            or "publication" in index):
        raise BackupError("待完成備份與原發布序列不一致")
    latest = work / "LATEST"
    pointer = _latest_key(cfg["key_file"])
    if before:
        be.get(pointer, latest)
        if latest.read_text(encoding="utf-8").strip() not in (before[-1], gen):
            raise BackupError("遠端發布指標已變更，保留原有物件")
    manifest_path = work / "resume-manifest.enc"
    be.get(f"manifests/{gen}.enc", manifest_path)
    if _sha256(manifest_path) != intent.get("digest"):
        raise BackupError("待發布備份清單未能核實")
    manifest = _decrypt_json(manifest_path, cfg["key_file"])
    if (not isinstance(manifest, dict) or manifest.get("generation") != gen
            or not isinstance(manifest.get("groups"), list)
            or [{k: v for k, v in group.items() if k != "files"} for group in manifest["groups"]]
            != index.get("last_manifest_groups")):
        raise BackupError("待發布備份清單與新索引不一致")
    latest.write_text(gen + "\n", encoding="utf-8")
    be.put(pointer, latest)
    be.put("manifests/LATEST", latest)
    # A drill may finish under the same lock between preparation and recovery.
    # Its receipt belongs to the profile even if it used the previous generation.
    if "last_drill" in state:
        index = {**index, "last_drill": state["last_drill"]}
    return index


def _run_locked(dry_run, cfg, be, sources):
    stored = read_state()
    identity = json.dumps([cfg["backend"], _key_fingerprint(cfg["key_file"])], separators=(",", ":"))
    profiles = dict(stored.get("profiles") or {})
    # Legacy state has no key fingerprint: retain it for inspection but do not
    # reuse objects whose encryption key cannot be established.
    if not profiles and (stored.get("generations") or stored.get("pending")) and not stored.get("profile_id"):
        profiles["legacy_unverified"] = {k: v for k, v in stored.items() if k != "profiles"}
    state = dict(profiles.get(identity) or {})
    gen = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + secrets.token_hex(3)   # 同一秒兩次唔撞名
    # Optional allow_empty is retained for caller-supplied sources; production sources require files.
    srcs = [(item[0], item[1], item[2] if len(item) > 2 else False)
            for item in (SOURCES if sources is None else sources)]
    snapshot = {prefix: (root, allow_empty, root.stat().st_dev if root.is_dir() else None)
                for prefix, root, allow_empty in srcs}
    estimate_groups = plan_groups([(p, root) for p, (root, _, dev) in snapshot.items() if dev is not None])
    initial_files = [(g, file_list(g)) for g in estimate_groups]
    estimate = max((sum(f[1] for f in files) for _, files in initial_files), default=0)
    if sources is None:
        try:
            db = Path(TENNIS_DB_POINTER.read_text(encoding="utf-8").strip())
            snapshot_size = sum(p.stat().st_size for p in (db, Path(str(db) + "-wal")) if p.is_file())
            estimate = max(estimate, snapshot_size) + snapshot_size
        except OSError:
            pass
    with ExitStack() as stack:
        work, check_work = stack.enter_context(_private_work(estimate))
        check_work()
        if "publication" in state:
            state = _resume_publication(be, cfg, state, work, dry_run=dry_run)
            profiles[identity] = dict(state)
            write_state({**state, "profile_id": identity, "profiles": profiles})
        prev = {g["name"]: g for g in (state.get("last_manifest_groups") or [])}
        check_work()
        tdb = _tennis_snapshot(work) if sources is None else None
        check_work()
        if tdb:
            srcs.append(("tennis", tdb.parent, False))
        sysroot = None
        if sources is None:
            local_root, system_budget = _system_workroot()
            system_work = Path(tempfile.mkdtemp(prefix='offsite-system-', dir=local_root))
            if (system_work.is_symlink() or system_work.stat().st_dev != local_root.stat().st_dev
                    or stat.S_IMODE(system_work.stat().st_mode) != 0o700):
                raise BackupError('系統暫存目錄不安全')
            stack.callback(shutil.rmtree, system_work)
            sysroot = stage_system(system_work, max_bytes=system_budget)
            if sysroot is None:
                raise BackupError('未能收集系統設定，沿用原有備份')
        if sysroot:
            srcs.append(("system", sysroot.parent, False))
        # 來源唔喺度（外置碟冇插／網球 DB 讀唔到）→ 上一代嗰啲組原封不動帶落新一代。
        # 唔帶嘅話佢哋會喺新 manifest 消失，7 代之後遠端副本就俾保留規則刪走（Sol 覆核 2026-11-25）。
        for prefix, root, allow_empty in srcs:
            if prefix not in snapshot:
                snapshot[prefix] = (root, allow_empty, root.stat().st_dev if root.is_dir() else None)
        for prefix, (root, _, dev) in snapshot.items():
            if dev is not None and (not root.is_dir() or root.stat().st_dev != dev):
                raise BackupError(f"來源消失或卸載：{prefix}")
        absent = {prefix for prefix, (_, _, dev) in snapshot.items() if dev is None}
        if sources is None and not tdb:
            absent.add("tennis")
        carried = []
        if absent and not state.get("generations") and (profiles or not dry_run):
            raise BackupError("新備份組合缺少來源，不能安全沿用其他鑰匙的備份：" + ", ".join(sorted(absent)))
        old_index = None

        def previous_groups():
            # Read the manifest pinned by this profile, never a shared LATEST.
            nonlocal old_index
            if old_index is None:
                generations = state.get("generations") or []
                if not generations:
                    raise BackupError('冇可核對嘅上一代清單')
                generation = generations[-1]
                _, prior = _remote_manifest(be, cfg, work, generation=generation)
                if (not isinstance(prior, dict) or prior.get("generation") != generation
                        or not isinstance(prior.get("groups"), list)):
                    raise BackupError('上一代備份清單唔一致')
                verified = {}
                for group in prior["groups"]:
                    name = group.get("name") if isinstance(group, dict) else None
                    if (not isinstance(name, str) or name in verified or name not in prev
                            or not group.get("objects") or not isinstance(group.get("files"), list)
                            or group["objects"] != prev[name].get("objects")
                            or not group.get("fingerprint")
                            or group["fingerprint"] != prev[name].get("fingerprint")):
                        raise BackupError('上一代備份組別唔一致')
                    verified[name] = group
                if verified.keys() != prev.keys():
                    raise BackupError('上一代備份組別唔齊')
                old_index = verified
            return old_index

        if absent and state.get("generations"):
            carried = [g for name, g in previous_groups().items() if name.split("/", 1)[0] in absent]
        staged_names = {"tennis", "system"} if sources is None else set()
        staged_groups = plan_groups([(p, root) for p, (root, _, dev) in snapshot.items()
                                     if p in staged_names and dev is not None])
        # Keep the original source snapshot, including the lists used for sizing.
        group_files = initial_files + [(g, file_list(g)) for g in staged_groups]
        counts = {p: 0 for p in snapshot if p not in absent}
        for g, files in group_files:
            counts[g["name"].split("/", 1)[0]] += len(files)
        for prefix, count in counts.items():
            if not count and not snapshot[prefix][1]:
                raise BackupError(f"來源為空：{prefix}")
        group_files = [(g, files) for g, files in group_files if files]
        groups = [g for g, _ in group_files]

        def check_sources():
            for prefix, count in counts.items():
                root, _, dev = snapshot[prefix]
                if not root.is_dir() or root.stat().st_dev != dev:
                    raise BackupError(f"來源消失或卸載：{prefix}")
                if sum(1 for _ in _walk(root)) * 2 < count:
                    raise BackupError(f"來源檔案數下跌超過一半：{prefix}")
        check_sources()
        if tdb:
            # 快照每次都係新 mtime：fingerprint 用內容 hash，唔係 mtime
            for g in groups:
                if g["name"].startswith("tennis/"):
                    g["content_hash"] = _sha256(tdb / "tennis_wc.db")
        manifest = {"generation": gen, "created_at": datetime.now(timezone.utc).isoformat(), "groups": []}
        uploaded = reused = resumed = up_bytes = 0
        failed: list[dict] = []
        pend = dict(state.get("pending") or {})
        for g, files in group_files:
            check_work()
            _validate_group(g, files)
            fp = g.get("content_hash") or fingerprint(files)
            old = prev.get(g["name"])
            entry = {"name": g["name"], "fingerprint": fp, "files": files}
            if old and old.get("fingerprint") == fp:
                entry["objects"] = old["objects"]
                reused += 1
            elif dry_run:
                entry["objects"] = []
                uploaded += 1
            elif (pend.get(g["name"]) or {}).get("fingerprint") == fp:
                # 上次 run 中途死咗，呢組已經成組上傳完（journal 喺每組上傳完即寫）→ 直接用，唔使由頭再傳
                entry["objects"] = pend.pop(g["name"])["objects"]
                resumed += 1
            else:
                reserve = LOCAL_RESERVE if work.stat().st_dev == HOME.stat().st_dev else 0
                if shutil.disk_usage(work).free < reserve + sum(f[1] for f in files) + 1024 * 1024:
                    raise BackupError('暫存空間不足')
                gdir = work / "g"
                gdir.mkdir()
                objs: list[dict] = []
                try:
                    parts = pack(g, files, cfg["key_file"], gdir)
                    fp = g.get("content_hash") or fingerprint(files)
                    entry["fingerprint"] = fp
                    for i, p in enumerate(parts):
                        check_work()
                        key = f"objects/{g['name']}/{gen}.{i:03d}"
                        be.put(key, p)
                        objs.append({"key": key, "sha256": _sha256(p), "bytes": p.stat().st_size})
                        up_bytes += p.stat().st_size
                except SourceChanged:
                    raise
                except BackupError as exc:
                    check_work()
                    if 'no space left on device' in str(exc).lower():
                        raise
                    # 一組失敗：manifest 唔可以指住唔存在嘅 object。有上一代版本就帶舊版（fingerprint 唔變，
                    # 下次 run 會再試）；冇就成組唔入呢代 manifest。其餘組照做，最後 run 報失敗（exit 2）。
                    failed.append({"name": g["name"], "error": str(exc)[:300]})
                    shutil.rmtree(gdir, ignore_errors=True)
                    up_bytes -= sum(o["bytes"] for o in objs)
                    for o in objs:                       # 已傳咗嘅半組唔入 manifest，刪走免漏
                        try:
                            be.delete(o["key"])
                        except BackupError:
                            pass
                    if old and old.get("objects"):
                        # The previous payload and its own file list are indivisible.
                        previous = previous_groups()[g["name"]]
                        manifest["groups"].append({**previous, "stale": True})
                    continue
                shutil.rmtree(gdir)
                entry["objects"] = objs
                uploaded += 1
                # journal：撞正 run 中途被殺（launchd／斷電）都唔使由頭傳
                pend[g["name"]] = {"fingerprint": fp, "objects": objs}
                state["pending"] = pend
                # journal 一定寫入「目前 (目的地,鑰匙)」profile：下一個 run 只會讀自己嗰個 profile，
                # 其他目的地／鑰匙嘅 journal 永遠唔會被沿用。
                profiles[identity] = dict(state)
                write_state({**state, "profile_id": identity, "profiles": profiles})
            manifest["groups"].append(entry)
        check_work()
        check_sources()
        manifest["groups"].extend(carried)
        summary = {"generation": gen, "groups": len(groups) + len(carried), "uploaded_groups": uploaded,
                   "reused_groups": reused, "resumed_groups": resumed, "failed_groups": failed,
                   "carried_groups": len(carried), "absent_sources": sorted(absent),
                   "uploaded_bytes": up_bytes,
                   "files": sum(len(g["files"]) for g in manifest["groups"])}
        if dry_run:
            return summary | {"dry_run": True}
        mpath = work / "manifest.enc"
        _encrypt_json(manifest, cfg["key_file"], mpath)
        be.put(f"manifests/{gen}.enc", mpath)
        gens = (state.get("generations") or []) + [gen]
        # 保留最近幾代；其餘 manifest 同冇被保留代引用嘅 object 刪走
        keep, drop = gens[-KEEP_GENERATIONS:], gens[:-KEEP_GENERATIONS]
        gen_objects = dict(state.get("gen_objects") or {})
        gen_objects[gen] = sorted({o["key"] for g in manifest["groups"] for o in g["objects"]})
        gen_objects = {k: v for k, v in gen_objects.items() if k in keep}
        live = {key for keys in gen_objects.values() for key in keys}
        # Publish the durable replacement index before deleting old payloads.
        # A failed delete is retried only after checking all retained references.
        retired = set(state.get("cleanup_pending") or [])
        retired.update(f"manifests/{old_gen}.enc" for old_gen in drop)
        retired.update(state.get("all_objects") or [])
        retired.update(o["key"] for ent in pend.values() for o in ent["objects"])
        protected = live | {f"manifests/{retained}.enc" for retained in keep}
        for other_id, other in profiles.items():
            if other_id == identity:
                continue
            inflight = (other.get("publication") or {}).get("index") or {}
            protected.update(inflight.get("all_objects") or [])
            protected.update(f"manifests/{g}.enc" for g in inflight.get("generations", []))
            protected.update(other.get("all_objects") or [])
            protected.update(f"manifests/{g}.enc" for g in other.get("generations", []))
            protected.update(o["key"] for entry in (other.get("pending") or {}).values()
                             for o in entry["objects"])
        cleanup = sorted(retired - protected)
        if any(not _retired_key(key) for key in cleanup):
            raise BackupError('舊備份清理清單有不明項目，停止清理')
        replacement = {**state,
            "cleanup_pending": cleanup,
            "backend": cfg["backend"], "generations": keep,
            # 有組失敗 = 唔更新 last_success，健康檢查 30 鐘後照嗌（manifest 仍然一致、可還原）
            "last_success": state.get("last_success") if failed else manifest["created_at"],
            "last_summary": summary, "pending": {},
            "last_manifest_groups": [{k: v for k, v in g.items() if k != "files"} for g in manifest["groups"]],
            "gen_objects": gen_objects, "all_objects": sorted(live),
        }
        # Replacement is durable before the first externally visible pointer.
        # If either put or the following local commit fails, resume this generation.
        pending_publication = {**state, "publication": {
            "generation": gen, "digest": _sha256(mpath), "index": replacement}}
        profiles[identity] = pending_publication
        write_state({**pending_publication, "profile_id": identity, "profiles": profiles})
        latest = work / "LATEST"
        latest.write_text(gen + "\n", encoding="utf-8")
        check_work()
        be.put(_latest_key(cfg["key_file"]), latest)
        check_work()
        be.put("manifests/LATEST", latest)
        state = replacement
        profiles[identity] = dict(state)
        write_state({**state, "profile_id": identity, "profiles": profiles})
        if cleanup:
            for key in cleanup:
                be.delete(key)
            state["cleanup_pending"] = []
            profiles[identity] = dict(state)
            write_state({**state, "profile_id": identity, "profiles": profiles})
        return summary


# ---------------------------------------------------------------- drill

def cmd_drill(n_groups: int = 3, cfg: dict | None = None, seed: int | None = None, sources=None) -> dict:
    """還原演練：攞最新 manifest，隨機 n 組下載、核 sha256、解密解壓，同來源比對（冇郁過嘅檔要內容一樣）。"""
    cfg = cfg or load_config()
    be = backend_for(cfg["backend"])
    with ExitStack() as stack:
        work, metadata_check = stack.enter_context(_private_work(1024**2))
        metadata_check()
        gen, manifest = _remote_manifest(be, cfg, work)
        rng = random.Random(seed)
        groups = [g for g in manifest["groups"] if g["objects"]]
        if not groups:
            raise BackupError("最新一代冇任何組可以還原")
        picked = rng.sample(groups, min(n_groups, len(groups)))
        base_of = {g["name"]: g["base"] for g in plan_groups([(item[0], item[1]) for item in (SOURCES if sources is None else sources)])}
        results = []
        budget = _recovery_bytes(picked, drill=True)
        work, verify = stack.enter_context(_private_work(budget))
        for g in picked:
            gdir, parts = _download_parts(be, g, work, verify)
            verify()
            out = work / "restore"
            unpack(parts, cfg["key_file"], out)
            verify()
            restored = {f.relative_to(out).as_posix(): f for f in _walk(out)}
            missing = [f[0] for f in g["files"] if f[0] not in restored]
            size_bad = [f[0] for f in g["files"] if f[0] in restored and restored[f[0]].stat().st_size != f[1]]
            # 內容抽查：來源冇郁過（大細＋mtime 一樣）嘅檔，逐 byte hash 比較（最多 50 個）
            base = base_of.get(g["name"])
            checked = content_bad = 0
            if base:
                for rel, size, mtime in rng.sample(g["files"], min(50, len(g["files"]))):
                    src = Path(base) / rel
                    try:
                        st = src.stat()
                    except OSError:
                        continue
                    if st.st_size == size and st.st_mtime_ns == mtime and rel in restored:
                        checked += 1
                        content_bad += _sha256(src) != _sha256(restored[rel])
            results.append({"group": g["name"], "files": len(g["files"]), "missing": len(missing),
                            "size_mismatch": len(size_bad), "content_checked": checked,
                            "content_mismatch": content_bad})
            shutil.rmtree(gdir)
            shutil.rmtree(out)
        ok = bool(results) and all(r["missing"] == 0 and r["size_mismatch"] == 0 and r["content_mismatch"] == 0
                                   for r in results)
        report = {"generation": gen, "ok": ok, "groups": results, "at": datetime.now(timezone.utc).isoformat()}
        identity = json.dumps([cfg["backend"], _key_fingerprint(cfg["key_file"])], separators=(",", ":"))
        # 收尾要同備份用同一把鎖，並重新讀取狀態再合併；唔係演練期間成功提交嘅世代會被舊狀態蓋走。
        lock = _lock(wait=True)
        try:
            state = read_state()
            profiles = dict(state.get("profiles") or {})
            prof = dict(profiles.get(identity) or {})
            prof["last_drill"] = report
            profiles[identity] = prof
            merged = {**state, "profiles": profiles}
            if state.get("profile_id") == identity:
                merged["last_drill"] = report      # 頂層只鏡像目前 profile
            write_state(merged)
        finally:
            lock.close()
        return report



def _remote_manifest(be, cfg, work: Path, generation: str | None = None) -> tuple[str, dict]:
    """由遠端讀（唔靠本機 state）：先讀按鑰匙分隔嘅 LATEST，冇先跌返共用 LATEST → manifest。"""
    if generation is None:
        p = work / "LATEST"
        try:
            be.get(_latest_key(cfg["key_file"]), p)
        except BackupError:
            be.get("manifests/LATEST", p)
        generation = p.read_text(encoding="utf-8").strip()
    mpath = work / "manifest.enc"
    be.get(f"manifests/{generation}.enc", mpath)
    return generation, _decrypt_json(mpath, cfg["key_file"])


def cmd_restore(dest: Path, group: str | None = None, generation: str | None = None,
                cfg: dict | None = None) -> dict:
    """還原去一個空資料夾（新機都用得：只需要 config／鑰匙同 backend）。唔會覆蓋現有資料。"""
    cfg = cfg or load_config()
    be = backend_for(cfg["backend"])
    dest = dest.expanduser()
    if dest.exists() and any(dest.iterdir()):
        raise BackupError(f"{dest} 唔係空資料夾 —— 還原唔會覆蓋現有檔案")
    with ExitStack() as stack:
        work, metadata_check = stack.enter_context(_private_work(1024**2))
        metadata_check()
        gen, manifest = _remote_manifest(be, cfg, work, generation)
        groups = [g for g in manifest["groups"] if g["objects"] and (group is None or g["name"] == group)]
        if not groups:
            raise BackupError(f"冇組可以還原（group={group}）")
        files = 0
        budget = _recovery_bytes(groups, drill=False)
        work, verify = stack.enter_context(_private_work(budget))
        for g in groups:
            gdir, parts = _download_parts(be, g, work, verify)
            verify()
            prefix = g["name"].split("/", 1)[0]
            unpack(parts, cfg["key_file"], dest / prefix)
            verify()
            files += len(g["files"])
            shutil.rmtree(gdir)
        return {"generation": gen, "groups": len(groups), "files": files, "dest": str(dest)}



# ---------------------------------------------------------------- status

def status(now: datetime | None = None) -> dict:
    """健康檢查用：configured／fresh／drill。"""
    now = now or datetime.now(timezone.utc)
    try:
        state = read_state()
    except BackupError:
        return {"configured": CONFIG.exists(), "backend": None, "fresh": False,
                "last_success": None, "generations": None, "last_drill_ok": None,
                "last_drill_at": None, "state_valid": False}
    prof = None
    try:
        cfg = load_config()
        ident = json.dumps([cfg["backend"], _key_fingerprint(cfg["key_file"])], separators=(",", ":"))
        prof = (state.get("profiles") or {}).get(ident)
    except Exception:
        pass
    # 只信目前配置（目的地＋鑰匙）對應嘅 profile；其他 profile／頂層舊狀態一律唔算
    prof = prof or {}
    from offsite_receipt import latest
    root = Path(os.environ.get("WONGCHOI_CONTROL_STATE_ROOT", HOME / "WongChoiData" / "WongChoiControl"))
    recent = latest(root, now.timestamp())
    drill = prof.get("last_drill")
    out = {"configured": CONFIG.exists(), "backend": prof.get("backend"),
           "last_attempt_state": recent["state"] if recent else None,
           "publication_pending": "publication" in prof,
           "last_success": prof.get("last_success"), "generations": len(prof.get("generations") or []),
           "last_drill_ok": (drill or {}).get("ok"),
           "last_drill_at": (drill or {}).get("at")}
    if out["last_success"]:
        try:
            age = (now - datetime.fromisoformat(out["last_success"])).total_seconds() / 3600
        except (ValueError, TypeError, OverflowError):
            return {**out, "last_success": None, "state_valid": False, "fresh": False}
        out["age_hours"] = round(age, 1)
        out["fresh"] = 0 <= age <= STALE_HOURS
        if age < 0:
            out["state_valid"] = False
    else:
        out["fresh"] = False
    return out


def _notify(msg: str) -> None:
    try:
        sys.path.insert(0, str(REPO / ".agents" / "skills" / "shared_racing" / "scripts"))
        import racing_telegram
        racing_telegram.send_message(msg, audience="primary")
    except Exception as exc:  # noqa: BLE001
        print(f"Telegram 推送失敗：{type(exc).__name__}", file=sys.stderr)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    i = sub.add_parser("init")
    i.add_argument("--backend", required=True)
    i.add_argument("--key-file", default=str(HOME / ".wongchoi_offsite.key"))
    r = sub.add_parser("run")
    r.add_argument("--dry-run", action="store_true")
    r.add_argument("--notify", action="store_true", help="失敗推 Telegram（排程用）")
    d = sub.add_parser("drill")
    d.add_argument("--groups", type=int, default=3)
    d.add_argument("--notify", action="store_true")
    rs = sub.add_parser("restore")
    rs.add_argument("--dest", required=True)
    rs.add_argument("--group")
    rs.add_argument("--generation")
    pl = sub.add_parser("place", help="將 restore 出嚟嘅系統狀態放返原位（新機用）")
    pl.add_argument("--from", dest="src", required=True, help="restore --dest 嗰個資料夾")
    pl.add_argument("--overwrite", action="store_true")
    pl.add_argument("--dry-run", action="store_true")
    sub.add_parser("status")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "init":
            res = cmd_init(a.backend, Path(a.key_file))
            print(json.dumps(res, ensure_ascii=False, indent=1))
            if res["key_created"]:
                print("⚠️ 即刻將鑰匙檔內容抄去密碼管理器 —— 部 Mac 冇咗就靠佢解密。")
        elif a.cmd == "run":
            res = cmd_run(a.dry_run)
            print(json.dumps(res, ensure_ascii=False, indent=1))
            if res.get("failed_groups"):
                names = ", ".join(f["name"] for f in res["failed_groups"][:5])
                if a.notify:
                    _notify(f"⚠️ 異地備份部分失敗：{len(res['failed_groups'])} 組（{names}）")
                return 2
        elif a.cmd == "drill":
            rep = cmd_drill(a.groups)
            print(json.dumps(rep, ensure_ascii=False, indent=1))
            if not rep["ok"]:
                if a.notify:
                    _notify(f"⚠️ 異地備份還原演練失敗（{rep['generation']}）：{rep['groups']}")
                return 1
        elif a.cmd == "place":
            print(json.dumps(place_system(Path(a.src), overwrite=a.overwrite, dry_run=a.dry_run),
                             ensure_ascii=False, indent=1))
        elif a.cmd == "restore":
            print(json.dumps(cmd_restore(Path(a.dest), a.group, a.generation), ensure_ascii=False, indent=1))
        else:
            print(json.dumps(status(), ensure_ascii=False, indent=1))
    except BackupError as exc:
        if a.cmd != "run":
            print(f"❌ {exc}", file=sys.stderr)
        if getattr(a, "notify", False):
            _notify(f"⚠️ 異地備份 {a.cmd} 失敗：{exc}")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
