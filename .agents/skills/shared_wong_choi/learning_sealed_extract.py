"""Extract learning evidence from snapshot bytes, without claiming clock authenticity.

The manifest is an integrity anchor only. Independent observed_at is deferred to PR2b.
"""
from __future__ import annotations

import hashlib
import math
import re
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path

from learning_arm_dsl import _strict_json, _utc, atoms

_RACING = Path(__file__).resolve().parents[1] / 'shared_racing' / 'scripts'
if str(_RACING) not in sys.path:
    sys.path.insert(0, str(_RACING))
from cohort_defs import days_bin


def _json(raw):
    return _strict_json(raw.decode('utf-8'))


def _one(items, reason):
    if len(items) != 1:
        raise ValueError(reason)
    return items[0]


def _racing(manifest, sources, key, atom):
    if set(key) != {'meeting', 'race', 'horse_no'} or type(key['race']) is not int or type(key['horse_no']) is not int:
        raise ValueError('incomplete_entity_key')
    if key['meeting'] != manifest.get('event_id') or key['race'] < 1 or key['horse_no'] < 1:
        raise ValueError('entity_key_mismatch')
    name = f"Race_{key['race']}_Logic.json"
    if name not in sources:
        raise ValueError('missing_sealed_dependency:logic')
    logic = _json(sources[name])
    horses = logic['horses']
    candidates = [h for k, h in horses.items() if isinstance(h, dict) and str(h.get('horse_number') or k) == str(key['horse_no'])]
    horse = _one(candidates, 'entity_key_mismatch')
    prep = (horse.get('python_auto') or {}).get('preparation_cycle') or {}
    days = prep.get('days_since_last_run') if prep else horse.get('days_since_last')
    if type(days) not in (int, float) or not math.isfinite(days):
        raise ValueError('missing_atom_value')
    label = days_bin(days)
    if label is None or 'days:' + label != atom:
        raise ValueError('atom_mismatch')
    if manifest['domain'] == 'au':
        # Forward-only sidecar: all races, so the earliest post is known.
        if 'Race_Start_Times.json' not in sources:
            raise ValueError('no_event_start')
        starts = _json(sources['Race_Start_Times.json'])
        if starts.get('meeting') != key['meeting'] or not isinstance(starts.get('races'), dict) or '1' not in starts['races'] or str(key['race']) not in starts['races']:
            raise ValueError('no_event_start')
        event = _utc(starts['races'][str(key['race'])])
        first = min(_utc(v) for v in starts['races'].values())
    else:
        cards = [(n, b) for n, b in sources.items() if re.search(r'Race\s*1\b.*排位表\.md$', n, re.I)]
        _, raw = _one(cards, 'missing_sealed_dependency:racecard')
        match = re.search(r'^(?:開跑)?時間[:：]\s*(\d{1,2}):(\d{2})', raw.decode('utf-8'), re.M)
        if not match:
            raise ValueError('no_event_start')
        day = key['meeting'][:10]
        first = datetime.fromisoformat(f'{day}T{int(match[1]):02d}:{match[2]}:00').replace(tzinfo=timezone(timedelta(hours=8)))
        event_cards = [(n, b) for n, b in sources.items() if re.search(rf'Race\s*{key["race"]}\b.*排位表\.md$', n, re.I)]
        _, event_raw = _one(event_cards, 'missing_sealed_dependency:racecard')
        event_match = re.search(r'^(?:開跑)?時間[:：]\s*(\d{1,2}):(\d{2})', event_raw.decode('utf-8'), re.M)
        if not event_match:
            raise ValueError('no_event_start')
        event = datetime.fromisoformat(f'{day}T{int(event_match[1]):02d}:{event_match[2]}:00').replace(tzinfo=timezone(timedelta(hours=8)))
    reconstructed = {'meeting': manifest['event_id'], 'race': int(name.split('_')[1]),
                     'horse_no': int(horse.get('horse_number') or next(k for k, h in horses.items() if h is horse))}
    return {'entity_key': reconstructed, 'atom': 'days:' + label, 'decision_at': manifest['created_at'],
            'event_start': event.isoformat(), 'cutoff': first.isoformat()}


def _nba(manifest, sources, key, atom):
    fields = {'date', 'game', 'player', 'market', 'line', 'side'}
    if set(key) != fields or any(not isinstance(key[k], str) or not key[k] for k in fields - {'line'}) or type(key['line']) not in (int, float) or not math.isfinite(key['line']):
        raise ValueError('incomplete_entity_key')
    if key['date'] != manifest.get('target_date') or key['date'] != manifest.get('event_id'):
        raise ValueError('entity_key_mismatch')
    name = f"Game_{key['game']}_Full_Analysis.md.market_legs.json"
    if name not in sources:
        raise ValueError('missing_sealed_dependency:model_legs')
    if 'NBA_Tip_Offs.json' not in sources:
        raise ValueError('missing_sealed_dependency:tip_off')
    tips = _json(sources['NBA_Tip_Offs.json'])
    if tips.get('date') != key['date'] or key['game'] not in tips.get('games', {}):
        raise ValueError('no_event_start')
    start = _utc(tips['games'][key['game']])
    payload = _json(sources[name])
    if manifest.get('snapshot_role') != 'production':
        raise ValueError('invalid_snapshot_role')
    if any(payload.get(flag) is not False for flag in ('backfilled', 'late_write', 'post_tip', 'tip_unknown') if flag in payload):
        raise ValueError('unsafe_status')
    matches = [leg for leg in payload['legs'] if all(leg.get(k, 'over' if k == 'side' else None) == key[k] for k in ('player', 'market', 'line', 'side'))]
    leg = _one(matches, 'entity_key_mismatch')
    if any(leg.get(flag) is not False for flag in ('backfilled', 'late_write', 'post_tip', 'tip_unknown') if flag in leg):
        raise ValueError('unsafe_status')
    p, price = leg.get('p_final'), leg.get('price')
    if type(p) not in (int, float) or not math.isfinite(p) or not 0 <= p <= 1:
        raise ValueError('missing_atom_value')
    if _utc(payload['odds_extraction_time']) > _utc(manifest['created_at']):
        raise ValueError('odds_after_decision')
    if key['side'] not in ('over', 'under'):
        raise ValueError('entity_key_mismatch')
    from post_review_sports import _band, _gap_band_open
    labels = {'band:模型 ' + _band(p), 'side:' + ('大' if key['side'] == 'over' else '細')}
    if type(price) in (int, float) and math.isfinite(price) and price > 1:
        labels.add('gap:' + _gap_band_open(p - 1 / price))
    if atom not in labels:
        raise ValueError('atom_mismatch')
    reconstructed = {'date': manifest['target_date'], 'game': name[len('Game_'):-len('_Full_Analysis.md.market_legs.json')],
                     'player': leg['player'], 'market': leg['market'], 'line': leg['line'], 'side': leg.get('side') or 'over'}
    return {'entity_key': reconstructed, 'atom': atom, 'decision_at': manifest['created_at'], 'event_start': start.isoformat(), 'cutoff': start.isoformat()}


EXTRACTORS = {
    'au': (_racing, ('logic', 'race_start_times')),
    'hkjc': (_racing, ('logic', 'racecard')),
    'nba': (_nba, ('model_legs', 'tip_off')),
}


def validate_sealed_extract(domain, atom, entity_key, *, manifest_bytes, sources, extractor_id):
    """Return acceptance, reasons and evidence; never treat a digest as authentication."""
    if domain == 'tennis':
        return False, ['no_independent_seal'], None
    if domain == 'nba' and isinstance(atom, str) and atom.split(':', 1)[0] == 'picked':
        return False, ['atom_unsupported_no_seal'], None
    if domain not in EXTRACTORS or atom not in atoms().get(domain, []):
        return False, ['unknown_atom_or_domain'], None
    if extractor_id != domain + '-v1':
        return False, ['unknown_extractor'], None
    try:
        if not isinstance(manifest_bytes, bytes) or not isinstance(sources, dict) or not isinstance(entity_key, dict):
            raise ValueError('invalid_input')
        manifest = _json(manifest_bytes)
        if not isinstance(manifest, dict) or manifest.get('domain') != domain or manifest.get('append_only') is not True:
            raise ValueError('invalid_manifest')
        if any(manifest.get(flag) is not False for flag in ('backfilled', 'late_write', 'post_tip', 'tip_unknown') if flag in manifest):
            raise ValueError('unsafe_status')
        files = manifest['files']
        if not isinstance(files, list):
            raise ValueError('invalid_manifest_files')
        recorded = {}
        for entry in files:
            name, sha = entry['name'], entry['sha256']
            if not isinstance(name, str) or not name or Path(name).name != name or name == 'manifest.json' or name in recorded or not isinstance(sha, str) or not re.fullmatch(r'[0-9a-f]{64}', sha):
                raise ValueError('invalid_manifest_files')
            recorded[name] = sha
        digests = {}
        for name, raw in sources.items():
            if not isinstance(name, str) or name not in recorded:
                raise ValueError('source_not_in_manifest')
            if not isinstance(raw, bytes):
                raise ValueError('invalid_source_bytes')
            digests[name] = hashlib.sha256(raw).hexdigest()
            if digests[name] != recorded[name]:
                raise ValueError('source_hash_mismatch')
        available = _utc(manifest['created_at'])
        extracted = EXTRACTORS[domain][0](manifest, sources, entity_key, atom)
        decision, start, cutoff = (_utc(extracted[k]) for k in ('decision_at', 'event_start', 'cutoff'))
        if not available <= decision < start or not decision < cutoff:
            raise ValueError('invalid_time_order')
        evidence = {**extracted, 'anchor': 'manifest', 'anchor_strength': 'file_consistency_only',
                    'manifest_sha256': hashlib.sha256(manifest_bytes).hexdigest(), 'source_sha256': digests,
                    'extractor_id': extractor_id, 'extractor_code_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                    'available_at': available.isoformat(), 'observed_at': None}
        return True, [], evidence
    except (KeyError, TypeError, ValueError, UnicodeError, OverflowError, AttributeError, IndexError) as exc:
        reason = str(exc) if isinstance(exc, ValueError) and re.fullmatch(r'[a-z_]+(?::[a-z_]+)?', str(exc)) else 'invalid_sealed_evidence'
        return False, [reason], None
