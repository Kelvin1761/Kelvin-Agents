"""讀已封存預測快照：先對 manifest 嘅檔名、長度、SHA，再解析核實過嗰份 bytes。

* 啱 → 回核實過嘅 bytes。
* 唔啱（改過、少咗、manifest 冇列、manifest 壞）→ `SnapshotCorrupt`。唔會靜靜退用舊版或者現行目錄。
* 舊快照冇 manifest、或者 manifest 成份冇 SHA → 照舊讀到，但 `verified` 係 False，caller 要標明「未核實」。
"""
from __future__ import annotations

import hashlib
import json
import re
from fnmatch import fnmatch
from pathlib import Path

_SHA256 = re.compile(r"[0-9a-f]{64}")


class SnapshotCorrupt(RuntimeError):
    """快照同自己份 manifest 對唔上。"""


def load_manifest(path: Path) -> tuple[dict, bytes]:
    try:
        raw = Path(path).read_bytes()
        manifest = json.loads(raw)
        if not isinstance(manifest, dict):
            raise ValueError("唔係 JSON object")
    except (OSError, ValueError) as exc:
        raise SnapshotCorrupt(f"{path}：manifest 讀唔到（{type(exc).__name__}）") from exc
    return manifest, raw


class SealedSnapshot:
    def __init__(self, directory: Path):
        self.directory = Path(directory)
        self.manifest_sha256: str | None = None
        self._files: dict[str, dict] = {}
        path = self.directory / "manifest.json"
        if path.is_file():
            manifest, raw = load_manifest(path)
            self.manifest_sha256 = hashlib.sha256(raw).hexdigest()
            entries = manifest.get("files")
            formal = bool(manifest.get("append_only") or manifest.get("immutable_prediction_snapshot"))
            if formal and (not isinstance(entries, list) or not entries or
                           any(not isinstance(e, dict) or "sha256" not in e for e in entries)):
                raise SnapshotCorrupt(f"{path}：正式封存檔案清單壞咗")
            if isinstance(entries, list) and any(not isinstance(e, dict) for e in entries):
                raise SnapshotCorrupt(f"{path}：檔案清單格式唔啱")
            entries = entries if isinstance(entries, list) else []
            if any("sha256" in e for e in entries):
                for entry in entries:
                    name = entry.get("name")
                    if (not isinstance(name, str) or Path(name).name != name or name in ("", ".", "..", "manifest.json") or name in self._files
                            or not _SHA256.fullmatch(str(entry.get("sha256")))):
                        raise SnapshotCorrupt(f"{path}：檔案清單格式唔啱")
                    self._files[name] = entry
        self.verified = bool(self._files)

    def names(self, pattern: str = "*") -> list[str]:
        """manifest 列咗嘅同磁碟有嘅都計，少咗或者多咗嘅檔讀嗰陣先會報錯。"""
        found = {p.name for p in self.directory.glob(pattern) if p.is_file() and p.name != "manifest.json"}
        return sorted(found | {name for name in self._files if fnmatch(name, pattern)})

    def read(self, name: str) -> bytes:
        try:
            raw = (self.directory / name).read_bytes()
        except OSError as exc:
            if self.verified:
                raise SnapshotCorrupt(f"{self.directory}/{name}：封存檔讀唔到（{type(exc).__name__}）") from exc
            raise
        if self.verified:
            entry = self._files.get(name)
            if entry is None:
                raise SnapshotCorrupt(f"{self.directory}/{name}：manifest 冇列呢個檔")
            if entry.get("bytes", len(raw)) != len(raw) or hashlib.sha256(raw).hexdigest() != entry["sha256"]:
                raise SnapshotCorrupt(f"{self.directory}/{name}：內容同封存時唔同")
        return raw

    def verify(self) -> bool:
        """單場次用：評分 CSV 同 Logic 全部核實一次。→ 有冇得核實。"""
        for pattern in ("*Auto_Scoring.csv", "Race_*_Logic.json", "Race_Snapshot_Scope.json"):
            for name in self.names(pattern):
                self.read(name)
        return self.verified


def sort_snapshot_candidates(candidates):
    """Newest aware manifest timestamp first; break ties by path."""
    from datetime import timezone
    return sorted(candidates, key=lambda item: (item[0].astimezone(timezone.utc), str(item[1])), reverse=True)
