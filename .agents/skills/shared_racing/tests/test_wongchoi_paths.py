from __future__ import annotations

import sys
from pathlib import Path
from unittest import mock

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(PROJECT_ROOT))

from wongchoi_paths import SnapshotArchiveOffline, is_materialized_file, prediction_snapshot_dir  # noqa: E402


def test_materialized_file_must_be_readable(tmp_path: Path) -> None:
    path = tmp_path / "analysis.md"
    path.write_text("ready", encoding="utf-8")

    assert is_materialized_file(path) is True

    with mock.patch.object(Path, "open", side_effect=PermissionError("TCC blocked")):
        assert is_materialized_file(path) is False


def test_zero_byte_file_is_not_materialized(tmp_path: Path) -> None:
    path = tmp_path / "empty.md"
    path.touch()

    assert is_materialized_file(path) is False


@pytest.mark.parametrize("text", [
    "", '{"archive_relpath": "hkjc/x"', '{"archive_relpath": hkjc}', "[]", "null", "{}",
    '{"archive_relpath": null}', '{"archive_relpath": 5}', '{"archive_relpath": ""}', '{"archive_relpath": "../x"}',
    '{"archive_relpath": "hkjc/x\\u0000y"}',
])
def test_damaged_offload_marker_never_reads_as_no_snapshots(tmp_path: Path, text: str) -> None:
    meeting = tmp_path / "2026-09-06_ShaTin"
    meeting.mkdir()
    (meeting / "_prediction_snapshots.offloaded.json").write_text(text, encoding="utf-8")
    with pytest.raises(SnapshotArchiveOffline):
        prediction_snapshot_dir(meeting, archive_root=tmp_path)
