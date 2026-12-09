"""HKJC dev-only fixed group offset. Input provenance must be verified by caller.

This module does not register arms or certify a power estimate. Each input race
must contain all runners with a known, pre-race boolean group indicator.
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import re
import tempfile
from datetime import date

DEV_START = date(2020, 9, 1)
DEV_END = date(2024, 7, 31)
TEMPLATES = {'hkjc_draw_one': 'draw:1檔', 'hkjc_days_ind': 'days:隔 36–89 日'}
SAFE_ID = re.compile(r'hkjc-[a-zA-Z0-9_-]+\Z')


def _canonical(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode('utf-8')


def fit_offset(arm_id, template_id, races, *, source_sha256, fit_before):
    """Estimate conditional group logit coefficient and shrink it by 50%.

    Inputs are explicitly restricted to the dev window, strictly before the
    supplied Hong Kong registration date. No path or corpus is read here.
    The caller must establish pre-race atom provenance and pairing separately.
    """
    import numpy as np
    from sklearn.linear_model import LogisticRegression

    if not isinstance(arm_id, str) or not SAFE_ID.fullmatch(arm_id):
        raise ValueError('invalid arm id')
    if template_id not in TEMPLATES:
        raise ValueError('unknown HKJC template')
    if not isinstance(source_sha256, str) or not re.fullmatch(r'[0-9a-f]{64}', source_sha256):
        raise ValueError('invalid source digest')
    cutoff = date.fromisoformat(fit_before)
    X, Y, keys, days = [], [], set(), set()
    for race in races:
        day = date.fromisoformat(race['date'])
        if not DEV_START <= day <= DEV_END or day >= cutoff:
            raise ValueError('race outside dev or on/after registration date')
        key = (race['meeting'], race['race'])
        if key in keys:
            raise ValueError('duplicate race')
        keys.add(key); days.add(day.isoformat())
        horses = race['horses']
        if len(horses) < 4:
            raise ValueError('incomplete race')
        ids = [h['n'] for h in horses]
        if len(set(ids)) != len(ids):
            raise ValueError('duplicate runner')
        if any(type(h.get('group')) is not bool or type(h.get('pos')) is not int or h['pos'] < 1
               or type(h.get('raw')) not in (int, float) or not math.isfinite(h['raw']) for h in horses):
            raise ValueError('missing or invalid runner input')
        if sum(h['pos'] <= 3 for h in horses) != 3:
            raise ValueError('incomplete top three')
        mean = sum(h['raw'] for h in horses) / len(horses)
        field = math.log(3 / (len(horses) - 3))
        X.extend([[h['raw'] - mean, field, int(h['group'])] for h in horses])
        Y.extend([int(h['pos'] <= 3) for h in horses])
    if not X or len({x[2] for x in X}) != 2 or len(set(Y)) != 2:
        raise ValueError('insufficient group or outcome variation')
    model = LogisticRegression(C=1e6, max_iter=5000).fit(np.asarray(X), np.asarray(Y))
    intercept = float(model.intercept_[0])
    alpha, gamma, beta = map(float, model.coef_[0])
    if not all(math.isfinite(x) for x in (intercept, alpha, gamma, beta)) or alpha <= 0 or beta >= 0:
        raise ValueError('invalid calibration or group direction')
    delta_logit = .5 * beta
    delta_raw = delta_logit / alpha
    if not math.isfinite(delta_raw):
        raise ValueError('invalid offset')
    return {'arm_id': arm_id, 'template_id': template_id, 'atom': TEMPLATES[template_id],
            'direction': 'model_over', 'delta_logit': delta_logit, 'delta_raw': delta_raw,
            'fit': {'intercept': intercept, 'alpha': alpha, 'gamma': gamma, 'beta': beta,
                    'shrinkage': .5, 'fit_before_hk_date': fit_before, 'dev_start': DEV_START.isoformat(),
                    'dev_end': DEV_END.isoformat(), 'source_sha256': source_sha256,
                    'races': len(keys), 'days': len(days), 'runners': len(Y)},
            'program_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}


def apply_offset(raw, group, frozen):
    if type(group) is not bool or type(raw) not in (int, float) or not math.isfinite(raw):
        raise ValueError('invalid raw or unknown group')
    delta = frozen['delta_raw']
    if type(delta) not in (int, float) or not math.isfinite(delta) or delta >= 0:
        raise ValueError('invalid frozen offset')
    return raw + delta if group else raw


def freeze_once(root, arm_id, fit):
    """Atomically publish one immutable, content-addressed fit per arm."""
    if not isinstance(arm_id, str) or not SAFE_ID.fullmatch(arm_id):
        raise ValueError('invalid arm id')
    folder = Path(root) / 'learning' / 'frozen'
    for part in (folder.parent, folder, folder / arm_id):
        if part.is_symlink():
            raise ValueError('frozen symlink rejected')
    folder.mkdir(parents=True, exist_ok=True)
    lock = folder / (arm_id + '.lock')
    fd = os.open(lock, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'r+') as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        target = folder / arm_id
        target.mkdir(exist_ok=True)
        files = list(target.glob('*.json'))
        if len(files) > 1:
            raise ValueError('multiple frozen files')
        if files:
            path = files[0]
            if path.is_symlink():
                raise ValueError('frozen symlink rejected')
            raw = path.read_bytes(); sha = hashlib.sha256(raw).hexdigest()
            if path.stem != sha:
                raise ValueError('frozen digest mismatch')
            doc = json.loads(raw)
            if doc.get('arm_id') != arm_id:
                raise ValueError('frozen identity mismatch')
            return sha, doc
        doc = fit()
        if doc.get('arm_id') != arm_id:
            raise ValueError('frozen identity mismatch')
        raw = _canonical(doc); sha = hashlib.sha256(raw).hexdigest()
        temp_fd, name = tempfile.mkstemp(dir=target, prefix='.frozen-')
        try:
            with os.fdopen(temp_fd, 'wb') as temp:
                temp.write(raw); temp.flush(); os.fsync(temp.fileno())
            os.link(name, target / (sha + '.json'))
            dir_fd = os.open(target, os.O_RDONLY)
            try: os.fsync(dir_fd)
            finally: os.close(dir_fd)
        finally:
            os.unlink(name)
        return sha, doc
