import json
import hashlib

import pytest
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[1]))
sys.path.insert(0, str(HERE.parents[2]))
sys.path.insert(0, str(HERE.parents[5] / 'Horse_Racing_Dashboard' / 'backend'))

import nba_featured_shadow_record as shadow
import nba_daily_schedule as schedule
from services import nba_published_analysis


@pytest.mark.parametrize('record_time, expected', [
    (datetime(2026, 12, 16, 0, 59, tzinfo=timezone.utc), 'recorded'),
    (datetime(2026, 12, 16, 1, 0, tzinfo=timezone.utc), 'after_tip'),
])
def test_partial_schedule_records_only_before_tip(tmp_path, monkeypatch, record_time, expected):
    folder, snapshot, report, odds = prepare_day(tmp_path, monkeypatch)
    pick = {'player': 'P', 'market': 'pts', 'ou_line': 9.5, 'side': 'over', 'price': 2.0, 'edge': .1}
    (snapshot / (report.name + '.market_legs.json')).write_text(json.dumps({
        'featured': [pick], 'legs': [], 'two_way_legs': [],
    }))
    monkeypatch.setattr(nba_published_analysis, 'verified_published_reports', lambda *a, **k: [
        ('A_B', report, odds, '2026-12-15T01:00:00+00:00')])
    monkeypatch.setattr('services.nba_tracking.export_tracking', lambda *_, cards_only, target_date: {
        'status': 'valid', 'featured_records': [{'day': '2026-12-15', 'tracking_kind': 'featured',
            'game_tag': 'A_B', 'odds': 2.0, 'legs': [pick]}]})

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return record_time

    class Log:
        def __init__(self):
            self.steps = []

        def step(self, name, status, **kwargs):
            self.steps.append((name, status))

    monkeypatch.setattr(shadow, 'datetime', Clock)
    monkeypatch.setattr(schedule, 'NBA_ANALYSIS', tmp_path)
    monkeypatch.setattr(schedule, 'live_dir', lambda *_: folder)
    monkeypatch.setattr(schedule, 'latest_snapshot', lambda *a, **k: None)
    monkeypatch.setattr(schedule, 'refresh_sportsbet_odds', lambda *a, **k: None)
    monkeypatch.setattr(schedule, '_check_featured_availability', lambda *a, **k: None)
    def blocked(*args, **kwargs):
        raise schedule.AnalysisGamesBlocked(['C_D'], ['A_B'])
    monkeypatch.setattr(schedule, '_run_orchestrator_refresh', blocked)
    monkeypatch.setattr(schedule, '_freeze_partial_snapshot', lambda *a, **k: snapshot)
    monkeypatch.setattr(schedule, '_ladbrokes_step', lambda *a, **k: None)
    monkeypatch.setattr(schedule, 'send_partial_betting_card', lambda *a, **k: None)
    log = Log()
    before = datetime(2026, 12, 16, 0, 50, tzinfo=timezone.utc)
    events = {'A_B': datetime(2026, 12, 16, 1, tzinfo=timezone.utc),
              'C_D': datetime(2026, 12, 16, 2, tzinfo=timezone.utc)}
    with pytest.raises(schedule.TemporaryFailure, match='partial_snapshot_frozen'):
        schedule.run_pregame('2026-12-15', log, at=before, schedule_events=(events, True))
    assert ('featured_shadow_record', expected) in log.steps
    path = tmp_path / 'research/featured_shadow/2026-12-15.json'
    assert path.exists() == (expected == 'recorded')
    if path.exists():
        decision = json.loads(path.read_text())
        assert decision['baseline'][0]['game_tag'] == 'A_B'
        assert decision['missing'] == [{'game_tag': 'C_D', 'reason': 'missing_partial_snapshot'}]



def write_manifest(snapshot, tags, *, partial=False, official='2026-12-16T01:00:00+00:00'):
    seal = json.dumps({'games': {tag: {'start_utc': official} for tag in tags}}).encode()
    (snapshot / 'Tip_Off_Times.sealed.json').write_bytes(seal)
    (snapshot / 'manifest.json').write_text(json.dumps({
        'snapshot_role': 'production', 'game_tags': tags,
        'completeness': 'partial' if partial else 'complete',
        'blocked_game_tags': ['C_D'] if partial else [],
        'files': [{'name': 'Tip_Off_Times.sealed.json', 'sha256': hashlib.sha256(seal).hexdigest(), 'bytes': len(seal)}],
    }))


def prepare_day(tmp_path, monkeypatch):
    folder = tmp_path / 'live'
    snapshot = folder / '_prediction_snapshots' / 'partial'
    snapshot.mkdir(parents=True)
    write_manifest(snapshot, ['A_B'], partial=True)
    report = snapshot / 'Game_A_B_Full_Analysis.md'
    report.write_text('')
    odds = snapshot / 'Sportsbet_Odds_A_B.json'
    odds.write_text(json.dumps({'event_start_time': '2026-12-16T01:10:00+00:00'}))
    (snapshot / (report.name + '.market_legs.json')).write_text(json.dumps({'featured': [], 'legs': [], 'two_way_legs': []}))
    monkeypatch.setattr('services.nba_tracking.export_tracking', lambda *_, cards_only, target_date: {'status': 'valid', 'featured_records': []})
    return folder, snapshot, report, odds


def test_official_tip_blocks_late_book_and_unsealed_time(tmp_path, monkeypatch):
    folder, snapshot, report, odds = prepare_day(tmp_path, monkeypatch)
    monkeypatch.setattr(nba_published_analysis, 'verified_published_reports', lambda *a, **k: [('A_B', report, odds, '2026-12-15T01:00:00+00:00')])
    assert shadow.record('2026-12-15', folder, snapshot, tmp_path, None, now=datetime(2026, 12, 16, 1, 5, tzinfo=timezone.utc)) == 'after_tip'
    assert not (tmp_path / 'research/featured_shadow/2026-12-15.json').exists()
    (snapshot / 'Tip_Off_Times.sealed.json').write_text('{}')
    with pytest.raises(ValueError, match='unverified sealed'):
        shadow.record('2026-12-15', folder, snapshot, tmp_path, None, now=datetime(2026, 12, 15, tzinfo=timezone.utc))


def test_partial_replaced_only_by_complete_before_all_tips(tmp_path, monkeypatch):
    folder, partial, report, odds = prepare_day(tmp_path, monkeypatch)
    full = folder / '_prediction_snapshots' / 'full'
    full.mkdir()
    write_manifest(full, ['A_B', 'C_D'])
    publications = [('A_B', report, odds, '2026-12-15T01:00:00+00:00')]
    for tag in ('A_B', 'C_D'):
        r = full / f'Game_{tag}_Full_Analysis.md'
        r.write_text('')
        o = full / f'Sportsbet_Odds_{tag}.json'
        o.write_text(odds.read_text())
        (full / (r.name + '.market_legs.json')).write_text(json.dumps({'featured': [], 'legs': [], 'two_way_legs': []}))
        publications.append((tag, r, o, '2026-12-15T02:00:00+00:00'))
    monkeypatch.setattr(nba_published_analysis, 'verified_published_reports', lambda *a, **k: publications)
    now = datetime(2026, 12, 15, tzinfo=timezone.utc)
    assert shadow.record('2026-12-15', folder, partial, tmp_path, None, now=now) == 'recorded'
    path = tmp_path / 'research/featured_shadow/2026-12-15.json'
    original = json.loads(path.read_text())
    assert original['missing'] == [{'game_tag': 'C_D', 'reason': 'missing_partial_snapshot'}]
    assert shadow.record('2026-12-15', folder, full, tmp_path, None, now=datetime(2026, 12, 16, 1, 0, tzinfo=timezone.utc)) == 'already_recorded'
    assert json.loads(path.read_text()) == original
    first_row = publications.pop(0)  # 首發內容損毀，核實器只交到後來嘅檔
    with pytest.raises(ValueError, match='previous publication'):
        shadow.record('2026-12-15', folder, full, tmp_path, None, now=now)
    assert json.loads(path.read_text()) == original
    publications.insert(0, first_row)
    assert shadow.record('2026-12-15', folder, full, tmp_path, None, now=now) == 'recorded'
    assert json.loads(path.read_text())['missing'] == []
    assert shadow.record('2026-12-15', folder, partial, tmp_path, None, now=now) == 'already_recorded'

def test_immutable_record_and_shared_settlement(tmp_path, monkeypatch):
    day = '2026-12-15'
    folder = tmp_path / 'live'
    snapshot = folder / '_prediction_snapshots' / 'one'
    snapshot.mkdir(parents=True)
    write_manifest(snapshot, ['A_B'])
    report = snapshot / 'Game_A_B_Full_Analysis.md'
    report.write_text('')
    odds = snapshot / 'Sportsbet_Odds_A_B.json'
    odds.write_text(json.dumps({'event_start_time': '2026-12-16T01:00:00+00:00'}))
    pick = {'player': 'P', 'market': 'pts', 'ou_line': 9.5, 'side': 'over', 'price': 2.0, 'edge': .1}
    side = {'featured': [pick], 'legs': [{'player': 'P', 'market': 'pts', 'line': 10, 'explain': {'expect': {'mu': 11}}}],
            'two_way_legs': [{'player': 'P', 'market': 'pts', 'line': 9.5, 'side': s, 'price': 2.0, 'p_final': p} for s, p in [('over', .6), ('under', .4)]]}
    (snapshot / (report.name + '.market_legs.json')).write_text(json.dumps(side))
    monkeypatch.setattr(nba_published_analysis, 'verified_published_reports', lambda *a, **k: [('A_B', report, odds, '2026-12-15T01:00:00+00:00')])
    monkeypatch.setattr('services.nba_tracking.export_tracking', lambda *_, cards_only, target_date: {'status': 'valid', 'featured_records': [
        {'day': day, 'tracking_kind': 'featured', 'game_tag': 'A_B', 'odds': 2.0, 'legs': [pick]}]})
    now = datetime(2026, 12, 15, tzinfo=timezone.utc)
    assert shadow.record(day, folder, snapshot, tmp_path, None, now=now) == 'recorded'
    path = tmp_path / 'research/featured_shadow' / f'{day}.json'
    before = path.read_bytes()
    assert shadow.record(day, folder, snapshot, tmp_path, None, now=now) == 'already_recorded'
    ledger = tmp_path / 'ledger'
    ledger.mkdir()
    (ledger / f'{day}.jsonl').write_text(json.dumps({'target_date': day, 'row_type': 'settlement', 'game_tag': 'A_B', 'player': 'P', 'market': 'pts', 'outcome': 'hit', 'actual': 12, 'settled_at': '2026-12-15T00:00:00+00:00', 'results_sha256': 'a' * 64}) + '\n')
    # Verification compares against the real current time.
    monkeypatch.setattr('services.nba_tracking._verified_settlement', lambda row: True)
    assert shadow.settle(day, tmp_path, ledger, [folder]) == 'settled'
    assert path.read_bytes() == before
    result = json.loads(path.with_name(f'{day}.results.json').read_text())
    assert [result['arms'][arm][0]['state'] for arm in ('baseline', 'buffer_ge_0_5', 'ou_balanced')] == ['won'] * 3
    (folder / shadow.availability_file('ou_balanced')).write_text(json.dumps({
        'A_B': {'pick': ['P', 'pts', 9.5, 'over'], 'withdrawn_at': '2026-12-15T03:00:00+00:00'}}))
    shadow.settle(day, tmp_path, ledger, [folder])
    result = json.loads(path.with_name(f'{day}.results.json').read_text())
    assert result['arms']['ou_balanced'][0]['state'] == 'won'  # 已結清，後來資料唔覆寫
    assert result['arms']['baseline'][0]['state'] == 'won'


def test_started_game_is_missing_but_later_game_can_be_recorded(tmp_path, monkeypatch):
    folder, snapshot, first_report, first_odds = prepare_day(tmp_path, monkeypatch)
    write_manifest(snapshot, ['A_B', 'C_D'])
    seal_path = snapshot / 'Tip_Off_Times.sealed.json'
    seal = json.loads(seal_path.read_text())
    seal['games']['C_D']['start_utc'] = '2026-12-16T02:00:00+00:00'
    seal_path.write_text(json.dumps(seal))
    manifest_path = snapshot / 'manifest.json'
    manifest = json.loads(manifest_path.read_text())
    raw = seal_path.read_bytes()
    manifest['files'][0].update(sha256=hashlib.sha256(raw).hexdigest(), bytes=len(raw))
    manifest_path.write_text(json.dumps(manifest))
    report = snapshot / 'Game_C_D_Full_Analysis.md'
    report.write_text('')
    odds = snapshot / 'Sportsbet_Odds_C_D.json'
    odds.write_text(json.dumps({'event_start_time': '2026-12-16T02:00:00+00:00'}))
    (snapshot / (report.name + '.market_legs.json')).write_text(json.dumps({'featured': [], 'legs': [], 'two_way_legs': []}))
    monkeypatch.setattr(nba_published_analysis, 'verified_published_reports', lambda *a, **k: [
        ('A_B', first_report, first_odds, '2026-12-15T01:00:00+00:00'),
        ('C_D', report, odds, '2026-12-15T01:00:00+00:00')])
    assert shadow.record('2026-12-15', folder, snapshot, tmp_path, None,
                         now=datetime(2026, 12, 16, 1, 5, tzinfo=timezone.utc)) == 'recorded'
    decision = json.loads((tmp_path / 'research/featured_shadow/2026-12-15.json').read_text())
    assert decision['missing'] == [{'game_tag': 'A_B', 'reason': 'after_tip'}]


def _record_and_settle_v1(tmp_path, monkeypatch):
    folder, snapshot, report, odds = prepare_day(tmp_path, monkeypatch)
    v1 = {'rule': 'nba-featured-ou-v1', 'player': 'P', 'market': 'pts', 'ou_line': 9.5,
          'side': 'over', 'price': 2.0, 'edge': .1}
    (snapshot / (report.name + '.market_legs.json')).write_text(json.dumps({
        'featured': [], 'featured_v1_shadow': [v1], 'legs': [], 'two_way_legs': []}))
    monkeypatch.setattr(nba_published_analysis, 'verified_published_reports', lambda *a, **k: [
        ('A_B', report, odds, '2026-12-15T01:00:00+00:00')])
    assert shadow.record('2026-12-15', folder, snapshot, tmp_path, None,
                         now=datetime(2026, 12, 15, tzinfo=timezone.utc)) == 'recorded'
    decision = json.loads((tmp_path / 'research/featured_shadow/2026-12-15.json').read_text())
    assert decision['baseline'] == []
    assert decision['arms']['v1_shadow'][0]['player'] == 'P'
    ledger = tmp_path / 'ledger'
    ledger.mkdir()
    (ledger / '2026-12-15.jsonl').write_text(json.dumps({
        'target_date': '2026-12-15', 'row_type': 'settlement', 'game_tag': 'A_B',
        'player': 'P', 'market': 'pts', 'outcome': 'hit', 'actual': 12}) + '\n')
    monkeypatch.setattr('services.nba_tracking._verified_settlement', lambda row: True)
    assert shadow.settle('2026-12-15', tmp_path, ledger, [folder]) == 'settled'
    result = json.loads((tmp_path / 'research/featured_shadow/2026-12-15.results.json').read_text())
    assert result['arms']['baseline'] == []
    assert result['arms']['v1_shadow'][0]['state'] == 'won'
    return decision


def test_v2_and_v1_shadow_are_recorded_and_settled_separately(tmp_path, monkeypatch):
    decision = _record_and_settle_v1(tmp_path, monkeypatch)
    assert decision['unknown_buffer'][0]['player'] == 'P'



def test_stopped_strategy_arms_keep_the_v2_rollback_monitor_fed(tmp_path, monkeypatch):
    """EXP-20261223-06：停緩衝／平衡，但 baseline 同 v1_shadow 一定要照記照結算。"""
    monkeypatch.setattr(shadow, 'STOPPED_FROM', '2026-12-15')
    decision = _record_and_settle_v1(tmp_path, monkeypatch)
    result = json.loads((tmp_path / 'research/featured_shadow/2026-12-15.results.json').read_text())
    assert set(decision['arms']) == {'v1_shadow'}
    assert set(result['arms']) == {'baseline', 'v1_shadow'}


def test_availability_one_arm_failure_does_not_block_other_arms(tmp_path, monkeypatch):
    import pytest
    import nba_featured_availability as availability
    path = tmp_path / 'research/featured_shadow/2026-12-24.json'
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({'arms': {'v1_shadow': [{}], 'v2_card': [{}], 'v3_card': [{}]}}))
    calls = []
    def check(*args, filename, **kwargs):
        calls.append(filename)
        if 'v1_shadow' in filename:
            raise PermissionError('denied')
    monkeypatch.setattr(availability, 'check', check)
    with pytest.raises(OSError, match='v1_shadow'):
        shadow.check_availability('2026-12-24', tmp_path, tmp_path, set(), datetime.now(timezone.utc))
    assert calls == [shadow.availability_file(a) for a in ('v1_shadow', 'v2_card', 'v3_card')]


def test_completion_keeps_partial_pick_and_its_settlement_source(tmp_path, monkeypatch):
    folder, partial, first_report, first_odds = prepare_day(tmp_path, monkeypatch)
    full = partial.parent / 'second'
    full.mkdir()
    write_manifest(full, ['A_B', 'C_D'])
    first = {'player': 'First', 'market': 'pts', 'ou_line': 9.5, 'side': 'over', 'price': 1.9, 'edge': .1}
    rows = [('A_B', first_report, first_odds, '2026-12-15T10:00:00+00:00')]
    def write_side(report, pick):
        Path(str(report) + '.market_legs.json').write_text(json.dumps({
            'featured': [pick], 'legs': [], 'two_way_legs': []}))
    write_side(first_report, first)
    published = [('A_B', first)]
    monkeypatch.setattr(nba_published_analysis, 'verified_published_reports', lambda *a, **k: list(reversed(rows)))
    monkeypatch.setattr('services.nba_tracking.export_tracking', lambda *a, **kw: {'status':'valid', 'featured_records':[
        {'day':'2026-12-15', 'game_tag': tag, 'tracking_kind':'featured','odds':p['price'],'legs':[p]}
        for tag,p in published]})
    at = datetime(2026, 12, 15, 11, tzinfo=timezone.utc)
    assert shadow.record('2026-12-15', folder, partial, tmp_path, None, now=at) == 'recorded'
    for tag, name in [('A_B', 'Replacement'), ('C_D', 'New')]:
        report = full / f'Game_{tag}_Full_Analysis.md'
        report.write_text('')
        odds = full / f'Sportsbet_Odds_{tag}.json'
        odds.write_bytes(first_odds.read_bytes())
        p = dict(first, player=name)
        write_side(report, p)
        rows.append((tag, report, odds, '2026-12-15T10:45:00+00:00'))
        if tag == 'C_D':
            published.append((tag,p))
    assert shadow.record('2026-12-15', folder, full, tmp_path, None, now=at) == 'recorded'
    seen = []
    monkeypatch.setattr('services.nba_tracking._featured_records', lambda day, picks, *a, **kw:
                        seen.extend((tag, report.parent.name) for _,tag,report,*_ in picks) or [])
    assert shadow.settle('2026-12-15', tmp_path, tmp_path/'ledger', [folder]) == 'settled'
    assert set(seen) == {('A_B','partial'), ('C_D','second')}


def test_later_complete_cannot_replace_an_earlier_complete_after_a_partial(tmp_path, monkeypatch):
    folder, partial, report, odds = prepare_day(tmp_path, monkeypatch)
    pubs = [('A_B', report, odds, '2026-12-15T09:00:00+00:00')]
    for name, at in [('full1', '10:00'), ('full2','10:45')]:
        full = partial.parent / name
        full.mkdir()
        write_manifest(full, ['A_B'])
        for p in (report, odds, Path(str(report) + '.market_legs.json')):
            (full / p.name).write_bytes(p.read_bytes())
        pubs.append(('A_B', full/report.name, full/odds.name, f'2026-12-15T{at}:00+00:00'))
    monkeypatch.setattr(nba_published_analysis, 'verified_published_reports', lambda *a, **kw: pubs)
    with pytest.raises(ValueError, match='earlier featured publication'):
        shadow.record('2026-12-15', folder, full, tmp_path, None, now=datetime(2026,12,15,11,tzinfo=timezone.utc))
