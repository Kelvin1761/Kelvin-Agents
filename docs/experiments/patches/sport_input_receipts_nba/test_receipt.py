from datetime import date, datetime, timezone
import hashlib
import json

import pytest
import receipt


def test_guards_excluded_and_future_days_before_snapshot_access(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(receipt.policy, '_snapshots', lambda root, day, counts, hashes: seen.append(day) or [])
    result = receipt.audit(tmp_path, datetime(2026, 11, 5, tzinfo=timezone.utc))
    assert not set(seen) & {date(2026, 10, 29), date(2026, 11, 1), date(2026, 11, 2), date(2026, 11, 3), date(2026, 11, 4)}
    assert all(d <= date(2026, 11, 5) for d in seen)
    assert result['incomplete'] and not result['authorized_for_screening']
    with pytest.raises(ValueError):
        receipt.audit(tmp_path, datetime(2026, 11, 5))


def test_bound_pregame_report_witnesses_only(tmp_path, monkeypatch):
    day = date(2026, 10, 24)
    at = datetime.fromisoformat('2026-10-23T10:30:00+00:00')
    tip = '2026-10-24T00:00:00+00:00'
    name = 'Game_BOS_LAL_Full_Analysis.md'
    raw = '### 傷病報告\nB2B'.encode()
    (tmp_path / name).write_bytes(raw)
    (tmp_path / (name + '.market_legs.json')).write_text(json.dumps({'away': 'BOS', 'home': 'LAL', 'game_date': tip,
        'event_start_time': tip, 'report_sha256': hashlib.sha256(raw).hexdigest()}))
    entries = []
    for filename in (name, name + '.market_legs.json'):
        data = (tmp_path / filename).read_bytes()
        entries.append({'name': filename, 'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()})
    (tmp_path / 'manifest.json').write_text(json.dumps({'snapshot_role': 'production', 'domain': 'nba',
        'target_date': day.isoformat(), 'created_at': at.isoformat(), 'game_tags': ['BOS_LAL'], 'files': entries}))
    monkeypatch.setattr(receipt.policy, '_snapshots', lambda root, d, counts, hashes: [('BOS_LAL', (at, tmp_path))] if d == day else [])
    monkeypatch.setattr(receipt.policy.evidence, 'snapshot_file', lambda folder, name, cutoff: folder / name)
    result = receipt.audit(tmp_path, datetime(2026, 10, 25, tzinfo=timezone.utc))
    assert result['counts']['verified_reports'] == 1
    assert result['counts']['injury_heading'] == result['counts']['back_to_back_mention'] == 1
    assert 'BOS' not in json.dumps(result)
    (tmp_path / name).write_bytes(b'tampered')
    assert receipt.audit(tmp_path, datetime(2026, 10, 25, tzinfo=timezone.utc))['counts']['invalid_or_unsealed_reports'] == 1
    assert receipt.audit(tmp_path, datetime(2026, 10, 23, 10, 0, tzinfo=timezone.utc))['counts'].get('verified_reports', 0) == 0


def test_outside_cutoff_refused_before_open(tmp_path, monkeypatch):
    monkeypatch.setattr(receipt.policy, '_snapshots', lambda *_: pytest.fail('opened'))
    with pytest.raises(ValueError, match='outside dev'):
        receipt.audit(tmp_path, datetime(2026, 12, 1, tzinfo=timezone.utc))


def test_schedule_distinguishes_empty_missing_and_nonfinal_fixture(tmp_path, monkeypatch):
    from datetime import timedelta
    day = date(2026, 11, 20)
    monkeypatch.setattr(receipt.policy, 'WINDOWS', ((day, day),))
    monkeypatch.setattr(receipt.policy, '_dates', lambda _: iter((day - timedelta(days=1), day)))
    monkeypatch.setattr(receipt.policy, '_dev', lambda _: True)
    monkeypatch.setattr(receipt.policy, '_snapshots', lambda *_: [])
    cache = tmp_path / 'cache'
    scoreboard = cache / 'espn_box/scoreboard'
    scoreboard.mkdir(parents=True)
    for d in (day - timedelta(days=1), day):
        (scoreboard / (d.isoformat() + '.json')).write_text('[]')
    as_of = datetime(2026, 11, 22, tzinfo=timezone.utc)
    def counts():
        return receipt.schedule_coverage(cache, tmp_path, as_of)['counts']
    assert counts()['no_games_in_complete_cache_no_seal'] == 1
    previous = scoreboard / ((day - timedelta(days=1)).isoformat() + '.json')
    previous.unlink()
    assert counts()['schedule_unknown_no_seal'] == 1
    previous.write_text(json.dumps([{'id': '123', 'final': False}]))
    url = receipt.policy.SUMMARY + '123'
    response = cache / 'espn_http/responses' / (hashlib.sha256(url.encode()).hexdigest() + '.json')
    response.parent.mkdir(parents=True)
    comp = {'id': '123', 'date': '2026-11-20T01:00:00Z', 'competitors': [
        {'homeAway': 'away', 'team': {'abbreviation': 'BOS'}},
        {'homeAway': 'home', 'team': {'abbreviation': 'LAL'}}]}
    response.write_text(json.dumps({'url': url, 'payload': {'header': {'id': '123',
        'league': {'abbreviation': 'NBA'}, 'competitions': [comp]}}}))
    assert counts()['known_scheduled_no_seal'] == 1
    response.unlink()
    assert counts()['schedule_unknown_no_seal'] == 1


def test_schedule_does_not_read_excluded_dates(tmp_path, monkeypatch):
    seen = []
    real = receipt.Path.read_bytes
    def read(path):
        seen.append(str(path))
        return real(path)
    monkeypatch.setattr(receipt.Path, 'read_bytes', read)
    monkeypatch.setattr(receipt.policy, '_snapshots', lambda *_: [])
    receipt.schedule_coverage(tmp_path, tmp_path, datetime(2026, 11, 10, tzinfo=timezone.utc))
    assert not any(x in path for path in seen for x in ('2026-10-29', '2026-11-01', '2026-11-02', '2026-11-03'))
