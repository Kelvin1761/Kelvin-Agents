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
from contextvars import ContextVar
import fcntl
import hashlib
import json
import os
import random
import secrets
import shlex
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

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
# 還原演練排程（跟 central_wong_choi/scripts/run_offsite_backup.sh＋launchd plist）：每朝 04:00 悉尼跑備份，
# 星期日（`date +%u` = 7）備份完先演練。健康檢查：最近一個「已過寬限」嘅星期日 04:00 班之後冇演練紀錄 = 逾期。
# 寬限 36 鐘（到星期一 16:00）：備份本身可以跑幾個鐘、部機瞓咗醒返先補跑都唔會誤報；
# 真係跌咗落星期一先跑，腳本唔會演練，過咗寬限就照報。用悉尼時區逐日計，夏令時轉換日（凌晨 2–3 點）唔影響 04:00。
DRILL_TZ = "Australia/Sydney"
DRILL_WEEKDAY = 6                       # datetime.weekday()：星期一 = 0，星期日 = 6
DRILL_HOUR = 4
DRILL_GRACE_HOURS = 36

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


def stage_system(work: Path, items=None) -> Path | None:
    """將系統狀態抄去 work/system/<標籤>/...，寫 `_manifest.json`。→ 暫存根目錄（冇嘢就 None）。"""
    items = SYSTEM_ITEMS if items is None else items
    root = work / "system"
    manifest = {"home": str(HOME), "items": {}}
    copied = 0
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
                shutil.copy2(src, dst)
                copied += 1
        if seen:
            manifest["items"][label] = str(base)
    if not copied:
        return None
    (root / "_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    os.utime(root / "_manifest.json", (0, 0))     # 固定 mtime：內容唔變就唔令成組重傳
    return root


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
                if (src.name == ".wongchoi_tennis_db" or
                        (src.name.startswith(".wongchoi_") and src.name.endswith("root"))):
                    content = src.read_text(encoding="utf-8")
                    path = content.strip()
                    if old_home and (path == old_home or path.startswith(old_home.rstrip("/") + "/")):
                        content = content.replace(path, str(HOME) + path[len(old_home):], 1)
                    fd, temp_name = tempfile.mkstemp(prefix=".restore-", dir=dst.parent)
                    try:
                        with os.fdopen(fd, "w", encoding="utf-8") as temp:
                            temp.write(content)
                        shutil.copystat(src, temp_name)
                        os.replace(temp_name, dst)
                    finally:
                        Path(temp_name).unlink(missing_ok=True)
                else:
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

_walk_errors = ContextVar("walk_errors", default=None)


def _walk(root: Path):
    def onerror(error):
        errors = _walk_errors.get()
        if errors is not None:
            errors.add(str(error.filename or error))

    for dirpath, dirnames, filenames in os.walk(root, onerror=onerror):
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


def _validate_group(group: dict, files: list[list]) -> None:
    base = Path(group["base"])
    if not base.is_dir() or ("source_dev" in group and base.stat().st_dev != group["source_dev"]):
        raise BackupError(f"來源消失或卸載：{group['name']}")
    if not files or any(not (base / member).exists() for member in group.get("members", [])):
        raise BackupError(f"來源清單為空或缺少組別：{group['name']}")
    if any(not (base / f[0]).is_file() for f in files):
        raise BackupError(f"來源清單包含不存在的檔案：{group['name']}")


def _refresh_group_files(group: dict, files: list[list]) -> None:
    """Refresh a changing group without accepting a missing source or empty group."""
    fresh = file_list(group)
    _validate_group(group, fresh)
    files[:] = fresh


def _validate_with_relisting(group: dict, files: list[list]) -> None:
    for attempt in range(3):
        try:
            if attempt:
                _refresh_group_files(group, files)
            _validate_group(group, files)
            return
        except (OSError, BackupError) as exc:
            if attempt == 2:
                raise SourceChanged(f"來源清單三次仍不穩定：{group['name']}: {exc}") from exc


def _pack_with_relisting(group: dict, files: list[list], key_file: str, workdir: Path) -> list[Path]:
    for attempt in range(3):
        try:
            if attempt:
                _refresh_group_files(group, files)
            # 檔案內容喺打包期間郁過係正常（控制資料夾成日寫），照舊接受；只有檔案消失先重列。
            return pack(group, files, key_file, workdir)
        except (OSError, BackupError) as exc:
            transient = isinstance(exc, (SourceChanged, OSError)) or any(
                token in str(exc).lower() for token in ("不存在的檔案", "cannot stat", "file changed"))
            if not transient:
                raise
            for part in workdir.glob("part.*"):
                part.unlink(missing_ok=True)
            if attempt == 2:
                if isinstance(exc, BackupError):
                    raise
                # 一般讀寫錯誤只計嗰組失敗，唔會中止成個 run
                raise BackupError(f"打包 {group['name']} 失敗：{type(exc).__name__}: {exc}") from exc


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
            listing.unlink(missing_ok=True)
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

def read_state() -> dict:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def write_state(state: dict) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(STATE)


def _workroot(estimated_bytes: int = 0) -> Path:
    """Use local temporary storage unless the estimate breaches the 10 GB reserve."""
    local = Path(tempfile.gettempdir())
    if estimated_bytes > max(0, shutil.disk_usage(local).free - 10 * 1024**3):
        if not os.path.ismount("/Volumes/Kelvin Hardisk 1"):
            raise BackupError("暫存空間不足，外置碟未掛載")
        SCRATCH.mkdir(parents=True, exist_ok=True)
        if shutil.disk_usage(SCRATCH).free < estimated_bytes:
            raise BackupError("暫存空間不足，外置碟空間亦不足")
        return SCRATCH
    return local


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
    src = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    dst = sqlite3.connect(target)
    with dst:
        src.backup(dst)
    src.close()
    dst.close()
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
    attempt = None
    if not dry_run:
        banner_at = datetime.now().astimezone()
        print(f"== {banner_at.strftime('%Y-%m-%d %H:%M:%S')} offsite backup", file=sys.stderr, flush=True)
    started = datetime.now().astimezone()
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
    try:
        cfg = cfg or load_config()
        be = backend_for(cfg["backend"])
        lock = _lock()
        try:
            result = _run_locked(dry_run, cfg, be, sources)
        finally:
            lock.close()
        failures = result.get("failed_groups") or (result.get("unreadable_directories") or [])
        record.update(state="failed" if failures else "ok", error=failures if failures else None)
        if failures:
            print(f"❌ 異地備份部分失敗：{result.get('failed_groups') or failures[:5]}", file=sys.stderr, flush=True)
        return result
    except BaseException as exc:
        record.update(state="failed", error=f"{type(exc).__name__}: {exc}")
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


def _run_locked(dry_run, cfg, be, sources):
    errors = set()
    token = _walk_errors.set(errors)
    try:
        return _run_locked_impl(dry_run, cfg, be, sources, errors)
    finally:
        _walk_errors.reset(token)


def _run_locked_impl(dry_run, cfg, be, sources, walk_errors):
    stored = read_state()
    identity = json.dumps([cfg["backend"], _key_fingerprint(cfg["key_file"])], separators=(",", ":"))
    profiles = dict(stored.get("profiles") or {})
    # Legacy state has no key fingerprint: retain it for inspection but do not
    # reuse objects whose encryption key cannot be established.
    if not profiles and (stored.get("generations") or stored.get("pending")) and not stored.get("profile_id"):
        profiles["legacy_unverified"] = {k: v for k, v in stored.items() if k != "profiles"}
    state = dict(profiles.get(identity) or {})
    prev = {g["name"]: g for g in (state.get("last_manifest_groups") or [])}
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
    work = Path(tempfile.mkdtemp(prefix="offsite-", dir=_workroot(estimate)))
    try:
        tdb = _tennis_snapshot(work) if sources is None else None
        if tdb:
            srcs.append(("tennis", tdb.parent, False))
        sysroot = stage_system(work) if sources is None else None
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
        if absent and not state.get("generations") and profiles:
            raise BackupError("新備份組合缺少來源，不能安全沿用其他鑰匙的備份：" + ", ".join(sorted(absent)))
        if absent and state.get("generations"):
            # LATEST is shared across keys; read this profile’s own last generation.
            previous = work / "previous-manifest.enc"
            be.get(f"manifests/{state['generations'][-1]}.enc", previous)
            prev_manifest = _decrypt_json(previous, cfg["key_file"])
            carried = [g for g in prev_manifest["groups"] if g["name"].split("/", 1)[0] in absent]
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
        journaled = {o["key"] for ent in pend.values() for o in ent["objects"]}   # 下面會覆蓋同名組，先記低舊 object
        for g, files in group_files:
            _validate_with_relisting(g, files)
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
                gdir = work / "g"
                gdir.mkdir()
                objs: list[dict] = []
                try:
                    parts = _pack_with_relisting(g, files, cfg["key_file"], gdir)
                    fp = g.get("content_hash") or fingerprint(files)
                    entry["fingerprint"] = fp
                    for i, p in enumerate(parts):
                        key = f"objects/{g['name']}/{gen}.{i:03d}"
                        be.put(key, p)
                        objs.append({"key": key, "sha256": _sha256(p), "bytes": p.stat().st_size})
                        up_bytes += p.stat().st_size
                except SourceChanged:
                    raise
                except BackupError as exc:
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
                        manifest["groups"].append({"name": g["name"], "fingerprint": old["fingerprint"],
                                                   "files": _previous_files(be, cfg, old, files),
                                                   "objects": old["objects"], "stale": True})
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
        check_sources()
        manifest["groups"].extend(carried)
        summary = {"generation": gen, "groups": len(groups) + len(carried), "uploaded_groups": uploaded,
                   "reused_groups": reused, "resumed_groups": resumed, "failed_groups": failed,
                   "carried_groups": len(carried), "absent_sources": sorted(absent),
                   "uploaded_bytes": up_bytes,
                   "files": sum(len(g["files"]) for g in manifest["groups"])}
        summary["unreadable_directories"] = sorted(walk_errors)
        if dry_run:
            return summary | {"dry_run": True}
        mpath = work / "manifest.enc"
        _encrypt_json(manifest, cfg["key_file"], mpath)
        be.put(f"manifests/{gen}.enc", mpath)
        latest = work / "LATEST"
        latest.write_text(gen + "\n", encoding="utf-8")
        be.put(_latest_key(cfg["key_file"]), latest)
        be.put("manifests/LATEST", latest)
        gens = (state.get("generations") or []) + [gen]
        # 保留最近幾代；其餘 manifest 同冇被保留代引用嘅 object 刪走。
        # 今次有資料夾讀唔到或者有組失敗 = 清單可能殘缺：一代都唔刪，否則連續幾晚會輪走最後一份完整副本。
        incomplete = bool(walk_errors or failed)
        keep, drop = (gens, []) if incomplete else (gens[-KEEP_GENERATIONS:], gens[:-KEEP_GENERATIONS])
        gen_objects = dict(state.get("gen_objects") or {})
        gen_objects[gen] = sorted({o["key"] for g in manifest["groups"] for o in g["objects"]})
        gen_objects = {k: v for k, v in gen_objects.items() if k in keep}
        live = {key for keys in gen_objects.values() for key in keys}
        for old_gen in drop:
            be.delete(f"manifests/{old_gen}.enc")
        # 冇保留代引用嘅 object，連埋 journal 今次冇用到嘅（內容變咗／組已消失）= 孤兒，刪走。
        # 清單殘缺嗰次一件都唔刪，記返入 all_objects，等下次齊全先收。
        orphans = (set(state.get("all_objects") or []) | journaled) - live
        if not incomplete:
            for key in sorted(orphans):
                be.delete(key)
            orphans, pend = set(), {}
        summary["unreadable_directories"] = sorted(walk_errors)
        state.update({
            "backend": cfg["backend"], "generations": keep,
            # 有組失敗或者資料夾讀唔到 = 唔更新 last_success，健康檢查 30 鐘後照嗌（manifest 仍然一致、可還原）
            "last_success": state.get("last_success") if incomplete else manifest["created_at"],
            "last_summary": summary, "pending": pend,
            "last_manifest_groups": [{k: v for k, v in g.items() if k != "files"} for g in manifest["groups"]],
            "gen_objects": gen_objects, "all_objects": sorted(live | orphans),
        })
        profiles[identity] = dict(state)
        write_state({**state, "profile_id": identity, "profiles": profiles})
        return summary
    finally:
        shutil.rmtree(work, ignore_errors=True)


# ---------------------------------------------------------------- drill

def cmd_drill(n_groups: int = 3, cfg: dict | None = None, seed: int | None = None, sources=None,
              backup_incomplete: bool = False) -> dict:
    """還原演練：攞最新 manifest，隨機 n 組下載、核 sha256、解密解壓，同來源比對（冇郁過嘅檔要內容一樣）。

    `backup_incomplete`：當日備份未完全成功（例如有資料夾讀唔到）都照做（I477），報告標明，健康檢查照顯示。"""
    cfg = cfg or load_config()
    be = backend_for(cfg["backend"])
    with tempfile.TemporaryDirectory(prefix="offsite-manifest-", dir=_workroot()) as tmp:
        gen, manifest = _remote_manifest(be, cfg, Path(tmp))
    rng = random.Random(seed)
    groups = [g for g in manifest["groups"] if g["objects"]]
    if not groups:
        raise BackupError("最新一代冇任何組可以還原")
    picked = rng.sample(groups, min(n_groups, len(groups)))
    estimate = max((sum(o["bytes"] for o in g["objects"]) + sum(f[1] for f in g["files"])
                    for g in picked), default=0)
    work = Path(tempfile.mkdtemp(prefix="offsite-drill-", dir=_workroot(estimate)))
    try:
        base_of = {_safe(item[0]): item[1] for item in (SOURCES if sources is None else sources)}
        results = []
        for g in picked:
            gdir = work / "dl"
            gdir.mkdir()
            parts = []
            for i, o in enumerate(g["objects"]):
                p = gdir / f"part.{i:03d}"
                be.get(o["key"], p)
                if _sha256(p) != o["sha256"]:
                    raise BackupError(f"{o['key']} sha256 對唔上")
                parts.append(p)
            out = work / "restore"
            unpack(parts, cfg["key_file"], out)
            restored = {f.relative_to(out).as_posix(): f for f in _walk(out)}
            missing = [f[0] for f in g["files"] if f[0] not in restored]
            size_bad = [f[0] for f in g["files"] if f[0] in restored and restored[f[0]].stat().st_size != f[1]]
            # 內容抽查：來源冇郁過（大細＋mtime 一樣）嘅檔，逐 byte hash 比較（最多 50 個）
            prefixes = [prefix for prefix in base_of if g["name"].startswith(prefix + "/")]
            base = base_of[max(prefixes, key=len)] if prefixes else None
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
        if backup_incomplete:
            report["backup_incomplete"] = True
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
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _previous_files(be, cfg, old: dict, current: list[list]) -> list[list]:
    """沿用舊包就要配返舊清單，否則還原演練會搵一啲從來冇打包過嘅檔。讀唔到上一代 → 用而家清單（舊行為）。"""
    try:
        with tempfile.TemporaryDirectory(prefix="offsite-prev-") as tmp:
            _, manifest = _remote_manifest(be, cfg, Path(tmp))
        for group in manifest.get("groups") or []:
            if group.get("name") == old.get("name") and group.get("objects") == old.get("objects"):
                return group["files"]
    except (BackupError, OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        print(f"⚠️ 讀唔到上一代清單（{old.get('name')}）：{exc}", file=sys.stderr)
    return current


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
    work = Path(tempfile.mkdtemp(prefix="offsite-restore-", dir=_workroot()))
    try:
        gen, manifest = _remote_manifest(be, cfg, work, generation)
        groups = [g for g in manifest["groups"] if g["objects"] and (group is None or g["name"] == group)]
        if not groups:
            raise BackupError(f"冇組可以還原（group={group}）")
        files = 0
        for g in groups:
            gdir = work / "dl"
            gdir.mkdir()
            parts = []
            for i, o in enumerate(g["objects"]):
                p = gdir / f"part.{i:03d}"
                be.get(o["key"], p)
                if _sha256(p) != o["sha256"]:
                    raise BackupError(f"{o['key']} sha256 對唔上")
                parts.append(p)
            prefix = g["name"].split("/", 1)[0]
            unpack(parts, cfg["key_file"], dest / prefix)
            files += len(g["files"])
            shutil.rmtree(gdir)
        return {"generation": gen, "groups": len(groups), "files": files, "dest": str(dest)}
    finally:
        shutil.rmtree(work, ignore_errors=True)


# ---------------------------------------------------------------- status

def _drill_due(now: datetime) -> datetime:
    """最近一個寬限已過嘅星期日 04:00（悉尼）演練班，回 UTC 時間。

    逐日用悉尼牆鐘砌 04:00 再轉 UTC（唔用固定時差），寬限用絕對時間加，夏令時前後都啱。"""
    tz = ZoneInfo(DRILL_TZ)
    local = now.astimezone(tz)
    day = local.date() - timedelta(days=(local.weekday() - DRILL_WEEKDAY) % 7)
    while True:
        slot = datetime(day.year, day.month, day.day, DRILL_HOUR, tzinfo=tz).astimezone(timezone.utc)
        if slot + timedelta(hours=DRILL_GRACE_HOURS) <= now:
            return slot
        day -= timedelta(days=7)


def _state_valid() -> bool | None:
    """狀態檔：冇檔 = None（未跑過，唔當壞）；讀唔到／唔係 JSON object = False。淨讀本機。"""
    try:
        raw = STATE.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except (OSError, ValueError):      # 含 UnicodeDecodeError（非 UTF-8）
        return False
    try:
        return isinstance(json.loads(raw), dict)
    except ValueError:
        return False


def _last_attempt_state(now: datetime) -> str | None:
    """最近一次 attempt（用 offsite_receipt.latest，同 job_freshness 同一套）：ok／failed／running／invalid；
    冇紀錄 = None。只補一樣：running 但 pid 已死 = 中途被殺，當 invalid。"""
    from offsite_receipt import latest
    root = Path(os.environ.get("WONGCHOI_CONTROL_STATE_ROOT", HOME / "WongChoiData" / "WongChoiControl"))
    rec = latest(root, now.timestamp())
    if rec is None:
        return None
    if rec["state"] != "running":
        return rec["state"]
    try:
        pid = json.loads(Path(rec["path"]).read_text(encoding="utf-8")).get("pid")
        os.kill(int(pid), 0)
    except PermissionError:
        return "running"                # 活住但屬別人
    except (OSError, ValueError, TypeError, OverflowError, AttributeError):
        return "invalid"
    return "running"


def status(now: datetime | None = None) -> dict:
    """健康檢查用：configured／fresh／drill（drill_overdue：未演練過 = None，照舊由 last_drill_ok 報）。
    state_valid／last_attempt_state 由本機檔案得出。"""
    now = now or datetime.now(timezone.utc)
    state = read_state()
    prof = None
    try:
        cfg = load_config()
        ident = json.dumps([cfg["backend"], _key_fingerprint(cfg["key_file"])], separators=(",", ":"))
        prof = (state.get("profiles") or {}).get(ident)
    except Exception:
        pass
    # 只信目前配置（目的地＋鑰匙）對應嘅 profile；其他 profile／頂層舊狀態一律唔算
    prof = prof or {}
    drill = prof.get("last_drill")
    out = {"configured": CONFIG.exists(), "backend": prof.get("backend"),
           "last_success": prof.get("last_success"), "generations": len(prof.get("generations") or []),
           "last_drill_ok": (drill or {}).get("ok"),
           "last_drill_at": (drill or {}).get("at"),
           "last_drill_backup_incomplete": bool((drill or {}).get("backup_incomplete"))}
    out["state_valid"] = _state_valid()
    out["last_attempt_state"] = _last_attempt_state(now)
    if out["last_success"]:
        age = (now - datetime.fromisoformat(out["last_success"])).total_seconds() / 3600
        out["age_hours"] = round(age, 1)
        out["fresh"] = age <= STALE_HOURS
    else:
        out["fresh"] = False
    out["drill_overdue"] = None
    if out["last_drill_ok"] is not None:      # 有演練紀錄；時間缺漏或者讀唔到都當逾期
        due = _drill_due(now)
        out["drill_due_at"] = due.isoformat()
        try:
            at = datetime.fromisoformat(str(out["last_drill_at"]))
            if at.tzinfo is None:          # 演練一律寫 UTC；冇時區當 UTC
                at = at.replace(tzinfo=timezone.utc)
            out["drill_overdue"] = at < due
        except ValueError:
            out["drill_overdue"] = True    # 時間讀唔到 = 證明唔到有按時演練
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
    r.add_argument("--partial-exit-code", action="store_true", help="已發布但有遺漏時返回 3（排程用）")
    d = sub.add_parser("drill")
    d.add_argument("--groups", type=int, default=3)
    d.add_argument("--notify", action="store_true")
    d.add_argument("--backup-incomplete", action="store_true",
                   help="當日備份未完全成功，照做演練並喺報告標明（排程用）")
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
            display = dict(res)
            if "unreadable_directories" in display:
                display["unreadable_directories"] = display["unreadable_directories"][:5]
            print(json.dumps(display, ensure_ascii=False, indent=1))
            warnings = []
            if res.get("unreadable_directories"):
                paths = ", ".join(res["unreadable_directories"][:5])
                warnings.append(f"有目錄讀唔到：{paths}")
            if res.get("failed_groups"):
                names = ", ".join(f["name"] for f in res["failed_groups"][:5])
                warnings.append(f"部分失敗：{len(res['failed_groups'])} 組（{names}）")
            if warnings:
                if a.notify:
                    _notify("⚠️ 異地備份" + "；".join(warnings))
                return 3 if a.partial_exit_code and not a.dry_run else 2
        elif a.cmd == "drill":
            rep = cmd_drill(a.groups, backup_incomplete=a.backup_incomplete)
            print(json.dumps(rep, ensure_ascii=False, indent=1))
            partial = "（當日備份未完全成功，演練嘅係遠端最新一代）" if a.backup_incomplete else ""
            if partial:
                print(f"⚠️ 還原演練{'通過' if rep['ok'] else '失敗'}{partial}", file=sys.stderr)
            if not rep["ok"]:
                if a.notify:
                    _notify(f"⚠️ 異地備份還原演練失敗{partial}（{rep['generation']}）：{rep['groups']}")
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
            partial = "（當日備份未完全成功，演練嘅係遠端最新一代）" if a.cmd == "drill" and a.backup_incomplete else ""
            _notify(f"⚠️ 異地備份 {a.cmd} 失敗{partial}：{exc}")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
