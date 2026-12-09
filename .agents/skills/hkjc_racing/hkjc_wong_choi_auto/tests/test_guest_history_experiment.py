import sys
import importlib.util
from pathlib import Path
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from hkjc_racing_engine.features.jockey import guest_history_rating  # noqa: E402


def test_replay_rejects_cutoff_before_opening(tmp_path):
    repo = Path(__file__).resolve().parents[5]
    spec = importlib.util.spec_from_file_location(
        'guest_replay_dev', repo / 'docs/experiments/patches/hkjc_guest_history/replay_dev.py')
    replay = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(replay)
    meeting = tmp_path / '2024-08-01_ShaTin'
    meeting.mkdir()
    with pytest.raises(ValueError, match='outside authorised'):
        replay.sample_hash([meeting])


def test_future_same_day_cross_season_and_alias():
    rows = {'甲': [
        {'date': '2019-09-01', 'jockey': '甲', 'pos': 1},
        {'date': '2020-10-01', 'jockey': '甲', 'pos': 3},
    ], '乙': [{'date': '2021-01-01', 'jockey': '乙', 'pos': 5}]}
    expected = guest_history_rating('騎師甲', '2021-09-01', rows)
    assert expected == guest_history_rating('甲', '2021-09-01', rows)
    assert '2仗' in expected[1]
    rows['甲'] += [{'date': d, 'jockey': '甲', 'pos': 1} for d in ('2021-09-01', '2022-01-01')]
    assert guest_history_rating('甲', '2021-09-01', rows) == expected
    assert guest_history_rating('丙', '2021-09-01', rows)[0] == 60


def test_recent_threshold_uses_shared_classifier():
    rows = {'甲': [{'date': '2021-08-01', 'jockey': '甲', 'pos': 1} for _ in range(30)]}
    assert guest_history_rating('甲', '2021-09-01', rows) is None


def test_flagged_scorer_ignores_appended_results(monkeypatch):
    from hkjc_racing_engine import guest_jockey
    from hkjc_racing_engine.features.jockey import JockeyScorer
    monkeypatch.setenv('WC_HKJC_GUEST_HISTORY', '1')
    rows = {'甲': [{'date': '2020-09-01', 'jockey': '甲', 'pos': 1}],
            '乙': [{'date': '2020-09-01', 'jockey': '乙', 'pos': 4}]}
    monkeypatch.setattr(guest_jockey, 'load_results', lambda day: rows)
    scorer = JockeyScorer({'jockey': '甲'}, {'race_date': '2021-09-01'})
    before = scorer.compute()
    rows['甲'].append({'date': '2022-01-01', 'jockey': '甲', 'pos': 1})
    assert scorer.compute() == before
