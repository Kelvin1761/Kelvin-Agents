"""HKJC 發佈收據（I278）：證明邊份賽前快照真係部署成功過，同幾時成功。

快照係發佈之前封存，`created_at` 早過開跑唔等於上過板：後面嘅 evidence、欄位合約或者部署可以失敗。
收據喺部署成功之後先寫，一次部署一個新檔，只加唔改；同一份快照重發就有多張收據。

`RECEIPT_CUTOVER` 或之後嘅香港賽日，正式覆盤只認收據；之前嘅賽日照舊用 `created_at`，唔補造收據。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import uuid
from datetime import date, datetime, timezone
from pathlib import Path

RECEIPT_CUTOVER = date(2027, 1, 1)
FOLDER = "HKJC_Publication_Receipts"
SNAPSHOT_FOLDER = "Prediction_Snapshots"
VERSION = 1
UNVERIFIED = "HKJC_PUBLICATION_UNVERIFIED"  # 排程靠呢個字分開「未有賽果」同「永遠核實唔到」
_SHA = re.compile(r"[0-9a-f]{64}")
_INPUT = re.compile(r"Race_(\d+)_(Logic\.json|Auto_Scoring\.csv)")
_DIGEST_PREFIX = "WC_DASHBOARD_JSON_SHA256_V1:"


class ReceiptError(ValueError):
    """未能證明呢份快照發佈過。"""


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
    return {int(m.group(1)) for p in meeting_dir.glob("*排位表.md") if (m := re.search(r"Race\s*(\d+)", p.name, re.I))}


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
        inputs = {row["name"]: row["sha256"] for row in manifest["files"] if _INPUT.fullmatch(row["name"])}
        for name, expected in inputs.items():
            if hashlib.sha256((snapshot / name).read_bytes()).hexdigest() != expected:
                raise ReceiptError(f"快照檔 hash 唔夾：{name}")
        created = _time(manifest["created_at"])
    except ReceiptError:
        raise
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ReceiptError(f"快照讀唔到：{type(exc).__name__}: {exc}") from exc
    kinds = {kind: {int(m.group(1)) for name in inputs if (m := _INPUT.fullmatch(name)) and m.group(2) == kind}
             for kind in ("Logic.json", "Auto_Scoring.csv")}
    races = _card_races(Path(meeting_dir))
    if not races or any(found != races for found in kinds.values()):
        raise ReceiptError("快照唔係完整全日")
    return {"manifest_sha256": digest, "created_at": created, "inputs": inputs, "races": races}


def verify_inputs(meeting_dir, snapshot) -> dict:
    """部署讀嘅係場次目錄，所以佢入面嘅評分檔要同封存版本逐個一樣，多一個都唔得。"""
    meeting_dir = Path(meeting_dir)
    sealed = verify_snapshot(meeting_dir, snapshot)
    current = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
               for p in meeting_dir.glob("Race_*") if _INPUT.fullmatch(p.name)}
    if current != sealed["inputs"]:
        raise ReceiptError("場次目錄嘅評分檔同封存快照唔同")
    return sealed


def _deployed_digest(output: str, payload_path: Path, meeting_dir: Path, races: set[int]) -> str:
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
        cards = payload["races"][f"{day}|{venue}"]["races_by_analyst"].values()
        if not any({int(r["race_number"]) for r in card if r.get("horses")} == races for card in cards):
            raise ReceiptError("部署內容冇齊呢個賽日嘅場次")
    except ReceiptError:
        raise
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ReceiptError(f"部署內容冇呢個賽日或者讀唔到：{type(exc).__name__}: {exc}") from exc
    return found.group(1)


def write_receipt(meeting_dir, snapshot, *, deploy_output: str, payload_path, published_at: datetime,
                  run_id: str) -> Path:
    """部署成功之後先叫。核對唔到就拋錯，唔寫任何嘢。"""
    meeting_dir, snapshot = Path(meeting_dir), Path(snapshot)
    if published_at.utcoffset() is None:
        raise ReceiptError("發佈時間冇時區")
    sealed = verify_inputs(meeting_dir, snapshot)
    if sealed["created_at"] > published_at:
        raise ReceiptError("封存時間遲過發佈時間")
    digest = _deployed_digest(deploy_output, Path(payload_path), meeting_dir, sealed["races"])
    day, venue = meeting_dir.name.split("_", 1)
    published = published_at.astimezone(timezone.utc)
    record = {"version": VERSION, "date": day, "venue": venue, "snapshot": snapshot.name,
              "manifest_sha256": sealed["manifest_sha256"], "published_at": published.isoformat(),
              "run_id": run_id, "dashboard_sha256": digest}
    folder = meeting_dir / FOLDER
    folder.mkdir(exist_ok=True)
    target = folder / f"{published:%Y%m%dT%H%M%S%fZ}-{uuid.uuid4().hex[:8]}.json"
    fd, tmp = tempfile.mkstemp(prefix=".receipt-", dir=folder)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            json.dump(record, out, ensure_ascii=False, sort_keys=True)
            out.flush()
            os.fsync(out.fileno())
        os.link(tmp, target)  # 已存在就失敗，永遠唔會覆寫舊收據
    finally:
        os.unlink(tmp)
    return target


def _load(path: Path, meeting_dir: Path) -> dict:
    try:
        row = json.loads(path.read_text(encoding="utf-8"))
        day, venue = meeting_dir.name.split("_", 1)
        if (row["version"] != VERSION or row["date"] != day or row["venue"] != venue
                or Path(row["snapshot"]).name != row["snapshot"] or not row["snapshot"].strip(".")
                or not row["run_id"]
                or any(not _SHA.fullmatch(row[k]) for k in ("manifest_sha256", "dashboard_sha256"))):
            raise ReceiptError("欄位唔啱")
        return {**row, "published_at": _time(row["published_at"])}
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ReceiptError(f"收據壞咗：{path.name}: {exc}") from exc


def last_published(meeting_dir, snapshot_root, post: datetime) -> tuple[Path, datetime, datetime]:
    """→（快照、封存時間、發佈時間）＝開跑前最後一次成功部署嗰份。

    最後嗰張驗唔到就拋錯，唔會退去再早一張：嗰張先係觀眾最後見到嘅版本，靜靜換另一份評係錯答案。
    """
    meeting_dir = Path(meeting_dir)
    rows = [_load(p, meeting_dir) for p in sorted((meeting_dir / FOLDER).glob("*.json"))]
    rows = [r for r in rows if r["published_at"] < post]
    if not rows:
        raise ReceiptError("開跑前冇成功發佈收據")
    latest = max(r["published_at"] for r in rows)
    chosen = {(r["snapshot"], r["manifest_sha256"]) for r in rows if r["published_at"] == latest}
    if len(chosen) != 1:
        raise ReceiptError("同一時間有兩份唔同嘅發佈")
    name, digest = chosen.pop()
    snapshot = Path(snapshot_root) / name
    created = verify_snapshot(meeting_dir, snapshot, digest)["created_at"]
    if created > latest:
        raise ReceiptError("封存時間遲過發佈時間")
    return snapshot, created, latest
