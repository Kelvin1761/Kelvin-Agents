"""Missing meeting dates retain history and produce one loader warning."""

import logging
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from au_racing_engine import data_prep


def _run(date):
    return (
        f"Randwick R2 {date} 1400m cond:Good $50000 Test Rider (2) 57kg "
        "Flucs:$8.00 margin:2.0L starters:10 finish:2/10\n"
    )


@pytest.mark.parametrize("meeting_date", [None, ""])
def test_missing_meeting_date_retains_history(caplog, meeting_date):
    section = "| J: Test Rider |\nFlucs: $5 $4\n" + _run("2026-08-02") + _run("2026-07-01")
    entries = data_prep._parse_formguide_entries(section, "Runner")
    assert len(entries) == 2
    actual = data_prep._summarize_formguide_section(section, "Runner", meeting_date=meeting_date)
    expected = data_prep._summarize_formguide_section(section, "Runner", meeting_date="")
    assert actual == expected
    assert actual["latest_official_date"] == "2026-08-02"
    assert "point-in-time filtering cannot be validated" in caplog.text


def test_valid_date_preserves_previous_filter_and_full_digest(monkeypatch, caplog):
    section = "| J: Test Rider |\n" + _run("2026-08-02") + _run("2026-08-01") + _run("2026-07-01")
    entries = data_prep._parse_formguide_entries(section, "Runner")
    assert len(entries) == 3
    old_filtered = [entry for entry in entries if str(entry.get("date") or "") < "2026-08-01"]
    assert len(old_filtered) == 1
    actual = data_prep._summarize_formguide_section(section, "Runner", meeting_date="2026-08-01")
    monkeypatch.setattr(data_prep, "_parse_formguide_entries", lambda *_: old_filtered)
    expected = data_prep._summarize_formguide_section(section, "Runner", meeting_date="2026-08-01")
    assert actual == expected
    assert actual["latest_official_date"] == "2026-07-01"
    assert not caplog.records


@pytest.mark.parametrize("folder", ["undated meeting", "meeting 2026-2-01"])
def test_loader_warns_once_per_file_and_retains_all_history(tmp_path, caplog, folder):
    meeting = tmp_path / folder
    meeting.mkdir()
    facts = meeting / "Race 2 Facts.md"
    (meeting / "Race 2 Formguide.md").write_text(
        "[1] Runner (1)\n" + _run("2026-08-02") + _run("2026-07-01")
        + "[2] Other (2)\n" + _run("2026-08-03")
    )
    with caplog.at_level(logging.WARNING):
        result = data_prep._load_formguide_digests(facts, 2)
    assert result["1"]["latest_official_date"] == "2026-08-02"
    assert result["2"]["latest_official_date"] == "2026-08-03"
    assert len(caplog.records) == 1
    assert folder in caplog.text and "Race 2 Formguide.md" in caplog.text
    assert "point-in-time filtering cannot be validated" in caplog.text
    assert "later than the current race may be included" in caplog.text


def test_invalid_history_dates_are_excluded(monkeypatch):
    section = "| J: Test Rider |\n" + _run("2026-07-01")
    template = data_prep._parse_formguide_entries(section, "Runner")[0]
    dates = ["", "bad", "2026-02-30", "20260701", "2026-08-01", "2026-08-02", "2026-07-01"]
    entries = [dict(template, date=value) for value in dates]
    monkeypatch.setattr(data_prep, "_parse_formguide_entries", lambda *_: entries)
    actual = data_prep._summarize_formguide_section(section, "Runner", meeting_date="2026-08-01")
    monkeypatch.setattr(data_prep, "_parse_formguide_entries", lambda *_: [entries[-1]])
    expected = data_prep._summarize_formguide_section(section, "Runner", meeting_date="2026-08-01")
    assert actual == expected
    assert actual["latest_official_date"] == "2026-07-01"


def test_invalid_meeting_date_warns_and_preserves_legacy_filter(caplog):
    section = "| J: Test Rider |\n" + _run("2026-08-02") + _run("2026-07-01")
    result = data_prep._summarize_formguide_section(section, "Runner", meeting_date="2026-99-99")
    assert result["latest_official_date"] == "2026-08-02"
    assert "point-in-time filtering cannot be validated" in caplog.text
