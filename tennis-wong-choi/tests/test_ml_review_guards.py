import json
import math

from tennis_wc.model import ml_alone


def test_incomplete_input_never_scores(monkeypatch):
    model = {'columns': [], 'filled': [], 'diff': {}, 'trees': [], 'tours': ['ATP'], 'tiers': ['CHALLENGER'], 'sha256': 'x', 'rounds': 0}
    monkeypatch.setattr(ml_alone, 'load', lambda: (model, None))
    assert not ml_alone.apply({'tour': 'ATP', 'tier': 'CHALLENGER'})['used']


def test_unverified_manifest_cannot_activate(tmp_path, monkeypatch):
    man = {'sha256': 'a' * 64, 'vs_production': {'hi': -.01}}
    path = tmp_path / 'manifest.json'
    path.write_text(json.dumps(man))
    monkeypatch.setattr(ml_alone, 'MANIFEST', path)
    monkeypatch.setattr(ml_alone, 'model_path', lambda _: tmp_path / 'missing')
    _, reason = ml_alone.load()
    assert '證據' in reason


def test_missing_surface_falls_back(monkeypatch):
    from tennis_wc.model.features.ml_inputs import EDGE_COLUMNS
    model = {'columns': [], 'filled': [], 'diff': {}, 'trees': [], 'tours': ['ATP'], 'tiers': ['CHALLENGER'], 'sha256': 'x', 'rounds': 0}
    monkeypatch.setattr(ml_alone, 'load', lambda: (model, None))
    inputs = {k: 0.0 for k in EDGE_COLUMNS}
    inputs.update(date='2026-12-16', tour='ATP', tier='CHALLENGER', surface='')
    assert not ml_alone.apply(inputs)['used']
    inputs['surface'] = 'hard'
    assert ml_alone.apply(inputs)['used']


def test_inactive_model_does_not_build_inputs(monkeypatch):
    from datetime import date
    from tennis_wc.model.features import feature_builder
    monkeypatch.setattr(ml_alone, 'enabled', lambda: True)
    monkeypatch.setattr(ml_alone, 'active', lambda: False)
    monkeypatch.setattr(feature_builder, 'get_connection', lambda: (_ for _ in ()).throw(AssertionError('不應查資料')))
    assert feature_builder._ml_alone_inputs({}, {}, date(2026, 12, 16)) is None


def test_disabled_switch_rejects_stale_a_prediction(monkeypatch):
    import sqlite3
    from tennis_wc.pricing.props import _match_probabilities_witnessed
    from tennis_wc.select.featured import _priced_under_v2
    conn = sqlite3.connect(':memory:')
    conn.row_factory = sqlite3.Row
    conn.executescript('CREATE TABLE matches (id INTEGER, match_date TEXT, player_a_id INTEGER); CREATE TABLE predictions (id INTEGER, match_id INTEGER, selection_player_id INTEGER, model_probability REAL, pricing_json TEXT);')
    conn.execute('INSERT INTO matches VALUES (1, ?, 1)', ('2026-12-16',))
    pricing = json.dumps({'pricing': {'model': {'elo_code': 'v2', 'ml_alone': {'used': True}}}})
    conn.execute('INSERT INTO predictions VALUES (1, 1, 1, .66, ?)', (pricing,))
    monkeypatch.setenv(ml_alone.SWITCH, '0')
    assert _match_probabilities_witnessed(conn, '2026-12-16') == ({}, {})
    assert not _priced_under_v2(conn, 1, json.dumps({'version': 1, 'elo_code': 'v2', 'match_prediction_id': 1}))
    conn.execute('INSERT INTO predictions VALUES (2, 1, 1, .61, ?)', (json.dumps({'pricing': {'model': {'elo_code': 'v2'}}}),))
    assert _match_probabilities_witnessed(conn, '2026-12-16') == ({1: .61}, {1: 2})
    assert _priced_under_v2(conn, 1, json.dumps({'version': 1, 'elo_code': 'v2', 'match_prediction_id': 2}))


def test_missing_frozen_age_evidence_never_activates(tmp_path, monkeypatch):
    man = {'sha256': 'a' * 64, 'colab_result_sha256': 'b' * 64,
           'vs_production': {'hi': -.01, 'colab_result_sha256': 'b' * 64, 'walk_forward_sha256': 'd' * 64, 'shrink_12pct': {'hi': -.01}},
           'parity': {'ok': True, 'rows': 300, 'model_sha256': 'a' * 64, 'colab_result_sha256': 'b' * 64},
           'checks': {'walk_forward': {'ok': True, 'max_day_sum_gap': 0, 'colab_result_sha256': 'b' * 64, 'predictions_sha256': 'd' * 64}}}
    path = tmp_path / 'manifest.json'
    path.write_text(json.dumps(man))
    monkeypatch.setattr(ml_alone, 'MANIFEST', path)
    monkeypatch.setattr(ml_alone, 'model_path', lambda _: tmp_path / 'missing')
    assert '凍結' in ml_alone.load()[1]


def test_model_failure_rejects_stale_a_but_accepts_formula(monkeypatch):
    monkeypatch.setenv(ml_alone.SWITCH, '1')
    monkeypatch.setattr(ml_alone, 'load', lambda: (None, '模型檔讀唔到'))
    def pricing(used):
        return json.dumps({'pricing': {'model': {'ml_alone': {'used': used}}}})
    assert not ml_alone.prediction_allowed(pricing(True))
    assert ml_alone.prediction_allowed(pricing(False))
    assert not ml_alone.prediction_allowed('{}')
    monkeypatch.setattr(ml_alone, 'active', lambda: True)
    assert ml_alone.prediction_allowed(pricing(True)) and ml_alone.prediction_allowed('{}')
    def stored(used, **inputs):
        return json.dumps({'pricing': {'model': {'ml_alone': {'used': used}}}, 'feature_snapshot': {'ml_alone_inputs': inputs}})
    assert not ml_alone.prediction_allowed(stored(True, tour='WTA', date='2027-01-02'))    # 停用前已存低嘅女子 A 價
    assert ml_alone.prediction_allowed(stored(False, tour='WTA', date='2027-01-02'))
    assert ml_alone.prediction_allowed(stored(True, tour='ATP', date='2027-01-02'))


def test_invalid_manifest_falls_back(tmp_path, monkeypatch):
    path = tmp_path / 'manifest.json'
    path.write_text('null')
    monkeypatch.setattr(ml_alone, 'MANIFEST', path)
    assert ml_alone.load()[0] is None


def test_load_failure_reason_precedes_missing_inputs(monkeypatch):
    monkeypatch.setattr(ml_alone, 'load', lambda: (None, '模型 sha256 對唔上'))
    assert ml_alone.apply(None)['reason'] == '模型 sha256 對唔上'


def test_walk_forward_fingerprint_must_match(tmp_path, monkeypatch):
    fingerprint = 'b' * 64
    man = {'sha256': 'a' * 64, 'colab_result_sha256': fingerprint,
           'vs_production': {'hi': -.01, 'colab_result_sha256': fingerprint, 'walk_forward_sha256': 'd' * 64, 'shrink_12pct': {'hi': -.01}},
           'parity': {'ok': True, 'rows': 300, 'model_sha256': 'a' * 64, 'colab_result_sha256': fingerprint},
           'checks': {'walk_forward': {'ok': True, 'max_day_sum_gap': 0, 'colab_result_sha256': 'c' * 64, 'predictions_sha256': 'd' * 64}},
           'frozen_age': {'ok': True, 'hi': -.01, 'colab_result_sha256': fingerprint}}
    path = tmp_path / 'manifest.json'
    path.write_text(json.dumps(man))
    monkeypatch.setattr(ml_alone, 'MANIFEST', path)
    monkeypatch.setattr(ml_alone, 'model_path', lambda _: tmp_path / 'missing')
    assert '證據' in ml_alone.load()[1]


def test_missing_surface_skips_expensive_input_build(monkeypatch):
    from datetime import date
    from tennis_wc.model.features import feature_builder
    monkeypatch.setattr(ml_alone, 'active', lambda: True)
    monkeypatch.setattr(feature_builder, 'get_connection', lambda: (_ for _ in ()).throw(AssertionError('不應查資料')))
    result = feature_builder._ml_alone_inputs({}, {'surface': {'value': None}}, date(2026, 12, 16))
    assert result == {'missing': '缺場地'}


def test_reuse_official_only_when_history_cutoffs_agree():
    import sqlite3
    from tennis_wc.model.features import ml_inputs
    conn = sqlite3.connect(':memory:')
    conn.execute('CREATE TABLE player_match_history (player_id INTEGER, opponent_id INTEGER, match_date TEXT, created_at TEXT, history_status TEXT)')
    day = '2026-12-28'
    assert ml_inputs.same_history_cutoff(conn, (1, 2), day, '2026-12-28T12:00:00Z')
    conn.execute("INSERT INTO player_match_history VALUES (1, 3, ?, ?, 'ACTIVE')", ('2026-12-27', '2026-12-28T06:00:00Z'))
    assert not ml_inputs.same_history_cutoff(conn, (1, 2), day, '2026-12-28T12:00:00Z')
    assert ml_inputs.same_history_cutoff(conn, (1, 2), day, '2026-12-28T06:00:00Z')
    assert ml_inputs.same_history_cutoff(conn, (1, 2), day, None)
    assert not ml_inputs.same_history_cutoff(conn, (1, 2), day, 'invalid')
    conn.execute("UPDATE player_match_history SET history_status='SUPERSEDED'")
    conn.execute("INSERT INTO player_match_history VALUES (1, 3, ?, ?, 'ACTIVE')", ('2026-12-14', '2026-12-28T06:00:00Z'))
    assert ml_inputs.same_history_cutoff(conn, (1, 2), day, '2026-12-28T12:00:00Z')
    conn.execute("INSERT INTO player_match_history VALUES (2, 3, '2026-12-27', '2026-12-27T22:00:00Z', 'ACTIVE')")
    assert not ml_inputs.same_history_cutoff(conn, (1, 2), day, '2026-12-27T22:00:00Z')
