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
    logic = {'horses': {'1': {'hkjc_horse_id': 'HK_1', 'python_auto': {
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
            'input_sha256': ident[4:], 'output_sha256': paper.digest(prediction)}
    meta_path = result_dir / 'pred_meta.json'
    meta_path.write_text(json.dumps(meta))
    job = q.jobs[ident][1]
    job.update(attempt_serial=1, attempt_outputs=[f'/content/{p.name}:{p}' for p in (prediction, meta_path)])
    q.jobs[ident] = ('done', job)
    assert paper.collect(root, q, clock)[0][2] == 'sealed'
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
