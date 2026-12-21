from datetime import datetime, timezone
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import nba_production_health as health

DAY = '2026-12-15'
NOW = datetime(2026, 12, 15, 7, tzinfo=timezone.utc)


def seal(folder, name, *, schedule=False, missing=(), alter=None, role='production', partial=False, tags=('BOS_LAL',), at='2026-12-14T21:30:00+11:00'):
    root = folder / '_prediction_snapshots' / name
    root.mkdir(parents=True)
    files = []
    def write(filename, data):
        raw = data if isinstance(data, bytes) else json.dumps(data).encode()
        (root / filename).write_bytes(raw)
        files.append({'name': filename, 'bytes': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()})
    tip = {'status': 'ok', 'decision_at': at, 'no_trusted_start': [], 'games': {},
           'sources': {}, 'candidates': {}}
    for i, tag in enumerate(tags):
        away, home = tag.split('_')
        start = '2026-12-15T01:30:00+00:00'
        a, b = f'espn{i}', f'book{i}'
        write(f'Game_{tag}_Full_Analysis.md', b'x' * 2001)
        write(f'nba_game_data_{tag}.json', {'meta': {'date': start, 'game_id': a,
            'away': {'abbr': away}, 'home': {'abbr': home}}})
        write(f'Sportsbet_Odds_{tag}.json', {'event_start_time': start,
            'sportsbet_event_id': b, 'away_team': away, 'home_team': home, 'target_analysis_date': DAY})
        clocks = {'espn': start, 'sportsbet': start}
        tip['candidates'][tag] = {'times': clocks, 'espn_event_id': a, 'sportsbet_event_id': b,
                                  'espn_sha256': files[-2]['sha256'], 'sportsbet_sha256': files[-1]['sha256']}
        if tag in missing:
            tip['no_trusted_start'].append(tag)
            continue
        tip['sources'][tag] = {entry['name']: entry['sha256'] for entry in files[-2:]}
        game = {'event_id': tag, 'espn_event_id': a, 'start_utc': start}
        if schedule:
            clocks['schedule'] = game['schedule_start_utc'] = start
        tip['games'][tag] = game
    if not tip['games']:
        tip['status'] = 'unavailable'
    if alter is not None:
        alter(tip)
    write('NBA_All_SGM_Report.txt', b'no picks')
    write('NBA_Banker_Report.txt', b'no picks')
    write('Tip_Off_Times.sealed.json', tip)
    (root / 'manifest.json').write_text(json.dumps({'domain': 'nba', 'target_date': DAY, 'created_at': at,
        'snapshot_role': role, 'game_tags': tags, 'completeness': 'partial' if partial else 'complete',
        'blocked_game_tags': ['NYK_MIA'] if partial else [], 'files': files}))
    return root


def run(*paths, count=1, **kwargs):
    return {'target_date': DAY, 'slot': '21:00', 'attempt': 1,
            'started_at': '2026-12-14T21:00:00+11:00', 'completed_at': '2026-12-15T05:00:00+11:00',
            'scheduled_games': count, 'snapshot_paths': [str(p) for p in paths], 'state': 'succeeded',
            'schedule_verified': True, 'snapshot_evidence_complete': True, **kwargs}


def test_unbound_or_later_refresh_not_production(tmp_path):
    late = seal(tmp_path, 'z', role='final_refresh')
    assert health.inspect(tmp_path, DAY, NOW, expected_tags=['BOS_LAL'])['status'] == 'unverified'
    # A later revision cannot replace the missing production path.
    assert health.inspect(tmp_path, DAY, NOW, expected_tags=['BOS_LAL'], run_context=[run()])['status'] == 'missing'
    assert health.inspect(tmp_path, DAY, NOW, expected_tags=['BOS_LAL'], run_context=[run(late)])['status'] == 'unverified'


def test_partial_and_complete_late_retry_and_no_picks(tmp_path):
    partial = seal(tmp_path, 'a', partial=True)
    assert health.inspect(tmp_path, DAY, NOW, expected_tags=['BOS_LAL'], run_context=[run(partial)])['status'] == 'partial'
    completed = seal(tmp_path, 'b', at='2026-12-15T04:30:00+11:00')
    assert health.inspect(tmp_path, DAY, NOW, expected_tags=['BOS_LAL'], run_context=[run(partial, completed)])['status'] == 'covered'
    assert health.inspect(tmp_path, DAY, NOW, expected_count=1, run_context=[run(completed)])['status'] == 'unverified'
    assert health.inspect(tmp_path, DAY, NOW, expected_tags=['NYK_MIA'], run_context=[run(completed)])['status'] == 'mismatch'


def test_bad_context_and_cross_run_are_unverified(tmp_path):
    p = seal(tmp_path, 'a')
    for overrides in ({'target_date': '2026-12-16'}, {'slot': '06:30'}, {'attempt': 0},
                      {'completed_at': '2026-12-16T05:00:00+11:00'}, {'schedule_verified': False},
                      {'snapshot_evidence_complete': False}, {'started_at': '2026-12-15T01:00:00+11:00'}):
        assert health.inspect(tmp_path, DAY, NOW, run_context=[run(p, **overrides)])['status'] == 'unverified'
    assert health.inspect(tmp_path, DAY, NOW, run_context=[run(tmp_path / 'outside')])['status'] == 'unverified'


def test_invalid_seal_outranks_partial_and_zero_games_proven(tmp_path):
    p = seal(tmp_path, 'a', partial=True)
    bad = seal(tmp_path, 'b')
    (bad / 'Game_BOS_LAL_Full_Analysis.md').write_text('tampered')
    assert health.inspect(tmp_path, DAY, NOW, run_context=[run(p, bad)])['status'] == 'unverified'
    assert health.inspect(tmp_path, DAY, NOW, run_context=[run(count=0)])['status'] == 'zero_games'
    assert health.inspect(tmp_path, DAY, NOW, run_context=[run(p, count=0)])['status'] == 'ambiguous'


def test_competing_seals_and_count_mismatch(tmp_path):
    first = seal(tmp_path, 'a')
    second = seal(tmp_path, 'b', tags=('NYK_MIA',))
    assert health.inspect(tmp_path, DAY, NOW, run_context=[run(first, second)])['status'] == 'ambiguous'
    assert health.inspect(tmp_path, DAY, NOW, run_context=[run(first, count=2)])['reason'] == 'scheduled_count_mismatch'


def test_two_separate_production_clocks_and_explicit_schedule(tmp_path):
    p = seal(tmp_path, 'paired', schedule=True)
    assert health.inspect(tmp_path, DAY, NOW, run_context=[run(p)]) == {
        'status': 'covered', 'expected_games': 1, 'sealed_games': 1, 'evidence': 'paired_schedule_times'}
    q = seal(tmp_path, 'no_schedule')
    report = health.inspect(tmp_path, DAY, NOW, run_context=[run(q)])
    assert report['reason'] == 'expected_identities_unavailable' and report['expected_games'] == 1
    assert health.inspect(tmp_path, DAY, NOW, run_context=[run(p, q)])['status'] == 'unverified'


def test_no_trusted_game_is_not_a_corrupt_seal(tmp_path):
    for i, tags in enumerate((('NYK_MIA',), ('BOS_LAL', 'NYK_MIA'))):
        p = seal(tmp_path, str(i), schedule=True, tags=tags, missing=('NYK_MIA',))
        report = health.inspect(tmp_path, DAY, NOW, run_context=[run(p, count=len(tags))])
        assert report == {'status': 'unverified', 'reason': 'untrusted_starts', 'missing_starts': 1,
                          'sealed_games': len(tags), 'expected_games': len(tags)}


def test_cross_checked_even_when_outer_hash_is_valid(tmp_path):
    tag = 'BOS_LAL'
    def late(tip):
        t = '2026-12-15T02:20:00Z'
        tip['games'][tag]['schedule_start_utc'] = t
        tip['candidates'][tag]['times']['schedule'] = t
    alterations = [late, lambda x: x['sources'][tag].clear(),
                   lambda x: x['games'][tag].update(event_id='NYK_MIA'),
                   lambda x: x['games'][tag].update(start_utc='2026-12-15T01:30:01Z'),
                   lambda x: x['games'][tag].update(espn_event_id='other'),
                   lambda x: x['candidates'][tag].update(sportsbet_sha256='0'*64),
                   lambda x: x['candidates'][tag]['times'].pop('schedule'),
                   lambda x: x.update(no_trusted_start=[tag])]
    for i, alter in enumerate(alterations):
        p = seal(tmp_path, str(i), schedule=True, alter=alter)
        assert health.inspect(tmp_path, DAY, NOW, run_context=[run(p)])['reason'] == 'invalid_seal'
