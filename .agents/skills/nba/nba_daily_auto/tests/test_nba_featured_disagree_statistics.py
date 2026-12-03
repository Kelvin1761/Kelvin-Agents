"""Tests for the frozen featured-disagreement bootstrap and Holm family."""
import importlib.util
from pathlib import Path

path = Path(__file__).resolve().parents[5] / 'docs/experiments/patches/nba_featured_disagree/statistics.py'
spec = importlib.util.spec_from_file_location('featured_disagree_statistics', path)
stats = importlib.util.module_from_spec(spec)
spec.loader.exec_module(stats)


def test_day_cluster_bootstrap_is_deterministic_and_handles_empty():
    rows = [{'day': '2026-12-03', 'pnl': -1}, {'day': '2026-12-03', 'pnl': 1},
            {'day': '2026-12-04', 'pnl': -1}]
    first = stats.cluster_roi(rows)
    assert first == stats.cluster_roi(rows)
    assert first['n'] == 3 and first['roi'] == -1 / 3
    assert stats.cluster_roi([])['ci95'] == [None, None]


def test_holm_keeps_four_member_family_when_arms_unavailable():
    result = stats.holm({'DS': .01, 'AV_H1': .02})
    assert result == {'DS': .04, 'AV_H1': .06, 'AV_H3': 1, 'AV_H4': 1}
