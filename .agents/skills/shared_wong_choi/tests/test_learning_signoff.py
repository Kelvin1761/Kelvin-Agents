import copy
import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import learning_signoff as signoff
import learning_registry as registry
from test_learning_registry import setup, NOW, isolate_witness_root


@pytest.mark.parametrize(('domain', 'expected'), [
    ('hkjc', 'c561a230fc35f0354afd320be6bf6e135fd173142ef7b1fa7029f186bdbab632'),
    ('au', '057531a44a99080a229199cec08cbec1f193593d2ba2408b1e7770f3709af554'),
])
def test_legacy_brief_hash_unchanged(domain, expected):
    proposal = {'domain': domain, 'dsl': {'domain': domain, 'version': 2,
                'sample_unit': 'race: meeting|race', 'template_id': 'hkjc_draw_one'}}
    data = {'power': b'{}', 'family': b'{}', 'rules': b'rules', 'weights': b'{}'}
    brief = signoff.make_brief(proposal, data, {'proposal': 'a' * 64})
    assert hashlib.sha256(brief.encode()).hexdigest() == expected


def mock_runner(root, reply='VERDICT: SHIP', *, role='review', model='gpt-6.2-sol'):
    def run(*args):
        row = {'ts': NOW.timestamp() - 1, 'role': role, 'ok': True,
               'model': model, 'thread_id': 'test-thread',
               'output_sha256': hashlib.sha256(reply.encode()).hexdigest(),
               'prompt_sha256': hashlib.sha256(args[0].encode()).hexdigest()}
        (root / 'codex_delegations.jsonl').write_text(json.dumps(row) + '\n')
        return row['model'], reply
    return run


def prepared(root, reply='VERDICT: SHIP'):
    arm, package = setup(root)
    path = root / 'learning/proposals/2026Q3/au/arm-1.json'
    result = signoff.review_proposal(path, root=root, now=NOW,
                                     runner=mock_runner(root, reply))
    package.update(signoff=result['signoff'], bundle_sha256=result['bundle_sha256'])
    return arm, package, path


def test_signed_registration_and_idempotence(tmp_path):
    arm, package, path = prepared(tmp_path)
    first = registry.register(arm, 'H-1', package, root=tmp_path, proposal=path, now=NOW)
    assert registry.register(arm, 'H-1', package, root=tmp_path, proposal=path, now=NOW) == first


def test_forged_ship_and_changed_attachment(tmp_path):
    arm, package, path = prepared(tmp_path, 'VERDICT: FIX')
    fake = copy.deepcopy(package)
    fake['signoff']['verdict'] = 'SHIP'
    with pytest.raises(ValueError, match='signoff'):
        registry.register(arm, 'H-1', fake, root=tmp_path, proposal=path, now=NOW)
    path.with_suffix('.devdata').write_bytes(b'changed')
    with pytest.raises(ValueError):
        registry.register(arm, 'H-1', package, root=tmp_path, proposal=path, now=NOW)


def test_replay_other_proposal(tmp_path):
    arm, package, path = prepared(tmp_path)
    other = tmp_path / 'other'
    _, _, other_path = prepared(other)
    with pytest.raises(ValueError):
        registry.register(arm, 'H-1', package, root=other, proposal=other_path, now=NOW)


def test_timeout_and_quota_are_pending(tmp_path):
    setup(tmp_path)
    path = tmp_path / 'learning/proposals/2026Q3/au/arm-1.json'
    def timeout(*args):
        raise subprocess.TimeoutExpired('mock', 1)
    assert signoff.review_proposal(path, root=tmp_path, runner=timeout)['status'] == 'pending'
    assert signoff.review_proposal(path, root=tmp_path, runner=lambda *a: None)['status'] == 'pending'


def test_review_text_tampering_is_rejected(tmp_path):
    arm, package, path = prepared(tmp_path)
    bundle = tmp_path / 'learning/signoffs' / (package['bundle_sha256'] + '.json')
    content = json.loads(bundle.read_text())
    content['review'] = 'VERDICT: FIX'
    bundle.write_text(json.dumps(content))
    with pytest.raises(ValueError, match='signoff'):
        registry.register(arm, 'H-1', package, root=tmp_path, proposal=path, now=NOW)


def test_review_and_register_leaves_fix_pending(tmp_path):
    setup(tmp_path)
    path = tmp_path / 'learning/proposals/2026Q3/au/arm-1.json'
    assert signoff.review_and_register(path, 'H-1', root=tmp_path, now=NOW,
        runner=mock_runner(tmp_path, 'VERDICT: FIX')) == {'status': 'pending'}
    assert not (tmp_path / 'learning/arms').exists()
    result = signoff.review_and_register(path, 'H-1', root=tmp_path, now=NOW,
        runner=mock_runner(tmp_path))
    assert result['status'] == 'registered'


def test_forged_bundle_without_delegation_is_rejected(tmp_path):
    arm, package, path = prepared(tmp_path)
    (tmp_path / 'codex_delegations.jsonl').unlink()
    with pytest.raises(ValueError, match='signoff'):
        registry.register(arm, 'H-1', package, root=tmp_path, proposal=path, now=NOW)
    assert signoff.review_proposal(path, root=tmp_path, now=NOW,
        runner=lambda *a: ('gpt-6.2-sol', 'VERDICT: SHIP'))['status'] == 'pending'


def test_bad_existing_signoff_and_family_closure_pending(tmp_path):
    setup(tmp_path)
    path = tmp_path / 'learning/proposals/2026Q3/au/arm-1.json'
    folder = tmp_path / 'learning/signoffs'
    folder.mkdir(parents=True)
    (folder / 'bad.json').write_text(json.dumps({'signoff': []}))
    def close_during_review(*args):
        result = mock_runner(tmp_path)(*args)
        registry.close_family(tmp_path, 'au-L4-2026Q3', now=NOW)
        return result
    result = signoff.review_and_register(path, 'H-1', root=tmp_path, now=NOW, runner=close_during_review)
    assert result['status'] == 'pending' and 'family closed' in result['reason']


def test_family_extra_fields_not_sent(tmp_path):
    setup(tmp_path)
    path = tmp_path / 'learning/proposals/2026Q3/au/arm-1.json'
    family = tmp_path / 'learning/families/au-L4-2026Q3.json'
    data = json.loads(family.read_text())
    data['secret_extra'] = 'do-not-send-this'
    family.write_text(json.dumps(data))
    def inspect(brief, timeout):
        assert 'do-not-send-this' not in brief
        assert 'family_id' in brief
        return None
    assert signoff.review_proposal(path, root=tmp_path, now=NOW, runner=inspect)['status'] == 'pending'


def test_duplicate_delegation_timestamp_rejected(tmp_path):
    setup(tmp_path)
    path = tmp_path / 'learning/proposals/2026Q3/au/arm-1.json'
    def conflicting(*args):
        result = mock_runner(tmp_path)(*args)
        log = tmp_path / 'codex_delegations.jsonl'
        row = json.loads(log.read_text())
        row['ok'] = False
        log.write_text(json.dumps(row) + '\n' + log.read_text())
        return result
    result = signoff.review_proposal(path, root=tmp_path, now=NOW, runner=conflicting)
    assert result['status'] == 'pending' and 'duplicate' in result['reason']


def test_deep_and_oversized_json_remain_pending(tmp_path):
    setup(tmp_path)
    path = tmp_path / 'learning/proposals/2026Q3/au/arm-1.json'
    for raw in (b'[' * 2000 + b'0' + b']' * 2000, b' ' * (signoff.MAX_JSON_BYTES + 1)):
        path.write_bytes(raw)
        path.with_suffix('.sha256').write_text(hashlib.sha256(raw).hexdigest())
        result = signoff.review_proposal(path, root=tmp_path, now=NOW)
        assert result['status'] == 'pending' and result['reason']


def test_nested_extra_fields_never_in_brief(tmp_path):
    setup(tmp_path)
    path = tmp_path / 'learning/proposals/2026Q3/au/arm-1.json'
    proposal, data, hashes = signoff.attachments(path, tmp_path)
    proposal['power']['dev_corpus']['secret'] = 'SECRET_NESTED'
    result = json.loads(data['power'])
    result['runs']['runs'][0]['secret'] = 'SECRET_RUN'
    data['power'] = json.dumps(result).encode()
    family = json.loads(data['family'])
    family['extra'] = {'secret': 'SECRET_FAMILY'}
    data['family'] = json.dumps(family).encode()
    brief = signoff.make_brief(proposal, data, hashes)
    assert 'SECRET_' not in brief
    assert 'pass_rate' in brief and 'verdict' in brief


def test_changed_family_seal_never_generates_brief(tmp_path):
    setup(tmp_path)
    path = tmp_path / 'learning/proposals/2026Q3/au/arm-1.json'
    family = tmp_path / 'learning/families/au-L4-2026Q3.json'
    doc = json.loads(family.read_text())
    doc['alpha'] = .04
    family.write_text(json.dumps(doc))
    called = []
    result = signoff.review_proposal(path, root=tmp_path, now=NOW, runner=lambda *a: called.append(a))
    assert result['status'] == 'pending' and 'family seal mismatch' in result['reason']
    assert not called


def test_cli_registration_rejects_pending_hypothesis(tmp_path):
    arm, package, path = prepared(tmp_path)
    ledger = tmp_path / 'learning/hypotheses.jsonl'
    row = json.loads(ledger.read_text())
    row['state'] = 'pending_review'
    ledger.write_text(json.dumps(row) + '\n')
    with pytest.raises(ValueError, match='pending review'):
        registry.register(arm, 'H-1', package, root=tmp_path, proposal=path, now=NOW)
    assert not (tmp_path / 'learning/arms').exists()


def test_resealed_family_mismatching_screen_never_generates_brief(tmp_path):
    setup(tmp_path)
    path = tmp_path / 'learning/proposals/2026Q3/au/arm-1.json'
    family = tmp_path / 'learning/families/au-L4-2026Q3.json'
    doc = json.loads(family.read_text())
    doc['sealed_at'] = '2026-05-01T00:00:00+00:00'
    doc['sha256'] = signoff.dsl.family_digest(doc)
    family.write_text(json.dumps(doc))
    called = []
    result = signoff.review_proposal(path, root=tmp_path, now=NOW, runner=lambda *a: called.append(a))
    assert result['status'] == 'pending' and 'screen family mismatch' in result['reason']
    assert not called


@pytest.mark.parametrize('role,model,accepted', [
    ('review', 'gpt-6.2-sol', True),
    ('review_sol', 'gpt-6.2-sol', True),
    ('review', 'gpt-6.2-astra', True),
    ('review_sol', 'gpt-6.2-astra', True),
    ('grunt', 'gpt-6.2-sol', False),
    ('quick', 'gpt-6.2-astra', False),
    ('review_sol', 'gpt-5-terra', False),
    ('review', 'gemini-helium', False),
])
def test_attack_review_sol_role_and_shared_astra_sol_allowlist(tmp_path, role, model, accepted):
    """Attack 5: find_provenance accepts review/review_sol with Astra/Sol only, shared with registry."""
    root = tmp_path / f'{role}-{model}'
    root.mkdir()
    arm, package = setup(root)
    path = root / 'learning/proposals/2026Q3/au/arm-1.json'
    result = signoff.review_proposal(path, root=root, now=NOW,
                                     runner=mock_runner(root, role=role, model=model))
    if accepted:
        assert result['status'] == 'signed'
        package.update(signoff=result['signoff'], bundle_sha256=result['bundle_sha256'])
        assert registry.register(arm, 'H-1', package, root=root, proposal=path, now=NOW)
    else:
        assert result['status'] == 'pending'
        # Even a hand-forged provenance record must be rejected by both signoff and registry
        review_text = 'VERDICT: SHIP'
        review_sha = hashlib.sha256(review_text.encode()).hexdigest()
        proposal, data, hashes = signoff.attachments(path, root)
        prompt_sha = hashlib.sha256(signoff.make_brief(proposal, data, hashes).encode()).hexdigest()
        ts = NOW.timestamp() - 1
        row = {'ts': ts, 'role': role, 'ok': True, 'model': model, 'thread_id': 't-bad',
               'output_sha256': review_sha, 'prompt_sha256': prompt_sha}
        (root / 'codex_delegations.jsonl').write_text(json.dumps(row) + '\n')
        with pytest.raises(ValueError, match='provenance'):
            signoff.find_provenance(root, model, review_sha, NOW.isoformat(), prompt_sha)
        assert signoff.is_allowed_review_model(model) is (model in ('gpt-6.2-sol', 'gpt-6.2-astra'))
