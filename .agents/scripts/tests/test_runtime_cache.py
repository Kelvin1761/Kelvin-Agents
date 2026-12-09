"""驗證 HKJC 檔位統計同共用 runtime cache 路徑：寫入資料根、唔改 repo 檔、讀取先 cache 後 repo seed。"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from unittest import mock

import pytest

REPO = Path(__file__).resolve().parents[3]
SCRIPTS_DIR = Path(__file__).resolve().parents[1]
HKJC_WONG_CHOI_SCRIPTS = (
    REPO / ".agents" / "skills" / "hkjc_racing" / "hkjc_wong_choi" / "scripts"
)
for _path in (REPO, SCRIPTS_DIR, HKJC_WONG_CHOI_SCRIPTS):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

import create_hkjc_logic_skeleton as skeleton  # noqa: E402
import inject_hkjc_fact_anchors as inject_facts  # noqa: E402
import run_prerace_pipeline  # noqa: E402
import scrape_draw_stats  # noqa: E402
import wongchoi_paths  # noqa: E402


SAMPLE_DRAW_HTML = """
<html><body>
<p>10/12/2026 跑馬地</p>
<table>
  <tr><td colspan="10">第 1 場 1200米 草地 "A" 賽道</td></tr>
  <tr><th>檔位</th><th>出賽次數</th><th>冠</th><th>亞</th><th>季</th><th>殿</th><th>勝出率%</th><th>入Q率%</th><th>上名率%</th><th>前4名率%</th></tr>
  <tr><td>1</td><td>20</td><td>4</td><td>3</td><td>2</td><td>1</td><td>20.0</td><td>35.0</td><td>45.0</td><td>50.0</td></tr>
</table>
</body></html>
"""


@pytest.fixture
def tmp_data_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """強制改用 tmp 資料根，確保測試永遠唔會掂真 ~/WongChoiData。"""
    monkeypatch.delenv("WONGCHOI_CONTROL_STATE_ROOT", raising=False)
    data_root = tmp_path / "data_root"
    monkeypatch.setenv("WONGCHOI_DATA_ROOT", str(data_root))
    return data_root


def test_runtime_cache_path_uses_tmp_data_root_and_control_override(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("WONGCHOI_CONTROL_STATE_ROOT", raising=False)
    data_root = tmp_path / "data_root"
    monkeypatch.setenv("WONGCHOI_DATA_ROOT", str(data_root))

    draw_cache = wongchoi_paths.hkjc_draw_stats_cache_path()
    assert draw_cache == data_root / "WongChoiControl" / "runtime_cache" / "hkjc_draw_stats.json"
    assert wongchoi_paths.PROJECT_ROOT not in draw_cache.parents

    ctrl_root = tmp_path / "custom_control"
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(ctrl_root))
    assert (
        wongchoi_paths.hkjc_draw_stats_cache_path()
        == ctrl_root / "runtime_cache" / "hkjc_draw_stats.json"
    )


def test_atomic_write_text_uses_replace_and_leaves_no_temp_files(tmp_path: Path) -> None:
    target = tmp_path / "nested" / "cache.json"
    with mock.patch("wongchoi_paths.os.replace", wraps=os.replace) as replace_spy:
        wongchoi_paths.atomic_write_text(target, '{"v": 1}')
        wongchoi_paths.atomic_write_text(target, '{"v": 2}')

    assert replace_spy.call_count == 2
    assert target.read_text(encoding="utf-8") == '{"v": 2}'
    assert list(target.parent.iterdir()) == [target]


def test_prerace_falls_back_when_cache_root_cannot_be_resolved(monkeypatch, capsys):
    def unavailable(*args, **kwargs):
        raise RuntimeError("data root unavailable")

    monkeypatch.setattr(run_prerace_pipeline, "hkjc_draw_stats_read_path", unavailable)
    monkeypatch.setattr(skeleton, "hkjc_draw_stats_cache_path", unavailable)
    skeleton.set_meeting_draw_stats_path(None)
    assert run_prerace_pipeline._default_draw_stats_read_path() == wongchoi_paths.HKJC_DRAW_STATS_SEED
    assert skeleton._load_draw_stats_json() == json.loads(
        wongchoi_paths.HKJC_DRAW_STATS_SEED.read_text(encoding="utf-8")
    )
    assert "⚠️" in capsys.readouterr().out


def test_prerace_warns_and_uses_seed_when_data_root_missing(tmp_data_root, capsys):
    assert run_prerace_pipeline._default_draw_stats_read_path() == wongchoi_paths.HKJC_DRAW_STATS_SEED
    assert "⚠️" in capsys.readouterr().out


def test_scrape_draw_stats_writes_runtime_cache_without_touching_repo_seed(
    tmp_data_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = wongchoi_paths.HKJC_DRAW_STATS_SEED
    original_seed_bytes = seed.read_bytes()

    monkeypatch.setattr(scrape_draw_stats, "fetch_html", lambda: SAMPLE_DRAW_HTML)
    monkeypatch.setattr(sys, "argv", ["scrape_draw_stats.py"])

    with mock.patch("wongchoi_paths.os.replace", wraps=os.replace) as replace_spy:
        rc = scrape_draw_stats.main()

    assert rc == 0
    assert replace_spy.called
    cache_file = tmp_data_root / "WongChoiControl" / "runtime_cache" / "hkjc_draw_stats.json"
    assert cache_file.is_file()
    payload = json.loads(cache_file.read_text(encoding="utf-8"))
    assert payload["meta"]["meeting"] == "跑馬地 10/12/2026"
    assert len(payload["races"]) == 1
    assert list(cache_file.parent.iterdir()) == [cache_file]
    assert seed.read_bytes() == original_seed_bytes


def test_hkjc_readers_fallback_to_repo_seed_and_prefer_runtime_cache(
    tmp_data_root: Path,
) -> None:
    seed = wongchoi_paths.HKJC_DRAW_STATS_SEED
    seed_data = json.loads(seed.read_text(encoding="utf-8"))
    cache_file = wongchoi_paths.hkjc_draw_stats_cache_path()
    assert not cache_file.exists()

    inject_facts.set_draw_stats_path(None)
    skeleton.set_meeting_draw_stats_path(None)
    try:
        # cache 冇時讀 repo seed
        assert wongchoi_paths.hkjc_draw_stats_read_path() == seed
        assert run_prerace_pipeline._default_draw_stats_read_path() == seed
        assert inject_facts.load_draw_stats()["meta"] == seed_data["meta"]
        assert skeleton._load_draw_stats_json()["meta"] == seed_data["meta"]

        # cache 有時讀 cache
        cached_payload = {
            "meta": {
                "meeting": "跑馬地 10/12/2026",
                "scraped_at": "2026-12-10 09:00:00",
            },
            "races": [
                {
                    "race": 1,
                    "distance": 1200,
                    "surface": "草地",
                    "course": "A",
                    "draws": [],
                }
            ],
        }
        scrape_draw_stats.write_draw_stats(cache_file, cached_payload)
        inject_facts.set_draw_stats_path(None)

        assert wongchoi_paths.hkjc_draw_stats_read_path() == cache_file
        assert run_prerace_pipeline._default_draw_stats_read_path() == cache_file
        assert inject_facts.load_draw_stats()["meta"]["meeting"] == "跑馬地 10/12/2026"
        assert skeleton._load_draw_stats_json()["meta"]["meeting"] == "跑馬地 10/12/2026"

        meeting_dir = tmp_data_root / "2026-12-10_HappyValley"
        meeting_dir.mkdir(parents=True, exist_ok=True)
        freshness = run_prerace_pipeline.check_draw_stats_freshness(meeting_dir)
        assert freshness["status"] == "FRESH"
        assert freshness["meeting"] == "跑馬地 10/12/2026"

        # cache 損毀時退返 repo seed
        cache_file.write_text("{not valid json", encoding="utf-8")
        inject_facts.set_draw_stats_path(None)
        assert inject_facts.load_draw_stats()["meta"] == seed_data["meta"]
        assert skeleton._load_draw_stats_json()["meta"] == seed_data["meta"]
    finally:
        inject_facts.set_draw_stats_path(None)
        skeleton.set_meeting_draw_stats_path(None)
