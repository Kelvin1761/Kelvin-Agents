from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

PACKAGE_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PACKAGE_ROOT.parent))

from shared_wong_choi.artifact_archive import (  # noqa: E402
    ArtifactArchiveError,
    archive_copy,
    artifact_digest,
    mirror_artifact,
    record_remote_mirror_proof,
    restore_artifact,
)


def test_archive_copy_is_verified_idempotent_and_keeps_source(tmp_path: Path) -> None:
    hot = tmp_path / "hot"
    source = hot / "meeting"
    source.mkdir(parents=True)
    (source / "result.json").write_text('{"winner": 3}\n', encoding="utf-8")
    (source / "report.md").write_text("Gold\n", encoding="utf-8")
    warm = tmp_path / "warm"
    warm.mkdir()
    catalog = tmp_path / "catalog"

    first = archive_copy(
        source,
        warm_root=warm,
        catalog_root=catalog,
        domain="au",
        artifact_class="settled-meeting",
        allowed_roots=[hot],
        created_at="2026-08-27T00:00:00+00:00",
    )
    second = archive_copy(
        source,
        warm_root=warm,
        catalog_root=catalog,
        domain="au",
        artifact_class="settled-meeting",
        allowed_roots=[hot],
        created_at="2026-08-28T00:00:00+00:00",
    )

    assert first["status"] == "copied_verified"
    assert second["status"] == "duplicate"
    assert source.is_dir()
    assert Path(first["destination"]).name == source.name
    assert Path(first["destination"]).parent.name == first["source_digest"]["sha256"][:12]
    assert artifact_digest(Path(first["destination"])) == artifact_digest(source)
    assert len(list((catalog / "records").glob("*.json"))) == 1


def test_archive_rejects_source_outside_allowlist_and_corruption(tmp_path: Path) -> None:
    source = tmp_path / "outside.txt"
    source.write_text("evidence", encoding="utf-8")
    warm = tmp_path / "warm"
    warm.mkdir()
    with pytest.raises(ArtifactArchiveError, match="outside configured"):
        archive_copy(
            source,
            warm_root=warm,
            catalog_root=tmp_path / "catalog",
            domain="tennis",
            artifact_class="db-snapshot",
            allowed_roots=[tmp_path / "hot"],
        )

    hot = tmp_path / "hot"
    hot.mkdir()
    allowed = hot / "snapshot.db"
    allowed.write_bytes(b"sqlite")
    result = archive_copy(
        allowed,
        warm_root=warm,
        catalog_root=tmp_path / "catalog",
        domain="tennis",
        artifact_class="db-snapshot",
        allowed_roots=[hot],
    )
    Path(result["destination"]).write_bytes(b"corrupt")
    with pytest.raises(ArtifactArchiveError, match="conflict"):
        archive_copy(
            allowed,
            warm_root=warm,
            catalog_root=tmp_path / "catalog",
            domain="tennis",
            artifact_class="db-snapshot",
            allowed_roots=[hot],
        )


def test_restore_requires_new_destination_and_matches_manifest(tmp_path: Path) -> None:
    hot = tmp_path / "hot"
    hot.mkdir()
    source = hot / "snapshot.db"
    source.write_bytes(b"sqlite-data")
    warm = tmp_path / "warm"
    warm.mkdir()
    result = archive_copy(
        source,
        warm_root=warm,
        catalog_root=tmp_path / "catalog",
        domain="tennis",
        artifact_class="db-snapshot",
        allowed_roots=[hot],
    )
    manifest = Path(result["manifest"])
    restored = tmp_path / "restore" / "snapshot.db"

    verdict = restore_artifact(
        manifest, restored, restored_at="2026-08-27T01:00:00+00:00"
    )

    assert verdict["status"] == "pass"
    assert restored.read_bytes() == b"sqlite-data"
    assert json.loads(Path(verdict["event"]).read_text(encoding="utf-8"))[
        "artifact_id"
    ] == result["artifact_id"]
    with pytest.raises(ArtifactArchiveError, match="already exists"):
        restore_artifact(manifest, restored)
    assert json.loads(manifest.read_text(encoding="utf-8"))["source_removed"] is False


def test_restore_event_failure_removes_destination_for_safe_retry(
    tmp_path: Path, monkeypatch
) -> None:
    import shared_wong_choi.artifact_archive as module

    hot = tmp_path / "hot"
    hot.mkdir()
    source = hot / "snapshot.db"
    source.write_bytes(b"sqlite-data")
    warm = tmp_path / "warm"
    warm.mkdir()
    result = archive_copy(
        source,
        warm_root=warm,
        catalog_root=tmp_path / "catalog",
        domain="tennis",
        artifact_class="db-snapshot",
        allowed_roots=[hot],
    )
    manifest = Path(result["manifest"])
    restored = tmp_path / "restore" / "snapshot.db"

    def deny_event(_: Path, __: dict) -> None:
        raise PermissionError("catalog is read-only")

    monkeypatch.setattr(module, "_write_exclusive_json", deny_event)
    with pytest.raises(ArtifactArchiveError, match="restore transaction failed"):
        restore_artifact(manifest, restored)

    assert not restored.exists()
    assert source.read_bytes() == b"sqlite-data"


def test_unavailable_warm_root_blocks_without_mutating_source(
    tmp_path: Path, monkeypatch
) -> None:
    import shared_wong_choi.artifact_archive as module

    hot = tmp_path / "hot"
    hot.mkdir()
    source = hot / "snapshot.db"
    source.write_bytes(b"keep-me")

    # TMPDIR may itself live on a mounted external volume. A missing child
    # directory there is not an offline disk: archive_copy may create it.
    # Model the unavailable volume explicitly without touching host mounts.
    offline_volume = Path("/Volumes/WongChoi-Unmounted-Test-Volume")
    original_is_dir = module.Path.is_dir
    checked_mounts = []

    def is_dir(path: Path) -> bool:
        if path == offline_volume:
            checked_mounts.append(path)
            return False
        return original_is_dir(path)

    monkeypatch.setattr(module.Path, "is_dir", is_dir)

    with pytest.raises(ArtifactArchiveError, match="not mounted"):
        archive_copy(
            source,
            warm_root=offline_volume / "archive",
            catalog_root=tmp_path / "catalog",
            domain="tennis",
            artifact_class="db-snapshot",
            allowed_roots=[hot],
        )

    assert source.read_bytes() == b"keep-me"
    assert checked_mounts == [offline_volume]
    assert not (tmp_path / "catalog").exists()


def test_failed_copy_removes_partial_and_keeps_source(
    tmp_path: Path, monkeypatch
) -> None:
    import shared_wong_choi.artifact_archive as module

    hot = tmp_path / "hot"
    hot.mkdir()
    source = hot / "snapshot.db"
    source.write_bytes(b"keep-me")
    warm = tmp_path / "warm"
    warm.mkdir()

    def corrupt_copy(_: Path, target: Path) -> None:
        target.write_bytes(b"corrupt")

    monkeypatch.setattr(module, "_copy", corrupt_copy)
    with pytest.raises(ArtifactArchiveError, match="hash mismatch"):
        archive_copy(
            source,
            warm_root=warm,
            catalog_root=tmp_path / "catalog",
            domain="tennis",
            artifact_class="db-snapshot",
            allowed_roots=[hot],
        )

    assert source.read_bytes() == b"keep-me"
    assert not list(warm.rglob("*.partial-*"))
    assert not (tmp_path / "catalog").exists()


def test_cold_mirror_is_verified_idempotent_and_append_only(tmp_path: Path) -> None:
    hot = tmp_path / "hot"
    hot.mkdir()
    source = hot / "snapshot.db"
    source.write_bytes(b"sqlite-data")
    warm = tmp_path / "warm"
    warm.mkdir()
    result = archive_copy(
        source,
        warm_root=warm,
        catalog_root=tmp_path / "catalog",
        domain="tennis",
        artifact_class="db-snapshot",
        allowed_roots=[hot],
    )
    cold = tmp_path / "cold"
    cold.mkdir()

    first = mirror_artifact(
        Path(result["manifest"]),
        cold_root=cold,
        mirrored_at="2026-08-27T02:00:00+00:00",
    )
    second = mirror_artifact(
        Path(result["manifest"]),
        cold_root=cold,
        mirrored_at="2026-08-28T02:00:00+00:00",
    )

    assert first["status"] == "copied_verified"
    assert second["status"] == "duplicate"
    assert artifact_digest(Path(first["destination"])) == artifact_digest(source)
    assert source.exists()


def test_remote_mirror_proof_requires_exact_digest_and_canonical_url(tmp_path: Path) -> None:
    hot = tmp_path / "hot"
    hot.mkdir()
    source = hot / "snapshot.db"
    source.write_bytes(b"sqlite-data")
    warm = tmp_path / "warm"
    warm.mkdir()
    result = archive_copy(
        source,
        warm_root=warm,
        catalog_root=tmp_path / "catalog",
        domain="central",
        artifact_class="d1-ledger-backup",
        allowed_roots=[hot],
    )
    manifest = Path(result["manifest"])
    expected = result["destination_digest"]

    proof = record_remote_mirror_proof(
        manifest,
        provider="google_drive",
        remote_id="folder-123",
        remote_url="https://drive.google.com/drive/folders/folder-123",
        digest=expected,
        verification_method="full_download_content_digest",
        actor="codex:drive-connector",
        verified_at="2026-08-28T13:00:00+00:00",
    )
    duplicate = record_remote_mirror_proof(
        manifest,
        provider="google_drive",
        remote_id="folder-123",
        remote_url="https://drive.google.com/drive/folders/folder-123",
        digest=expected,
        verification_method="full_download_content_digest",
        actor="codex:drive-connector",
    )

    assert proof["status"] == "verified"
    assert duplicate["status"] == "duplicate"
    with pytest.raises(ArtifactArchiveError, match="does not match"):
        record_remote_mirror_proof(
            manifest,
            provider="google_drive",
            remote_id="folder-456",
            remote_url="https://drive.google.com/drive/folders/folder-456",
            digest={**expected, "bytes": expected["bytes"] + 1},
            verification_method="full_download_content_digest",
            actor="codex:drive-connector",
        )
    with pytest.raises(ArtifactArchiveError, match="canonical"):
        record_remote_mirror_proof(
            manifest,
            provider="google_drive",
            remote_id="folder-456",
            remote_url="https://example.test/signed?token=secret",
            digest=expected,
            verification_method="full_download_content_digest",
            actor="codex:drive-connector",
        )


def test_cold_volume_mount_gate_and_digest_failure(tmp_path, monkeypatch):
    import shared_wong_choi.artifact_archive as module

    source = tmp_path / "source"
    source.write_bytes(b"original")
    warm = tmp_path / "warm"
    warm.mkdir()
    record = archive_copy(source, warm_root=warm, catalog_root=tmp_path / "catalog",
                          domain="central", artifact_class="backup", allowed_roots=[tmp_path])
    target = Path("/Volumes/Fake-Artifact-Volume/mirror")
    monkeypatch.setattr(module.os.path, "ismount", lambda _: False)
    with pytest.raises(ArtifactArchiveError, match="not mounted"):
        mirror_artifact(Path(record["manifest"]), cold_root=target)
    assert not (tmp_path / "catalog" / "events").exists()

    cold = tmp_path / "cold"
    cold.mkdir()
    monkeypatch.setattr(module, "_copy", lambda _, dest: dest.write_bytes(b"bad"))
    with pytest.raises(ArtifactArchiveError, match="hash mismatch"):
        mirror_artifact(Path(record["manifest"]), cold_root=cold)
    assert not (tmp_path / "catalog" / "events").exists()
    assert source.read_bytes() == b"original"


def test_mounted_volume_allows_new_mirror_directory(tmp_path, monkeypatch):
    import shared_wong_choi.artifact_archive as module

    source = tmp_path / "source"
    source.write_bytes(b"data")
    warm = tmp_path / "warm"
    warm.mkdir()
    record = archive_copy(source, warm_root=warm, catalog_root=tmp_path / "catalog",
                          domain="central", artifact_class="backup", allowed_roots=[tmp_path])
    # Exercise the /Volumes branch without creating anything on the real volume.
    original_resolve = module.Path.resolve
    fake = Path('/Volumes/Fake-Artifact-Volume/mirror')
    monkeypatch.setattr(module.os.path, 'ismount', lambda path: True)
    monkeypatch.setattr(module.Path, 'resolve', lambda path, *a, **k: tmp_path / 'mirror'
                        if path == fake else original_resolve(path, *a, **k))
    monkeypatch.setattr(module, '_is_relative_to', lambda path, root: True)
    result = mirror_artifact(Path(record['manifest']), cold_root=fake)
    assert result['status'] == 'copied_verified'
    assert artifact_digest(Path(result['destination'])) == record['destination_digest']


def test_cold_mirror_rejects_warm_root_as_destination(tmp_path: Path) -> None:
    hot = tmp_path / "hot"
    hot.mkdir()
    source = hot / "snapshot.db"
    source.write_bytes(b"sqlite-data")
    warm = tmp_path / "warm"
    warm.mkdir()
    result = archive_copy(
        source,
        warm_root=warm,
        catalog_root=tmp_path / "catalog",
        domain="tennis",
        artifact_class="db-snapshot",
        allowed_roots=[hot],
    )
    import pytest

    with pytest.raises(ArtifactArchiveError):
        mirror_artifact(Path(result["manifest"]), cold_root=warm)
    assert not (tmp_path / "catalog" / "events").exists() or not list((tmp_path / "catalog" / "events").glob("*.json"))
