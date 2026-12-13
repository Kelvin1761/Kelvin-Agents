from test_blindspot_probe import probe


def test_seal_time_is_decision_time_before_game():
    manifest = {'created_at': '2026-11-08T10:05:00Z'}
    assert probe.prediction_cutoff(manifest, '2026-11-09T00:00:00Z').isoformat() == '2026-11-08T10:05:00+00:00'
    assert probe.prediction_cutoff(manifest, '2026-11-08T10:05:00Z') is None
    assert probe.prediction_cutoff(manifest, None) is None
    assert probe.prediction_cutoff({}, '2026-11-09T00:00:00Z') is None
