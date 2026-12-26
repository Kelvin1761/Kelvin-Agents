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


def _hk_race(tmp_path, blended):
    import hashlib
    import json
    mp = display._mp()
    traces = {'model_blend_delta': 0.0, 'model_blend_p': .3} if blended else {}
    horses = {str(n): {'horse_name': f'H{n}', 'python_auto': {'scoring_contract_id': mp.model_id('hkjc'), 'rank': n,
              'ability_score': 70 - n, 'ability_score_raw': 70 - n, **traces}} for n in range(1, 9)}
    raw = json.dumps({'horses': horses, **({'python_auto_model_blend': {'applied': True}} if blended else {})}).encode()
    (tmp_path / 'Race_1_Logic.json').write_bytes(raw)
    manifest = {'immutable_prediction_snapshot': True, 'created_at': '2026-12-26T01:00:00+00:00',
                'files': [{'name': 'Race_1_Logic.json', 'sha256': hashlib.sha256(raw).hexdigest()}]}
    field = {n: {'horse_name': f'H{n}', 'ability_score': 70 - n, 'rank': n} for n in range(1, 9)}
    return {'race_number': 1}, field, (tmp_path, manifest)


def test_blended_race_never_borrows_the_engine_calibration(tmp_path, monkeypatch):
    mp = display._mp()
    engine = {'status': 'ok', 'model_id': mp.model_id('hkjc'), 'fit_until': '2026-12-20', 'n_days': 21,
              'a': 0., 'alpha': .08, 'gamma': 1., 'beta_win': .08}
    fit = {'model_id': engine['model_id'], 'fit_until': '2026-12-20', 'lambda2': 1., 'lambda3': 1.}
    start = datetime(2026, 12, 26, 5, tzinfo=timezone.utc)
    monkeypatch.setattr(display, 'calibration_days', lambda mid: 1 if mid == mp.blended_model_id() else 21)
    calibrations = {engine['model_id']: engine}
    race, field, snap = _hk_race(tmp_path, blended=False)
    display._hk_dist(race, field, snap, '2026-12-26', start, calibrations, fit)
    assert field[1]['model_probability']['model_id'] == engine['model_id']
    race, field, snap = _hk_race(tmp_path, blended=True)
    with pytest.raises(display.UncalibratedModel) as caught:
        display._hk_dist(race, field, snap, '2026-12-26', start, calibrations, fit)
    assert (caught.value.days, caught.value.needed) == (1, 20)
    assert all('model_probability' not in h for h in field.values())


def test_card_says_insufficient_calibration(tmp_path, monkeypatch):
    monkeypatch.setattr(display, 'load_params', lambda *a, **k: None)
    monkeypatch.setattr(display, 'calibration_days', lambda mid: 1)
    _, field, snap = _hk_race(tmp_path, blended=True)
    start = datetime(2026, 12, 26, 5, tzinfo=timezone.utc)
    race = {'race_number': 1, 'start_time': int(start.timestamp()), 'exotic_shadow': {'old': True},
            'horses': [{'horse_number': n, 'model_probability': {'win': .5}, **h} for n, h in field.items()]}
    display.attach_tickets(SimpleNamespace(folder_paths={'K': '/x/2026-12-26_ShaTin'}),
                           {'region': 'hkjc', 'date': '2026-12-26'}, {'races_by_analyst': {'K': [race]}}, hk_snapshots={'K': snap})
    assert race['ticket_preview'] == {'unavailable': True, 'notice': 'insufficient_calibration',
                                      'calibration_days': 1, 'calibration_days_needed': 20}
    assert 'exotic_shadow' not in race and all('model_probability' not in h for h in race['horses'])


@pytest.mark.parametrize('marked', [False, True])
def test_seal_from_before_the_split_cannot_supply_the_calibration(tmp_path, monkeypatch, marked):
    mp = display._mp()
    monkeypatch.setattr(display, 'load_params', lambda *a, **k: None)     # 今次只剩封印入面嗰份
    monkeypatch.setattr(display, 'calibration_days', lambda mid: 1)
    params = {'status': 'ok', 'model_id': mp.model_id('hkjc'), 'fit_until': '2026-12-20', 'n_days': 21,
              'a': 0., 'alpha': .08, 'gamma': 1., 'beta_win': .08,
              **({'calibration': mp.SPLIT_CALIBRATION} if marked else {})}
    doc = {'meeting': '2026-12-26_ShaTin', 'params': params,
           'fit': {'model_id': params['model_id'], 'fit_until': '2026-12-20', 'lambda2': 1., 'lambda3': 1.}}
    _, field, snap = _hk_race(tmp_path, blended=False)
    start = datetime(2026, 12, 26, 5, tzinfo=timezone.utc)
    race = {'race_number': 1, 'start_time': int(start.timestamp()),
            'horses': [{'horse_number': n, **h} for n, h in field.items()]}
    display.attach_tickets(SimpleNamespace(folder_paths={'K': '/x/2026-12-26_ShaTin'}),
                           {'region': 'hkjc', 'date': '2026-12-26'}, {'races_by_analyst': {'K': [race]}},
                           hk_doc=doc, hk_snapshots={'K': snap})
    assert all(('model_probability' in h) is marked for h in race['horses'])
