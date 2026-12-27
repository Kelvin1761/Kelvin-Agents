#!/usr/bin/env python3
"""研究證據完整性（系統升級第二輪第 2 項，2026-11-25）：證據記錄指住嘅 artifact 仲喺唔喺度。

點解：`evidence/records/prediction/*` 用絕對路徑＋sha256 封印每份預測快照。檔一搬（NBA 賽後歸檔用 `shutil.move`），
之後每次研究覆核都驗唔到 —— 2026-10-21 → 11-25 research-review 日日 failed，一個月冇人知（EXP-20261125-03）。
設計上「搬咗」本身就係證據改變（覆核會 fail-closed），所以唔可以靠「搵返 bytes 就當冇搬」去補；
正確做法係**唔准搬**（搬嘢嘅 step 要抄、原位留低），同埋**第二日就捉到**。呢個腳本做後者。

判斷（同覆核用嘅 resolver 一樣：`research_prediction_artifacts._offloaded_candidate`）：
  * 原路徑有 → ok；冇但官方 offload 位置有（AU／HKJC 舊快照搬去外置碟）→ ok（relocated）；兩個都冇 → missing。
  * sha256 抽查：每次隨機抽 `--sample` 個 ok 嘅 artifact 讀 bytes 核對（全部讀要幾 GB）。
狀態寫 `<WongChoiControl>/evidence_integrity_state.json`；**missing 比上次多 = ❌**（舊嘅已知 missing 只報數）。
  * 記錄本身都要驗（2026-12-26）：JSON 壞、content hash 唔啱、冇 artifact、冇 sha256 = ❌（以前只加統計，照報綠燈）。
  * 帳係 append-only：狀態檔記住見過嘅 record ID，之後少咗任何一個 = ❌。首次執行建立名單＝warn（未能逐 ID 比較歷史），
    但會用舊狀態逐 domain 預測記錄數捉縮減（縮減 = ❌，唔寫名單，直到人手處理）。
    名單淨係寫喺狀態檔，證據帳本身永遠唯讀。

    python3 evidence_integrity.py [--sample 200] [--json]
"""
from __future__ import annotations

import argparse
import hashlib
import fcntl
import json
import os
import random
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, unquote

REPO = Path(__file__).resolve().parents[2]
CONTROL = Path(os.environ.get("WONGCHOI_CONTROL_STATE_ROOT") or Path.home() / "WongChoiData" / "WongChoiControl")
STATE = CONTROL / "evidence_integrity_state.json"
# 機器可讀標記（獨立一行）：健康.sh 用佢分「首次建立名單」同「冇少」，唔好靠中文句子（以前字唔夾，首次被誤報成冇少）
FIRST_INVENTORY_MARKER = "EVIDENCE_FIRST_INVENTORY=1"
sys.path.insert(0, str(REPO / ".agents" / "skills"))
from shared_wong_choi.evidence import _SHA256, _hash_payload


class ArchiveOffline(Exception):
    """外置碟離線，未能核對。"""


def _archive_mounted(root: Path) -> bool:
    from offload_prediction_snapshots import mount_point
    return mount_point(root) not in (Path("/"), Path("/System/Volumes/Data"))


def _resolver():
    """覆核用嘅 offload resolver ＋ 已知嘅 AU 歸檔搬遷（`AU_Racing/<場次>` → `AU_Racing/Archive/<場次>`，再可能 offload 去外置碟）。

    AU 歸檔成個場次資料夾搬入 Archive/（AGENTS.md：Archive/ 係語料一部分），所以證據路徑全部唔再指住 bytes；
    bytes 冇冇（2026-11-25 抽查 2,875／2,875 搵到），只係搬咗。呢度當「已知搬遷」，但覆核本身睇唔到（冇 relocation root）。
    """
    sys.path.insert(0, str(REPO / ".agents" / "skills"))
    sys.path.insert(0, str(REPO / ".agents" / "scripts"))
    from shared_wong_choi.research_prediction_artifacts import SNAPSHOT_FOLDERS, _offloaded_candidate
    import wongchoi_paths

    def offline(meeting: Path, name: str) -> bool:
        marker = wongchoi_paths.snapshot_offload_marker(meeting, name)
        if (meeting / name).is_dir() or not marker.is_file():
            return False
        try:
            wongchoi_paths.snapshot_offload_relative_path(marker)
        except (OSError, ValueError, wongchoi_paths.SnapshotArchiveOffline):
            return False
        return not _archive_mounted(Path(wongchoi_paths.SNAPSHOT_ARCHIVE_ROOT))

    def resolve(path: Path):
        parts = path.parts
        hits = [i for i, part in enumerate(parts) if part in SNAPSHOT_FOLDERS]
        if len(hits) == 1 and offline(Path(*parts[:hits[0]]), parts[hits[0]]):
            raise ArchiveOffline(str(path))
        alt = _offloaded_candidate(path)
        if alt is not None and Path(alt).is_file():
            return alt
        parts = path.parts
        if "_results_brief_versions" in parts:
            i = parts.index("_results_brief_versions")
            meeting = Path(*parts[:i])
            if meeting.name.endswith(" NBA Analysis"):
                root = wongchoi_paths.NBA_ANALYSIS
                for folder in [root / meeting.name, *sorted(root.glob(f"{meeting.name} rerun *"))]:
                    candidate = folder / Path(*parts[i:])
                    if candidate.is_file():
                        return candidate
        if "_prediction_snapshots" in parts:
            i = parts.index("_prediction_snapshots")
            meeting = Path(*parts[:i])
            archived = meeting.parent / "Archive" / meeting.name
            if archived.is_dir():
                if offline(archived, "_prediction_snapshots"):
                    raise ArchiveOffline(str(path))
                try:
                    folder = wongchoi_paths.prediction_snapshot_dir(archived, "_prediction_snapshots")
                except Exception:  # noqa: BLE001 — 外置碟冇插
                    return None
                cand = Path(folder) / Path(*parts[i + 1:])
                return cand if cand.is_file() else None
        return None
    return resolve


def _record_problem(rec, path: Path, *, prediction: bool = True) -> str | None:
    """同寫入端（`evidence.EvidenceStore`）一致嘅封印檢查；啱就回 None。"""
    if not isinstance(rec, dict):
        return "唔係 JSON object"
    if rec.get("content_hash") != _hash_payload({k: v for k, v in rec.items() if k != "content_hash"}):
        return "content hash 唔啱"
    if quote(str(rec.get("record_id")), safe="._-") + ".json" != path.name:
        return "record ID 同檔名唔啱"
    if not prediction:
        return None
    refs = rec.get("artifacts")
    if not isinstance(refs, list) or not refs:
        return "冇 artifact"
    if any(not isinstance(a, dict) or not isinstance(a.get("path"), str) or not a.get("path") or not _SHA256.fullmatch(str(a.get("sha256"))) for a in refs):
        return "artifact 冇路徑或者 sha256 格式唔啱"
    return None


def _record_ids(records_dir: Path) -> list[str]:
    """全本帳（四種記錄）嘅 ID，淨係睇檔名。"""
    return sorted({f"{folder.name}/{unquote(f.stem)}"
                   for folder in {records_dir, *records_dir.parent.glob("*")} for f in folder.glob("*.json")})


def scan(records_dir: Path | None = None, *, sample: int = 200, seed: int | None = None,
         offloaded=None) -> dict:
    records_dir = records_dir or CONTROL / "evidence" / "records" / "prediction"
    offloaded = offloaded or _resolver()
    counts: dict[str, Counter] = {}
    missing: list[str] = []
    offline: list[str] = []
    ok_refs: list[tuple[str, str]] = []
    files = sorted(records_dir.glob("*.json"))
    errors: list[str] = [] if files else [f"{records_dir}：一份預測證據都冇"]
    other_files = [f for kind in ("model_release", "decision", "settlement")
                   for f in sorted((records_dir.parent / kind).glob("*.json"))]
    for f in files + other_files:
        try:
            rec = json.loads(f.read_text(encoding="utf-8"))
            problem = _record_problem(rec, f, prediction=f.parent == records_dir)
        except (OSError, ValueError):
            problem = "讀唔到／JSON 壞"
        if problem:
            counts.setdefault("unreadable", Counter())["records"] += 1
            errors.append(f"{f.parent.name}/{f.name}：{problem}")
            continue
        if f.parent != records_dir:
            continue
        domain = str(rec.get("domain") or (rec.get("body") or {}).get("domain") or f.name.split("%3A")[1:2] or "?")
        domain = domain.strip("[]'\"") or "?"
        c = counts.setdefault(domain, Counter())
        c["records"] += 1
        for a in rec["artifacts"]:
            c["refs"] += 1
            p = Path(a["path"])
            if p.is_file():
                c["direct"] += 1
                ok_refs.append((str(p), a["sha256"]))
                continue
            alt = None
            try:
                alt = offloaded(p)
            except ArchiveOffline:
                c["offline"] += 1
                offline.append(f"{domain}:{p}")
                continue
            except Exception:  # noqa: BLE001 — resolver 拋錯 = 搵唔到
                alt = None
            if alt is not None and Path(alt).is_file():
                c["relocated"] += 1
                ok_refs.append((str(alt), a["sha256"]))
            else:
                c["missing"] += 1
                missing.append(f"{domain}:{p}")
    rng = random.Random(seed)
    bad_sha = []
    for path, want in rng.sample(ok_refs, min(sample, len(ok_refs))):
        h = hashlib.sha256()
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
        if h.hexdigest() != want:
            bad_sha.append(path)
    return {"at": datetime.now(timezone.utc).isoformat(),
            "domains": {d: dict(c) for d, c in sorted(counts.items())},
            "record_errors": errors, "record_ids": _record_ids(records_dir),
            "missing_total": len(missing), "missing": sorted(missing),
            "offline_total": len(offline), "offline": sorted(offline),
            "sha_checked": min(sample, len(ok_refs)), "sha_mismatch": bad_sha}


def compare(report: dict, previous: dict | None) -> dict:
    prev = set((previous or {}).get("missing") or [])
    new = [m for m in report["missing"] if m not in prev]
    known = set((previous or {}).get("record_errors") or [])
    new_errors = [e for e in report["record_errors"] if e not in known]
    lost = sorted(set((previous or {}).get("record_ids") or []) - set(report["record_ids"]))
    first = "record_ids" not in (previous or {})
    shrunk = []
    if first:
        # 舊版狀態冇 ID 名單：逐 ID 比較唔到，至少用舊版逐 domain 預測記錄數捉明顯縮減
        for domain, old in sorted(((previous or {}).get("domains") or {}).items()):
            if domain == "unreadable" or not isinstance(old, dict):
                continue
            now = (report["domains"].get(domain) or {}).get("records", 0)
            if isinstance(old.get("records"), int) and now < old["records"]:
                shrunk.append(f"{domain}：預測記錄 {old['records']} → {now}")
    pending = (previous or {}).get("inventory_shrink_pending") or []
    bad = pending or new or report["sha_mismatch"] or report["record_errors"] or lost or shrunk
    # 首次建立名單 = 未證明歷史冇少，唔可以報 ok
    level = "bad" if bad else ("offline" if report.get("offline_total") else "warn" if report["missing_total"] or report["record_errors"] or first else "ok")
    return {"level": level, "new_missing": new, "known_missing": report["missing_total"] - len(new),
            "new_record_errors": new_errors, "lost_records": lost, "shrunk_domains": shrunk,
            "first_inventory": first, "inventory_shrink_pending": pending}


def _write_state(value: dict) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE.with_name(f".{STATE.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, STATE)


def _main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--sample", type=int, default=200)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--no-state", action="store_true", help="唔寫狀態（試跑）")
    ap.add_argument("--accept-current", action="store_true",
                    help="將而家嘅 missing／壞記錄／少咗嘅 ID 記做已知（只喺人手核實過冇得還原之後用；例：指去系統 tmp 嘅舊測試殘留）")
    a = ap.parse_args(argv)
    try:
        previous = json.loads(STATE.read_text(encoding="utf-8"))
        if not isinstance(previous, dict):
            raise ValueError("expected dict")
    except FileNotFoundError:
        previous = None
    except (OSError, ValueError) as exc:
        if not a.accept_current:   # 當冇狀態就會靜靜忘記見過嘅 record ID
            print(f"❌ 狀態檔讀唔到，唔知以前見過邊啲證據記錄：{STATE}（{type(exc).__name__}）；"
                  "核實過證據帳冇少嘢先用 --accept-current 重建")
            return 1
        previous = None
    report = scan(sample=a.sample)
    verdict = compare(report, previous)
    if not a.no_state and not report.get("offline_total") and (verdict["level"] != "bad" or a.accept_current):
        # 有新 missing 唔會寫入 —— 下次照樣報，直到有人處理（還原或者記錄原因）
        _write_state(report)
    elif not a.no_state and verdict["shrunk_domains"]:
        _write_state((previous or {}) | {"inventory_shrink_pending": verdict["shrunk_domains"]})
    elif not a.no_state:
        # 紅燈期間新入帳嘅 ID 都要記低（只加唔減），唔係之後唔見咗冇人知。
        # 首次建立名單就見到記錄數縮減：唔寫名單，否則下次會當縮減後嘅數做基準、紅燈自己消失。
        previous = previous or {}
        _write_state(previous | {"record_ids": sorted({*(previous.get("record_ids") or []), *report["record_ids"]})})
    if a.json:
        print(json.dumps(report | {"verdict": verdict}, ensure_ascii=False, indent=1))
    else:
        for d, c in report["domains"].items():
            print(f"{d}: {c.get('records', 0)} 記錄、{c.get('refs', 0)} artifact —— 原位 {c.get('direct', 0)}、"
                  f"offload {c.get('relocated', 0)}、冇咗 {c.get('missing', 0)}、離線未核對 {c.get('offline', 0)}")
        print(f"sha256 抽查 {report['sha_checked']} 個，對唔上 {len(report['sha_mismatch'])}")
        print(f"證據帳 {len(report['record_ids'])} 份記錄"
              + ("（首次建立名單核對：未能逐 ID 比較歷史）" if verdict["first_inventory"] else "")
              + f"、壞記錄 {len(report['record_errors'])}、比以前少咗 {len(verdict['lost_records'])}")
        if verdict["first_inventory"]:
            print(FIRST_INVENTORY_MARKER)
        for s in verdict["shrunk_domains"] or verdict["inventory_shrink_pending"]:
            print("  記錄數比舊版少：" + s)
        print(f"判斷：{verdict['level']}（新冇咗 {len(verdict['new_missing'])}、已知 {verdict['known_missing']}）")
        for e in verdict["new_record_errors"][:10]:
            print("  壞記錄：" + e)
        for i in verdict["lost_records"][:10]:
            print("  記錄唔見咗：" + i)
        for m in verdict["new_missing"][:10]:
            print("  新冇咗：" + m)
    return {"ok": 0, "warn": 0, "offline": 10, "bad": 1}[verdict["level"]]


def main(argv=None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if "--no-state" in args:
        return _main(argv)
    STATE.parent.mkdir(parents=True, exist_ok=True)
    with STATE.with_name(STATE.name + ".lock").open("a") as lock:
        deadline = time.monotonic() + 5
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    print("❌ 證據健康檢查等鎖逾時，請檢查另一個掃描", file=sys.stderr)
                    return 1
                time.sleep(0.1)
        return _main(argv)


if __name__ == "__main__":
    sys.exit(main())
