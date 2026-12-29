import csv
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import hkjc_tabicl_paper as paper


def meeting_fixture(tmp_path):
    meeting = tmp_path / '2026-12-23_HappyValley'
    meeting.mkdir()
    card = meeting / '12-23 Race 1 排位表.md'
    card.write_text('''場次: 第1場
日期: 2026-12-23
地點: 跑馬地
時間: 18:40
場地: 草地
路程: 1200米
班次: 第四班
馬號: 1
馬名: 馬一
HKJC馬匹ID: HK_1
評分: 42
負磅: 125
檔位: 5
''', encoding='utf-8')
    frozen = json.loads(paper.FROZEN.read_text())
    matrix = {k[2:]: 60 for k in frozen['input_columns'] if k.startswith('m_')}
    logic = {'horses': {'1': {'hkjc_horse_id': 'HK_1', 'weight': 125, 'python_auto': {
        'ability_score_raw': 60.0, 'matrix_scores': matrix, 'feature_scores': {'form_score': 40},
        'derived_feature_scores': {}, 'reason_codes': []}}}}
    (meeting / 'Race_1_Logic.json').write_text(json.dumps(logic), encoding='utf-8')
    cache = meeting / '.hkjc_cache/profile_cache.json'
    cache.parent.mkdir()
    old = {'race_date_full': '2026/11/01', 'venue_track': '跑馬地草地', 'distance': 1000,
           'placing_raw': '02', 'margin_raw': '1-1/2', '_win_odds': 5, 'rating': 40,
           'weight_carried': 124, 'barrier': 4, 'class_grade': '4'}
    today = {**old, 'race_date_full': '2026/12/23', 'placing_raw': '01'}
    future = {**old, 'race_date_full': '2027/01/01'}
    cache.write_text(json.dumps({'HK_1': {'data': {'entries': [future, today, old]}}}))
    entries = tmp_path / 'HKJC_Entries/2026-12-23_snapshot.json'
    entries.parent.mkdir(exist_ok=True)
    entries.write_text(json.dumps({'date': '2026-12-23', 'races': [{'no': 1}]}))
    return meeting, card, cache


def read_csv(path):
    with path.open(newline='', encoding='utf-8') as f:
        reader = csv.DictReader(f)
        return reader.fieldnames, list(reader)


def test_prepare_features_and_result_isolation(tmp_path):
    meeting, _, cache = meeting_fixture(tmp_path)
    out = tmp_path / 'out'
    manifest = paper.prepare(meeting, out)
    fields, rows = read_csv(out / 'prerace.csv')
    assert fields == json.loads(paper.FROZEN.read_text())['input_columns']
    assert rows[0]['x_l1_ddist'] == '-200.0'
    assert rows[0]['x_l1_lbw'] == '1.5'
    assert rows[0]['x_l1_odds'] == '5.0'
    assert rows[0]['x_cls'] == '4'
    assert manifest['races']['1']['engine_raw'] == {'1': 60.0}
    assert manifest['prerace_sha256'] == paper.digest(out / 'prerace.csv')
    logic_path = meeting / 'Race_1_Logic.json'
    logic = json.loads(logic_path.read_text())
    logic['horses']['1']['pos'] = 14
    logic_path.write_text(json.dumps(logic))
    data = json.loads(cache.read_text())
    for entry in data['HK_1']['data']['entries'][:2]:
        entry.update(placing_raw='14', _win_odds=999, distance=2400)
    cache.write_text(json.dumps(data))
    paper.prepare(meeting, tmp_path / 'out2')
    assert (out / 'prerace.csv').read_bytes() == (tmp_path / 'out2/prerace.csv').read_bytes()


def test_untrained_post_adjustments_never_reach_the_new_model(tmp_path):
    meeting, _, _ = meeting_fixture(tmp_path)
    logic_path = meeting / 'Race_1_Logic.json'
    logic = json.loads(logic_path.read_text())
    auto = logic['horses']['1']['python_auto']
    for i, key in enumerate(paper.UNTRAINED_DELTAS, 1):
        auto[key] = float(i)
        auto['ability_score_raw'] += i
    logic_path.write_text(json.dumps(logic))
    assert {'draw_style_delta', 'trial_score_delta'} <= set(paper.UNTRAINED_DELTAS)
    assert paper.prepare(meeting, tmp_path / 'out')['races']['1']['engine_raw'] == {'1': 60.0}


def test_surface_move_keeps_existing_paper_forward_input(tmp_path):
    # 維持已登記紙上 forward 口徑，轉場另單處理。
    meeting, _, _ = meeting_fixture(tmp_path)
    logic_path = meeting / 'Race_1_Logic.json'
    logic = json.loads(logic_path.read_text())
    auto = logic['horses']['1']['python_auto']
    auto['ability_score_raw'] = 57.4615
    auto['surface_move_delta'] = -1.7036
    logic_path.write_text(json.dumps(logic))
    assert paper.prepare(meeting, tmp_path / 'out')['races']['1']['engine_raw'] == {'1': 57.4615}


def test_retains_withdrawn_history(tmp_path):
    meeting, _, cache = meeting_fixture(tmp_path)
    data = json.loads(cache.read_text())
    data['HK_1']['data']['entries'][-1]['placing_raw'] = 'WV'
    cache.write_text(json.dumps(data))
    paper.prepare(meeting, tmp_path / 'out')
    _, rows = read_csv(tmp_path / 'out/prerace.csv')
    assert rows[0]['x_n_past'] == '1'
    assert rows[0]['x_l1_pos'] == ''


@pytest.mark.parametrize('change', ['duplicate', 'result', 'missing'])
def test_bad_card_rejected(tmp_path, change):
    meeting, card, _ = meeting_fixture(tmp_path)
    text = card.read_text()
    if change == 'duplicate': text += '\n馬號: 1\n'
    if change == 'result': text += '\npos: 1\n'
    if change == 'missing': text = text.replace('負磅: 125\n', '')
    card.write_text(text)
    with pytest.raises(ValueError): paper.prepare(meeting, tmp_path / 'out')
    assert not (tmp_path / 'out/prerace.csv').exists()


def test_end_to_end_and_rejections(tmp_path, monkeypatch):
    import contextlib
    import datetime as dt
    import hashlib
    import shutil

    meeting, _, _ = meeting_fixture(tmp_path)
    frozen = json.loads(paper.FROZEN.read_text())
    train = tmp_path / 'train'
    train.mkdir()
    for i in range(3):
        p = train / f'features_{i}.csv'
        p.write_text(f'train{i}')
        frozen['training_sha256'][p.name] = paper.digest(p)
    resource = tmp_path / 'frozen.json'
    resource.write_text(json.dumps(frozen))
    monkeypatch.setattr(paper, 'FROZEN', resource)
    now = dt.datetime(2026, 12, 23, 8, tzinfo=dt.timezone.utc)
    clock = lambda: now

    class FakeQueue:
        def __init__(self):
            self.root = tmp_path / 'queue'
            self.jobs = {}
        def lock(self):
            return contextlib.nullcontext()
        def items(self, state):
            return [(None, j) for s, j in self.jobs.values() if s == state]
        def add(self, args, title, priority, est_cu, max_attempts, ident):
            self.jobs[ident] = ('pending', {'id': ident, 'args': args})
            assert args['gpu'] == 'T4' and args['timeout'] == 1800
            assert args['job_category'] == 'hkjc_tabicl_prerace'

    q = FakeQueue()
    root = tmp_path / 'paper'
    ident = paper.submit(meeting, root, train, q, clock)
    assert paper.submit(meeting, root, train, q, clock) == ident
    assert len(q.jobs) == 1
    assert paper.collect(root, q, clock)[0][2] == 'pending'
    result_dir = q.root / 'results' / ident / 'attempt-1'
    result_dir.mkdir(parents=True)
    prediction = result_dir / 'pred.csv'
    prediction.write_text('race,n,p\n1,1,0.25\n')
    model = {'model': frozen['model'], 'script_sha256': frozen['cloud_sha256'],
             'training_sha256': [frozen['training_sha256'][f'features_{i}.csv'] for i in range(3)]}
    meta = {**model, 'model_sha256': hashlib.sha256(json.dumps(model, sort_keys=True, separators=(',', ':')).encode()).hexdigest(),
            'input_sha256': json.loads((root / 'submissions' / (ident + '.json')).read_text())['input_sha256'], 'output_sha256': paper.digest(prediction)}
    meta_path = result_dir / 'pred_meta.json'
    meta_path.write_text(json.dumps(meta))
    job = q.jobs[ident][1]
    job.update(attempt_serial=1, attempt_outputs=[f'/content/{p.name}:{p}' for p in (prediction, meta_path)])
    q.jobs[ident] = ('done', job)
    original_lock = q.lock
    def busy_lock():
        raise BlockingIOError('another queue job is running')
    q.lock = busy_lock
    assert paper.collect(root, q, clock)[0][2] == 'sealed'
    q.lock = original_lock
    seal_path = root / 'seals/2026-12-23/1.json'
    before = seal_path.read_bytes()
    seal = json.loads(before)
    assert seal['horses']['1']['engine'] == seal['horses']['1']['blend'] == 1
    assert paper.collect(root, q, clock)[0][2] == 'sealed'
    assert seal_path.read_bytes() == before
    with pytest.raises(ValueError, match='sealed'):
        paper.submit(meeting, root, train, q, clock)
    with pytest.raises(ValueError, match='no remaining'):
        paper.remove_withdrawals(seal, ['1'])
    new = {'horses': {'1': {'engine': .2, 'blend': .6}, '2': {'engine': .8, 'blend': .4}}}
    assert paper.remove_withdrawals(new, ['1'])['2'] == {'engine': 1, 'blend': 1}
    assert new['horses']['2']['engine'] == .8

    seal_path.unlink()
    prediction.write_text('race,n,p\n1,1,nan\n')
    meta['output_sha256'] = paper.digest(prediction)
    meta_path.write_text(json.dumps(meta))
    assert 'invalid or duplicate' in paper.collect(root, q, clock)[0][2]
    assert not seal_path.exists()
    prediction.write_text('race,n,p\n1,2,0.5\n')
    meta['output_sha256'] = paper.digest(prediction)
    meta_path.write_text(json.dumps(meta))
    assert 'mismatched horses' in paper.collect(root, q, clock)[0][2]
    prediction.write_text('race,n,p\n1,1,0.5\n')
    assert 'provenance' in paper.collect(root, q, clock)[0][2]
    meta['output_sha256'] = paper.digest(prediction)
    meta_path.write_text(json.dumps(meta))
    late = lambda: dt.datetime(2026, 12, 23, 12, tzinfo=dt.timezone.utc)
    assert 'started' in paper.collect(root, q, late)[0][2]
    q.jobs[ident] = ('failed', {**job, 'error': 'cloud failure'})
    assert 'cloud failure' in paper.collect(root, q, clock)[0][2]
    assert not seal_path.exists()
    shutil.rmtree(train)
    with pytest.raises(FileNotFoundError, match='offline'):
        paper.submit(meeting, root, train, q, clock)


def test_missing_first_or_last_published_race_rejected(tmp_path):
    meeting, card, _ = meeting_fixture(tmp_path)
    snapshot = tmp_path / 'HKJC_Entries/2026-12-23_snapshot.json'
    snapshot.write_text(json.dumps({'date': '2026-12-23', 'races': [{'no': 1}, {'no': 2}]}))
    with pytest.raises(ValueError, match='published'):
        paper.prepare(meeting, tmp_path / 'out')
    card.rename(meeting / '12-23 Race 2 排位表.md')
    (meeting / 'Race_1_Logic.json').rename(meeting / 'Race_2_Logic.json')
    with pytest.raises(ValueError, match='published'):
        paper.prepare(meeting, tmp_path / 'out')


def test_claim_and_sentinel_missing(tmp_path):
    meeting, card, cache = meeting_fixture(tmp_path)
    card.write_text(card.read_text().replace('負磅: 125', '騎師: 騎師甲 (-7)\n負磅: 125'))
    logic_path = meeting / 'Race_1_Logic.json'
    logic = json.loads(logic_path.read_text())
    logic['horses']['1']['weight'] = 118
    logic_path.write_text(json.dumps(logic))
    data = json.loads(cache.read_text())
    data['HK_1']['data']['entries'][-1].update(barrier=0, rating=0, weight_carried=0, placing_raw='WV')
    cache.write_text(json.dumps(data))
    paper.prepare(meeting, tmp_path / 'out')
    _, rows = read_csv(tmp_path / 'out/prerace.csv')
    assert rows[0]['x_wt'] == '118.0'
    assert [rows[0][f'x_l1_{field}'] for field in ('draw', 'rating', 'wt', 'pos')] == ['', '', '', '']
    assert rows[0]['x_n_past'] == '1'


def test_collect_does_not_take_queue_lock(tmp_path):
    import contextlib
    class Queue:
        def lock(self):
            raise AssertionError('queue lock must not be acquired')
        def items(self, state):
            return []
    assert paper.collect(tmp_path / 'paper', Queue()) == []


def test_same_csv_changed_source_creates_new_submission(tmp_path, monkeypatch):
    import contextlib
    import datetime as dt
    meeting, _, _ = meeting_fixture(tmp_path)
    frozen = json.loads(paper.FROZEN.read_text())
    train = tmp_path / 'train'
    train.mkdir()
    for i in range(3):
        path = train / f'features_{i}.csv'
        path.write_text(f'train{i}')
        frozen['training_sha256'][path.name] = paper.digest(path)
    resource = tmp_path / 'frozen.json'
    resource.write_text(json.dumps(frozen))
    monkeypatch.setattr(paper, 'FROZEN', resource)
    class Queue:
        root = tmp_path / 'queue'
        jobs = {}
        def lock(self): return contextlib.nullcontext()
        def items(self, state): return [(None, job) for job in self.jobs.values()] if state == 'pending' else []
        def add(self, args, title, priority, est_cu, max_attempts, ident):
            self.jobs[ident] = {'id': ident, 'args': args}
    q = Queue()
    root = tmp_path / 'WongChoiData/WongChoiControl/hkjc_model_blend'   # 正式路徑形狀（12-22 晚就係喺呢度撞上傳閘）
    clock = lambda: dt.datetime(2026, 12, 23, 8, tzinfo=dt.timezone.utc)
    first = paper.submit(meeting, root, train, q, clock)
    # Same numeric CSV in another paper version is common on an unaffected card.
    # A different sealed manifest must not block this root's own receipt.
    original_job = q.jobs[first]
    other_args = dict(original_job['args'], manifest_sha256='a' * 64)
    q.jobs = {'other': {'id': 'other', 'args': other_args}, first: original_job}
    assert paper.submit(meeting, root, train, q, clock) == first
    other_args['manifest_sha256'] = original_job['args']['manifest_sha256']
    with pytest.raises(ValueError, match='another paper root'):
        paper.submit(meeting, root, train, q, clock)
    del q.jobs['other']
    first_path = Path(q.jobs[first]['args']['prepare_manifest'])
    first_bytes = first_path.read_bytes()
    snapshot = tmp_path / 'HKJC_Entries/2026-12-23_snapshot.json'
    snapshot.write_text(snapshot.read_text() + '\n')
    second = paper.submit(meeting, root, train, q, clock)
    assert first != second
    a, b = (json.loads((root / 'submissions' / (i + '.json')).read_text()) for i in (first, second))
    assert a['input_sha256'] == b['input_sha256']
    assert a['manifest_sha256'] != b['manifest_sha256']
    assert first_path.read_bytes() == first_bytes
    assert Path(q.jobs[second]['args']['prepare_manifest']).is_file()
    assert paper.submit(meeting, root, train, q, clock) == second
    upload_csv = Path(q.jobs[second]['args']['input'][-1])
    upload_csv.write_text('half')   # 上次抄到一半斷咗
    q.jobs.clear()
    third = paper.submit(meeting, root, train, q, clock)
    assert paper.digest(upload_csv) == q.jobs[third]['args']['input_sha256']
    import colab_job
    for job in q.jobs.values():   # 隊列會逐個過上傳閘，清單都一樣（雖然清單唔會上傳）
        args = job['args']
        assert args['prepare_manifest'] not in args['input']
        assert colab_job.inspect_file(Path(args['prepare_manifest']))['sha256'] == args['manifest_sha256']
        assert colab_job.inspect_file(Path(args['input'][-1]))['sha256'] == args['input_sha256']


def test_real_card_real_queue_and_retry(tmp_path, monkeypatch):
    import datetime as dt
    from types import SimpleNamespace
    import colab_job
    import colab_queue

    import os
    fixture = Path(os.environ.get('HKJC_TABICL_TESTDATA', '/nonexistent'))
    meeting = fixture / '2026-12-23_HappyValley'
    train = fixture / 'train'
    if not meeting.is_dir() or not (train / 'features_0.csv').is_file():
        pytest.skip('real card test copy unavailable')
    monkeypatch.setattr(colab_job.wongchoi_paths, 'HK_RACING', fixture)
    now = dt.datetime(2026, 12, 22, 6, tzinfo=dt.timezone.utc)
    q = colab_queue.Queue(tmp_path / 'queue', clock=lambda: now)
    root = tmp_path / 'control'
    upload = tmp_path / 'uploads'
    ident = paper.submit(meeting, root, train, q, lambda: now, upload_dir=upload)
    item = q.items('pending')[0][1]
    assert str(upload) in item['args']['input'][-1]
    assert item['args']['prepare_manifest'] not in item['args']['input']
    csv_path = Path(item['args']['input'][-1])
    _, rows = read_csv(csv_path)
    assert len(rows) == 108
    for row in rows:
        race, number = int(row['race']), str(int(row['n']))
        logic = json.loads((meeting / f'Race_{race}_Logic.json').read_text())
        assert float(row['x_wt']) == logic['horses'][number]['weight']
    assert next(float(r['x_wt']) for r in rows if r['race'] == '3' and r['n'] == '8') == 112
    assert next(float(r['x_wt']) for r in rows if r['race'] == '6' and r['n'] == '1') == 128
    options = SimpleNamespace(**{**item['args'], 'dry_run': True, 'output': [],
                                 'clock': lambda: now, 'expected_hashes': item['hashes']})
    assert colab_job.run_job(options) == 0
    with q.lock():
        q.move(q.root / 'pending' / (ident + '.json'), 'failed', item)
    second = paper.submit(meeting, root, train, q, lambda: now, upload_dir=upload)
    assert second != ident
    assert (q.root / 'failed' / (ident + '.json')).is_file()
    assert (q.root / 'pending' / (second + '.json')).is_file()
    assert paper.submit(meeting, root, train, q, lambda: now, upload_dir=upload) == second
    with q.lock():
        result = paper.collect(root, q, lambda: now)
    assert result


def test_prepare_ignores_explicit_withdrawal(tmp_path):
    meeting, card, _ = meeting_fixture(tmp_path)
    with card.open('a') as f:
        f.write('\n馬號: 3\n馬名: 退出馬 (退出)\n')
    assert set(paper.card_data(card, meeting, 1)[1]) == {1}
    assert paper.prepare(meeting, tmp_path / 'out')['races']['1']['engine_raw'] == {'1': 60.0}


def test_clean_prepare_requires_matching_engine_and_preserves_v1(tmp_path):
    from engine_fingerprint import local
    from hkjc_history_replay_pit import GAP_DAYS
    meeting, card, cache = meeting_fixture(tmp_path)
    logic_path = meeting / 'Race_1_Logic.json'
    logic = json.loads(logic_path.read_text())
    auto = logic['horses']['1']['python_auto']
    auto.update(ability_score_raw=63.5, surface_move_delta=3.5)
    logic_path.write_text(json.dumps(logic))
    with pytest.raises(ValueError, match='matching scoring engine'):
        paper.prepare(meeting, tmp_path / 'missing-proof', clean=True)
    logic['clean_tabicl_source'] = dict(engine=local(), market_version=2, market_through='2026-12-22', recovered_days=sorted(GAP_DAYS))
    logic_path.write_text(json.dumps(logic))
    with pytest.raises(ValueError, match='matching scoring engine'):
        paper.prepare(meeting, tmp_path / 'old-style', clean=True)
    logic['clean_tabicl_source']['style_recovered_days'] = sorted(GAP_DAYS)
    logic_path.write_text(json.dumps(logic))
    data = json.loads(cache.read_text())
    entries = data['HK_1']['data']['entries']
    entries.extend([{**entries[-1], 'race_date_full': '2026/12/01', 'placing_raw': 'WV'},
                    {**entries[-1], 'race_date_full': '2026/11/12', 'placing_raw': 'UR', '_win_odds': 9}])
    cache.write_text(json.dumps(data))
    legacy = read_csv_after_prepare(meeting, tmp_path / 'legacy', False)
    assert (legacy['x_n_past'], legacy['raw']) == ('3', '63.5')
    clean = read_csv_after_prepare(meeting, tmp_path / 'clean1', True)
    assert (clean['x_n_past'], clean['raw'], clean['x_l1_odds']) == ('2', '60.0', '9.0')
    assert read_csv_after_prepare(meeting, tmp_path / 'clean2', True) == clean
    logic['clean_tabicl_source']['market_through'] = '2024-07-31'
    logic_path.write_text(json.dumps(logic))
    with pytest.raises(ValueError, match='market history predates'):
        paper.prepare(meeting, tmp_path / 'stale-market', clean=True)
    logic['clean_tabicl_source']['engine'] = 'obsolete'
    logic_path.write_text(json.dumps(logic))
    with pytest.raises(ValueError, match='matching scoring engine'):
        paper.prepare(meeting, tmp_path / 'stale', clean=True)


def read_csv_after_prepare(meeting, out, clean):
    paper.prepare(meeting, out, clean=clean)
    return read_csv(out / 'prerace.csv')[1][0]


def test_clean_profile_uses_matching_official_dates_including_two_digit_year():
    valid = {'date': '21/12/23', 'placing': 2, 'distance': 1200}
    runs = paper.profile_runs({'entries': [valid, {'date': '', 'placing': 2}]}, clean=True)
    assert [(r['d'], r['pos']) for r in runs] == [('2023-12-21', 2.)]
    with pytest.raises(ValueError, match='conflicting profile date'):
        paper.profile_runs({'entries': [dict(valid, race_date_full='2023/12/20')]}, clean=True)


def test_paper_receipts_separate_frozen_contexts_and_legacy(tmp_path):
    legacy = {'training_sha256': {'features_0.csv':'a'}}
    candidate = dict(legacy, feature_version=paper.CLEAN_VERSION)
    assert paper.paper_root(tmp_path, legacy) == tmp_path
    first = paper.paper_root(tmp_path, candidate)
    second = paper.paper_root(tmp_path, dict(candidate, training_sha256={'features_0.csv':'b'}))
    assert first != second and first.parent == second.parent == tmp_path/'versions'/paper.CLEAN_VERSION
    with pytest.raises(ValueError, match='unknown frozen'):
        paper.paper_root(tmp_path, dict(candidate, feature_version='wrong'))
