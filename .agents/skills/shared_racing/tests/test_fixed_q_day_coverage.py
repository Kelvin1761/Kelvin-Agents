"""Day-scoped diagnostic only. Never join a different day to make a complete book."""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import fixed_q_diagnostic as f


def make(base, day, count):
    folder = base / f"{day} Sample Race 1-4"
    folder.mkdir(parents=True)
    races = {str(i + 1): {"status": "ok", "Q": []} for i in range(count)}
    (folder / "AU_Exotic_Shadow.json").write_text(json.dumps({"races": races}))
    return folder


def test_original_reproducible_other_days_only_by_request(tmp_path):
    make(tmp_path / "Archive", "2026-12-19", 3)
    make(tmp_path, "2026-12-20", 4)
    assert f.price_coverage(tmp_path) == f.price_coverage(tmp_path, day="2026-12-19")
    assert f.price_coverage(tmp_path)["counts"]["board_entries"] == 3
    assert f.price_coverage(tmp_path, day="2026-12-20")["counts"]["board_entries"] == 4
    absent = f.price_coverage(tmp_path, day="2026-12-21")
    assert absent["meetings"] == 0 and not absent["counts"]


@pytest.mark.parametrize("bad", ["*", "", "2026-02-29", "20261219", "2026-12-19*", None, False])
def test_refuse_date_patterns_and_non_dates(tmp_path, bad):
    with pytest.raises(ValueError):
        f.price_coverage(tmp_path, day=bad)


def test_duplicate_or_redirected_board_is_not_a_second_observation(tmp_path):
    first = make(tmp_path, "2026-12-20", 4)
    link = tmp_path / "Archive" / first.name
    link.parent.mkdir()
    link.symlink_to(first, target_is_directory=True)
    with pytest.raises(ValueError, match="location"):
        f.price_coverage(tmp_path, day="2026-12-20")
    link.unlink()
    make(tmp_path / "Archive", "2026-12-20", 4)
    with pytest.raises(ValueError, match="meeting"):
        f.price_coverage(tmp_path, day="2026-12-20")


def test_cli_requires_root_and_labels_requested_day(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["audit", "--quote-day", "2026-12-20"])
    with pytest.raises(SystemExit):
        f.main()
    monkeypatch.setattr(sys, "argv", ["audit", "--au-root", str(tmp_path), "--quote-day", "2026-12-20"])
    f.main()
    actual = json.loads(capsys.readouterr().out)
    assert actual["quote_day"] == "2026-12-20"
    assert actual["coverage"]["meetings"] == 0
