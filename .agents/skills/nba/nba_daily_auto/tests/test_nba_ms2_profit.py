import importlib.util
import json
from pathlib import Path

REPO = Path(__file__).resolve().parents[5]

def module(name, path):
    spec = importlib.util.spec_from_file_location(name, REPO / path)
    obj = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(obj)
    return obj


def fixture_games(dirs, day, ledger):
    games = {}
    for directory in dirs:
        for side in directory.glob('_prediction_snapshots/*/Game_*_Full_Analysis.market_legs.json'):
            manifest = json.loads((side.parent / 'manifest.json').read_text())
            if manifest.get('snapshot_role') != 'production':
                continue
            tag = side.name.split('_Full')[0].replace('Game_', '', 1)
            row = (tag, Path(str(side)[:-len('.market_legs.json')]), side.parent / f'Sportsbet_Odds_{tag}.json', manifest['created_at'])
            if tag not in games or row[3] < games[tag][3]:
                games[tag] = row
    return list(games.values())


def test_profit_and_legacy_fixture(tmp_path, monkeypatch):
    ev = module('mp_test', 'docs/experiments/patches/nba_ms2_profit/evaluate.py')
    monkeypatch.setattr(ev, 'production_games', fixture_games)
    monkeypatch.setattr(ev.model, 'probability_model_id', lambda: 'nba_engine:ms2:a')
    f = module('featured_test', 'docs/experiments/patches/nba_featured/evaluate.py')
    root, ledger = tmp_path / 'analysis', tmp_path / 'ledger'
    ledger.mkdir()
    for day, prev in [('2026-11-28', '20261127'), ('2026-11-29', '20261128')]:
        snap = root / f'{day} NBA Analysis' / '_prediction_snapshots' / f'{prev}-210000'
        snap.mkdir(parents=True)
        (snap / 'manifest.json').write_text(json.dumps({'snapshot_role': 'production', 'target_date': day, 'completeness': 'complete', 'created_at': day + 'T00:00:00+00:00'}))
        pick = {'player': 'A', 'market': 'pts', 'milestone_line': 10, 'ou_line': 9.5, 'side': 'over', 'price': 2.0, 'edge': .2}
        leg = {'player': 'A', 'market': 'pts', 'line': 10, 'availability': 'ok', 'p_final': .7, 'p_legacy': .7, 'probability_model_id': 'nba_engine:ms2:a'}
        (snap / 'Game_X_Full_Analysis.market_legs.json').write_text(json.dumps({'legs': [leg], 'featured_legacy': [pick]}))
        (snap / 'Sportsbet_Odds_X.json').write_text(json.dumps({'player_props_two_way': {'points': {'A': {'9.5': {'over': 2, 'under': 2}}}}}))
        (ledger / f'{day}.jsonl').write_text(json.dumps({'row_type': 'settlement', 'target_date': day, 'game_tag': 'X', 'player': 'A', 'market': 'pts', 'line': 10, 'settled_at': '2026-11-29T01:00:00+00:00', 'y': 1, 'actual': 12, 'results_sha256': 'a'*64, 'outcome': 'hit'})+'\n')
    monkeypatch.setattr(ev, 'START', '2026-11-28')
    days = ev.load(ledger, root)
    assert ev.status(days=days)['MP']['ready'] is False
    monkeypatch.setattr(ev, 'CHECKPOINT', {'days': 2, 'bets': 2})
    result = ev.evaluate(ledger, root, tmp_path / 'out')['MP']
    assert result['verdict'] == 'no_difference'
    assert result['n_bets'] == 2
    monkeypatch.setattr(f, 'LEGACY_FROM', '2026-11-28')
    rows = f.legacy_records(ledger, root)
    assert len(rows) == 2 and all(r['state'] == 'won' for r in rows)


def test_snapshot_manifest_and_missing_legacy(tmp_path):
    ev = module('mp_snapshot_test', 'docs/experiments/patches/nba_ms2_profit/evaluate.py')
    day = '2026-11-29'
    folder = tmp_path / f'{day} NBA Analysis' / '_prediction_snapshots'
    for name, role, at in [('early_name', 'warmup', '01'), ('later_name', 'production', '02'),
                            ('first_production', 'production', '00')]:
        snap = folder / name
        snap.mkdir(parents=True)
        (snap / 'manifest.json').write_text(json.dumps({'target_date': day, 'snapshot_role': role,
            'completeness': 'complete', 'created_at': f'{day}T{at}:00:00+00:00'}))
        (snap / 'Game_X_Full_Analysis.market_legs.json').write_text(json.dumps({'legs': [{'p_final': .6}]}))
    assert ev.snapshot(folder.parent, day).name == 'first_production'
    state = ev.status(tmp_path / 'ledger', tmp_path)['MP']
    assert state['days'] == 0 and state['skipped'][0]['day'] == day


def test_partial_settlement_and_frozen_result(tmp_path, monkeypatch):
    ev = module('mp_partial_test', 'docs/experiments/patches/nba_ms2_profit/evaluate.py')
    monkeypatch.setattr(ev, 'production_games', fixture_games)
    monkeypatch.setattr(ev.model, 'probability_model_id', lambda: 'nba_engine:ms2:a')
    # 固定測試時鐘（12-03 時間炸彈：11-29 嘅 grace 期過咗就唔再 pending）；零 production 改動
    real = ev.datetime

    class FixedClock(real):
        @classmethod
        def now(cls, tz=None):
            fixed = real(2026, 11, 30, 12, 0, tzinfo=ev.SYDNEY)
            return fixed.astimezone(tz) if tz else fixed.replace(tzinfo=None)
    monkeypatch.setattr(ev, 'datetime', FixedClock)
    root, ledger = tmp_path / 'analysis', tmp_path / 'ledger'
    ledger.mkdir()
    for day in ('2026-11-29', '2026-11-30'):
        snap = root / f'{day} NBA Analysis' / '_prediction_snapshots' / 'production'
        snap.mkdir(parents=True)
        (snap / 'manifest.json').write_text(json.dumps({'target_date': day, 'snapshot_role': 'production',
            'completeness': 'complete', 'created_at': day + 'T00:00:00+00:00'}))
        leg = {'player': 'A', 'market': 'pts', 'line': 10, 'availability': 'ok', 'p_final': .7, 'p_legacy': .7, 'probability_model_id': 'nba_engine:ms2:a'}
        pick = {'player': 'A', 'market': 'pts', 'milestone_line': 10, 'ou_line': 9.5, 'side': 'over', 'price': 2., 'edge': .2}
        (snap / 'Game_X_Full_Analysis.market_legs.json').write_text(json.dumps({'legs': [leg], 'featured': [pick], 'featured_legacy': [pick]}))
        (snap / 'Sportsbet_Odds_X.json').write_text(json.dumps({'player_props_two_way': {'points': {'A': {'9.5': {'over': 2, 'under': 2}}}}}))
    row = {'row_type': 'settlement', 'target_date': day, 'game_tag': 'X', 'player': 'A', 'market': 'pts', 'line': 10, 'settled_at': '2026-11-29T01:00:00+00:00', 'y': 1, 'actual': 12, 'results_sha256': 'a'*64}
    (ledger / '2026-11-30.jsonl').write_text(json.dumps(row) + '\n')
    state = ev.status(ledger, root)['MP']
    assert state['days'] == 0 and state['pending'] == ['2026-11-29']
    monkeypatch.setattr(ev, 'CHECKPOINT', {'days': 1, 'bets': 1})
    row['target_date'] = '2026-11-29'
    (ledger / '2026-11-29.jsonl').write_text(json.dumps(row) + '\n')
    frozen = ev.evaluate(ledger, root, tmp_path / 'out')
    row['y'] = 0
    (ledger / '2026-11-29.jsonl').write_text(json.dumps(row) + '\n')
    assert ev.evaluate(ledger, root, tmp_path / 'out') == frozen
    assert ev.evaluate(ledger, root, tmp_path / 'out', force=True) != frozen


def test_roots_partial_and_legacy(tmp_path, monkeypatch):
    ev = module('mp_roots', 'docs/experiments/patches/nba_ms2_profit/evaluate.py')
    monkeypatch.setattr(ev, 'production_games', fixture_games)
    f = module('f_roots', 'docs/experiments/patches/nba_featured/evaluate.py')
    from services import nba_tracking
    a, b, ledger = tmp_path / 'runtime', tmp_path / 'archive', tmp_path / 'ledger'
    ledger.mkdir()
    day = '2026-11-29'
    snap = a / f'{day} NBA Analysis suffix' / '_prediction_snapshots' / 'partial'
    snap.mkdir(parents=True)
    (b / f'{day} NBA Analysis').mkdir(parents=True)
    later = b / f'{day} NBA Analysis' / '_prediction_snapshots' / 'complete'
    later.mkdir(parents=True)
    (later / 'manifest.json').write_text(json.dumps({'target_date': day, 'snapshot_role': 'production', 'completeness': 'complete', 'created_at': day + 'T01:00:00+00:00'}))
    (snap / 'manifest.json').write_text(json.dumps({'target_date': day, 'snapshot_role': 'production', 'completeness': 'partial', 'created_at': day + 'T00:00:00+00:00'}))
    pick = {'player': 'A', 'market': 'pts', 'milestone_line': 10, 'ou_line': 9.5, 'side': 'over', 'price': 2., 'edge': .2}
    leg = {'player': 'A', 'market': 'pts', 'line': 10, 'availability': 'ok', 'p_final': .7, 'p_legacy': .7, 'probability_model_id': 'nba_engine:ms2:a'}
    (snap / 'Game_X_Full_Analysis.market_legs.json').write_text(json.dumps({'legs': [leg], 'featured_legacy': [pick]}))
    (snap / 'Sportsbet_Odds_X.json').write_text(json.dumps({'player_props_two_way': {'points': {'A': {'9.5': {'over': 2, 'under': 2}}}}}))
    (ledger / f'{day}.jsonl').write_text(json.dumps({'row_type': 'settlement', 'target_date': day, 'game_tag': 'X', 'player': 'A', 'market': 'pts', 'line': 10, 'settled_at': '2026-11-29T01:00:00+00:00', 'y': 1, 'actual': 12, 'results_sha256': 'a'*64}) + '\n')
    monkeypatch.setattr(nba_tracking, '_tracking_roots', lambda repo: [a, b])
    assert ev.load(ledger, b)[0]['day'] == day
    assert len(f.legacy_records(ledger, b)) == 1
    assert ev.load(ledger, tmp_path / 'isolated') == []


def test_missing_snapshot_grace_empty_and_window(tmp_path, monkeypatch):
    from datetime import date, timedelta
    ev = module('mp_window', 'docs/experiments/patches/nba_ms2_profit/evaluate.py')
    monkeypatch.setattr(ev, 'production_games', fixture_games)
    today = date.today()
    recent = today.isoformat()
    old = (today - timedelta(days=5)).isoformat()
    monkeypatch.setattr(ev, 'START', old)
    (tmp_path / f'{old} NBA Analysis').mkdir()
    (tmp_path / f'{recent} NBA Analysis').mkdir()
    state = ev.status(tmp_path / 'ledger', tmp_path)['MP']
    assert state['skipped'] == [{'day': old, 'reason': 'missing production snapshot'}]
    assert state['pending'] == [recent]
    snap = tmp_path / f'{old} NBA Analysis' / '_prediction_snapshots' / 'one'
    snap.mkdir(parents=True)
    (snap / 'manifest.json').write_text(json.dumps({'target_date': old, 'snapshot_role': 'production', 'completeness': 'complete', 'created_at': old + 'T00:00:00+00:00'}))
    (snap / 'Game_X_Full_Analysis.market_legs.json').write_text(json.dumps({'legs': []}))
    (snap / 'Sportsbet_Odds_X.json').write_text('{}')
    assert ev.status(tmp_path / 'ledger', tmp_path)['MP']['skipped'][0]['reason'] == 'no bets'
    monkeypatch.setattr(ev, 'CHECKPOINT', {'days': 2, 'bets': 2})
    days = [{'day': str(i), 'live': [{'pnl': 1, 'stat': 'pts'}], 'shadow': [{'pnl': 1, 'stat': 'pts'}], 'card_live': [], 'card_shadow': [], 'losses': []} for i in range(3)]
    state = ev.progress(days)
    assert (state['days'], state['bets'], state['available_days'], state['available_bets']) == (2, 2, 3, 3)
    assert ev.judge(days)['days'] == state['days']


def test_production_games_first_per_game_and_excluded(tmp_path, monkeypatch):
    ev = module('mp_games', 'docs/experiments/patches/nba_ms2_profit/evaluate.py')
    from services import nba_tracking
    folder = tmp_path / 'day'
    folder.mkdir()
    ledger = tmp_path / 'ledger'
    ledger.mkdir()
    day = '2026-11-29'
    pubs = []
    for name, tag, when in [('one', 'A', '01'), ('two', 'A', '02'), ('two', 'B', '02'), ('two', 'C', '02')]:
        snap = folder / name
        snap.mkdir(exist_ok=True)
        (snap / 'manifest.json').write_text(json.dumps({'snapshot_role': 'production'}))
        pubs.append((tag, snap / f'Game_{tag}.md', snap / f'{tag}.json', f'{day}T{when}:00:00+00:00'))
    (ledger / f'{day}.jsonl').write_text(json.dumps({'target_date': day, 'row_type': 'no_prediction', 'game_tag': 'C'})+'\n')
    monkeypatch.setattr(nba_tracking, 'verified_published_reports', lambda *a, **k: pubs)
    games = ev.production_games([folder], day, ledger)
    assert [(g[0], g[1].parent.name) for g in games] == [('A', 'one'), ('B', 'two')]


def test_grace_and_default_frozen_guard(tmp_path, monkeypatch):
    import pytest
    ev = module('mp_grace', 'docs/experiments/patches/nba_ms2_profit/evaluate.py')
    assert ev.grace_state({'settled_at': '2026-12-02T12:59:59+00:00'}, '2026-11-29') == 'timely'
    assert ev.grace_state({'settled_at': '2026-12-02T23:59:59+11:00'}, '2026-11-29') == 'timely'
    assert ev.grace_state({'settled_at': '2026-12-02T13:00:00+00:00'}, '2026-11-29') == 'late'
    monkeypatch.setattr(ev, 'REPORTS', tmp_path)
    path = tmp_path / f'{ev.EXPERIMENT}-MP-result.json'
    path.write_text('{}')
    assert ev.evaluate(days=[])['MP']['status'] == 'not_ready'
    assert path.read_text() == '{}'
    assert ev.evaluate(force=True, days=[])['MP']['status'] == 'not_ready'


def test_settlement_filters_before_keying(tmp_path):
    ev = module('mp_keys', 'docs/experiments/patches/nba_ms2_profit/evaluate.py')
    day = '2026-11-29'
    base = {'row_type': 'settlement', 'target_date': day, 'game_tag': 'X', 'player': 'A', 'market': 'pts', 'line': 10, 'actual': 12, 'results_sha256': 'a'*64, 'settled_at': '2026-11-29T01:00:00+00:00'}
    rows = [{**base, 'target_date': '2026-11-28', 'y': 0}, {**base, 'y': None}, {**base, 'y': 1}]
    (tmp_path / f'{day}.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in rows))
    assert ev.settlements(tmp_path, day)[('X', 'A', 'pts', 10.0)]['y'] == 1


def test_resolved_tracking_roots_union(tmp_path, monkeypatch):
    import services.nba_tracking as tracking
    ev = module('mp_resolved', 'docs/experiments/patches/nba_ms2_profit/evaluate.py')
    a, b, alias = tmp_path / 'a', tmp_path / 'b', tmp_path / 'alias'
    a.mkdir(); b.mkdir(); alias.symlink_to(a, target_is_directory=True)
    (b / '2026-11-29 NBA Analysis').mkdir()
    monkeypatch.setattr(tracking, '_tracking_roots', lambda repo: [a, b])
    assert ev.day_folders(alias)['2026-11-29'] == [b / '2026-11-29 NBA Analysis']


def test_unverified_settlement_does_not_mask_verified_row(tmp_path):
    ev = module('mp_unverified', 'docs/experiments/patches/nba_ms2_profit/evaluate.py')
    day = '2026-11-29'
    base = {'row_type': 'settlement', 'target_date': day, 'game_tag': 'X', 'player': 'A', 'market': 'pts', 'line': 10, 'settled_at': '2026-11-29T01:00:00+00:00'}
    rows = [{**base, 'y': 0}, {**base, 'y': 1, 'actual': 12, 'results_sha256': 'a'*64}]
    (tmp_path / f'{day}.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in rows))
    assert ev.settlements(tmp_path, day)[('X', 'A', 'pts', 10.0)]['y'] == 1


def test_malformed_or_future_settlement_ignored(tmp_path):
    ev = module('mp_malformed', 'docs/experiments/patches/nba_ms2_profit/evaluate.py')
    day = '2026-11-29'
    base = {'row_type': 'settlement', 'target_date': day, 'game_tag': 'X', 'player': 'A', 'market': 'pts', 'line': 10,
            'settled_at': '2026-11-29T01:00:00+00:00', 'results_sha256': 'a' * 64}
    rows = [{**base, 'y': 0, 'actual': 'bad'}, {**base, 'y': 0, 'actual': 3, 'settled_at': '2099-01-01T00:00:00+00:00'},
            {**base, 'y': 0, 'actual': 3, 'results_sha256': 'abc'}, {**base, 'y': 1, 'actual': 12}]
    (tmp_path / f'{day}.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in rows))
    assert ev.settlements(tmp_path, day)[('X', 'A', 'pts', 10.0)]['y'] == 1


def test_model_versions_never_pool_to_a_verdict(tmp_path, monkeypatch):
    """EXP-20261202-06：三代模型各計各；舊 code 會湊埋夠 3 日 3 注就判。"""
    ev = module('mp_segments', 'docs/experiments/patches/nba_ms2_profit/evaluate.py')
    monkeypatch.setattr(ev, 'production_games', fixture_games)
    monkeypatch.setattr(ev, 'CHECKPOINT', {'days': 3, 'bets': 3})
    monkeypatch.setattr(ev.model, 'probability_model_id', lambda: 'nba_engine:ms2m3:c')
    root, ledger = tmp_path / 'analysis', tmp_path / 'ledger'
    ledger.mkdir()
    # 逐腿後備 ms: 跟返嗰份報告嘅版本；第四日嗰注完全冇 ID = 異常
    ids = {'2026-12-02': ['nba_engine:ms2:a', 'nba_engine:ms:z'], '2026-12-04': ['nba_engine:ms2m2:b'] * 2,
           '2026-12-05': ['nba_engine:ms2m3:c'] * 2, '2026-12-06': ['nba_engine:ms2m3:c', None]}
    for day, pair in ids.items():
        snap = root / f'{day} NBA Analysis' / '_prediction_snapshots' / 'production'
        snap.mkdir(parents=True)
        (snap / 'manifest.json').write_text(json.dumps({'target_date': day, 'snapshot_role': 'production', 'created_at': day + 'T00:00:00+00:00'}))
        legs = [{'player': n, 'market': 'pts', 'line': 10, 'availability': 'ok', 'p_final': .7, 'p_legacy': .7,
                 'probability_model_id': i} for n, i in zip('AB', pair)]
        (snap / 'Game_X_Full_Analysis.market_legs.json').write_text(json.dumps({'legs': legs}))
        (snap / 'Sportsbet_Odds_X.json').write_text(json.dumps({'player_props_two_way': {'points': {'B': {'9.5': {'over': 2, 'under': 2}}}}}))
        (ledger / f'{day}.jsonl').write_text(json.dumps({'row_type': 'settlement', 'target_date': day, 'game_tag': 'X', 'player': 'B', 'market': 'pts',
            'line': 10, 'settled_at': day + 'T01:00:00+00:00', 'y': 1, 'actual': 12, 'results_sha256': 'a' * 64}) + '\n')
    state = ev.status(ledger, root)['MP']
    assert {v: (s['days'], s['bets']) for v, s in state['versions'].items()} == {
        'nba_engine:ms2:a': (1, 1), 'nba_engine:ms2m2:b': (1, 1), 'nba_engine:ms2m3:c': (1, 1)}
    assert not state['ready'] and state['probability_model_id'] == 'nba_engine:ms2m3:c'
    assert [a['day'] for a in state['anomalies']] == ['2026-12-06']
    assert ev.evaluate(ledger, root, tmp_path / 'out')['MP']['status'] == 'not_ready'
    monkeypatch.setattr(ev, 'CHECKPOINT', {'days': 1, 'bets': 1})
    for version in ids['2026-12-04'][0], ids['2026-12-05'][0]:
        assert ev.evaluate(ledger, root, tmp_path / 'out', version=version)['MP']['probability_model_id'] == version
    assert len(list((tmp_path / 'out').iterdir())) == 2
    before = sorted(p for p in tmp_path.rglob('*'))
    tool = module('mp_recount', 'docs/experiments/patches/nba_forward_segments/recount.py')
    monkeypatch.setattr(tool, '_load', lambda name: ev if name == 'nba_ms2_profit' else module('sc_recount', f'docs/experiments/patches/{name}/evaluate.py'))
    counted = tool.recount(ledger, root)['MP']
    assert counted['pooled']['bets'] == 1 and {v: s['bets'] for v, s in counted['versions'].items()} == dict.fromkeys(state['versions'], 1)
    assert sorted(p for p in tmp_path.rglob('*')) == before


def test_explicit_version_does_not_return_legacy_frozen_result(tmp_path):
    ev = module('mp_legacy_version_test', 'docs/experiments/patches/nba_ms2_profit/evaluate.py')
    legacy = tmp_path / f'{ev.EXPERIMENT}-MP-result.json'
    legacy.write_text(json.dumps({'verdict': 'old'}))
    assert ev.evaluate(out_dir=tmp_path, days=[], version='nba_engine:ms2m3:new')['MP']['status'] == 'not_ready'
    assert json.loads(legacy.read_text()) == {'verdict': 'old'}
