from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path


PACKAGE_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PACKAGE_ROOT.parent))

from shared_wong_choi.immutable_snapshot import create_immutable_snapshot  # noqa: E402


def test_completion_clock_is_taken_after_copy(tmp_path, monkeypatch):
    import shared_wong_choi.immutable_snapshot as snapshots

    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    end = datetime(2026, 1, 1, 1, tzinfo=timezone.utc)
    class Clock(datetime):
        current = start

        @classmethod
        def now(cls, tz=None):
            return cls.current.astimezone(tz)

    (tmp_path / 'report.md').write_text('prediction')
    copy = snapshots.shutil.copy2
    def delayed_copy(*args):
        result = copy(*args)
        Clock.current = end
        return result

    monkeypatch.setattr(snapshots, 'datetime', Clock)
    monkeypatch.setattr(snapshots.shutil, 'copy2', delayed_copy)
    snapshot = create_immutable_snapshot(tmp_path, domain='au', event_id='test',
                                         patterns=['report.md'], at=start,
                                         seal_at_completion=True)
    manifest = json.loads((snapshot / 'manifest.json').read_text())
    assert datetime.fromisoformat(manifest['created_at']) == end
    assert snapshot.name.startswith(end.strftime('%Y%m%dT%H%M%S'))


def test_snapshot_is_create_only_and_identical_retry_is_reused(tmp_path: Path) -> None:
    (tmp_path / "report.md").write_text("prediction\n", encoding="utf-8")
    at = datetime(2026, 8, 26, 10, tzinfo=timezone.utc)
    first = create_immutable_snapshot(
        tmp_path,
        domain="tennis",
        event_id="2026-08-26",
        patterns=["report.md"],
        recommendations=[{"id": 1, "decision": "BET"}],
        at=at,
    )
    second = create_immutable_snapshot(
        tmp_path,
        domain="tennis",
        event_id="2026-08-26",
        patterns=["report.md"],
        recommendations=[{"id": 1, "decision": "BET"}],
        at=datetime(2026, 8, 26, 11, tzinfo=timezone.utc),
    )
    assert first == second
    manifest = json.loads((first / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["append_only"] is True
    assert (first / "report.md").read_text(encoding="utf-8") == "prediction\n"


def test_material_change_creates_new_snapshot(tmp_path: Path) -> None:
    source = tmp_path / "report.md"
    source.write_text("first\n", encoding="utf-8")
    first = create_immutable_snapshot(
        tmp_path,
        domain="tennis",
        event_id="2026-08-26",
        patterns=["*.md"],
    )
    source.write_text("second\n", encoding="utf-8")
    second = create_immutable_snapshot(
        tmp_path,
        domain="tennis",
        event_id="2026-08-26",
        patterns=["*.md"],
    )
    assert first != second
    assert (first / "report.md").read_text(encoding="utf-8") == "first\n"


def test_generated_additional_file_is_hash_pinned_without_mutating_source(tmp_path: Path) -> None:
    source = tmp_path / "report.md"
    source.write_text("prediction\n", encoding="utf-8")
    payload = b'{"schema_version":"test/v1"}\n'

    first = create_immutable_snapshot(
        tmp_path,
        domain="au",
        event_id="2026-09-13 Test Race 1-1",
        patterns=["report.md"],
        additional_files={"AU_Research_Feature_Provenance.json": payload},
    )
    second = create_immutable_snapshot(
        tmp_path,
        domain="au",
        event_id="2026-09-13 Test Race 1-1",
        patterns=["report.md"],
        additional_files={"AU_Research_Feature_Provenance.json": payload},
    )

    assert first == second
    assert not (tmp_path / "AU_Research_Feature_Provenance.json").exists()
    assert (first / "AU_Research_Feature_Provenance.json").read_bytes() == payload
    manifest = json.loads((first / "manifest.json").read_text(encoding="utf-8"))
    assert [item["name"] for item in manifest["files"]] == [
        "AU_Research_Feature_Provenance.json",
        "report.md",
    ]


def test_additional_file_rejects_collision_or_unsafe_name(tmp_path: Path) -> None:
    (tmp_path / "report.md").write_text("prediction\n", encoding="utf-8")
    for name in ("report.md", "../escape.json", "nested/file.json"):
        try:
            create_immutable_snapshot(
                tmp_path,
                domain="au",
                event_id="2026-09-13 Test Race 1-1",
                patterns=["report.md"],
                additional_files={name: b"{}\n"},
            )
        except ValueError:
            pass
        else:  # pragma: no cover - assertion message is clearer than parametrising here.
            raise AssertionError(f"unsafe additional file accepted: {name}")


def test_reuse_skips_fifo_manifest_without_blocking(tmp_path: Path) -> None:
    import os
    (tmp_path / 'report.md').write_text('prediction\n')
    bad = tmp_path / '_prediction_snapshots' / 'old'
    bad.mkdir(parents=True)
    os.mkfifo(bad / 'manifest.json')
    snapshot = create_immutable_snapshot(tmp_path, domain='tennis', event_id='test', patterns=['report.md'])
    assert snapshot != bad
    assert (snapshot / 'manifest.json').is_file()
