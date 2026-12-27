import importlib.util
import json
from pathlib import Path

REPO = Path(__file__).resolve().parents[5]


def module():
    spec = importlib.util.spec_from_file_location('sc_test', REPO / 'docs/experiments/patches/nba_sgm_c/evaluate.py')
    obj = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(obj)
    return obj


def fixture_games(dirs, day, ledger):
    result = []
    for directory in dirs:
        for side in directory.glob('_prediction_snapshots/*/Game_*_Full_Analysis.market_legs.json'):
            manifest = json.loads((side.parent / 'manifest.json').read_text())
            tag = side.name.split('_Full')[0].replace('Game_', '', 1)
            result.append((tag, Path(str(side)[:-len('.market_legs.json')]), side.parent / f'Sportsbet_Odds_{tag}.json', manifest['created_at']))
    return result


def test_window_and_empty_arm(tmp_path, monkeypatch):
    ev = module()
    monkeypatch.setattr(ev, 'CHECKPOINT', {'days': 2, 'bets': 2})
    row = {'pnl': 1, 'win': True, 'leg_hits': 2, 'leg_n': 2}
    monkeypatch.setattr(ev.helpers.model, 'probability_model_id', lambda: 'v')
    row['version'] = 'v'
    day = {'versions': {'v'}, 'live': [row], 'shadow': [], 'attempts': {'live': [], 'shadow': []}}
    days = [dict(day, day=f'2026-11-{i:02d}') for i in range(1, 4)]
    assert ev.progress(days)['days'] == 2
    result = ev.evaluate(out_dir=tmp_path, days=days)['SC']
    assert result['verdict'] == 'insufficient' and result['n_bets'] == 2
    assert ev.evaluate(out_dir=tmp_path, days=[], version='v')['SC'] == result


def test_production_start_settlement_and_void(tmp_path, monkeypatch):
    ev = module()
    monkeypatch.setattr(ev.helpers, 'production_games', fixture_games)
    monkeypatch.setattr(ev, '_review_price', lambda candidate, odds: (candidate['odds'], 'current'))
    root, ledger = tmp_path / 'analysis', tmp_path / 'ledger'
    ledger.mkdir()
    legs = [{'player': p, 'market': 'pts', 'line': 10, 'price': 1.5} for p in ('A', 'B')]
    candidate = {'legs': legs, 'odds': 2.5, 'sgm_quote': {'captured_at': '2026-11-28T22:00:00+00:00'}}
    for day, rule in [('2026-11-28', 'old'), ('2026-11-29', ev.RULE)]:
        snap = root / f'{day} NBA Analysis' / '_prediction_snapshots' / 'prod'
        snap.mkdir(parents=True)
        (snap / 'manifest.json').write_text(json.dumps({'snapshot_role': 'production', 'target_date': day, 'completeness': 'complete', 'created_at': '2026-11-28T23:00:00+00:00'}))
        (snap / 'Game_X_Full_Analysis.market_legs.json').write_text(json.dumps({'sgm_rule': rule, 'review_candidates': [candidate], 'selection_diagnostics': {'research_shadow': candidate}}))
        (snap / 'Sportsbet_Odds_X.json').write_text('{}')
    rows = [{'row_type': 'settlement', 'target_date': '2026-11-29', 'game_tag': 'X', **leg, 'outcome': outcome, 'actual': 11, 'settled_at': '2026-11-29T00:00:00+00:00', 'results_sha256': 'a'*64} for leg, outcome in zip(legs, ('hit', 'void'))]
    (ledger / '2026-11-29.jsonl').write_text(''.join(json.dumps(r)+'\n' for r in rows))
    details = {}
    days = ev.load(ledger, root, diagnostics=details)
    assert details['start'] == '2026-11-29' and len(days) == 1
    assert not days[0]['live'] and not days[0]['shadow']
    rows[1]['outcome'] = 'miss'
    (ledger / '2026-11-29.jsonl').write_text(''.join(json.dumps(r)+'\n' for r in rows))
    days = ev.load(ledger, root)
    assert days[0]['live'][0]['pnl'] == -1 and days[0]['shadow'][0]['pnl'] == -1


def test_pending_day_stops_window_and_void_after_grace(tmp_path, monkeypatch):
    from datetime import datetime, timedelta
    ev = module()
    monkeypatch.setattr(ev.helpers, 'production_games', fixture_games)
    monkeypatch.setattr(ev, '_review_price', lambda candidate, odds: (2.5, 'current'))
    root, ledger = tmp_path / 'analysis', tmp_path / 'ledger'
    ledger.mkdir()
    day = (datetime.now(ev.helpers.SYDNEY).date() - timedelta(days=1)).isoformat()  # grace is Sydney days, not host days
    snap = root / f'{day} NBA Analysis' / '_prediction_snapshots' / 'prod'
    snap.mkdir(parents=True)
    (snap / 'manifest.json').write_text(json.dumps({'snapshot_role': 'production', 'target_date': day, 'completeness': 'partial', 'created_at': day + 'T23:00:00+00:00'}))
    candidate = {'legs': [{'player': p, 'market': 'Player PTS', 'category': 'PTS', 'line': 10, 'price': 1.5} for p in ('A', 'B')], 'sgm_quote': {'captured_at': day + 'T22:00:00+00:00'}}
    (snap / 'Game_X_Full_Analysis.market_legs.json').write_text(json.dumps({'sgm_rule': ev.RULE, 'review_candidates': [candidate], 'selection_diagnostics': {'research_shadow': candidate}}))
    (snap / 'Sportsbet_Odds_X.json').write_text('{}')
    details = {}
    assert ev.load(ledger, root, diagnostics=details) == [] and details['pending'] == [day]
    monkeypatch.setattr(ev, 'GRACE', 0)
    details = {}
    days = ev.load(ledger, root, diagnostics=details)
    assert len(days) == 1 and not days[0]['live'] and details['skipped']


def test_lost_pending_and_late_settlement_stays_excluded(tmp_path, monkeypatch):
    from datetime import date, timedelta
    ev = module()
    monkeypatch.setattr(ev.helpers, 'production_games', fixture_games)
    monkeypatch.setattr(ev, '_review_price', lambda *args: (2.5, 'current'))
    day = (date.today() - timedelta(days=5)).isoformat()
    root, ledger = tmp_path / 'analysis', tmp_path / 'ledger'
    ledger.mkdir()
    snap = root / f'{day} NBA Analysis' / '_prediction_snapshots' / 'prod'
    snap.mkdir(parents=True)
    (snap / 'manifest.json').write_text(json.dumps({'snapshot_role': 'production', 'created_at': day + 'T20:00:00+00:00'}))
    legs = [{'player': p, 'market': 'pts', 'line': 10, 'price': 1.5} for p in ('A', 'B')]
    candidate = {'legs': legs, 'sgm_quote': {'captured_at': day + 'T19:00:00+00:00'}}
    (snap / 'Game_X_Full_Analysis.market_legs.json').write_text(json.dumps({'sgm_rule': ev.RULE, 'review_candidates': [candidate]}))
    (snap / 'Sportsbet_Odds_X.json').write_text('{}')
    def row(leg, outcome, settled):
        return {'row_type': 'settlement', 'target_date': day, 'game_tag': 'X', **leg, 'outcome': outcome,
                'actual': 9 if outcome == 'miss' else 11, 'settled_at': settled, 'results_sha256': 'a'*64}
    path = ledger / f'{day}.jsonl'
    first = row(legs[0], 'miss', day + 'T23:00:00+00:00')
    path.write_text(json.dumps(first) + '\n')
    assert ev.load(ledger, root)[0]['live'] == []
    first['outcome'], first['actual'] = 'hit', 11
    late = (date.fromisoformat(day) + timedelta(days=4)).isoformat() + 'T00:00:00+00:00'
    path.write_text(json.dumps(first) + '\n' + json.dumps(row(legs[1], 'hit', late)) + '\n')
    assert ev.load(ledger, root)[0]['live'] == []


def test_force_cannot_overwrite_default_frozen_result(tmp_path, monkeypatch):
    import pytest
    ev = module()
    monkeypatch.setattr(ev, 'REPORTS', tmp_path)
    monkeypatch.setattr(ev.helpers, 'REPORTS', tmp_path)
    path = tmp_path / f'{ev.EXPERIMENT}-SC-result.json'
    path.write_text('{}')
    assert ev.evaluate(days=[])['SC']['status'] == 'not_ready'
    assert path.read_text() == '{}'
    assert ev.evaluate(force=True, days=[])['SC']['status'] == 'not_ready'


def test_lost_then_pending_then_void_never_counts(tmp_path, monkeypatch):
    from datetime import datetime, timedelta, timezone
    ev = module()
    monkeypatch.setattr(ev.helpers, 'production_games', fixture_games)
    monkeypatch.setattr(ev, '_review_price', lambda *args: (2.5, 'current'))
    day = datetime.now(ev.helpers.SYDNEY).date().isoformat()
    # settled_at must be in the past at any wall-clock time: _verified_settlement rejects future rows, so a fixed
    # f'{day}T01:00Z' (= 12:00 AEDT / 11:00 AEST) failed every Sydney morning. Still inside the grace window.
    settled_at = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
    root, ledger = tmp_path / 'analysis', tmp_path / 'ledger'
    ledger.mkdir()
    snap = root / f'{day} NBA Analysis' / '_prediction_snapshots' / 'prod'
    snap.mkdir(parents=True)
    (snap / 'manifest.json').write_text(json.dumps({'snapshot_role': 'production', 'created_at': day + 'T20:00:00+00:00'}))
    legs = [{'player': p, 'market': 'pts', 'line': 10, 'price': 1.5} for p in ('A', 'B')]
    candidate = {'legs': legs, 'sgm_quote': {'captured_at': day + 'T19:00:00+00:00'}}
    (snap / 'Game_X_Full_Analysis.market_legs.json').write_text(json.dumps({'sgm_rule': ev.RULE, 'review_candidates': [candidate]}))
    (snap / 'Sportsbet_Odds_X.json').write_text('{}')
    def row(leg, outcome):
        return {'row_type': 'settlement', 'target_date': day, 'game_tag': 'X', **leg, 'outcome': outcome, 'actual': 9, 'settled_at': settled_at, 'results_sha256': 'a'*64}
    path = ledger / f'{day}.jsonl'
    path.write_text(json.dumps(row(legs[0], 'miss')) + '\n')
    details = {}
    assert ev.load(ledger, root, diagnostics=details) == [] and details['pending'] == [day]
    path.write_text(''.join(json.dumps(row(leg, outcome)) + '\n' for leg, outcome in zip(legs, ('miss', 'void'))))
    assert ev.load(ledger, root)[0]['live'] == []


def test_sr_counts_and_judges_only_bet_days(monkeypatch):
    path = REPO / 'docs/experiments/patches/nba_sgm_return/evaluate.py'
    spec = importlib.util.spec_from_file_location('sr_test', path)
    ev = importlib.util.module_from_spec(spec); spec.loader.exec_module(ev)
    monkeypatch.setattr(ev, 'CHECKPOINT', {'days': 2, 'bets': 2})
    days = [{'live': []}, {'live': [{'pnl': 1, 'win': True}]}, {'live': []},
            {'live': [{'pnl': -1, 'win': False}]}, {'live': [{'pnl': 9, 'win': True}]}]
    assert ev.progress(days)['days'] == 2 and ev.progress(days)['bets'] == 2
    result = ev.judge(days)
    assert result['days'] == 2 and result['n_bets'] == 2 and result['roi'] == 0


def test_mixed_model_slip_is_an_anomaly_and_versions_count_apart(tmp_path, monkeypatch):
    ev = module()
    monkeypatch.setattr(ev.helpers, 'production_games', fixture_games)
    monkeypatch.setattr(ev, '_review_price', lambda *args: (2.5, 'current'))
    root, ledger = tmp_path / 'analysis', tmp_path / 'ledger'
    ledger.mkdir()
    ids = {'2026-12-02': ('nba_engine:ms2:a', 'nba_engine:ms2:a'), '2026-12-04': ('nba_engine:ms2m2:b', 'nba_engine:ms:z'),
           '2026-12-05': ('nba_engine:ms2m2:b', 'nba_engine:ms2m3:c')}
    for day, pair in ids.items():
        snap = root / f'{day} NBA Analysis' / '_prediction_snapshots' / 'prod'
        snap.mkdir(parents=True)
        (snap / 'manifest.json').write_text(json.dumps({'snapshot_role': 'production', 'created_at': day + 'T00:00:00+00:00'}))
        legs = [{'player': p, 'market': 'pts', 'line': 10, 'price': 1.5} for p in 'AB']
        candidate = {'legs': legs, 'sgm_quote': {'captured_at': day + 'T00:00:00+00:00'}}
        (snap / 'Game_X_Full_Analysis.market_legs.json').write_text(json.dumps({'sgm_rule': ev.RULE, 'review_candidates': [candidate],
            'legs': [{**leg, 'side': 'over', 'probability_model_id': i} for leg, i in zip(legs, pair)]}))
        (snap / 'Sportsbet_Odds_X.json').write_text('{}')
        (ledger / f'{day}.jsonl').write_text(''.join(json.dumps({'row_type': 'settlement', 'target_date': day, 'game_tag': 'X', **leg, 'outcome': 'hit',
            'actual': 11, 'settled_at': day + 'T01:00:00+00:00', 'results_sha256': 'a' * 64}) + '\n' for leg in legs))
    state = ev.status(ledger, root)['SC']
    assert {v.split(':')[1]: s['bets'] for v, s in state['versions'].items()} == {'ms2': 1, 'ms2m2': 1, 'ms2m3': 0}
    assert [(a['day'], a['model_ids']) for a in state['anomalies']] == [('2026-12-05', sorted(ids['2026-12-05']))]
    assert len([r for d in ev.load(ledger, root) for r in d['live']]) == 3   # SR／SGM_AV 照讀全部


def test_sc_segment_counts_version_days_without_qualified_bets():
    ev = module()
    version = 'nba_engine:ms2m2:old'
    days = [{'day': '2026-12-01', 'versions': {version}, 'live': [{'version': version}], 'shadow': [], 'attempts': {'live': [], 'shadow': []}},
            {'day': '2026-12-02', 'versions': {version}, 'live': [], 'shadow': [], 'attempts': {'live': [], 'shadow': []}}]
    segment = dict(ev.split(days))[version]
    assert [d['day'] for d in segment] == ['2026-12-01', '2026-12-02']


def test_explicit_version_does_not_return_legacy_frozen_result(tmp_path):
    ev = module()
    legacy = tmp_path / f'{ev.EXPERIMENT}-SC-result.json'
    legacy.write_text(json.dumps({'verdict': 'old'}))
    result = ev.evaluate(out_dir=tmp_path, days=[], version='nba_engine:ms2m3:new')['SC']
    assert result['status'] == 'not_ready'
    assert json.loads(legacy.read_text()) == {'verdict': 'old'}
