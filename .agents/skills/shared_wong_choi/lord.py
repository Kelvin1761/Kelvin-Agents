"""Pure LORD++ accounting; callers must ensure valid conditional null p-values.

The guarantee requires appropriate independence/conditional super-uniformity; a
shared historical dataset and ordinary bootstrap p-values do not establish it.
This module does not read a queue or authorize a research judgment.
"""
from __future__ import annotations

import math
import hashlib
import json
import unicodedata

ALPHA = 0.05
INITIAL_WEALTH = ALPHA / 2
MIN_POWER = 0.5
GAMMA_VERSION = 'piecewise_v1'
LEGACY_VERSION = 'harmonic_pair_v0'


def gamma(index, version=GAMMA_VERSION):
    """Positive, prespecified sequence with sum_{i>=1} gamma_i = 1."""
    if type(index) is not int or index < 1:
        raise ValueError('gamma index must be a positive integer')
    if version == LEGACY_VERSION:
        return 1.0 / (index * (index + 1))
    if version != GAMMA_VERSION:
        raise ValueError('unknown gamma version')
    if index <= 5:
        return .17
    if index <= 19:
        return .01
    return .01 / ((index - 19) * (index - 18))


def config_hash(version):
    data = {'alpha': ALPHA, 'w0': INITIAL_WEALTH, 'gamma_version': version}
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def initial_state():
    return {'method': 'LORD++', 'alpha': ALPHA, 'initial_wealth': INITIAL_WEALTH,
            'gamma_version': GAMMA_VERSION, 'config_hash': config_hash(GAMMA_VERSION),
            'tested': 0, 'rejection_times': [], 'spent': 0.0,
            'wealth': INITIAL_WEALTH, 'rejected': 0, 'fingerprints': []}


LEDGER_DOMAINS = ('au', 'hkjc', 'nba', 'tennis')


def _validate(state):
    if not isinstance(state, dict) or state.get('method') != 'LORD++' or state.get('alpha') != ALPHA or state.get('initial_wealth') != INITIAL_WEALTH:
        raise ValueError('invalid LORD state')
    version = state.get('gamma_version', LEGACY_VERSION)
    if version not in (LEGACY_VERSION, GAMMA_VERSION):
        raise ValueError('unknown gamma version')
    if ('gamma_version' in state or 'config_hash' in state) and state.get('config_hash') != config_hash(version):
        raise ValueError('invalid LORD config hash')
    fingerprints = state.get('fingerprints')
    if not isinstance(fingerprints, list) or len(fingerprints) != state.get('tested') or len(set(fingerprints)) != len(fingerprints) or any(not isinstance(x, str) or len(x) != 64 or any(c not in '0123456789abcdef' for c in x) for x in fingerprints):
        raise ValueError('invalid LORD fingerprints')
    count, times = state.get('tested'), state.get('rejection_times')
    if (type(count) is not int or count < 0 or not isinstance(times, list)
            or any(type(t) is not int or t < 1 or t > count for t in times)
            or times != sorted(set(times)) or state.get('rejected') != len(times)):
        raise ValueError('invalid LORD test history')
    for key in ('spent', 'wealth'):
        if type(state.get(key)) not in (int, float) or not math.isfinite(state[key]) or state[key] < -1e-12:
            raise ValueError('invalid LORD accounting')
    # The rejection times determine every past threshold, including those for
    # non-rejections. Recompute spending so a damaged ledger cannot mint alpha.
    spent = 0.0
    previous = []
    index = 0
    for t in range(1, count + 1):
        spent += INITIAL_WEALTH * gamma(t, version)
        if previous:
            spent += (ALPHA - INITIAL_WEALTH) * gamma(t - previous[0], version)
            spent += ALPHA * sum(gamma(t - r, version) for r in previous[1:])
        if index < len(times) and times[index] == t:
            previous.append(t)
            index += 1
    if not math.isclose(state['spent'], spent, rel_tol=1e-10, abs_tol=1e-12):
        raise ValueError('inconsistent LORD spending')
    expected = INITIAL_WEALTH - spent + ((ALPHA - INITIAL_WEALTH) + ALPHA * (len(times) - 1) if times else 0)
    if not math.isclose(state['wealth'], expected, rel_tol=1e-10, abs_tol=1e-12):
        raise ValueError('inconsistent LORD wealth')
    # 新版帳判過嘢就一定要記上次判決 domain（輪轉用）；舊版帳（harmonic_pair_v0）照讀（Astra r2）
    if (state.get('gamma_version', LEGACY_VERSION) != LEGACY_VERSION and state.get('tested')
            and state.get('last_domain') not in LEDGER_DOMAINS):
        raise ValueError('last judged domain missing or invalid in LORD ledger')


def next_alpha(state):
    _validate(state)
    t = state['tested'] + 1
    times = state['rejection_times']
    version = state.get('gamma_version', LEGACY_VERSION)
    amount = INITIAL_WEALTH * gamma(t, version)
    if times:
        amount += (ALPHA - INITIAL_WEALTH) * gamma(t - times[0], version)
        amount += ALPHA * sum(gamma(t - r, version) for r in times[1:])
    if amount > state['wealth'] + 1e-12:
        raise ValueError('insufficient LORD wealth')
    return amount


DEFAULT_RULE = 'racing_fixed_tilt_v1'


def fingerprint(proposal):
    def normalize(value):
        if isinstance(value, str):
            return unicodedata.normalize('NFKC', value).strip().casefold()
        if isinstance(value, dict):
            result = {}
            for key, item in value.items():
                if not isinstance(key, str):
                    raise ValueError('invalid fingerprint key')
                key = normalize(key)
                if key in result:
                    raise ValueError('duplicate normalized key')
                result[key] = normalize(item)
            return result
        if isinstance(value, list):
            return [normalize(item) for item in value]
        if value is None or type(value) is bool:
            return value
        if type(value) is int or (type(value) is float and math.isfinite(value)):
            # 規則：等值數字同一指紋（2 == 2.0），用最短十進制表示，避免改格式重複攞 wealth
            f = float(value)
            return {'__num__': repr(int(f)) if f.is_integer() else repr(f)}
        raise ValueError('invalid fingerprint value')
    keys = ('domain', 'field', 'condition', 'comparator', 'direction')
    if not isinstance(proposal, dict) or any(k not in proposal for k in keys):
        raise ValueError('complete hypothesis required')
    identity = {k: proposal[k] for k in keys}
    # 規則：判決方法一律入指紋，省略 = DEFAULT_RULE（Astra score r2：省略／明寫預設唔可以出兩個指紋）
    identity['rule'] = proposal.get('rule') or DEFAULT_RULE
    raw = json.dumps(normalize(identity), ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def advance(state, *, p_value=None, power_at_dev, proposal=None):
    """Return (new state, result). A power skip does not advance test time.

    Power must be established independently of the observed test result and
    eligibility rules fixed in advance; otherwise online FDR need not hold.
    """
    _validate(state)
    if type(power_at_dev) not in (int, float) or not math.isfinite(power_at_dev) or not 0 <= power_at_dev <= 1:
        raise ValueError('valid precomputed power is required')
    new = {**state, 'rejection_times': list(state['rejection_times']), 'fingerprints': list(state['fingerprints'])}
    identity = fingerprint(proposal) if proposal is not None else None
    domain = proposal.get('domain').strip().lower() if proposal is not None and isinstance(proposal.get('domain'), str) else None
    if proposal is not None and domain not in LEDGER_DOMAINS:
        raise ValueError('unknown ledger domain')  # 同指紋一樣正規化；正規化後唔喺名單就過帳前拒（Astra r3）
    if identity is not None and identity in state['fingerprints']:
        raise ValueError('duplicate hypothesis fingerprint')
    if power_at_dev < MIN_POWER:
        return new, {'status': 'underpowered', 'alpha': None}
    if type(p_value) not in (int, float) or not math.isfinite(p_value) or not 0 <= p_value <= 1:
        raise ValueError('valid p-value required')
    if identity is None:
        raise ValueError('complete hypothesis required')
    threshold = next_alpha(state)
    new['fingerprints'].append(identity)
    new['last_domain'] = domain
    t = state['tested'] + 1
    rejected = p_value <= threshold
    new['tested'] = t
    new['spent'] += threshold
    new['wealth'] -= threshold
    if rejected:
        new['rejection_times'].append(t)
        new['rejected'] += 1
        new['wealth'] += ALPHA - INITIAL_WEALTH if new['rejected'] == 1 else ALPHA
    return new, {'status': 'dev_supported' if rejected else 'dev_rejected', 'alpha': threshold}


def advance_file(path, *, proposal, p_value=None, power_at_dev):
    """Serialize read/check/update under a shared lock, replacing state atomically."""
    import fcntl
    from pathlib import Path
    from learning_chain import atomic_replace, canonical
    path = Path(path)
    with path.with_name(path.name + '.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        state = json.loads(path.read_text()) if path.exists() else initial_state()
        state, result = advance(state, proposal=proposal, p_value=p_value, power_at_dev=power_at_dev)
        atomic_replace(path, (canonical(state) + '\n').encode())
        return state, result
