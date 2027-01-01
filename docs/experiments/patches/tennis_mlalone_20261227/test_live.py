"""EXP-20261227-02 上線腳本（freeze／vs_production／parity）合成資料測試；只用合成資料。"""
import csv
import hashlib
import importlib.util
import json
import math
import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path.insert(0, str(ROOT / 'tennis-wong-choi/src'))
sys.path.insert(0, str(HERE))


def module(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    obj = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(obj)
    return obj


def _synthetic(tmp_path):
    """同 test_mlalone.table() 一樣嘅合成表，寫成 tennis.00.csv（照 build.py 用 %.7g）。"""
    try:
        pytest.importorskip('lightgbm')
    except OSError as exc:
        pytest.skip(f'LightGBM 原生函式庫載入唔到：{exc}')
    t = module(HERE / 'test_mlalone.py', 'mlalone_tests_for_live')
    ns = t.engine()
    raw = t.table(ns)
    folder = tmp_path / 'tennis2'
    folder.mkdir()
    raw.to_csv(folder / 'tennis.00.csv', index=False, float_format='%.7g')
    return ns, folder


def test_freeze_reproduces_colab_and_python_matches_lightgbm(tmp_path, monkeypatch):
    ns, folder = _synthetic(tmp_path)
    import pandas as pd
    ns['GRID'] = (150,)
    ns['main_alone'](dict(arms=['V', 'A']), folder, tmp_path / 'alone.json')          # 當 Colab：同一張單程式
    colab = json.loads((tmp_path / 'alone.json').read_text())
    freeze = module(HERE / 'freeze.py', 'mlalone_freeze')
    monkeypatch.setattr(freeze, 'BASE_6FOLD', colab['wiring_base_loss_6fold'])
    monkeypatch.setattr(freeze, 'verified_inputs', lambda table: (sorted(Path(table).glob('tennis.*.csv')), {'tennis.00.csv': 'x'}))
    out = tmp_path / 'out'
    freeze.main([str(folder), str(tmp_path / 'alone.json'), str(out), '--walk-forward', f'--manifest={tmp_path / "repo_manifest.json"}'])
    report = json.loads((out / 'freeze_report.json').read_text())
    assert report['walk_forward']['max_day_sum_gap'] <= 1e-6 and report['walk_forward']['ok']   # 本機重訓 = 「Colab」
    assert report['python_vs_lightgbm'] <= 1e-9 and report['features_vs_alone_inputs_equal']
    man = json.loads((out / 'manifest.json').read_text())
    blob = (out / man['file']).read_bytes()
    assert hashlib.sha256(blob).hexdigest() == man['sha256'] and 'vs_production' not in man
    assert json.loads((tmp_path / 'repo_manifest.json').read_text()) == man
    model = json.loads(blob)
    assert model['train_date_to'] == str(pd.read_csv(folder / 'tennis.00.csv').dropna(subset=['y']).date.max()) and len(model['trees']) == 150
    # 正式模組讀返呢份：過閘之後真係用 A，分數同凍結預測一樣
    from tennis_wc.model import ml_alone
    fingerprint = man['colab_result_sha256']
    predictions_sha = hashlib.sha256((out / 'walk_forward_pred.csv').read_bytes()).hexdigest()
    checks = man['checks']
    (tmp_path / 'live_manifest.json').write_text(json.dumps({
        **man,
        'checks': {**checks, 'walk_forward': {**checks['walk_forward'], 'predictions_sha256': predictions_sha}},
        'frozen_age': {'ok': True, 'hi': -.001, 'colab_result_sha256': fingerprint},
        'parity': {'ok': True, 'rows': 300, 'model_sha256': man['sha256'], 'colab_result_sha256': fingerprint},
        'vs_production': {'hi': -.001, 'colab_result_sha256': fingerprint, 'walk_forward_sha256': predictions_sha,
                          'shrink_12pct': {'hi': -.001}},
    }))
    monkeypatch.setattr(ml_alone, 'MANIFEST', tmp_path / 'live_manifest.json')
    monkeypatch.setenv(ml_alone.MODEL_ENV, str(out / man['file']))
    monkeypatch.setenv(ml_alone.SWITCH, '1')
    ml_alone._CACHE.clear()
    raw = pd.read_csv(folder / 'tennis.00.csv')
    pred = pd.read_csv(out / 'frozen_pred.csv')
    row = raw.iloc[5].to_dict()
    info = ml_alone.apply(row)
    assert info['used'], info.get('reason')
    assert abs(info['logit'] - pred.z_frozen[5]) <= 1e-9


def test_freeze_refuses_wrong_colab(tmp_path, monkeypatch):
    ns, folder = _synthetic(tmp_path)
    freeze = module(HERE / 'freeze.py', 'mlalone_freeze_bad')
    monkeypatch.setattr(freeze, 'verified_inputs', lambda table: (sorted(Path(table).glob('tennis.*.csv')), {}))
    bad = dict(job=dict(arms=['V', 'A']), wiring_base_loss_6fold=.5, rounds=dict(A=150), columns={})
    (tmp_path / 'alone.json').write_text(json.dumps(bad))
    with pytest.raises(SystemExit):
        freeze.main([str(folder), str(tmp_path / 'alone.json'), str(tmp_path / 'o')])


def _write_csv(path, rows):
    with Path(path).open('w', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def _comparison(tmp_path, monkeypatch, *, worse=False):
    import vs_production as vs

    inputs, preds = tmp_path / 'tennis.00.csv', tmp_path / 'pred.csv'
    rows = [dict(match_id=d * 10 + i, date=(date(2024, 1, 1) + timedelta(days=d)).isoformat(),
                 y=(d + i) % 2, z_rating_model=.2, surface='hard')
            for d in range(40) for i in range(5)]
    _write_csv(inputs, rows)
    table = vs.read_rows([inputs])
    cohort = vs.scoring_rows(table)
    assert min(cohort.values()) == int(39 * .4) + 1
    assert sum(d == min(cohort.values()) for d in cohort.values()) == 5
    predicted = [dict(match_id=m, date=table[m]['date'], y=int(table[m]['y']),
                      z_walk_forward=(2 * int(table[m]['y']) - 1) * (.55 + (m % 9) / 100) * (-1 if worse else 1))
                 for m in cohort]
    _write_csv(preds, predicted)
    days = sorted(set(cohort.values()))
    daily = {d: [] for d in days}
    for r in predicted:
        daily[cohort[r['match_id']]].append(vs.loss(int(r['y']), r['z_walk_forward']))
    colab = dict(days=days, n=[len(daily[d]) for d in days], part=[k * 4 // len(days) for k in range(len(days))],
                 sums=dict(A=[sum(daily[d]) for d in days]))
    colab_file = tmp_path / 'alone.json'
    vs.write_json(colab_file, colab)
    man = tmp_path / 'manifest.json'
    vs.write_json(man, dict(sha256='model', colab_result_sha256=hashlib.sha256(colab_file.read_bytes()).hexdigest(),
                            inputs_sha256={'tennis.00.csv': 'table'}, vs_production=dict(hi=-1), parity={'ok': False}))
    monkeypatch.setattr(vs, 'MANIFEST', man)
    monkeypatch.setattr(vs, 'verified_inputs', lambda _: ([inputs], {'tennis.00.csv': 'table'}))
    monkeypatch.setattr(vs, 'production_logits', lambda conn, rows, cohort: (
        {m: float(rows[m]['z_rating_model']) for m in cohort if m != min(cohort)}, {'missing_v2': 1}))
    db = tmp_path / 'data.db'
    db.touch()
    return table, cohort, predicted, colab, [str(tmp_path), str(colab_file), str(preds), f'--db={db}', '--write-manifest'], man


@pytest.mark.parametrize('worse', [False, True])
def test_vs_production_uses_pairs_and_both_sensitivity_gates(tmp_path, monkeypatch, worse):
    import vs_production as vs

    _, cohort, _, _, args, man = _comparison(tmp_path, monkeypatch, worse=worse)
    assert vs.main(args) is not worse
    first = json.loads(man.read_text())
    assert first['parity'] == {'ok': False}
    assert first['checks']['walk_forward']['rows'] == len(cohort)
    predictions_sha = hashlib.sha256(Path(args[2]).read_bytes()).hexdigest()
    assert first['checks']['walk_forward']['predictions_sha256'] == predictions_sha
    if worse:
        assert 'vs_production' not in first
    else:
        result = first['vs_production']
        assert result['walk_forward_sha256'] == predictions_sha
        assert result['rows'] == len(cohort) - 1 and result['excluded'] == {'missing_v2': 1}
        assert result['hi'] < 0 and result['shrink_12pct']['hi'] < 0
        assert result['delta'] < result['shrink_12pct']['delta']
    assert vs.main(args) is not worse and json.loads(man.read_text()) == first


@pytest.mark.parametrize('defect, error', [
    ('missing', '逐場 A 場次唔一致'), ('duplicate', '重複場次'), ('result', '日期／賽果／預測無效'),
    ('date', '日期／賽果／預測無效'), ('daily_loss', '每日總和最大差'), ('day_count', '場數／分段同 Colab'),
])
def test_walk_forward_rejects_contradictory_inputs(tmp_path, monkeypatch, defect, error):
    import vs_production as vs

    rows, cohort, preds, colab, args, man = _comparison(tmp_path, monkeypatch)
    old = man.read_bytes()
    vs.verified_walk_forward(rows, cohort, args[2], colab)
    if defect == 'missing':
        preds.pop()
    elif defect == 'duplicate':
        preds.append(preds[0])
    elif defect == 'result':
        preds[0]['y'] = 1 - preds[0]['y']
    elif defect == 'date':
        preds[0]['date'] = '2023-12-31'
    elif defect == 'daily_loss':
        preds[0]['z_walk_forward'] += 2.
    else:
        colab['n'][0] += 1
        vs.write_json(args[1], colab)
    _write_csv(args[2], preds)
    with pytest.raises(ValueError, match=error):
        vs.main(args)
    assert man.read_bytes() == old


def test_v2_requires_both_players_before_day_and_agreement():
    import vs_production as vs
    from tennis_wc.model.features.ml_inputs import _g7, _logit4, v2_probabilities

    conn = sqlite3.connect(':memory:')
    conn.executescript("""CREATE TABLE player_match_history(id,player_id,opponent_id,won,match_date);
        CREATE TABLE player_elo_history_v2(player_id,as_of_date,surface,rating);
        INSERT INTO player_match_history VALUES (10,1,2,1,'2025-01-01');
        INSERT INTO player_elo_history_v2 VALUES (1,'2024-12-31','',1510), (2,'2025-01-01','',900);""")
    a, b = vs.match_sides(10, 1, 2)
    r = dict(date='2025-01-01', y=str(int(a == 1)), surface='hard', z_rating_model=.3)
    assert vs.production_logits(conn, {10: r}, {10: 1}) == ({}, {'missing_v2': 1})
    conn.execute("INSERT INTO player_elo_history_v2 VALUES (2,'2024-12-31','',1500)")
    surface, overall = map(lambda p: _g7(_logit4(p)), v2_probabilities(conn, a, b, r['date'], 'hard'))
    r.update(z_rating_surface=surface, z_rating_overall=overall)
    assert vs.production_logits(conn, {10: r}, {10: 1}) == ({10: .3}, {})
    r['z_rating_overall'] = None
    assert vs.production_logits(conn, {10: r}, {10: 1}) == ({}, {'missing_table_v2_or_p': 1})
    r['z_rating_overall'] = overall + .1
    with pytest.raises(ValueError, match='v2 分同凍結表矛盾'):
        vs.production_logits(conn, {10: r}, {10: 1})
    r['y'] = str(int(a != 1))
    with pytest.raises(ValueError, match='賽果紀錄同凍結表矛盾'):
        vs.production_logits(conn, {10: r}, {10: 1})


def test_equal_probabilities_keep_gate_closed():
    import vs_production as vs

    rows = {d: {'y': str(d % 2)} for d in range(4)}
    dates = {d: d for d in rows}
    p = {d: .25 for d in rows}
    assert vs.paired_stat(rows, dates, p, p, dates)['hi'] == 0
    assert vs.shrink(0) == 0 and math.isclose(vs.shrink(-1000), -vs.shrink(1000))


def test_frozen_age_trains_once_per_year_with_inclusive_14_day_cutoff():
    import numpy as np
    from freeze import annual_predictions

    days = np.array(['2022-12-18', '2022-12-19', '2023-01-01', '2023-07-01', '2023-12-18',
                     '2023-12-19', '2023-12-31', '2024-01-01', '2024-12-31', '2025-01-01'], dtype='datetime64[D]')
    scoring = np.array([False, False, False, True, True, False, True, True, True, True])
    y = np.ones(len(days))
    y[5] = np.nan
    Z = np.arange(len(days)).reshape(-1, 1)
    trained = []

    def train(y, Z, diff, mask, rounds):
        assert rounds == 600
        trained.append(Z[mask, 0].tolist())
        return len(trained)

    def predict(model, features, diff):
        return np.full(len(features), model, dtype=float)

    ns = {'booster': train, 'odd': predict}
    logits, years = annual_predictions(ns, y, Z, [True], days, scoring, 600)
    assert trained == [[0], [0, 1, 2, 3, 4], [0, 1, 2, 3, 4, 6, 7]]
    assert logits == {3: 1., 4: 1., 6: 1., 7: 2., 8: 2., 9: 3.}
    assert years['2023']['cutoff_inclusive'] == '2022-12-18' and years['2024']['train_rows'] == 5
    trained.clear()
    assert annual_predictions(ns, y, Z, [True], days, scoring, 600) == (logits, years)
    with pytest.raises(ValueError, match='冇合資格訓練場次'):
        annual_predictions(ns, y[1:], Z[1:], [True], days[1:], scoring[1:], 600)


def test_replay_requires_300_consistent_rows_and_repeats(monkeypatch):
    import parity
    from tennis_wc.model.features.ml_inputs import EDGE_COLUMNS
    from vs_production import match_sides

    conn = sqlite3.connect(':memory:')
    rows = {i: {'date': '2024-01-01' if i == 0 else '2024-01-02', 'y': '1'} for i in range(303)}

    def pair(_, mid):
        if mid in (1, 2):
            return None
        a, b = match_sides(mid, 11, 12)
        return [dict(player_id=a, match_date='2024-01-02', won=1, tour='ATP', surface='hard',
                     tournament_level='ATP_250', round='F'), dict(player_id=b)]

    feature_row = dict.fromkeys((c for c in EDGE_COLUMNS if c != 'z_rating_model'), .4)
    feature_row.update(date='2024-01-02', tour='ATP', tier='ATP_250', surface='hard')
    model = {'columns': ['z_form_n90'], 'filled': [], 'diff': {'z_form_n90': True},
             'trees': [dict(split_feature=0, missing_type='None', threshold=0.,
                            left_child={'leaf_value': 0.}, right_child={'leaf_value': .8})]}
    monkeypatch.setattr(parity, 'historical_pair', pair)
    monkeypatch.setattr(parity, 'training_row', lambda *_: dict(feature_row))
    monkeypatch.setattr(parity, 'daily_row', lambda *_: dict(feature_row))
    r = parity.replay(conn, rows, model, 400, 10)
    assert r['ok'] and r['rows'] == 300 and r['score_ok'] == 300 and r['max_logit_gap'] == 0
    assert r['missing']['缺有效賽果配對'] == 2
    assert parity.replay(conn, rows, model, 400, 10) == r
    monkeypatch.setattr(parity, 'daily_row', lambda *_: dict(feature_row, z_round_edge=.5))
    r = parity.replay(conn, rows, model, 400, 10)
    assert not r['ok'] and r['column_mismatch']['z_round_edge'] == 300 and r['score_ok'] == 300
    monkeypatch.setattr(parity, 'daily_row', lambda *_: dict(feature_row, z_form_n90=-.4))
    r = parity.replay(conn, rows, model, 400, 10)
    assert not r['ok'] and r['score_ok'] == 0 and r['max_logit_gap'] == .8
    monkeypatch.setattr(parity, 'daily_row', lambda *_: dict(feature_row))
    r = parity.replay(conn, rows, model, 299, 10)
    assert not r['ok'] and r['rows'] == r['score_ok'] < 300
    monkeypatch.setattr(parity, 'daily_row', lambda *_: {'missing': '冇開波前 v2 評分'})
    r = parity.replay(conn, rows, model, 400, 10)
    assert not r['ok'] and r['missing']['兩條路徑可用性矛盾'] == 300


def test_live_is_coverage_only_and_strict_about_start_boundary(monkeypatch):
    import parity

    conn = sqlite3.connect(':memory:')
    conn.row_factory = sqlite3.Row
    conn.executescript('CREATE TABLE matches(id, match_date, start_time_utc, tour); CREATE TABLE predictions(id, match_id, created_at, pricing_json);')
    for mid, day in ((1, '2026-12-01'), (2, '2026-12-02'), (3, '2026-12-02'), (4, '2026-12-02'), (5, '2026-11-30')):
        conn.execute('INSERT INTO matches VALUES (?, ?, ?, ?)', (mid, day, '2026-12-02T12:00:00Z', 'ATP' if mid == 1 else 'WTA'))
        fixture = {'id': mid, 'match_date': day, 'start_time_utc': '2026-12-02T10:00:00Z' if mid == 3 else '2026-12-02T12:00:00Z'}
        blob = json.dumps({'fixture_at_prediction': fixture, 'feature_snapshot': {'match_context': {}}})
        if mid == 4:
            blob = '{}'
        conn.execute('INSERT INTO predictions VALUES (?, ?, ?, ?)',
                     (mid, mid, '2026-12-02T12:00:00Z' if mid == 2 else '2026-12-02T10:00:00Z', blob))
    monkeypatch.setattr(parity, 'daily_row', lambda *_: dict(tour='ATP', z_serve_edge=None, z_form_edge=0.))
    rows = {1: dict(date='2025-01-01', tour='ATP', z_serve_edge='.04', z_form_edge='-.01')}
    model = {'columns': ['z_serve_edge', 'm_form', 'z_form_edge']}
    r = parity.live(conn, rows, model, 2, '2026-12-02')
    assert r['predictions'] == 3 and r['built'] == 1
    assert r['reasons'] == {'砌到': 1, '封存場次／時間不符': 1, '缺有效封存特徵／時間': 1}
    assert r['coverage_live']['ATP'] == dict(z_serve_edge=0., m_form=1., z_form_edge=1., n=1)
    assert r['coverage_live']['WTA'] == dict(z_serve_edge=None, m_form=None, z_form_edge=None, n=0)
    assert r['coverage_comparisons'] == 3 and len(r['coverage_flags_over_5pp']) == 1
    assert 'ok' not in r and 'accuracy' not in r
    assert parity.live(conn, rows, model, 2, '2026-12-02') == r


def test_live_reconstructs_draw_only_from_the_sealed_fixture_receipt(monkeypatch):
    import parity

    conn = sqlite3.connect(':memory:')
    conn.row_factory = sqlite3.Row
    conn.executescript("""
        CREATE TABLE matches(id, match_date, start_time_utc, tour);
        CREATE TABLE predictions(id, match_id, created_at, pricing_json);
        CREATE TABLE fixture_observations(match_id, raw_response_id, observed_at, fixture_json, observation_kind);
        INSERT INTO matches VALUES(1,'2026-11-01','2026-11-01T09:00:00Z','ATP');
    """)
    fx = dict(id=1, player_a_id=3, player_b_id=4, match_date='2026-11-01', start_time_utc='2026-11-01T09:00:00Z')
    point = dict(value='UNKNOWN', provenance=dict(raw_response_id=42, calculated_at='2026-11-01T08:00:00Z'))
    blob = json.dumps(dict(fixture_at_prediction=fx, feature_snapshot=dict(match_context=dict(round=point))))
    conn.execute("INSERT INTO predictions VALUES(1,1,'2026-11-01T08:01:00Z',?)", (blob,))
    seen = []
    def build(fixture, context, day):
        seen.append(fixture.get('round', context['round']['value']))
        return dict(tour='ATP')
    monkeypatch.setattr(parity, 'daily_row', build)

    def observe(raw_id, time, rnd, **overrides):
        snapshot = {**fx, 'round': rnd, **overrides}
        conn.execute("INSERT INTO fixture_observations VALUES(1,?,?,?,'REFRESH')",
                     (raw_id, '2026-11-01T' + time + 'Z', json.dumps(snapshot)))

    def check(expected):
        parity.live(conn, {}, dict(columns=[]), 1, fx['match_date'])
        assert seen[-1] == expected

    check('UNKNOWN')
    observe(42, '08:00:00', 'R32')
    observe(43, '07:58:00', 'SF')
    check('UNKNOWN')
    observe(42, '07:59:00', 'Q1')
    check('Q1')
    check('Q1')
    observe(42, '07:59:00', 'Q1', player_b_id=9)
    check('UNKNOWN')
