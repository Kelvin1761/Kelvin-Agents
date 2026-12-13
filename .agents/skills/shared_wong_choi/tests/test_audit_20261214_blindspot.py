from test_blindspot_probe import probe


def test_seal_time_is_decision_time_with_or_without_log():
    manifest = {'created_at': '2026-11-08T09:59:00Z'}
    expected = '2026-11-08T09:59:00+00:00'
    assert probe.prediction_cutoff(manifest, '2026-11-09', '2026-11-08T09:58:00Z').isoformat() == expected
    assert probe.prediction_cutoff(manifest, '2026-11-09').isoformat() == expected
    assert probe.prediction_cutoff({'created_at': '2026-11-08T10:01:00Z'}, '2026-11-09') is None
