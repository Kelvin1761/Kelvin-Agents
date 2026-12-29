import json
import sqlite3
from datetime import datetime, timezone

import pytest

from tennis_wc.select import earliest_price as ep


def database():
    c = sqlite3.connect(':memory:')
    c.row_factory = sqlite3.Row
    c.executescript('''CREATE TABLE matches(id INTEGER, player_a_id INTEGER, player_b_id INTEGER, start_time_utc TEXT);
      CREATE TABLE odds_snapshots(id INTEGER, match_id INTEGER, bookmaker TEXT, market TEXT,
        fetched_at TEXT, player_a_odds REAL, player_b_odds REAL);
      CREATE TABLE match_results(match_id INTEGER, winner_player_id INTEGER, score_json TEXT);''')
    c.execute("INSERT INTO matches VALUES (1, 10, 20, '2026-12-13T02:00:00+00:00')")
    c.executemany("INSERT INTO odds_snapshots VALUES (?,1,'Sportsbet','match_winner',?,?,?)", [
        (1, '2026-12-12T10:00:00+00:00', 2.0, 2.0),
        (2, '2026-12-12T11:59:00+00:00', 1.8, 2.2)])
    return c


def test_seal_idempotent_and_join(tmp_path):
    c = database()
    now = datetime(2026, 12, 12, 12, 1, tzinfo=timezone.utc)
    path = ep.seal_earliest_price('2026-12-12', now, root=tmp_path, conn=c)
    original = path.read_bytes()
    c.execute("UPDATE matches SET start_time_utc='2026-12-12T11:30:00+00:00'")
    c.execute("INSERT INTO match_results VALUES (1,10,'{\"retired\":true}')")
    ep.seal_earliest_price('2026-12-12', now, root=tmp_path, conn=c)
    assert path.read_bytes() == original
    row = ep.outcome_rows(c, root=tmp_path)[0]
    assert row['decision_id'] is None
    assert row['early_id'] == 1
    assert row['winner_a'] is None
    c.execute("UPDATE match_results SET score_json=?", (json.dumps({'retired': True, 'sets': [{'player_a_games': 6, 'player_b_games': 2}]}),))
    assert ep.outcome_rows(c, root=tmp_path)[0]['winner_a'] == 1
    c.execute("UPDATE match_results SET score_json='{\"walkover\":true}'")
    assert ep.outcome_rows(c, root=tmp_path)[0]['winner_a'] is None
    text = path.read_text().replace('"p_dec":', '"p_dec": 0, "other":')
    path.write_text(text)
    with pytest.raises(ValueError):
        ep.outcome_rows(c, root=tmp_path)


def test_no_backfill_and_empty_card(tmp_path):
    c = database()
    now = datetime(2026, 12, 14, 12, 5, tzinfo=timezone.utc)
    with pytest.raises(ValueError):
        ep.seal_earliest_price('2026-12-12', now, root=tmp_path, conn=c)
    path = ep.seal_earliest_price('2026-12-14', now, root=tmp_path, conn=c)
    assert json.loads(path.read_text())['count'] == 0
    assert ep.outcome_rows(c, root=tmp_path) == []


def test_milestone_freezes_once_and_retries_only_pending_notification(tmp_path, monkeypatch):
    monkeypatch.delenv("WC_TELEGRAM_DISABLE", raising=False)
    from contextlib import nullcontext
    from tennis_wc.publish import telegram
    from tennis_wc.select import earliest_price_eval
    import tennis_wc.store.db as db

    monkeypatch.setattr(db, 'get_connection', lambda: nullcontext(None))
    monkeypatch.setattr(ep, 'outcome_rows', lambda conn: [])
    calls = []
    verdict = {'verdict': 'PASS', 'evaluable': 1540, 'missing_rate': 0.2,
               'overall': {'mean': -0.05, 'ci_low': -0.1, 'ci_high': -0.01}}
    monkeypatch.setattr(earliest_price_eval, 'evaluate', lambda rows: calls.append(1) or verdict)
    sent = []
    def flaky_send(msg, audience):
        assert json.loads((tmp_path / telegram.FORWARD_STATE).read_text())['earliest_price:1540']['notification_pending']
        sent.append((msg, audience))
        return len(sent) > 1
    monkeypatch.setattr(telegram, 'notify', flaky_send)
    assert telegram.earliest_price_milestone(tmp_path) == 'PASS'
    state = json.loads((tmp_path / telegram.FORWARD_STATE).read_text())
    assert 'sent_at' not in state['earliest_price:1540']
    assert '通知失敗' in telegram._earliest_price_note(1, 2, state)
    verdict['verdict'] = 'REJECT'
    assert telegram.earliest_price_milestone(tmp_path) == 'PASS'
    assert telegram.earliest_price_milestone(tmp_path) is None
    assert calls == [1]
    assert len(sent) == 2 and sent[0] == sent[1] and sent[0][1] == 'primary'

    # 舊 state：發失敗嘅由凍結檔砌返訊息重發一次；發成功嘅唔郁。
    path = tmp_path / telegram.FORWARD_STATE
    path.write_text(json.dumps({'earliest_price:1540': {'verdict': 'PASS', 'sent_at': 'x', 'notify_failed': True}}))
    assert telegram.earliest_price_milestone(tmp_path) == 'PASS'
    assert telegram.earliest_price_milestone(tmp_path) is None
    assert len(sent) == 3 and sent[2] == sent[0] and 'notify_failed' not in path.read_text()
    path.write_text(json.dumps({'earliest_price:1540': {'verdict': 'PASS', 'sent_at': 'x'}}))
    assert telegram.earliest_price_milestone(tmp_path) is None and len(sent) == 3 and calls == [1]


def test_retired_without_sets_is_void(tmp_path):
    c = database()
    ep.seal_earliest_price('2026-12-12', datetime(2026, 12, 12, 12, 1, tzinfo=timezone.utc), root=tmp_path, conn=c)
    c.execute("INSERT INTO match_results VALUES (1,10,'{\"retired\":true}')")
    assert ep.outcome_rows(c, root=tmp_path)[0]['winner_a'] is None


def test_no_next_day_catchup_or_reseal(tmp_path):
    c = database()
    now = datetime(2026, 12, 12, 12, 1, tzinfo=timezone.utc)
    ep.seal_earliest_price('2026-12-12', now, root=tmp_path, conn=c)
    with pytest.raises(ValueError):
        ep.seal_earliest_price('2026-12-12', datetime(2026, 12, 13, 12, 1, tzinfo=timezone.utc), root=tmp_path, conn=c)
    c.execute("UPDATE matches SET start_time_utc='2026-12-14T02:00:00+00:00'")
    path = ep.seal_earliest_price('2026-12-13', datetime(2026, 12, 13, 12, 1, tzinfo=timezone.utc), root=tmp_path, conn=c)
    assert json.loads(path.read_text())['count'] == 0


def test_earlier_start_reselects_min_id(tmp_path):
    c = database()
    c.execute("UPDATE odds_snapshots SET fetched_at='2026-12-12T11:00:00+00:00' WHERE id=1")
    c.execute("INSERT INTO odds_snapshots VALUES (3,1,'Sportsbet','match_winner','2026-12-12T10:00:00+00:00',2.2,1.8)")
    ep.seal_earliest_price('2026-12-12', datetime(2026, 12, 12, 12, 1, tzinfo=timezone.utc), root=tmp_path, conn=c)
    c.execute("UPDATE matches SET start_time_utc='2026-12-12T10:30:00+00:00'")
    row = ep.outcome_rows(c, root=tmp_path)[0]
    assert row['early_id'] == 3
    assert row['p_early'] == pytest.approx(1.8 / 4.0)


def test_settled_at_comes_from_latest_result_observation(tmp_path):
    c = database()
    c.execute('DROP TABLE match_results')
    c.execute('CREATE TABLE match_results (id INTEGER, match_id INTEGER, winner_player_id INTEGER, score_json TEXT)')
    c.execute('CREATE TABLE result_observations (id INTEGER, result_id INTEGER, observed_at TEXT, observation_kind TEXT)')
    c.execute("INSERT INTO match_results VALUES (5,1,10,'{}')")
    c.executemany('INSERT INTO result_observations VALUES (?,?,?,?)', [(1,5,'2027-01-01T01:00:00Z','OBSERVED'), (2,5,'2027-01-02T01:00:00Z','OBSERVED')])
    ep.seal_earliest_price('2026-12-12', datetime(2026,12,12,12,1,tzinfo=timezone.utc), root=tmp_path, conn=c)
    assert ep.outcome_rows(c, root=tmp_path)[0]['settled_at'] == '2027-01-02T01:00:00Z'


def test_decision_requires_recorded_before_cutoff(tmp_path):
    c = database()
    c.execute('ALTER TABLE odds_snapshots ADD COLUMN created_at TEXT')
    c.execute("UPDATE odds_snapshots SET created_at='2026-12-12T11:00:00+00:00'")
    c.execute("UPDATE odds_snapshots SET created_at='2026-12-12T12:00:01+00:00' WHERE id=2")
    p = ep.seal_earliest_price('2026-12-12', datetime(2026,12,12,12,1,tzinfo=timezone.utc), root=tmp_path, conn=c)
    assert json.loads(p.read_text().splitlines()[1])['decision_id'] == 1


def test_no_recorded_timestamp_requires_sixty_second_margin(tmp_path):
    c = database()
    c.execute("UPDATE odds_snapshots SET fetched_at='2026-12-12T11:59:01+00:00' WHERE id=2")
    p = ep.seal_earliest_price('2026-12-12', datetime(2026,12,12,12,1,tzinfo=timezone.utc), root=tmp_path, conn=c)
    assert json.loads(p.read_text().splitlines()[1])['decision_id'] == 1


def test_superseded_excluded_before_and_after_seal(tmp_path):
    c = database()
    c.execute("ALTER TABLE matches ADD COLUMN fixture_status TEXT DEFAULT 'ACTIVE'")
    c.execute("UPDATE matches SET fixture_status='SUPERSEDED'")
    p = ep.seal_earliest_price('2026-12-12', datetime(2026,12,12,12,1,tzinfo=timezone.utc), root=tmp_path, conn=c)
    assert json.loads(p.read_text())['count'] == 0
    p.unlink()
    c.execute("UPDATE matches SET fixture_status='ACTIVE'")
    ep.seal_earliest_price('2026-12-12', datetime(2026,12,12,12,1,tzinfo=timezone.utc), root=tmp_path, conn=c)
    c.execute("UPDATE matches SET fixture_status='SUPERSEDED'")
    assert ep.outcome_rows(c, root=tmp_path) == []


def test_corrupt_verdict_rejudged_and_atomic(tmp_path, monkeypatch, caplog):
    monkeypatch.delenv("WC_TELEGRAM_DISABLE", raising=False)
    from contextlib import nullcontext
    from tennis_wc.publish import telegram
    from tennis_wc.select import earliest_price_eval
    import tennis_wc.store.db as db
    monkeypatch.setattr(db, 'get_connection', lambda: nullcontext(None))
    monkeypatch.setattr(ep, 'outcome_rows', lambda conn: [])
    result = {'verdict':'REJECT', 'evaluable':1540, 'missing_rate':0.2, 'overall':{'mean':0., 'ci_low':-.1, 'ci_high':.1}}
    monkeypatch.setattr(earliest_price_eval, 'evaluate', lambda rows: result)
    monkeypatch.setattr(telegram, 'notify', lambda *a, **kw: False)
    (tmp_path / 'earliest-price-verdict.json').write_text('{')
    real_replace = telegram.os.replace
    calls = []
    def replace(src, dst):
        calls.append((src, dst))
        data = json.loads(__import__('pathlib').Path(src).read_text())
        if dst.name == 'earliest-price-verdict.json':
            assert data == result
        else:
            assert dst.name == telegram.FORWARD_STATE
            assert data['earliest_price:1540']['verdict'] == 'REJECT'
            assert data['earliest_price:1540']['message']
        real_replace(src, dst)
    monkeypatch.setattr(telegram.os, 'replace', replace)
    assert telegram.earliest_price_milestone(tmp_path) == 'REJECT'
    assert {dst.name for _, dst in calls} == {'earliest-price-verdict.json', telegram.FORWARD_STATE}
    assert 'corrupt' in caplog.text.lower()
    state = json.loads((tmp_path / telegram.FORWARD_STATE).read_text())
    assert state['earliest_price:1540']['notification_pending'] is False
    assert state['earliest_price:1540']['suppressed_at']


def test_forward_board_note_displays_notification_failure():
    from tennis_wc.publish import telegram
    assert '通知失敗' in telegram._earliest_price_note(1, 2, {'earliest_price:1540': {'notify_failed': True}})


def test_legacy_pending_conflicting_evidence_alerts_once_and_retries(tmp_path, monkeypatch):
    from tennis_wc.publish import telegram
    path = tmp_path / telegram.FORWARD_STATE
    path.write_text(json.dumps({'earliest_price:1540': {'verdict': 'PASS', 'notify_failed': True}}))
    before = path.read_bytes()
    sent = []
    monkeypatch.setattr(telegram, 'notify', lambda msg, audience: sent.append(msg) or len(sent) > 1)
    telegram.earliest_price_milestone(tmp_path)
    (tmp_path / 'earliest-price-verdict.json').write_text('{"verdict":"REJECT"}')
    for _ in range(2):
        telegram.earliest_price_milestone(tmp_path)
    assert len(sent) == 2 and all('證據' in m and len(m.splitlines()) <= 5 for m in sent)
    assert path.read_bytes() == before
