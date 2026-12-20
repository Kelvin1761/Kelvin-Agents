"""Concurrent, partial and stale profile cache regression checks."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
import json
import sys
import time

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import hkjc_enrichment_cache as store  # noqa: E402
import scrape_hkjc_horse_profile as profiles  # noqa: E402


@pytest.fixture
def cache(tmp_path, monkeypatch):
    path = tmp_path / "profile_cache.json"
    monkeypatch.setattr(profiles, "PROFILE_CACHE_FILE", str(path))
    monkeypatch.setattr(profiles, "_profile_cache", {})
    monkeypatch.delenv("WC_HKJC_SHADOW", raising=False)
    return path


def entry(key, offset=-30):
    return {"_ts": time.time() + offset, "data": {
        "horse_id": key, "name": "甲", "full_record": True, "entries": [], "error": None,
    }}


def test_independent_writers_merge_and_late_old_fetch_cannot_replace_newer(cache):
    # All writers start with the very same empty in-memory image.
    with ThreadPoolExecutor(max_workers=3) as workers:
        list(workers.map(lambda key: profiles._save_profile_cache(key, entry(key)), map(str, range(12))))
    saved = json.loads(cache.read_text())
    assert set(saved) == {str(i) for i in range(12)}
    profiles._save_profile_cache("5", entry("5", -3600))
    assert json.loads(cache.read_text()) == saved
    profiles._save_profile_cache("5", entry("5", -2))
    assert json.loads(cache.read_text())["5"]["_ts"] > saved["5"]["_ts"]


def test_failing_replace_keeps_complete_previous_file(cache, monkeypatch, capsys):
    cache.write_text(json.dumps({"a": entry("a")}))
    original = cache.read_bytes()
    def no_replace(*args):
        raise OSError("disk error")
    monkeypatch.setattr(profiles.os, "replace", no_replace)
    profiles._save_profile_cache("b", entry("b"))
    assert "OSError" in capsys.readouterr().err
    assert cache.read_bytes() == original
    assert set(cache.parent.iterdir()) == {cache, cache.with_suffix(".lock")}


@pytest.mark.parametrize("bad", [None, [], "bad", {"_ts": []}, {"data": []}, entry("X", -172801),
                                 entry("X", 3600), entry("Y")])
def test_missing_corrupt_future_expired_or_wrong_identity_invalidates_hit(cache, bad):
    profiles._profile_cache["X"] = bad
    assert profiles.cached_horse_profile("X") is None


@pytest.mark.parametrize("field,value", [("name", " "), ("error", "HTTP 500"),
                                         ("entries", [None]), ("full_record", False)])
def test_unusable_result_cannot_poison_disk_or_memory(cache, field, value):
    item = entry("A")
    item["data"][field] = value
    profiles._profile_cache["A"] = item
    assert profiles.cached_horse_profile("A") is None
    profiles._save_profile_cache("A", item)
    assert not cache.exists()


@pytest.mark.parametrize("corrupt", ["[", "null", "[]", "123"])
def test_old_cache_recovers_once_then_avoids_http(cache, monkeypatch, corrupt):
    cache.write_text(corrupt)
    assert profiles._load_profile_cache() == {}
    calls = []
    def get(url, **kwargs):
        calls.append(url)
        return SimpleNamespace(status_code=200, text="<title>甲 - 馬匹資料</title>")
    monkeypatch.setattr(profiles.requests, "get", get)
    assert profiles.scrape_horse_profile("X")["name"] == "甲"
    assert profiles.cached_horse_profile("X") is profiles.scrape_horse_profile("X")
    profiles._profile_cache = profiles._load_profile_cache()
    assert profiles.scrape_horse_profile("X")["name"] == "甲"
    assert len(calls) == 1 and "Option=1" in calls[0]


def test_transient_read_failure_does_not_overwrite_other_workers(cache, monkeypatch):
    cache.write_text(json.dumps({"a": entry("a")}))
    original = cache.read_bytes()
    def fail(_path, *, merging):
        assert merging
        raise OSError("temporary device failure")
    monkeypatch.setattr(store, "read_records", fail)
    profiles._save_profile_cache("b", entry("b"))
    assert cache.read_bytes() == original


def test_real_http_stays_throttled_only_cached_opponents_skip_wait(cache, monkeypatch):
    import hkjc_profile_scraper as form
    entries = [{"date": f"0{i}/01/23", "placing": 2,
                "race_link": f"/x?RaceDate=2023/01/0{i}&Racecourse=ST&RaceNo=1"} for i in (1, 2)]
    results = [{"placing": 1, "horse_name": "甲", "horse_id": "X"}]
    expected = {form._result_key(r["race_link"]): results for r in entries}
    delays = []
    monkeypatch.setattr(form.time, "sleep", delays.append)
    monkeypatch.setattr(form.requests, "get", lambda *a, **kw: pytest.fail("unexpected HTTP"))
    monkeypatch.setattr(form, "_result_cache", expected)
    profiles._profile_cache["X"] = entry("X")
    warm = form.compute_form_lines(entries)
    assert not delays
    monkeypatch.setattr(form, "_result_cache", {})
    monkeypatch.setattr(form, "scrape_race_result", lambda _: results)
    monkeypatch.setattr(form, "scrape_horse_profile", lambda _: entry("X")["data"])
    profiles._profile_cache.clear()
    assert form.compute_form_lines(entries) == warm
    assert delays == [0.5] * 3


def test_results_from_two_workers_survive_and_absolute_url_reuses_cache(tmp_path, cache, monkeypatch):
    import hkjc_profile_scraper as form
    path = tmp_path / "result_cache.json"
    monkeypatch.setattr(form, "RESULT_CACHE_FILE", str(path))
    cells = ["1", "5", '<a href="?horseid=HK_2020_A000">甲</a>'] + ["-"] * 7
    html = "<table class='table_bd'><tr></tr><tr>" + "".join(f"<td>{x}</td>" for x in cells) + "</tr></table>"
    calls = []
    def get(url, **kw):
        calls.append(url)
        return SimpleNamespace(status_code=200, text=html)
    monkeypatch.setattr(form.requests, "get", get)
    for key in ("/a", "/b"):
        monkeypatch.setattr(form, "_result_cache", {})
        assert form.scrape_race_result(key)[0]["horse_name"] == "甲"
    monkeypatch.setattr(form, "_result_cache", store.read_records(path))
    assert len(form._result_cache) == 2
    assert form.scrape_race_result(form._result_key("/a"))[0]["placing"] == 1
    assert len(calls) == 2


def test_shadow_does_not_read_or_write_live_cache(cache, monkeypatch):
    cache.write_text('{"live": 1}')
    monkeypatch.setenv("WC_HKJC_SHADOW", "1")
    assert store.read_records(cache) == {}
    store.merge_record(cache, "other", 1, lambda _: True)
    assert json.loads(cache.read_text()) == {"live": 1}


def test_shadow_profile_and_result_cache_misses_never_http(cache, monkeypatch):
    import hkjc_profile_scraper as form
    monkeypatch.setenv('WC_HKJC_SHADOW', '1')
    monkeypatch.setattr(form, '_result_cache', {})
    monkeypatch.setattr(profiles, '_profile_cache', {})
    monkeypatch.setattr(form.requests, 'get', lambda *a, **kw: pytest.fail('HTTP in shadow'))
    with pytest.raises(RuntimeError, match='shadow'):
        profiles.scrape_horse_profile('missing')
    with pytest.raises(RuntimeError, match='shadow'):
        form.scrape_race_result('/missing')


def test_result_parser_skips_nonfinishers_and_rejects_incomplete_cache():
    import hkjc_profile_scraper as form
    assert not form._usable_results([{'placing': 1, 'horse_id': '', 'horse_name': '甲'}])
    assert not form._usable_results([{'placing': 0, 'horse_id': 'X', 'horse_name': '甲'}])
    assert not form._usable_results([{'placing': 'PU', 'horse_id': 'X', 'horse_name': '甲'}])


def test_result_parser_skips_non_numeric_placing_and_never_saves_missing_identity(cache, monkeypatch, tmp_path):
    import hkjc_profile_scraper as form
    path = tmp_path / 'results.json'
    monkeypatch.setattr(form, 'RESULT_CACHE_FILE', str(path))
    monkeypatch.setattr(form, '_result_cache', {})
    def row(placing, horse):
        return '<tr>' + ''.join(f'<td>{cell}</td>' for cell in [placing, '1', horse] + ['-'] * 7) + '</tr>'
    html = "<table class='table_bd'><tr></tr>" + row('PU', '不完成') + row('1', '甲') + '</table>'
    monkeypatch.setattr(form.requests, 'get', lambda *a, **kw: SimpleNamespace(status_code=200, text=html))
    rows = form.scrape_race_result('/sample')
    assert len(rows) == 1 and rows[0]['placing'] == 1 and rows[0]['horse_id'] == ''
    assert not path.exists() and form._result_cache == {}
