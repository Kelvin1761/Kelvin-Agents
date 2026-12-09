"""Frozen forward-only NBA binary logit treatment."""
import hashlib
import math
from pathlib import Path
import re

import hkjc_registered_arm as storage
import learning_arm_dsl as dsl

SAFE_ID = re.compile(r'nba-[a-zA-Z0-9_-]+\Z')
_canonical = storage._canonical

def fixed_offset(arm_id, template_id, delta_logit):
    t = dsl.TEMPLATES.get(template_id)
    if not isinstance(arm_id, str) or not SAFE_ID.fullmatch(arm_id) or template_id != 'hyp_gap' or not t or t['atom'] not in dsl.atoms().get('nba', []):
        raise ValueError('invalid NBA arm or cohort')
    expected = -0.10 if t['direction'] == 'model_over' else 0.10
    if type(delta_logit) not in (int, float) or not math.isfinite(delta_logit) or delta_logit != expected:
        raise ValueError('invalid fixed logit offset or direction')
    return {'arm_id': arm_id, 'template_id': template_id, 'atom': t['atom'], 'direction': t['direction'], 'delta_logit': delta_logit, 'mode': 'forward_blind', 'version': 2, 'program_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}

def freeze_once(root, arm_id, fit):
    # Storage validates HKJC identifiers; use its atomic implementation with an
    # NBA identifier accepted by the same locking and digest machinery.
    import fcntl, json, os, tempfile
    if not isinstance(arm_id, str) or not SAFE_ID.fullmatch(arm_id): raise ValueError('invalid arm id')
    folder = Path(root) / 'learning' / 'frozen'
    for part in (folder.parent, folder, folder / arm_id):
        if part.is_symlink(): raise ValueError('frozen symlink rejected')
    folder.mkdir(parents=True, exist_ok=True)
    fd = os.open(folder / (arm_id + '.lock'), os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'r+') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        target = folder / arm_id; target.mkdir(exist_ok=True)
        files = list(target.glob('*.json'))
        if len(files) > 1: raise ValueError('multiple frozen files')
        if files:
            if files[0].is_symlink(): raise ValueError('frozen symlink rejected')
            doc = dsl.load_dsl_json(files[0].read_text()); sha = hashlib.sha256(_canonical(doc)).hexdigest()
            if files[0].stem != sha or doc.get('arm_id') != arm_id: raise ValueError('frozen digest mismatch')
            return sha, doc
        doc = fit()
        if doc.get('arm_id') != arm_id: raise ValueError('frozen identity mismatch')
        raw = _canonical(doc); sha = hashlib.sha256(raw).hexdigest()
        fd, name = tempfile.mkstemp(dir=target, prefix='.frozen-')
        try:
            with os.fdopen(fd, 'wb') as out: out.write(raw); out.flush(); os.fsync(out.fileno())
            os.link(name, target / (sha + '.json'))
            fd = os.open(target, os.O_RDONLY)
            try: os.fsync(fd)
            finally: os.close(fd)
        finally: os.unlink(name)
        return sha, doc

def load_fixed(root, arm_id, sha, template_id, delta_logit):
    if not isinstance(arm_id, str) or not SAFE_ID.fullmatch(arm_id) or not isinstance(sha, str) or not re.fullmatch(r'[0-9a-f]{64}', sha): raise ValueError('invalid frozen identity')
    folder = Path(root) / 'learning' / 'frozen' / arm_id; path = folder / (sha + '.json')
    if any(p.is_symlink() for p in (folder.parent.parent, folder.parent, folder, path)): raise ValueError('frozen symlink rejected')
    doc = dsl.load_dsl_json(path.read_text()); expected = fixed_offset(arm_id, template_id, delta_logit)
    if hashlib.sha256(_canonical(doc)).hexdigest() != sha: raise ValueError('frozen digest mismatch')
    program = doc.get('program_sha256')
    if not isinstance(program, str) or not re.fullmatch(r'[0-9a-f]{64}', program): raise ValueError('invalid program hash')
    expected['program_sha256'] = program
    if doc != expected: raise ValueError('frozen treatment mismatch')
    return doc

def apply_offset(p_final, group, frozen):
    if type(group) is not bool or type(p_final) not in (int, float) or not math.isfinite(p_final) or not 0 < p_final < 1: raise ValueError('invalid probability or cohort')
    expected = fixed_offset(frozen['arm_id'], frozen['template_id'], frozen['delta_logit'])
    if any(frozen.get(k) != v for k, v in expected.items() if k != 'program_sha256'): raise ValueError('invalid frozen treatment')
    if not group: return p_final
    x = math.log(p_final) - math.log1p(-p_final) + frozen['delta_logit']
    return 1 / (1 + math.exp(-x)) if x >= 0 else math.exp(x) / (1 + math.exp(x))
