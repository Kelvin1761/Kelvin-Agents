"""Formguide history requires a valid meeting date; the loader warns once per file."""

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


@pytest.mark.parametrize("meeting_date", [None, "", "2026-99-99", "20260228", "2026-02-29"])
def test_missing_or_invalid_meeting_date_drops_all_history(caplog, meeting_date):
    header = "| J: Test Rider |\nSportsbetGear: Changes: Blinkers FIRST TIME\n"
    section = header + _run("2026-08-02") + _run("2026-07-01").replace("$50000", "$0")
    assert len(data_prep._parse_formguide_entries(section, "Runner")) == 2
    expected = data_prep._summarize_formguide_section(header, "Runner", meeting_date="2026-08-01")
    for _ in range(2):
        actual = data_prep._summarize_formguide_section(section, "Runner", meeting_date=meeting_date)
        assert actual == expected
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
def test_loader_warns_once_per_file_and_drops_all_history(tmp_path, caplog, folder):
    meeting = tmp_path / folder
    meeting.mkdir()
    facts = meeting / "Race 2 Facts.md"
    (meeting / "Race 2 Formguide.md").write_text(
        "[1] Runner (1)\n" + _run("2026-08-02") + _run("2026-07-01")
        + "[2] Other (2)\n" + _run("2026-08-03")
    )
    with caplog.at_level(logging.WARNING):
        result = data_prep._load_formguide_digests(facts, 2)
    assert result["1"]["latest_official_date"] == ""
    assert result["2"]["latest_official_date"] == ""
    assert len(caplog.records) == 1
    assert folder in caplog.text and "Race 2 Formguide.md" in caplog.text
    assert "point-in-time filtering cannot be validated" in caplog.text
    assert "history excluded" in caplog.text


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


@pytest.mark.parametrize("target,expected", [("", 0), ("2026-99-99", 0), ("2026-08-01", 1)])
def test_reparsed_formguide_history_obeys_same_cutoff(tmp_path, target, expected):
    folder = tmp_path / (target or "undated")
    folder.mkdir()
    facts = folder / "Race 2 Facts.md"
    row = _run("2026-07-01").rstrip() + " PF[L600 Delta: -0.4]\n"
    text = "[1] Runner (1)\n" + row + row.replace("07-01", "06-01") + row.replace("07-01", "08-01")
    text += row.replace("07-01", "07-02").replace("$50000", "$0")
    (folder / "Race 2 Formguide.md").write_text(text)
    horse = {"_data": {"fg_last_formal_date": "stale", "form_quality_run_count": 9}}
    logic = {"race_analysis": {"race_number": 2}, "horses": {"1": horse}}
    for _ in range(2):
        data_prep.refresh_trial_runs(logic, facts)
        data_prep.refresh_form_quality(logic, facts)
        data = horse["_data"]
        assert data["fg_last_formal_date"] == ("2026-07-01" if expected else "")
        assert len(data["fg_trials"]) == expected
        assert len(data_prep._prize_map_from_formguide(text, target).get("1", {})) == 2 * expected
        pf = data_prep._parse_formguide_pf_metrics(facts, formguide_text=text)
        assert len(pf["1"]["pf_runs"]) == expected * 3  # two starts and one trial
        assert data["form_quality_run_count"] == 2 * expected


@pytest.mark.parametrize("folder,cache_date,expected_dates", [
    ("undated", "2026-08-01", []),
    ("2026-99-99 Test", "2026-99-99", []),
    ("2026-08-01 Test", "2026-08-02", []),
    ("2026-08-01 Test", "2026-08-01", ["2026-07-01"]),
    ("2026-08-01 Test", "", ["2026-07-01"]),
])
def test_pf_cache_cannot_restore_uncertain_history(tmp_path, monkeypatch, folder, cache_date, expected_dates):
    dates = ["2026-07-01", "2026-08-01", "2026-08-02", ""]
    cached = {"target_date": cache_date, "races": {"2": {"1": {"runs": [
        {"run_date": day, "l600_delta": 0.5} for day in dates]}}}}
    monkeypatch.setattr(data_prep, "_load_pf_backfill", lambda root: {folder: cached})
    result = data_prep._pf_backfill_for_race(tmp_path / folder / "Race 2 Facts.md", 2)
    assert [run["run_date"] for run in result.get("1", {}).get("pf_runs", [])] == expected_dates
