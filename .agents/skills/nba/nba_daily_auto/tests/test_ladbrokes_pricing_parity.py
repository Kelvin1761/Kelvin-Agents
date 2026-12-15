"""Compare the moved Ladbrokes parser with its frozen legacy implementation."""
import importlib.util
import sys
from pathlib import Path

import pytest

NBA_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(NBA_ROOT))

from nba_engine.slips import pricing
from nba_daily_auto import nba_ladbrokes


@pytest.fixture(scope='module')
def old():
    path = Path(__file__).resolve().parents[5] / 'docs/experiments/patches/nba_slips/legacy_ladbrokes_pricing.py'
    spec = importlib.util.spec_from_file_location('old_ladbrokes_parity', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def same(old_fn, new_fn, *args, **kwargs):
    def result(fn):
        try:
            return ('value', fn(*args, **kwargs))
        except Exception as exc:
            return ('error', type(exc), str(exc))
    def compare(actual, expected):
        if isinstance(expected, dict):
            assert actual.keys() == expected.keys()
            for key in expected:
                compare(actual[key], expected[key])
        elif isinstance(expected, (tuple, list)):
            assert len(actual) == len(expected)
            for a, e in zip(actual, expected):
                compare(a, e)
        elif isinstance(expected, float):
            assert actual == pytest.approx(expected, rel=0, abs=1e-12)
        else:
            assert actual == expected
    compare(result(new_fn), result(old_fn))


@pytest.mark.parametrize('value', [
    {'odds': {'numerator': 3, 'denominator': 2}}, {},
    {'odds': {'numerator': 0, 'denominator': 1}},
    {'odds': {'numerator': 1, 'denominator': 0}},
    {'odds': {'numerator': None, 'denominator': 1}},
])
def test_decimal(old, value):
    same(old._decimal, pricing._decimal, value)


def test_card(old):
    card = {'markets': {
        'm': {'id': 'm', 'name': 'To Score 20+ Points'},
        'u': {'id': 'u', 'name': 'Player Threes O/U - A Player', 'handicap': 2.5},
        'x': {'id': 'x', 'name': 'withdrawn'},
    }, 'entrants': {
        '1': {'id': '1', 'market_id': 'm', 'name': 'A Player (Team)'},
        '2': {'id': '2', 'market_id': 'u', 'name': 'Over'},
        '3': {'id': '3', 'market_id': 'u', 'name': 'Under'},
    }, 'prices': {
        '1:0': {'odds': {'numerator': 3, 'denominator': 2}},
        '2:0': {'odds': {'numerator': 1, 'denominator': 1}},
        '3:0': {'odds': {'numerator': 1, 'denominator': 0}},
    }}
    for value in (card, {}, {'markets': {'bad': {'name': 'To Score 20+ Points'}}}):
        same(old.parse_event_card, pricing.parse_event_card, value)


@pytest.mark.parametrize('data', [
    {'prices': [{'event_id': 'e', 'odds': {'numerator': 3, 'denominator': 2}}]},
    {'prices': []}, {'prices': [{'event_id': 'other'}]},
    {'prices': [{'event_id': 'e', 'odds': {'numerator': 1, 'denominator': 0}}]},
])
def test_combination_quote(old, data):
    def get(url, timeout):
        assert 'BatchGetSGMPrices' in url and timeout == 20
        return data
    for combos in ([], [[{'market_id': 'm', 'entrant_id': 'x'}], []]):
        same(old.quote_sgm, pricing.quote_sgm, 'e', combos, get=get)


def test_combination_failure(old):
    def get(url, timeout):
        raise OSError('unavailable')
    same(old.quote_sgm, pricing.quote_sgm, 'e', [[]], get=get)


def test_legacy_module_patches_affect_quotes_and_cards(monkeypatch):
    monkeypatch.setattr(nba_ladbrokes, 'BASE', 'https://example.test/')
    monkeypatch.setattr(nba_ladbrokes, 'STATS', {'Points': 'patched_points'})
    monkeypatch.setattr(nba_ladbrokes, '_decimal', lambda value: 9.5)
    urls = []
    def get(url, timeout):
        urls.append(url)
        return {'prices': [{'event_id': 'e'}]}
    assert nba_ladbrokes.quote_sgm('e', [[]], get=get) == [9.5]
    assert urls[0].startswith('https://example.test/sport-v2/BatchGetSGMPrices?')
    card = {'markets': {'m': {'id': 'm', 'name': 'To Score 20+ Points'}},
            'entrants': {'1': {'id': '1', 'market_id': 'm', 'name': 'Player'}},
            'prices': {'1:0': {}}}
    assert nba_ladbrokes.parse_event_card(card)['milestones']['patched_points']['Player']['20']['price'] == 9.5


def test_explicit_none_base_is_not_replaced_by_default():
    import pytest
    from nba_engine.slips import pricing
    with pytest.raises(TypeError):
        pricing.quote_sgm('E1', [[('a', 1)]], get=lambda *a, **k: [], base=None)
