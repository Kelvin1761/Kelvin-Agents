import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest
import hkjc_forward_judge as judge


def fixture(tmp_path, monkeypatch):
    arm = {'manifest_sha256': 'a' * 64, 'manifest': {'arm_id': 'hk', 'registered_at': '2026-01-01T00:00:00+00:00', 'dsl': {'N': 1, 'min_days': 1, 'end_date': '2026-12-31'}}}
    meeting = '2026-12-01 ST'
    (tmp_path / meeting).mkdir()
    race = {'date': '2026-12-01', 'meeting': meeting, 'race': 1, 'snapshot_sha256': 'b' * 64,
            'rows': [{'horse_no': 1, 'group': True, 'a': .5, 'b': .5}, {'horse_no': 2, 'group': False, 'a': .5, 'b': .5}]}
    monkeypatch.setattr(judge.forward, 'collect_meeting', lambda *a, **kw: ([race.copy() | {'rows': [r.copy() for r in race['rows']] }], {}))
    seal = {'arm_id': 'hk', 'manifest_sha256': 'a' * 64, 'cutoff_date': '2026-12-01',
            'counts': judge.forward.forward_counts(arm, [race]),
            'samples': [{'meeting': meeting, 'race': 1, 'snapshot_sha256': 'b' * 64}]}
    path = tmp_path / 'sample.json'
    path.write_text(json.dumps(seal))
    class Core:
        def find_existing_results_file(self, *args):
            return tmp_path / 'results.json'
        def load_structured_results(self, *args):
            return {1: {'results': [{'horse_no': 1, 'placing': 1, 'odds': 2}, {'horse_no': 2, 'placing': 2, 'odds': 3}]},
                    2: {'results': []}}
    return arm, path, seal, Core()


def test_no_outcome_read_before_seal_verification(tmp_path, monkeypatch):
    arm, path, seal, core = fixture(tmp_path, monkeypatch)
    seal['manifest_sha256'] = 'wrong'
    path.write_text(json.dumps(seal))
    monkeypatch.setattr(core, 'find_existing_results_file', lambda *a: pytest.fail('read before seal validation'))
    with pytest.raises(ValueError, match='sample_manifest_mismatch'):
        judge.evaluate_sealed(arm, path, tmp_path, core=core)


def test_sealed_aa_and_outside_result(tmp_path, monkeypatch):
    arm, path, _, core = fixture(tmp_path, monkeypatch)
    out = judge.evaluate_sealed(arm, path, tmp_path, core=core)
    assert out['statistics']['delta_logloss'] == 0
    assert out['statistics']['races'] == 1
    assert out['verdict'] == 'UNDETERMINED'
    assert out['guardrail']['status'] == 'unavailable'
    assert out['guardrail']['passed'] is False
    assert out['market']['status'] == 'market_unavailable'


def test_snapshot_hash_mismatch_fails_before_results(tmp_path, monkeypatch):
    arm, path, seal, core = fixture(tmp_path, monkeypatch)
    seal['samples'][0]['snapshot_sha256'] = 'c' * 64
    path.write_text(json.dumps(seal))
    monkeypatch.setattr(core, 'find_existing_results_file', lambda *a: pytest.fail('read before seal validation'))
    with pytest.raises(ValueError, match='snapshot_mismatch'):
        judge.evaluate_sealed(arm, path, tmp_path, core=core)


def test_family_keeps_missing_members_in_holm():
    family = {'members': [1, 2, 3], 'alpha': .05, 'correction': 'holm'}
    evaluations = {'hk': {'statistics': {'p_dlogloss_ge0_boot': .01}}}
    out = judge.family_statistics(family, evaluations)
    assert out['hk']['holm']['p_holm'] == .03
    assert out['hk']['verdict'] == 'UNDETERMINED'


def test_market_ruler_receives_paired_sealed_window(tmp_path, monkeypatch):
    import sys
    from types import SimpleNamespace
    arm, path, _, core = fixture(tmp_path, monkeypatch)
    def evaluate(a, b):
        assert len(a) == len(b) == 1
        assert a[0]['race'] == b[0]['race'] == 1
        assert [r['sp'] for r in a[0]['rows']] == [2., 3.]
        return {'common_races': 1, 'mismatched_races': [], 'fit_failures': [],
                'paired': {'gap_change': {'dll_per_race': -.02}}}
    monkeypatch.setitem(sys.modules, 'market_ruler', SimpleNamespace(evaluate=evaluate))
    assert judge.evaluate_sealed(arm, path, tmp_path, core=core)['market']['gap_change'] == -.02


def test_family_seal_result_and_idempotent_retry(tmp_path, monkeypatch):
    from contextlib import nullcontext
    import learning_registry as registry
    import learning_snapshot_observer as observer
    arm, path, seal, core = fixture(tmp_path, monkeypatch)
    family_id = 'hkjc-2026Q4'
    family = {'quarter': '2026Q4', 'members': [1, 2], 'alpha': .05,
              'correction': 'holm', 'sha256': 'f' * 64}
    arm['manifest']['family_id'] = family_id
    arm['family'] = family
    folder = tmp_path / 'learning' / 'forward' / 'hkjc'
    folder.mkdir(parents=True)
    judge.forward.seal_once(folder / 'hk.sample.json', seal)
    monkeypatch.setattr(observer, 'fixed_observations', nullcontext)
    monkeypatch.setattr(observer, 'unchanged_observations', nullcontext)
    monkeypatch.setattr(registry, 'read_family_closure', lambda *a: None)
    monkeypatch.setattr(registry, 'family_members', lambda *a: ['hk'])
    monkeypatch.setattr(registry, 'close_family', lambda *a, **kw: {'members': ['hk']})
    monkeypatch.setattr(judge.forward, 'registered', lambda *a: ({'hk': arm}, [], None))
    first = judge.judge_family(family_id, tmp_path, tmp_path, today='2027-01-01', core=core)
    assert first['evaluations']['hk']['statistics']['delta_logloss'] == 0
    assert first['evaluations']['hk']['verdict'] == 'UNDETERMINED'
    monkeypatch.setattr(judge, 'evaluate_sealed', lambda *a, **kw: pytest.fail('re-evaluated'))
    assert judge.judge_family(family_id, tmp_path, tmp_path, today='2027-01-01', core=core) == first
    assert len(list(folder.glob('*.verdict.json'))) == 1


def test_judge_retries_missing_results_without_sealing(tmp_path, monkeypatch):
    from contextlib import nullcontext
    import learning_registry as registry
    import learning_snapshot_observer as observer
    arm, _, seal, core = fixture(tmp_path, monkeypatch)
    family_id = 'hkjc-2026Q4'
    arm['manifest']['family_id'] = family_id
    arm['family'] = {'quarter': '2026Q4', 'members': [1], 'alpha': .05, 'correction': 'holm', 'sha256': 'f' * 64}
    folder = tmp_path / 'learning' / 'forward' / 'hkjc'
    folder.mkdir(parents=True)
    judge.forward.seal_once(folder / 'hk.sample.json', seal)
    monkeypatch.setattr(observer, 'fixed_observations', nullcontext)
    monkeypatch.setattr(observer, 'unchanged_observations', nullcontext)
    monkeypatch.setattr(registry, 'read_family_closure', lambda *a: {'members': ['hk']})
    monkeypatch.setattr(judge.forward, 'registered', lambda *a: ({'hk': arm}, [], None))
    find = core.find_existing_results_file
    monkeypatch.setattr(core, 'find_existing_results_file', lambda *a: None)
    assert judge.judge_family(family_id, tmp_path, tmp_path, today='2027-01-01', core=core)['state'] == 'pending'
    assert not (folder / (family_id + '.verdict.json')).exists()
    monkeypatch.setattr(core, 'find_existing_results_file', find)
    assert judge.judge_family(family_id, tmp_path, tmp_path, today='2027-01-01', core=core)['state'] == 'evaluated'


def test_expired_arm_blindly_collects_before_deciding(tmp_path, monkeypatch):
    import hkjc_registered_forward as forward
    from contextlib import nullcontext
    import learning_snapshot_observer as observer
    monkeypatch.setattr(observer, 'fixed_observations', nullcontext)
    monkeypatch.setattr(observer, 'unchanged_observations', nullcontext)
    arm, _, _, _ = fixture(tmp_path, monkeypatch)
    races = [{'date': '2026-12-01', 'meeting': '2026-12-01 ST', 'race': 1,
              'snapshot_sha256': 'b' * 64, 'rows': [{'group': True}]}]
    monkeypatch.setattr(forward, 'collect', lambda *a, **kw: (races, {'offline': []}))
    state = forward.resolve_arm(arm, tmp_path / 'seals', tmp_path, today=__import__('datetime').date(2027, 1, 1))
    assert state['state'] == 'ready'
    assert (tmp_path / 'seals' / 'hk.sample.json').exists()
    assert not (tmp_path / 'seals' / 'hk.expired.json').exists()


def test_expired_offline_does_not_seal(tmp_path, monkeypatch):
    import hkjc_registered_forward as forward
    arm, _, _, _ = fixture(tmp_path, monkeypatch)
    monkeypatch.setattr(forward, 'collect', lambda *a, **kw: ([], {'offline': ['witness']}))
    state = forward.resolve_arm(arm, tmp_path / 'seals', tmp_path, today=__import__('datetime').date(2027, 1, 1))
    assert state['state'] == 'paused'
    assert not list((tmp_path / 'seals').glob('*.json'))


def test_sealed_reconstruction_requests_original_sha(tmp_path, monkeypatch):
    arm, path, _, _ = fixture(tmp_path, monkeypatch)
    calls = []
    def collect(arm, folder, core, observation_root, *, snapshot_sha256):
        calls.append(snapshot_sha256)
        return ([{'date': '2026-12-01', 'meeting': folder.name, 'race': 1,
                  'snapshot_sha256': snapshot_sha256, 'rows': [{'group': True}]}], {})
    monkeypatch.setattr(judge.forward, 'collect_meeting', collect)
    judge.verified_sample(arm, path, tmp_path)
    assert calls == ['b' * 64]


def test_arm_lock_timeout_never_seals(tmp_path, monkeypatch):
    import fcntl
    from contextlib import nullcontext
    import learning_snapshot_observer as observer
    monkeypatch.setattr(observer, 'fixed_observations', nullcontext)
    arm, _, _, _ = fixture(tmp_path, monkeypatch)
    folder = tmp_path / 'seals'; folder.mkdir()
    with (folder / 'hk.arm.lock').open('w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        assert judge.forward.resolve_arm(arm, folder, tmp_path, timeout=0)['state'] == 'paused'
    assert not list(folder.glob('*.json'))


def test_tracker_and_judge_share_atomic_arm_decision(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from contextlib import nullcontext
    from datetime import date
    from threading import Event
    import learning_snapshot_observer as observer
    monkeypatch.setattr(observer, 'fixed_observations', nullcontext)
    monkeypatch.setattr(observer, 'unchanged_observations', nullcontext)
    arm, _, _, _ = fixture(tmp_path, monkeypatch)
    entered, release = Event(), Event()
    race = {'date': '2026-12-01', 'meeting': '2026-12-01 ST', 'race': 1,
            'snapshot_sha256': 'b' * 64, 'rows': [{'group': True}]}
    def collect(*args):
        entered.set()
        assert release.wait(3)
        return [race], {'offline': []}
    monkeypatch.setattr(judge.forward, 'collect', collect)
    folder = tmp_path / 'seals'
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(judge.forward.resolve_arm, arm, folder, tmp_path, today=date(2027, 1, 1))
        assert entered.wait(3)
        second = pool.submit(judge.forward.resolve_arm, arm, folder, tmp_path, today=date(2027, 1, 1))
        release.set()
        assert first.result()['state'] == second.result()['state'] == 'ready'
    assert (folder / 'hk.sample.json').exists()
    assert not (folder / 'hk.expired.json').exists()


def _multi_race_fixture(tmp_path, monkeypatch, n_days, *, a_probs, b_probs, finish_orders, odds_table):
    from datetime import date, timedelta
    arm = {
        'manifest_sha256': 'a' * 64,
        'manifest': {
            'arm_id': 'hk',
            'registered_at': '2026-01-01T00:00:00+00:00',
            'dsl': {'N': n_days, 'min_days': n_days, 'end_date': '2026-12-31'},
        },
    }
    races = []
    samples = []
    results_by_meeting = {}
    start = date(2026, 12, 1)
    for d in range(n_days):
        day = (start + timedelta(days=d)).isoformat()
        meeting = f'{day} ST'
        (tmp_path / meeting).mkdir()
        rows = [
            {'horse_no': idx + 1, 'group': idx == 0, 'a': a_probs[idx], 'b': b_probs[idx]}
            for idx in range(len(a_probs))
        ]
        races.append({'date': day, 'meeting': meeting, 'race': 1, 'snapshot_sha256': 'b' * 64, 'rows': rows})
        samples.append({'meeting': meeting, 'race': 1, 'snapshot_sha256': 'b' * 64})
        order = finish_orders[d % len(finish_orders)]
        placing = {horse_no: rank for rank, horse_no in enumerate(order, 1)}
        odds = odds_table[d % len(odds_table)]
        results_by_meeting[meeting] = {
            1: {'results': [{'horse_no': h, 'placing': placing[h], 'odds': odds[h - 1]} for h in range(1, len(a_probs) + 1)]}
        }
    by_meeting = {r['meeting']: r for r in races}

    def collect_meeting(_arm, folder, *_a, **_kw):
        r = by_meeting[Path(folder).name]
        return ([r.copy() | {'rows': [row.copy() for row in r['rows']]}], {})

    monkeypatch.setattr(judge.forward, 'collect_meeting', collect_meeting)
    seal = {
        'arm_id': 'hk',
        'manifest_sha256': 'a' * 64,
        'cutoff_date': races[-1]['date'],
        'counts': judge.forward.forward_counts(arm, races),
        'samples': samples,
    }
    seal_path = tmp_path / 'sample.json'
    seal_path.write_text(json.dumps(seal))

    class Core:
        def find_existing_results_file(self, _domain, folder):
            return Path(folder) / 'results.json'

        def load_structured_results(self, _domain, path):
            return results_by_meeting[Path(path).parent.name]

    return arm, seal_path, seal, Core()


def test_v52_guardrail_failure_blocks_pass(tmp_path, monkeypatch):
    from types import SimpleNamespace
    family = {'members': [1], 'alpha': .05, 'correction': 'holm'}
    base_stats = {'delta_logloss': -.05, 'p_dlogloss_ge0_boot': .001, 'races': 30, 'days': 30}
    ok_market = {'status': 'available', 'gap_change': -.02, 'total_races': 30,
                 'common_races': 30, 'counted_races': 10, 'counted_days': 10, 'warmup_days': 20}

    # Guardrail 2 or 4 fail -> NO_PASS even when Holm rejects and market improves.
    for g2, g4 in ((False, True), (True, False)):
        ev = {'statistics': base_stats, 'market': ok_market,
              'guardrail': {'status': 'available', 'passed': False, 'guardrail_2': g2, 'guardrail_4': g4, 'races': 30, 'days': 30}}
        out = judge.family_statistics(family, {'hk': ev})
        assert out['hk']['holm']['reject'] is True
        assert out['hk']['verdict'] == 'NO_PASS'
        assert out['hk']['reason'] == 'v52_guardrail_failed'
        assert out['hk']['counts']['market_counted_races'] == 10

    # All gates pass -> PASS.
    ok_ev = {'statistics': base_stats, 'market': ok_market,
             'guardrail': {'status': 'available', 'passed': True, 'guardrail_2': True, 'guardrail_4': True, 'races': 30, 'days': 30}}
    passed = judge.family_statistics(family, {'hk': ok_ev})
    assert passed['hk']['verdict'] == 'PASS'
    assert passed['hk']['counts']['market_counted_races'] == 10

    # End-to-end through evaluate_sealed + real hkjc_replay_compare_v5:
    # candidate improves winner probability (0.30 -> 0.31) so winner log-loss improves,
    # but collapses 2nd/3rd placers (0.25/0.20 -> 0.05/0.06) so v5.2 guardrails 2 & 4 fail.
    arm, seal_path, _, core = _multi_race_fixture(
        tmp_path,
        monkeypatch,
        6,
        a_probs=[0.30, 0.25, 0.20, 0.12, 0.08, 0.05],
        b_probs=[0.31, 0.05, 0.06, 0.25, 0.20, 0.13],
        finish_orders=[(1, 2, 3, 4, 5, 6)],
        odds_table=[[2.4, 3.2, 5.0, 7.5, 11.0, 18.0]],
    )
    monkeypatch.setitem(sys.modules, 'market_ruler', SimpleNamespace(
        WARMUP_DAYS=20,
        evaluate=lambda a, b: {
            'common_races': len(a), 'mismatched_races': 0, 'fit_failures': [],
            'paired': {'gap_change': {'dll_per_race': -.05, 'races': len(a), 'days': len(a)}},
        },
    ))
    ev = judge.evaluate_sealed(arm, seal_path, tmp_path, core=core)
    assert ev['statistics']['delta_logloss'] < 0
    assert ev['statistics']['p_dlogloss_ge0_boot'] == 0.0
    assert ev['guardrail']['status'] == 'available'
    assert ev['guardrail']['guardrail_2'] is False
    assert ev['guardrail']['guardrail_4'] is False
    assert ev['guardrail']['passed'] is False
    assert ev['verdict'] == 'NO_PASS'
    assert ev['reason'] == 'v52_guardrail_failed'
    fam = judge.family_statistics(family, {'hk': ev})
    assert fam['hk']['holm']['reject'] is True
    assert fam['hk']['verdict'] == 'NO_PASS'
    assert fam['hk']['reason'] == 'v52_guardrail_failed'


def test_market_ruler_23_race_synthetic_warmup_reports_counted_n(tmp_path, monkeypatch):
    # Real market_ruler (WARMUP_DAYS=20): 23 daily races -> 20 warm-up days + 3 counted races.
    arm, seal_path, _, core = _multi_race_fixture(
        tmp_path,
        monkeypatch,
        23,
        a_probs=[0.30, 0.25, 0.18, 0.13, 0.09, 0.05],
        b_probs=[0.31, 0.24, 0.18, 0.13, 0.09, 0.05],
        finish_orders=[
            (1, 2, 3, 4, 5, 6),
            (2, 1, 4, 3, 5, 6),
            (3, 2, 1, 5, 4, 6),
            (1, 4, 2, 3, 6, 5),
            (2, 3, 6, 5, 1, 4),
        ],
        odds_table=[
            [2.4, 3.2, 5.0, 7.5, 11.0, 18.0],
            [2.8, 2.9, 5.5, 6.8, 12.0, 16.0],
            [2.2, 3.8, 4.5, 8.2, 10.5, 20.0],
        ],
    )
    ev = judge.evaluate_sealed(arm, seal_path, tmp_path, core=core)
    assert ev['market']['status'] == 'available'
    assert ev['market']['total_races'] == 23
    assert ev['market']['common_races'] == 23
    assert ev['market']['warmup_days'] == 20
    assert ev['market']['counted_races'] == 3
    assert ev['market']['counted_days'] == 3
    assert ev['market']['warmup_excluded_races'] == 20
    assert ev['guardrail']['status'] == 'available'
    assert ev['guardrail']['races'] == 23
    assert ev['counts']['statistics_races'] == 23
    assert ev['counts']['guardrail_races'] == 23
    assert ev['counts']['market_total_races'] == 23
    assert ev['counts']['market_counted_races'] == 3
    fam = judge.family_statistics({'members': [1], 'alpha': .05, 'correction': 'holm'}, {'hk': ev})
    assert fam['hk']['counts']['market_counted_races'] == 3
    assert fam['hk']['counts']['guardrail_races'] == 23


def test_existing_frozen_verdict_is_never_rejudged(tmp_path, monkeypatch):
    folder = tmp_path / 'learning' / 'forward' / 'hkjc'
    folder.mkdir(parents=True)
    frozen = {
        'state': 'evaluated',
        'family_id': 'hkjc-2026Q4',
        'evaluations': {'hk': {'verdict': 'UNDETERMINED', 'reason': 'guardrail_unavailable'}},
    }
    verdict_path = folder / 'hkjc-2026Q4.verdict.json'
    raw = json.dumps(frozen)
    verdict_path.write_text(raw)
    monkeypatch.setattr(judge, 'evaluate_sealed', lambda *a, **kw: pytest.fail('re-judged frozen verdict'))
    monkeypatch.setattr(judge.forward, 'registered', lambda *a, **kw: pytest.fail('read registry on frozen verdict'))
    got = judge.judge_family('hkjc-2026Q4', tmp_path, tmp_path, today='2027-01-01')
    assert got == frozen
    assert verdict_path.read_text() == raw
