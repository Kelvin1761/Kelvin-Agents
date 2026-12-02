"""Synthetic-only checks for the EXP-20261201-23 research primitives."""
import unittest

import numpy as np

import evaluate as ev


def observation(day="2026-11-28", **changes):
    row = {"row_type": "model_obs", "target_date": day, "game_tag": "A-B",
           "player": "Player", "market": "pts", "line": 10,
           "snapshot_role": "production", "post_tip": False,
           "recorded_at": "2026-11-27T20:00:00+00:00", "p_final": .6,
           "p_legacy": .4, "price_at_model": 1.7, "p_s": .7, "p_s2": .8}
    row.update(changes)
    return row


def settlement(day="2026-11-28", **changes):
    row = {"row_type": "settlement", "target_date": day, "game_tag": "A-B",
           "player": "Player", "market": "pts", "line": 10,
           "outcome": "win", "y": 1, "settled_at": "2026-11-29T01:00:00+00:00"}
    row.update(changes)
    return row


class PairingTests(unittest.TestCase):
    def test_earliest_missing_component_not_replaced_by_later(self):
        rows = [observation(p_s2=None), observation(recorded_at="2026-11-27T21:00:00+00:00"),
                settlement()]
        paired, counts = ev.paired_legs(rows, "2026-11-28")
        self.assertEqual(paired, [])
        self.assertEqual(counts["missing_or_invalid_components"], 1)

    def test_baseline_switch_is_strict(self):
        before, _ = ev.paired_legs([observation(), settlement()], "2026-11-28")
        after, _ = ev.paired_legs([observation("2026-11-29"), settlement("2026-11-29")], "2026-11-29")
        self.assertEqual(before[0]["baseline"], .6)
        self.assertEqual(after[0]["baseline"], .4)
        missing, counts = ev.paired_legs([observation("2026-11-29", p_legacy=None),
                                        settlement("2026-11-29")], "2026-11-29")
        self.assertFalse(missing)
        self.assertEqual(counts["missing_baseline"], 1)

    def test_earliest_settlement_even_if_rows_reverse_order(self):
        rows = [observation(), settlement(settled_at="2026-11-30T00:00:00+00:00", y=0),
                settlement(settled_at="2026-11-29T00:00:00+00:00", y=1)]
        paired, counts = ev.paired_legs(rows, "2026-11-28")
        self.assertEqual(paired[0]["y"], 1)
        self.assertEqual(counts["duplicate_settlement"], 1)

    def test_unverified_timestamp_and_nonfinite_price_excluded(self):
        for changes in ({"recorded_at": "bad"}, {"tip_unknown": True},
                        {"price_at_model": float("inf")}):
            with self.subTest(changes=changes):
                paired, _ = ev.paired_legs([observation(**changes), settlement()], "2026-11-28")
                self.assertEqual(paired, [])


class EvaluationTests(unittest.TestCase):
    def test_no_same_day_training(self):
        row = {"day": "2027-01-01", "stat": "pts", "price": 1.5, "s": .5, "s2": .6, "y": 1}
        with self.assertRaisesRegex(ValueError, "precede"):
            ev.predict([row], [row], "C1")

    def test_frozen_formula(self):
        row = {"stat": "pts", "price": 2., "s2": .5}
        self.assertAlmostEqual(ev.predict([], [row], "C0")[0], 1 / (1 + np.exp(.2285)))

    def test_walk_forward_reports_fit_failures_and_blocks_judgment(self):
        row = {"day": "2027-01-01", "key": ("g", "p", "pts", 1), "stat": "pts",
               "price": 1.5, "s": .5, "s2": .6, "y": 1, "baseline": .6}
        paired, failures = ev.walk_forward([row])
        self.assertEqual({f["arm"] for f in failures}, {"C1", "C2", "C3", "C4"})
        self.assertIn("C0", paired[0])
        with self.assertRaisesRegex(ValueError, "missing arm"):
            ev.bootstrap_holm(paired)

    def test_cluster_bootstrap_and_holm_are_deterministic(self):
        rows = [{"day": f"2027-01-{day:02d}", **{arm: -.02 for arm in ev.ARMS}}
                for day in range(1, 5)]
        result = ev.bootstrap_holm(rows)
        self.assertEqual(result, ev.bootstrap_holm(rows))
        self.assertTrue(all(v["holm_upper"] < 0 and v["p_holm"] < .05 for v in result.values()))

    def test_expanding_fit_does_not_use_later_outcomes(self):
        rng = np.random.default_rng(42)
        rows = []
        for day in range(1, 5):
            for index in range(400):
                market, s, s2 = rng.uniform(.2, .8, 3)
                rows.append({"day": f"2027-01-{day:02d}", "key": (day, index),
                             "stat": ev.STATS[index % 4], "price": 1 / market,
                             "s": s, "s2": s2, "y": int(rng.random() < (market + s2) / 2),
                             "baseline": .6})
        first, failures = ev.walk_forward(rows, start="2027-01-03")
        self.assertEqual(failures, [])
        later_changed = [dict(r, y=1-r["y"]) if r["day"] == "2027-01-04" else r for r in rows]
        second, _ = ev.walk_forward(later_changed, start="2027-01-03")
        self.assertEqual([r for r in first if r["day"] == "2027-01-03"],
                         [r for r in second if r["day"] == "2027-01-03"])


if __name__ == "__main__":
    unittest.main()
