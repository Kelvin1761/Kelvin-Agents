"""PR2a: closed, non-executing arm descriptions and conservative PIT checks.

This module does not register arms. Family catalogues are read from the
control root; trusted evidence source hashes remain the caller’s responsibility.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
import hashlib
import json
import math
import re

from pathlib import Path
from zoneinfo import ZoneInfo

from hypothesis_judge import control_root
from review_ai import mechanism_key

ATOMS_PATH = Path(__file__).resolve().parent / 'resources' / 'learning_cohort_atoms.json'
FAMILY_PATTERN = re.compile(r'^(au|hkjc|nba|tennis)-L4-([0-9]{4}Q[1-4])$')


def _strict_json(text):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError('duplicate JSON key: ' + key)
            result[key] = value
        return result

    def invalid_constant(value):
        raise ValueError('invalid JSON constant: ' + value)

    def finite_float(value):
        number = float(value)
        if not math.isfinite(number):          # 例如 1e999 → inf
            raise ValueError('non-finite JSON number: ' + value)
        return number

    return json.loads(text, object_pairs_hook=pairs, parse_constant=invalid_constant, parse_float=finite_float)


def load_dsl_json(text):
    """Decode untrusted DSL JSON strictly; pass the result to validate_dsl."""
    return _strict_json(text)


def _enabled_atoms(domain):
    return {t['atom'] for t in TEMPLATES.values()
            if t['domain'] == domain and not t.get('template_status')
            and t['atom'] in atoms().get(domain, [])}


def _same_typed(a, b):
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(_same_typed(a[k], b[k]) for k in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(_same_typed(x, y) for x, y in zip(a, b))
    return a == b


def atoms():
    """Read the generated, versioned catalogue, failing closed on errors."""
    try:
        data = json.loads(ATOMS_PATH.read_text(encoding='utf-8'))
        if data['version'] != 1 or not isinstance(data['atoms'], dict):
            return {}
        return data['atoms']
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def family_digest(payload):
    """SHA-256 of canonical UTF-8 JSON excluding the sha256 field."""
    body = {k: v for k, v in payload.items() if k != 'sha256'}
    raw = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')
    return hashlib.sha256(raw).hexdigest()


DIRECTIONS = ('model_under', 'model_over')


def read_family(family_id, domain, not_after=None, *, allow_exploratory=False, root=None):
    """Read a sealed family; its directory must be writable only by trusted systems.

    A digest verifies consistency, not authenticity; the PR3 writer must enforce
    this directory trust boundary.
    """
    match = FAMILY_PATTERN.fullmatch(family_id) if isinstance(family_id, str) else None
    if not match or match.group(1) != domain:
        return None
    try:
        path = (Path(root) if root is not None else control_root()) / 'learning' / 'families' / (family_id + '.json')
        payload = _strict_json(path.read_text(encoding='utf-8'))
        if (not isinstance(payload, dict) or set(payload) not in ({'family_id', 'domain', 'quarter', 'alpha', 'correction', 'members', 'sealed_at', 'sha256'}, {'family_id', 'domain', 'quarter', 'alpha', 'correction', 'members', 'sealed_at', 'sealed_late', 'sha256'})
                or payload['family_id'] != family_id or payload['domain'] != domain or payload['quarter'] != match.group(2)
                or type(payload['alpha']) not in (int, float) or payload['alpha'] != 0.05
                or payload['correction'] != 'holm' or not isinstance(payload['members'], list) or not payload['members']
                or not isinstance(payload['sealed_at'], str) or not payload['sealed_at']
                or not isinstance(payload['sha256'], str) or payload['sha256'] != family_digest(payload)):
            return None
        sealed = _utc(payload['sealed_at'])
        quarter = match.group(2)
        zone = 'Asia/Hong_Kong' if domain == 'hkjc' else 'Australia/Sydney'
        start = datetime(int(quarter[:4]), 3 * int(quarter[-1]) - 2, 1, tzinfo=ZoneInfo(zone))
        late = sealed >= start
        if ('sealed_late' in payload and (type(payload['sealed_late']) is not bool or payload['sealed_late'] != late)) or (late and not allow_exploratory):
            return None
        if not_after is not None and sealed.date() > not_after:   # 登記之後先封印嘅 family 唔收
            return None
        members = payload['members']
        if any(not isinstance(m, list) or len(m) != 3 or m[0] != domain
               or not isinstance(m[1], list) or not m[1]
               or any(not isinstance(c, str) or not c for c in m[1])
               or m[2] not in DIRECTIONS
               or json.loads(json.dumps(mechanism_key(m[0], m[1], m[2]))) != m
               for m in members):
            return None
        if len({json.dumps(m, ensure_ascii=False) for m in members}) != len(members):
            return None
        return payload
    except (OSError, ValueError, TypeError, KeyError, OverflowError):
        return None

# Each branch accepts precisely one atom; no second term is silently discarded.
TEMPLATES = {
    'days_ind': dict(domain='au', atom='days:隔 36–89 日', direction='model_over', params={}, ruler='rank_v2_gap', N=2000, min_days=60,
                     mapping='.agents/skills/au_racing/au_wong_choi_auto/scripts/au_hypothesis_forward.py:171; .agents/skills/au_racing/au_daily_auto/au_forward_tracker.py:124'),
    'venue_poor': dict(domain='au', atom='venue:同場未上過名', direction='model_over', params={}, ruler='rank_v2_gap', N=2000, min_days=60, min_quarter='2027Q1', mapping='EXP-20261201-05'),
    'third_up': dict(domain='au', atom='prep:休後第三仗', direction='model_under', params={}, ruler='rank_v2_gap', N=2000, min_days=60, min_quarter='2027Q1', mapping='EXP-20261201-06'),
    'trip_cut': dict(domain='au', atom='trip:大幅縮程', direction='model_over', params={}, ruler='rank_v2_gap', N=2000, min_days=60, min_quarter='2027Q1', mapping='EXP-20261201-08'),
    'hkjc_draw_one': dict(domain='hkjc', atom='draw:1檔', direction='model_over', params={}, ruler='harness_ab', N=400, min_days=30, min_quarter='2027Q1', mapping='sealed barrier'),
    'hkjc_days_ind': dict(domain='hkjc', atom='days:隔 36–89 日', direction='model_over', params={}, ruler='harness_ab', N=400, min_days=30, min_quarter='2027Q1', mapping='hkjc_days_from_logic'),
    'home_revert': dict(domain='hkjc', atom='tag:大幅增程但返首本', direction='model_over', params={}, ruler='harness_ab', N=400, min_days=30,
                        template_status='blocked_open_prefix',
                        mapping='.agents/skills/hkjc_racing/hkjc_daily_auto/hkjc_forward_tracker.py:124'),
    'hyp_gap': dict(domain='nba', atom='gap:模型低過模型時隱含 ≥5pp', direction='model_under', params={'gap_pp': 5}, ruler='residual_ci', N=3205, min_days=30,
                    mapping='.agents/skills/nba/nba_daily_auto/nba_forward_tracker.py:37'),
    'exclude_game_hcp': dict(domain='tennis', atom='family:局數讓分', direction='model_over', params={}, ruler='roi_ci', N=600, min_days=30,
                             mapping='tennis-wong-choi/src/tennis_wc/select/featured_shadow.py:68; excluded_families=player_game_handicap'),
}
FIELDS = ('domain', 'template_id', 'direction', 'ruler', 'family', 'cohort', 'params', 'N', 'min_days', 'end_date')
V2_FIELDS = FIELDS + ('version', 'sample_unit')


def schema(families=None):
    """Produce a structural schema; validation also checks the sealed catalogue."""
    branches = []
    for name, t in TEMPLATES.items():
        if t.get('template_status') or t['atom'] not in _enabled_atoms(t['domain']):
            continue
        props = {k: {'const': t[k]} for k in ('domain', 'direction', 'ruler', 'N', 'min_days')}
        props.update(template_id={'const': name}, family={'type': 'string', 'pattern': '^' + t['domain'] + r'-L4-[0-9]{4}Q[1-4]$'},
                     cohort={'type': 'array', 'minItems': 1, 'maxItems': 1, 'uniqueItems': True, 'items': {'enum': [t['atom']]} },
                     params={'type': 'object', 'properties': {k: {'const': v, 'type': 'integer'} for k, v in t['params'].items()},
                             'required': list(t['params']), 'additionalProperties': False},
                     end_date={'type': 'string', 'format': 'date', 'pattern': r'^\d{4}-\d{2}-\d{2}$'})
        branches.append({'type': 'object', 'properties': props, 'required': list(FIELDS), 'additionalProperties': False})
        if t['domain'] == 'hkjc' or name == 'hyp_gap':
            v2 = dict(props, version={'const': 2}, sample_unit={'const': 'leg' if t['domain'] == 'nba' else 'race: meeting|race'})
            if name == 'hyp_gap': v2['ruler'] = {'const': 'paired_log_loss'}
            branches.append({'type': 'object', 'properties': v2, 'required': list(V2_FIELDS), 'additionalProperties': False})
    return {'$schema': 'https://json-schema.org/draft/2020-12/schema', 'oneOf': branches}


def validate_dsl(obj, registered_on, families=None, *, root=None):
    """Return (accepted, reasons), checking the generated atoms and sealed family."""
    errors = []
    if not isinstance(obj, dict) or set(obj) not in (set(FIELDS), set(V2_FIELDS)):
        return False, ['DSL fields must match the closed schema']
    if set(obj) == set(V2_FIELDS) and (type(obj['version']) is not int or obj['version'] != 2
                                       or (obj['domain'], obj['sample_unit']) not in (('hkjc', 'race: meeting|race'), ('nba', 'leg'))):
        return False, ['invalid DSL version or sample unit']
    t = TEMPLATES.get(obj.get('template_id')) if isinstance(obj.get('template_id'), str) else None
    if t is not None and obj.get('domain') == 'nba' and obj.get('version') == 2:
        if obj.get('template_id') != 'hyp_gap': return False, ['invalid NBA template version']
        t = dict(t, ruler='paired_log_loss', min_quarter='2027Q1')
    if t is None:
        return False, ['unknown template']
    if t.get('template_status') == 'blocked_open_prefix':
        errors.append('blocked_open_prefix: tag labels and keys are open input strings')
    for k in ('domain', 'direction', 'ruler', 'N', 'min_days'):
        if obj[k] != t[k] or type(obj[k]) is not type(t[k]):
            errors.append('invalid ' + k)
    args = (obj['family'], t['domain'], registered_on if type(registered_on) is date else None)
    family = read_family(*args, root=root) if root is not None else read_family(*args)
    if t.get('min_quarter') and (not isinstance(obj['family'], str) or not FAMILY_PATTERN.fullmatch(obj['family']) or obj['family'][-6:] < t['min_quarter']):
        errors.append('template unavailable before next quarter')
    if family is None:
        errors.append('unknown family')
    elif json.loads(json.dumps(mechanism_key(t['domain'], [t['atom']], t['direction']))) not in family['members']:
        errors.append('mechanism not in family')
    if obj['cohort'] != [t['atom']] or t['atom'] not in _enabled_atoms(t['domain']):
        errors.append('unknown or unsupported cohort combination')
    if not isinstance(obj['params'], dict) or obj['params'] != t['params'] or any(type(x) is not int for x in obj['params'].values()):
        errors.append('invalid params')
    try:
        if not isinstance(obj['end_date'], str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', obj['end_date']):
            raise ValueError
        end = date.fromisoformat(obj['end_date'])
        if type(registered_on) is not date or end <= registered_on:
            raise ValueError
    except (TypeError, ValueError):
        errors.append('invalid end_date or registration date')
    return not errors, errors


def _utc(value):
    if not isinstance(value, str):
        raise ValueError('invalid timestamp')
    d = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if d.tzinfo is None or d.utcoffset() is None:
        raise ValueError('timezone required')
    return d.astimezone(timezone.utc)


def validate_time_evidence(domain, atom, expected_key, versions, trusted_hashes):
    """Validate caller-provided versions; hashes must come from a trusted seal.

    versions contain raw bytes plus source metadata. The caller must bind that
    metadata to authenticated source records; a self-asserted PIT flag or hash
    is not an independent seal. Returns (accepted, reasons, latest UTC time).
    """
    errors = []
    key_fields = {'au': ('meeting', 'race', 'horse_no'), 'hkjc': ('meeting', 'race', 'horse_no'),
                  'nba': ('date', 'game', 'player', 'market', 'line', 'side'), 'tennis': ('match_id', 'prop_id')}
    prefix = atom.split(':', 1)[0] if isinstance(atom, str) else ''
    known = _enabled_atoms(domain)
    if atom not in known or domain not in key_fields:
        return False, ['unknown atom or domain'], None
    required_key = key_fields[domain]
    if not isinstance(expected_key, dict) or set(expected_key) != set(required_key) or any(type(expected_key[k]) not in (str, int, float) or expected_key[k] == '' or (type(expected_key[k]) is float and not math.isfinite(expected_key[k])) for k in required_key):
        return False, ['incomplete entity key'], None
    if not isinstance(versions, list) or not versions:
        return False, ['missing versions'], None
    seen = set()
    valid = []
    for v in versions:
        try:
            if not isinstance(v, dict) or not _same_typed(v['entity_key'], expected_key):
                raise ValueError('entity key mismatch')
            if v['source_field'] != prefix:
                raise ValueError('source field mismatch')
            version = v['version']
            if not isinstance(version, str) or not version or version in seen:
                raise ValueError('missing or duplicate version')
            seen.add(version)
            raw = v['source_bytes']
            digest = hashlib.sha256(raw).hexdigest()
            if digest != v['source_sha256'] or trusted_hashes.get(version) != digest:
                raise ValueError('source hash mismatch or unsealed version')
            # Bind every asserted timestamp and join key to the sealed bytes.
            if not _same_typed(_strict_json(raw), {k: val for k, val in v.items() if k not in ('source_bytes', 'source_sha256')}):
                raise ValueError('metadata differs from sealed source')
            available, decision, start = (_utc(v[k]) for k in ('available_at', 'decision_at', 'event_start'))
            if not available <= decision < start:
                raise ValueError('not available before decision and start')
            if v.get('status') != 'prerace' or v.get('backfilled') is not False or any(flag in v and v[flag] is not False for flag in ('late_write', 'post_tip', 'tip_unknown')):
                raise ValueError('unsafe status or backfill')
            source_times = [available]
            if domain == 'tennis' and v.get('is_point_in_time') is not True:
                raise ValueError('missing point-in-time evidence')
            if domain in ('au', 'hkjc'):
                if v.get('snapshot_selected') is not True or _utc(v['manifest_created_at']) != available or available >= _utc(v['first_race_cutoff']):
                    raise ValueError('invalid racing snapshot')
            elif domain == 'nba':
                source_times.append(_utc(v['snapshot_created_at']))
                if not isinstance(v.get('snapshot_id'), str) or not v['snapshot_id'] or not _same_typed(v['snapshot_id'], v.get('model_obs_snapshot_id')) or _utc(v['snapshot_created_at']) > decision:
                    raise ValueError('invalid model snapshot')
                if prefix == 'gap':
                    price = v.get('price_at_model')
                    captured = _utc(v['odds_captured_at'])
                    if type(price) not in (int, float) or not math.isfinite(price) or price <= 1 or captured > _utc(v['snapshot_created_at']):
                        raise ValueError('invalid price evidence')
                    source_times.append(captured)
            elif domain == 'tennis':
                priced = _utc(v['priced_at'])
                if priced > decision:
                    raise ValueError('price captured after decision')
                source_times.append(priced)
            deps = v.get('dependencies')
            if not isinstance(deps, list) or not deps:
                raise ValueError('missing dependencies')
            latest = max(source_times + [_utc(x) for x in deps])
            if latest > decision:
                raise ValueError('dependency unavailable at decision')
            valid.append((available, latest, decision, start))
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            errors.append(str(exc) or 'invalid evidence')
    if errors:
        return False, errors, None
    if len({(x[2], x[3]) for x in valid}) != 1 or len({x[0] for x in valid}) != len(valid):
        return False, ['inconsistent decision/start or colliding versions'], None
    return True, [], max(valid, key=lambda x: x[0])[1].isoformat()


def validate_sealed_extract(domain, atom, entity_key, *, manifest_bytes, sources, extractor_id):
    """Validate a snapshot through the registered, byte-bound extractors."""
    from learning_sealed_extract import validate_sealed_extract as validate
    return validate(domain, atom, entity_key, manifest_bytes=manifest_bytes,
                    sources=sources, extractor_id=extractor_id)
