"""HKJC 發佈收據（I278）：證明邊份賽前快照真係部署成功過，同幾時成功。

快照係發佈之前封存，`created_at` 早過開跑唔等於上過板：後面嘅 evidence、欄位合約或者部署可以失敗。
每次部署之前先寫低「準備發佈」（`attempts/`），部署成功兼核實咗先有收據；兩樣都只加唔改，同一份快照重發就有多張。
準備咗但冇收據、又未證實冇上到板 = 板上可能係佢，揀法會拒絕判定，唔會當再早嗰份係最後版本。

`RECEIPT_CUTOVER` 或之後嘅香港賽日，正式覆盤只認收據；之前嘅賽日照舊用 `created_at`，唔補造收據。
"""
from __future__ import annotations

import hashlib
import csv
import fnmatch
import json
import math
import os
import re
import tempfile
import uuid
from datetime import date, datetime, timezone
from pathlib import Path

RECEIPT_CUTOVER = date(2027, 1, 1)
FOLDER = "HKJC_Publication_Receipts"
ATTEMPTS = "attempts"  # 喺 FOLDER 入面
SNAPSHOT_FOLDER = "Prediction_Snapshots"
VERSION = 1
UNVERIFIED = "HKJC_PUBLICATION_UNVERIFIED"  # 排程靠呢個字分開「未有賽果」同「永遠核實唔到」
_SHA = re.compile(r"[0-9a-f]{64}")
_INPUT = re.compile(r"Race_(\d+)_(Logic\.json|Auto_Scoring\.csv)")
_DIGEST_PREFIX = "WC_DASHBOARD_JSON_SHA256_V1:"


class ReceiptError(ValueError):
    """未能證明呢份快照發佈過。"""


class PublicationUnverified(RuntimeError):
    """已確定缺少可核實發佈版本。"""


def scan(folder: Path, pattern: str) -> list[Path]:
    """缺少目錄當空；其他掃描錯誤交畀呼叫者重試。"""
    try:
        return [p for p in folder.iterdir() if fnmatch.fnmatchcase(p.name, pattern)]
    except FileNotFoundError:
        return []


def requires_receipt(meeting_dir) -> bool:
    try:
        return date.fromisoformat(Path(meeting_dir).name[:10]) >= RECEIPT_CUTOVER
    except ValueError:
        return False


def _time(value) -> datetime:
    at = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if at.utcoffset() is None:
        raise ReceiptError("時間冇時區")
    return at


def _card_races(meeting_dir: Path) -> set[int]:
    return {int(m.group(1)) for p in scan(meeting_dir, "*排位表.md") if (m := re.search(r"Race\s*(\d+)", p.name, re.I))}


def verify_snapshot(meeting_dir, snapshot, manifest_sha256=None) -> dict:
    """核對完整全日、immutable、每個評分檔 hash；唔啱就拋 `ReceiptError`。"""
    snapshot = Path(snapshot)
    try:
        raw = (snapshot / "manifest.json").read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        if manifest_sha256 is not None and digest != manifest_sha256:
            raise ReceiptError("manifest 同收據唔夾")
        manifest = json.loads(raw)
        if manifest.get("immutable_prediction_snapshot") is not True:
            raise ReceiptError("快照唔係 immutable")
        scope = snapshot / "Race_Snapshot_Scope.json"
        if scope.is_file() and json.loads(scope.read_text(encoding="utf-8")).get("scope") == "per_race":
            raise ReceiptError("逐場快照唔係全日版本")
        inputs = {row["name"]: row["sha256"] for row in manifest["files"] if _INPUT.fullmatch(row["name"]) or row["name"] == "HKJC_Auto_Scoring.csv"}
        for name, expected in inputs.items():
            if hashlib.sha256((snapshot / name).read_bytes()).hexdigest() != expected:
                raise ReceiptError(f"快照檔 hash 唔夾：{name}")
        created = _time(manifest["created_at"])
    except ReceiptError:
        raise
    except (FileNotFoundError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ReceiptError(f"快照讀唔到：{type(exc).__name__}: {exc}") from exc
    kinds = {kind: {int(m.group(1)) for name in inputs if (m := _INPUT.fullmatch(name)) and m.group(2) == kind}
             for kind in ("Logic.json", "Auto_Scoring.csv")}
    races = _card_races(Path(meeting_dir))
    if not races or any(found != races for found in kinds.values()):
        raise ReceiptError("快照唔係完整全日")
    if "HKJC_Auto_Scoring.csv" not in inputs:
        raise ReceiptError("快照冇全日評分")
    try:
        with (snapshot / "HKJC_Auto_Scoring.csv").open(encoding="utf-8-sig", newline="") as fh:
            by_race = {}
            for row in csv.DictReader(fh):
                number = int(row["race_number"])
                by_race.setdefault(number, []).append(row)
        if not _same_card([{"race_number": n, "horses": horses} for n, horses in by_race.items()], snapshot, races):
            raise ReceiptError("全日評分同封存 Logic 唔同")
        from unified_reflector_core import prediction_rows_from_csvs
        for rows in prediction_rows_from_csvs([snapshot / "HKJC_Auto_Scoring.csv"]).values():
            if any(row["rank"] != row["derived_rank"] for row in rows):
                raise ReceiptError("覆盤排序同封存排名唔同")
    except ReceiptError:
        raise
    except (FileNotFoundError, ValueError, KeyError, TypeError, AttributeError, csv.Error) as exc:
        raise ReceiptError(f"全日評分讀唔到：{exc}") from exc
    return {"manifest_sha256": digest, "created_at": created, "inputs": inputs, "races": races}


def verify_inputs(meeting_dir, snapshot) -> dict:
    """部署讀嘅係場次目錄，所以佢入面嘅評分檔要同封存版本逐個一樣，多一個都唔得。"""
    meeting_dir = Path(meeting_dir)
    sealed = verify_snapshot(meeting_dir, snapshot)
    current = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
               for p in meeting_dir.iterdir() if _INPUT.fullmatch(p.name) or p.name == "HKJC_Auto_Scoring.csv"}
    if current != sealed["inputs"]:
        raise ReceiptError("場次目錄嘅評分檔同封存快照唔同")
    return sealed


def _add_file(target: Path, record: dict) -> None:
    """原子新增；已存在就失敗，永遠唔會覆寫舊記錄。"""
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".receipt-", dir=target.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            json.dump(record, out, ensure_ascii=False, sort_keys=True)
            out.flush()
            os.fsync(out.fileno())
        os.link(tmp, target)
    finally:
        os.unlink(tmp)


def _identity(meeting_dir: Path, snapshot: Path, manifest_sha256: str) -> dict:
    day, venue = meeting_dir.name.split("_", 1)
    return {"version": VERSION, "date": day, "venue": venue, "snapshot": snapshot.name,
            "manifest_sha256": manifest_sha256}


def begin_publication(meeting_dir, snapshot, *, started_at: datetime) -> str:
    """部署之前叫 → attempt ID。寫唔到就拋錯，caller 唔應該照部署。"""
    meeting_dir, snapshot = Path(meeting_dir), Path(snapshot)
    started = started_at.astimezone(timezone.utc)
    attempt = f"{started:%Y%m%dT%H%M%S%fZ}-{uuid.uuid4().hex[:8]}"
    digest = hashlib.sha256((snapshot / "manifest.json").read_bytes()).hexdigest()
    _add_file(meeting_dir / FOLDER / ATTEMPTS / f"{attempt}.json",
              {**_identity(meeting_dir, snapshot, digest), "started_at": started.isoformat()})
    return attempt


def mark_not_published(meeting_dir, attempt: str) -> None:
    """只可以喺確定冇上到板嗰陣叫；唔肯定就乜都唔寫。"""
    _add_file(Path(meeting_dir) / FOLDER / ATTEMPTS / f"{attempt}.failed", {"attempt": attempt})


def _same_card(card, snapshot: Path, races: set[int]) -> bool:
    """部署嗰份逐場、逐匹：馬號、馬名、分數、排名都要同封存 Logic 一樣（分數容差同頁面顯示一致）。"""
    if len({int(r["race_number"]) for r in card}) != len(card):
        return False
    shown = {int(r["race_number"]): r["horses"] for r in card if r.get("horses")}
    if shown.keys() != races:
        return False
    for number, horses in shown.items():
        sealed = json.loads((snapshot / f"Race_{number}_Logic.json").read_text(encoding="utf-8"))["horses"]
        if len(horses) != len(sealed) or {str(h["horse_number"]) for h in horses} != sealed.keys():
            return False
        for horse in horses:
            source = sealed[str(horse["horse_number"])]
            auto = source["python_auto"]
            if (" ".join(horse["horse_name"].casefold().split()) != " ".join(source["horse_name"].casefold().split())
                    or not math.isclose(float(horse["ability_score"]), float(auto["ability_score"]), abs_tol=.005)
                    or int(horse["rank"]) != int(auto["rank"])):
                return False
    return True


def _deployed_digest(output: str, payload_path: Path, meeting_dir: Path, snapshot: Path, races: set[int]) -> str:
    from shared_wong_choi.dashboard_payload_digest import payload_digest

    lines = [line for line in (output or "").splitlines() if line.startswith(_DIGEST_PREFIX)]
    found = re.fullmatch(_DIGEST_PREFIX + r" ([0-9a-f]{64})", lines[0]) if len(lines) == 1 else None
    if found is None:
        raise ReceiptError("部署冇報內容 hash")
    try:
        payload = json.loads(Path(payload_path).read_text(encoding="utf-8"))
        if payload_digest(payload) != found.group(1):
            raise ReceiptError("部署內容同 hash 唔夾")
        day, venue = meeting_dir.name.split("_", 1)
        cards = payload["races"][f"{day}|{venue}"]["races_by_analyst"]
        if not _same_card(cards["Kelvin"], snapshot, races):
            raise ReceiptError("部署內容嘅場次、馬匹、分數或者排名同封存快照唔同")
    except ReceiptError:
        raise
    except (FileNotFoundError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ReceiptError(f"部署內容冇呢個賽日或者讀唔到：{type(exc).__name__}: {exc}") from exc
    return found.group(1)


def write_receipt(meeting_dir, snapshot, *, deploy_output: str, payload_path, published_at: datetime,
                  attempt: str, run_id: str) -> Path:
    """部署成功之後先叫。核對唔到就拋錯，唔寫任何嘢。"""
    meeting_dir, snapshot = Path(meeting_dir), Path(snapshot)
    if published_at.utcoffset() is None:
        raise ReceiptError("發佈時間冇時區")
    sealed = verify_inputs(meeting_dir, snapshot)
    if not attempt:
        raise ReceiptError("部署之前冇發佈準備記錄")
    attempts, failed = _attempts(meeting_dir)
    prepared = attempts.get(attempt)
    if (prepared is None or attempt in failed or prepared["snapshot"] != snapshot.name
            or prepared["manifest_sha256"] != sealed["manifest_sha256"]
            or not sealed["created_at"] <= prepared["started_at"] <= published_at):
        raise ReceiptError("發佈準備記錄同快照或者時間唔夾")
    if sealed["created_at"] > published_at:
        raise ReceiptError("封存時間遲過發佈時間")
    digest = _deployed_digest(deploy_output, Path(payload_path), meeting_dir, snapshot, sealed["races"])
    published = published_at.astimezone(timezone.utc)
    target = meeting_dir / FOLDER / f"{published:%Y%m%dT%H%M%S%fZ}-{uuid.uuid4().hex[:8]}.json"
    _add_file(target, {**_identity(meeting_dir, snapshot, sealed["manifest_sha256"]), "attempt": attempt,
                       "published_at": published.isoformat(), "run_id": run_id, "dashboard_sha256": digest})
    return target


def _load(path: Path, meeting_dir: Path, clock="published_at", hashes=("manifest_sha256", "dashboard_sha256"),
          ids=("run_id", "attempt")) -> dict:
    try:
        row = json.loads(path.read_text(encoding="utf-8"))
        day, venue = meeting_dir.name.split("_", 1)
        if (row["version"] != VERSION or row["date"] != day or row["venue"] != venue
                or Path(row["snapshot"]).name != row["snapshot"] or not row["snapshot"].strip(".")
                or any(not _SHA.fullmatch(row[k]) for k in hashes) or any(not row[k] for k in ids)):
            raise ReceiptError("欄位唔啱")
        return {**row, clock: _time(row[clock])}
    except (FileNotFoundError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ReceiptError(f"收據壞咗：{path.name}: {exc}") from exc


def _attempts(meeting_dir: Path) -> tuple[dict[str, dict], set[str]]:
    """→（全部準備過嘅發佈、當中確定冇上板嗰啲 ID）"""
    folder = meeting_dir / FOLDER / ATTEMPTS
    attempts = {p.stem: _load(p, meeting_dir, "started_at", ("manifest_sha256",), ()) for p in scan(folder, "*.json")}
    failed = set()
    for path in scan(folder, "*.failed"):
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
            if record != {"attempt": path.stem} or path.stem not in attempts:
                raise ReceiptError("失敗標記同準備記錄唔夾")
        except (FileNotFoundError, ValueError, TypeError) as exc:
            raise ReceiptError(f"失敗標記壞咗：{path.name}") from exc
        failed.add(path.stem)
    return attempts, failed


def board_snapshot(meeting_dir, snapshot_root, post: datetime) -> Path | None:
    """**只供砌板**：今次準備上板（或者而家喺板上）嗰份快照。砌板嗰刻未有收據，所以唔可以用收據揀；
    正式覆盤一定要用 `last_published`。冇準備記錄（舊賽日）= None。"""
    attempts, failed = _attempts(Path(meeting_dir))
    rows = [row for key, row in attempts.items() if key not in failed and row["started_at"] < post]
    if not rows:
        return None
    row = max(rows, key=lambda r: r["started_at"])
    snapshot = Path(snapshot_root) / row["snapshot"]
    if hashlib.sha256((snapshot / "manifest.json").read_bytes()).hexdigest() != row["manifest_sha256"]:
        raise ReceiptError("manifest 同發佈準備記錄唔夾")
    return snapshot


def last_published(meeting_dir, snapshot_root, post: datetime) -> tuple[Path, datetime, datetime]:
    """→（快照、封存時間、發佈時間）＝開跑前最後一次成功部署嗰份。

    最後嗰張驗唔到、或者之後有一次部署未核實，就拋錯，唔會退去再早一張：嗰張先係觀眾最後見到嘅版本，
    靜靜換另一份評係錯答案。
    """
    meeting_dir = Path(meeting_dir)
    rows = [_load(p, meeting_dir) for p in sorted(scan(meeting_dir / FOLDER, "*.json"))]
    attempts, failed = _attempts(meeting_dir)
    for row in rows:
        prepared = attempts.get(row["attempt"])
        if (prepared is None or row["attempt"] in failed
                or prepared["snapshot"] != row["snapshot"]
                or prepared["manifest_sha256"] != row["manifest_sha256"]
                or prepared["started_at"] > row["published_at"]):
            raise ReceiptError("收據同發佈準備記錄唔夾")
    settled = {r["attempt"] for r in rows} | failed
    rows = [r for r in rows if r["published_at"] < post]
    if not rows:
        raise ReceiptError("開跑前冇成功發佈收據")
    latest = max(r["published_at"] for r in rows)
    chosen = {(r["snapshot"], r["manifest_sha256"]) for r in rows if r["published_at"] == latest}
    if len(chosen) != 1:
        raise ReceiptError("同一時間有兩份唔同嘅發佈")
    began = min(attempts[r["attempt"]]["started_at"] if r["attempt"] in attempts else latest for r in rows if r["published_at"] == latest)
    if any(began < row["started_at"] < post for key, row in attempts.items() if key not in settled):
        raise ReceiptError("之後仲有一次部署未核實，唔知最後上板係邊份")
    name, digest = chosen.pop()
    snapshot = Path(snapshot_root) / name
    created = verify_snapshot(meeting_dir, snapshot, digest)["created_at"]
    if created > began:
        raise ReceiptError("封存時間遲過發佈準備時間")
    return snapshot, created, latest
