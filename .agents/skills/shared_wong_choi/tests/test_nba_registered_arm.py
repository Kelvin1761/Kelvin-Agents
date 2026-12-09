import hashlib
import json
import math
from datetime import datetime, timezone
from pathlib import Path
import sys

import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import learning_arm_dsl as dsl
import learning_proposer as proposer
import learning_registry as registry
import learning_signoff as signoff
import nba_registered_arm as arm


def test_fixed_treatment_and_fail_closed(tmp_path, monkeypatch):
    doc = arm.fixed_offset('nba-example', 'hyp_gap', .1)
    assert arm.apply_offset(.5, True, doc) == pytest.approx(1 / (1 + math.exp(-.1)))
    assert arm.apply_offset(.5, False, doc) == .5
    for invalid in (-.1, .2, True, float('nan')):
        with pytest.raises(ValueError): arm.fixed_offset('nba-example', 'hyp_gap', invalid)
    monkeypatch.setattr(dsl, 'atoms', lambda: {'nba': []})
    with pytest.raises(ValueError): arm.fixed_offset('nba-example', 'hyp_gap', .1)


def test_nba_registration_and_revalidation(tmp_path, monkeypatch):
    quarter = '2027Q1'; t = dsl.TEMPLATES['hyp_gap']
    member = json.loads(json.dumps(dsl.mechanism_key('nba', [t['atom']], t['direction'])))
    family = dict(family_id='nba-L4-2027Q1', domain='nba', quarter=quarter, alpha=.05, correction='holm', members=[member], sealed_at='2026-12-01T00:00:00Z')
    family['sha256'] = dsl.family_digest(family)
    folder = tmp_path / 'learning/families'; folder.mkdir(parents=True)
    (folder / (family['family_id'] + '.json')).write_text(json.dumps(family))
    screen = dict(domain='nba', quarter=quarter, exploratory=False, presealed=True, family=family, generated_at='2027-04-08T00:00:00Z', nominations=[dict(member=member, nomination='candidate')])
    folder = tmp_path / 'learning/screens' / quarter; folder.mkdir(parents=True)
    (folder / 'nba.json').write_text(json.dumps(screen))
    (tmp_path / 'learning/hypotheses.jsonl').write_text(json.dumps(dict(id='H-1', born='2027-04-01', domain='nba', cohort=[t['atom']], direction=t['direction'])) + '\n')
    monkeypatch.setattr(proposer.learning_split, 'read_dev', lambda *a, **k: pytest.fail('dev data read'))
    split_path = proposer.learning_split._path(tmp_path, 'nba')
    split_path.parent.mkdir(parents=True, exist_ok=True)
    split_path.write_text('{corrupt')
    (tmp_path / 'learning/power_config.json').write_text('{corrupt')  # forward-only NBA ignores dev power config
    real_exists = Path.exists
    def no_probe(self, *args, **kwargs):
        if self.name == 'power_config.json': raise PermissionError('NBA must not probe power config')
        return real_exists(self, *args, **kwargs)
    monkeypatch.setattr(Path, 'exists', no_probe)
    monkeypatch.setattr(proposer.learning_split, 'optional_split', lambda *a: pytest.fail('split manifest read'))
    now = datetime(2027, 5, 1, tzinfo=timezone.utc)
    proposal = proposer.propose(quarter, 'nba', root=tmp_path, now=now)[0]
    path = tmp_path / 'learning/proposals' / quarter / 'nba' / (proposal['arm_id'] + '.json')
    reviewed, data, hashes = signoff.attachments(path, tmp_path)
    assert 'dev' not in data and 'delta_logit' in signoff.make_brief(reviewed, data, hashes)
    def runner(brief, timeout):
        reply = 'VERDICT: SHIP'
        row = dict(ts=now.timestamp() - 1, role='review', ok=True, model='gpt-6.2-sol',
                   thread_id='nba-test', output_sha256=hashlib.sha256(reply.encode()).hexdigest(),
                   prompt_sha256=hashlib.sha256(brief.encode()).hexdigest())
        (tmp_path / 'codex_delegations.jsonl').write_text(json.dumps(row) + '\n')
        return row['model'], reply
    signed = signoff.review_proposal(path, root=tmp_path, now=now, runner=runner)
    assert signed['status'] == 'signed', signed
    package = dict(metadata=proposal['metadata'], signoff=signed['signoff'], bundle_sha256=signed['bundle_sha256'])
    with pytest.raises(ValueError, match='signoff'):
        registry.register(proposal['dsl'], 'H-1', dict(metadata=proposal['metadata']), proposal=path, root=tmp_path, now=now)
    with pytest.raises(ValueError, match='signoff'):
        registry.register(proposal['dsl'], 'H-1', dict(package, bundle_sha256='0' * 64), proposal=path, root=tmp_path, now=now)
    bundle = tmp_path / 'learning/signoffs' / (signed['bundle_sha256'] + '.json')
    original = bundle.read_bytes()
    bundle.write_bytes(original + b' ')
    with pytest.raises(ValueError, match='signoff'):
        registry.register(proposal['dsl'], 'H-1', package, proposal=path, root=tmp_path, now=now)
    bundle.write_bytes(original)
    sha = registry.register(proposal['dsl'], 'H-1', package, proposal=path, root=tmp_path, now=now)
    assert registry.lookup(proposal['arm_id'], tmp_path) == sha
    manifest = json.loads((tmp_path / 'learning/arms' / proposal['arm_id'] / (sha + '.json')).read_text())
    assert manifest['power_report']['frozen']['delta_logit'] == .1
    frozen = tmp_path / 'learning/frozen' / proposal['arm_id'] / (hashes['weights'] + '.json')
    frozen.write_text('{}')
    with pytest.raises(ValueError): registry.lookup(proposal['arm_id'], tmp_path)
    assert sha


def test_nba_monthly_quota(tmp_path):
    import learning_quota as quota
    assert quota.reserve(tmp_path, '2027-05', 'nba', 'nba-one', 'a'*64, '2027-05-01')
    with pytest.raises(ValueError, match='quota_full'):
        quota.reserve(tmp_path, '2027-05', 'nba', 'nba-two', 'b'*64, '2027-05-02')
    assert quota.reserve(tmp_path, '2027-06', 'nba', 'nba-two', 'b'*64, '2027-06-01')
