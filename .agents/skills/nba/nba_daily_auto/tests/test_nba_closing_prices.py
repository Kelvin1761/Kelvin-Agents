"""Incremental postgame takes a single, isolated, two-sided pre-tip observation."""
import hashlib
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import nba_daily_schedule as schedule
import nba_featured_clv
import nba_market_ledger as ledger
from nba_daily_auto import nba_ou_sgm
from services import nba_tracking

DAY = '2027-01-01'
TAG = 'MIA_OKC'
TIP = datetime(2027, 1, 1, 1, tzinfo=timezone.utc)
BOOK = TIP + timedelta(minutes=10)
SNAP = '20261231-210025-403320'


@pytest.fixture
def card(tmp_path, monkeypatch):
    day_folder = tmp_path / f'{DAY} NBA Analysis'
    snapshot = day_folder / '_prediction_snapshots' / SNAP
    snapshot.mkdir(parents=True)
    seal = {'games': {TAG: {'event_id': TAG, 'start_utc': TIP.isoformat()}},
            'candidates': {TAG: {'sportsbet_event_id': '123', 'times': {'sportsbet': BOOK.isoformat()}}}}
    def save_manifest(**fields):
        raw = json.dumps(seal).encode()
        name = 'Tip_Off_Times.sealed.json'
        (snapshot / name).write_bytes(raw)
        manifest = dict(sport='nba', append_only=True, target_date=DAY, snapshot_role='production',
                        created_at='2026-12-31T21:00:25+11:00', game_tags=[TAG],
                        files=[dict(name=name, bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest())])
        (snapshot / 'manifest.json').write_text(json.dumps({**manifest, **fields}))
    save_manifest()
    picks = [dict(game_tag=TAG, snapshot_id=SNAP, day=DAY, sportsbet_event_id=123)]
    monkeypatch.setattr(nba_tracking, 'export_tracking', lambda *a, **kw: {
        'status': 'valid', 'target_date': DAY, 'featured_records': picks})
    monkeypatch.setattr(schedule, 'live_dir', lambda day: tmp_path / f'{day} NBA Analysis')
    monkeypatch.setattr(schedule, 'NBA_ANALYSIS', tmp_path)
    monkeypatch.setenv(ledger.ENV_ROOT, str(tmp_path))
    clock = [TIP - timedelta(minutes=10)]
    monkeypatch.setattr(schedule, 'now_sydney', lambda: clock[0].astimezone(schedule.SYDNEY))
    changes = {}
    def fetch(args, *, timeout):
        assert args[-2:] == ['--required-tag', TAG]
        folder = Path(args[args.index('--outdir') + 1])
        assert folder != day_folder
        odds = dict(away_team='MIA', home_team='OKC', event_start_time=BOOK.isoformat(),
                    target_analysis_date=DAY, sportsbet_event_id=123,
                    two_way_capture={'group_api': 'ok'}, captured_at_utc=clock[0].isoformat(),
                    player_props={'points': {'Player': {'lines': {'10': 1.5}}}},
                    player_props_two_way={'points': {'Player': {'19.5': {'over': 1.85, 'under': 2.0}}}})
        (folder / f'Sportsbet_Odds_{TAG}.json').write_text(json.dumps({**odds, **changes}))
        return SimpleNamespace(returncode=0, stdout='', stderr='')
    run = Mock(side_effect=fetch)
    monkeypatch.setattr(schedule, '_run', run)
    log = Mock()
    log.path = tmp_path / 'logs' / 'poll.json'
    return SimpleNamespace(poll=lambda: schedule._closing_prices_step(DAY, log), data=tmp_path,
                           folder=day_folder, run=run, fetch=fetch, clock=clock, log=log,
                           changes=changes, picks=picks, seal=seal, snapshot=snapshot, save=save_manifest,
                           output=tmp_path / 'ledger' / 'closing' / DAY / f'{TAG}.jsonl')


@pytest.mark.parametrize('seconds,expected', [(961, False), (960, True), (1, True), (0, False), (-1, False)])
def test_window_boundaries(card, seconds, expected):
    card.clock[0] = TIP - timedelta(seconds=seconds)
    card.poll()
    assert card.run.call_count == int(expected)
    assert card.output.is_file() == expected


def test_repeat_and_frozen_readers(card):
    path = ledger.ledger_path(card.data, DAY)
    path.parent.mkdir()
    row = dict(row_type='price_obs', price_source='ou_two_way', game_tag=TAG, player='Player', market='pts',
               side='over', ou_line=19.5, price=1.9, complement_price=1.9, tip_off=TIP.isoformat(),
               post_tip=False, late_write=False, tip_unknown=False, captured_at=(TIP - timedelta(hours=2)).isoformat())
    path.write_text(json.dumps(row) + '\n')
    original = path.read_bytes()
    clv = nba_featured_clv.day_quotes(path)
    card.poll()
    first = card.output.read_bytes()
    card.clock[0] += timedelta(minutes=1)
    card.poll()
    assert card.run.call_count == 1 and card.output.read_bytes() == first
    r, = map(json.loads, first.splitlines())
    assert (r['row_type'], r['snapshot_role'], r['snapshot_id'], r['price_source']) == ('price_obs', 'closing', SNAP, 'ou_two_way')
    assert (r['price'], r['complement_price'], r['ou_line'], r['line']) == (1.85, 2, 19.5, 20)
    assert r['tip_off'] == TIP.isoformat() and r['captured_at'] == (TIP - timedelta(minutes=10)).isoformat()
    assert ledger._pre_tip(r) and r['capture_source'] == 'captured_at_utc'
    assert path.read_bytes() == original and nba_featured_clv.day_quotes(path) == clv
    assert ledger.read_rows(card.data, DAY) == [row]
    assert list(card.folder.iterdir()) == [card.snapshot.parent]


@pytest.mark.parametrize('change', [
    {'sportsbet_event_id': 999}, {'target_analysis_date': '2026-12-31'}, {'away_team': 'LAL'},
    {'captured_at_utc': None}, {'captured_at_utc': (TIP - timedelta(hours=1)).isoformat()},
    {'captured_at_utc': TIP.isoformat()}, {'event_start_time': TIP.isoformat()},
    {'two_way_capture': {'group_api': 'skipped_live'}}, {'player_props_two_way': {}},
    {'player_props_two_way': {'points': {'Player': {'19.5': {'over': 1.9}}}}},
])
def test_invalid_price_can_retry(card, change):
    card.changes.update(change)
    card.poll()
    assert card.run.call_count == 1 and not card.output.exists()
    assert card.log.step.call_args.kwargs.get('reason')
    card.changes.clear()
    card.poll()
    assert card.output.exists() and card.run.call_count == 2


def test_fetch_error_and_response_crossing_tip(card):
    card.run.side_effect = TimeoutError('fetch_timeout')
    card.poll()
    assert not card.output.exists() and 'timeout' in str(card.log.step.call_args).lower()
    def late(*args, **kwargs):
        result = card.fetch(*args, **kwargs)
        card.clock[0] = TIP
        return result
    card.run.side_effect = late
    card.poll()
    card.poll()
    assert not card.output.exists() and card.run.call_count == 2


@pytest.mark.parametrize('fields', [{'snapshot_role': 'final_refresh'}, {'snapshot_role': 'warmup'},
    {'blocked_game_tags': [TAG]}, {'game_tags': []}, {'created_at': '2026-12-31T19:00:00+11:00'}])
def test_only_formal_published_games(card, fields):
    card.save(**fields)
    card.poll()
    card.run.assert_not_called()


def test_empty_card_and_selected_ou_sgm_only(card):
    card.picks.clear()
    card.poll()
    card.run.assert_not_called()
    folder = card.data / 'forward'
    folder.mkdir()
    path = folder / nba_ou_sgm.FILES[nba_ou_sgm.OVER]
    legs = [dict(player=f'P{i}', market='pts', side='over', ou_line=19.5, p_model=.6,
                 p_fair=.5, edge=.1, price=1.9) for i in range(3)]
    row = dict(day=DAY, row_type='decision', status='selected', game_tag=TAG, ticket_id='id',
               snapshot_id=SNAP, sportsbet_event_id='123', price=4, p_win=.3, p_one_miss=.2,
               ev=.2, ev_return=.3, legs=legs)
    for overrides in ({'row_type': 'quote_attempt'}, {'status': 'skipped'}, {'snapshot_id': 'another'},
                      {'legs': []}, {'sportsbet_event_id': '321'}):
        path.write_text(json.dumps({**row, **overrides}) + '\n')
        card.poll()
        card.run.assert_not_called()
    path.write_text(json.dumps(row) + '\n')
    card.poll()
    assert card.output.is_file()


def test_tampered_or_missing_tip(card):
    (card.snapshot / 'Tip_Off_Times.sealed.json').write_text('{}')
    card.poll()
    card.seal['games'].clear()
    card.save()
    card.poll()
    card.run.assert_not_called()
    assert card.log.step.called


def test_reserved_pregame_slots_and_budget():
    import nba_closing_prices as closing
    for hour, minute in [(21, 0), (21, 45), (6, 30), (8, 30), (10, 0), (11, 30), (13, 0)]:
        slot = datetime(2027, 1, 1, hour, minute, tzinfo=schedule.SYDNEY).astimezone(timezone.utc)
        tip = slot + timedelta(minutes=5)
        assert closing._fetch_budget(slot, tip) <= 0
        assert closing._fetch_budget(slot + timedelta(seconds=59), tip) <= 0
        before = slot - timedelta(seconds=10)
        assert 0 < closing._fetch_budget(before, tip) < (slot - before).total_seconds()
        assert closing._fetch_budget(slot + timedelta(minutes=1), tip) > 0


def test_retry_snapshot_and_cross_sydney_midnight(card, monkeypatch):
    # Same event, production retry first published it at 21:45 the previous day.
    retry = card.snapshot.with_name('20261231-214500-000000')
    tip = datetime(2026, 12, 31, 13, 5, tzinfo=timezone.utc)  # 00:05 AEDT on Jan 1
    card.seal['games'][TAG]['start_utc'] = tip.isoformat()
    card.seal['candidates'][TAG]['times']['sportsbet'] = tip.isoformat()
    card.save(created_at='2026-12-31T21:45:00+11:00', completeness='partial', blocked_game_tags=['BKN_SAC'])
    card.snapshot.rename(retry)
    card.picks[0]['snapshot_id'] = retry.name
    card.changes['event_start_time'] = tip.isoformat()
    card.clock[0] = tip - timedelta(minutes=15)
    schedule._closing_prices_step('2026-12-31', card.log)
    row = json.loads(card.output.read_text())
    assert (row['snapshot_id'], row['tip_off'], row['target_date']) == (retry.name, tip.isoformat(), DAY)


@pytest.mark.parametrize('start', ['2027-04-03T16:06:00+00:00', '2027-10-02T16:06:00+00:00'])
def test_utc_window_across_clock_change(card, start):
    tip = datetime.fromisoformat(start)
    local = tip.astimezone(schedule.SYDNEY)
    day = local.date().isoformat()
    card.folder.rename(card.data / f'{day} NBA Analysis')
    folder = card.data / f'{day} NBA Analysis' / '_prediction_snapshots' / SNAP
    manifest_path = folder / 'manifest.json'
    manifest = json.loads(manifest_path.read_bytes())
    manifest.update(target_date=day, created_at=local.replace(hour=21, minute=0) - timedelta(days=1))
    manifest['created_at'] = manifest['created_at'].isoformat()
    seal = card.seal
    seal['games'][TAG]['start_utc'] = start
    seal['candidates'][TAG]['times']['sportsbet'] = start
    raw = json.dumps(seal).encode()
    (folder / 'Tip_Off_Times.sealed.json').write_bytes(raw)
    manifest['files'][0].update(sha256=hashlib.sha256(raw).hexdigest(), bytes=len(raw))
    manifest_path.write_text(json.dumps(manifest))
    card.picks[0]['day'] = day
    card.clock[0] = tip - timedelta(minutes=16)
    assert card.clock[0].astimezone(schedule.SYDNEY).utcoffset() != local.utcoffset()
    card.changes.update(target_analysis_date=day, event_start_time=start)
    from services import nba_tracking
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(nba_tracking, 'export_tracking', lambda *a, **kw: {
            'status': 'valid', 'target_date': day, 'featured_records': card.picks})
        schedule._closing_prices_step(day, card.log)
    row = json.loads((card.data / 'ledger' / 'closing' / day / f'{TAG}.jsonl').read_text())
    assert row['captured_at'] == card.clock[0].isoformat() and row['tip_off'] == start


def test_legacy_forward_counts_and_last_price_rows(card):
    from importlib.util import module_from_spec, spec_from_file_location
    from shared_wong_choi.closing_value import nba_quotes
    spec = spec_from_file_location('frozen_mt_closing_test',
        schedule.PROJECT_ROOT / 'docs/experiments/patches/nba_forward_mt/evaluate.py')
    forward = module_from_spec(spec)
    spec.loader.exec_module(forward)
    path = ledger.ledger_path(card.data, DAY)
    path.parent.mkdir()
    row = dict(target_date=DAY, row_type='price_obs', price_source='ou_two_way', game_tag=TAG,
               player='Player', market='pts', line=20, ou_line=19.5, side='over', price=1.91,
               complement_price=1.88, tip_off=TIP.isoformat(), captured_at=(TIP-timedelta(hours=1)).isoformat(),
               post_tip=False, late_write=False, tip_unknown=False)
    path.write_text(json.dumps(row) + '\n')
    bet = {'ref': row, 'side': 'over'}
    def read():
        return (forward.load(path.parent), forward.status(path.parent, card.data),
                nba_quotes(path.parent, DAY, bet), nba_featured_clv.day_quotes(path))
    before = read()
    assert before[0]['price_obs'] == [row] and before[2][0]['price'] == 1.91
    card.poll()
    assert card.output.is_file() and read() == before


def test_concurrent_attempts_only_fetch_once(card):
    def overlap(*args, **kwargs):
        # Second checkout / manual retry could have a different scheduler lock.
        if card.run.call_count == 1:
            card.poll()
        return card.fetch(*args, **kwargs)
    card.run.side_effect = overlap
    card.poll()
    assert card.output.is_file() and card.run.call_count == 1


def test_keep_settlement_status_on_closing_log_failure(card, monkeypatch):
    import nba_closing_prices
    monkeypatch.setattr(nba_closing_prices, 'record', Mock(side_effect=ValueError('bad capture')))
    card.log.step.side_effect = OSError('cannot write diagnostic')
    card.poll()  # must not raise
    assert card.log.step.called and not card.output.exists()


def test_existing_incremental_entry_settles_first_and_honours_held_lock(card, monkeypatch):
    from shared_wong_choi.scheduler_runtime import LockSpec, lease
    state = card.data / 'state'
    state.mkdir()
    monkeypatch.setattr(schedule, 'STATE_DIR', state)
    monkeypatch.setattr(schedule, 'RunLog', lambda *args: card.log)
    monkeypatch.setattr(sys, 'argv', ['test', '--mode', 'postgame', '--incremental-results', '--date', DAY])
    order = []
    def settle(*args):
        order.append('settle')
        return 'unchanged'
    def fetch(*args, **kwargs):
        order.append('book')
        raise OSError('book unavailable')
    monkeypatch.setattr(schedule, 'run_results_refresh', settle)
    monkeypatch.setattr(schedule, '_run', fetch)
    for name in ('run_pregame', 'run_postgame', '_deploy', '_check_featured_availability', 'notify_once'):
        monkeypatch.setattr(schedule, name, Mock(side_effect=AssertionError(name)))
    with lease(LockSpec(state / 'nba_daily_schedule.lock')):
        assert schedule.main() == 0
        assert not order
    assert schedule.main() == 0 and order == ['settle', 'book']
    card.log.finish.assert_called_once_with('unchanged')
    assert not card.output.exists()
    # 結算失敗：收市價照抓，班次照舊報失敗
    order.clear()
    def broken(*args, **kwargs):
        order.append('settle')
        raise schedule.TemporaryFailure('espn down')
    monkeypatch.setattr(schedule, 'run_results_refresh', broken)
    monkeypatch.setattr(schedule, 'notify_once', Mock(return_value=False))
    card.log.payload = {'errors': [], 'steps': []}
    assert schedule.main() == 75 and order == ['settle', 'book']


def test_manual_price_import_cannot_turn_old_odds_into_a_closing_sample(card):
    p = card.folder / f'Sportsbet_Odds_{TAG}.json'
    p.write_text(json.dumps(dict(target_analysis_date=DAY, extraction_time='2027-01-01 11:00:00',
        event_start_time=TIP.isoformat(), player_props_two_way={'points': {'P': {'9.5': {'over': 2, 'under': 1.9}}}})))
    rows = ledger.price_rows_from_odds(p, DAY, event_starts=None, recorded_at=TIP,
                                     context='closing')
    assert len(rows) == 1 and 'snapshot_role' not in rows[0]  # context is an existing free-form CLI label
    assert rows[0]['capture_source'] == 'extraction_time' and not card.output.exists()


def test_poll_crosses_tip_marks_only_a_missing_selected_game(card):
    card.clock[0] = TIP - timedelta(minutes=17)
    card.poll()
    card.clock[0] = TIP
    pick = card.picks.pop()
    card.poll()
    missed = card.output.with_suffix('.missed.json')
    assert not missed.exists()
    card.picks.append({**pick, 'sportsbet_event_id': '456'})
    card.poll()
    assert not missed.exists()
    card.picks[:] = [pick]
    card.poll()
    receipt = json.loads(missed.read_bytes())
    assert (receipt['game_tag'], receipt['snapshot_id'], receipt['tip_off']) == (TAG, SNAP, TIP.isoformat())
    stamp = missed.stat().st_mtime_ns
    card.poll()
    assert missed.stat().st_mtime_ns == stamp and not card.output.exists()
    card.run.assert_not_called()


def test_slow_production_requires_a_bound_run_before_capture(card, monkeypatch):
    start = '2026-12-31T21:45:00+11:00'
    saved = '2026-12-31T22:05:00+11:00'
    end = '2026-12-31T22:06:00+11:00'
    card.save(domain='nba', created_at=saved, completeness='partial')
    control = card.data / 'control'
    monkeypatch.setenv('WONGCHOI_CONTROL_STATE_ROOT', str(control))
    card.poll()
    card.run.assert_not_called()
    assert card.log.step.call_args.kwargs['reason'] == 'production_run_unverified'

    attempt = control / 'runs' / 'nba' / DAY / 'pregame' / '21%3A45' / 'attempt-1.json'
    attempt.parent.mkdir(parents=True)
    source = dict(target_date=DAY, status='partial')
    attempt.write_text(json.dumps(dict(schema_version='wong-choi-run-manifest/v1',
        domain='nba', mode='pregame', target_date=DAY, scheduled_slot='21:45', attempt=1,
        state='partial', started_at=start, completed_at=end, operations=[
            dict(operation='predict', status='partial', detail=dict(source_payload=source))])))
    log = card.log.path.with_name('run-20261231-214500-pregame.json')
    log.parent.mkdir()
    steps = [dict(step='schedule', status='ok', freshness_role='production', games=2, at=start),
             dict(step='prediction_snapshot', status='partial', snapshot=str(card.snapshot), at=saved)]
    run = dict(mode='pregame', target_date=DAY, status='partial', started_at=start,
               completed_at=end, steps=steps)
    log.write_text(json.dumps({**run, 'target_date': '2026-12-31'}))
    card.poll()
    card.run.assert_not_called()
    log.write_text(json.dumps(run))
    card.poll()
    card.poll()
    assert card.run.call_count == 1 and json.loads(card.output.read_text())['snapshot_id'] == SNAP
    from nba_daily_auto.nba_sgm_edge import _eligible_21_snapshot
    assert _eligible_21_snapshot(DAY, card.snapshot, now=card.clock[0], require_current_in_window=False) is None
