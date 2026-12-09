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


def mock_runner(root, reply='VERDICT: SHIP'):
    def run(*args):
        row = {'ts': NOW.timestamp() - 1, 'role': 'review', 'ok': True,
               'model': 'gpt-6.2-sol', 'thread_id': 'test-thread',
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
    assert signoff.review_and_register(path, 'H-1', root=tmp_path, now=NOW,
                                      runner=close_during_review) == {'status': 'pending'}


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
