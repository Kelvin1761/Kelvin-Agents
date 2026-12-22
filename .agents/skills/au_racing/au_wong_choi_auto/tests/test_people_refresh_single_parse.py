from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

AU_RACING = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(AU_RACING))
import sb_people_stats as people_stats  # noqa: E402

HTML = '''<table><thead><tr><th class="title">Overall Stats</th></tr></thead>
<tbody><tr><td class="title">12 Months</td><td class="starts">20</td>
<td class="wins">3</td><td class="seconds">2</td><td class="thirds">1</td>
<td class="win-rate">15%</td><td class="place-rate">30%</td></tr></tbody></table>'''


class CachedFetcher:
    def __init__(self, html_path, fail_on=None):
        self.html_path = html_path
        self.fail_on = fail_on
        self.calls = []

    def _cache_path(self, url):
        return self.html_path

    def get(self, url):
        self.calls.append(url)
        if self.fail_on and self.fail_on in url:
            raise OSError("fixture interrupted fetch")
        return self.html_path.read_text()


def test_refresh_keeps_legacy_and_context_independent_and_persists_both(tmp_path):
    html = tmp_path / "person.html"
    html.write_text(HTML)
    cache_path = tmp_path / "people.json"
    with patch.object(people_stats, "parse_person_tables", wraps=people_stats.parse_person_tables) as parser:
        cache = people_stats.refresh(
            [("Jockey", "1", "Fixture Rider")], fetcher=CachedFetcher(html),
            ttl_days=0, path=cache_path, verbose=False, cache_only=True,
        )
    entry = cache["jockey|1"]
    stored = json.loads(cache_path.read_text())
    snapshot = json.loads(people_stats.snapshot_path(cache_path).read_text())
    assert entry["ly"] == "20:3-2-1"
    assert stored["jockey|1"]["stats"] == snapshot["stats"] == entry["stats"]
    assert stored["jockey|1"]["contextual_stats"] == snapshot["contextual_stats"]
    assert parser.call_count == 1
    entry["stats"]["12 Months"]["starts"] = 99
    assert entry["contextual_stats"]["Overall Stats"]["default"]["12 Months"]["starts"] == 20
    assert json.loads(cache_path.read_text()) == stored


def test_second_fetch_failure_retains_first_person_checkpoint(tmp_path):
    html = tmp_path / "person.html"
    html.write_text(HTML)
    cache_path = tmp_path / "people.json"
    fetcher = CachedFetcher(html, fail_on="/2/")
    with pytest.raises(OSError, match="interrupted fetch"):
        people_stats.refresh(
            [("Jockey", "1", "First"), ("Trainer", "2", "Second")],
            fetcher=fetcher, ttl_days=0, path=cache_path, verbose=False,
            cache_only=True,
        )
    assert list(json.loads(cache_path.read_text())) == ["jockey|1"]
    snapshots = people_stats.snapshot_path(cache_path).read_text().splitlines()
    assert len(snapshots) == 1
    assert json.loads(snapshots[0])["name"] == "First"


def test_duplicate_limit_empty_page_and_cache_miss_preserve_skip_behavior(tmp_path):
    html = tmp_path / "person.html"
    html.write_text(HTML)
    path = tmp_path / "people.json"
    fetcher = CachedFetcher(html)
    cache = people_stats.refresh(
        [("Jockey", "1", "First"), ("Jockey", "1", "Duplicate"),
         ("Trainer", "2", "Second")],
        fetcher=fetcher, ttl_days=0, max_people=1, path=path,
        verbose=False, cache_only=True,
    )
    assert list(cache) == ["jockey|1"]
    assert cache["jockey|1"]["name"] == "First"
    assert len(fetcher.calls) == 1
    original = path.read_bytes()
    html.write_text("<html>no stats</html>")
    assert people_stats.refresh(
        [("Trainer", "2", "Second")], fetcher=CachedFetcher(html),
        ttl_days=0, path=path, verbose=False, cache_only=True,
    ) == cache
    assert path.read_bytes() == original
    html.unlink()
    missing_fetcher = CachedFetcher(html)
    assert people_stats.refresh(
        [("Trainer", "2", "Second")], fetcher=missing_fetcher,
        ttl_days=0, path=path, verbose=False, cache_only=True,
    ) == cache
    assert not missing_fetcher.calls
    assert path.read_bytes() == original


def test_cache_only_reads_every_newer_page_and_records_the_real_fetch_time(tmp_path):
    # 預熱最舊優先之後，新抓嘅頁可以排第 40 以後；下游一定要全部讀入，亦唔可以將舊頁當啱啱抓。
    import os
    from datetime import datetime, timezone

    class PerPerson(CachedFetcher):
        def _cache_path(self, url):
            return tmp_path / (url.rstrip("/").rsplit("/", 1)[-1] + ".html")

        def get(self, url):
            self.calls.append(url)
            return self._cache_path(url).read_text()

    day = 24 * 3600
    base = 1_790_000_000
    people = [("Jockey", str(i), f"P{i}") for i in range(60)]
    for i in range(60):
        page = tmp_path / f"{i}.html"
        page.write_text(HTML)
        os.utime(page, (base, base))
    path = tmp_path / "people.json"
    first = PerPerson(None)
    cache = people_stats.refresh(people, fetcher=first, ttl_days=0, path=path, verbose=False, cache_only=True)
    assert len(cache) == len(first.calls) == 60
    assert datetime.fromisoformat(cache["jockey|5"]["fetched_at"]) == datetime.fromtimestamp(base, timezone.utc)

    for i in (50, 55):
        os.utime(tmp_path / f"{i}.html", (base + day, base + day))
    second = PerPerson(None)
    people_stats.refresh(people, fetcher=second, path=path, verbose=False, cache_only=True)
    assert [u.rstrip("/").rsplit("/", 1)[-1] for u in second.calls] == ["50", "55"]


def test_failed_snapshot_append_leaves_the_person_due_for_next_time(tmp_path):
    html = tmp_path / "person.html"
    html.write_text(HTML)
    path = tmp_path / "people.json"
    people = [("Jockey", "1", "First"), ("Trainer", "2", "Second")]
    real = people_stats.append_snapshot

    def flaky(target, **fields):
        if fields["person_id"] == "2":
            raise OSError("disk full")
        return real(target, **fields)

    with patch.object(people_stats, "append_snapshot", side_effect=flaky):
        with pytest.raises(OSError, match="disk full"):
            people_stats.refresh(people, fetcher=CachedFetcher(html), path=path, verbose=False, cache_only=True)
    assert list(json.loads(path.read_text())) == ["jockey|1"]
    people_stats.refresh(people, fetcher=CachedFetcher(html), path=path, verbose=False, cache_only=True)
    assert set(json.loads(path.read_text())) == {"jockey|1", "trainer|2"}
    assert len(people_stats.snapshot_path(path).read_text().splitlines()) == 2
