"""Read-only Sol registration review. A SHIP is not a model promotion."""
from __future__ import annotations
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
from datetime import datetime, timezone

import hypothesis_judge
import learning_arm_dsl as dsl
import learning_proposer

SCRIPT = Path(__file__).resolve().parents[2] / 'scripts' / 'codex_delegate.py'
SAFE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$')
FAMILY_FIELDS = frozenset({'family_id', 'domain', 'quarter', 'alpha', 'correction', 'members', 'sealed_at', 'sealed_late', 'sha256'})
MAX_JSON_BYTES = 2 * 1024 * 1024
REVIEW_ROLES = frozenset({'review', 'review_sol'})
REVIEW_MODEL = re.compile(r'(?i)(?:^|[-_ ])(?:sol|astra)(?:$|[-_ ])')


def is_allowed_review_model(model) -> bool:
    """Return True iff ``model`` is an approved independent reviewer (Astra or Sol)."""
    return isinstance(model, str) and bool(REVIEW_MODEL.search(model))


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def attachments(proposal_path, root):
    # Construct paths ourselves; never follow proposal-provided corpus paths.
    import learning_registry
    path, relative = learning_registry.formal_proposal_path(proposal_path, root)
    raw = read_json_bytes(path)
    if learning_proposer.proposal_digest(path) != digest(raw):
        raise ValueError('proposal seal mismatch')
    p = dsl.load_dsl_json(raw.decode())
    if p.get('proposal_sha256') != learning_proposer.content_digest(p):
        raise ValueError('proposal content mismatch')
    arm, domain, quarter = p['arm_id'], p['domain'], p['quarter']
    family = p['dsl']['family']
    if not all(isinstance(x, str) and SAFE.fullmatch(x) for x in (arm, domain, quarter, family)) or relative.parts != (quarter, domain, arm + '.json'):
        raise ValueError('invalid proposal identity')
    expected_status = 'dev_unavailable' if domain in ('hkjc', 'nba') and p['dsl'].get('version') == 2 else 'power_ok'
    if p.get('status') != expected_status or p.get('power', {}).get('status') != expected_status:
        raise ValueError('proposal not power_ok')
    power = p['power']
    paths = {'proposal': path, 'power': root / 'learning/power' / arm / 'result.json',
             'dev': path.with_suffix('.devdata'),
             'screen': root / 'learning/screens' / quarter / (domain + '.json'),
             'family': root / 'learning/families' / (family + '.json'),
             'rules': dsl.ATOMS_PATH}
    if expected_status == 'dev_unavailable':
        paths.pop('dev')
        if power.get('mode') != 'forward_blind': raise ValueError('invalid forward mode')
    frozen = power.get('frozen')
    if domain == 'au' or expected_status == 'dev_unavailable':
        sha = frozen['sha256']
        if not re.fullmatch(r'[0-9a-f]{64}', sha): raise ValueError('invalid frozen hash')
        paths['weights'] = root / 'learning/frozen' / arm / (sha + '.json')
    if expected_status == 'dev_unavailable':
        if domain == 'hkjc':
            import hkjc_registered_arm as hkarm
            learning_proposer.validate_hkjc_prob_mapping(p.get('prob_mapping'), p['born'])
        else:
            import nba_registered_arm as hkarm
        hkarm.load_fixed(root, arm, frozen['sha256'], p['dsl']['template_id'], frozen['delta_logit'])
    data = {}
    for name, item in paths.items():
        if item.is_symlink(): raise ValueError('attachment symlink rejected')
        data[name] = read_json_bytes(item) if name in {'proposal', 'power', 'screen', 'family', 'weights'} else item.read_bytes()
    if expected_status == 'dev_unavailable':
        data['weights'] = hkarm._canonical(dsl.load_dsl_json(data['weights'].decode()))
        if (type(p['dsl'].get('version')) is not int or p['dsl']['version'] != 2
                or p['dsl'].get('sample_unit') != learning_proposer.RULES[domain]['sample_unit']
                or p.get('metadata', {}).get('sample_unit') != learning_proposer.RULES[domain]['sample_unit']
                or set(power) != {'status', 'mode', 'result_sha256', 'frozen'}
                or set(frozen) != {'status', 'sha256', 'delta_logit'} or frozen['status'] != 'sealed'
                or dsl.load_dsl_json(data['power'].decode()) != {'status': 'dev_unavailable', 'mode': 'forward_blind'}):
            raise ValueError('invalid HKJC blind proposal')
    family_doc = dsl.load_dsl_json(data['family'].decode())
    if (not isinstance(family_doc, dict) or family_doc.get('sha256') != dsl.family_digest(family_doc)
            or dsl.read_family(family, domain, allow_exploratory=True, root=root) != family_doc):
        raise ValueError('family seal mismatch')
    screened = dsl.load_dsl_json(data['screen'].decode())
    if not isinstance(screened, dict) or screened.get('family') != family_doc:
        raise ValueError('screen family mismatch')
    hashes = {k: digest(v) for k, v in data.items()}
    if (hashes['power'] != power.get('result_sha256') or (expected_status != 'dev_unavailable' and hashes['dev'] != power.get('dev_corpus', {}).get('sha256'))
            or hashes['screen'] != p.get('screen_sha256') or hashes['rules'] != p['metadata']['source_atomic_sha256']
            or ((domain == 'au' or expected_status == 'dev_unavailable') and hashes['weights'] != frozen['sha256'])):
        raise ValueError('attachment hash mismatch')
    return p, data, hashes


def verdict(text):
    # The model must put one unambiguous verdict on its own line.
    lines = re.findall(r'(?m)^VERDICT: (SHIP|FIX)\s*$', text)
    return lines[0] if len(lines) == 1 else None


def _delegate(brief, timeout):
    with tempfile.TemporaryDirectory(prefix='learning-signoff-') as tmp:
        folder = Path(tmp)
        prompt, output = folder / 'brief.txt', folder / 'review.txt'
        prompt.write_text(brief, encoding='utf-8')
        proc = subprocess.run(['python3', str(SCRIPT), 'run', 'review', '--provider', 'codex',
                               '--read-only', '--cd', tmp, '--prompt-file', str(prompt), '--out', str(output),
                               '--title', 'Learning registration review', '--timeout', str(timeout)],
                              capture_output=True, text=True, timeout=timeout + 30)
        match = re.search(r'Codex review（([^）]+)）完成', proc.stdout)
        if proc.returncode or not match or not is_allowed_review_model(match.group(1)) or not output.is_file():
            return None
        return match.group(1), output.read_text(encoding='utf-8')


def read_json_bytes(path):
    with path.open('rb') as handle:
        raw = handle.read(MAX_JSON_BYTES + 1)
    if len(raw) > MAX_JSON_BYTES:
        raise ValueError('JSON exceeds size limit')
    return raw


def _select(obj, schema):
    if not isinstance(obj, dict):
        raise ValueError('expected object in brief')
    out = {}
    for key, subschema in schema.items():
        if key not in obj:
            continue
        value = obj[key]
        if value is None and key == 'split':
            out[key] = None
        elif subschema is None:
            if not isinstance(value, (str, int, float, bool, type(None))):
                raise ValueError('expected scalar in brief: ' + key)
            out[key] = value
        elif isinstance(subschema, list):
            if not isinstance(value, list): raise ValueError('expected list in brief: ' + key)
            out[key] = [_select(v, subschema[0]) if isinstance(subschema[0], dict) else
                        _scalar_list(v) if subschema[0] == 'list' else _scalar(v) for v in value]
        else:
            out[key] = _select(value, subschema)
    return out


def _scalar(value):
    if not isinstance(value, (str, int, float, bool, type(None))): raise ValueError('expected scalar')
    return value


def _scalar_list(value):
    if isinstance(value, list): return [_scalar_list(v) for v in value]
    return _scalar(value)


def _schema(fields):
    return dict.fromkeys(fields.split())


DSL_SCHEMA = _schema('domain template_id direction ruler family N min_days end_date') | {'cohort': [None], 'params': _schema('gap_pp')}
NBA_DSL_SCHEMA = DSL_SCHEMA | _schema('version sample_unit')
META_SCHEMA = _schema('arm_id baseline source_atomic_sha256 fit_cutoff sample_unit ordering cutoff_rule')
POWER_SCHEMA = _schema('mode status pass_rate gap_pp coverage seeds window result_sha256') | {
    'baseline': _schema('window_end configured_window_end contract_dev_end window_end_clamped path sha256'),
    'dev_corpus': _schema('rows min_date max_date path sha256'),
    'inputs': _schema('gap_pp coverage'),
    'frozen': _schema('status sha256 program_sha256 delta_logit') | {'weights': _schema('days36_89')},
}
PROPOSAL_SCHEMA = _schema('arm_id domain quarter born status screen_sha256 proposal_sha256') | {
    'dsl': DSL_SCHEMA, 'metadata': META_SCHEMA, 'power': POWER_SCHEMA,
    'prob_mapping': _schema('source beta_win beta_source calibration_sha256 fit_until'),
    'split': _schema('domain keys_sha256 version manifest_sha256')}
FAMILY_SCHEMA = _schema('family_id domain quarter alpha correction sealed_at sealed_late sha256') | {'members': ['list']}
RESULT_SCHEMA = _schema('arm_id domain gap_pp coverage dev_corpus_sha256 status mode') | {
    'runs': {'runs': [_schema('seed verdict')]}}
WEIGHTS_SCHEMA = _schema('arm_id same_mechanism_as program_sha256 template_id atom direction delta_logit mode version') | {
    'terms': [_schema('key kind name op value lower_exclusive bin')],
    'weights': _schema('days36_89'),
    'fit': _schema('fit_cutoff devdata_sha256 limit_exclusive max_date source snapshot_sources_sha256 snapshot_meetings')}


def make_brief(proposal, data, hashes):
    # Every object is rebuilt from its own schema, including nested objects.
    proposal_schema = PROPOSAL_SCHEMA | {'dsl': NBA_DSL_SCHEMA} if proposal.get('domain') == 'nba' else PROPOSAL_SCHEMA
    safe = {'attachment_sha256': _select(hashes, _schema('proposal power dev screen family rules weights')),
            'proposal': _select(proposal, proposal_schema),
            'power_result': _select(dsl.load_dsl_json(data['power'].decode()), RESULT_SCHEMA),
            'family': _select(dsl.load_dsl_json(data['family'].decode()), FAMILY_SCHEMA),
            'rules': data['rules'].decode(),
            'weights': _select(dsl.load_dsl_json(data['weights'].decode()), WEIGHTS_SCHEMA) if 'weights' in data else None}
    return ('Review registration eligibility only; no KEEP, deployment or model change. '
            'Use only the supplied material; do not read files, run commands or browse. '
            'Finish with exactly one line VERDICT: SHIP or VERDICT: FIX.\n' + json.dumps(safe, ensure_ascii=False))


def find_provenance(root, model, review_sha, signed, prompt_sha, *, earliest=None):
    signed_ts = datetime.fromisoformat(signed.replace('Z', '+00:00')).timestamp()
    matches = []
    rows = []
    for line in (root / 'codex_delegations.jsonl').read_text(encoding='utf-8').splitlines():
        if len(line.encode('utf-8')) > MAX_JSON_BYTES: raise ValueError('delegation JSON exceeds size limit')
        row = dsl.load_dsl_json(line)
        rows.append(row)
        if not isinstance(row, dict):
            raise ValueError('invalid delegation row')
        ts = row.get('ts')
        if (type(ts) in (int, float) and ts < signed_ts and (earliest is None or ts >= earliest)
                and row.get('role') in REVIEW_ROLES and row.get('ok') is True
                and row.get('model') == model and is_allowed_review_model(model)
                and isinstance(row.get('thread_id'), str) and row['thread_id']
                and row.get('output_sha256') == review_sha and row.get('prompt_sha256') == prompt_sha):
            matches.append({'ts': ts, 'thread_id': row['thread_id'], 'output_sha256': review_sha})
    if len(matches) != 1:
        raise ValueError('missing or ambiguous review provenance')
    if sum(1 for row in rows if row.get('ts') == matches[0]['ts']) != 1:
        raise ValueError('duplicate delegation timestamp')
    return matches[0]


def review_proposal(proposal_path, *, root=None, runner=None, now=None, timeout=1800):
    root = Path(root) if root is not None else hypothesis_judge.control_root()
    try:
        proposal, data, hashes = attachments(proposal_path, root)
        # Reuse an intact SHIP for retries instead of creating conflicting signatures.
        for existing in sorted((root / 'learning/signoffs').glob('*.json')):
            try:
                stored = dsl.load_dsl_json(read_json_bytes(existing).decode('utf-8'))
                if not isinstance(stored['signoff'], dict) or stored['signoff'].get('proposal_sha256') != hashes['proposal']:
                    continue
                verify_bundle(root, proposal_path, stored['signoff'], existing.stem)
                return {'status': 'signed', 'signoff': stored['signoff'], 'bundle_sha256': existing.stem}
            except Exception:
                continue
        # Dev corpus is summarised in the sealed proposal; do not expose unrelated files.
        brief = make_brief(proposal, data, hashes)
        started = time.time() if runner is None else None
        result = (runner or _delegate)(brief, timeout)
        if not result: return {'status': 'pending'}
        model, text = result
        decision = verdict(text)
        if not is_allowed_review_model(model) or not decision:
            return {'status': 'pending'}
        # Detect changes while Sol was reviewing.
        if attachments(proposal_path, root)[2] != hashes: return {'status': 'pending'}
        signed = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()
        provenance = find_provenance(root, model, digest(text.encode()), signed, digest(brief.encode()), earliest=started)
        signoff = {'provenance': provenance, 'reviewer_model': model, 'review_sha256': digest(text.encode()), 'verdict': decision,
                   'signed_at': signed, 'proposal_sha256': hashes['proposal'], 'power_result_sha256': hashes['power']}
        if 'weights' in hashes: signoff['frozen_sha256'] = hashes['weights']
        bundle = {'signoff': signoff, 'review': text, 'attachments': hashes}
        raw = json.dumps(bundle, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()
        sha = digest(raw)
        folder = root / 'learning/signoffs'
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / (sha + '.json')
        try:
            with target.open('xb') as f:
                f.write(raw); f.flush(); os.fsync(f.fileno())
        except FileExistsError:
            if target.is_symlink() or target.read_bytes() != raw: raise ValueError('signoff collision')
        return {'status': 'signed' if decision == 'SHIP' else 'pending', 'signoff': signoff, 'bundle_sha256': sha}
    except Exception as exc:
        return {'status': 'pending', 'reason': f'{type(exc).__name__}: {exc}'}


def verify_bundle(root, proposal_path, signoff, bundle_sha):
    if not isinstance(bundle_sha, str) or not re.fullmatch(r'[0-9a-f]{64}', bundle_sha):
        raise ValueError('invalid signoff bundle')
    path = root / 'learning/signoffs' / (bundle_sha + '.json')
    if path.is_symlink() or path.parent.is_symlink(): raise ValueError('signoff symlink rejected')
    try:
        raw = read_json_bytes(path)
        bundle = dsl.load_dsl_json(raw.decode())
        proposal, data, hashes = attachments(proposal_path, root)
        if not isinstance(signoff, dict): raise ValueError('invalid signoff')
        provenance = find_provenance(root, signoff['reviewer_model'], signoff['review_sha256'], signoff['signed_at'], digest(make_brief(proposal, data, hashes).encode()))
        if (provenance != signoff.get('provenance') or digest(raw) != bundle_sha or set(bundle) != {'signoff', 'review', 'attachments'}
                or bundle['signoff'] != signoff or bundle['attachments'] != hashes
                or digest(bundle['review'].encode()) != signoff['review_sha256']
                or verdict(bundle['review']) != 'SHIP' or signoff['verdict'] != 'SHIP'):
            raise ValueError('signoff bundle mismatch')
    except Exception as exc:
        raise ValueError(f'invalid signoff bundle: {type(exc).__name__}: {exc}') from exc


def review_and_register(proposal_path, hypothesis_id, *, root=None, runner=None, now=None, timeout=1800):
    """Optional scheduler entry point; unavailable or FIX reviews remain pending."""
    import learning_registry
    root = Path(root) if root is not None else hypothesis_judge.control_root()
    result = review_proposal(proposal_path, root=root, runner=runner, now=now, timeout=timeout)
    if result['status'] != 'signed':
        return {'status': 'pending'}
    try:
        candidate = dsl.load_dsl_json(read_json_bytes(Path(proposal_path)).decode('utf-8'))
        package = {'metadata': candidate['metadata'], 'signoff': result['signoff'],
                   'bundle_sha256': result['bundle_sha256']}
        manifest = learning_registry.register(candidate['dsl'], hypothesis_id, package,
                                              proposal=proposal_path, root=root, now=now)
        return {'status': 'registered', 'manifest_sha256': manifest}
    except Exception as exc:
        return {'status': 'pending', 'reason': f'{type(exc).__name__}: {exc}'}
