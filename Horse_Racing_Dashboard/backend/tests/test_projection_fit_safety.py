"""Synthetic regressions for missing calibration and unverified prices."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from services import ticket_display as d


def test_missing_fit_preserves_only_matching_started_shadow(monkeypatch):
    start = datetime(2026, 12, 19, 3, tzinfo=timezone.utc)
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return start + timedelta(minutes=1)
    monkeypatch.setattr(d, 'datetime', Clock)
    monkeypatch.setattr(d, '_mp', lambda: SimpleNamespace(model_id=lambda _: 'm'))
    monkeypatch.setattr(d, 'au_fit', lambda *args: None)
    monkeypatch.setattr(d, '_start', lambda *args: start)
    field = [{'horse_number': 1, 'horse_name': 'A'}, {'horse_number': 2, 'horse_name': 'B'}]
    shadow = {'status': 'ok', 'runners': [{'no': 1, 'name': 'A'}, {'no': 2, 'name': 'B'}],
              'race_start': start.isoformat(), 'sealed_at': (start - timedelta(minutes=1)).isoformat()}
    race = {'horses': field, 'au_exotic_shadow': shadow, 'ticket_preview': {'historical': True}}
    meeting = SimpleNamespace(folder_paths={'a': '/synthetic'})
    data = {'races_by_analyst': {'a': [race]}}
    d.attach_tickets(meeting, {'region': 'au', 'date': '2026-12-19'}, data)
    assert race['au_exotic_shadow'] == shadow
    assert race['ticket_preview'] == {'unavailable': True, 'notice': 'archived'}
    race['horses'][0]['horse_name'] = 'Replacement'
    d.attach_tickets(meeting, {'region': 'au', 'date': '2026-12-19'}, data)
    assert 'au_exotic_shadow' not in race
    assert race['ticket_preview']['unavailable'] is True


def test_unverified_q_never_contributes_ev():
    now = datetime(2026, 12, 19, 3, tzinfo=timezone.utc)
    start = now + timedelta(minutes=10)
    shadow = {'status': 'ok', 'runners': [{'no': 1, 'name': 'A'}, {'no': 2, 'name': 'B'}],
              'race_start': start.isoformat(), 'sealed_at': now.isoformat(),
              'Q': [{'combo': [1, 2], 'price': 3, 'price_captured_at': now.isoformat()}]}
    race = {'race_number': 1, 'au_exotic_shadow': shadow}
    field = {1: {'horse_name': 'A'}, 2: {'horse_name': 'B'}}
    dist = {'Q': {(1, 2): .5}, 'QP': {(1, 2): .6}, 'Trifecta': {}}
    output = d._attach_prices(race, field, dist, start, 'au', None, now=now)
    assert 'ev' not in output['pools']['Q']['rows'][0]
