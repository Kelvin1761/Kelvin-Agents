"""Unit tests for AU TabICL build_v3.py (streaming duplicate-result deduplication)."""
from __future__ import annotations

import csv
import gzip
import importlib.util
import json
from pathlib import Path

import pytest

PATCH_DIR = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("au_build_v3", PATCH_DIR / "build_v3.py")
mod = importlib.util.module_from_spec(spec)
import sys; sys.modules[spec.name] = mod
spec.loader.exec_module(mod)

FEAT_COLS = ["race_id", "date", "horse_no", "horse", "ability", "barrier", "weight_kg", "field_size"]
LBL_COLS = ["race_id", "horse_no", "finish_pos", "sp"]


def _write_gz_csv(path: Path, header: list[str], rows: list[list[str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wt", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(header)
        for r in rows:
            w.writerow(r)


def _read_raw_lines(path: Path) -> list[str]:
    with gzip.open(path, "rt", encoding="utf-8", newline="") as fh:
        return fh.readlines()


def _race_rows(
    race_id: str,
    date: str,
    horses: list[tuple[int, str, str, str]],
    *,
    ability_fmt: str = "65.5000",
    weight_fmt: str = "57.50",
) -> tuple[list[list[str]], list[list[str]]]:
    """horses: list of (horse_no, name, finish_pos_str, sp_str)."""
    n = len(horses)
    frows, lrows = [], []
    for hno, name, pos, sp in horses:
        frows.append([race_id, date, str(hno), name, ability_fmt, str(hno), weight_fmt, str(n)])
        lrows.append([race_id, str(hno), pos, sp])
    return frows, lrows


def test_gold_coast_duplicate_keeps_higher_matched_and_exact_raw_lines(tmp_path):
    in_dir = tmp_path / "full_v2"
    out_dir = tmp_path / "full_v3"

    # Unrelated race on same day & race_no (must stay untouched, including trailing zeros).
    f_other, l_other = _race_rows(
        "2026-10-24|2026-10-24 Randwick Race 1-8|1",
        "2026-10-24",
        [
            (1, "Sydney One", "1", "2.4000"),
            (2, "Sydney Two", "2", "4.5000"),
            (3, "Sydney Three", "3", "6.0000"),
            (4, "Sydney Four", "4", "10.0000"),
        ],
        ability_fmt="70.1230",
        weight_fmt="58.00",
    )
    # Gold Coast card: 7 runners, only 5 matched to the shared result -> DROP.
    f_gc, l_gc = _race_rows(
        "2026-10-24|2026-10-24 Gold Coast Race 1-8|1",
        "2026-10-24",
        [
            (1, "Alpha (NZ)", "1", "3.1000"),
            (2, "Beta", "2", "4.2000"),
            (3, "Gamma", "3", "5.5000"),
            (4, "Delta", "4", "8.0000"),
            (5, "Epsilon", "5", "12.0000"),
            (6, "Unmatched A", "", ""),
            (7, "Unmatched B", "", ""),
        ],
    )
    # Gold Coast Poly card: 7 runners, all 7 matched -> KEEP.
    f_gcp, l_gcp = _race_rows(
        "2026-10-24|2026-10-24 Gold Coast Poly Race 1-8|1",
        "2026-10-24",
        [
            (1, "Alpha", "1", "3.1000"),
            (2, "Beta", "2", "4.2000"),
            (3, "Gamma", "3", "5.5000"),
            (4, "Delta", "4", "8.0000"),
            (5, "Epsilon", "5", "12.0000"),
            (6, "Zeta", "6", "15.0000"),
            (7, "Eta", "7", "21.0000"),
        ],
        ability_fmt="61.0000",
        weight_fmt="56.50",
    )

    _write_gz_csv(in_dir / "features.csv.gz", FEAT_COLS, f_other + f_gc + f_gcp)
    _write_gz_csv(in_dir / "labels.csv.gz", LBL_COLS, l_other + l_gc + l_gcp)

    summary = mod.build_v3(in_dir / "features.csv.gz", in_dir / "labels.csv.gz", out_dir)
    assert summary["races_before"] == 3
    assert summary["races_after"] == 2
    assert summary["races_dropped"] == 1
    assert summary["runners_before"] == 18
    assert summary["runners_after"] == 11
    assert summary["runners_dropped"] == 7
    assert summary["duplicate_clusters_found"] == 1
    assert summary["exact_line_check"]["passed"] is True
    assert summary["match_v3_vs_matched_first_differences"] == []

    dropped = summary["dropped_races"]
    assert len(dropped) == 1
    assert dropped[0]["race_id"] == "2026-10-24|2026-10-24 Gold Coast Race 1-8|1"
    assert dropped[0]["kept_race_id"] == "2026-10-24|2026-10-24 Gold Coast Poly Race 1-8|1"
    assert dropped[0]["reason"] == "duplicate_result_lower_matched_count"

    # Independently confirm every non-dropped line matches input byte-for-byte (text).
    drop_id = "2026-10-24|2026-10-24 Gold Coast Race 1-8|1"
    for fname in ("features.csv.gz", "labels.csv.gz"):
        in_lines = _read_raw_lines(in_dir / fname)
        out_lines = _read_raw_lines(out_dir / fname)
        expected = [in_lines[0]] + [ln for ln in in_lines[1:] if not ln.startswith(drop_id + ",")]
        assert out_lines == expected


def test_tie_drops_both_cards(tmp_path):
    in_dir = tmp_path / "full_v2"
    out_dir = tmp_path / "full_v3"

    f_keep, l_keep = _race_rows(
        "2026-10-25|2026-10-25 Flemington Race 1-8|1",
        "2026-10-25",
        [(1, "Keep A", "1", "2.0"), (2, "Keep B", "2", "3.0"), (3, "Keep C", "3", "4.0"), (4, "Keep D", "4", "5.0")],
    )
    shared = [
        (1, "Shared One", "1", "2.5"),
        (2, "Shared Two", "2", "3.5"),
        (3, "Shared Three", "3", "4.5"),
        (4, "Shared Four", "4", "6.5"),
        (5, "Shared Five", "5", "9.0"),
        (6, "Miss X", "", ""),
        (7, "Miss Y", "", ""),
    ]
    f_a, l_a = _race_rows("2026-10-25|2026-10-25 Track A Race 1-8|1", "2026-10-25", shared)
    f_b, l_b = _race_rows("2026-10-25|2026-10-25 Track B Race 1-8|1", "2026-10-25", shared)

    _write_gz_csv(in_dir / "features.csv.gz", FEAT_COLS, f_keep + f_a + f_b)
    _write_gz_csv(in_dir / "labels.csv.gz", LBL_COLS, l_keep + l_a + l_b)

    summary = mod.build_v3(in_dir / "features.csv.gz", in_dir / "labels.csv.gz", out_dir)
    assert summary["races_before"] == 3
    assert summary["races_after"] == 1
    assert summary["races_dropped"] == 2
    assert summary["exact_line_check"]["passed"] is True
    assert {r["race_id"] for r in summary["dropped_races"]} == {
        "2026-10-25|2026-10-25 Track A Race 1-8|1",
        "2026-10-25|2026-10-25 Track B Race 1-8|1",
    }
    assert all(r["reason"] == "duplicate_result_tie_drop_all" for r in summary["dropped_races"])
    assert summary["duplicate_clusters"][0]["tie_dropped_all"] is True
    assert (out_dir / "summary.json").is_file()


def test_same_matched_count_breaks_tie_by_completeness(tmp_path):
    in_dir = tmp_path / "full_v2"
    out_dir = tmp_path / "full_v3"

    base = [
        (1, "H1", "1", "2.0"),
        (2, "H2", "2", "3.0"),
        (3, "H3", "3", "4.0"),
        (4, "H4", "4", "5.0"),
        (5, "H5", "5", "6.0"),
    ]
    f_a, l_a = _race_rows("2026-10-26|2026-10-26 Track A Race 1-8|1", "2026-10-26", base)
    f_b, l_b = _race_rows(
        "2026-10-26|2026-10-26 Track B Race 1-8|1",
        "2026-10-26",
        base + [(6, "Miss 6", "", ""), (7, "Miss 7", "", "")],
    )
    _write_gz_csv(in_dir / "features.csv.gz", FEAT_COLS, f_a + f_b)
    _write_gz_csv(in_dir / "labels.csv.gz", LBL_COLS, l_a + l_b)

    summary = mod.build_v3(in_dir / "features.csv.gz", in_dir / "labels.csv.gz", out_dir)
    assert summary["races_after"] == 1
    assert summary["dropped_races"][0]["race_id"] == "2026-10-26|2026-10-26 Track B Race 1-8|1"
    assert summary["dropped_races"][0]["reason"] == "duplicate_result_lower_completeness"


def test_higher_matched_beats_higher_completeness_and_logs_rule_diff(tmp_path):
    in_dir = tmp_path / "full_v2"
    out_dir = tmp_path / "full_v3"

    shared = [(i, f"H{i}", str(i), "3.0") for i in range(1, 7)]
    # Card A: 6/6 matched (completeness 1.0, matched=6)
    f_a, l_a = _race_rows("2026-10-27|2026-10-27 Track A Race 1-8|1", "2026-10-27", shared)
    # Card B: 7/8 matched (completeness 0.875, matched=7) -> wins by matched count first
    f_b, l_b = _race_rows(
        "2026-10-27|2026-10-27 Track B Race 1-8|1",
        "2026-10-27",
        shared + [(7, "H7", "7", "10.0"), (8, "Miss 8", "", "")],
    )
    _write_gz_csv(in_dir / "features.csv.gz", FEAT_COLS, f_a + f_b)
    _write_gz_csv(in_dir / "labels.csv.gz", LBL_COLS, l_a + l_b)

    summary = mod.build_v3(in_dir / "features.csv.gz", in_dir / "labels.csv.gz", out_dir)
    assert summary["dropped_races"][0]["race_id"] == "2026-10-27|2026-10-27 Track A Race 1-8|1"
    assert summary["dropped_races"][0]["kept_race_id"] == "2026-10-27|2026-10-27 Track B Race 1-8|1"
    assert len(summary["match_v3_vs_matched_first_differences"]) == 1
    diff = summary["match_v3_vs_matched_first_differences"][0]
    assert diff["pure_match_v3_fraction_winner"] == "2026-10-27|2026-10-27 Track A Race 1-8|1"
    assert diff["matched_first_winner"] == "2026-10-27|2026-10-27 Track B Race 1-8|1"


def test_conflicting_positions_not_deduplicated_and_logged(tmp_path):
    in_dir = tmp_path / "full_v2"
    out_dir = tmp_path / "full_v3"

    f_a, l_a = _race_rows(
        "2026-10-28|2026-10-28 Track A Race 1-8|1",
        "2026-10-28",
        [(1, "Same Horse", "1", "2.0"), (2, "A2", "2", "3.0"), (3, "A3", "3", "4.0"), (4, "A4", "4", "5.0")],
    )
    f_b, l_b = _race_rows(
        "2026-10-28|2026-10-28 Track B Race 1-8|1",
        "2026-10-28",
        [(1, "Same Horse", "3", "2.0"), (2, "B2", "1", "3.0"), (3, "B3", "2", "4.0"), (4, "B4", "4", "5.0")],
    )
    _write_gz_csv(in_dir / "features.csv.gz", FEAT_COLS, f_a + f_b)
    _write_gz_csv(in_dir / "labels.csv.gz", LBL_COLS, l_a + l_b)

    summary = mod.build_v3(in_dir / "features.csv.gz", in_dir / "labels.csv.gz", out_dir)
    assert summary["races_dropped"] == 0
    assert summary["races_after"] == 2
    assert len(summary["conflicting_matched_overlaps"]) == 1


def test_validation_guards_raise_loudly(tmp_path):
    # 1. Holdout date raises RuntimeError.
    in_h = tmp_path / "holdout"
    fh, lh = _race_rows(
        "2026-11-24|2026-11-24 Track Race 1-8|1",
        "2026-11-24",
        [(1, "H1", "1", "2.0"), (2, "H2", "2", "3.0"), (3, "H3", "3", "4.0"), (4, "H4", "4", "5.0")],
    )
    _write_gz_csv(in_h / "features.csv.gz", FEAT_COLS, fh)
    _write_gz_csv(in_h / "labels.csv.gz", LBL_COLS, lh)
    with pytest.raises(RuntimeError):
        mod.build_v3(in_h / "features.csv.gz", in_h / "labels.csv.gz", tmp_path / "out_h")

    # 2. Misaligned (race_id, horse_no) raises ValueError.
    in_m = tmp_path / "misaligned"
    fm, lm = _race_rows(
        "2026-10-24|2026-10-24 Track Race 1-8|1",
        "2026-10-24",
        [(1, "H1", "1", "2.0"), (2, "H2", "2", "3.0"), (3, "H3", "3", "4.0"), (4, "H4", "4", "5.0")],
    )
    lm_swapped = [lm[1], lm[0], lm[2], lm[3]]
    _write_gz_csv(in_m / "features.csv.gz", FEAT_COLS, fm)
    _write_gz_csv(in_m / "labels.csv.gz", LBL_COLS, lm_swapped)
    with pytest.raises(ValueError):
        mod.build_v3(in_m / "features.csv.gz", in_m / "labels.csv.gz", tmp_path / "out_m")

    # 3. field_size mismatch raises ValueError.
    in_fs = tmp_path / "bad_fs"
    fm_bad = [list(r) for r in fm]
    fm_bad[0][-1] = "5"
    _write_gz_csv(in_fs / "features.csv.gz", FEAT_COLS, fm_bad)
    _write_gz_csv(in_fs / "labels.csv.gz", LBL_COLS, lm)
    with pytest.raises(ValueError):
        mod.build_v3(in_fs / "features.csv.gz", in_fs / "labels.csv.gz", tmp_path / "out_fs")

    # 4. Non-numeric finish_pos raises ValueError.
    in_pos = tmp_path / "bad_pos"
    lm_bad = [list(r) for r in lm]
    lm_bad[0][2] = "DNF"
    _write_gz_csv(in_pos / "features.csv.gz", FEAT_COLS, fm)
    _write_gz_csv(in_pos / "labels.csv.gz", LBL_COLS, lm_bad)
    with pytest.raises(ValueError):
        mod.build_v3(in_pos / "features.csv.gz", in_pos / "labels.csv.gz", tmp_path / "out_pos")

    # 5. Duplicate (race_id, horse_no) raises ValueError.
    in_dup = tmp_path / "dup_key"
    _write_gz_csv(in_dup / "features.csv.gz", FEAT_COLS, fm + [fm[0]])
    _write_gz_csv(in_dup / "labels.csv.gz", LBL_COLS, lm + [lm[0]])
    with pytest.raises(ValueError):
        mod.build_v3(in_dup / "features.csv.gz", in_dup / "labels.csv.gz", tmp_path / "out_dup")
