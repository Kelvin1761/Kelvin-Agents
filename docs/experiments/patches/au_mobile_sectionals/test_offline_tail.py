"""Apply the narrow reader correction only to temporary copies. Never score a meeting here."""
from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import os
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parents[4]
SCRIPTS = Path(".agents/skills/au_racing/au_wong_choi_auto/scripts")
DIFF = Path(__file__).with_name("missing_tail.patch")
NAMES = ("au_sectional_sentinel", "au_mobile_sectionals", "au_lpos_common")


@contextmanager
def corrected_reader():
    """Run in a test process. No changes to the original files, path or import cache."""
    with TemporaryDirectory() as work:
        scripts = Path(work) / SCRIPTS
        scripts.mkdir(parents=True)
        for name in NAMES:
            shutil.copyfile(ROOT / SCRIPTS / (name + ".py"), scripts / (name + ".py"))
        subprocess.run(["git", "apply", "--whitespace=error", str(DIFF)], cwd=work,
                       check=True, env={"PATH": os.environ["PATH"], "GIT_CEILING_DIRECTORIES": str(Path(work).resolve().parent)})
        modules = {}
        for name in NAMES:
            spec = spec_from_file_location(name, scripts / (name + ".py"))
            modules[name] = module_from_spec(spec)
            with patch.dict(sys.modules, modules):
                spec.loader.exec_module(modules[name])
        with patch.dict(sys.modules, {"au_sectional_sentinel": modules["au_sectional_sentinel"]}):
            yield modules["au_lpos_common"]


@pytest.fixture(scope="module")
def corrected():
    with corrected_reader() as obj:
        yield obj


def history(number, cell=None, pair=(999., .7)):
    names = ("400m", "200m", "Fnsh")
    row = dict(date=f"2026-11-{number:02d}", kmh=dict.fromkeys(names, 60.),
               split=dict.fromkeys(names, 12.))
    if cell:
        row["split"][cell], row["kmh"][cell] = pair
    return row


@pytest.mark.parametrize("cell", ["400m", "200m", "Fnsh"])
def test_skip_whole_run_for_one_missing_split(corrected, cell):
    row = history(1, cell)
    before = deepcopy(row)
    assert corrected.ams.own_l600(row) is None
    assert row == before


@pytest.mark.parametrize("cell,pair", [(None, None), ("800m", (999., .7)),
                                       ("200m", (20.3, 35.6)), ("Fnsh", (25.6, 28.1)),
                                       ("400m", (999., 60.)), ("Fnsh", (12., .7))])
def test_no_broad_cutoff_or_skipping_a_different_cell(corrected, cell, pair):
    row = history(3, cell, pair)
    assert corrected.ams.own_l600(row) == sum(720. / row["kmh"][n] for n in ("400m", "200m", "Fnsh"))


def test_missing_speed_stays_missing(corrected):
    row = history(1)
    del row["kmh"]["Fnsh"]
    assert corrected.ams.own_l600(row) is None


def test_reselect_last_four_eligible_only(corrected):
    rows = [history(n, "200m" if n == 5 else None) for n in range(1, 9)]
    guide = {r["date"]: dict(starters=11, pos800=4, race_l600=35. + .25 * i)
             for i, r in enumerate(rows)}
    original = deepcopy((rows, guide))
    expected = sum(corrected.run_lpos(r, guide[r["date"]]) for r in
                   [rows[i - 1] for i in (6, 4, 3, 2)]) / 4
    assert corrected.lpos_avg4(rows, guide, "2026-11-07") == pytest.approx(expected)
    assert corrected.lpos_avg4(rows[4:5], guide, "2026-11-07") is None
    assert corrected.zscores([None, None]) == [0., 0.]
    assert (rows, guide) == original
