"""Extract learning evidence from snapshot bytes, without claiming clock authenticity.

Manifest hashes establish file consistency; a verified observation may add a time anchor.
decision_at is created_at: the published decision is this sealed snapshot.
AU and NBA writers do not yet seal the required time files.
"""
from __future__ import annotations

import hashlib
import math
import re
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from learning_arm_dsl import _strict_json, _utc, atoms

_RACING = Path(__file__).resolve().parents[1] / 'shared_racing' / 'scripts'
if str(_RACING) not in sys.path:
    sys.path.insert(0, str(_RACING))
from cohort_defs import days_bin

_AU_SCRIPTS = Path(__file__).resolve().parents[1] / 'au_racing' / 'au_wong_choi_auto' / 'scripts'
if str(_AU_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_AU_SCRIPTS))
from au_venue_state import venue_state_exact as venue_state

_AU_TIMEZONES = {'NSW': 'Australia/Sydney', 'ACT': 'Australia/Sydney',
                 'VIC': 'Australia/Melbourne', 'TAS': 'Australia/Hobart',
                 'QLD': 'Australia/Brisbane', 'SA': 'Australia/Adelaide',
                 'NT': 'Australia/Darwin', 'WA': 'Australia/Perth'}


def _json(raw):
    return _strict_json(raw.decode('utf-8'))


def _one(items, reason):
    if len(items) != 1:
        raise ValueError(reason)
    return items[0]


def _racing(manifest, sources, key, atom):
    if set(key) != {'meeting', 'race', 'horse_no'} or type(key['meeting']) is not str or type(key['race']) is not int or type(key['horse_no']) is not int:
        raise ValueError('incomplete_entity_key')
    if key['meeting'] != manifest.get('event_id') or key['race'] < 1 or key['horse_no'] < 1:
        raise ValueError('entity_key_mismatch')
    name = f"Race_{key['race']}_Logic.json"
    if name not in sources:
        raise ValueError('missing_sealed_dependency:logic')
    logic = _json(sources[name])
    info = logic['race_analysis']
    if type(info.get('race_number')) is not int or info['race_number'] != key['race']:
        raise ValueError('entity_key_mismatch')
    if info.get('race_date') is not None and info['race_date'] != key['meeting'][:10]:
        raise ValueError('entity_key_mismatch')
    day, venue = key['meeting'][:10], key['meeting'][11:]
    if manifest['domain'] == 'au':
        # AU meeting folders are named "<date> <venue> Race 1-<count>".
        folder = re.fullmatch(r'(.+?) Race 1-([1-9][0-9]*)', venue)
        if not folder:
            raise ValueError('entity_key_mismatch')
        venue = folder.group(1)
        meeting_info = info.get('meeting_intelligence') or {}
        if meeting_info.get('date') != day or meeting_info.get('venue') != venue:
            raise ValueError('entity_key_mismatch')
    else:
        # Folder names use English course names; Logic and racecards use Chinese.
        venues = {'ShaTin': '沙田', '沙田': '沙田', 'HappyValley': '跑馬地', '跑馬地': '跑馬地'}
        if info.get('race_date') != day or venues.get(venue) is None or venues.get(info.get('venue')) != venues[venue]:
            raise ValueError('entity_key_mismatch')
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
        # The sealed schedule enumerates all races, including cancellations.
        if 'Race_Start_Times.json' not in sources or 'Race_Schedule.json' not in sources:
            raise ValueError('no_event_start')
        starts = _json(sources['Race_Start_Times.json'])
        schedule = _json(sources['Race_Schedule.json'])
        races = schedule.get('races')
        if (starts.get('meeting') != key['meeting'] or schedule.get('meeting') != key['meeting']
                or type(races) is not dict or not races or type(starts.get('races')) is not dict):
            raise ValueError('no_event_start')
        if any(not re.fullmatch(r'[1-9][0-9]*', n) or status not in ('scheduled', 'cancelled')
               for n, status in races.items()):
            raise ValueError('no_event_start')
        count = schedule.get('race_count')
        if (type(count) is not int or not 1 <= count <= 100 or count != int(folder.group(2))
                or set(races) != {str(n) for n in range(1, count + 1)}):
            raise ValueError('no_event_start')
        active = {n for n, status in races.items() if status == 'scheduled'}
        logic_races = {m.group(1) for n in manifest['files']
                       if (m := re.fullmatch(r'Race_([1-9][0-9]*)_Logic.json', n['name']))}
        if (not active or str(key['race']) not in active or set(starts['races']) != active
                or not logic_races <= set(races)):
            raise ValueError('no_event_start')
        times = {n: _utc(v) for n, v in starts['races'].items()}
        zone_name = _AU_TIMEZONES.get(venue_state(venue))
        if not zone_name or any(t.astimezone(ZoneInfo(zone_name)).date().isoformat() != day
                                for t in times.values()):
            raise ValueError('no_event_start')
        event = times[str(key['race'])]
        first = min(times.values())
    else:
        def card_time(race):
            cards = [(n, b) for n, b in sources.items() if re.search(rf'Race\s*{race}\b.*排位表\.md$', n, re.I)]
            _, raw = _one(cards, 'missing_sealed_dependency:racecard')
            card = raw.decode('utf-8')
            def field(pattern):
                return _one(re.findall(pattern, card, re.M), 'entity_key_mismatch')
            number = field(r'^場次[:：]\s*第\s*(\d+)\s*場\s*$')
            day = field(r'^日期[:：]\s*(\d{4}-\d{2}-\d{2})\s*$')
            venue = field(r'^地點[:：]\s*([^\r\n]+?)\s*$')
            if int(number) != race or day != key['meeting'][:10] or venues.get(venue) != venues[key['meeting'][11:]]:
                raise ValueError('entity_key_mismatch')
            value = _one(re.findall(r'^(?:開跑)?時間[:：][^\S\r\n]*([^\r\n]*)$', card, re.M), 'no_event_start')
            time_match = re.fullmatch(r'\s*(\d{1,2}):(\d{2})\s*', value)
            if not time_match:
                raise ValueError('no_event_start')
            hour, minute = time_match.groups()
            return datetime.fromisoformat(f'{day}T{int(hour):02d}:{minute}:00').replace(tzinfo=timezone(timedelta(hours=8)))
        first = card_time(1)
        event = first if key['race'] == 1 else card_time(key['race'])
    reconstructed = {'meeting': manifest['event_id'], 'race': int(name.split('_')[1]),
                     'horse_no': int(horse.get('horse_number') or next(k for k, h in horses.items() if h is horse))}
    return {'entity_key': reconstructed, 'atom': 'days:' + label, 'decision_at': manifest['created_at'],
            'event_start': event.isoformat(), 'cutoff': first.isoformat()}


def _nba(manifest, sources, key, atom):
    fields = {'date', 'game', 'player', 'market', 'line', 'side'}
    if set(key) != fields or any(type(key[k]) is not str or not key[k] for k in fields - {'line'}) or type(key['line']) not in (int, float) or not math.isfinite(key['line']):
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
    game = tips['games'][key['game']]
    payload = _json(sources[name])
    try:
        sidecar_start = _utc(payload.get('game_date'))
        game_day = sidecar_start.astimezone(ZoneInfo('Australia/Sydney')).date().isoformat()
    except (TypeError, ValueError, OverflowError):
        raise ValueError('entity_key_mismatch') from None
    tags, blocked = manifest.get('game_tags'), manifest.get('blocked_game_tags')
    if (type(tags) is not list or type(blocked) is not list
            or any(type(t) is not str or not t for t in tags + blocked)
            or len(tags) != len(set(tags)) or len(blocked) != len(set(blocked))
            or set(tags) & set(blocked) or key['game'] not in tags):
        raise ValueError('entity_key_mismatch')
    if (type(game) is not dict or game.get('date') != key['date']
            or game_day != key['date']
            or not all(type(game.get(f)) is str and game[f] for f in ('away', 'home', 'away_abbr', 'home_abbr', 'event_id'))
            or key['game'] != game['away_abbr'] + '_' + game['home_abbr']
            or payload.get('away') != game['away'] or payload.get('home') != game['home']
            or str(payload.get('sportsbet_event_id') or '') != game['event_id']):
        raise ValueError('entity_key_mismatch')
    start = _utc(game['start'])
    if start.astimezone(ZoneInfo('Australia/Sydney')).date().isoformat() != key['date'] or start != sidecar_start:
        raise ValueError('entity_key_mismatch')
    if manifest.get('snapshot_role') != 'production':
        raise ValueError('invalid_snapshot_role')
    if any(payload.get(flag) is not False for flag in ('backfilled', 'late_write', 'post_tip', 'tip_unknown') if flag in payload):
        raise ValueError('unsafe_status')
    matches = [leg for leg in payload['legs'] if all(leg.get(k, 'over' if k == 'side' else None) == key[k] for k in ('player', 'market', 'line', 'side'))]
    leg = _one(matches, 'entity_key_mismatch')
    if type(leg.get('line')) not in (int, float) or not math.isfinite(leg['line']):
        raise ValueError('entity_key_mismatch')
    if any(leg.get(flag) is not False for flag in ('backfilled', 'late_write', 'post_tip', 'tip_unknown') if flag in leg):
        raise ValueError('unsafe_status')
    p, price = leg.get('p_final'), leg.get('price')
    if type(p) not in (int, float) or not math.isfinite(p) or not 0 <= p <= 1:
        raise ValueError('missing_atom_value')
    if _utc(payload['captured_at_utc']) > _utc(manifest['created_at']):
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


def _fingerprint(domain):
    root = Path(__file__).resolve().parents[3]
    base = '.agents/skills/'
    paths = [base + 'shared_wong_choi/learning_sealed_extract.py',
             base + 'shared_wong_choi/learning_arm_dsl.py',
             base + 'shared_wong_choi/resources/learning_cohort_atoms.json']
    paths += ([base + 'shared_racing/scripts/cohort_defs.py'] if domain in ('au', 'hkjc') else
              [base + 'shared_wong_choi/post_review_sports.py', base + 'shared_wong_choi/probability_gap.py'])
    if domain == 'au':
        paths.append(base + 'au_racing/au_wong_choi_auto/scripts/au_venue_state.py')
    material = ''.join(f'{p} {hashlib.sha256((root / p).read_bytes()).hexdigest()}\n' for p in sorted(paths))
    return hashlib.sha256(material.encode('utf-8')).hexdigest()


def validate_sealed_extract(domain, atom, entity_key, *, manifest_bytes, sources, extractor_id, observation_root=None):
    """Validate snapshot bytes; decision_at is created_at, not a later selection.

    AU/NBA writers do not yet seal the required time files. Digests are not authentication.
    """
    if type(domain) is not str or type(atom) is not str or type(extractor_id) is not str:
        return False, ['invalid_input'], None
    if domain == 'tennis':
        return False, ['no_independent_seal'], None
    if domain == 'nba' and isinstance(atom, str) and atom.split(':', 1)[0] == 'picked':
        return False, ['atom_unsupported_no_seal'], None
    if domain not in EXTRACTORS or atom not in atoms().get(domain, []):
        return False, ['unknown_atom_or_domain'], None
    if extractor_id != domain + '-v1':
        return False, ['unknown_extractor'], None
    try:
        if type(manifest_bytes) is not bytes or type(sources) is not dict or type(entity_key) is not dict:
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
            if type(name) is not str or not name or name in ('.', '..') or any(c in name for c in '/\\<>:"|?*') or any(ord(c) < 32 or ord(c) == 127 for c in name) or name.endswith((' ', '.')) or re.fullmatch(r'(?i:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\..*)?', name) or name == 'manifest.json' or name in recorded or not isinstance(sha, str) or not re.fullmatch(r'[0-9a-f]{64}', sha):
                raise ValueError('invalid_manifest_files')
            recorded[name] = sha
        digests = {}
        verified_sources = {}
        for name, raw in sources.items():
            if type(name) is not str or name not in recorded:
                raise ValueError('source_not_in_manifest')
            if type(raw) is not bytes:
                raise ValueError('invalid_source_bytes')
            digests[name] = hashlib.sha256(raw).hexdigest()
            if digests[name] != recorded[name]:
                raise ValueError('source_hash_mismatch')
            verified_sources[name] = raw
        available = _utc(manifest['created_at'])
        extracted = EXTRACTORS[domain][0](manifest, verified_sources, entity_key, atom)
        decision, start, cutoff = (_utc(extracted[k]) for k in ('decision_at', 'event_start', 'cutoff'))
        if not available <= decision < start or not decision < cutoff:
            raise ValueError('invalid_time_order')
        evidence = {**extracted, 'anchor': 'manifest', 'anchor_strength': 'file_consistency_only',
                    'manifest_sha256': hashlib.sha256(manifest_bytes).hexdigest(), 'source_sha256': digests,
                    'extractor_id': extractor_id, 'extractor_code_sha256': _fingerprint(domain),
                    'available_at': available.isoformat(), 'observed_at': None}
        try:
            from learning_snapshot_observer import first_observation
            observed = first_observation(domain, evidence['manifest_sha256'], min(start, cutoff),
                                         decision_at=decision, root=observation_root)
            if observed is not None:
                evidence['anchor_strength'] = 'observed_before_start'
                evidence['observed_at'] = observed.isoformat()
        except Exception:
            pass
        return True, [], evidence
    except (KeyError, TypeError, ValueError, UnicodeError, OverflowError, AttributeError, IndexError) as exc:
        reason = str(exc) if isinstance(exc, ValueError) and re.fullmatch(r'[a-z_]+(?::[a-z_]+)?', str(exc)) else 'invalid_sealed_evidence'
        return False, [reason], None
