"""Synthetic HK clock binding tests."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
import sys

import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from services import ticket_display as display


@pytest.mark.parametrize('delta', [-60, 60])
def test_hk_changed_start_discards_quote_but_keeps_current_model(monkeypatch, delta):
    start = datetime(2026, 12, 20, 8, tzinfo=timezone.utc)
    calls = []
    def preview(dist, **kwargs):
        calls.append(kwargs)
        return {'pools': {'Trifecta': {'method': 'roving_two'}}}
    monkeypatch.setitem(sys.modules, 'ticket_preview', SimpleNamespace(preview=preview))
    monkeypatch.setattr(display, '_hk_quotes', lambda *_: ({'Q': [{'odds': 12}]},
                        start + timedelta(seconds=delta), start-timedelta(minutes=20), True))
    race = {'race_number': 1, 'exotic_shadow': {'old': True}}
    result = display._attach_prices(race, {}, {}, start, 'hkjc', {'present': True},
                                    model_time=start-timedelta(minutes=10), hk_ranked=[1, 2, 3, 4, 5])
    assert result['notice'] == 'changed'
    assert 'exotic_shadow' not in race
    assert calls == [{'quotes': {}, 'start': start, 'sealed': None, 'fixed': False,
                      'hk_ranked': [1, 2, 3, 4, 5]}]


def test_hk_matching_start_preserves_verified_quote(monkeypatch):
    start = datetime(2026, 12, 20, 8, tzinfo=timezone.utc)
    quotes = {'Q': [{'odds': 12}]}
    calls = []
    def preview(dist, **kwargs):
        calls.append(kwargs)
        return {'pools': {'Trifecta': {'method': 'roving_two'}}}
    monkeypatch.setitem(sys.modules, 'ticket_preview', SimpleNamespace(preview=preview))
    monkeypatch.setattr(display, '_hk_quotes', lambda *_: (quotes, start,
                        start-timedelta(minutes=20), True))
    race = {'race_number': 1, 'exotic_shadow': {'valid': True}}
    display._attach_prices(race, {}, {}, start, 'hkjc', {'present': True},
                           model_time=start-timedelta(minutes=10), hk_ranked=[1, 2, 3, 4, 5])
    assert calls[0]['quotes'] == quotes and calls[0]['start'] == start
    assert race['exotic_shadow'] == {'valid': True}
