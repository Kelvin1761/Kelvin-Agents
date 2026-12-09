from datetime import date
import json

import pytest
import nba_forward_judge as judge


def sample():
    return {'date': '2026-01-01', 'game': 'A_B', 'player': 'P', 'market': 'PTS',
            'line': 10.5, 'side': 'over', 'a': .5, 'b': .5}


def test_blind_does_not_read_outcomes(monkeypatch, tmp_path):
    monkeypatch.setattr(judge, 'ledger_rows', lambda *a, **k: pytest.fail('outcomes read'))
    with pytest.raises(ValueError, match='sample_unavailable'):
        judge.evaluate_sealed({}, tmp_path / 'missing', [], today=date(2026, 1, 2))


def test_void_wait_expiry_and_aa(monkeypatch):
    rows = [sample(), {**sample(), 'player': 'Q'}]
    monkeypatch.setattr(judge, 'verified_sample', lambda *a: {'samples': rows, 'cutoff_date': '2026-01-01'})
    def run(outcome, today):
        monkeypatch.setattr(judge, 'ledger_rows', lambda *a, **k: {
            tuple(rows[0][k] for k in judge.KEY): {'settlement': {'outcome': 'void', 'y': None}},
            tuple(rows[1][k] for k in judge.KEY): {'settlement': outcome}})
        return judge.evaluate_sealed({}, '', [], today=date.fromisoformat(today))
    assert run(None, '2026-01-08')['state'] == 'waiting'
    assert run(None, '2026-01-09')['state'] == 'undetermined'
    ev = run({'outcome': 'hit', 'y': 1}, '2026-01-09')
    assert ev['counts']['void'] == 1
    assert ev['reason'] == 'insufficient_nonvoid_sample'


def test_holm_missing_member():
    family = {'members': [1, 2], 'alpha': .05, 'correction': 'holm'}
    ev = {'a': {'state': 'evaluated', 'statistics': {'delta_logloss': -.1, 'p_dlogloss_ge0_boot': .03}}}
    judge.apply_family_statistics(family, ev)
    assert ev['a']['holm']['p_holm'] == .06
    assert ev['a']['verdict'] == 'NO_PASS'


def test_outside_window_rejected_before_results(tmp_path, monkeypatch):
    row = sample()
    seal = {'arm_id': 'a', 'manifest_sha256': 'x', 'samples': [row], 'cutoff_date': '2025-12-31'}
    path = tmp_path / 'a.json'; path.write_text(json.dumps(seal))
    arm = {'manifest': {'arm_id': 'a', 'dsl': {'end_date': '2026-02-01'}}, 'manifest_sha256': 'x'}
    monkeypatch.setattr(judge, 'ledger_rows', lambda *a: pytest.fail('outcomes read'))
    with pytest.raises(ValueError, match='invalid_sample_keys'):
        judge.evaluate_sealed(arm, path, [], today=date(2026, 2, 1))


def test_existing_verdict_is_idempotent(tmp_path, monkeypatch):
    folder = tmp_path / 'learning' / 'forward' / 'nba'
    folder.mkdir(parents=True)
    verdict = {'state': 'evaluated', 'evaluations': {'a': {'verdict': 'PASS'}}}
    (folder / 'family.verdict.json').write_text(json.dumps(verdict))
    monkeypatch.setattr(judge.forward, 'registered', lambda *a: pytest.fail('registry read on retry'))
    assert judge.judge_family('family', tmp_path, []) == verdict


def test_ledger_uses_only_sealed_date_and_key(tmp_path):
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(judge.__file__).resolve().parents[1] / 'nba' / 'nba_daily_auto'))
    import nba_market_ledger as ledger
    row = sample()
    def settle(day, player, outcome):
        return {'row_type': 'settlement', 'target_date': day, 'game_tag': row['game'],
                'player': player, 'market': row['market'], 'line': row['line'], 'side': row['side'],
                'outcome': outcome, 'y': 1 if outcome == 'hit' else 0, 'settled_at': '2026-01-02T00:00:00+11:00'}
    folder = tmp_path / 'ledger'; folder.mkdir()
    (folder / '2026-01-01.jsonl').write_text(json.dumps(settle('2026-01-01', 'P', 'hit')) + '\n')
    (folder / '2026-01-02.jsonl').write_text(json.dumps(settle('2026-01-02', 'P', 'miss')) + '\n')
    linked = judge.ledger_rows([row], tmp_path)
    assert linked[tuple(row[k] for k in judge.KEY)]['settlement']['outcome'] == 'hit'


def test_deadline_and_unsealed_conflict(tmp_path, monkeypatch):
    row = sample()
    key = tuple(row[k] for k in judge.KEY)
    def result(player, outcome, at):
        return {'row_type': 'settlement', 'target_date': row['date'], 'game_tag': row['game'],
                'player': player, 'market': row['market'], 'line': row['line'], 'side': row['side'],
                'outcome': outcome, 'y': int(outcome == 'hit'), 'settled_at': at}
    folder = tmp_path / 'ledger'; folder.mkdir()
    path = folder / '2026-01-01.jsonl'
    outside = [result('Q', 'hit', '2026-01-02T00:00:00+11:00'), result('Q', 'miss', '2026-01-02T01:00:00+11:00')]
    def write(rows):
        path.write_text(''.join(json.dumps(r) + '\n' for r in rows))
    write(outside + [result('P', 'hit', '2026-01-08T12:59:59Z'), result('P', 'miss', '2026-01-08T13:00:00Z')])
    assert judge.ledger_rows([row], tmp_path, cutoff_date='2026-01-01')[key]['settlement']['outcome'] == 'hit'
    write(outside + [result('P', 'hit', None)])  # null settled_at = not settled, never a crash
    assert judge.ledger_rows([row], tmp_path, cutoff_date='2026-01-01')[key]['settlement'] is None
    write(outside + [result('P', 'hit', '2026-01-08T13:00:00Z')])
    assert judge.ledger_rows([row], tmp_path, cutoff_date='2026-01-01')[key]['settlement'] is None
    monkeypatch.setattr(judge, 'verified_sample', lambda *a: {'samples': [row], 'cutoff_date': '2026-01-01'})
    for today, state in [(date(2026, 1, 8), 'waiting'), (date(2026, 1, 9), 'undetermined'), (date(2026, 3, 31), 'undetermined')]:
        ev = judge.evaluate_sealed({}, '', [], today=today, ledger_root=tmp_path)
        assert ev['state'] == state and ev['counts']['unsettled'] == 1


@pytest.mark.parametrize('legs,days,expected', [(2884, 30, 'undetermined'), (2885, 29, 'undetermined'), (2885, 30, 'evaluated')])
def test_nonvoid_threshold(monkeypatch, legs, days, expected):
    from datetime import timedelta
    rows = [{**sample(), 'date': (date(2026, 1, 1) + timedelta(days=i % days)).isoformat(), 'player': str(i)} for i in range(legs)]
    void_row = {**rows[0], 'player': 'void'}
    monkeypatch.setattr(judge, 'verified_sample', lambda *a: {'samples': rows + [void_row], 'cutoff_date': '2026-01-30'})
    monkeypatch.setattr(judge, 'ledger_rows', lambda *a, **k: {
        **{tuple(r[k] for k in judge.KEY): {'settlement': {'outcome': 'hit', 'y': 1}} for r in rows},
        tuple(void_row[k] for k in judge.KEY): {'settlement': {'outcome': 'void', 'y': None}}})
    monkeypatch.setattr(judge, 'paired_logloss', lambda rows: {'delta_logloss': 0})
    ev = judge.evaluate_sealed({}, '', [], today=date(2026, 2, 8))
    assert ev['state'] == expected and ev['counts']['void'] == 1


def test_family_waits_then_writes_once(tmp_path, monkeypatch):
    from contextlib import nullcontext
    import learning_registry as registry
    import learning_snapshot_observer as witness
    family = {'members': [1], 'alpha': .05, 'correction': 'holm', 'quarter': '2026Q1', 'sha256': 'sha'}
    arm = {'family': family, 'manifest': {'family_id': 'family', 'arm_id': 'a'}, 'manifest_sha256': 'x'}
    monkeypatch.setattr(witness, 'fixed_observations', lambda: nullcontext())
    monkeypatch.setattr(witness, 'unchanged_observations', lambda: nullcontext())
    monkeypatch.setattr(registry, 'read_family_closure', lambda *a: {'members': ['a']})
    monkeypatch.setattr(judge.forward, 'registered', lambda *a: ({'a': arm}, [], None))
    monkeypatch.setattr(judge.forward, 'resolve_arm', lambda *a, **k: {'state': 'ready'})
    folder = tmp_path / 'learning' / 'forward' / 'nba'; folder.mkdir(parents=True)
    (folder / 'a.sample.json').write_text('{}')
    monkeypatch.setattr(judge, 'evaluate_sealed', lambda *a, **k: {'state': 'waiting'})
    assert judge.judge_family('family', tmp_path, [], today='2026-04-01')['state'] == 'waiting_settlement'
    assert not (folder / 'family.verdict.json').exists()
    ev = {'state': 'evaluated', 'statistics': {'delta_logloss': -.1, 'p_dlogloss_ge0_boot': .01}}
    monkeypatch.setattr(judge, 'evaluate_sealed', lambda *a, **k: ev)
    first = judge.judge_family('family', tmp_path, [], today='2026-04-01')
    assert first['evaluations']['a']['verdict'] == 'PASS'
    monkeypatch.setattr(judge, 'evaluate_sealed', lambda *a, **k: pytest.fail('retried evaluation'))
    assert judge.judge_family('family', tmp_path, [], today='2026-04-02') == first
