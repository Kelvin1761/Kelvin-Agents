import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from hkjc_racing_engine.features.speed import SpeedScorer
from hkjc_racing_engine import foreign_scored


def test_distance_opt_in_requires_current_distance_count(monkeypatch):
    def route(text):
        s = SpeedScorer({'_data': {'best_distance': text}}, {'distance': '1200m'})
        s.compute()
        return s.route_fit

    monkeypatch.delenv('WC_HKJC_FIX_SAMEDIST', raising=False)
    assert route('1200m | 今仗 1200m = 未跑過')[0] == 1.5
    monkeypatch.setenv('WC_HKJC_FIX_SAMEDIST', '1')
    assert route('1200m | 今仗 1200m = 未跑過')[0] == -1.5
    assert route('1400m | 今仗 1200m = 0場')[0] == -1.5
    assert route('1400m | 今仗 1200m = 2場')[0] == 1.5
    assert not route('1200m | 今仗 1200m = 同程適配')


def test_foreign_starts_opt_in_and_local_evidence(monkeypatch):
    h = {'hk_starts': 0, 'hk_starts_source': 'facts_hk_starts', '_data': {'total_starts': 10}}
    monkeypatch.delenv('WC_HKJC_FIX_FOREIGN_STARTS', raising=False)
    assert foreign_scored.hk_starts(h) == 10
    monkeypatch.setenv('WC_HKJC_FIX_FOREIGN_STARTS', '1')
    assert foreign_scored.hk_starts(h) == 0
    assert foreign_scored.hk_starts({'hk_starts': 2, 'hk_starts_source': 'facts_hk_starts', '_data': {'total_starts': 10}}) == 2
    assert foreign_scored.hk_starts({'hk_starts': 0, 'hk_starts_source': 'facts_hk_starts', 'last_6_finishes': '1/3', '_data': {'total_starts': 10}}) == 2
    assert foreign_scored.hk_starts({'hk_starts': 0, '_data': {'total_starts': 10}}) == 10
    assert foreign_scored.hk_starts({**h, 'career_tag': 'HISTORY_UNVERIFIED'}) == 10
    assert foreign_scored.hk_starts({'hk_starts': 0, '_data': {'hk_starts': 2, 'hk_starts_source': 'facts_hk_starts', 'total_starts': 10}}) == 2
    assert foreign_scored.hk_starts({'_data': {'total_starts': 10}}) == 10
