import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest
import hkjc_forward_judge as judge


def fixture(tmp_path, monkeypatch):
    arm = {'manifest_sha256': 'a' * 64, 'manifest': {'arm_id': 'hk', 'dsl': {'N': 1, 'min_days': 1, 'end_date': '2026-12-31'}}}
    meeting = '2026-12-01 ST'
    (tmp_path / meeting).mkdir()
    race = {'date': '2026-12-01', 'meeting': meeting, 'race': 1, 'snapshot_sha256': 'b' * 64,
            'rows': [{'horse_no': 1, 'group': True, 'a': .5, 'b': .5}, {'horse_no': 2, 'group': False, 'a': .5, 'b': .5}]}
    monkeypatch.setattr(judge.forward, 'collect_meeting', lambda *a: ([race.copy() | {'rows': [r.copy() for r in race['rows']] }], {}))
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
    assert out['guardrail'] == 'guardrail_unavailable'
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
