"""Strictly observational HKJC replay. No real race, network, or worker."""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import hkjc_frozen_enrichment as frozen  # noqa: E402


def inputs(tmp_path):
    path = tmp_path / "2026-11-12_ShaTin" / "Race 2 賽績.md"
    path.parent.mkdir()
    path.write_text("runner list", encoding="utf-8")
    args = path, "2026-11-12", 2, [{"num": 1, "name": "甲"}, {"num": 5, "name": "乙"}], {
        1: "HK_2020_A000", 5: "HK_2020_A099"}, True
    profiles = {1: {"horse_id": "HK_2020_A000", "name": "甲",
                    "entries": [{"race_date_full": "2026/11/05"}]}}
    lines = {1: {"rating": "中組", "stats": "0/1", "as_of_date": args[1],
                 "table_lines": ["已核實"], "queries": [{"race_dt": datetime(2026, 11, 5)}]}}
    return args, profiles, lines


def filtered(profile, day):
    return dict(profile, entries=[r for r in profile["entries"] if r["race_date_full"].replace("/", "-") < day])


def test_sparse_field_replays_twice_without_mutating_original(tmp_path):
    args, profiles, lines = inputs(tmp_path)
    frozen.capture(tmp_path, args, profiles, lines)
    with pytest.raises(ValueError):
        frozen.replay(tmp_path, args, filtered)
    (tmp_path / ".complete").touch()
    for _ in range(2):
        p, f = frozen.replay(tmp_path, args, filtered)
        assert p == profiles and f[1]["table_lines"] == lines[1]["table_lines"]
        assert 5 not in p and "queries" not in f[1] and "queries" in lines[1]
        p[1]["name"] = "另一匹"
    frozen.capture(tmp_path, args, profiles, lines)  # idempotent retry
    with pytest.raises(ValueError, match="conflicting"):
        frozen.capture(tmp_path, args, {}, {})
    with pytest.raises(ValueError):
        frozen.replay(tmp_path, args, filtered)
    assert not list(tmp_path.glob(".enrichment-*"))


@pytest.mark.parametrize("key", [
    "substitute", "guide", "wrong_id", "wrong_day", "field", "wrong_line_day",
    "future", "stale", "digest", "symlink", "manifest", "mode",
])
def test_changed_evidence_rejected(tmp_path, key):
    args, profiles, lines = inputs(tmp_path)
    if key == "wrong_id":
        profiles[1]["horse_id"] = "HK_2020_A001"
    if key == "wrong_line_day":
        lines[1]["as_of_date"] = "2026-11-13"
    if key == "field":
        profiles[9] = profiles[1]
    if key == "future":
        profiles[1]["entries"][0]["race_date_full"] = "2026/11/12"
    frozen.capture(tmp_path, args, profiles, lines)
    (tmp_path / ".complete").touch()
    path = tmp_path / "enrichment-2.json"
    if key == "substitute":
        args[3][1]["name"] = "丙"
    if key == "guide":
        args[0].write_text("changed")
    if key == "wrong_day":
        args = args[:1] + ("2026-11-13",) + args[2:]
    if key == "mode":
        args = args[:-1] + (False,)
    if key == "stale":
        args = args[:2] + (3,) + args[3:]
    if key == "digest":
        data = json.loads(path.read_bytes())
        data["payload"]["profiles"]["1"]["entries"] = []
        path.write_text(json.dumps(data))
    if key == "symlink":
        tmp = tmp_path / "other"
        path.rename(tmp)
        path.symlink_to(tmp)
    if key == "manifest":
        path.write_text("{")
    with pytest.raises(ValueError):
        frozen.replay(tmp_path, args, filtered)


def test_empty_data_is_an_explicit_gap_not_permission_to_refetch(tmp_path):
    args, _, _ = inputs(tmp_path)
    (tmp_path / ".complete").touch()
    frozen.capture(tmp_path, args, {}, {})
    assert frozen.replay(tmp_path, args, filtered) == ({}, {})


def test_concurrent_duplicate_and_conflicting_captures(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    args, profiles, lines = inputs(tmp_path)
    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(lambda _: frozen.capture(tmp_path, args, profiles, lines), range(12)))
    (tmp_path / '.complete').touch()
    assert frozen.replay(tmp_path, args, filtered)[0] == profiles
    def different(i):
        try:
            frozen.capture(tmp_path, args, profiles if i % 2 else {}, lines if i % 2 else {})
        except ValueError:
            return False
        return True
    with ThreadPoolExecutor(max_workers=6) as pool:
        assert not all(pool.map(different, range(12)))
    with pytest.raises(ValueError):
        frozen.replay(tmp_path, args, filtered)


def test_injector_capture_then_shadow_reuses_exact_inputs(tmp_path, monkeypatch):
    import copy
    import inject_hkjc_fact_anchors as injector
    args, profiles, _ = inputs(tmp_path)
    stats = tmp_path / 'stats'
    stats.mkdir()
    horse_data = [{'num': 1, 'name': '甲', 'races': []}, {'num': 5, 'name': '乙', 'races': []}]
    monkeypatch.setattr(injector, 'parse_hkjc_formguide', lambda *a, **kw: {'horses': copy.deepcopy(horse_data)})
    monkeypatch.setattr(injector, 'profile_ids_by_number', lambda *a: {1: 'HK_2020_A000'})
    monkeypatch.setattr(injector, 'record_overseas_source', lambda *a, **kw: None)
    monkeypatch.setattr(injector, 'set_expected_draw_meeting', lambda *a: None)
    monkeypatch.setattr(injector, 'get_standard_time', lambda *a: None)
    monkeypatch.setattr(injector, 'get_draw_summary_block', lambda *a, **kw: '')
    monkeypatch.setattr(injector, 'load_draw_stats', lambda: {})
    monkeypatch.setattr(injector, 'mark_unverified_reconciled_runners', lambda *a: [])
    monkeypatch.setattr(injector, 'filter_profile_as_of', lambda profile, day: profile)
    monkeypatch.setattr(injector, 'profile_entries_as_races', lambda entries: entries)
    monkeypatch.setattr(injector, 'generate_horse_block', lambda horse, *a, **kw: str(horse))
    monkeypatch.setattr(injector, 'HAS_SCRAPER', True)
    monkeypatch.setattr(injector, 'cached_horse_profile', lambda _: profiles[1])
    first = tmp_path / 'first.md'
    shadow = tmp_path / 'shadow.md'
    monkeypatch.setenv('WC_HKJC_FREEZE_STATS_TO', str(stats))
    monkeypatch.setattr(sys, 'argv', ['inject', str(args[0]), '--race-num', '2', '--no-form-lines', '--output', str(first)])
    injector.main()
    (stats / '.complete').touch()
    monkeypatch.setenv('WC_HKJC_SHADOW', '1')
    monkeypatch.setenv('WC_HKJC_STATS_ROOT', str(stats))
    monkeypatch.setattr(injector, 'cached_horse_profile', lambda _: pytest.fail('shadow read cache'))
    monkeypatch.setattr(injector, 'scrape_horse_profile', lambda _: pytest.fail('shadow fetched profile'))
    monkeypatch.setattr(sys, 'argv', ['inject', str(args[0]), '--race-num', '2', '--no-form-lines', '--output', str(shadow)])
    injector.main()
    assert first.read_bytes() == shadow.read_bytes()


def test_oversized_retry_marks_conflict_without_overwriting_original(tmp_path, monkeypatch):
    args, profiles, lines = inputs(tmp_path)
    frozen.capture(tmp_path, args, profiles, lines)
    (tmp_path / '.complete').touch()
    original = (tmp_path / 'enrichment-2.json').read_bytes()
    assert frozen.replay(tmp_path, args, filtered)[0] == profiles
    monkeypatch.setattr(frozen, '_MAX_BYTES', len(original) + 100)
    oversized = {1: {**profiles[1], 'extra': 'x' * (len(original) + 100)}}
    with pytest.raises(ValueError, match='frozen input too large'):
        frozen.capture(tmp_path, args, oversized, lines)
    assert (tmp_path / 'enrichment-2.json').read_bytes() == original
    assert (tmp_path / 'enrichment-2.conflict').is_file()
    with pytest.raises(ValueError, match='missing or invalid'):
        frozen.replay(tmp_path, args, filtered)
    with pytest.raises(ValueError, match='conflicting'):
        frozen.capture(tmp_path, args, profiles, lines)


def test_oversized_first_capture_cannot_be_followed_by_replayable_retry(tmp_path, monkeypatch):
    args, profiles, lines = inputs(tmp_path)
    monkeypatch.setattr(frozen, '_MAX_BYTES', 512)
    oversized = {1: {**profiles[1], 'extra': 'x' * 2048}}
    with pytest.raises(ValueError, match='too large'):
        frozen.capture(tmp_path, args, oversized, lines)
    assert (tmp_path / 'enrichment-2.conflict').is_file()
    assert not (tmp_path / 'enrichment-2.json').exists()
    with pytest.raises(ValueError, match='conflicting'):
        frozen.capture(tmp_path, args, {}, {})
