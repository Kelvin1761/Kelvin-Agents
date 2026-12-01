import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import pit_backtest as pit
from hkjc_racing_engine.engine_core import RacingEngine


def rows(n, places=5):
    pairs = [("J", "T", i < places) for i in range(n)]
    pairs += [("J", "other", i < 5) for i in range(10)]
    pairs += [("other", "T", i < 5) for i in range(10)]
    pairs += [("other", "other", i < 5) for i in range(10)]
    return pd.DataFrame([{"Date": "2023-09-01", "SeasonTag": "23_24", "Jockey": j,
                          "Trainer": t, "Place": int(p), "Win": 0,
                          "Distance": 1200, "Horse": str(i)}
                         for i, (j, t, p) in enumerate(pairs)])


@pytest.mark.parametrize("n,eligible", [(9, False), (10, True), (39, True), (40, False)])
def test_boundaries(n, eligible):
    assert (("J", "T") in pit.build_combo_residuals(rows(n))) == eligible


def test_equal_rates_zero_and_no_other_partner():
    assert pit.build_combo_residuals(rows(10))[("J", "T")] == pytest.approx(0, abs=1e-12)
    assert pit.build_combo_residuals(rows(10, 6))[("J", "T")] == pytest.approx(5 / 6)
    assert pit.build_combo_residuals(rows(10, 10))[("J", "T")] == 2
    assert pit.build_combo_residuals(rows(10, 0))[("J", "T")] == -2
    only = rows(10).query('Jockey != "J" or Trainer == "T"')
    assert ("J", "T") not in pit.build_combo_residuals(only)
    unknown = only.copy()
    unknown.loc[len(unknown)] = {"Date": "2023-09-01", "SeasonTag": "23_24",
                                 "Jockey": "J", "Trainer": "", "Place": 1, "Win": 1,
                                 "Distance": 1200, "Horse": "unknown"}
    assert ("J", "T") not in pit.build_combo_residuals(unknown)


def test_same_day_and_future_append_invariance(monkeypatch):
    monkeypatch.setenv("WC_HKJC_JT_C2", "1")
    original = rows(12, 8)
    pit.inject_as_of(original, "2023-10-01")
    before = pit.engine_core._TRAINER_SIGNAL_PRIORS.combo_residuals.copy()
    extra = rows(30, 20)
    extra.loc[:14, "Date"] = "2023-10-01"
    extra.loc[15:, "Date"] = "2024-01-01"
    pit.inject_as_of(pd.concat([original, extra]), "2023-10-01")
    assert pit.engine_core._TRAINER_SIGNAL_PRIORS.combo_residuals == before


def test_c2_future_append_preserves_raw_and_ranking(monkeypatch):
    monkeypatch.setenv("WC_HKJC_JT_C2", "1")
    monkeypatch.setattr(pit.engine_core, "_TRAINER_SIGNAL_PRIORS", None)
    monkeypatch.setattr(pit.live_priors, "_JT_RATINGS", None)
    original = rows(12, 8)
    horses = [{"horse_name": "A", "jockey": "J", "trainer": "T"},
              {"horse_name": "B", "jockey": "other", "trainer": "other"}]

    def score(frame):
        pit.inject_as_of(frame, "2023-10-01")
        raw = [RacingEngine(h, {"race_date": "2023-10-01"}).analyze_horse()["ability_score_raw"]
               for h in horses]
        return raw, sorted(range(len(raw)), key=lambda i: (-raw[i], i))

    before = score(original)
    assert pit.engine_core._TRAINER_SIGNAL_PRIORS.combo_residuals[("J", "T")] != 0
    monkeypatch.setenv("WC_HKJC_JT_C2", "0")
    assert score(original)[0][0] != before[0][0]
    monkeypatch.setenv("WC_HKJC_JT_C2", "1")
    extra = rows(30, 20)
    extra.loc[:14, "Date"] = "2023-10-01"
    extra.loc[15:, "Date"] = "2024-01-01"
    assert score(pd.concat([original, extra])) == before
