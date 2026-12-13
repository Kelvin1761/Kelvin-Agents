import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from hkjc_racing_engine import exact_distance_interactions as ix


def _rows():
    common = {"date": "2023-01-01", "jockey": "A", "jockey_unique": True,
              "group": "STS", "draw": 2, "p_base": 0.25}
    return ([dict(common, distance=1200, position=1) for _ in range(80)]
            + [dict(common, distance=1000, position=4) for _ in range(80)])


def test_both_arms_exclude_same_day_and_future():
    rows = _rows()
    future = [dict(rows[0], date=day) for day in ("2023-02-01", "2023-02-02")]
    for kind, options in (("J1", {"jockey": "A", "jockey_unique": True}),
                          ("D1", {"group": "STS", "draw": 2})):
        before = ix.interaction(rows, "2023-02-01", 1200, kind=kind, **options)
        assert before > 0
        assert before == ix.interaction(rows + future * 100, "2023-02-01", 1200, kind=kind, **options)


def test_missing_and_insufficient_data_are_neutral():
    assert ix.interaction(_rows(), "2023-02-01", 1200, kind="J1", jockey="A") == 0
    assert ix.interaction(_rows()[:79], "2023-02-01", 1200, kind="D1", group="STS", draw=2) == 0
    assert ix.interaction(_rows(), "2023-02-01", 1000, kind="D1", group="STRS", draw=2) == 0


def test_default_flags_and_capped_centering():
    assert ix.J1_ENABLED is False and ix.D1_ENABLED is False
    assert ix.centered_adjustments({"a": 1.0, "b": -1.0}, 3.0) == {"a": 2.0, "b": -2.0}
