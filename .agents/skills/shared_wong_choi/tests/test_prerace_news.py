import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import prerace_news as N  # noqa: E402

BODY = "以下資料。 第二場 7 號 – 「頑童」（L144） 此駒未有操練。 第四場 1 號 – 「首飾悟空」（K314） 另一匹。"


def feed(body=BODY, kind="賽事資料更新"):
    return f"""<rss><item><title>額外晨操資料</title><link>https://x/1</link><pubDate>Mon, 21 Dec 2026 12:22:33 +0000</pubDate>
<category><![CDATA[{kind}]]></category><guid>g1</guid><content:encoded><![CDATA[<p>{body}</p>]]></content:encoded></item></rss>"""


def hk(body=BODY, kind="賽事資料更新"):
    return lambda url: feed(body, kind) if url.endswith("paged=1") else "<rss></rss>"


@pytest.fixture(autouse=True)
def no_wait(monkeypatch):
    monkeypatch.setattr(N.time, "sleep", lambda s: None)


def test_hkjc_notice_is_stored_once_and_each_edit_is_kept(tmp_path):
    assert N.capture("hkjc", tmp_path, hk()) == 1
    assert N.capture("hkjc", tmp_path, hk()) == 0
    assert N.capture("hkjc", tmp_path, hk(BODY + "更新")) == 1
    assert len(N.load("hkjc", tmp_path)) == 2


def test_hkjc_skips_simulcast_news(tmp_path):
    assert N.capture("hkjc", tmp_path, hk(kind="越洋賽馬新聞")) == 0


def test_hkjc_notice_first_seen_after_the_race_is_not_pregame(tmp_path):
    N.capture("hkjc", tmp_path, hk())
    path = N.store_path("hkjc", tmp_path)
    row = json.loads(path.read_text().strip())
    start = datetime(2026, 12, 23, 11, tzinfo=timezone.utc)
    for seen, shown in ((start + timedelta(hours=1), False), (start - timedelta(hours=1), True)):
        path.write_text(json.dumps(dict(row, first_seen=seen.isoformat())) + "\n")
        text = N.pregame_text("hkjc", ["頑童"], start, tmp_path)
        assert bool(text) is shown
    assert "未有操練" in text and "首飾悟空" not in text


def test_horse_name_must_match_whole_name(tmp_path):
    N.capture("hkjc", tmp_path, hk())
    path = N.store_path("hkjc", tmp_path)
    path.write_text(json.dumps(dict(json.loads(path.read_text().strip()), first_seen="2026-12-22T00:00:00+00:00")) + "\n")
    assert N.pregame_text("hkjc", ["悟空"], datetime(2026, 12, 23, tzinfo=timezone.utc), tmp_path) is None


def test_espn_story_edited_after_tipoff_is_not_pregame(tmp_path):
    def get(modified):
        return lambda url: json.dumps({"articles": [dict(id=1, published="2026-12-20T00:00:00Z", lastModified=modified, headline="A B out", description="A B is out tonight")]})
    start = datetime(2026, 12, 21, tzinfo=timezone.utc)
    N.capture("nba", tmp_path / "late", get("2026-12-21T05:00:00Z"))
    N.capture("nba", tmp_path / "early", get("2026-12-20T05:00:00Z"))
    assert N.pregame_text("nba", ["A B"], start, tmp_path / "late") is None
    assert "out tonight" in N.pregame_text("nba", ["A B"], start, tmp_path / "early")


def test_broken_line_does_not_lose_later_stories(tmp_path):
    path = N.store_path("hkjc", tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text('{"id": "half')
    assert N.capture("hkjc", tmp_path, hk()) == 1
    assert len(N.load("hkjc", tmp_path)) == 1


def test_start_without_timezone_is_refused(tmp_path):
    with pytest.raises(ValueError):
        N.pregame_text("hkjc", ["頑童"], datetime(2026, 12, 23), tmp_path)


def test_same_modified_time_with_new_text_needs_our_own_sighting(tmp_path):
    base = dict(id="1", published="2026-12-20T00:00:00+00:00", modified="2026-12-20T10:00:00+00:00", title="A B")
    path = N.store_path("nba", tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text("".join(json.dumps(dict(base, text=t, first_seen=f)) + "\n" for t, f in (
        ("A B questionable", "2026-12-20T11:00:00+00:00"), ("A B lost by 20", "2026-12-20T17:00:00+00:00"))))
    text = N.pregame_text("nba", ["A B"], datetime(2026, 12, 20, 13, tzinfo=timezone.utc), tmp_path)
    assert "questionable" in text and "lost" not in text


def test_half_written_chinese_character_does_not_break_the_store(tmp_path):
    N.capture("hkjc", tmp_path, hk())
    path = N.store_path("hkjc", tmp_path)
    path.write_bytes(path.read_bytes() + b'{"text":"\xe9\xa6')
    assert N.capture("hkjc", tmp_path, hk(BODY + "更新")) == 1
    assert len(N.load("hkjc", tmp_path)) == 2


def test_text_changed_back_is_recorded(tmp_path):
    assert [N.capture("hkjc", tmp_path, hk(b)) for b in ("甲", "乙", "甲")] == [1, 1, 1]
    assert N.load("hkjc", tmp_path)[-1]["text"] == "甲"


def test_known_pages_stop_after_two_requests(tmp_path):
    urls = []

    def get(url):
        urls.append(url)
        return feed()
    N.capture("hkjc", tmp_path, get)
    urls.clear()
    N.capture("hkjc", tmp_path, get)
    assert len(urls) == 2
