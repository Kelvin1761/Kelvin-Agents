"""Current-meeting lookups must agree with the complete historical index."""
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import au_early_prices as prices


def test_root_precedence_and_late_prices(tmp_path):
    name = "2026-12-20 Example Race 1-7"
    live = tmp_path / name / "Odds.json"
    archived = tmp_path / "Archive" / name / "Odds.json"
    other = tmp_path / "Other" / "Odds.json"
    for p in (live, archived, other):
        p.parent.mkdir(parents=True, exist_ok=True)
    other.touch()

    def check(expected):
        full = prices.odds_index(tmp_path)
        one = prices.odds_index(tmp_path, name)
        assert one == {k: v for k, v in full.items() if k == name}
        assert one.get(name) == expected
        assert full["Other"] == other

    check(None)
    archived.touch()
    check(archived)
    live.touch()
    check(live)
    for key in (name.lower(), "../" + name, str(live.parent), "Archive/" + name, "", "."):
        assert not prices.odds_index(tmp_path, key)
    live.unlink()
    check(archived)
    archived.unlink()
    check(None)


def test_target_only_checks_matched_files(tmp_path, monkeypatch):
    (tmp_path / "Archive").mkdir()
    original = Path.is_file
    calls = []

    def measured(p):
        calls.append(p)
        return original(p)

    monkeypatch.setattr(Path, "is_file", measured)
    for base in (tmp_path, tmp_path / "Archive"):
        for i in range(40):
            (base / str(i)).mkdir()
    assert not prices.odds_index(tmp_path, "1")
    assert calls == [tmp_path / "1" / "Odds.json", tmp_path / "Archive/1/Odds.json"]


def test_partial_directory_read_is_not_treated_as_missing(tmp_path, monkeypatch):
    (tmp_path / "Archive").mkdir()
    (tmp_path / "live").mkdir()
    (tmp_path / "live/Odds.json").touch()
    original = prices.os.listdir

    def listing(p):
        if Path(p) == tmp_path / "Archive":
            raise PermissionError("archive unavailable")
        return original(p)

    monkeypatch.setattr(prices.os, "listdir", listing)
    with pytest.raises(PermissionError):
        prices.odds_index(tmp_path, "live")
