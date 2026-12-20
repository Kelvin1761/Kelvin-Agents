import pytest

from nba_engine.model import nb_dispersion, nb_median, nb_tail


def test_sharpe_sidecar_projection():
    # 2026-12-21 WAS_BKN: rounded sidecar means and M3 ratio.
    assert nb_median(9.96, 'PTS') == 9
    assert nb_tail(10, 9.96, nb_dispersion(9.96, 'PTS')) == pytest.approx(0.4743, abs=0.005)
    adjusted = 9.96 * 0.9919
    assert nb_median(adjusted, 'PTS') == 9
    assert nb_tail(10, adjusted, nb_dispersion(adjusted, 'PTS')) == pytest.approx(0.4681, abs=0.005)


def test_median_boundaries_and_validation():
    for stat in ('PTS', 'REB', 'AST', 'FG3M'):
        for mu in (0, 0.05, 1, 10, 40):
            median = nb_median(mu, stat)
            k = nb_dispersion(mu, stat)
            assert nb_tail(median + 1, mu, k) <= 0.5
            assert median == 0 or nb_tail(median, mu, k) > 0.5
    with pytest.raises(ValueError):
        nb_median(float('nan'), 'PTS')
