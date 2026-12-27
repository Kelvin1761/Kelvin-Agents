"""Central, cross-platform path config for the Wong Choi engines.

Two roots, deliberately separated so code and data can live in different places
(e.g. code in a local git clone, data on Google Drive):

    PROJECT_ROOT  - where THIS repo is checked out (the code). Auto-detected as the
                    folder containing this file.
    DATA_ROOT     - where the large data / analysis folders live. Resolved from,
                    in order:
                      1. env var  WONGCHOI_DATA_ROOT
                      2. a one-line file  <PROJECT_ROOT>/.wongchoi_data_root
                      3. PROJECT_ROOT      (data co-located with code)

Each machine sets its own DATA_ROOT (macOS -> its Google Drive path, Windows ->
its Google Drive path), so the engines run unchanged on either OS.

AU_RACING and HK_RACING are additionally relocatable on their own. 2026-08-05:
the AU tree moved to local disk on the Mac
because a launchd-spawned process is a different TCC context from Terminal and
cannot read CloudStorage — `AU_RACING.iterdir()` raised `PermissionError:
Operation not permitted` and every scheduled run died in preflight. Tennis solved
the same problem on 2026-07-14 by running from local disk.

Measured 2026-08-05, three identical launchd probes on the Drive AU path — the
permissions are partial, not all-or-nothing:

    iterdir()      PermissionError (errno 1)
    read_bytes()   PermissionError (errno 1)
    stat()         OK
    write+unlink   OK

So `.is_dir()` / `.exists()` are USELESS as reachability probes from a scheduled
context: they are stat() calls and succeed on a path the same process cannot
list or read. Probe by attempting the real operation.

WONGCHOI_AU_MIRROR_ROOT is the other half of the split: the engine reads and
writes local disk, then copies reports back to the Drive folder so Kelvin keeps
reading analysis where he always has. That mirror only stats and writes, which is
exactly the half of the API launchd is allowed, so it works from the scheduler
too. It stays best-effort regardless — a mirror failure must never fail a run
whose analysis already succeeded.

HKJC gained its own unattended scheduler in 2026-08.  It therefore uses the
same local-primary / Drive-mirror pattern when `WONGCHOI_HK_DATA_ROOT` (or
`.wongchoi_hk_data_root`) is configured.  Existing historical placeholders do
not have to be downloaded before the next-season forward pipeline can run.

Usage from any script:
    import sys; sys.path.insert(0, str(PROJECT_ROOT))   # PROJECT_ROOT already known
    from wongchoi_paths import DATA_ROOT, HORSE_RACE_ANALYSIS, new_analysis_dir
"""
from __future__ import annotations

import json
from datetime import date
import os
import stat as stat_module
import sys
from pathlib import Path
from uuid import uuid4

PROJECT_ROOT: Path = Path(__file__).resolve().parent

COLD_CACHE_ROOT = Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/cold-cache')
_cold_warned = False


def cold_local_root(tier: str) -> Path:
    if tier == 'sportsbetform':
        primary = Path(os.environ.get('WC_PRIMARY_REPO_ROOT') or Path.home() / 'Antigravity-repo')
        return Path(os.environ.get('WC_SB_CACHE') or primary / '.agents/skills/au_racing/.sportsbet_cache').expanduser().resolve()
    if tier == 'espn_http':
        root = Path(os.environ.get('WC_NBA_ESPN_HTTP_DIR') or Path.home() / '.cache/wongchoi/espn_http')
        return Path(os.environ.get('WC_NBA_ESPN_HTTP_RESPONSES_DIR') or root / 'responses').expanduser().resolve()
    raise ValueError(f'unknown cold tier: {tier}')


def _cold_target(path: Path, tier: str) -> Path | None:
    try:
        relative = Path(path).resolve().relative_to(cold_local_root(tier))
    except ValueError:
        return None
    return COLD_CACHE_ROOT / tier / relative


def _cold_warn(why: str) -> None:
    global _cold_warned
    if not _cold_warned:
        print(f'⚠️ 冷層 cache 外置碟{why}，冷資料暫時讀唔到', file=sys.stderr)
        _cold_warned = True


def _cold_online(tier: str) -> bool:
    mount = Path('/Volumes/Kelvin Hardisk 1')
    online = os.path.ismount(mount)
    if not online and (cold_local_root(tier) / '.cold-tier.json').is_file():
        _cold_warn('未掛載')
    return online


def cold_file(path: Path, tier: str) -> Path:
    local = Path(path)
    try:
        relative = local.relative_to(COLD_CACHE_ROOT / tier)
        local = cold_local_root(tier) / relative
    except ValueError:
        pass
    if local.is_file():
        return local
    target = _cold_target(local, tier)
    try:
        if target is not None and _cold_online(tier) and target.is_file():
            with target.open('rb') as handle:   # macOS 可以 stat 到但讀唔到，要真讀一下先信
                handle.read(1)
            return target
    except OSError as exc:                      # 排程冇外置碟權限：當 miss，照重新抓，唔好令成個 run 死
        _cold_warn(f'讀唔到（{exc}）')
    return local


def cold_glob(folder: Path, pattern: str, tier: str) -> list[Path]:
    folder = Path(folder)
    found = {p.name: p for p in folder.glob(pattern)}
    target = _cold_target(folder, tier)
    if target is not None and _cold_online(tier):
        try:
            for n, path in enumerate(target.glob(pattern)):
                if n == 0:                      # 同 cold_file 一樣：列到檔名唔代表讀到
                    with path.open('rb') as handle:
                        handle.read(1)
                found.setdefault(path.name, path)
        except OSError as exc:
            _cold_warn(f'讀唔到（{exc}）')
    return list(found.values())


def is_materialized_file(path: Path) -> bool:
    """True only when a regular file has local, readable bytes.

    File Provider/TCC can expose a non-zero ``stat`` result (and even allocated
    blocks) while denying the actual read.  Scheduled pipelines care about the
    latter, so probe one byte instead of treating metadata as reachability.
    """
    target = Path(path)
    try:
        info = target.stat()
    except OSError:
        return False
    blocks = getattr(info, "st_blocks", None)
    has_local_bytes = (
        stat_module.S_ISREG(info.st_mode)
        and info.st_size > 0
        and not (blocks == 0 and info.st_size > 0)
    )
    if not has_local_bytes:
        return False
    try:
        with target.open("rb") as handle:
            return bool(handle.read(1))
    except OSError:
        return False


def _resolve_root(env_var: str, cfg_name: str, default: Path) -> Path:
    """env var, then a one-line <PROJECT_ROOT>/<cfg_name> file, then `default`.

    The file read is guarded: on a checkout whose PROJECT_ROOT is itself on
    cloud storage, `is_file()` can raise rather than return False.
    """
    env = os.environ.get(env_var)
    if env and env.strip():
        return Path(env.strip()).expanduser()
    cfg = PROJECT_ROOT / cfg_name
    try:
        if cfg.is_file():
            line = cfg.read_text(encoding="utf-8").strip()
            if line:
                return Path(line).expanduser()
    except OSError:
        pass
    return default


DATA_ROOT: Path = _resolve_root("WONGCHOI_DATA_ROOT", ".wongchoi_data_root", PROJECT_ROOT)

# --- Per-sport analysis homes (new naming) ----------------------------------
HORSE_RACE_ANALYSIS: Path = DATA_ROOT / "Wong Choi Horse Race Analysis"
NBA_ANALYSIS: Path = _resolve_root(
    "WONGCHOI_NBA_DATA_ROOT",
    ".wongchoi_nba_data_root",
    DATA_ROOT / "Wong Choi NBA Analysis",
)
TENNIS_ANALYSIS: Path = DATA_ROOT / "Wong Choi Tennis Analysis"


def tennis_analysis_root(data_root=None) -> Path:
    """Use the data root for seals and witnesses, warning on stale overrides."""
    base = Path(data_root) if data_root is not None else DATA_ROOT
    target = base / "Wong Choi Tennis Analysis"
    override = os.environ.get("TENNIS_ANALYSIS_OUTPUT_ROOT") if data_root is None else None
    if override and Path(override).expanduser().resolve() != target.resolve():
        print(f"Warning: TENNIS_ANALYSIS_OUTPUT_ROOT={Path(override).expanduser()} "
              f"differs from data root path {target}; using {target}", file=sys.stderr)
    return target


# Internal sub-structure preserved from the old Archive_Race_Analysis layout.
# AU is separately relocatable so the launchd-driven AU pipeline can run entirely
# off local disk while HK stays on Drive — see the module docstring.
AU_RACING: Path = _resolve_root(
    "WONGCHOI_AU_DATA_ROOT", ".wongchoi_au_data_root", HORSE_RACE_ANALYSIS / "AU_Racing"
)
HK_RACING: Path = _resolve_root(
    "WONGCHOI_HK_DATA_ROOT", ".wongchoi_hk_data_root", HORSE_RACE_ANALYSIS / "HK_Racing"
)

# Where to copy AU reports after a run so the Drive folder does not silently go
# stale once AU_RACING lives on local disk. None = no mirroring configured.
# Resolved like the roots above (env var, then dotfile) so a run started straight
# from `au_daily_schedule.py` mirrors too, not only one launched via
# run_au_daily_schedule.sh — otherwise manual runs would be the ones that skip it.
_AU_MIRROR_UNSET = Path("__wongchoi_au_mirror_unset__")
_au_mirror = _resolve_root(
    "WONGCHOI_AU_MIRROR_ROOT", ".wongchoi_au_mirror_root", _AU_MIRROR_UNSET
)
AU_RACING_MIRROR: Path | None = None if _au_mirror == _AU_MIRROR_UNSET else _au_mirror

_HK_MIRROR_UNSET = Path("__wongchoi_hk_mirror_unset__")
_hk_mirror = _resolve_root(
    "WONGCHOI_HK_MIRROR_ROOT", ".wongchoi_hk_mirror_root", _HK_MIRROR_UNSET
)
HK_RACING_MIRROR: Path | None = None if _hk_mirror == _HK_MIRROR_UNSET else _hk_mirror

HKJC_DRAW_STATS_SEED: Path = PROJECT_ROOT / ".agents" / "scripts" / "hkjc_draw_stats.json"
SB_ARCHIVE_MEETING_IDS_SEED: Path = (
    PROJECT_ROOT / ".agents" / "skills" / "au_racing" / "data" / "sb_archive_meeting_ids.json"
)


def control_state_root() -> Path:
    """回傳 WongChoiControl 狀態目錄，確保排程執行期快取永遠寫喺 git 工作樹外面。

    解析次序：
    1. 環境變數 ``WONGCHOI_CONTROL_STATE_ROOT``
    2. 環境變數 ``WONGCHOI_DATA_ROOT`` 下嘅 ``WongChoiControl``
    3. ``<PROJECT_ROOT>/.wongchoi_data_root`` 標記檔下嘅 ``WongChoiControl``
    4. 本機預設 ``~/WongChoiData/WongChoiControl``（唔跌返 ``PROJECT_ROOT``，避免令排程 checkout 變 dirty）
    """
    ctrl_env = os.environ.get("WONGCHOI_CONTROL_STATE_ROOT")
    if ctrl_env and ctrl_env.strip():
        return Path(ctrl_env.strip()).expanduser()
    data_env = os.environ.get("WONGCHOI_DATA_ROOT")
    if data_env and data_env.strip():
        return Path(data_env.strip()).expanduser() / "WongChoiControl"
    cfg = PROJECT_ROOT / ".wongchoi_data_root"
    try:
        if cfg.is_file():
            line = cfg.read_text(encoding="utf-8").strip()
            if line:
                return Path(line).expanduser() / "WongChoiControl"
    except OSError:
        pass
    return Path.home() / "WongChoiData" / "WongChoiControl"


def runtime_cache_dir() -> Path:
    """回傳排程執行期快取目錄（``<WongChoiControl>/runtime_cache``）。"""
    return control_state_root() / "runtime_cache"


def runtime_cache_path(filename: str) -> Path:
    """回傳指定檔名喺執行期快取目錄內嘅寫入路徑（唔會主動建立目錄）。"""
    return runtime_cache_dir() / filename


def resolve_runtime_cache_read(cache_path: Path, seed_path: Path) -> Path:
    """解析執行期快取讀取路徑：cache 存在且非空優先讀 cache，否則後備讀 repo seed。"""
    cache = Path(cache_path)
    try:
        if cache.is_file() and cache.stat().st_size > 0:
            return cache
    except OSError:
        pass
    return Path(seed_path)


def atomic_write_text(path: Path, content: str, encoding: str = "utf-8") -> Path:
    """用同目錄暫存檔加 ``os.replace`` 原子寫入文字檔，避免半寫損毀原有快取。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{target.name}.{os.getpid()}.{uuid4().hex}.tmp")
    try:
        tmp.write_text(content, encoding=encoding)
        os.replace(tmp, target)
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
    return target


def hkjc_draw_stats_cache_path() -> Path:
    """HKJC 檔位統計執行期快取寫入路徑（寫去資料根，唔再寫 repo 追蹤檔）。"""
    return runtime_cache_path("hkjc_draw_stats.json")


def hkjc_draw_stats_read_path(seed_path: Path | None = None) -> Path:
    """HKJC 檔位統計讀取路徑：優先讀 runtime cache，冇就退返 repo seed。"""
    cache = hkjc_draw_stats_cache_path()
    if not cache.parent.parent.parent.is_dir():
        print("⚠️ 檔位統計資料根不可用，改用 repo seed")
    return resolve_runtime_cache_read(
        cache,
        seed_path or HKJC_DRAW_STATS_SEED,
    )


def sb_archive_meeting_ids_cache_path() -> Path:
    """AU Sportsbet 場次對應表執行期快取寫入路徑（寫去資料根，唔再寫 repo 追蹤檔）。"""
    return runtime_cache_path("sb_archive_meeting_ids.json")


def collapse_postponed_sb_meetings(mapping: dict, *, quiet: bool = False) -> dict:
    """只合併日期相近、同一 meeting 同完整 race 清單嘅改期。"""
    result = dict(mapping)
    groups = {}
    for key, value in mapping.items():
        if not isinstance(value, dict) or not value.get("meetingId") or not value.get("races"):
            continue
        try:
            day = date.fromisoformat(value["date"])
            identity = (str(value["meetingId"]), tuple(value["races"]))
            groups.setdefault(identity, []).append((day, key))
        except (KeyError, TypeError, ValueError):
            continue
    for entries in groups.values():
        for (old_day, old), (new_day, new) in zip(sorted(entries), sorted(entries)[1:]):
            if 0 < (new_day - old_day).days <= 14 and old in result:
                del result[old]
                if not quiet:
                    print(f"Sportsbet 場次改期：{old} → {new}")
    return result


def sb_archive_meeting_ids_read_path(seed_path: Path | None = None) -> Path:
    """Validate the cache and repair incomplete entries against the repository seed."""
    seed = Path(seed_path or SB_ARCHIVE_MEETING_IDS_SEED)
    cache = sb_archive_meeting_ids_cache_path()
    base = _read_sb_mapping(seed)
    if not cache.exists():
        return seed
    try:
        data = json.loads(cache.read_text(encoding="utf-8"))
        valid = isinstance(data, dict) and all(_valid_sb_entry(k, v) for k, v in data.items())
        expected = collapse_postponed_sb_meetings({**base, **data}, quiet=True) if valid else {}
        if valid and expected.keys() <= data.keys():
            return cache
        partial = {k: v for k, v in data.items() if _valid_sb_entry(k, v)} if isinstance(data, dict) else {}
    except (OSError, UnicodeError) as exc:
        print(f"⚠️ Sportsbet mapping cache 讀取失敗，改用 seed：{exc}")
        return seed
    except ValueError:
        partial = {}
    print(f"⚠️ Sportsbet mapping cache 不完整或損毀：{cache}；合併 repo seed")
    base.update(partial)
    base = collapse_postponed_sb_meetings(base)
    try:
        atomic_write_text(cache, json.dumps(base, ensure_ascii=False, separators=(",", ":")))
        return cache
    except OSError as exc:
        print(f"⚠️ 修復 cache 失敗，改用 seed：{exc}")
        return seed


def _valid_sb_entry(key, value) -> bool:
    return (isinstance(key, str) and isinstance(value, dict)
            and all(isinstance(value.get(k), str) for k in ("date", "slug", "meetingId"))
            and isinstance(value.get("races"), list)
            and all(isinstance(race, str) for race in value["races"]))


def _read_sb_mapping(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not all(_valid_sb_entry(k, v) for k, v in data.items()):
        raise ValueError(f"Invalid Sportsbet mapping: {path}")
    return data


def au_historical_results_csv(root: Path | None = None) -> Path:
    """Resolve the freshest canonical AU results corpus, including mirror fallback.

    Google Drive FileProvider can leave the canonical name as an undeletable,
    dataless placeholder.  The scheduler then writes the current bytes to the
    deterministic `.latest.csv` sibling.  Local-primary machines keep using the
    canonical name; Drive/Windows readers automatically choose the newer file.
    """
    base = Path(root or AU_RACING)
    canonical = base / "AU_Historical_Raw_Race_Results.csv"
    latest = base / "AU_Historical_Raw_Race_Results.latest.csv"
    candidates: list[tuple[float, int, Path]] = []
    for path in (canonical, latest):
        try:
            stat = path.stat()
            if path.is_file() and stat.st_size > 0:
                candidates.append((stat.st_mtime, stat.st_size, path))
        except OSError:
            continue
    if not candidates:
        return canonical
    return max(candidates, key=lambda item: (item[0], item[1]))[2]


# Settled meetings' pre-race snapshots move to the external disk (2026-11-02,
# `.agents/scripts/offload_prediction_snapshots.py`) — they were 3.1GB of the
# Mac's 6.5GB data root. The meeting keeps a marker file in place of the
# folder. Never a symlink: an unplugged disk would make every reader see an
# empty folder and silently skip the meeting.
SNAPSHOT_ARCHIVE_ROOT: Path = Path(
    os.environ.get("WC_SNAPSHOT_ARCHIVE_ROOT")
    or "/Volumes/Kelvin Hardisk 1/WongChoi-Archive/prediction-snapshots"
)
SNAPSHOT_OFFLOAD_SUFFIX = ".offloaded.json"


class SnapshotArchiveOffline(RuntimeError):
    """A meeting's snapshots were offloaded but the archive cannot be read."""


def snapshot_offload_marker(meeting_dir: Path, name: str = "_prediction_snapshots") -> Path:
    return Path(meeting_dir) / f"{name}{SNAPSHOT_OFFLOAD_SUFFIX}"


def _validate_offload_marker_path(marker: Path) -> Path:
    marker = Path(marker).absolute()
    try:
        mode = marker.lstat().st_mode
    except FileNotFoundError:
        return marker
    if stat_module.S_ISLNK(mode):
        raise ValueError(f"symlink rejected: {marker}")
    return marker


def read_snapshot_offload_marker(marker: Path) -> dict:
    """Read a regular marker without following a final-component symlink."""
    marker = _validate_offload_marker_path(marker)
    fd = os.open(marker, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        if not stat_module.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError(f"marker is not a regular file: {marker}")
        with os.fdopen(fd, encoding="utf-8") as stream:
            fd = -1
            return json.load(stream)
    finally:
        if fd != -1:
            os.close(fd)


def is_snapshot_staging_dir(path: Path | str) -> bool:
    """快照根底下嘅隱藏目錄唔係正式快照。

    `immutable_snapshot` 先寫 `.snapshot-*.tmp`、寫齊 manifest 再原子改名；封存途中或中斷遺留嘅
    暫存目錄可能冇 manifest、亦可能已有 manifest 但未改名。所有遍歷快照根嘅讀者都用呢個排除。
    """
    return Path(path).name.startswith(".")


def snapshot_offload_relative_path(marker: Path) -> Path:
    """Validate and return the relative archive path in an offload marker."""
    try:
        relpath = read_snapshot_offload_marker(marker)["archive_relpath"]
        rel = Path(relpath)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise SnapshotArchiveOffline(f"unreadable offload marker {marker}: {exc}") from exc
    if rel.is_absolute() or ".." in rel.parts or not rel.parts:
        raise SnapshotArchiveOffline(f"unsafe archive path in {marker}: {relpath!r}")
    return rel


def prediction_snapshot_dir(
    meeting_dir: Path,
    name: str = "_prediction_snapshots",
    archive_root: Path | None = None,
) -> Path:
    """Where a meeting's prediction snapshots live: local, or on the archive disk.

    Every reader of `<meeting>/_prediction_snapshots` goes through here.
    A meeting that never had snapshots gets its (missing) local path back, so
    callers keep their own "no snapshots" handling. An offloaded meeting whose
    archive copy is unreachable raises instead — that is a missing disk, not
    a meeting without snapshots.
    """
    local = Path(meeting_dir) / name
    marker = snapshot_offload_marker(meeting_dir, name)
    _validate_offload_marker_path(marker)
    if local.is_dir() or not marker.is_file():
        return local
    rel = snapshot_offload_relative_path(marker)
    target = Path(archive_root or SNAPSHOT_ARCHIVE_ROOT) / rel
    if not target.is_dir():
        raise SnapshotArchiveOffline(
            f"{Path(meeting_dir).name}: 快照已搬去外置碟 {target}，但讀唔到（外置碟未掛載？）"
        )
    return target


def hkjc_prediction_snapshot_dir(meeting_dir: Path, archive_root: Path | None = None) -> Path:
    """Resolve the HKJC snapshot tree with the same archive and offline handling as AU."""
    return prediction_snapshot_dir(meeting_dir, "Prediction_Snapshots", archive_root=archive_root)


def au_racing_is_relocated() -> bool:
    """True when AU_RACING has been moved out from under HORSE_RACE_ANALYSIS.

    Callers that walk HORSE_RACE_ANALYSIS (dashboard file watchers) need to know
    to watch the AU root as a second location.
    """
    return AU_RACING.parent != HORSE_RACE_ANALYSIS


def hkjc_racing_is_relocated() -> bool:
    """True when HKJC meetings use a local primary outside the shared Drive tree."""
    return HK_RACING.parent != HORSE_RACE_ANALYSIS


# NBA raw ML dataset (name unchanged by the rename, just relocated under DATA_ROOT)
NBA_ML_DATASET: Path = DATA_ROOT / "NBA_ML_Dataset"

_SPORT_HOMES = {
    "horse": HORSE_RACE_ANALYSIS,
    "au": AU_RACING,
    "hk": HK_RACING,
    "hkjc": HK_RACING,
    "nba": NBA_ANALYSIS,
    "tennis": TENNIS_ANALYSIS,
}


def analysis_home(sport: str) -> Path:
    """Return the 'Wong Choi <Sport> Analysis' home dir for a sport key."""
    try:
        return _SPORT_HOMES[sport.lower()]
    except KeyError:
        raise ValueError(f"unknown sport key: {sport!r} (use one of {sorted(_SPORT_HOMES)})")


def new_analysis_dir(sport: str, label: str) -> Path:
    """Create and return a fresh analysis subfolder for one run, named by `label`
    (e.g. a meeting/date label), under the sport's Wong Choi Analysis home.

    Example: new_analysis_dir("hk", "2026-06-25 Sha Tin R1-9")
             -> <DATA_ROOT>/Wong Choi Horse Race Analysis/HK_Racing/2026-06-25 Sha Tin R1-9/
    """
    d = analysis_home(sport) / label
    d.mkdir(parents=True, exist_ok=True)
    return d


# --- Files the engines hard-depend on (not in git — they live on DATA_ROOT) --
# Used by the bootstrap preflight so a new machine finds out NOW, rather than
# mid-scoring-run, that its Google Drive folder is not actually synced.
REQUIRED_DATA_FILES = {
    # AU: canonical results corpus (au_results_ingest, reflectors, evaluation harnesses)
    "AU draw bias (historical)": au_historical_results_csv(),
    "AU draw bias (backfill)": AU_RACING / "AU_Backfill_Race_Results.csv",
}


def check_data_root() -> list[str]:
    """Return a list of human-readable problems with the resolved DATA_ROOT.

    Empty list means everything the engines need is reachable. Each check is
    wrapped because a cloud-storage root can raise (not just return False) —
    macOS revoking CloudStorage access raises PermissionError from .exists().

    An unreachable DATA_ROOT no longer short-circuits the per-file checks: AU may
    have been moved out from under it (WONGCHOI_AU_DATA_ROOT), so "Drive is not
    readable in this context" and "the AU engine cannot run" are now separate
    facts and both are worth reporting.
    """
    problems: list[str] = []

    try:
        reachable, err = DATA_ROOT.is_dir(), None
    except OSError as exc:
        reachable, err = False, exc
    if err is not None:
        problems.append(f"DATA_ROOT is not readable ({err.__class__.__name__}): {DATA_ROOT}")
    elif not reachable:
        problems.append(
            f"DATA_ROOT does not exist: {DATA_ROOT}\n"
            "     Fix: set it in .wongchoi_data_root (one line) or the "
            "WONGCHOI_DATA_ROOT env var.\n"
            "     On Windows this is usually your Google Drive path, e.g.\n"
            '       G:\\My Drive\\Antigravity Shared\\Antigravity'
        )

    for label, path in REQUIRED_DATA_FILES.items():
        try:
            if not path.is_file():
                problems.append(f"missing [{label}]: {path}")
        except OSError as exc:
            problems.append(f"unreadable [{label}] ({exc.__class__.__name__}): {path}")

    return problems


if __name__ == "__main__":
    print("PROJECT_ROOT        :", PROJECT_ROOT)
    try:
        _dr_state = "(exists)" if DATA_ROOT.is_dir() else "(MISSING)"
    except OSError as _exc:
        # A launchd/cron context has no CloudStorage access at all — .is_dir()
        # raises here rather than returning False. Report it, do not traceback.
        _dr_state = f"(UNREADABLE: {_exc.__class__.__name__})"
    print("DATA_ROOT           :", DATA_ROOT, _dr_state)
    for name in ("HORSE_RACE_ANALYSIS", "NBA_ANALYSIS", "TENNIS_ANALYSIS",
                 "AU_RACING", "HK_RACING", "NBA_ML_DATASET"):
        p = globals()[name]
        try:
            state = "(exists)" if p.is_dir() else "(missing)"
        except OSError as exc:
            state = f"(UNREADABLE: {exc.__class__.__name__})"
        note = ""
        if name == "AU_RACING" and au_racing_is_relocated():
            note = "  <- relocated off DATA_ROOT"
        if name == "HK_RACING" and hkjc_racing_is_relocated():
            note = "  <- relocated off DATA_ROOT"
        print(f"{name:20}:", p, state + note)

    print(f"{'AU_RACING_MIRROR':20}:",
          AU_RACING_MIRROR if AU_RACING_MIRROR is not None else "(not configured)")
    print(f"{'HK_RACING_MIRROR':20}:",
          HK_RACING_MIRROR if HK_RACING_MIRROR is not None else "(not configured)")

    print()
    issues = check_data_root()
    if not issues:
        print("Data preflight     : OK — all required engine data files reachable.")
    else:
        print(f"Data preflight     : {len(issues)} PROBLEM(S)")
        for item in issues:
            print("  -", item)
        print()
        print("  HKJC scoring can fall back to neutral/tier ratings when cloud priors")
        print("  are unavailable; materialize the HKJC statistics files for the")
        print("  calibrated continuous jockey/trainer and combination priors.")
        print("  AU scoring needs the files above — they are gitignored and live")
        print("  on Google Drive. Install Google Drive Desktop, sign in, and set")
        print("  the 'Antigravity Shared' folder to 'Available offline'.")
