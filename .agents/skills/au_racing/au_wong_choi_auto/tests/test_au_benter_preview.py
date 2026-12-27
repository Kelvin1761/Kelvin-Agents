import ast
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import pytest
import au_benter_stage2 as b
import au_benter_preview as preview


@pytest.fixture(autouse=True)
def isolate_preview_processes(monkeypatch):
    # Git is used only to read the historical fixture; all preview spawns are mocked.
    import subprocess
    original = subprocess.Popen
    monkeypatch.delenv('WC_BENTER_KV_PUSH', raising=False)
    def safe_popen(args, *a, **kw):
        if args[:2] == ['git', 'show']:
            return original(args, *a, **kw)
        raise AssertionError('unexpected preview subprocess')
    monkeypatch.setattr(subprocess, 'Popen', safe_popen)


def test_quote_now_and_cutoff():
    start = datetime(2026, 12, 16, 3, tzinfo=timezone.utc)
    cat = {'type': 'WIN', 'market': 'm', 'start': start.isoformat(), 'runners': [
        {'id': 1, 'name': 'A'}, {'id': 2, 'name': 'B'}]}
    def snap(minutes, price):
        return {'market': 'm', 'start': start.isoformat(), 'ts': (start - timedelta(minutes=minutes)).timestamp() * 1000,
                'status': 'OPEN', 'inplay': False, 'runners': [
                    {'id': 1, 'status': 'ACTIVE', 'back': price, 'lay': price},
                    {'id': 2, 'status': 'ACTIVE', 'back': 3, 'lay': 3}]}
    snaps = [snap(20, 2), snap(12, 4), snap(9, 8)]
    early = b.betfair_quote(cat, snaps, ['A', 'B'], now=start - timedelta(minutes=15))
    locked = b.betfair_quote(cat, snaps, ['A', 'B'], now=start - timedelta(minutes=2))
    assert early['prices']['A'] == 2
    assert locked['prices']['A'] == 4
    assert locked == b.betfair_quote(cat, snaps, ['A', 'B'])
    assert b.betfair_quote(cat, snaps, ['A', 'B'], now=start - timedelta(minutes=21))['status'] == 'no_quote'


def test_preview_missing_price_and_shared_calculation(tmp_path, monkeypatch):
    day = '2026-12-18'
    meeting = tmp_path / (day + ' Venue Race 1-1')
    meeting.mkdir()
    odds = {str(i): {'Sportsbet-FixedPlace': 2.5} for i in range(1, 6)}
    (meeting / 'Odds.json').write_text(json.dumps({'date': day, 'venue': 'Venue', 'snapshots': [{'captured_at': '2026-12-18T10:00:00+11:00', 'races': {'1': odds}}]}))
    snapdir = meeting / '_prediction_snapshots' / 'snapshot'
    snapdir.mkdir(parents=True)
    (snapdir / 'manifest.json').write_text(json.dumps({'created_at': '2026-12-17T22:00:00+00:00'}))
    (snapdir / 'Race_1_Auto_Scoring.csv').write_text('sealed')
    rows = [{'horse_no': i, 'horse_name': str(i), 'ability_score': i} for i in range(1, 6)]
    created = datetime(2026, 12, 17, 22, tzinfo=timezone.utc)
    start = datetime(2026, 12, 18, 3, tzinfo=timezone.utc)
    core = SimpleNamespace(select_prerace_snapshot=lambda *a: (snapdir, created, start),
                           load_prediction_rows=lambda *a: {1: rows})
    mp = b.model_probability
    monkeypatch.setattr(mp, '_core', lambda: core)
    monkeypatch.setattr(mp, 'meeting_list', lambda *a: [meeting])
    monkeypatch.setattr(mp, 'collect', lambda *a, **kw: ([], {}))
    monkeypatch.setattr(mp, 'current_model_races', lambda x, *a: x)
    monkeypatch.setattr(mp, 'model_id', lambda *a: 'x')
    monkeypatch.setattr(mp, 'au_model_epoch', lambda: 'epoch')
    params = {'status': 'ok', 'fit_until': '2026-12-15', 'beta_win': .2, 'a': 0., 'alpha': .1, 'gamma': 1.}
    monkeypatch.setattr(mp, 'params_before', lambda *a, **kw: params)
    monkeypatch.setattr(mp, 'top2_params_before', lambda *a, **kw: params)
    logs = tmp_path / 'logs' / day
    logs.mkdir(parents=True)
    names = [{'id': i, 'name': str(i)} for i in range(1, 6)]
    cat = {'type': 'WIN', 'market': 'm', 'event_id': 'e', 'venue': 'Venue', 'name': 'R1', 'start': start.isoformat(), 'runners': names}
    (logs / 'catalogue.jsonl').write_text(json.dumps(cat) + '\n')
    quote = {'market': 'm', 'start': start.isoformat(), 'ts': (start - timedelta(minutes=11)).timestamp() * 1000,
             'status': 'OPEN', 'inplay': False, 'runners': [{'id': i, 'status': 'ACTIVE', 'back': 5, 'lay': 5} for i in range(1, 6)]}
    (logs / 'snapshots.jsonl').write_text(json.dumps(quote) + '\n')
    data = preview.build_preview(start - timedelta(minutes=5), data_root=tmp_path, log_root=logs.parent)
    win, place, sb, _ = data['races']
    sealed_quote = b.betfair_files(logs.parent, day, 'Venue', 1, [x['horse_name'] for x in rows])
    calculated = b.compute_stage2('bf_t10', {'day': day, 'prior': [], 'params': params, 'predictions': [], 'results': [], 'log_root': logs.parent},
                                  {'rows': rows, 'number': 1, 'venue': 'Venue', 'created': created}, start)
    assert win['locked'] and win['runners'][0]['p'] == calculated['p']['1']
    assert place['runners'][0]['pi'] is None and place['runners'][0]['p'] is None
    assert place['runners'][0]['f'] is not None
    assert sb['runners'][0]['pi'] is not None
    assert not list(tmp_path.glob('AU_Benter_Stage2*'))
    place_cat = {**cat, 'type': 'PLACE', 'market': 'place'}
    (logs / 'catalogue.jsonl').write_text(json.dumps(cat) + '\n' + json.dumps(place_cat) + '\n')
    place_quote = {**quote, 'market': 'place', 'winners': 2}
    (logs / 'snapshots.jsonl').write_text(json.dumps(quote) + '\n' + json.dumps(place_quote) + '\n')
    _, place, _, _ = preview.build_preview(start - timedelta(minutes=5), data_root=tmp_path, log_root=logs.parent)['races']
    sealed_place = b.betfair_place_files(logs.parent, day, 'Venue', 1, [x['horse_name'] for x in rows])
    expected = b.compute_stage2('bf_place_t10', {'day': day, 'prior': [], 'predictions': [], 'results': [], 'log_root': logs.parent},
                                {'rows': rows, 'number': 1, 'venue': 'Venue', 'created': created}, start)
    assert place['runners'][0]['p'] == expected['p']['1']
    invalid_win = {**quote, 'ts': (start - timedelta(minutes=10)).timestamp() * 1000,
                   'runners': [{**quote['runners'][0], 'back': None, 'lay': None}, *quote['runners'][1:]]}
    invalid_place = {**place_quote, 'ts': invalid_win['ts'], 'winners': None}
    (logs / 'snapshots.jsonl').write_text('\n'.join(map(json.dumps, [quote, place_quote, invalid_win, invalid_place])) + '\n')
    visible = preview.build_preview(start - timedelta(minutes=5), data_root=tmp_path, log_root=logs.parent)['races']
    assert visible[2]['runners'][0]['pi'] is not None
    for item in visible[:2]:
        assert all(r['pi'] is None and r['p'] is None for r in item['runners'])
    for arm in ('bf_t10', 'bf_place_t10'):
        sealed = b.compute_stage2(arm, {'day': day, 'prior': [], 'params': params, 'predictions': [],
                                        'results': [], 'log_root': logs.parent},
                                  {'rows': rows, 'number': 1, 'venue': 'Venue', 'created': created}, None)
        assert sealed['pi'] is None and sealed['p'] is None


def test_preview_file_is_not_consumed_by_forward_tracker_or_fit():
    root = Path(__file__).resolve().parents[5]
    for path in root.rglob('*.py'):
        if path == Path(__file__) or 'test_' in path.name or path.name == 'au_benter_preview.py':
            continue
        if not any(s in path.name.lower() for s in ('forward', 'tracker', 'fit', 'train', 'benter_stage2')):
            continue
        tree = ast.parse(path.read_text(encoding='utf-8'))
        assert not any(isinstance(node, ast.Constant) and isinstance(node.value, str)
                       and 'AU_Benter_Preview' in node.value for node in ast.walk(tree)), str(path)


def _sealed_fixture(module, tmp_path, monkeypatch, suspended=False, expected_written=4):
    day = '2026-12-16' if expected_written == 2 else '2026-12-18'
    meeting = tmp_path / (day + ' Venue Race 1-1')
    snapdir = meeting / ('snapshot' if expected_written == 2 else '_prediction_snapshots/snapshot')
    snapdir.mkdir(parents=True)
    (snapdir / 'manifest.json').write_text(json.dumps({'created_at': '2026-12-17T22:00:00+00:00'}) if expected_written != 2 else '{}')
    (snapdir / 'Race_1_Auto_Scoring.csv').write_text('sealed')
    rows = [{'horse_no': i, 'horse_name': f'Horse {i}', 'ability_score': i} for i in range(1, 6)]
    odds = {str(i): {'Sportsbet-FixedWin': 5, 'Sportsbet-FixedPlace': 2.5} for i in range(1, 6)}
    (meeting / 'Odds.json').write_text(json.dumps({'date': day, 'venue': 'Venue', 'snapshots': [{'captured_at': day + 'T10:00:00+11:00', 'races': {'1': odds}}]}))
    logs = tmp_path / 'logs' / day
    logs.mkdir(parents=True)
    start = day + 'T03:00:00+00:00'
    runners = [{'id': i, 'name': f'Horse {i}'} for i in range(1, 6)]
    win = {'type': 'WIN', 'market': 'win', 'event_id': 'e', 'venue': 'Venue', 'name': 'R1', 'start': start, 'runners': runners}
    (logs / 'catalogue.jsonl').write_text('\n'.join(map(json.dumps, [win, {**win, 'type': 'PLACE', 'market': 'place'}])) + '\n')
    quote = {'start': start, 'ts': datetime.fromisoformat(day + 'T02:49:00+00:00').timestamp() * 1000,
             'status': 'OPEN', 'inplay': False, 'winners': 2,
             'runners': [{'id': i, 'status': 'ACTIVE', 'back': 5, 'lay': 5} for i in range(1, 6)]}
    (logs / 'snapshots.jsonl').write_text('\n'.join(json.dumps({**quote, 'market': market}) for market in ('win', 'place')) + '\n')
    if suspended:
        with (logs / 'snapshots.jsonl').open('a') as fh:
            for market in ('win', 'place'):
                fh.write(json.dumps({**quote, 'market': market, 'status': 'SUSPENDED', 'ts': quote['ts'] + 30000}) + '\n')
    core = SimpleNamespace(select_prerace_snapshot=lambda *a: (snapdir, datetime.fromisoformat(('2026-12-15' if expected_written == 2 else '2026-12-17') + 'T22:00:00+00:00'), datetime.fromisoformat(day + 'T02:00:00+00:00')),
                           load_prediction_rows=lambda *a: {1: rows}, find_existing_results_file=lambda *a: None)
    mp = module.model_probability
    monkeypatch.setattr(mp, '_core', lambda: core)
    monkeypatch.setattr(mp, 'meeting_list', lambda *a: [meeting])
    monkeypatch.setattr(mp, 'collect', lambda *a, **kw: ([], {}))
    monkeypatch.setattr(mp, 'current_model_races', lambda x, *a: x)
    monkeypatch.setattr(mp, 'model_id', lambda *a: 'current')
    monkeypatch.setattr(mp, 'au_model_epoch', lambda: 'epoch')
    params = {'status': 'ok', 'fit_until': '2026-12-15', 'a': 0., 'alpha': .1, 'gamma': 1., 'beta_win': .2}
    monkeypatch.setattr(mp, 'params_before', lambda *a, **kw: params)
    monkeypatch.setattr(mp, 'top2_params_before', lambda *a, **kw: params)
    output = tmp_path / 'out'
    assert module.run_day(day, data_root=tmp_path, output_root=output, log_root=logs.parent)['written'] == expected_written
    return (output / 'AU_Benter_Stage2.jsonl').read_bytes().replace(str(tmp_path).encode(), b'<ROOT>')


def test_sealed_bytes_match_before_refactor(tmp_path, monkeypatch):
    actual = _sealed_fixture(b, tmp_path, monkeypatch, expected_written=2)
    expected = Path(__file__).with_name('fixtures') / 'au_benter_stage2_before.jsonl'
    _assert_bf_unchanged(actual, expected.read_bytes())


def _assert_bf_unchanged(actual, expected):
    actual_lines = {json.loads(line)['arm']: line for line in actual.splitlines()}
    old_lines = {json.loads(line)['arm']: line for line in expected.splitlines()}
    for arm in ('bf_t10', 'bf_place_t10'):
        assert actual_lines[arm] == old_lines[arm]
    assert set(actual_lines) == {'bf_t10', 'bf_place_t10'}


def test_suspended_sealed_bytes_and_preview_match(tmp_path, monkeypatch):
    actual = _sealed_fixture(b, tmp_path, monkeypatch, suspended=True, expected_written=2)
    expected = Path(__file__).with_name('fixtures') / 'au_benter_stage2_suspended_before.jsonl'
    _assert_bf_unchanged(actual, expected.read_bytes())
    sealed = {row['arm']: row for row in map(json.loads, actual.splitlines())}
    assert len(sealed) == 2
    now = datetime(2026, 12, 16, 2, 55, tzinfo=timezone.utc)
    visible = preview.build_preview(now, data_root=tmp_path, log_root=tmp_path / 'logs')['races']
    for item in visible:
        for runner in item['runners']:
            assert runner['pi'] == sealed[item['arm']]['pi'][runner['name']]
            assert runner['p'] == sealed[item['arm']]['p'][runner['name']]


def test_sportsbet_preview_uses_single_read_and_no_future_price(tmp_path, monkeypatch):
    _sealed_fixture(b, tmp_path, monkeypatch)
    path = next(tmp_path.glob('2026-12-18*/Odds.json'))
    data = json.loads(path.read_text())
    data['snapshots'].append({'captured_at': '2026-12-18T10:11:00+11:00', 'races': {'1': {
        str(i): {'Sportsbet-FixedPlace': 1.5 if i == 1 else 4} for i in range(1, 6)}}})
    data['snapshots'].append({'captured_at': '2026-12-18T10:30:00+11:00', 'races': {'1': {
        str(i): {'Sportsbet-FixedPlace': 9} for i in range(1, 6)}}})
    path.write_text(json.dumps(data))
    original = Path.read_bytes
    reads = []
    def read_bytes(p):
        if p == path:
            reads.append(p)
        return original(p)
    monkeypatch.setattr(Path, 'read_bytes', read_bytes)
    early = preview.build_preview(datetime.fromisoformat('2026-12-18T10:00:00+11:00'), data_root=tmp_path, log_root=tmp_path / 'logs')['races'][2]
    assert len(reads) == 1
    assert early['quote_at'] == '2026-12-18T10:00:00+11:00'
    assert early['runners'][0]['pi'] == pytest.approx(0.4)
    later = preview.build_preview(datetime.fromisoformat('2026-12-18T10:31:00+11:00'), data_root=tmp_path, log_root=tmp_path / 'logs')['races'][2]
    assert later['quote_at'] == '2026-12-18T10:11:00+11:00'
    assert later['runners'][0]['pi'] != pytest.approx(0.4)


def test_invalid_latest_quote_never_falls_back():
    start = datetime(2026, 12, 16, 3, tzinfo=timezone.utc)
    cat = {'type': 'WIN', 'market': 'm', 'event_id': 'e', 'start': start.isoformat(),
           'runners': [{'id': 1, 'name': 'A'}, {'id': 2, 'name': 'B'}]}
    old = {'market': 'm', 'start': start.isoformat(), 'ts': (start - timedelta(minutes=15)).timestamp() * 1000,
           'status': 'OPEN', 'inplay': False, 'winners': 2,
           'runners': [{'id': i, 'status': 'ACTIVE', 'back': 3, 'lay': 3} for i in (1, 2)]}
    bad = {**old, 'ts': (start - timedelta(minutes=11)).timestamp() * 1000, 'winners': None,
           'runners': [{**old['runners'][0], 'back': None, 'lay': None}, old['runners'][1]]}
    for now in (None, start - timedelta(minutes=10)):
        assert b.betfair_quote(cat, [old, bad], ['A', 'B'], now=now)['status'] != 'ok'
        place = {**cat, 'type': 'PLACE'}
        assert b.betfair_place_quote(cat, [place], [old, bad], ['A', 'B'], now=now)['status'] != 'ok'


def test_worker_throttle_and_timeout(tmp_path, monkeypatch):
    import subprocess
    calls = []
    def run(*args, **kwargs):
        calls.append(kwargs['timeout'])
        raise subprocess.TimeoutExpired(args[0], kwargs['timeout'])
    monkeypatch.setattr(subprocess, 'run', run)
    assert preview.throttled_worker(tmp_path, timeout=.01) == 'failed'
    assert preview.throttled_worker(tmp_path, timeout=.01) == 'throttled'
    assert calls == [.01]
    assert 'TimeoutExpired' in (tmp_path / 'AU_Benter_Preview.warning.log').read_text()


def test_logger_preview_is_detached(monkeypatch):
    import importlib.util
    import subprocess
    logger_path = Path(__file__).resolve().parents[2] / 'au_betfair' / 'au_betfair_logger.py'
    spec = importlib.util.spec_from_file_location('preview_logger', logger_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    calls = []
    monkeypatch.setattr(module, 'cmd_snapshot', lambda: 1)
    monkeypatch.setattr(subprocess, 'Popen', lambda *a, **kw: calls.append((a, kw)))
    monkeypatch.setattr(sys, 'argv', ['logger', 'snapshot'])
    assert module.main() == 0
    assert calls[0][1]['start_new_session'] is True
    assert calls[1][0][0][1].endswith('au_exotic_shadow.py')
    assert calls[1][1]['start_new_session'] is True


def test_sportsbet_early_race_uses_t_minus_ten(tmp_path, monkeypatch):
    _sealed_fixture(b, tmp_path, monkeypatch)
    path = next(tmp_path.glob('2026-12-18*/Odds.json'))
    data = json.loads(path.read_text())
    data['snapshots'].append({'captured_at': '2026-12-18T10:28:00+11:00', 'races': {'1': {
        str(i): {'Sportsbet-FixedPlace': 1.5 if i == 1 else 4} for i in range(1, 6)}}})
    path.write_text(json.dumps(data))
    catalogue = tmp_path / 'logs' / '2026-12-18' / 'catalogue.jsonl'
    cats = [json.loads(line) for line in catalogue.read_text().splitlines()]
    for cat in cats:
        cat['start'] = '2026-12-18T10:35:00+11:00'
    catalogue.write_text('\n'.join(map(json.dumps, cats)) + '\n')
    sb = preview.build_preview(datetime.fromisoformat('2026-12-18T10:29:00+11:00'),
                               data_root=tmp_path, log_root=tmp_path / 'logs')['races'][2]
    assert sb['locked']
    assert sb['quote_at'] == '2026-12-18T10:00:00+11:00'
    assert sb['runners'][0]['pi'] == pytest.approx(0.4)


def test_race_without_unique_start_is_not_previewed(tmp_path, monkeypatch):
    """冇唯一 WIN catalogue（開跑時間未知）就唔預覽，截點唔准退返 now（Astra r3）。"""
    _sealed_fixture(b, tmp_path, monkeypatch)
    catalogue = tmp_path / 'logs' / '2026-12-18' / 'catalogue.jsonl'
    cats = [json.loads(line) for line in catalogue.read_text().splitlines()]
    catalogue.write_text('\n'.join(map(json.dumps, [c for c in cats if c.get('type') != 'WIN'])) + '\n')
    out = preview.build_preview(datetime.fromisoformat('2026-12-18T10:29:00+11:00'),
                                data_root=tmp_path, log_root=tmp_path / 'logs')
    assert out['races'] == []
    catalogue.write_text('\n'.join(map(json.dumps, cats + [c for c in cats if c.get('type') == 'WIN'])) + '\n')
    out = preview.build_preview(datetime.fromisoformat('2026-12-18T10:29:00+11:00'),
                                data_root=tmp_path, log_root=tmp_path / 'logs')
    assert out['races'] == []


def test_sb_seal_preview_same_snapshot_and_single_read(tmp_path, monkeypatch):
    import hashlib

    _sealed_fixture(b, tmp_path, monkeypatch)
    path = next(tmp_path.glob('2026-12-18*/Odds.json'))
    def snapshot(clock, win, place):
        return {'captured_at': f'2026-12-18T{clock}:00+11:00', 'races': {'1': {
            str(i): {'Sportsbet-FixedWin': win if i == 1 else 5,
                     'Sportsbet-FixedPlace': place if i == 1 else 2.5} for i in range(1, 6)}}}
    snaps = [snapshot('10:10', 2, 1.5), snapshot('10:25', 3, 2), snapshot('10:28', 8, 4)]
    raw = json.dumps({'date': '2026-12-18', 'venue': 'Venue', 'snapshots': snaps}).encode()
    path.write_bytes(raw)
    catalogue = tmp_path / 'logs' / '2026-12-18' / 'catalogue.jsonl'
    cats = [json.loads(line) for line in catalogue.read_text().splitlines()]
    for cat in cats:
        cat['start'] = '2026-12-18T10:35:00+11:00'
    catalogue.write_text('\n'.join(map(json.dumps, cats)) + '\n')
    original = Path.read_bytes
    reads = []
    def read_bytes(p):
        if p == path:
            reads.append(p)
            if len(reads) > 1:
                return b'{}'
        return original(p)
    monkeypatch.setattr(Path, 'read_bytes', read_bytes)
    output = tmp_path / 'new_out'
    b.run_day('2026-12-18', data_root=tmp_path, output_root=output, log_root=tmp_path / 'logs')
    assert len(reads) == 1
    records = {r['arm']: r for r in map(json.loads, (output / 'AU_Benter_Stage2.jsonl').read_text().splitlines())}
    digest = hashlib.sha256(json.dumps(snaps[1], sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()
    for arm, price in [('sb_early', 3), ('sb_place_early', 2)]:
        row = records[arm]
        assert row['source']['captured_at'] == snaps[1]['captured_at']
        assert row['source']['prices']['Horse 1'] == price
        assert row['sb_snapshot_sha256'] == digest
        assert row['odds_file_sha256'] == hashlib.sha256(raw).hexdigest()
        assert row['source']['odds_file_bytes'] == len(raw)
    reads.clear()
    visible = preview.build_preview(datetime.fromisoformat('2026-12-18T10:30:00+11:00'), data_root=tmp_path, log_root=tmp_path / 'logs')
    sb = next(r for r in visible['races'] if r['arm'] == 'sb_place_early')
    assert len(reads) == 1
    assert sb['quote_at'] == snaps[1]['captured_at']
    assert {r['name']: r['pi'] for r in sb['runners']} == records['sb_place_early']['pi']
    win = next(r for r in visible['races'] if r['arm'] == 'sb_early')
    assert win['quote_at'] == snaps[1]['captured_at']
    assert {r['name']: r['pi'] for r in win['runners']} == records['sb_early']['pi']


def test_older_sb_snapshot_duplicate_numbers_skips_both_arms(tmp_path, monkeypatch):
    _sealed_fixture(b, tmp_path, monkeypatch)
    original = b._meeting_snapshot_pool
    def duplicate(*args):
        pool, disk_pool, cutoff = original(*args)
        altered = {}
        for path, (created, races) in disk_pool.items():
            rows = [dict(row) for row in races.get(1, [])]
            if len(rows) >= 2:
                rows[1]['horse_no'] = rows[0]['horse_no']
            altered[path] = (created, {**races, 1: rows})
        return pool, altered, cutoff
    monkeypatch.setattr(b, '_meeting_snapshot_pool', duplicate)
    monkeypatch.setattr(preview, '_meeting_snapshot_pool', duplicate)
    output = tmp_path / 'duplicate_out'
    b.run_day('2026-12-18', data_root=tmp_path, output_root=output, log_root=tmp_path / 'logs')
    records = [json.loads(line) for line in (output / 'AU_Benter_Stage2.jsonl').read_text().splitlines()]
    assert {row['arm'] for row in records} == {'bf_t10', 'bf_place_t10'}
    visible = preview.build_preview(datetime.fromisoformat('2026-12-18T10:29:00+11:00'), data_root=tmp_path, log_root=tmp_path / 'logs')
    assert not any(row['arm'].startswith('sb_') for row in visible['races'])


@pytest.mark.parametrize('duplicate', [False, True])
def test_sb_seal_requires_unique_start(tmp_path, monkeypatch, duplicate):
    _sealed_fixture(b, tmp_path, monkeypatch)
    catalogue = tmp_path / 'logs' / '2026-12-18' / 'catalogue.jsonl'
    cats = [json.loads(line) for line in catalogue.read_text().splitlines()]
    wins = [c for c in cats if c['type'] == 'WIN']
    cats = cats + wins if duplicate else [c for c in cats if c['type'] != 'WIN']
    catalogue.write_text('\n'.join(map(json.dumps, cats)) + '\n')
    output = tmp_path / 'no_start'
    b.run_day('2026-12-18', data_root=tmp_path, output_root=output, log_root=tmp_path / 'logs')
    predictions = output / 'AU_Benter_Stage2.jsonl'
    records = [json.loads(line) for line in predictions.read_text().splitlines()] if predictions.exists() else []
    assert not any(r['arm'] in ('sb_early', 'sb_place_early') for r in records)


def test_cache_matches_direct_preview_bytes(tmp_path, monkeypatch):
    _sealed_fixture(b, tmp_path, monkeypatch)
    monkeypatch.setattr(preview, 'collect_prior', lambda *a: [{'date': '2026-12-17', 'model_ids': {'current'}, 'rows': []}])
    now = datetime.fromisoformat('2026-12-18T10:29:00+11:00')
    direct = preview.build_preview(now, data_root=tmp_path, log_root=tmp_path / 'logs')
    preview.build_cache(tmp_path, '2026-12-18')
    cached = preview.build_preview(now, data_root=tmp_path, log_root=tmp_path / 'logs',
                                   prior=preview.read_cache(tmp_path, '2026-12-18'))
    for payload in (direct, cached):
        payload.pop('generated_at')
    assert json.dumps(direct, ensure_ascii=False, separators=(',', ':')).encode() == json.dumps(cached, ensure_ascii=False, separators=(',', ':')).encode()


def test_cache_miss_starts_detached_and_identity_invalidates(tmp_path, monkeypatch):
    import subprocess
    calls = []
    monkeypatch.setattr(subprocess, 'Popen', lambda *a, **kw: calls.append((a, kw)))
    now = datetime.fromisoformat('2026-12-18T10:29:00+11:00')
    result = preview.write_preview(now, data_root=tmp_path)
    assert result['status'] == 'calibration_preparing'
    assert calls[0][1]['start_new_session'] is True
    monkeypatch.setattr(preview.b.model_probability, 'au_model_epoch', lambda: 'epoch')
    monkeypatch.setattr(preview, 'collect_prior', lambda *a: [])
    with pytest.raises(RuntimeError, match='empty calibration history'):
        preview.build_cache(tmp_path, '2026-12-18')
    assert not preview.cache_path(tmp_path, '2026-12-18').exists()
    monkeypatch.setattr(preview, 'collect_prior', lambda *a: [{'date': '2026-12-17'}])
    preview.build_cache(tmp_path, '2026-12-18')
    assert preview.read_cache(tmp_path, '2026-12-18') == [{'date': '2026-12-17'}]
    monkeypatch.setattr(preview.b.model_probability, 'model_id', lambda *a: 'changed')
    assert preview.read_cache(tmp_path, '2026-12-18') is None


def test_cache_supervisor_reports_timeout(tmp_path, monkeypatch):
    import subprocess
    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(args[0], kwargs['timeout'])
    monkeypatch.setattr(subprocess, 'run', timeout)
    preview.cache_supervisor(tmp_path, '2026-12-18', timeout=.01)
    status = json.loads((tmp_path / 'AU_Benter_Preview_Calibration_Status.json').read_text())
    assert status['status'] == 'calibration_failed' and '離線狀態未確認' in status['detail']


def test_cache_roundtrips_collected_model_ids_and_offline(tmp_path, monkeypatch):
    from wongchoi_paths import SnapshotArchiveOffline
    monkeypatch.setattr(b.model_probability, 'au_model_epoch', lambda: 'fixture-epoch')
    prior = [{'date': '2026-12-17', 'model_ids': {None, 'golden'}, 'rows': []}]
    monkeypatch.setattr(preview, 'collect_prior', lambda *a: prior)
    preview.build_cache(tmp_path, '2026-12-18')
    assert preview.read_cache(tmp_path, '2026-12-18') == prior
    def offline(*args):
        raise SnapshotArchiveOffline('snapshot offline: fixture')
    monkeypatch.setattr(preview, 'collect_prior', offline)
    with pytest.raises(SnapshotArchiveOffline):
        preview.build_cache(tmp_path, '2026-12-19')
    assert not preview.cache_path(tmp_path, '2026-12-19').exists()


def test_cached_preview_uses_only_local_today_and_is_fast(tmp_path, monkeypatch):
    import time
    _sealed_fixture(b, tmp_path, monkeypatch)
    day = '2026-12-18'
    monkeypatch.setattr(preview, 'collect_prior', lambda *a: [{'date': '2026-12-17', 'rows': []}])
    preview.build_cache(tmp_path, day)
    def forbidden(*args, **kwargs):
        raise AssertionError('preview must not scan historical corpus')
    monkeypatch.setattr(b.model_probability, 'meeting_list', forbidden)
    monkeypatch.setattr(preview.au_early_prices, 'odds_index', forbidden)
    (tmp_path / '2026-12-17 Old Race 1-1').mkdir()
    now = datetime.fromisoformat('2026-12-18T10:29:00+11:00')
    started = time.perf_counter()
    result = preview.write_preview(now, data_root=tmp_path, log_root=tmp_path / 'logs')
    elapsed = time.perf_counter() - started
    print(f'cached fixture preview: {elapsed:.3f}s')
    assert result['races'] and elapsed < 10
    assert all(row['meeting'].startswith(day) for row in result['races'])
    (tmp_path / (day + ' Venue Race 1-1') / '_prediction_snapshots.offloaded.json').write_text('{}')
    assert not preview.write_preview(now, data_root=tmp_path, log_root=tmp_path / 'logs')['races']


def test_nonempty_fitted_cache_matches_direct_preview(tmp_path, monkeypatch):
    real_params = b.model_probability.params_before
    real_top2 = b.model_probability.top2_params_before
    _sealed_fixture(b, tmp_path, monkeypatch)
    monkeypatch.setattr(b.model_probability, 'params_before', real_params)
    monkeypatch.setattr(b.model_probability, 'top2_params_before', real_top2)
    start = datetime.fromisoformat('2026-11-20')
    prior = []
    for i in range(24):
        n = 5 + i % 3
        prior.append({'date': (start + timedelta(days=i)).date().isoformat(),
                      'meeting': f'meeting-{i}', 'race': 1,
                      'rows': [{'ability': float((j * 7 + i * 3) % 13),
                                'pos': ((j + i) % n) + 1} for j in range(n)]})
    monkeypatch.setattr(preview, 'collect_prior', lambda *args: prior)
    assert real_params(prior, '2026-12-18', 'au')['status'] == 'ok'
    now = datetime.fromisoformat('2026-12-18T10:29:00+11:00')
    direct = preview.build_preview(now, data_root=tmp_path, log_root=tmp_path / 'logs')
    preview.build_cache(tmp_path, '2026-12-18')
    cached = preview.build_preview(now, data_root=tmp_path, log_root=tmp_path / 'logs',
                                   prior=preview.read_cache(tmp_path, '2026-12-18'))
    assert direct == cached
    assert any(runner['f'] is not None for race in cached['races'] for runner in race['runners'])


def test_missing_betfair_snapshots_preserves_sportsbet_preview(tmp_path, monkeypatch):
    _sealed_fixture(b, tmp_path, monkeypatch)
    (tmp_path / 'logs/2026-12-18/snapshots.jsonl').unlink()
    now = datetime.fromisoformat('2026-12-18T10:29:00+11:00')
    result = preview.build_preview(now, data_root=tmp_path, log_root=tmp_path / 'logs')
    assert result['unavailable_arms'] == ['bf_t10', 'bf_place_t10']
    assert any(row['arm'] == 'sb_place_early' for row in result['races'])
    assert not any(row['arm'].startswith('bf_') for row in result['races'])


def test_missing_model_epoch_rejects_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(b.model_probability, 'au_model_epoch', lambda: None)
    monkeypatch.setattr(preview, 'collect_prior', lambda *args: [{'date': '2026-12-17'}])
    with pytest.raises(RuntimeError, match='epoch unavailable'):
        preview.build_cache(tmp_path, '2026-12-18')
    assert not preview.cache_path(tmp_path, '2026-12-18').exists()


def test_write_preview_triggers_detached_kv(tmp_path, monkeypatch):
    monkeypatch.setenv('WC_BENTER_KV_PUSH', '1')
    import subprocess
    monkeypatch.delenv('WC_TELEGRAM_DISABLE', raising=False)
    monkeypatch.delenv('WC_BENTER_KV_DISABLE', raising=False)
    calls = []
    monkeypatch.setattr(subprocess, 'Popen', lambda *a, **kw: calls.append((a, kw)))
    monkeypatch.setattr(preview, 'read_cache', lambda *a: [1])
    monkeypatch.setattr(preview, 'build_preview', lambda *a, **kw: {'races': []})
    preview.write_preview(datetime.now(timezone.utc), data_root=tmp_path)
    assert (tmp_path / 'AU_Benter_Preview.json').exists()
    assert calls[0][0][0][-1] == '--flush' and calls[0][1]['start_new_session']
    monkeypatch.setattr(subprocess, 'Popen', lambda *a, **kw: (_ for _ in ()).throw(OSError()))
    preview.write_preview(datetime.now(timezone.utc), data_root=tmp_path)


def test_external_kv_switch_cannot_spawn_real_process(monkeypatch, tmp_path):
    import subprocess
    monkeypatch.setenv('WC_BENTER_KV_PUSH', '1')
    monkeypatch.delenv('WC_BENTER_KV_DISABLE', raising=False)
    monkeypatch.delenv('WC_TELEGRAM_DISABLE', raising=False)
    calls = []
    monkeypatch.setattr(subprocess, 'Popen', lambda *a, **kw: calls.append(a))
    monkeypatch.setattr(preview, 'read_cache', lambda *a: [1])
    monkeypatch.setattr(preview, 'build_preview', lambda *a, **kw: {'races': []})
    preview.write_preview(datetime.now(timezone.utc), data_root=tmp_path)
    assert len(calls) == 1 and calls[0][0][-1] == '--flush'


def _write_scoring_csv(path: Path, race: int, abilities: list[float]) -> None:
    lines = ['race_number,horse_number,horse_name,rank,grade,model_pick_status,ability_score']
    order = sorted(range(len(abilities)), key=lambda idx: -abilities[idx])
    ranks = {idx: rank for rank, idx in enumerate(order, 1)}
    for idx, score in enumerate(abilities):
        no = idx + 1
        lines.append(f'{race},{no},Horse {no},{ranks[idx]},B,WATCH,{score}')
    path.write_text('\n'.join(lines) + '\n', encoding='utf-8')


def test_per_race_cutoff_prevents_post_cutoff_replacement_overwrite(tmp_path, monkeypatch):
    day = '2026-12-18'
    meeting = tmp_path / (day + ' Venue Race 1-2')
    snaps_root = meeting / '_prediction_snapshots'
    s1 = snaps_root / '20261218T100000.000000+1100-s1'
    s2_r1 = snaps_root / '20261218T115500.000000+1100-s2r1'
    s2_r2 = snaps_root / '20261218T115500.000000+1100-s2r2'
    for folder, ts in ((s1, '2026-12-18T10:00:00+11:00'),
                       (s2_r1, '2026-12-18T11:55:00+11:00'),
                       (s2_r2, '2026-12-18T11:55:00+11:00')):
        folder.mkdir(parents=True)
        (folder / 'manifest.json').write_text(json.dumps({'created_at': ts}), encoding='utf-8')
    _write_scoring_csv(s1 / 'Race_1_Auto_Scoring.csv', 1, [1.0, 2.0, 3.0, 4.0, 5.0])
    _write_scoring_csv(s1 / 'Race_2_Auto_Scoring.csv', 2, [1.0, 2.0, 3.0, 4.0, 5.0])
    (s2_r1 / 'Race_Snapshot_Scope.json').write_text(json.dumps({'scope': 'per_race', 'race': 1}), encoding='utf-8')
    _write_scoring_csv(s2_r1 / 'Race_1_Auto_Scoring.csv', 1, [50.0, 1.0, 1.0, 1.0, 1.0])
    (s2_r2 / 'Race_Snapshot_Scope.json').write_text(json.dumps({'scope': 'per_race', 'race': 2}), encoding='utf-8')
    _write_scoring_csv(s2_r2 / 'Race_2_Auto_Scoring.csv', 2, [50.0, 1.0, 1.0, 1.0, 1.0])

    odds_race = {str(i): {'Sportsbet-FixedWin': 5.0, 'Sportsbet-FixedPlace': 2.5} for i in range(1, 6)}
    (meeting / 'Odds.json').write_text(json.dumps({
        'date': day, 'venue': 'Venue',
        'snapshots': [{'captured_at': '2026-12-18T10:05:00+11:00', 'races': {'1': odds_race, '2': odds_race}}],
    }), encoding='utf-8')

    logs = tmp_path / 'logs' / day
    logs.mkdir(parents=True)
    runners = [{'id': i, 'name': f'Horse {i}'} for i in range(1, 6)]
    r1_start = '2026-12-18T12:00:00+11:00'
    r2_start = '2026-12-18T12:40:00+11:00'
    cats = [
        {'type': 'WIN', 'market': 'm1', 'event_id': 'e1', 'venue': 'Venue', 'name': 'R1', 'start': r1_start, 'runners': runners},
        {'type': 'WIN', 'market': 'm2', 'event_id': 'e2', 'venue': 'Venue', 'name': 'R2', 'start': r2_start, 'runners': runners},
    ]
    (logs / 'catalogue.jsonl').write_text('\n'.join(map(json.dumps, cats)) + '\n', encoding='utf-8')
    quote_ts = datetime.fromisoformat('2026-12-18T11:45:00+11:00').timestamp() * 1000
    snaps = [
        {'market': 'm1', 'start': r1_start, 'ts': quote_ts, 'status': 'OPEN', 'inplay': False,
         'runners': [{'id': i, 'status': 'ACTIVE', 'back': 5, 'lay': 5} for i in range(1, 6)]},
        {'market': 'm2', 'start': r2_start, 'ts': quote_ts, 'status': 'OPEN', 'inplay': False,
         'runners': [{'id': i, 'status': 'ACTIVE', 'back': 5, 'lay': 5} for i in range(1, 6)]},
    ]
    (logs / 'snapshots.jsonl').write_text('\n'.join(map(json.dumps, snaps)) + '\n', encoding='utf-8')

    mp = b.model_probability
    params = {'status': 'ok', 'fit_until': '2026-12-15', 'beta_win': .2, 'a': 0., 'alpha': .1, 'gamma': 1.}
    monkeypatch.setattr(mp, 'collect', lambda *a, **kw: ([], {}))
    monkeypatch.setattr(mp, 'current_model_races', lambda x, *a: x)
    monkeypatch.setattr(mp, 'model_id', lambda *a: 'current')
    monkeypatch.setattr(mp, 'au_model_epoch', lambda: 'epoch')
    monkeypatch.setattr(mp, 'params_before', lambda *a, **kw: params)
    monkeypatch.setattr(mp, 'top2_params_before', lambda *a, **kw: params)

    now = datetime.fromisoformat('2026-12-18T11:56:00+11:00')
    visible = preview.build_preview(now, data_root=tmp_path, log_root=tmp_path / 'logs')['races']
    by_key = {(row['race'], row['arm']): row for row in visible}

    # R1 passed T-10 cutoff (11:50) -> MUST keep S1 (Horse 1 weakest), NOT S2_r1 (11:55)!
    r1_bf = by_key[(1, 'bf_t10')]
    assert r1_bf['locked'] is True
    r1_f = {r['name']: r['f'] for r in r1_bf['runners']}
    assert r1_f['Horse 1'] < r1_f['Horse 5']

    # R2 still before T-10 cutoff (12:30) -> uses fresh pre-cutoff S2_r2 (Horse 1 strongest)!
    r2_bf = by_key[(2, 'bf_t10')]
    assert r2_bf['locked'] is False
    r2_f = {r['name']: r['f'] for r in r2_bf['runners']}
    assert r2_f['Horse 1'] > r2_f['Horse 5']

    # Both sb_early arms use the 10:05 early quote -> MUST use S1 (10:00), never 11:55!
    for race in (1, 2):
        sb_f = {r['name']: r['f'] for r in by_key[(race, 'sb_early')]['runners']}
        assert sb_f['Horse 1'] < sb_f['Horse 5']


def test_sb_early_preview_falls_back_when_latest_snapshot_is_other_race_per_race(tmp_path, monkeypatch):
    day = '2026-12-18'
    meeting = tmp_path / (day + ' Venue Race 1-2')
    snaps_root = meeting / '_prediction_snapshots'
    s1 = snaps_root / '20261218T090000.000000+1100-s1'
    s2_r2 = snaps_root / '20261218T093000.000000+1100-s2r2'
    s1.mkdir(parents=True)
    s2_r2.mkdir(parents=True)
    (s1 / 'manifest.json').write_text(json.dumps({'created_at': '2026-12-18T09:00:00+11:00'}), encoding='utf-8')
    _write_scoring_csv(s1 / 'Race_1_Auto_Scoring.csv', 1, [1.0, 2.0, 3.0, 4.0, 5.0])
    _write_scoring_csv(s1 / 'Race_2_Auto_Scoring.csv', 2, [1.0, 2.0, 3.0, 4.0, 5.0])
    (s2_r2 / 'manifest.json').write_text(json.dumps({'created_at': '2026-12-18T09:30:00+11:00'}), encoding='utf-8')
    (s2_r2 / 'Race_Snapshot_Scope.json').write_text(json.dumps({'scope': 'per_race', 'race': 2}), encoding='utf-8')
    _write_scoring_csv(s2_r2 / 'Race_2_Auto_Scoring.csv', 2, [50.0, 1.0, 1.0, 1.0, 1.0])

    # Legacy whole-meeting select_prerace_snapshot must not drop R1 because of per-race S2_r2.
    core = b.model_probability._core()
    assert core.select_prerace_snapshot(meeting, 'au')[0] == s1

    odds_race = {str(i): {'Sportsbet-FixedWin': 5.0, 'Sportsbet-FixedPlace': 2.5} for i in range(1, 6)}
    (meeting / 'Odds.json').write_text(json.dumps({
        'date': day, 'venue': 'Venue',
        'snapshots': [{'captured_at': '2026-12-18T10:00:00+11:00', 'races': {'1': odds_race, '2': odds_race}}],
    }), encoding='utf-8')

    logs = tmp_path / 'logs' / day
    logs.mkdir(parents=True)
    runners = [{'id': i, 'name': f'Horse {i}'} for i in range(1, 6)]
    cats = [
        {'type': 'WIN', 'market': 'm1', 'event_id': 'e1', 'venue': 'Venue', 'name': 'R1',
         'start': '2026-12-18T12:00:00+11:00', 'runners': runners},
        {'type': 'WIN', 'market': 'm2', 'event_id': 'e2', 'venue': 'Venue', 'name': 'R2',
         'start': '2026-12-18T12:40:00+11:00', 'runners': runners},
    ]
    (logs / 'catalogue.jsonl').write_text('\n'.join(map(json.dumps, cats)) + '\n', encoding='utf-8')
    (logs / 'snapshots.jsonl').write_text('', encoding='utf-8')

    mp = b.model_probability
    params = {'status': 'ok', 'fit_until': '2026-12-15', 'beta_win': .2, 'a': 0., 'alpha': .1, 'gamma': 1.}
    monkeypatch.setattr(mp, 'collect', lambda *a, **kw: ([], {}))
    monkeypatch.setattr(mp, 'current_model_races', lambda x, *a: x)
    monkeypatch.setattr(mp, 'model_id', lambda *a: 'current')
    monkeypatch.setattr(mp, 'au_model_epoch', lambda: 'epoch')
    monkeypatch.setattr(mp, 'params_before', lambda *a, **kw: params)
    monkeypatch.setattr(mp, 'top2_params_before', lambda *a, **kw: params)

    now = datetime.fromisoformat('2026-12-18T10:10:00+11:00')
    visible = preview.build_preview(now, data_root=tmp_path, log_root=tmp_path / 'logs')['races']
    by_key = {(row['race'], row['arm']): row for row in visible}
    r1_sb_f = {r['name']: r['f'] for r in by_key[(1, 'sb_early')]['runners']}
    r2_sb_f = {r['name']: r['f'] for r in by_key[(2, 'sb_early')]['runners']}
    assert r1_sb_f['Horse 1'] < r1_sb_f['Horse 5']
    assert r2_sb_f['Horse 1'] > r2_sb_f['Horse 5']


def test_preview_single_prefix_renews_each_tick(tmp_path, monkeypatch):
    _sealed_fixture(b, tmp_path, monkeypatch)
    path = tmp_path / 'logs/2026-12-18/snapshots.jsonl'
    original = Path.open
    reads = []

    def track(self, *args, **kwargs):
        if self == path and args and 'r' in args[0]:
            reads.append(self)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Path, 'open', track)
    now = datetime.fromisoformat('2026-12-18T13:55:00+11:00')

    def tick():
        return preview.build_preview(now, data_root=tmp_path, log_root=tmp_path / 'logs')

    visible = tick()
    assert reads == [path]
    assert {row['arm'] for row in visible['races'] if row.get('quote_at')} >= {'bf_t10', 'bf_place_t10'}
    with path.open('a') as stream:
        stream.write('{"market":')
    incomplete = tick()
    assert reads == [path, path]
    assert incomplete['unavailable_arms'] == ['bf_t10', 'bf_place_t10']
    assert {row['arm'] for row in incomplete['races']} == {'sb_early', 'sb_place_early'}
    with path.open('a') as stream:
        stream.write('"other"}\n')
    assert tick() == visible
    assert reads == [path] * 3


def test_invalid_catalogue_entries_do_not_hide_sportsbet(tmp_path, monkeypatch):
    _sealed_fixture(b, tmp_path, monkeypatch)
    catalogue = tmp_path / 'logs' / '2026-12-18' / 'catalogue.jsonl'
    with catalogue.open('a') as handle:
        handle.write('null\n42\n[]\n')
    out = preview.build_preview(datetime.fromisoformat('2026-12-18T10:29:00+11:00'),
                                data_root=tmp_path, log_root=tmp_path / 'logs')
    assert any(row['arm'] == 'sb_early' and row['runners'][0]['pi'] is not None for row in out['races'])


def test_corrupt_betfair_snapshot_does_not_hide_sportsbet(tmp_path, monkeypatch):
    _sealed_fixture(b, tmp_path, monkeypatch)
    snapshots = tmp_path / 'logs' / '2026-12-18' / 'snapshots.jsonl'
    with snapshots.open('a') as handle:
        handle.write('{broken\n')
    out = preview.build_preview(datetime.fromisoformat('2026-12-18T10:29:00+11:00'),
                                data_root=tmp_path, log_root=tmp_path / 'logs')
    assert out['unavailable_arms'] == ['bf_t10', 'bf_place_t10']
    assert all(row['arm'] not in ('bf_t10', 'bf_place_t10') for row in out['races'])
    assert any(row['arm'] == 'sb_early' and row['runners'][0]['pi'] is not None for row in out['races'])


@pytest.mark.parametrize('arm,helper', [('bf_t10', 'betfair_quote'), ('bf_place_t10', 'betfair_place_quote')])
def test_betfair_matcher_exception_does_not_hide_sportsbet(tmp_path, monkeypatch, arm, helper):
    _sealed_fixture(b, tmp_path, monkeypatch)
    def bad_quote(*args, **kwargs):
        raise AttributeError('malformed Betfair row')
    monkeypatch.setattr(b, helper, bad_quote)
    out = preview.build_preview(datetime.fromisoformat('2026-12-18T10:29:00+11:00'),
                                data_root=tmp_path, log_root=tmp_path / 'logs')
    assert any(row['arm'] == 'sb_early' and row['runners'][0]['pi'] is not None for row in out['races'])
    failed = next(row for row in out['races'] if row['arm'] == arm)
    assert all(r['pi'] is None for r in failed['runners'])


def test_malformed_betfair_quote_metadata_does_not_hide_sportsbet(tmp_path, monkeypatch):
    _sealed_fixture(b, tmp_path, monkeypatch)
    monkeypatch.setattr(b, 'betfair_quote', lambda *args, **kwargs: {'status': 'ok', 'ts': 'bad', 'pi': {}})
    out = preview.build_preview(datetime.fromisoformat('2026-12-18T10:29:00+11:00'),
                                data_root=tmp_path, log_root=tmp_path / 'logs')
    assert any(row['arm'] == 'sb_early' and row['runners'][0]['pi'] is not None for row in out['races'])
    assert all(r['pi'] is None for r in next(row for row in out['races'] if row['arm'] == 'bf_t10')['runners'])


def test_supervisor_allows_normal_history_collection_longer_than_three_minutes(tmp_path, monkeypatch):
    import subprocess

    monkeypatch.setattr(preview, 'read_cache', lambda *args: None)
    def collect(cmd, *, timeout, **kwargs):
        if timeout < 190:
            raise subprocess.TimeoutExpired(cmd, timeout)
    monkeypatch.setattr(subprocess, 'run', collect)
    preview.cache_supervisor(tmp_path, '2026-12-18')
    status = json.loads((tmp_path / 'AU_Benter_Preview_Calibration_Status.json').read_text())
    assert status['status'] == 'ready'
