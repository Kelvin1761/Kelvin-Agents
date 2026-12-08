"""PR2a: closed, non-executing arm descriptions and conservative PIT checks.

This module does not register arms. Family catalogues are read from the
control root; trusted evidence source hashes remain the caller’s responsibility.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
import hashlib
import json
import re

from pathlib import Path

from hypothesis_judge import control_root

ATOMS_PATH = Path(__file__).resolve().parent / 'resources' / 'learning_cohort_atoms.json'
FAMILY_PATTERN = re.compile(r'^(au|hkjc|nba|tennis)-L4-([0-9]{4}Q[1-4])$')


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


def read_family(family_id, domain):
    """Read a sealed family, never trusting an ID supplied in the DSL alone."""
    match = FAMILY_PATTERN.fullmatch(family_id) if isinstance(family_id, str) else None
    if not match or match.group(1) != domain:
        return None
    try:
        path = control_root() / 'learning' / 'families' / (family_id + '.json')
        payload = json.loads(path.read_text(encoding='utf-8'))
        if (not isinstance(payload, dict) or set(payload) != {'family_id', 'domain', 'quarter', 'alpha', 'correction', 'members', 'sealed_at', 'sha256'}
                or payload['family_id'] != family_id or payload['domain'] != domain or payload['quarter'] != match.group(2)
                or type(payload['alpha']) not in (int, float) or payload['alpha'] != 0.05
                or payload['correction'] != 'holm' or not isinstance(payload['members'], list)
                or not isinstance(payload['sealed_at'], str) or not payload['sealed_at']
                or not isinstance(payload['sha256'], str) or payload['sha256'] != family_digest(payload)):
            return None
        return payload
    except (OSError, ValueError, TypeError, KeyError):
        return None

# Each branch accepts precisely one atom; no second term is silently discarded.
TEMPLATES = {
    'days_ind': dict(domain='au', atom='days:隔 36–89 日', direction='model_over', params={}, ruler='rank_v2_gap', N=2000, min_days=60,
                     mapping='.agents/skills/au_racing/au_wong_choi_auto/scripts/au_hypothesis_forward.py:171; .agents/skills/au_racing/au_daily_auto/au_forward_tracker.py:124'),
    'home_revert': dict(domain='hkjc', atom='tag:大幅增程但返首本', direction='model_over', params={}, ruler='harness_ab', N=400, min_days=30,
                        template_status='blocked_open_prefix',
                        mapping='.agents/skills/hkjc_racing/hkjc_daily_auto/hkjc_forward_tracker.py:124'),
    'hyp_gap': dict(domain='nba', atom='gap:模型低過模型時隱含 ≥5pp', direction='model_under', params={'gap_pp': 5}, ruler='residual_ci', N=3205, min_days=30,
                    mapping='.agents/skills/nba/nba_daily_auto/nba_forward_tracker.py:37'),
    'exclude_game_hcp': dict(domain='tennis', atom='family:局數讓分', direction='model_over', params={}, ruler='roi_ci', N=600, min_days=30,
                             mapping='tennis-wong-choi/src/tennis_wc/select/featured_shadow.py:68; excluded_families=player_game_handicap'),
}
FIELDS = ('domain', 'template_id', 'direction', 'ruler', 'family', 'cohort', 'params', 'N', 'min_days', 'end_date')


def schema(families=None):
    """Produce a structural schema; validation also checks the sealed catalogue."""
    branches = []
    for name, t in TEMPLATES.items():
        if t.get('template_status') or t['atom'] not in atoms().get(t['domain'], []):
            continue
        props = {k: {'const': t[k]} for k in ('domain', 'direction', 'ruler', 'N', 'min_days')}
        props.update(template_id={'const': name}, family={'type': 'string', 'pattern': '^' + t['domain'] + r'-L4-[0-9]{4}Q[1-4]$'},
                     cohort={'type': 'array', 'minItems': 1, 'maxItems': 1, 'uniqueItems': True, 'items': {'enum': [t['atom']]} },
                     params={'type': 'object', 'properties': {k: {'const': v, 'type': 'integer'} for k, v in t['params'].items()},
                             'required': list(t['params']), 'additionalProperties': False},
                     end_date={'type': 'string', 'format': 'date', 'pattern': r'^\d{4}-\d{2}-\d{2}$'})
        branches.append({'type': 'object', 'properties': props, 'required': list(FIELDS), 'additionalProperties': False})
    return {'$schema': 'https://json-schema.org/draft/2020-12/schema', 'oneOf': branches}


def validate_dsl(obj, registered_on, families=None):
    """Return (accepted, reasons), checking the generated atoms and sealed family."""
    errors = []
    if not isinstance(obj, dict) or set(obj) != set(FIELDS):
        return False, ['DSL fields must match the closed schema']
    t = TEMPLATES.get(obj.get('template_id')) if isinstance(obj.get('template_id'), str) else None
    if t is None:
        return False, ['unknown template']
    if t.get('template_status') == 'blocked_open_prefix':
        errors.append('blocked_open_prefix: tag labels and keys are open input strings')
    for k in ('domain', 'direction', 'ruler', 'N', 'min_days'):
        if obj[k] != t[k] or type(obj[k]) is not type(t[k]):
            errors.append('invalid ' + k)
    if read_family(obj['family'], t['domain']) is None:
        errors.append('unknown family')
    if obj['cohort'] != [t['atom']] or t['atom'] not in atoms().get(t['domain'], []):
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
    known = {t['atom'] for t in TEMPLATES.values() if t['domain'] == domain}
    if atom not in known or domain not in key_fields:
        return False, ['unknown atom or domain'], None
    required_key = key_fields[domain]
    if not isinstance(expected_key, dict) or set(expected_key) != set(required_key) or any(expected_key[k] in ('', None) for k in required_key):
        return False, ['incomplete entity key'], None
    if not isinstance(versions, list) or not versions:
        return False, ['missing versions'], None
    seen = set()
    valid = []
    for v in versions:
        try:
            if not isinstance(v, dict) or v['entity_key'] != expected_key:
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
            if json.loads(raw) != {k: val for k, val in v.items() if k not in ('source_bytes', 'source_sha256')}:
                raise ValueError('metadata differs from sealed source')
            available, decision, start = (_utc(v[k]) for k in ('available_at', 'decision_at', 'event_start'))
            if not available <= decision < start:
                raise ValueError('not available before decision and start')
            if v.get('status') != 'prerace' or v.get('backfilled') is not False:
                raise ValueError('unsafe status or backfill')
            if domain == 'tennis' and v.get('is_point_in_time') is not True:
                raise ValueError('missing point-in-time evidence')
            if domain in ('au', 'hkjc'):
                if v.get('snapshot_selected') is not True or _utc(v['manifest_created_at']) != available or available >= _utc(v['first_race_cutoff']):
                    raise ValueError('invalid racing snapshot')
            elif domain == 'nba':
                if not v.get('snapshot_id') or v.get('snapshot_id') != v.get('model_obs_snapshot_id') or _utc(v['snapshot_created_at']) > decision:
                    raise ValueError('invalid model snapshot')
                if prefix == 'gap' and (not v.get('price_at_model') or _utc(v['odds_captured_at']) > decision):
                    raise ValueError('invalid price evidence')
            elif domain == 'tennis' and _utc(v['priced_at']) > decision:
                raise ValueError('price captured after decision')
            deps = v.get('dependencies')
            if not isinstance(deps, list) or not deps:
                raise ValueError('missing dependencies')
            latest = max([available] + [_utc(x) for x in deps])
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
