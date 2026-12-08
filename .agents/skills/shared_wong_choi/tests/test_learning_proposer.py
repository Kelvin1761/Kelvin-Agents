import json
import multiprocessing
from datetime import datetime, timezone, timedelta
from pathlib import Path
import sys

import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import learning_arm_dsl as dsl
import learning_proposer as proposer
import learning_quota as quota
import learning_registry as registry
import quarterly_screen as screen
from test_learning_registry import setup, NOW


def prepare(root, *, coverage=.2, effect=.04, exploratory=False):
    family = screen.make_family('au', '2027Q1', datetime(2026, 12, 1, tzinfo=timezone.utc))
    folder = root / 'learning' / 'families'; folder.mkdir(parents=True)
    (folder / (family['family_id'] + '.json')).write_text(json.dumps(family))
    t = dsl.TEMPLATES['days_ind']
    nom = {'member': json.loads(json.dumps(dsl.mechanism_key('au', [t['atom']], t['direction']))), 'nomination': 'candidate', 'n': int(coverage * 1000), 'effect': effect}
    data = {'domain': 'au', 'quarter': '2027Q1', 'exploratory': exploratory, 'presealed': True, 'family': family, 'sample': {'row_count': 1000}, 'nominations': [nom]}
    folder = root / 'learning' / 'screens' / '2027Q1'; folder.mkdir(parents=True)
    (folder / 'au.json').write_text(json.dumps(data))
    base = root / 'dev.json'; base.write_text('synthetic')
    (root / 'learning' / 'power_config.json').write_text(json.dumps({'au': {'base': str(base)}}))
    return base


def test_conversion_and_immutable_end_date(tmp_path):
    base = prepare(tmp_path); calls = []
    runner = lambda *a: calls.append(a) or {'pass_rate': .8}
    p = proposer.propose('2027Q1', 'au', root=tmp_path, now=NOW, runner=runner)[0]
    assert p['power']['inputs']['gap_pp'] == 5
    assert calls == [('au', str(base), 5, .2)]
    assert p['dsl']['end_date'] == '2027-12-08'
    assert p['metadata']['fit_cutoff'] == '2026-12-07'
    assert proposer.propose('2027Q1', 'au', root=tmp_path, now=NOW + timedelta(days=1), runner=runner)[0] == p


@pytest.mark.parametrize(('coverage', 'effect'), [(.5, .04), (.2, .4)])
def test_out_of_range(tmp_path, coverage, effect):
    prepare(tmp_path, coverage=coverage, effect=effect)
    p = proposer.propose('2027Q1', 'au', root=tmp_path, now=NOW, runner=lambda *a: pytest.fail('runner'))[0]
    assert p['status'] == 'power_inputs_out_of_range'


def test_exploratory_and_l3(tmp_path):
    prepare(tmp_path, exploratory=True)
    assert proposer.propose('2027Q1', 'au', root=tmp_path, now=NOW) == []
    path = tmp_path / 'learning' / 'screens' / '2027Q1' / 'au.json'
    data = json.loads(path.read_text()); data['exploratory'] = False; path.write_text(json.dumps(data))
    (tmp_path / 'learning' / 'hypotheses.jsonl').write_text(''.join(json.dumps({'domain':'au', 'state':'watching'}) + '\n' for _ in range(10)))
    assert proposer.propose('2027Q1', 'au', root=tmp_path, now=NOW, runner=lambda *a: pytest.fail('runner'))[0]['status'] == 'l3_full'


def register_process(root, arm, package, out):
    try:
        registry.register(arm, 'H-1', package, root=root, now=NOW, quota=True)
        out.put('ok')
    except Exception as e:
        out.put(str(e))


def test_competing_processes_and_retry(tmp_path):
    arm, package = setup(tmp_path)
    other = json.loads(json.dumps(package)); other['metadata']['arm_id'] = 'arm-2'
    ctx = multiprocessing.get_context('spawn'); out = ctx.Queue()
    ps = [ctx.Process(target=register_process, args=(tmp_path, arm, p, out)) for p in (package, other)]
    for p in ps: p.start()
    for p in ps: p.join(30); assert p.exitcode == 0
    assert sorted([out.get(timeout=5), out.get(timeout=5)]) == ['ok', 'quota_full']
    slot = quota.slots(tmp_path)[0]; winner = package if slot['arm_id'] == 'arm-1' else other
    registry.register(arm, 'H-1', winner, root=tmp_path, now=NOW + timedelta(seconds=1), quota=True)
    assert len(quota.slots(tmp_path)) == 1
    assert registry.orphan_reservations(tmp_path) == []


def test_global_limit_and_release(tmp_path, monkeypatch):
    for i in range(4): quota.reserve(tmp_path, '2026-12', str(i), str(i), 'a' * 64, 'date')
    with pytest.raises(ValueError, match='quota_full'): quota.reserve(tmp_path, '2026-12', 'fifth', 'x', 'b' * 64, 'date')
    root = tmp_path / 'other'; arm, package = setup(root)
    monkeypatch.setattr(registry.os, 'link', lambda *a: (_ for _ in ()).throw(OSError('failed')))
    with pytest.raises(OSError): registry.register(arm, 'H-1', package, root=root, now=NOW, quota=True)
    assert quota.slots(root) == []


def test_missing_config_and_baseline(tmp_path):
    prepare(tmp_path)
    (tmp_path / 'learning' / 'power_config.json').unlink()
    assert proposer.propose('2027Q1', 'au', root=tmp_path, now=NOW)[0]['status'] == 'power_profile_missing'


def test_crash_reservation_recovery(tmp_path):
    arm, package = setup(tmp_path)
    class Crash(BaseException): pass
    original = registry._write_registration
    try:
        registry._write_registration = lambda *args: (_ for _ in ()).throw(Crash())
        with pytest.raises(Crash): registry.register(arm, 'H-1', package, root=tmp_path, now=NOW, quota=True)
    finally:
        registry._write_registration = original
    assert len(registry.orphan_reservations(tmp_path)) == 1
    sha = registry.register(arm, 'H-1', package, root=tmp_path, now=NOW + timedelta(seconds=10), quota=True)
    assert quota.slots(tmp_path)[0]['manifest_sha256'] == sha
    assert not registry.orphan_reservations(tmp_path)
