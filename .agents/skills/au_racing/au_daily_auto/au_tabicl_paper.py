#!/usr/bin/env python3
"""AU TabICL pre-race sealed paper forward runner (EXP-20261222-43).

- `prepare`: extracts exact v3 feature schema from formal scored `Race_*_Logic.json`
  and `Race_Start_Times.json` (never reads odds, SP, flucs, or results).
- `submit` / `run-day`: stages manifest + CSV in external-drive upload folder
  (never under WongChoiData/WongChoiControl) and submits one T4 Colab job per day
  via its own queue root.
- `collect`: write-once per-race seal before race start with full roster, features,
  engine scores, predictions, probabilities, timestamp, and SHA-256 digests.
- `settle` / `evaluate` / `status`: matches official results, handles withdrawals
  symmetrically, freezes the verdict once at >= 2,000 races AND >= 40 race days,
  and never exposes mid-trial win/loss rates before the verdict is frozen.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import fcntl
import hashlib
import json
import math
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import uuid
from collections import Counter, defaultdict
from contextlib import contextmanager, nullcontext
from pathlib import Path
from typing import Any, Iterable
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
AU_SKILL = HERE.parent
SKILLS = HERE.parents[1]
REPO = HERE.parents[3]
for _p in (REPO, REPO / ".agents/scripts", SKILLS, SKILLS / "shared_racing",
           SKILLS / "shared_racing/scripts", AU_SKILL / "au_wong_choi_auto/scripts"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

if str(SKILLS / "shared_wong_choi") not in sys.path:  # 排最後：入面有同名 colab_job.py，唔准頂替 .agents/scripts 嗰個
    sys.path.append(str(SKILLS / "shared_wong_choi"))
import rollback_verdict as rollback  # noqa: E402
from engine_score import engine_score, require_complete_delta  # noqa: E402
from au_tabicl_features import (  # noqa: E402
    DEFAULT_SEED,
    EXPERIMENT_ID,
    MIN_LOADED_RUNNERS,
    build_feature_row,
    check_forbidden_feature_columns,
    feature_columns,
    get_true_horse_name,
    logit_scalar,
    parse_distance_m,
    parse_float,
    parse_int,
    softmax,
)
from sportsbet_race_times import RACE_START_TIMES_FILE, venue_key  # noqa: E402

SYDNEY = ZoneInfo("Australia/Sydney")
FROZEN = HERE / "resources/au_tabicl_frozen.json"
CLOUD = HERE / "resources/au_tabicl_cloud.py"
DEFAULT_TRAIN = Path("/Volumes/Kelvin Hardisk 1/WongChoi-Archive/au-tabicl-paper")
ARCHIVE_VOLUME = Path("/Volumes/Kelvin Hardisk 1")
JOB_CATEGORY = "au_tabicl_prerace"
BLOCKED_PATH_TERMS = ("wongchoidata", "wongchoicontrol", "holdout", "_prediction_snapshots",
                      "prediction_snapshots", ".wongchoi_", ".env", ".key", "credentials",
                      "token", "secret", "betfair", ".ssh")
MEETING_NAME_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})\s+(.+?)\s+Race\s+\d+-\d+$")
ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
WITHDRAWN_TOKENS = frozenset({"SCR", "SCRATCHED", "LATE SCR", "LATE SCRATCHED", "W", "WV", "WX", "退出"})
ALIAS_MIN_OVERLAP = 0.70

TARGET_RACES = 2000
TARGET_DAYS = 40
DEFAULT_BOOTSTRAP = 10000
AUC_BOOTSTRAP = 2000
AUC_SEED = 7
AUC_GUARD = -0.0015
GOLD_GOOD_GUARD_PP = -1.0
DEFAULT_JOB_TIMEOUT = 900  # 正常 2-3 分鐘；留返時間等機位
DEFAULT_TOTAL_TIMEOUT = 2400
DEFAULT_RECOVER_TIMEOUT = 180
STALE_RUN_SECONDS = 3600
MAX_ATTEMPTS = 2


def now_utc() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def digest(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def no_duplicates(pairs):
    d = {}
    for k, v in pairs:
        if k in d:
            raise ValueError(f"duplicate JSON key: {k}")
        d[k] = v
    return d


def start_time(text: str) -> dt.datetime:
    value = dt.datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("race start must include timezone")
    return value


def _parse_timetable_start(raw: Any) -> dt.datetime:
    if isinstance(raw, bool) or raw is None:
        raise ValueError(f"invalid race start: {raw!r}")
    if isinstance(raw, (int, float)):
        if not math.isfinite(raw) or raw <= 0:
            raise ValueError(f"invalid epoch race start: {raw!r}")
        return dt.datetime.fromtimestamp(float(raw), dt.timezone.utc)
    if isinstance(raw, str) and raw.strip():
        return start_time(raw.strip()).astimezone(dt.timezone.utc)
    raise ValueError(f"invalid race start: {raw!r}")


def event_id(day: str, meeting: str, race_no: int | str) -> str:
    from au_daily_schedule import _venue_key
    match = MEETING_NAME_RE.fullmatch(str(meeting))
    venue = match.group(2) if match else str(meeting)
    key = _venue_key(venue)
    result = f"{day}|{key}|{race_no}"
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}\|[a-z0-9]+\|[1-9]\d*", result):
        raise ValueError("invalid_race_id")
    return result


def _seal_event_id(seal: dict[str, Any]) -> str:
    return event_id(str(seal["date"]), str(seal["meeting"]), int(seal["race_no"]))


def safe_seal_name(race_id: str) -> str:
    parts = race_id.split("|")
    if len(parts) == 3:
        slug = re.sub(r"[^A-Za-z0-9._-]+", "_", parts[1]).strip("_")
        return f"{slug}__R{parts[2]}.json"
    return hashlib.sha256(race_id.encode("utf-8")).hexdigest()[:24] + ".json"


def _meeting_list(meetings: Path | Iterable[Path]) -> list[Path]:
    if isinstance(meetings, (str, Path)):
        items = [Path(meetings)]
    else:
        items = [Path(m) for m in meetings]
    if not items:
        raise ValueError("no meetings provided")
    resolved = [m.resolve() for m in items]
    if len({str(p) for p in resolved}) != len(resolved):
        raise ValueError("duplicate meeting paths")
    return sorted(resolved, key=lambda p: p.name)


def _check_upload_dir_safe(upload_dir: Path) -> None:
    raw_l = str(upload_dir).lower()
    res_l = str(upload_dir.resolve()).lower()
    for term in BLOCKED_PATH_TERMS:
        if term in raw_l or term in res_l:
            raise ValueError(f"upload directory contains blocked path term {term!r}: {upload_dir}")


def _load_exclusions() -> dict[str, dict]:
    try:
        from corpus_exclusions import load_exclusions
        return load_exclusions("au")
    except Exception:
        return {}


def _expected_columns(frozen: dict[str, Any]) -> tuple[list[str], tuple[str, ...], tuple[str, ...]]:
    from au_racing_engine.matrix_mapper import MATRIX_KEYS
    from au_racing_engine.scoring import FEATURE_KEYS

    matrix_keys = tuple(MATRIX_KEYS)
    feature_keys = tuple(FEATURE_KEYS)
    cols = feature_columns(matrix_keys, feature_keys)
    frozen_cols = list(frozen.get("input_columns") or [])
    if frozen_cols != cols:
        raise ValueError("frozen input_columns do not match current AU engine schema")
    check_forbidden_feature_columns(cols)
    return cols, matrix_keys, feature_keys


def _clean_json_val(v: Any) -> Any:
    if v == "" or v is None:
        return None
    if isinstance(v, (int, str, bool)):
        return v
    fv = float(v)
    return fv if math.isfinite(fv) else None


def _meeting_logic_races(meeting: Path) -> list[str]:
    files = sorted(
        (p for p in Path(meeting).glob("Race_*_Logic.json") if re.fullmatch(r"Race_(\d+)_Logic\.json", p.name)),
        key=lambda p: int(p.stem.split("_")[1]),
    )
    return [str(int(p.stem.split("_")[1])) for p in files]


def _skip_meeting(meeting: Path, reason: str) -> list[dict[str, str]]:
    race_nos = _meeting_logic_races(meeting)
    if race_nos:
        return [{"meeting": meeting.name, "race": rno, "reason": reason} for rno in race_nos]
    return [{"meeting": meeting.name, "race": "*", "reason": reason, "level": "meeting"}]


def _skip_entries_to_missed(day: str, entries: Iterable[dict[str, str]]) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    for x in entries:
        item: dict[str, str] = {"race_id": f"{day}|{x['meeting']}|{x['race']}", "reason": x["reason"]}
        if x.get("level") == "meeting" or x.get("race") == "*":
            item["level"] = "meeting"
        out.append(item)
    return out


class NoEligibleRaces(ValueError):
    def __init__(self, message, skipped):
        super().__init__(message)
        self.skipped = skipped


def prepare(
    meetings: Path | Iterable[Path],
    out: Path,
    *,
    allow_paper_root: bool = False,
    clock=now_utc,
    races: set[int] | None = None,
) -> dict[str, Any]:
    """Deterministically build `prerace.csv` + `manifest.json` from scored Logic & start times."""
    meeting_dirs = _meeting_list(meetings)
    out = Path(out).resolve()
    data_root = (Path.home() / "WongChoiData").resolve()
    for m in meeting_dirs:
        if out == m or m in out.parents:
            raise ValueError("output must be outside meeting directory")
    if not allow_paper_root and (out == data_root or data_root in out.parents):
        raise ValueError("output must be outside WongChoiData")

    frozen_bytes = FROZEN.read_bytes()
    frozen = json.loads(frozen_bytes.decode("utf-8"), object_pairs_hook=no_duplicates)
    cols, matrix_keys, feature_keys = _expected_columns(frozen)
    exclusions = _load_exclusions()

    rows: list[dict[str, Any]] = []
    races_only, races = races, {}
    skipped_races: list[dict[str, str]] = []
    source_paths: list[Path] = [FROZEN]
    dates_seen: set[str] = set()

    for meeting in meeting_dirs:
        if not meeting.is_dir():
            raise ValueError(f"meeting directory missing: {meeting}")
        if meeting.name in exclusions:
            skipped_races.extend(_skip_meeting(meeting, "excluded_meeting"))
            continue
        m_match = MEETING_NAME_RE.match(meeting.name)
        if not m_match:
            raise ValueError(f"invalid AU meeting folder name: {meeting.name}")
        m_date, m_venue = m_match.group(1), m_match.group(2)
        if not ISO_DATE_RE.match(m_date):
            raise ValueError(f"invalid meeting date: {m_date}")
        dates_seen.add(m_date)

        times_path = meeting / RACE_START_TIMES_FILE
        if times_path.is_symlink():
            raise ValueError("timetable_symlink")
        if not times_path.is_file():
            skipped_races.extend(_skip_meeting(meeting, "missing_start_times"))
            continue
        try:
            timetable = json.loads(times_path.read_text(encoding="utf-8"), object_pairs_hook=no_duplicates)
            if venue_key(timetable.get("venue") or "") != venue_key(m_venue):
                raise ValueError(f"timetable venue mismatch for {meeting.name}")
            tt_races = timetable.get("races") or {}
            if not isinstance(tt_races, dict):
                raise ValueError(f"invalid timetable races in {meeting.name}")
            abandoned = {str(x) for x in timetable.get("abandoned") or []}
        except (OSError, ValueError, TypeError, KeyError) as exc:
            skipped_races.extend(_skip_meeting(meeting, str(exc)))
            continue
        source_paths.append(times_path)

        logic_files = sorted(
            (p for p in meeting.glob("Race_*_Logic.json") if re.fullmatch(r"Race_(\d+)_Logic\.json", p.name)),
            key=lambda p: int(p.stem.split("_")[1]),
        )
        if not logic_files:
            skipped_races.append({"meeting": meeting.name, "race": "*", "reason": "no_scored_races", "level": "meeting"})
            continue

        present = {p.stem.split("_")[1] for p in logic_files}
        if races_only is not None:      # 混合排名只重評幾場：唔好畀其他場次嘅時間或者資料卡住
            logic_files = [p for p in logic_files if int(p.stem.split("_")[1]) in races_only]
        for race_no in sorted(set(map(str, tt_races)) - present - abandoned if races_only is None else ()):
            skipped_races.append({"meeting": meeting.name, "race": race_no, "reason": "not_scored"})
        seen_race_nos: set[int] = set()
        for logic_path in logic_files:
            file_rno = int(logic_path.stem.split("_")[1])
            if logic_path.is_symlink():
                raise ValueError("logic_symlink")
            try:
                if str(file_rno) in abandoned:
                    skipped_races.append({"meeting": meeting.name, "race": str(file_rno), "reason": "abandoned"})
                    continue
                logic_bytes = logic_path.read_bytes()
                logic_sha = hashlib.sha256(logic_bytes).hexdigest()
                raw_logic = json.loads(logic_bytes.decode("utf-8"), object_pairs_hook=no_duplicates)
                ra = raw_logic.get("race_analysis")
                if not isinstance(ra, dict):
                    raise ValueError(f"{meeting.name} {logic_path.name}: missing race_analysis")
                ra_date = str(ra.get("date") or "").strip()[:10]
                # AU Logic 平時冇日期：有就一定要吻合；冇就靠官方時間表（場地當地日期＋場地名，下面必經）。
                if ra_date and ra_date != m_date:
                    raise ValueError(f"{meeting.name} {logic_path.name}: date mismatch ({ra_date} != {m_date})")
                race_no = parse_int(ra.get("race_number")) or file_rno
                if not race_no or race_no != file_rno or race_no in seen_race_nos:
                    raise ValueError(f"{meeting.name} {logic_path.name}: invalid or duplicate race number")
                seen_race_nos.add(race_no)

                if str(race_no) not in tt_races:
                    raise ValueError(f"{meeting.name} R{race_no}: missing race start time")
                from au_daily_schedule import _sealed_race_start_times
                sealed_times = json.loads(_sealed_race_start_times(meeting, clock(), times_path.read_bytes()))
                local_start = (sealed_times.get("races") or {}).get(str(race_no))
                if not local_start:
                    raise ValueError("invalid_local_start_date")
                start_dt = start_time(local_start)
                if clock() >= start_dt:
                    raise ValueError("race_already_started")

                horses = raw_logic.get("horses")
                if not isinstance(horses, dict) or not horses:
                    raise ValueError(f"{meeting.name} R{race_no}: missing horses")
                require_complete_delta([h.get("python_auto") or {} for h in horses.values() if isinstance(h, dict)])
                parsed_nums = [parse_int(n) for n in horses]
                if (any(not isinstance(h, dict) for h in horses.values())
                        or any(n is None or n <= 0 for n in parsed_nums)
                        or len(set(parsed_nums)) != len(parsed_nums)):
                    raise ValueError(f"{meeting.name} R{race_no}: invalid or duplicate horse numbers")

                if len(horses) < MIN_LOADED_RUNNERS:
                    skipped_races.append({"meeting": meeting.name, "race": str(race_no), "reason": "roster_lt_4"})
                    continue

                distance_m = parse_distance_m(ra.get("distance"))
                field_size = len(horses)
                race_id = event_id(m_date, meeting.name, race_no)
                if not re.fullmatch(r"\d{4}-\d{2}-\d{2}\|[a-z0-9]+\|[1-9]\d*", race_id):
                    raise ValueError("invalid_race_id")
                if race_id in races:
                    raise ValueError("duplicate_race_id")
                if digest(logic_path) != logic_sha:
                    raise ValueError("logic_changed_during_prepare")

                race_rows: list[dict[str, Any]] = []
                engine_raw: dict[str, float] = {}
                horse_names: dict[str, str] = {}
                features_map: dict[str, dict[str, Any]] = {}

                for hnum_key in sorted(horses, key=lambda k: int(parse_int(k) or 0)):
                    horse = horses[hnum_key]
                    parsed_hnum = int(parse_int(hnum_key) or 0)
                    pa = horse.get("python_auto")
                    if not isinstance(pa, dict):
                        raise ValueError(f"{meeting.name} R{race_no} #{parsed_hnum}: missing python_auto")
                    ability = pa.get("ability_score")
                    if ability is None or isinstance(ability, bool):
                        raise ValueError(f"{meeting.name} R{race_no} #{parsed_hnum}: missing ability_score")
                    ability_f = engine_score(pa)   # 模型輸入同紙上對照都要純引擎分，唔可以餵返混合分
                    if not math.isfinite(ability_f):
                        raise ValueError(f"{meeting.name} R{race_no} #{parsed_hnum}: non-finite ability_score")
                    ms = pa.get("matrix_scores")
                    fs = pa.get("feature_scores")
                    if not isinstance(ms, dict) or not isinstance(fs, dict):
                        raise ValueError(f"{meeting.name} R{race_no} #{parsed_hnum}: missing matrix/feature scores")
                    missing_m = [k for k in matrix_keys if k not in ms]
                    if missing_m:
                        raise ValueError(f"{meeting.name} R{race_no} #{parsed_hnum}: missing matrix keys {missing_m}")

                    # Never read odds, SP, flucs, or result fields from `horse`.
                    h_name = get_true_horse_name(horse)
                    row = build_feature_row(
                        race_id=race_id,
                        date_str=m_date,
                        horse_no=parsed_hnum,
                        horse_name=f"h{parsed_hnum}",
                        horse=horse,
                        ability_score=ability_f,
                        matrix_scores=ms,
                        feature_scores=fs,
                        matrix_keys=matrix_keys,
                        feature_keys=feature_keys,
                        distance_m=distance_m,
                        field_size=field_size,
                    )
                    race_rows.append(row)
                    engine_raw[str(parsed_hnum)] = round(ability_f, 6)
                    horse_names[str(parsed_hnum)] = h_name
                    features_map[str(parsed_hnum)] = {k: _clean_json_val(row[k]) for k in cols}

                rows.extend(race_rows)
                races[race_id] = {
                    "meeting": meeting.name,
                    "race_no": race_no,
                    "start_utc": start_dt.isoformat(),
                    "logic_path": str(logic_path),
                    "logic_sha256": logic_sha,
                    "engine_raw": engine_raw,
                    "horses": horse_names,
                    "features": features_map,
                }

            except (OSError, ValueError, TypeError, KeyError) as exc:
                skipped_races.append({"meeting": meeting.name, "race": str(file_rno), "reason": str(exc)})
                continue

    if not dates_seen and skipped_races:
        raise NoEligibleRaces("no eligible meetings", skipped_races)
    if len(dates_seen) != 1:
        raise ValueError(f"meetings must share one race date, got {sorted(dates_seen)}")
    if not rows or not races:
        reasons = "; ".join(x["reason"].replace("race_already_started", "race already started") for x in skipped_races)
        raise NoEligibleRaces("no eligible races to prepare: " + reasons, skipped_races)

    rows.sort(key=lambda r: (r["date"], r["race_id"], int(r["horse_no"])))
    race_date = rows[0]["date"]
    out.mkdir(parents=True, exist_ok=True)
    csv_path = out / "prerace.csv"
    manifest_path = out / "manifest.json"
    if csv_path.exists() or manifest_path.exists():
        raise FileExistsError("output already exists")

    with csv_path.open("x", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=cols)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: row[k] for k in cols})

    unique_sources = sorted({str(p): digest(p) for p in source_paths}.items())
    manifest = {
        "schema": "au-tabicl-manifest/v1",
        "experiment": EXPERIMENT_ID,
        "date": race_date,
        "meetings": [str(m) for m in meeting_dirs],
        "races": dict(sorted(races.items())),
        "skipped_races": skipped_races,
        "prerace_sha256": digest(csv_path),
        "source_sha256": dict(unique_sources),
        # 只交幾場先有呢欄：上載閘會照同一個範圍由來源重砌，再逐項比
        **({} if races_only is None else {"only_races": sorted(races_only)}),
    }
    with manifest_path.open("x", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False)
        f.write("\n")
    return manifest


def write_once(path: Path, data: dict[str, Any], before_publish=None) -> bool:
    """Publish complete JSON bytes exclusively; never overwrite an existing seal."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.parent / f".{uuid.uuid4().hex}.tmp"
    try:
        with temp.open("x", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, sort_keys=True, allow_nan=False)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        try:
            if before_publish is not None:
                before_publish()
            os.link(temp, path)
            return True
        except FileExistsError:
            return False
    finally:
        temp.unlink(missing_ok=True)


def write_atomic(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.parent / f".{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
    try:
        temp.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def record_failure(root: Path, ident: str, race_key: str, reason: str, clock=now_utc) -> None:
    tag = hashlib.sha256(reason.encode("utf-8")).hexdigest()[:16]
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", race_key)[:64]
    write_once(
        root / "failures" / ident / f"{safe}-{tag}.json",
        {"race_id": race_key, "reason": reason, "time": clock().isoformat()},
    )


def remove_withdrawals(seal: dict[str, Any], withdrawn: Iterable[str | int]) -> dict[str, dict[str, Any]]:
    """Symmetrically drop withdrawn runners and renormalize both engine_p and mix_p."""
    drop = {str(n) for n in withdrawn}
    horses = seal["horses"]
    if not drop <= set(horses):
        raise ValueError("unknown withdrawn horse")
    remaining = {n: dict(h) for n, h in horses.items() if n not in drop}
    if not remaining:
        raise ValueError("no remaining horses after withdrawals")
    for key in ("engine_p", "mix_p"):
        total = sum(float(h[key]) for h in remaining.values())
        if not math.isfinite(total) or total <= 0.0:
            raise ValueError(f"invalid distribution for {key}")
        for h in remaining.values():
            h[key] = float(h[key]) / total
    return remaining


def _verify_frozen_ready(frozen: dict[str, Any], train_dir: Path) -> list[Path]:
    if not frozen.get("frozen"):
        raise ValueError("au_tabicl_frozen.json is not frozen yet; run au_tabicl_freeze.py first")
    if digest(CLOUD) != frozen.get("cloud_sha256"):
        raise ValueError("au_tabicl_cloud.py hash mismatch")
    ew = frozen.get("engine_weight")
    bw = frozen.get("blend_weights")
    if (not isinstance(ew, (int, float)) or not math.isfinite(ew)
            or not isinstance(bw, list) or len(bw) != 2
            or not all(isinstance(v, (int, float)) and math.isfinite(v) for v in bw)):
        raise ValueError("invalid frozen weights")
    expected = frozen.get("training_sha256") or {}
    feature_names = sorted(n for n in expected if re.fullmatch(r"features_part_\d{3}\.csv\.gz", n))
    if not feature_names or set(expected) != set(feature_names) | {"train_labels.csv.gz"}:
        raise ValueError("invalid frozen training file list")
    paths: list[Path] = []
    for name in [*feature_names, "train_labels.csv.gz"]:
        p = train_dir / name
        if not p.is_file():
            raise FileNotFoundError(f"frozen training file unavailable (archive offline?): {p}")
        if digest(p) != expected[name]:
            raise ValueError(f"training hash mismatch: {name}")
        paths.append(p)
    return paths


def _cancel_pending_jobs(
    root: Path,
    queue=None,
    clock=now_utc,
    reason: str = "cancelled: verdict_frozen",
) -> list[str]:
    """Mark any pending queued jobs as cancelled/failed without starting Colab."""
    import colab_queue

    root = Path(root).resolve()
    if queue is None:
        if not (root / "queue").is_dir():
            return []
        q = colab_queue.Queue(root / "queue")
    else:
        q = queue
    if not (hasattr(q, "items") and hasattr(q, "move")):
        return []
    cancelled: list[str] = []
    ctx = q.lock() if hasattr(q, "lock") else nullcontext()
    try:
        with ctx:
            for path, job in list(q.items("pending")):
                if path is None:
                    continue
                job["status"] = "cancelled"
                job["cancelled"] = True
                job["error"] = reason
                job["cancelled_at"] = clock().isoformat()
                q.move(path, "failed", job)
                cancelled.append(str(job["id"]))
    except BlockingIOError:
        return cancelled
    return cancelled


def submit(
    meetings: Path | Iterable[Path],
    root: Path,
    *,
    train_dir: Path = DEFAULT_TRAIN,
    queue=None,
    clock=now_utc,
    upload_dir: Path | None = None,
    timeout: int = DEFAULT_JOB_TIMEOUT,
    races: set[int] | None = None,
) -> str:
    import colab_queue

    root = Path(root).resolve()
    if (root / "verdict.json").exists():
        _cancel_pending_jobs(root, queue=queue, clock=clock)
        raise ValueError("verdict_frozen")
    meeting_dirs = _meeting_list(meetings)
    train_dir = Path(train_dir)
    upload_dir = Path(upload_dir) if upload_dir is not None else train_dir / "uploads"
    _check_upload_dir_safe(upload_dir)
    if ARCHIVE_VOLUME in upload_dir.parents and not os.path.ismount(ARCHIVE_VOLUME):
        raise FileNotFoundError(f"upload archive offline: {upload_dir}")
    if not train_dir.is_dir() or not upload_dir.parent.is_dir():
        raise FileNotFoundError(f"upload archive unavailable: {upload_dir}")

    frozen = json.loads(FROZEN.read_text(encoding="utf-8"), object_pairs_hook=no_duplicates)
    train_paths = _verify_frozen_ready(frozen, train_dir)

    root.mkdir(parents=True, exist_ok=True)
    temp = Path(tempfile.mkdtemp(prefix=".prepare-", dir=root))
    try:
        manifest = prepare(meeting_dirs, temp, allow_paper_root=True, clock=clock, races=races)
        _record_missed(root, manifest["date"], _skip_entries_to_missed(manifest["date"], manifest["skipped_races"]), clock=clock)
        key = manifest["prerace_sha256"]
        manifest_key = digest(temp / "manifest.json")
        identity = hashlib.sha256((key + manifest_key).encode("ascii")).hexdigest()
        now = clock()
        if any(now >= start_time(r["start_utc"]) for r in manifest["races"].values()):
            raise ValueError("a race has already started")

        q = queue or colab_queue.Queue(root / "queue")
        with q.lock():
            for state in colab_queue.STATES:
                for _, job in q.items(state):
                    args = job.get("args") or {}
                    if args.get("job_category") == JOB_CATEGORY and args.get("input_sha256") == key:
                        rec_path = root / "submissions" / f"{job['id']}.json"
                        if not rec_path.is_file():
                            raise ValueError("identical job already exists in another paper root")
                        rec = json.loads(rec_path.read_text(encoding="utf-8"))
                        if rec.get("manifest_sha256") == manifest_key and state in ("pending", "running"):
                            return job["id"]
                        if (rec.get("manifest_sha256") == manifest_key and state == "done"
                                and all((root / "seals" / manifest["date"] / safe_seal_name(rid)).exists()
                                        for rid in rec.get("races", []))):
                            return job["id"]

            # Stage BOTH manifest.json and prerace.csv outside WongChoiData/WongChoiControl!
            upload = upload_dir / key / manifest_key
            upload.mkdir(parents=True, exist_ok=True)
            upload_csv = upload / "prerace.csv"
            upload_manifest = upload / "manifest.json"
            for name, dest in (("prerace.csv", upload_csv), ("manifest.json", upload_manifest)):
                src = temp / name
                if dest.exists():
                    if digest(dest) != digest(src):
                        raise ValueError(f"existing upload {name} differs")
                else:
                    shutil.copyfile(src, dest)

            first = min(r["start_utc"] for r in manifest["races"].values())
            args = {
                "script": str(CLOUD),
                "input": [*(str(p.resolve()) for p in train_paths), str(upload_csv)],
                "job_category": JOB_CATEGORY,
                "first_race_start": first,
                "prepare_manifest": str(upload_manifest),
                "input_sha256": key,
                "manifest_sha256": manifest_key,
                "gpu": "T4",
                "timeout": timeout,
                "pip": ["tabicl==2.2.1"],
                "output": ["/content/pred.csv", "/content/pred_meta.json"],
            }
            ident = "aut-" + identity
            if any((q.root / state / f"{ident}.json").exists() for state in colab_queue.STATES):
                ident = f"aut-{identity[:48]}-{uuid.uuid4().hex[:12]}"

            record = {
                "id": ident,
                "input_sha256": key,
                "manifest_sha256": manifest_key,
                "frozen_sha256": digest(FROZEN),
                "upload_dir": str(upload),
                "date": manifest["date"],
                "races": sorted(manifest["races"]),
            }
            rec_path = root / "submissions" / f"{ident}.json"
            if rec_path.exists() and json.loads(rec_path.read_text(encoding="utf-8")) != record:
                raise ValueError("submission record mismatch")
            write_once(rec_path, record)
            q.add(args, f"AU TabICL paper {manifest['date']}", 0, 1.0, 1, ident=ident)
            return ident
    finally:
        if temp.exists():
            shutil.rmtree(temp)


def read_predictions(path: Path) -> dict[str, dict[str, dict[str, float]]]:
    preds: dict[str, dict[str, dict[str, float]]] = {}
    with Path(path).open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        if reader.fieldnames != ["race_id", "horse_no", "p_win", "p_top3"]:
            raise ValueError("prediction columns mismatch")
        for row in reader:
            rid = str(row["race_id"] or "").strip()
            hnum = str(row["horse_no"] or "").strip()
            if not rid or not hnum.isdigit() or int(hnum) < 1:
                raise ValueError("invalid prediction identity")
            hnum = str(int(hnum))
            pw = float(row["p_win"])
            p3 = float(row["p_top3"])
            if (not math.isfinite(pw) or not 0.0 <= pw <= 1.0
                    or not math.isfinite(p3) or not 0.0 <= p3 <= 1.0):
                raise ValueError("invalid prediction probability")
            bucket = preds.setdefault(rid, {})
            if hnum in bucket:
                raise ValueError("duplicate prediction row")
            bucket[hnum] = {"p_win": pw, "p_top3": p3}
    return preds


@contextmanager
def collect_lock(root: Path):
    root.mkdir(parents=True, exist_ok=True)
    with (root / ".collect.lock").open("a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def _load_manifest_for_record(record: dict[str, Any]) -> tuple[Path, dict[str, Any]]:
    upload = Path(record["upload_dir"])
    manifest_path = upload / "manifest.json"
    csv_path = upload / "prerace.csv"
    if digest(FROZEN) != record["frozen_sha256"]:
        raise ValueError("frozen config hash mismatch")
    if digest(manifest_path) != record["manifest_sha256"] or digest(csv_path) != record["input_sha256"]:
        raise ValueError("input or manifest hash mismatch")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"), object_pairs_hook=no_duplicates)
    if manifest.get("prerace_sha256") != record["input_sha256"] or manifest.get("date") != record["date"]:
        raise ValueError("manifest identity mismatch")
    return upload, manifest


def collect(root: Path, queue=None, clock=now_utc) -> list[tuple[str, str, str]]:
    import colab_queue

    root = Path(root).resolve()
    if (root / "verdict.json").exists():
        _cancel_pending_jobs(root, queue=queue, clock=clock)
        return []
    q = queue or colab_queue.Queue(root / "queue")
    results: list[tuple[str, str, str]] = []
    sub_dir = root / "submissions"
    if not sub_dir.is_dir():
        return results

    with collect_lock(root):
        existing_ids = {_seal_event_id(s) for s in _load_seals(root) if s.get("date") and s.get("meeting") and s.get("race_no")}
        jobs: dict[str, tuple[str, dict[str, Any]]] = {}
        for state in colab_queue.STATES:
            try:
                items = q.items(state)
            except FileNotFoundError:
                items = []
            for _, job in items:
                jobs[job["id"]] = (state, job)

        frozen = json.loads(FROZEN.read_text(encoding="utf-8"), object_pairs_hook=no_duplicates)
        model_data = {
            "model": frozen["model"],
            "script_sha256": frozen["cloud_sha256"],
            "training_sha256": frozen["training_sha256"],
        }
        model_hash = hashlib.sha256(
            json.dumps(model_data, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()

        for record_path in sorted(sub_dir.glob("*.json")):
            record = json.loads(record_path.read_text(encoding="utf-8"))
            ident = record["id"]
            try:
                _upload, manifest = _load_manifest_for_record(record)
                state, job = jobs.get(ident, ("missing", {}))
                preds: dict[str, dict[str, dict[str, float]]] = {}
                meta: dict[str, Any] = {}
                error: str | None = None

                if state == "done":
                    outputs = job["attempt_outputs"]
                    files = {Path(x.partition(":")[0]).name: Path(x.partition(":")[2]) for x in outputs}
                    if set(files) != {"pred.csv", "pred_meta.json"}:
                        raise ValueError("queue outputs mismatch")
                    expected_dir = q.root / "results" / ident / f"attempt-{job['attempt_serial']}"
                    if any(p.parent != expected_dir or p.resolve() != p for p in files.values()):
                        raise ValueError("unsafe output path")
                    meta = json.loads(files["pred_meta.json"].read_text(encoding="utf-8"), object_pairs_hook=no_duplicates)
                    if (any(meta.get(k) != v for k, v in model_data.items())
                            or meta.get("model_sha256") != model_hash
                            or meta.get("input_sha256") != record["input_sha256"]
                            or meta.get("output_sha256") != digest(files["pred.csv"])):
                        raise ValueError("prediction provenance hash mismatch")
                    preds = read_predictions(files["pred.csv"])
                    if set(preds) - set(manifest["races"]):
                        raise ValueError("unexpected prediction race")
                elif state in ("failed", "missing"):
                    error = f"queue {state}: {job.get('error', 'no job')}"

                w_eng = float(frozen["engine_weight"])
                w_a, w_b = (float(x) for x in frozen["blend_weights"])

                for rid, data in sorted(manifest["races"].items()):
                    seal_path = root / "seals" / manifest["date"] / safe_seal_name(rid)
                    if seal_path.exists() or rid in existing_ids:
                        results.append((ident, rid, "sealed"))
                        continue
                    reason = error
                    if clock() >= start_time(data["start_utc"]):
                        reason = "race already started"
                    elif state in ("pending", "running"):
                        results.append((ident, rid, state))
                        continue
                    elif not reason and set(preds.get(rid, {})) != set(data["engine_raw"]):
                        reason = "missing or mismatched horses"
                    if reason:
                        record_failure(root, ident, rid, reason, clock)
                        _record_missed(root, manifest["date"], [{"race_id": rid, "reason": reason}], clock)
                        results.append((ident, rid, reason))
                        continue

                    numbers = sorted(data["engine_raw"], key=int)
                    raw = [float(data["engine_raw"][n]) for n in numbers]
                    if not all(math.isfinite(v) for v in raw):
                        raise ValueError("non-finite engine score")
                    z = [v / 10.0 for v in raw]
                    p_wins = [preds[rid][n]["p_win"] for n in numbers]
                    p_top3s = [preds[rid][n]["p_top3"] for n in numbers]
                    engine_ps = softmax([w_eng * zv for zv in z])
                    mix_ps = softmax([w_a * zv + w_b * logit_scalar(pw) for zv, pw in zip(z, p_wins)])

                    ts = clock()
                    if ts >= start_time(data["start_utc"]):
                        record_failure(root, ident, rid, "race already started", clock)
                        _record_missed(root, manifest["date"], [{"race_id": rid, "reason": "race already started"}], clock)
                        results.append((ident, rid, "race already started"))
                        continue

                    doc = {
                        "schema": "au-tabicl-seal/v1",
                        "experiment": EXPERIMENT_ID,
                        "race_id": rid,
                        "date": manifest["date"],
                        "meeting": data["meeting"],
                        "race_no": int(data["race_no"]),
                        "start_utc": data["start_utc"],
                        "sealed_at": ts.isoformat(),
                        "input_sha256": record["input_sha256"],
                        "manifest_sha256": record["manifest_sha256"],
                        "prediction_sha256": meta["output_sha256"],
                        "model_sha256": model_hash,
                        "frozen_sha256": record["frozen_sha256"],
                        "logic_sha256": data["logic_sha256"],
                        "engine_weight": w_eng,
                        "blend_weights": [w_a, w_b],
                        "horses": {
                            n: {
                                "horse_name": data["horses"][n],
                                "ability": raw[i],
                                "engine_p": engine_ps[i],
                                "mix_p": mix_ps[i],
                                "tabicl_p_win": p_wins[i],
                                "tabicl_p_top3": p_top3s[i],
                                "features": data["features"][n],
                            }
                            for i, n in enumerate(numbers)
                        },
                    }

                    def check_start(start_utc=data["start_utc"], race_data=data):
                        if (root / "verdict.json").exists():
                            raise ValueError("verdict_frozen")
                        logic = Path(race_data["logic_path"])
                        times = logic.parent / RACE_START_TIMES_FILE
                        if logic.is_symlink() or times.is_symlink():
                            raise ValueError("source_symlink")
                        from au_daily_schedule import _sealed_race_start_times
                        latest = json.loads(_sealed_race_start_times(logic.parent, clock(), times.read_bytes()))
                        latest_start = (latest.get("races") or {}).get(str(race_data["race_no"]))
                        if not latest_start or clock() >= start_time(latest_start):
                            raise ValueError("race already started or invalid current timetable")
                        if digest(logic) != race_data["logic_sha256"]:
                            raise ValueError("logic_changed_before_seal")
                        if clock() >= start_time(start_utc):
                            raise ValueError("race already started")

                    try:
                        published = write_once(seal_path, doc, before_publish=check_start)
                    except (ValueError, OSError) as exc:
                        record_failure(root, ident, rid, str(exc), clock)
                        _record_missed(root, manifest["date"], [{"race_id": rid, "reason": str(exc)}], clock)
                        results.append((ident, rid, str(exc)))
                        continue
                    existing_ids.add(rid)
                    results.append((ident, rid, "sealed" if published else "already_sealed"))
            except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
                reason = f"{type(exc).__name__}: {exc}"
                record_failure(root, ident, "_job", reason, clock)
                _record_missed(root, record["date"], [{"race_id": rid, "reason": reason} for rid in record.get("races", [])], clock)
                results.append((ident, "*", reason))
    return results


def _canonical_missed_id(rid: str) -> str:
    parts = str(rid).split("|")
    if len(parts) == 3 and parts[2].isdigit() and int(parts[2]) > 0:
        return event_id(parts[0], parts[1], int(parts[2]))
    if len(parts) == 3 and parts[2] == "*" and ISO_DATE_RE.fullmatch(parts[0]):
        try:
            return event_id(parts[0], parts[1], 1).rsplit("|", 1)[0] + "|*"
        except ValueError:
            return str(rid)
    return str(rid)


def _record_missed(root: Path, day: str, missed: list[dict[str, str]], clock=now_utc) -> None:
    if not missed:
        return
    path = root / "missed" / f"{day}.json"
    existing: list[dict[str, str]] = []
    if path.is_file():
        try:
            existing = list(json.loads(path.read_text(encoding="utf-8")).get("missed") or [])
        except (OSError, ValueError, TypeError):
            existing = []
    by_id = {_canonical_missed_id(m.get("race_id", "")): m for m in existing}
    for item in missed:
        key = _canonical_missed_id(item.get("race_id", ""))
        by_id[key] = {**item, "race_id": key, "recorded_at": clock().isoformat()}
    existing = list(by_id.values())
    write_atomic(path, {"date": day, "missed": existing})


def wait_room(q, ident: str, deadline: float) -> float:
    """等機位最多幾多秒：總時限要留返張單自己寫死嘅時限（舊版入隊嘅係 1,800 秒），先唔會中途殺走。"""
    own = next((int(j["args"].get("timeout", 0)) for _, j in q.items("pending") if j["id"] == ident), 0)
    return deadline - time.monotonic() - (own or DEFAULT_JOB_TIMEOUT) - 60


def _run_day_locked(
    day: str,
    meetings: Path | Iterable[Path],
    root: Path,
    *,
    train_dir: Path = DEFAULT_TRAIN,
    upload_dir: Path | None = None,
    queue=None,
    clock=now_utc,
    total_timeout: int = DEFAULT_TOTAL_TIMEOUT,
) -> dict[str, Any]:
    """Run one day's single T4 job within `total_timeout` seconds and seal races."""
    import colab_queue

    root = Path(root).resolve()
    deadline = time.monotonic() + max(60, int(total_timeout))
    q = queue or colab_queue.Queue(root / "queue")
    meeting_dirs = _meeting_list(meetings)
    summary: dict[str, Any] = {
        "date": day,
        "meetings": [m.name for m in meeting_dirs],
        "sealed": 0,
        "missed": [],
        "job_id": None,
        "error": "",
    }
    try:
        if (root / "verdict.json").exists():
            _cancel_pending_jobs(root, queue=q, clock=clock)
            summary["error"] = "verdict_frozen"
            return summary
        if (q.root / "blocked.json").exists() or q.items("running"):
            if q.recover(unblock=True):
                raise RuntimeError("queue recovery failed")
        ident = None
        last_err = ""
        # Reconcile the previous submission before preparing another batch.
        records = []
        for path in sorted((root / "submissions").glob("*.json")):
            record = json.loads(path.read_text(encoding="utf-8"))
            if record.get("date") == day:
                records.append(record)
        collect(root, queue=q, clock=clock)
        for record in records:
            state = next((state for state in colab_queue.STATES
                          if any(job["id"] == record["id"] for _, job in q.items(state))), "missing")
            if state in ("pending", "running"):
                summary["job_id"] = record["id"]
                if state == "pending":
                    if (root / "verdict.json").exists():
                        _cancel_pending_jobs(root, queue=q, clock=clock)
                        summary["error"] = "verdict_frozen"
                        return summary
                    if colab_queue.run_job(q, record["id"], wait_room(q, record["id"], deadline)):
                        raise RuntimeError("queue run failed")
                    collect(root, queue=q, clock=clock)
                else:
                    summary["error"] = "previous_submission_running"
                    return summary
        def canonical_id(rid):
            parts = rid.split("|")
            return event_id(parts[0], parts[1], parts[2]) if len(parts) == 3 else rid
        expected = {canonical_id(rid) for record in records for rid in record.get("races", [])}
        sealed_ids = {canonical_id(s["race_id"]) for s in _load_seals(root)}
        covered_meetings = {rid.split("|")[1] for rid in expected if len(rid.split("|")) == 3}
        current = set()
        for meeting in meeting_dirs:
            for logic in meeting.glob("Race_*_Logic.json"):
                match = re.fullmatch(r"Race_(\d+)_Logic\.json", logic.name)
                if match:
                    current.add(event_id(day, meeting.name, int(match.group(1))))
        if (expected and expected <= sealed_ids and current <= sealed_ids
                and {event_id(day, m.name, 1).split("|")[1] for m in meeting_dirs} <= covered_meetings):
            summary["sealed"] = len(expected)
            return summary
        for _ in range(MAX_ATTEMPTS):
            remaining = int(deadline - time.monotonic())
            if remaining < 60:
                last_err = "total timeout exhausted before submit"
                break
            job_timeout = min(DEFAULT_JOB_TIMEOUT, max(60, remaining - 60))
            ident = submit(
                meeting_dirs, root, train_dir=train_dir, queue=q,
                clock=clock, upload_dir=upload_dir, timeout=job_timeout,
            )
            summary["job_id"] = ident
            if (root / "verdict.json").exists():
                _cancel_pending_jobs(root, queue=q, clock=clock)
                summary["error"] = "verdict_frozen"
                return summary
            if colab_queue.run_job(q, ident, wait_room(q, ident, deadline)):
                raise RuntimeError("queue run failed")
            done = any(j["id"] == ident for _, j in q.items("done"))
            if done:
                break
            failed = next((j for _, j in q.items("failed") if j["id"] == ident), None)
            last_err = str((failed or {}).get("error") or "colab queue did not finish job")[:300]
            if failed is None or (q.root / "blocked.json").exists():
                break
        collected = collect(root, queue=q, clock=clock)
        sealed = [r for r in collected if r[0] == ident and r[2] in ("sealed", "already_sealed")]
        missed = [{"race_id": r[1], "reason": r[2]} for r in collected if r[0] == ident and r[2] not in ("sealed", "already_sealed")]
        summary["sealed"] = len(sealed)
        summary["missed"] = missed
        if not sealed and last_err:
            summary["error"] = last_err
        _record_missed(root, day, missed, clock=clock)
    except Exception as exc:  # noqa: BLE001
        reason = f"{type(exc).__name__}: {exc}"
        summary["error"] = reason
        skipped = getattr(exc, "skipped", None)
        missed = (_skip_entries_to_missed(day, skipped)
                  if skipped else _skip_entries_to_missed(day, [e for m in meeting_dirs for e in _skip_meeting(m, reason)]))
        summary["missed"] = missed
        _record_missed(root, day, missed, clock=clock)
    return summary


def run_day(day: str, meetings: Path | Iterable[Path], root: Path, **kwargs) -> dict[str, Any]:
    """Prevent simultaneous runs from recovering or resubmitting each other's work."""
    if not ISO_DATE_RE.fullmatch(day):
        raise ValueError("invalid day")
    root = Path(root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    with (root / (".run-day-" + day + ".lock")).open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return {"date": day, "sealed": 0, "missed": [], "job_id": None, "error": "run_already_active"}
        try:
            meeting_dirs = _meeting_list(meetings)
            summary = _run_day_locked(day, meeting_dirs, root, **kwargs)
            missed_path = root / "missed" / f"{day}.json"
            if missed_path.is_file():
                try:
                    sealed_ids = {_canonical_missed_id(s.get("race_id", "")) for s in _load_seals(root)}
                    known = {_canonical_missed_id(m.get("race_id", "")) for m in summary.get("missed", [])}
                    for item in json.loads(missed_path.read_text(encoding="utf-8")).get("missed", []):
                        key = _canonical_missed_id(item.get("race_id", ""))
                        if key not in sealed_ids and key not in known:
                            summary["missed"].append(item)
                            known.add(key)
                except (OSError, ValueError, TypeError):
                    summary["error"] = summary.get("error") or "invalid_missed_record"
            if summary.get("error") == "verdict_frozen":
                summary["phase"] = "verdict_frozen"
            elif summary.get("error") or summary.get("missed") or (meeting_dirs and not summary.get("sealed")):
                summary["phase"] = "partial" if summary.get("sealed") else "failed"
            else:
                summary["phase"] = "done"
            return summary
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)

def _run_group(cmd: list[str], *, timeout: float, cwd: Path = REPO, kill_wait: float = 5.0) -> tuple[int, str]:
    """Run child command in its own process group; kill the whole group on timeout/exit."""
    env = os.environ.copy()
    env["PATH"] = f"{Path.home() / '.local/bin'}:/opt/homebrew/bin:/usr/local/bin:{env.get('PATH', '/usr/bin:/bin')}"
    proc = subprocess.Popen(
        cmd,
        cwd=cwd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        start_new_session=True,
        close_fds=True,
        env=env,
    )
    try:
        out, _ = proc.communicate(timeout=timeout)
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        return proc.returncode, out or ""
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            pass
        try:
            proc.communicate(timeout=kill_wait)
        except subprocess.TimeoutExpired:
            pass
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        proc.communicate()
        return 124, f"TIMEOUT after {timeout}s"


def _verify_queue_stopped(root: Path, queue=None) -> bool:
    """True only when no blocked incident and no running queue job remain."""
    import colab_queue

    root = Path(root).resolve()
    if queue is None:
        if not (root / "queue").is_dir():
            return True
        q = colab_queue.Queue(root / "queue")
    else:
        q = queue
    if (q.root / "blocked.json").exists():
        return False
    try:
        if q.items("running"):
            return False
    except (OSError, ValueError):
        return False
    return True


def _parse_json_summary(text: str, day: str) -> dict[str, Any]:
    raw = (text or "").strip()
    if not raw:
        return {"date": day, "error": "empty_output"}
    try:
        return json.loads(raw) if raw.startswith("{") else json.loads(raw[raw.find("{"):])
    except (ValueError, IndexError):
        return {"date": day, "error": "unparseable_output"}


def supervise(
    day: str,
    meetings: Path | Iterable[Path],
    root: Path,
    *,
    train_dir: Path = DEFAULT_TRAIN,
    upload_dir: Path | None = None,
    total_timeout: float = DEFAULT_TOTAL_TIMEOUT,
    recover_timeout: float = DEFAULT_RECOVER_TIMEOUT,
    queue=None,
    clock=now_utc,
    runner=None,
) -> dict[str, Any]:
    """Supervise one day's run-day in an isolated child group with atomic state tracking."""
    if not ISO_DATE_RE.fullmatch(day):
        raise ValueError("invalid day")
    root = Path(root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    run_runner = runner or _run_group
    meeting_dirs = [Path(m).resolve() for m in ([meetings] if isinstance(meetings, (str, Path)) else meetings)]
    state_path = root / "runs" / f"{day}.json"
    lock_path = root / f".supervise-{day}.lock"
    with lock_path.open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return {"date": day, "sealed": 0, "missed": [], "stop_verified": None, "error": "supervisor_already_active"}
        try:
            state: dict[str, Any] = {
                "date": day,
                "started": clock().isoformat(),
                "pid": os.getpid(),
                "phase": "running",
                "finished": None,
                "sealed": 0,
                "missed": [],
                "stop_verified": None,
                "error": "",
            }
            write_atomic(state_path, state)
            try:
                if (root / "verdict.json").exists():
                    _cancel_pending_jobs(root, queue=queue, clock=clock)
                    state.update(
                        phase="verdict_frozen",
                        finished=clock().isoformat(),
                        stop_verified=_verify_queue_stopped(root, queue=queue),
                        error="verdict_frozen",
                    )
                    write_atomic(state_path, state)
                    return state

                script = str(Path(__file__).resolve())
                cmd = [
                    sys.executable, script, "run-day",
                    "--day", day,
                    "--root", str(root),
                    "--train-dir", str(train_dir),
                    "--total-timeout", str(max(1, int(total_timeout))),
                ]
                if upload_dir is not None:
                    cmd.extend(["--upload-dir", str(upload_dir)])
                for m in sorted(meeting_dirs, key=lambda p: p.name):
                    cmd.extend(["--meeting", str(m)])

                rc, out = run_runner(cmd, timeout=total_timeout)
                recover_cmd = [sys.executable, script, "recover", "--root", str(root)]
                if rc == 124:
                    state["phase"] = "recovering"
                    state["error"] = "total_timeout"
                    write_atomic(state_path, state)
                    rec_rc, rec_out = run_runner(recover_cmd, timeout=recover_timeout)
                    verified = (rec_rc == 0) and _verify_queue_stopped(root, queue=queue)
                    missed = _skip_entries_to_missed(day, [e for m in meeting_dirs for e in _skip_meeting(m, "total_timeout")])
                    _record_missed(root, day, missed, clock=clock)
                    err = "total_timeout" if rec_rc == 0 else f"total_timeout; recover rc={rec_rc}: {(rec_out or '')[-200:]}"
                    state.update(
                        phase="timeout",
                        finished=clock().isoformat(),
                        missed=missed,
                        stop_verified=verified,
                        error=err,
                    )
                elif rc != 0 and _parse_json_summary(out, day).get("phase") not in ("failed", "partial"):
                    rec_ok = True
                    rec_note = ""
                    if not _verify_queue_stopped(root, queue=queue):
                        state["phase"] = "recovering"
                        write_atomic(state_path, state)
                        rec_rc, rec_out = run_runner(recover_cmd, timeout=recover_timeout)
                        rec_ok = rec_rc == 0
                        if not rec_ok:
                            rec_note = f"; recover rc={rec_rc}: {(rec_out or '')[-200:]}"
                    verified = rec_ok and _verify_queue_stopped(root, queue=queue)
                    missed = _skip_entries_to_missed(day, [e for m in meeting_dirs for e in _skip_meeting(m, "run_failed")])
                    _record_missed(root, day, missed, clock=clock)
                    state.update(
                        phase="failed",
                        finished=clock().isoformat(),
                        missed=missed,
                        stop_verified=verified,
                        error=f"run-day rc={rc}: {(out or '')[-200:]}{rec_note}",
                    )
                else:
                    summary = _parse_json_summary(out, day)
                    err = str(summary.get("error") or "")
                    missed = list(summary.get("missed") or [])
                    sealed = int(summary.get("sealed") or 0)
                    if err and not missed:
                        missed = _skip_entries_to_missed(day, [e for m in meeting_dirs for e in _skip_meeting(m, err)])
                        _record_missed(root, day, missed, clock=clock)
                    verified = _verify_queue_stopped(root, queue=queue)
                    if not verified:   # 有摘要都一樣：雲端機未核實停到就即刻回收，唔等下一次 run
                        state["phase"] = "recovering"
                        write_atomic(state_path, state)
                        rec_rc, rec_out = run_runner(recover_cmd, timeout=recover_timeout)
                        verified = rec_rc == 0 and _verify_queue_stopped(root, queue=queue)
                        if not verified:
                            err = f"{err or 'stop_unverified'}; recover rc={rec_rc}: {(rec_out or '')[-200:]}"
                    if err == "verdict_frozen":
                        phase = "verdict_frozen"
                    elif err or missed or (meeting_dirs and not sealed) or not verified:
                        phase = "partial" if sealed and verified else "failed"
                    else:
                        phase = "done"
                    state.update(
                        phase=phase,
                        finished=clock().isoformat(),
                        sealed=sealed,
                        missed=missed,
                        stop_verified=verified,
                        error=err,
                    )
                write_atomic(state_path, state)
                return state
            except Exception as exc:  # noqa: BLE001
                state.update(
                    phase="failed",
                    finished=clock().isoformat(),
                    stop_verified=_verify_queue_stopped(root, queue=queue),
                    error=f"{type(exc).__name__}: {exc}",
                )
                write_atomic(state_path, state)
                return state
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def _latest_run_state(root: Path) -> tuple[Path | None, dict[str, Any] | None]:
    runs_dir = Path(root) / "runs"
    if not runs_dir.is_dir():
        return None, None
    candidates: list[tuple[dt.datetime, str, Path, dict[str, Any]]] = []
    min_dt = dt.datetime.min.replace(tzinfo=dt.timezone.utc)
    for p in sorted(runs_dir.glob("*.json")):
        if p.name.startswith("."):
            continue
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            continue
        if not isinstance(doc, dict):
            continue
        raw_started = doc.get("started")
        try:
            started_dt = start_time(str(raw_started)).astimezone(dt.timezone.utc) if raw_started else min_dt
        except ValueError:
            started_dt = min_dt
        candidates.append((started_dt, p.stem, p, doc))
    if not candidates:
        return None, None
    candidates.sort(key=lambda item: (item[0], item[1]))
    return candidates[-1][2], candidates[-1][3]


def check_recent_run(
    root: Path,
    *,
    queue=None,
    clock=now_utc,
    recover_fn=None,
) -> dict[str, Any]:
    """Inspect latest supervisor run state; recover if stop unverified; warn at most once per Sydney day."""
    import colab_queue

    root = Path(root).resolve()
    state_path, state = _latest_run_state(root)
    if state_path is None or state is None:
        return {"warn": False, "reasons": [], "recovered": False, "stop_verified": None, "message": "", "state": None}

    now = clock().astimezone(dt.timezone.utc)
    today_syd = now.astimezone(SYDNEY).date().isoformat()
    phase = str(state.get("phase") or "")
    finished = state.get("finished")
    error = str(state.get("error") or "")
    stop_verified = state.get("stop_verified")

    stale = False
    if not finished and state.get("started"):
        try:
            started_dt = start_time(str(state["started"])).astimezone(dt.timezone.utc)
            stale = (now - started_dt).total_seconds() > STALE_RUN_SECONDS
        except ValueError:
            stale = True

    failed = phase in ("failed", "partial", "timeout") or (bool(error) and phase != "verdict_frozen")
    unverified_stop = (
        (stop_verified is False)
        or (bool(finished) and stop_verified is not True)
        or (stale and stop_verified is not True)
    )

    recovered = False
    recover_note = ""
    if unverified_stop:
        try:
            if recover_fn is not None:
                rec_rc = recover_fn()
            elif queue is not None:
                rec_rc = queue.recover(unblock=True) if hasattr(queue, "recover") else 0
            elif (root / "queue").is_dir():
                rec_rc, _ = _run_group([sys.executable, str(Path(__file__).resolve()), "recover", "--root", str(root)], timeout=DEFAULT_RECOVER_TIMEOUT)
            else:
                rec_rc = 0
            verified = (rec_rc in (0, None)) and _verify_queue_stopped(root, queue=queue)
            recovered = bool(verified)
            recover_note = "已先行 recover 並核實停機" if verified else f"已先行 recover 但未核實停機 (rc={rec_rc})"
            if verified:
                stop_verified = True
                state = {**state, "stop_verified": True, "recovered_at": now.isoformat()}
                write_atomic(state_path, state)
        except Exception as exc:  # noqa: BLE001
            recover_note = f"recover 例外：{type(exc).__name__}: {exc}"

    reasons: list[str] = []
    if failed:
        reasons.append(f"失敗({phase or 'error'}: {error[:120]})" if error else f"失敗({phase})")
    if stale:
        reasons.append("超過 60 分鐘未完成")
    if unverified_stop:
        reasons.append("stop_verified 唔係 true" + (f"（{recover_note}）" if recover_note else ""))

    if not reasons:
        return {"warn": False, "reasons": [], "recovered": recovered, "stop_verified": stop_verified, "message": "", "state": state}

    warn_path = root / "runs" / ".health_warned.json"
    warned_day = ""
    if warn_path.is_file():
        try:
            warned_day = str(json.loads(warn_path.read_text(encoding="utf-8")).get("warned_day") or "")
        except (OSError, ValueError, TypeError):
            warned_day = ""
    should_warn = warned_day != today_syd
    run_day_str = str(state.get("date") or state_path.stem)
    message = f"AU TabICL 紙上 forward {run_day_str} 狀態異常：{'；'.join(reasons)}"
    if should_warn:
        write_atomic(warn_path, {"warned_day": today_syd, "run_date": run_day_str, "reasons": reasons})
    return {
        "warn": should_warn,
        "reasons": reasons,
        "recovered": recovered,
        "stop_verified": stop_verified,
        "message": message,
        "state": state,
    }


def _load_seals(root: Path) -> list[dict[str, Any]]:
    seals_dir = Path(root) / "seals"
    if not seals_dir.is_dir():
        return []
    out: list[dict[str, Any]] = []
    for p in sorted(seals_dir.rglob("*.json")):
        try:
            doc = json.loads(p.read_text(encoding="utf-8"), object_pairs_hook=no_duplicates)
            if isinstance(doc, dict) and doc.get("schema") == "au-tabicl-seal/v1":
                out.append(doc)
        except (OSError, ValueError, TypeError):
            continue
    return out


def _missed_counts(root: Path) -> tuple[int, int]:
    """Return `(race_level_missed, meeting_level_missed)` separately."""
    missed_dir = Path(root) / "missed"
    if not missed_dir.is_dir():
        return 0, 0
    race_ids: set[str] = set()
    meeting_ids: set[str] = set()
    sealed_ids = {_canonical_missed_id(s.get("race_id", "")) for s in _load_seals(root)}
    sealed_meetings = {rid.rsplit("|", 1)[0] for rid in sealed_ids if rid.count("|") == 2}
    for p in missed_dir.glob("*.json"):
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
            for m in doc.get("missed") or []:
                raw_rid = m.get("race_id")
                if not raw_rid:
                    continue
                cid = _canonical_missed_id(raw_rid)
                parts = cid.split("|")
                if m.get("level") == "meeting" or (len(parts) == 3 and parts[2] == "*"):
                    meeting_ids.add(cid)
                else:
                    race_ids.add(cid)
        except (OSError, ValueError, TypeError):
            continue
    race_only = race_ids - sealed_ids
    meeting_only = {mid for mid in meeting_ids if mid.rsplit("|", 1)[0] not in sealed_meetings}
    return len(race_only), len(meeting_only)


def _count_missed(root: Path) -> int:
    return _missed_counts(root)[0]


def _match_seal_result(seal: dict[str, Any], result: dict[str, Any]) -> tuple[dict[str, int], dict[str, float], str]:
    """Apply the same structured-result and horse identity standard as AU Benter."""
    from au_benter_stage2 import normalise_name

    rows = result.get("results") or []
    places = [r.get("placing") for r in rows
              if isinstance(r.get("placing"), int) and not isinstance(r.get("placing"), bool)
              and 1 <= r["placing"] < 99]
    winners = [r for r in rows if r.get("placing") == 1]
    if len(winners) != 1:
        return {}, {}, "incomplete_results"
    horses = seal["horses"]
    names = {n: normalise_name(str(h.get("horse_name") or "")) for n, h in horses.items()}
    if not all(names.values()) or len(set(names.values())) != len(names):
        return {}, {}, "roster_mismatch"
    scratches = {str(n) for n in result.get("scratched_horse_numbers", [])}
    scratched_names = {normalise_name(str(n)) for n in result.get("scratched_horse_names", [])}
    withdrawn = {n for n, name in names.items() if n in scratches or name in scratched_names}
    if sum(p <= 3 for p in places) < 3 or len(places) * 10 < (len(horses) - len(withdrawn)) * 7:
        return {}, {}, "incomplete_results"
    pos = {n: 999999 for n in horses if n not in withdrawn}
    sp = {}
    seen = set()
    for row in rows:
        num = str(row.get("horse_no") or "")
        name = normalise_name(str(row.get("horse_name") or ""))
        if num not in names or not name or names[num] != name or num in seen or num in withdrawn:
            return {}, {}, "roster_mismatch"
        seen.add(num)
        placing = row.get("placing")
        if isinstance(placing, int) and not isinstance(placing, bool) and 1 <= placing < 99:
            pos[num] = placing
        try:
            odds = float(row.get("odds"))
            if math.isfinite(odds) and odds > 1:
                sp[num] = odds
        except (ValueError, TypeError):
            pass
    if sum(p == 1 for p in pos.values()) != 1:
        return {}, {}, "winner_not_sealed"
    return pos, sp, "ok"


def _collect_eligible(root: Path, results_csv: Path | None = None) -> tuple[list[dict[str, Any]], Counter[str]]:
    import model_probability
    from wongchoi_paths import AU_RACING

    if results_csv is not None:
        raise ValueError("historical results CSV is no longer supported")
    core = model_probability._core()
    eligible = []
    excluded: Counter[str] = Counter()
    seen_events = set()
    for seal in _load_seals(root):
        try:
            event = _seal_event_id(seal)
        except (ValueError, KeyError, TypeError):
            excluded["invalid_event"] += 1
            continue
        if event in seen_events:
            excluded["duplicate_event"] += 1
            continue
        seen_events.add(event)
        meeting_name = str(seal["meeting"])
        if Path(meeting_name).name != meeting_name:
            excluded["invalid_meeting"] += 1
            continue
        candidates = [Path(AU_RACING) / meeting_name, Path(AU_RACING) / "Archive" / meeting_name]
        files = [f for m in candidates if (f := core.find_existing_results_file("au", m))]
        if len(files) != 1:
            excluded["no_results" if not files else "ambiguous_meeting"] += 1
            continue
        try:
            result = core.load_structured_results("au", files[0]).get(int(seal["race_no"]), {})
            pos_map, sp_map, status = _match_seal_result(seal, result)
        except (OSError, ValueError, TypeError, KeyError):
            excluded["invalid_results"] += 1
            continue
        if status != "ok":
            excluded[status] += 1
            continue
        withdrawn = [n for n in seal["horses"] if n not in pos_map]
        active = remove_withdrawals(seal, withdrawn) if withdrawn else seal["horses"]
        if len(active) < 2:
            excluded["field_lt_2"] += 1
            continue
        eligible.append({"race_id": seal["race_id"], "date": seal["date"], "horses": active,
                         "pos_map": pos_map, "sp_map": sp_map,
                         "unranked_starters": sum(p == 999999 for p in pos_map.values())})
    return eligible, excluded


def _compute_verdict(eligible: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute EXP-20261222-43 verdict once from eligible settled seals."""
    import numpy as np
    import pandas as pd
    from eval_metrics import race_metrics, top3_pairwise_counts

    records = []
    top3_nll_eng, top3_nll_tab = [], []

    for race in eligible:
        horses = race["horses"]
        pos_map = race["pos_map"]
        sp_map = race["sp_map"]
        winner = next(n for n, q in pos_map.items() if q == 1)
        p_eng_w = max(1e-300, float(horses[winner]["engine_p"]))
        p_mix_w = max(1e-300, float(horses[winner]["mix_p"]))
        nll_eng = -math.log(p_eng_w)
        nll_mix = -math.log(p_mix_w)
        actual_top3 = [n for n, q in pos_map.items() if q <= 3]

        nll_sp = math.nan
        if len(sp_map) == len(horses):
            inv = {n: 1.0 / sp_map[n] for n in horses}
            tot = sum(inv.values())
            nll_sp = -math.log(max(1e-300, inv[winner] / tot))

        rec: dict[str, Any] = {
            "race_id": race["race_id"],
            "date": race["date"],
            "unranked_starters": race.get("unranked_starters", 0),
            "nll_engine": nll_eng,
            "nll_mix": nll_mix,
            "delta_ll": nll_eng - nll_mix,  # positive = mix better
            "nll_sp": nll_sp,
        }
        for arm, key in (("engine", "engine_p"), ("mix", "mix_p")):
            ordered = sorted(horses, key=lambda n: (-float(horses[n][key]), int(n)))
            em = race_metrics(ordered, actual_top3, actual_pos=pos_map, field_size=len(horses))
            rec[f"gold_{arm}"] = float(em["gold"])
            rec[f"good_{arm}"] = float(em["good_positional"])
            rec[f"top2_{arm}"] = float(em["top2_any_hit"])
            rec[f"champ_{arm}"] = float(em["champion"])
            c_all, n_all = top3_pairwise_counts([(float(horses[n][key]), pos_map[n]) for n in ordered], top_k=None)
            rec[f"auc_{arm}"] = (c_all / n_all) if n_all else math.nan

        for n, h in horses.items():
            y = 1.0 if pos_map[n] <= 3 else 0.0
            pt = min(1.0 - 1e-6, max(1e-6, float(h["tabicl_p_top3"])))
            top3_nll_tab.append(-(y * math.log(pt) + (1.0 - y) * math.log(1.0 - pt)))
            pe = min(1.0 - 1e-6, max(1e-6, float(h["engine_p"]) * min(3.0, float(len(horses)))))
            top3_nll_eng.append(-(y * math.log(pe) + (1.0 - y) * math.log(1.0 - pe)))
        records.append(rec)

    df = pd.DataFrame(records)
    days = sorted(df["date"].unique())

    def boot_ci(values, n_boot: int, seed: int) -> dict[str, Any]:
        arr = np.asarray(values, dtype=float)
        d = df["date"].to_numpy()
        ok = np.isfinite(arr)
        arr, d = arr[ok], d[ok]
        if len(arr) == 0:
            return {"mean": None, "ci_low": None, "ci_high": None, "races": 0, "days": 0}
        tmp = pd.DataFrame({"v": arr, "d": d}).groupby("d", sort=True)["v"].agg(["sum", "count"]).to_numpy()
        mean = float(tmp[:, 0].sum() / tmp[:, 1].sum())
        if len(tmp) == 1:
            return {"mean": round(mean, 6), "ci_low": round(mean, 6), "ci_high": round(mean, 6),
                    "races": int(len(arr)), "days": 1}
        rng = np.random.default_rng(seed)
        idx = rng.integers(0, len(tmp), size=(n_boot, len(tmp)))
        bs = tmp[idx, 0].sum(axis=1) / np.maximum(tmp[idx, 1].sum(axis=1), 1.0)
        lo, hi = np.percentile(bs, [2.5, 97.5])
        return {"mean": round(mean, 6), "ci_low": round(float(lo), 6), "ci_high": round(float(hi), 6),
                "races": int(len(arr)), "days": int(len(tmp))}

    primary = boot_ci(df["delta_ll"], DEFAULT_BOOTSTRAP, DEFAULT_SEED)
    top2_delta = boot_ci(df["top2_mix"] - df["top2_engine"], DEFAULT_BOOTSTRAP, DEFAULT_SEED)
    auc_delta = boot_ci(df["auc_mix"] - df["auc_engine"], AUC_BOOTSTRAP, AUC_SEED)
    gold_pp = float((df["gold_mix"] - df["gold_engine"]).mean() * 100.0)
    good_pp = float((df["good_mix"] - df["good_engine"]).mean() * 100.0)
    champ_pp = float((df["champ_mix"] - df["champ_engine"]).mean() * 100.0)

    checks = {
        "primary_ci_low_gt_0": bool(primary["ci_low"] is not None and primary["ci_low"] > 0.0),
        "top2_not_sig_worse": bool(top2_delta["ci_high"] is not None and top2_delta["ci_high"] >= 0.0),
        "auc_ci_low_gt_guard": bool(auc_delta["ci_low"] is not None and auc_delta["ci_low"] > AUC_GUARD),
        "gold_pp_gt_guard": bool(gold_pp > GOLD_GOOD_GUARD_PP),
        "good_pp_gt_guard": bool(good_pp > GOLD_GOOD_GUARD_PP),
    }
    decision = rollback.assess("au_tabicl_paper", EXPERIMENT_ID, "delta_ll_engine_minus_mix",
                               primary["mean"], [primary["ci_low"], primary["ci_high"]], harm="below",
                               passed=all(checks.values()), since=days[0])
    verdict = {rollback.PASS: "PASS", rollback.ROLLBACK: "撤回", rollback.UNDECIDED: "未證實"}[decision["state"]]

    sp_df = df.dropna(subset=["nll_sp"])
    sp_diag = {
        "sp_races": int(len(sp_df)),
        "engine_gap_vs_sp": round(float((sp_df["nll_engine"] - sp_df["nll_sp"]).mean()), 6) if not sp_df.empty else None,
        "mix_gap_vs_sp": round(float((sp_df["nll_mix"] - sp_df["nll_sp"]).mean()), 6) if not sp_df.empty else None,
    }
    return {
        "schema": "au-tabicl-verdict/v1",
        "experiment": EXPERIMENT_ID,
        "verdict": verdict,
        "rollback_decision": decision,
        "races": int(len(df)),
        "days": int(len(days)),
        "date_range": [days[0], days[-1]],
        "bootstrap": DEFAULT_BOOTSTRAP,
        "seed": DEFAULT_SEED,
        "primary_delta_ll_engine_minus_mix": primary,
        "top2_any_hit_delta": top2_delta,
        "all_pairwise_auc_delta": auc_delta,
        "checks": checks,
        "diagnostics": {
            "gold_engine": round(float(df["gold_engine"].mean()), 6),
            "gold_mix": round(float(df["gold_mix"].mean()), 6),
            "gold_pp": round(gold_pp, 4),
            "good_engine": round(float(df["good_engine"].mean()), 6),
            "good_mix": round(float(df["good_mix"].mean()), 6),
            "good_pp": round(good_pp, 4),
            "champion_engine": round(float(df["champ_engine"].mean()), 6),
            "champion_mix": round(float(df["champ_mix"].mean()), 6),
            "champion_pp": round(champ_pp, 4),
            "top3_runner_nll_tabicl_raw": round(float(np.mean(top3_nll_tab)), 6) if top3_nll_tab else None,
            "top3_runner_nll_engine_naive": round(float(np.mean(top3_nll_eng)), 6) if top3_nll_eng else None,
            "market_sp": sp_diag,
        },
        "note": "紙上 forward 判決；PASS 之後交 Kelvin 決定，唔會自動上線。",
    }


def evaluate(root: Path, *, results_csv: Path | None = None, clock=now_utc) -> dict[str, Any]:
    root = Path(root).resolve()
    verdict_path = root / "verdict.json"
    if verdict_path.is_file():
        return json.loads(verdict_path.read_text(encoding="utf-8"))
    eligible, excluded = _collect_eligible(root, results_csv=results_csv)
    days = sorted({r["date"] for r in eligible})
    if len(eligible) < TARGET_RACES or len(days) < TARGET_DAYS:
        return {
            "ready": False,
            "done": False,
            "races": len(eligible),
            "days": len(days),
            "target_races": TARGET_RACES,
            "target_days": TARGET_DAYS,
            "excluded": dict(sorted(excluded.items())),
        }
    doc = _compute_verdict(eligible)
    doc["decided_at"] = clock().isoformat()
    doc["excluded"] = dict(sorted(excluded.items()))
    write_once(verdict_path, doc)
    return json.loads(verdict_path.read_text(encoding="utf-8"))


def settle(
    root: Path,
    *,
    results_csv: Path | None = None,
    status_out: Path | None = None,
    clock=now_utc,
) -> dict[str, Any]:
    """Refresh eligible settled counts, freeze verdict once ready, write status JSON (no mid-trial scores)."""
    root = Path(root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    eligible, excluded = _collect_eligible(root, results_csv=results_csv)
    days = sorted({r["date"] for r in eligible})
    seals = _load_seals(root)
    missed, missed_meetings = _missed_counts(root)

    verdict_path = root / "verdict.json"
    evaluation = None
    if verdict_path.is_file():
        evaluation = json.loads(verdict_path.read_text(encoding="utf-8"))
    elif len(eligible) >= TARGET_RACES and len(days) >= TARGET_DAYS:
        doc = _compute_verdict(eligible)
        doc["decided_at"] = clock().isoformat()
        doc["excluded"] = dict(sorted(excluded.items()))
        write_once(verdict_path, doc)
        evaluation = json.loads(verdict_path.read_text(encoding="utf-8"))

    if evaluation is not None:
        collected_races = int(evaluation["races"])
        collected_days = int(evaluation["days"])
    else:
        collected_races, collected_days = len(eligible), len(days)
    ready = bool(evaluation is not None or (len(eligible) >= TARGET_RACES and len(days) >= TARGET_DAYS))
    status_doc = {
        "schema": "au-tabicl-status/v1",
        "experiment": EXPERIMENT_ID,
        "updated_at": clock().isoformat(),
        "state": "decided" if evaluation is not None else ("ready" if ready else "collecting"),
        "races_sealed": len(seals),
        "days_sealed": len({s["date"] for s in seals}),
        "unranked_starters": sum(r.get("unranked_starters", 0) for r in eligible),
        "settlements": [{"race_id": r["race_id"], "unranked_starters": r.get("unranked_starters", 0)} for r in eligible],
        "races_collected": collected_races,
        "days_collected": collected_days,
        "missed_races": missed,
        "missed_meetings": missed_meetings,
        "target_races": TARGET_RACES,
        "target_days": TARGET_DAYS,
        "min_days": TARGET_DAYS,
        "eligible_days": collected_days,
        "ready": ready,
        "excluded": dict(sorted(excluded.items())),
        "evaluation": evaluation,
    }
    if status_out is not None:
        write_atomic(Path(status_out), status_doc)
    return status_doc


def status(root: Path, queue_root: Path | None = None) -> dict[str, Any]:
    root = Path(root)
    q_root = Path(queue_root) if queue_root else root / "queue"
    result: dict[str, Any] = {
        name: [str(p.relative_to(root)) for p in sorted((root / name).rglob("*.json"))]
        for name in ("submissions", "seals", "failures", "missed")
    }
    result["verdict_frozen"] = (root / "verdict.json").is_file()
    missed_races, missed_meetings = _missed_counts(root)
    result["missed_count"] = missed_races
    result["missed_meetings_count"] = missed_meetings
    result["queue"] = {}
    for item in result["submissions"]:
        ident = Path(item).stem
        states = [s for s in ("pending", "running", "done", "failed") if (q_root / s / f"{ident}.json").is_file()]
        result["queue"][ident] = states[0] if len(states) == 1 else ("missing" if not states else "ambiguous")
    return result


def main(argv: list[str] | None = None) -> int:
    import codex_delegate

    default_root = codex_delegate.control_root() / "au_tabicl_paper"
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("prepare")
    p.add_argument("--meeting", type=Path, action="append", required=True)
    p.add_argument("--out", type=Path, required=True)

    p = sub.add_parser("submit")
    p.add_argument("--meeting", type=Path, action="append", required=True)
    p.add_argument("--root", type=Path, default=default_root)
    p.add_argument("--train-dir", type=Path, default=DEFAULT_TRAIN)
    p.add_argument("--upload-dir", type=Path)
    p.add_argument("--timeout", type=int, default=DEFAULT_JOB_TIMEOUT)

    p = sub.add_parser("run-day")
    p.add_argument("--day", required=True)
    p.add_argument("--meeting", type=Path, action="append", required=True)
    p.add_argument("--root", type=Path, default=default_root)
    p.add_argument("--train-dir", type=Path, default=DEFAULT_TRAIN)
    p.add_argument("--upload-dir", type=Path)
    p.add_argument("--total-timeout", type=int, default=DEFAULT_TOTAL_TIMEOUT)

    p = sub.add_parser("supervise")
    p.add_argument("--day", required=True)
    p.add_argument("--meeting", type=Path, action="append", default=[])
    p.add_argument("--root", type=Path, default=default_root)
    p.add_argument("--train-dir", type=Path, default=DEFAULT_TRAIN)
    p.add_argument("--upload-dir", type=Path)
    p.add_argument("--total-timeout", type=int, default=DEFAULT_TOTAL_TIMEOUT)
    p.add_argument("--recover-timeout", type=int, default=DEFAULT_RECOVER_TIMEOUT)

    p = sub.add_parser("recover")
    p.add_argument("--root", type=Path, default=default_root)

    p = sub.add_parser("collect")
    p.add_argument("--root", type=Path, default=default_root)

    p = sub.add_parser("settle")
    p.add_argument("--root", type=Path, default=default_root)
    p.add_argument("--results-csv", type=Path)
    p.add_argument("--status-out", type=Path)

    p = sub.add_parser("evaluate")
    p.add_argument("--root", type=Path, default=default_root)
    p.add_argument("--results-csv", type=Path)

    p = sub.add_parser("status")
    p.add_argument("--root", type=Path, default=default_root)
    p.add_argument("--queue-root", type=Path)

    args = parser.parse_args(argv)
    if args.command == "prepare":
        out = prepare(args.meeting, args.out)
    elif args.command == "submit":
        out = submit(args.meeting, args.root, train_dir=args.train_dir, upload_dir=args.upload_dir, timeout=args.timeout)
    elif args.command == "run-day":
        out = run_day(args.day, args.meeting, args.root, train_dir=args.train_dir,
                      upload_dir=args.upload_dir, total_timeout=args.total_timeout)
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 1 if out.get("phase") in ("failed", "partial") or (out.get("error") and out.get("error") != "verdict_frozen") else 0
    elif args.command == "supervise":
        out = supervise(args.day, args.meeting, args.root, train_dir=args.train_dir,
                        upload_dir=args.upload_dir, total_timeout=args.total_timeout,
                        recover_timeout=args.recover_timeout)
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0 if out.get("phase") in ("done", "verdict_frozen") and out.get("stop_verified") is True else 1
    elif args.command == "recover":
        import colab_queue
        return colab_queue.Queue(args.root / "queue").recover(unblock=True) or 0
    elif args.command == "collect":
        out = collect(args.root)
    elif args.command == "settle":
        out = settle(args.root, results_csv=args.results_csv, status_out=args.status_out)
    elif args.command == "evaluate":
        out = evaluate(args.root, results_csv=args.results_csv)
    else:
        out = status(args.root, queue_root=args.queue_root)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
