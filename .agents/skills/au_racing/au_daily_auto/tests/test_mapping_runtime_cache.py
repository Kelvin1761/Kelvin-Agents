"""驗證 AU Sportsbet 場次對應表寫去資料根 runtime cache、唔改 repo 檔，讀取先 cache 後 repo seed。"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from unittest import mock

import pytest

AU_DAILY_DIR = Path(__file__).resolve().parents[1]
AU_SKILL_DIR = AU_DAILY_DIR.parent
AU_WONG_CHOI_SCRIPTS = AU_SKILL_DIR / "au_wong_choi" / "scripts"
REPO = AU_SKILL_DIR.parents[2]
for _path in (REPO, AU_SKILL_DIR, AU_DAILY_DIR, AU_WONG_CHOI_SCRIPTS):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

import au_daily_schedule as S  # noqa: E402
import au_orchestrator as O  # noqa: E402
import sb_backfill_archive as B  # noqa: E402
import sb_http_fetch as H  # noqa: E402
import wongchoi_paths  # noqa: E402


@pytest.fixture
def tmp_data_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """強制改用 tmp 資料根，確保測試永遠唔會掂真 ~/WongChoiData。"""
    monkeypatch.delenv("WONGCHOI_CONTROL_STATE_ROOT", raising=False)
    data_root = tmp_path / "data_root"
    monkeypatch.setenv("WONGCHOI_DATA_ROOT", str(data_root))
    return data_root


def _pick_unique_seed_entry(seed_data: dict) -> tuple[str, dict]:
    """由 repo seed 揀一個 meetingId 唯一且有場次嘅條目做後備讀取測試。"""
    counts: dict[str, int] = {}
    for meta in seed_data.values():
        mid = str(meta.get("meetingId") or "")
        if mid:
            counts[mid] = counts.get(mid, 0) + 1
    for key, meta in seed_data.items():
        mid = str(meta.get("meetingId") or "")
        if mid and counts.get(mid) == 1 and meta.get("date") and meta.get("races"):
            return key, meta
    raise AssertionError("repo seed has no unique Sportsbet meeting entry")


def test_save_mapping_writes_runtime_cache_atomically_without_touching_repo_seed(
    tmp_data_root: Path,
) -> None:
    seed = wongchoi_paths.SB_ARCHIVE_MEETING_IDS_SEED
    original_seed_bytes = seed.read_bytes()
    payload = {
        "2026-12-09 Randwick Race 1-2": {
            "date": "2026-12-09",
            "slug": "randwick",
            "meetingId": "999001",
            "races": ["888001", "888002"],
        }
    }

    with mock.patch("wongchoi_paths.os.replace", wraps=os.replace) as replace_spy:
        S.save_mapping(payload)

    assert replace_spy.called
    cache_file = (
        tmp_data_root / "WongChoiControl" / "runtime_cache" / "sb_archive_meeting_ids.json"
    )
    assert cache_file.is_file()
    raw = cache_file.read_text(encoding="utf-8")
    assert "\n" not in raw
    assert json.loads(raw) == {**json.loads(original_seed_bytes), **payload}
    assert list(cache_file.parent.iterdir()) == [cache_file]
    assert seed.read_bytes() == original_seed_bytes


def test_au_readers_fallback_to_repo_seed_when_cache_missing(
    tmp_data_root: Path,
) -> None:
    seed = wongchoi_paths.SB_ARCHIVE_MEETING_IDS_SEED
    seed_data = json.loads(seed.read_text(encoding="utf-8"))
    seed_key, seed_meta = _pick_unique_seed_entry(seed_data)
    cache_file = wongchoi_paths.sb_archive_meeting_ids_cache_path()
    assert not cache_file.exists()

    assert S.mapping_read_path() == seed
    assert S.load_mapping() == seed_data
    assert B.default_meeting_ids_path() == seed
    assert B.load_meeting_ids() == seed_data

    fetcher = H.HttpFetcher(delay=0, session=object())
    assert fetcher.mapping_path == seed
    assert fetcher._candidate_days(str(seed_meta["meetingId"])) == [seed_meta["date"]]

    url = f"https://www.sportsbetform.com.au/{seed_meta['meetingId']}/{seed_meta['races'][0]}/"
    resolved_key, _resolved_meta = O._sportsbet_meeting_spec(url)
    assert resolved_key == seed_key


def test_au_readers_prefer_runtime_cache_when_present(
    tmp_data_root: Path,
) -> None:
    seed = wongchoi_paths.SB_ARCHIVE_MEETING_IDS_SEED
    cache_file = wongchoi_paths.sb_archive_meeting_ids_cache_path()

    # 模擬同一個 run 入面，HttpFetcher 先建立、之後先寫入新場次去 runtime cache
    fetcher = H.HttpFetcher(delay=0, session=object())
    assert fetcher.mapping_path == seed

    cached = {
        "2026-12-09 Randwick Race 1-2": {
            "date": "2026-12-09",
            "slug": "randwick",
            "meetingId": "999777",
            "races": ["777001", "777002"],
        }
    }
    S.save_mapping(cached)
    cached = {**json.loads(seed.read_text(encoding="utf-8")), **cached}

    assert cache_file.is_file()
    assert S.mapping_read_path() == cache_file
    assert S.load_mapping() == cached
    assert B.default_meeting_ids_path() == cache_file
    assert B.load_meeting_ids() == cached
    assert fetcher.mapping_path == cache_file
    assert fetcher._candidate_days("999777") == ["2026-12-09"]

    resolved_key, _resolved_meta = O._sportsbet_meeting_spec(
        "https://www.sportsbetform.com.au/999777/777001/"
    )
    assert resolved_key == "2026-12-09 Randwick Race 1-2"


def test_ensure_mapping_seeds_from_repo_and_writes_only_runtime_cache(
    tmp_data_root: Path,
) -> None:
    seed = wongchoi_paths.SB_ARCHIVE_MEETING_IDS_SEED
    original_seed_bytes = seed.read_bytes()
    seed_data = json.loads(original_seed_bytes.decode("utf-8"))

    runlog = mock.MagicMock()
    new_key = "2026-12-09 Randwick Race 1-2"
    S.ensure_mapping(runlog, new_key, "2026-12-09", "randwick", "999888", ["888001", "888002"])

    assert seed.read_bytes() == original_seed_bytes
    loaded = S.load_mapping()
    assert new_key in loaded
    assert len(loaded) == len(seed_data) + (0 if new_key in seed_data else 1)
    assert loaded[new_key]["meetingId"] == "999888"


def test_explicit_mapping_path_overrides_runtime_cache(
    tmp_data_root: Path, tmp_path: Path
) -> None:
    S.save_mapping(
        {
            "2026-12-09 Randwick Race 1-1": {
                "date": "2026-12-09",
                "slug": "randwick",
                "meetingId": "999111",
                "races": ["111001"],
            }
        }
    )
    custom = {
        "2026-12-11 Custom Race 1-1": {
            "date": "2026-12-11",
            "slug": "custom",
            "meetingId": "555001",
            "races": ["555101"],
        }
    }
    custom_path = tmp_path / "custom_mapping.json"
    custom_path.write_text(json.dumps(custom), encoding="utf-8")

    assert B.load_meeting_ids(custom_path) == custom
    fetcher = H.HttpFetcher(delay=0, session=object(), mapping_path=custom_path)
    assert fetcher._candidate_days("555001") == ["2026-12-11"]
    resolved_key, _ = O._sportsbet_meeting_spec(
        "https://www.sportsbetform.com.au/555001/555101/",
        mapping_path=custom_path,
    )
    assert resolved_key == "2026-12-11 Custom Race 1-1"


def test_run_au_daily_schedule_only_merges_mapping_when_repo_file_is_dirty() -> None:
    runner = (AU_DAILY_DIR / "run_au_daily_schedule.sh").read_text(encoding="utf-8")
    assert 'git diff --quiet -- "$MAPPING"' in runner


def test_incomplete_cache_is_repaired_and_passed_to_results_ingest(tmp_data_root, capsys):
    seed = wongchoi_paths.SB_ARCHIVE_MEETING_IDS_SEED
    seed_data = json.loads(seed.read_text(encoding="utf-8"))
    cache = wongchoi_paths.sb_archive_meeting_ids_cache_path()
    cache.parent.mkdir(parents=True)
    extra = {"new": {"date": "2026-12-09", "slug": "test", "meetingId": "9", "races": ["1"]}}
    cache.write_text(json.dumps(extra), encoding="utf-8")
    with mock.patch.object(S, "WORK_DIR", tmp_data_root / "work"), mock.patch.object(S, "run_cmd", return_value=(1, "failed")) as cmd:
        S.step_ingest_results(mock.MagicMock(), from_date="2026-01-01")
    args = cmd.call_args_list[0].args[0]
    passed = Path(args[args.index("--mapping") + 1])
    assert json.loads(passed.read_text()) == {**seed_data, **extra}
    assert "⚠️" in capsys.readouterr().out


def test_corrupt_cache_is_never_passed_to_results_ingest(tmp_data_root, capsys):
    seed = wongchoi_paths.SB_ARCHIVE_MEETING_IDS_SEED
    cache = wongchoi_paths.sb_archive_meeting_ids_cache_path()
    cache.parent.mkdir(parents=True)
    cache.write_text("{broken", encoding="utf-8")
    with mock.patch.object(S, "WORK_DIR", tmp_data_root / "work"), mock.patch.object(S, "run_cmd", return_value=(1, "failed")) as cmd:
        S.step_ingest_results(mock.MagicMock(), from_date="2026-01-01")
    args = cmd.call_args_list[0].args[0]
    passed = Path(args[args.index("--mapping") + 1])
    assert json.loads(passed.read_text()) == json.loads(seed.read_text())
    assert "⚠️" in capsys.readouterr().out


def test_legacy_migration_preserves_seed_legacy_and_cache(tmp_data_root, tmp_path):
    import subprocess

    seed = wongchoi_paths.SB_ARCHIVE_MEETING_IDS_SEED
    seed_data = json.loads(seed.read_text(encoding="utf-8"))
    legacy = tmp_path / "legacy.json"
    extra = {"legacy": {"date": "2026-12-09", "slug": "test", "meetingId": "9", "races": ["1"]}}
    legacy.write_text(json.dumps({**seed_data, **extra}))
    cache_extra = {"cached": {"date": "2026-12-10", "slug": "test", "meetingId": "10", "races": ["2"]}}
    cache = wongchoi_paths.sb_archive_meeting_ids_cache_path()
    cache.parent.mkdir(parents=True)
    cache.write_text(json.dumps({**seed_data, **cache_extra}))
    before = legacy.read_bytes()
    subprocess.run([sys.executable, str(AU_DAILY_DIR / "merge_mapping.py"), "--migrate", str(seed), str(legacy)], check=True)
    assert json.loads(cache.read_text()) == {**seed_data, **extra, **cache_extra}
    assert legacy.read_bytes() == before


def test_mapping_cache_read_error_never_overwrites(tmp_data_root, monkeypatch, capsys):
    cache = wongchoi_paths.sb_archive_meeting_ids_cache_path()
    cache.parent.mkdir(parents=True)
    original = b'{"extra": "keep"}'
    cache.write_bytes(original)
    read = Path.read_text
    def failing_read(path, *args, **kwargs):
        if path == cache:
            raise OSError('temporary read error')
        return read(path, *args, **kwargs)
    monkeypatch.setattr(Path, 'read_text', failing_read)
    assert wongchoi_paths.sb_archive_meeting_ids_read_path() == wongchoi_paths.SB_ARCHIVE_MEETING_IDS_SEED
    assert cache.read_bytes() == original
    assert '⚠️' in capsys.readouterr().out
