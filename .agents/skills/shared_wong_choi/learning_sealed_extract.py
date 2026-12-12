"""Extract learning evidence from snapshot bytes, without claiming clock authenticity.

Manifest hashes establish file consistency; a verified observation may add a time anchor.
decision_at is created_at: the published decision is this sealed snapshot.
Manifest consistency alone does not establish an independent observation.
"""
from __future__ import annotations

import hashlib
import math
import re
import sqlite3
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

from learning_arm_dsl import _strict_json, _utc, atoms
from tennis_learning_receipt import validate_receipt
from learning_racing_time import sealed_race_times, valid_witness, parse_hkjc_card

_RACING = Path(__file__).resolve().parents[1] / 'shared_racing' / 'scripts'
if str(_RACING) not in sys.path:
    sys.path.insert(0, str(_RACING))
from cohort_defs import days_bin, hkjc_days_from_logic
from au_learning_atoms import ATOMS as AU_NEW_ATOMS, atom_value as au_new_atom_value



def _json(raw):
    return _strict_json(raw.decode('utf-8'))


def _one(items, reason):
    if len(items) != 1:
        raise ValueError(reason)
    return items[0]


def _tennis_before_decision(value, decision):
    if not value:
        return False
    observed, decided = _utc(value), _utc(decision)
    return observed < decided and observed.replace(microsecond=0) != decided.replace(microsecond=0)


def verified_au_atoms(snapshot, key, candidates):
    """Return only memberships proven by the sealed Logic and race-time witness."""
    from learning_snapshot_observer import WitnessOffline, observation_batch
    try:
        if snapshot is None:
            return set()
        snapshot = Path(snapshot)
        manifest = (snapshot / 'manifest.json').read_bytes()
        names = (f"Race_{key['race']}_Logic.json", 'Race_Start_Times.json',
                 'Race_Start_Times.sealed.json')
        sources = {name: (snapshot / name).read_bytes() for name in names}
        with observation_batch():
            return {atom for atom in candidates if validate_sealed_extract(
                'au', atom, key, manifest_bytes=manifest, sources=sources,
                extractor_id='au-v1')[0]}
    except WitnessOffline:
        raise
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return set()


def au_atom_value(horse, race, meeting, atom, *, witnessed=False):
    """Derive closed AU atoms from sealed Logic; reject unsafe dependencies."""
    from datetime import date
    scripts = Path(__file__).resolve().parents[1] / 'au_racing/au_wong_choi_auto/scripts'
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    from au_racing_engine import tags, stability
    from au_racing_engine.preparation_cycle import preparation_cycle
    match = re.fullmatch(r'(\d{4}-\d{2}-\d{2}) (.+) Race 1-([1-9]\d*)', meeting)
    if not match:
        raise ValueError('entity_key_mismatch')
    day, venue = match[1], match[2]
    date.fromisoformat(day)
    mi = race.get('meeting_intelligence') or {}
    profile = race.get('track_profile') or {}
    if mi.get('date') != day or mi.get('venue') != venue or (profile.get('venue') and profile['venue'] != venue):
        raise ValueError('entity_key_mismatch')
    data = horse.get('_data') or {}
    if atom in AU_NEW_ATOMS:
        if not witnessed:
            return None
        return au_new_atom_value(horse, race, atom)
    if atom == 'venue:同場未上過名':
        if not witnessed:
            return None
        prep = (horse.get('python_auto') or {}).get('preparation_cycle') or {}
        if prep.get('as_of') != day or not isinstance(prep.get('evidence_dates'), list):
            raise ValueError('missing_atom_value')
        if any(type(d) is not str or date.fromisoformat(d) >= date.fromisoformat(day) for d in prep['evidence_dates']):
            raise ValueError('missing_atom_value')
        runs = data.get('form_quality_runs')
        if isinstance(runs, list):
            for run in runs:
                if isinstance(run, dict) and run.get('date') and date.fromisoformat(run['date']) >= date.fromisoformat(day):
                    raise ValueError('missing_atom_value')
        value = tags.venue_poor_from_raw(data.get('track_stats_line'), venue)
    elif atom == 'prep:休後第三仗':
        prep = (horse.get('python_auto') or {}).get('preparation_cycle') or {}
        dates = prep.get('evidence_dates')
        if prep.get('as_of') != day or not isinstance(dates, list) or not dates or any(type(d) is not str or date.fromisoformat(d) >= date.fromisoformat(day) for d in dates):
            raise ValueError('missing_atom_value')
        rebuilt = preparation_cycle([{'date': d} for d in dates], day)
        count = prep.get('completed_prep_runs')
        if type(count) is not int or rebuilt['completed_prep_runs'] != count:
            raise ValueError('missing_atom_value')
        value = count == 2
    elif atom == 'trip:大幅縮程':
        runs = data.get('form_quality_runs')
        if not isinstance(runs, list) or not runs or not isinstance(runs[0], dict):
            raise ValueError('missing_atom_value')
        last_date = runs[0].get('date')
        if type(last_date) is not str or date.fromisoformat(last_date) >= date.fromisoformat(day):
            raise ValueError('missing_atom_value')
        today = stability.distance_m(race.get('distance'))
        if not today:
            raise ValueError('missing_atom_value')
        _, change, last = stability.trip_change_from_runs(runs, today)
        if not last or last <= 0:
            raise ValueError('missing_atom_value')
        value = change == '縮程'
    else:
        raise ValueError('unknown_atom_or_domain')
    if value is None:
        raise ValueError('missing_atom_value')
    return bool(value)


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
    if manifest['domain'] == 'au' and atom in (*AU_NEW_ATOMS, 'venue:同場未上過名', 'prep:休後第三仗', 'trip:大幅縮程'):
        value = au_atom_value(horse, info, key['meeting'], atom, witnessed=True)
        if value is None:
            raise ValueError('missing_atom_value')
        if not value:
            raise ValueError('atom_mismatch')
        label_atom = atom
    elif manifest['domain'] == 'hkjc' and atom == 'draw:1檔':
        # Exact barrier, not a second definition of a good/inside draw.
        barrier = horse.get('barrier') or horse.get('draw')
        if type(barrier) not in (str, int) or not re.fullmatch(r'[1-9][0-9]*', str(barrier)):
            raise ValueError('missing_atom_value')
        if int(barrier) != 1:
            raise ValueError('atom_mismatch')
        label_atom = atom
    else:
        prep = (horse.get('python_auto') or {}).get('preparation_cycle') or {}
        days = hkjc_days_from_logic(horse, info) if manifest['domain'] == 'hkjc' else (prep.get('days_since_last_run') if prep else horse.get('days_since_last'))
        if type(days) not in (int, float) or not math.isfinite(days):
            raise ValueError('missing_atom_value')
        label = days_bin(days)
        if label is None or 'days:' + label != atom:
            raise ValueError('atom_mismatch')
        label_atom = 'days:' + label
    raw = sources.get('Race_Start_Times.sealed.json')
    if raw is None:
        raise ValueError('no_seal')
    times = sealed_race_times(raw, manifest['created_at'], key['race'])
    if times is None:
        raise ValueError('unavailable')
    event, first = times
    reconstructed = {'meeting': manifest['event_id'], 'race': int(name.split('_')[1]),
                     'horse_no': int(horse.get('horse_number') or next(k for k, h in horses.items() if h is horse))}
    return {'entity_key': reconstructed, 'atom': label_atom, 'decision_at': manifest['created_at'],
            'event_start': event.isoformat(), 'cutoff': first.isoformat()}


def _nba(manifest, sources, key, atom, *, time_only=False, include_unmatched=False):
    fields = {'date', 'game', 'player', 'market', 'line', 'side'}
    if set(key) != fields or any(type(key[k]) is not str or not key[k] for k in fields - {'line'}) or type(key['line']) not in (int, float) or not math.isfinite(key['line']):
        raise ValueError('incomplete_entity_key')
    if key['date'] != manifest.get('target_date') or key['date'] != manifest.get('event_id'):
        raise ValueError('entity_key_mismatch')
    name = f"Game_{key['game']}_Full_Analysis.md.market_legs.json"
    if not time_only and name not in sources:
        raise ValueError('missing_sealed_dependency:model_legs')
    if 'Tip_Off_Times.sealed.json' not in sources:
        raise ValueError('no_seal')
    seal = _json(sources['Tip_Off_Times.sealed.json'])
    if seal.get('status') not in (('ok', 'unavailable') if time_only else ('ok',)):
        raise ValueError('unavailable')
    if (_utc(seal['decision_at']) != _utc(manifest['created_at'])
            or _utc(seal['captured_at_utc']) < _utc(manifest['created_at'])):
        raise ValueError('unavailable')
    entry = seal.get('games', {}).get(key['game'])
    if not isinstance(entry, dict) or entry.get('event_id') != key['game']:
        candidate = seal.get('candidates', {}).get(key['game'])
        if time_only and key['game'] in seal.get('no_trusted_start', []) and isinstance(candidate, dict):
            times = candidate.get('times', {})
            if not isinstance(times, dict) or not times or set(times) - {'espn', 'sportsbet', 'schedule'}:
                raise ValueError('unavailable')
            for source, filename in (('espn', f"nba_game_data_{key['game']}.json"),
                                     ('sportsbet', f"Sportsbet_Odds_{key['game']}.json")):
                if source in times or candidate.get(source + '_event_id'):
                    if hashlib.sha256(sources[filename]).hexdigest() != candidate.get(source + '_sha256'):
                        raise ValueError('source_hash_mismatch')
                    data = _json(sources[filename])
                    data = data['meta'] if source == 'espn' else data
                    field, ident = ('date', 'game_id') if source == 'espn' else ('event_start_time', 'sportsbet_event_id')
                    if str(data.get(ident) or '') != candidate.get(source + '_event_id', ''):
                        raise ValueError('entity_key_mismatch')
                    if source in times and _utc(data[field]) != _utc(times[source]):
                        raise ValueError('entity_key_mismatch')
            earliest = min(_utc(t) for t in times.values()).isoformat()
            return {'entity_key': key, 'atom': None, 'decision_at': manifest['created_at'],
                    'event_start': earliest, 'cutoff': earliest, 'candidate_only': True,
                    'sportsbet_event_id': candidate.get('sportsbet_event_id', ''),
                    'espn_event_id': candidate.get('espn_event_id', '')}
        raise ValueError('no_trusted_start')
    if 'sources' in seal:
        from nba_start_time import trusted_game
        names = (f"nba_game_data_{key['game']}.json", f"Sportsbet_Odds_{key['game']}.json")
        expected = {n: hashlib.sha256(sources[n]).hexdigest() for n in names}
        if seal['sources'].get(key['game']) != expected:
            raise ValueError('source_hash_mismatch')
        game = trusted_game(sources[names[0]], sources[names[1]], key['game'], key['date'])
    else:
        if 'NBA_Tip_Offs.json' not in sources:
            raise ValueError('missing_sealed_dependency:tip_off')
        if seal.get('source') != {'name': 'NBA_Tip_Offs.json', 'sha256': hashlib.sha256(sources['NBA_Tip_Offs.json']).hexdigest()}:
            raise ValueError('unavailable')
        tips = _json(sources['NBA_Tip_Offs.json'])
        if tips.get('date') != key['date'] or key['game'] not in tips.get('games', {}):
            raise ValueError('no_event_start')
        game = tips['games'][key['game']]
    source_start = _utc(game['start'])
    start = source_start
    if 'sources' in seal and 'espn_event_id' in entry:
        if entry['espn_event_id'] != game['espn_event_id']:
            raise ValueError('entity_key_mismatch')
        starts = [source_start, _utc(game['book_start'])]
        if 'schedule_start_utc' in entry:
            live = _utc(entry['schedule_start_utc'])
            if any(abs((live - t).total_seconds()) > 900 for t in starts):
                raise ValueError('no_trusted_start')
            starts.append(live)
        start = min(starts)
    if (start != _utc(entry['start_utc']) or game.get('date') != key['date']
            or key['game'] != game['away_abbr'] + '_' + game['home_abbr']
            or start.astimezone(ZoneInfo('Australia/Sydney')).date().isoformat() != key['date']):
        raise ValueError('entity_key_mismatch')
    if time_only:
        return {'entity_key': key, 'atom': None, 'decision_at': manifest['created_at'],
                'event_start': start.isoformat(), 'cutoff': start.isoformat(),
                'sportsbet_event_id': game['event_id'], 'espn_event_id': entry.get('espn_event_id') or game.get('espn_event_id') or ''}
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
    if start.astimezone(ZoneInfo('Australia/Sydney')).date().isoformat() != key['date'] or source_start != sidecar_start:
        raise ValueError('entity_key_mismatch')
    if manifest.get('snapshot_role') != 'production':
        raise ValueError('invalid_snapshot_role')
    if any(payload.get(flag) is not False for flag in ('backfilled', 'late_write', 'post_tip', 'tip_unknown') if flag in payload):
        raise ValueError('unsafe_status')
    matches = [leg for leg in payload['legs'] if all(leg.get(k, 'over' if k == 'side' else None) == key[k] for k in ('player', 'market', 'line', 'side'))]
    if matches and all(item == matches[0] for item in matches):
        matches = matches[:1]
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
    if atom not in labels and not include_unmatched:
        raise ValueError('atom_mismatch')
    reconstructed = {'date': manifest['target_date'], 'game': name[len('Game_'):-len('_Full_Analysis.md.market_legs.json')],
                     'player': leg['player'], 'market': leg['market'], 'line': leg['line'], 'side': leg.get('side') or 'over'}
    result = {'entity_key': reconstructed, 'atom': atom, 'decision_at': manifest['created_at'], 'event_start': start.isoformat(), 'cutoff': start.isoformat(), 'sportsbet_event_id': game['event_id'], 'espn_event_id': entry.get('espn_event_id') or game.get('espn_event_id') or ''}
    if include_unmatched:
        result.update(group=atom in labels, p_final=p, price=price,
                      probability_model_id=leg.get('probability_model_id'))
    return result


def _tennis_number(text):
    """The single numeric line written in a selection such as 'Over 21.5'."""
    parts = [w for w in str(text or '').replace('(', ' ').replace(')', ' ').split()
             if w.lstrip('+-').replace('.', '', 1).isdigit()]
    return float(parts[0]) if len(parts) == 1 else None


def _tennis_subject(p):
    """(subject name, other name) for a player-scoped prop, from frozen positions only."""
    a = str(p.get('player_a_name') or '').strip().lower()
    b = str(p.get('player_b_name') or '').strip().lower()
    subject = p.get('subject_player_id')
    if not a or not b or a == b or a in b or b in a or subject is None:
        return None
    if subject == p.get('player_a_id'):
        return a, b
    if subject == p.get('player_b_id'):
        return b, a
    return None


_TENNIS_MARGIN_SCOPES = ('player_game_margin', 'player_first_set_game_margin', 'player_set_margin')


def _tennis_quote_direction(p, q):
    """Accept only a receipt proven to be the frozen market, player, line and direction."""
    side = p.get('direction')
    selection = str(p.get('selection') or '').strip().lower()
    receipt = str(q.get('selection_name') or '').strip().lower()
    market = str(q.get('market_name') or '').strip().lower()
    if side not in ('over', 'under') or not receipt:
        return False
    scoped = p.get('subject_player_id') is not None or str(p.get('prop_scope') or '').startswith('player_')
    margin = p.get('prop_scope') in _TENNIS_MARGIN_SCOPES
    if margin:
        # Spread rows all carry subject A; the bet is on A for 'over', on B for 'under'.
        a = str(p.get('player_a_name') or '').strip().lower()
        b = str(p.get('player_b_name') or '').strip().lower()
        who = None if not a or not b or a == b or a in b or b in a else ((a, b) if side == 'over' else (b, a))
    else:
        who = _tennis_subject(p) if scoped else None
    if scoped and who is None:
        return False  # cannot prove which player the receipt belongs to
    if who is not None:
        text = market + ' ' + receipt
        if who[0] not in text or who[1] in text.replace(who[0], ''):
            return False
    if selection.startswith(('over ', 'under ')):
        line = p.get('line')
        return (selection.split()[0] == side and receipt.split()[0] == side
                and type(line) in (int, float) and line == p.get('feed_line') == q.get('line')
                and _tennis_number(selection) == float(line) and _tennis_number(receipt) == float(line))
    if selection == 'yes':
        return side == 'over' and who is not None and receipt.split()[-1] == 'yes'
    a = str(p.get('player_a_name') or '').strip().lower()
    b = str(p.get('player_b_name') or '').strip().lower()
    if not a or not b or a == b:
        return False
    if margin:
        name = a if side == 'over' else b
        def spread_value(text):
            text = text.replace('−', '-').replace('＋', '+')
            match = re.fullmatch(re.escape(name) + r'\s+\(?\s*([+-]?\s*\d+(?:\.\d+)?)\s*\)?', text)
            return float(match.group(1).replace(' ', '')) if match else None
        expected = -p['line'] if side == 'over' else p['line']
        return (spread_value(selection) == expected and spread_value(receipt) == expected
                and p.get('feed_line') == expected)
    if selection != receipt:
        return False
    return side == 'over' and receipt in (a, b)


def _tennis_ordered(selected, q):
    """Inputs -> pricing -> decision: every input the price used predates the pricing clock."""
    priced = _utc(selected.get('prediction_at'))
    if priced is None:
        return False
    times = [q.get('fetched_at'), q.get('created_at'), selected.get('match_prediction_at'),
             *selected.get('dependency_times', [])]
    try:
        return all(t is not None and _utc(t) is not None and _utc(t) <= priced for t in times)
    except (TypeError, ValueError):
        return False


def _tennis(manifest, sources, key, atom, *, time_only=False):
    if set(key) != {'match_id', 'prop_id'} or any(type(key[k]) not in (int, str) or not str(key[k]) for k in key):
        raise ValueError('incomplete_entity_key')
    if 'learning_seal.json' not in sources:
        raise ValueError('no_seal')
    seal = _json(sources['learning_seal.json'])
    version = seal.get('schema_version', 1)
    if type(version) is not int or version not in (1, 2, 3):
        raise ValueError('unavailable')
    if seal.get('match_date') != manifest.get('event_id') or _utc(seal['decided_at']) != _utc(manifest['created_at']):
        raise ValueError('entity_key_mismatch')
    event = _one([e for e in seal['events'] if type(e.get('event_id')) is type(key['match_id']) and e['event_id'] == key['match_id']], 'entity_key_mismatch')
    picks = [p for p in seal['picks'] if type(p.get('event_id')) is type(key['match_id']) and p['event_id'] == key['match_id'] and type(p.get('prop_id')) is type(key['prop_id']) and p['prop_id'] == key['prop_id']]
    if not time_only and not picks:
        raise ValueError('entity_key_mismatch')
    status = event.get('status')
    if status not in ('ok', 'conflict', 'missing'):
        raise ValueError('unavailable')
    candidates = [v for v in [event.get('start_utc'), *event.get('candidate_starts', [])] if v is not None]
    if not candidates:
        raise ValueError('unavailable')
    start = min(_utc(v) for v in candidates).isoformat()
    selected = None
    if not time_only:
        if status != 'ok':
            raise ValueError('unavailable')
        observed = event.get('observed_at')
        if not _tennis_before_decision(observed, seal['decided_at']):
            raise ValueError('unavailable')
        if atom != 'featured:精選':
            raise ValueError('atom_unsupported_no_seal')
        live = [p for p in picks if p.get('arm') == 'live']
        if not live:
            raise ValueError('atom_mismatch')
        if not any(_tennis_before_decision(p.get('priced_at'), seal['decided_at'])
                   and _tennis_before_decision(p.get('quote_at'), seal['decided_at']) for p in live):
            raise ValueError('unavailable')
        if version in (2, 3):
            selected = _one(live, 'unavailable')
            q = selected.get('quote') or {}
            players = (selected.get('player_a_id'), selected.get('player_b_id'))
            if (None in players or players[0] == players[1]
                    or players != (selected.get('fixture_player_a_id'), selected.get('fixture_player_b_id'))
                    or not selected.get('sportsbet_event_id')
                    or str(q.get('event_id')) != str(selected['sportsbet_event_id'])
                    or q.get('match_id') != key['match_id']
                    or q.get('source_provider') not in ('sportsbet', 'sportsbet_scrape')
                    or not selected.get('feed_market_key') or not selected.get('feed_market_name')
                    or not selected.get('feed_selection_name')
                    or not selected.get('market_key') or selected.get('line') is None
                    or not _tennis_quote_direction(selected, q)
                    or not _tennis_before_decision(selected.get('prediction_at'), seal['decided_at'])
                    or selected.get('match_prediction_id') is None
                    or not _tennis_ordered(selected, q)
                    or q.get('market_key') != selected.get('feed_market_key')
                    or q.get('market_name') != selected.get('feed_market_name')
                    or q.get('selection_name') != selected.get('feed_selection_name')
                    or q.get('line') != selected.get('feed_line')
                    or q.get('odds') != selected.get('price')
                    or selected.get('selection') != selected.get('side')
                    or selected.get('is_point_in_time') != 1
                    or not _tennis_before_decision(q.get('fetched_at'), seal['decided_at'])
                    or not selected.get('dependency_times')
                    or not all(_tennis_before_decision(t, seal['decided_at']) for t in selected['dependency_times'])):
                raise ValueError('unavailable')
    result = {'entity_key': key, 'atom': atom, 'decision_at': manifest['created_at'],
              'event_start': start, 'cutoff': start, 'event_id': key['match_id'], 'status': status,
              'seal_version': version, 'model_prob_raw': None}
    if selected is not None:
        probability = selected.get('model_prob_raw')
        if type(probability) in (int, float) and math.isfinite(probability) and 0 < probability < 1:
            result['model_prob_raw'] = probability
        result['model_version'] = selected.get('model_version') or selected.get('match_feature_set_version')
        result['player_ids'] = [selected['player_a_id'], selected['player_b_id']]
        result['sportsbet_event_id'] = selected['sportsbet_event_id']
    return result


EXTRACTORS = {
    'au': (_racing, ('logic', 'race_start_times')),
    'hkjc': (_racing, ('logic', 'racecard')),
    'nba': (_nba, ('model_legs', 'tip_off')),
    'tennis': (_tennis, ('learning_seal',)),
}


def _fingerprint(domain):
    root = Path(__file__).resolve().parents[3]
    base = '.agents/skills/'
    paths = [base + 'shared_wong_choi/learning_sealed_extract.py',
             base + 'shared_wong_choi/learning_arm_dsl.py',
             base + 'shared_wong_choi/resources/learning_cohort_atoms.json']
    paths += ([base + 'shared_racing/scripts/cohort_defs.py', base + 'shared_wong_choi/learning_racing_time.py'] if domain in ('au', 'hkjc') else
              [base + 'shared_wong_choi/post_review_sports.py', base + 'shared_wong_choi/probability_gap.py', base + 'shared_wong_choi/nba_start_time.py'])
    if domain == 'au':
        paths.extend(base + 'au_racing/au_wong_choi_auto/scripts/' + p for p in ('au_venue_state.py', 'au_racing_engine/tags.py', 'au_racing_engine/stability.py', 'au_racing_engine/preparation_cycle.py'))
    material = ''.join(f'{p} {hashlib.sha256((root / p).read_bytes()).hexdigest()}\n' for p in sorted(paths))
    return hashlib.sha256(material.encode('utf-8')).hexdigest()


def _verify_racing_timetable(domain, manifest, sources, recorded, *, allow_partial=False):
    raw = sources.get('Race_Start_Times.sealed.json')
    if raw is None:
        return
    seal = _json(raw)
    if seal.get('status') == 'unavailable':
        return
    races = seal['races']
    if not isinstance(races, dict) or not races:
        raise ValueError('unavailable')
    if domain == 'hkjc':
        readiness = _json(sources['Extraction_Readiness.json'])
        official = [str(row['race']) for row in readiness['races']]
        expected = readiness['expected_races']
        if (type(expected) is not int or expected < 1 or len(official) != expected
                or set(official) != {str(i) for i in range(1, expected + 1)}
                or readiness['meeting_date'].replace('/', '-') != manifest['event_id'][:10]
                or set(races) != set(official)):
            raise ValueError('unavailable')
        source = seal['source']
        if not isinstance(source, dict) or set(source) != set(official):
            raise ValueError('unavailable')
        for race, entry in source.items():
            if (not isinstance(entry, dict) or recorded.get(entry.get('name')) != entry.get('sha256')
                    or entry.get('name') not in sources):
                raise ValueError('source_hash_mismatch')
            if parse_hkjc_card(sources[entry['name']], manifest['event_id'], int(race)) != _utc(races[race]):
                raise ValueError('racecard_time_mismatch')
    else:
        from datetime import datetime, date, timezone
        import importlib.util
        source = seal['source']
        name = 'Race_Start_Times.json'
        if source != {'name': name, 'sha256': recorded.get(name)} or name not in sources:
            raise ValueError('source_hash_mismatch')
        table = _json(sources[name])
        match = re.fullmatch(r'(\d{4}-\d{2}-\d{2}) (.+) Race 1-([1-9]\d*)', manifest['event_id'])
        if not match:
            raise ValueError('unavailable')
        path = Path(__file__).resolve().parents[1] / 'au_racing/au_wong_choi_auto/scripts/au_venue_state.py'
        spec = importlib.util.spec_from_file_location('_learning_au_venue_state', path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        state = module.venue_state_exact(match[2])
        zones = {'NSW':'Australia/Sydney', 'VIC':'Australia/Melbourne', 'QLD':'Australia/Brisbane', 'SA':'Australia/Adelaide', 'WA':'Australia/Perth', 'TAS':'Australia/Hobart', 'NT':'Australia/Darwin'}
        zone = zones.get(state)
        if not zone or seal.get('tz_basis') != {'timezone': zone, 'state': state, 'source': 'venue_state_exact'}:
            raise ValueError('unavailable')
        if module.venue_state_exact(table.get('venue', '')) != state or module._norm_venue(table.get('venue', '')) != module._norm_venue(match[2]):
            raise ValueError('unavailable')
        original = table['races']
        abandoned = {str(n) for n in table.get('abandoned', [])}
        expected = {str(i) for i in range(1, int(match[3]) + 1)}
        if not isinstance(original, dict) or not abandoned <= expected or set(original) - expected or not set(races) <= (set(original) - abandoned) or not set(races) <= (expected - abandoned):
            raise ValueError('unavailable')
        complete = set(races) == expected - abandoned and (set(original) - abandoned) == set(races)
        if not complete and not allow_partial:
            raise ValueError('unavailable')
        tz = ZoneInfo(zone)
        for race in races:
            value = original[race]
            if isinstance(value, bool):
                raise ValueError('unavailable')
            if isinstance(value, (int, float)):
                start = datetime.fromtimestamp(value, timezone.utc)
            elif isinstance(value, str):
                start = datetime.fromisoformat(value.replace('Z', '+00:00'))
                if start.tzinfo is None or start.utcoffset() is None:
                    start = start.replace(tzinfo=tz)
            else:
                raise ValueError('unavailable')
            if start.astimezone(tz).date() != date.fromisoformat(match[1]) or start.astimezone(timezone.utc) != _utc(races[race]):
                raise ValueError('racecard_time_mismatch')
        return complete


def validate_sealed_extract(domain, atom, entity_key, *, manifest_bytes, sources, extractor_id, observation_root=None, comparison_only=False, _partial_comparison=False, _nba_include_unmatched=False, receipt_bytes=None, receipt_manifest_bytes=None, seal_dir=None):
    """Validate snapshot bytes; decision_at is created_at, not a later selection.

    Digests are not authentication.
    """
    if type(domain) is not str or (atom is not None and type(atom) is not str) or type(extractor_id) is not str:
        return False, ['invalid_input'], None
    if domain == 'nba' and isinstance(atom, str) and atom.split(':', 1)[0] == 'picked':
        return False, ['atom_unsupported_no_seal'], None
    if domain not in EXTRACTORS or (atom is None and domain not in ('au', 'hkjc', 'nba', 'tennis')) or (atom is not None and atom not in atoms().get(domain, [])):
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
        if domain in ('au', 'hkjc'):
            complete = _verify_racing_timetable(domain, manifest, verified_sources, recorded, allow_partial=domain == 'au' and _partial_comparison)
            if domain == 'au' and complete is False:
                seal = _json(verified_sources['Race_Start_Times.sealed.json'])
                if (entity_key.get('meeting') != manifest.get('event_id') or type(entity_key.get('race')) is not int
                        or entity_key['race'] < 1 or _utc(seal['decision_at']) != _utc(manifest['created_at'])):
                    raise ValueError('unavailable')
                earliest = min(_utc(value) for value in seal['races'].values())
                partial = {'partial_earliest': earliest.isoformat()}
                if str(entity_key['race']) in seal['races']:
                    partial['event_start'] = _utc(seal['races'][str(entity_key['race'])]).isoformat()
                return False, ['unavailable'], partial
        available = _utc(manifest['created_at'])
        if atom is None and domain == 'tennis':
            extracted = _tennis(manifest, verified_sources, entity_key, atom, time_only=True)
        elif atom is None and domain == 'nba':
            extracted = _nba(manifest, verified_sources, entity_key, atom, time_only=True)
        elif atom is None:
            if (set(entity_key) != {'meeting', 'race'} or entity_key['meeting'] != manifest.get('event_id')
                    or type(entity_key['race']) is not int or entity_key['race'] < 1):
                raise ValueError('entity_key_mismatch')
            raw = verified_sources.get('Race_Start_Times.sealed.json')
            if raw is None:
                raise ValueError('no_seal')
            times = sealed_race_times(raw, manifest['created_at'], entity_key['race'])
            if times is None:
                raise ValueError('unavailable')
            extracted = {'entity_key': entity_key, 'atom': None, 'decision_at': manifest['created_at'],
                         'event_start': times[0].isoformat(), 'cutoff': times[1].isoformat()}
        elif domain == 'nba' and _nba_include_unmatched:
            extracted = _nba(manifest, verified_sources, entity_key, atom, include_unmatched=True)
        else:
            extracted = EXTRACTORS[domain][0](manifest, verified_sources, entity_key, atom)
        if domain == 'tennis' and atom is not None:
            seal = _json(verified_sources['learning_seal.json'])
            completed = validate_receipt(seal, manifest_bytes, entity_key['match_id'], receipt_bytes, receipt_manifest_bytes, seal_dir)
            if completed is not None:
                if completed >= _utc(extracted['event_start']):
                    raise ValueError('late_receipt')
                extracted['completed_at'] = completed.isoformat()
        decision, start, cutoff = (_utc(extracted[k]) for k in ('decision_at', 'event_start', 'cutoff'))
        if not comparison_only and (not available <= decision < start or not decision < cutoff):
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
        except Exception as exc:
            from learning_snapshot_observer import WitnessOffline
            raise WitnessOffline('witness lookup unavailable') from exc
        if domain == 'au' and (atom == 'venue:同場未上過名' or atom in AU_NEW_ATOMS) and evidence['observed_at'] is None:
            return False, ['no_witness'], None
        return True, [], evidence
    except (KeyError, TypeError, ValueError, UnicodeError, OverflowError, AttributeError, IndexError, RecursionError) as exc:
        reason = str(exc) if isinstance(exc, ValueError) and re.fullmatch(r'[a-z_]+(?::[a-z_]+)?', str(exc)) else 'invalid_sealed_evidence'
        return False, [reason], None


def extract_racing_samples(domain, atom, snapshots, *, registered_at, observation_root=None):
    """Validate a batch and exclude every snapshot of a conflicting race.

    Each snapshot contains entity_key, manifest_bytes and sources. Counts in
    excluded refer to input snapshots, including each snapshot in a conflict.
    """
    if domain not in ('au', 'hkjc'):
        raise ValueError('racing domain required')
    excluded = {'no_seal': 0, 'unavailable': 0, 'conflict': 0, 'no_witness': 0, 'order': 0}
    groups = {}
    for snapshot in snapshots:
        key = snapshot['entity_key']
        race = (key['meeting'], key['race'])
        ok, reasons, evidence = validate_sealed_extract(
            domain, atom, key, manifest_bytes=snapshot['manifest_bytes'],
            sources=snapshot['sources'], extractor_id=domain + '-v1',
            observation_root=observation_root, comparison_only=snapshot.get('comparison_only') is True,
            _partial_comparison=True)
        reason = None if ok else reasons[0]
        if reason not in (None, 'no_seal', 'unavailable', 'no_witness'):
            reason = 'order' if reason == 'invalid_time_order' else 'unavailable'
        groups.setdefault(race, []).append((reason, evidence, snapshot.get('comparison_only') is True))
    meeting_cutoffs = {}
    for (meeting, _), entries in groups.items():
        for _, ev, _ in entries:
            if ev is not None:
                value = ev.get('partial_earliest', ev.get('cutoff'))
                if value is not None:
                    cutoff = _utc(value)
                    meeting_cutoffs[meeting] = min(meeting_cutoffs.get(meeting, cutoff), cutoff)
    samples = []
    for (meeting, _), entries in groups.items():
        starts = {_utc(ev['event_start']) for _, ev, _ in entries if ev is not None and 'event_start' in ev}
        cutoffs = {_utc(ev['cutoff']) for reason, ev, _ in entries if reason is None}
        partial_earliest = [_utc(ev['partial_earliest']) for _, ev, _ in entries if ev is not None and 'partial_earliest' in ev]
        reasons = {reason for reason, _, _ in entries if reason}
        input_count = len(entries)
        entries = [(reason, ev) for reason, ev, comparison in entries if not comparison]
        reasons = {reason for reason, _ in entries if reason}
        if (len(starts) > 1 or len(cutoffs) > 1
                or any(t < cutoff for t in partial_earliest for cutoff in cutoffs)
                or any(reason is None and _utc(ev['decision_at']) >= meeting_cutoffs[meeting] for reason, ev in entries)):
            reason = 'conflict'
        elif 'no_seal' in reasons:
            reason = 'no_seal'
        elif 'unavailable' in reasons:
            reason = 'unavailable'
        elif 'no_witness' in reasons:
            reason = 'no_witness'
        elif any(ev is not None and ev['observed_at'] is None for _, ev in entries):
            reason = 'no_witness'
        elif 'order' in reasons or any(
                registered_at is None or not valid_witness(
                    ev['decision_at'], ev['observed_at'], ev['event_start'],
                    registered_at=registered_at, cutoff=meeting_cutoffs[meeting])
                for _, ev in entries):
            reason = 'order'
        else:
            samples.extend(ev for _, ev in entries)
            continue
        excluded[reason] += input_count if reason == 'conflict' else len(entries)
    return {'samples': samples, 'excluded': excluded}


def extract_nba_samples(atom, snapshots, *, registered_at, observation_root=None):
    """Quarantine every version of a game if its sealed start changes."""
    excluded = {'no_seal': 0, 'unavailable': 0, 'conflict': 0, 'no_witness': 0, 'order': 0}
    groups = {}
    for snapshot in snapshots:
        key = snapshot['entity_key']
        comparison = snapshot.get('comparison_only') is True
        time_ok, _, time_ev = validate_sealed_extract(
            'nba', None, key, manifest_bytes=snapshot['manifest_bytes'], sources=snapshot['sources'],
            extractor_id='nba-v1', observation_root=observation_root, comparison_only=True)
        ok, reasons, ev = validate_sealed_extract(
            'nba', atom, key, manifest_bytes=snapshot['manifest_bytes'], sources=snapshot['sources'],
            extractor_id='nba-v1', observation_root=observation_root, comparison_only=True)
        game = (key['date'], key['game'])
        reason = None if ok else reasons[0]
        if ev is not None and ev.get('candidate_only'):
            reason = 'unavailable'
        if reason not in (None, 'no_seal'):
            reason = 'unavailable'
        if time_ok:
            groups.setdefault(game, []).append((None, time_ev, True))
        groups.setdefault(game, []).append((reason, ev, comparison))
    # Union both namespaces transitively, including versions with only one ID.
    versions = list(groups.values())
    parent = list(range(len(versions)))
    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    owners = {}
    for i, entries in enumerate(versions):
        for _, ev, _ in entries:
            if ev is None:
                continue
            for field in ('espn_event_id', 'sportsbet_event_id'):
                value = ev.get(field)
                if value:
                    identity = (field, value)
                    if identity in owners:
                        parent[find(i)] = find(owners[identity])
                    else:
                        owners[identity] = i
    merged = {}
    for i, entries in enumerate(versions):
        merged.setdefault(find(i), []).extend(entries)
    clusters = merged.values()
    samples = []
    for entries in clusters:
        starts = {_utc(ev['event_start']) for _, ev, _ in entries if ev is not None}
        active = [(reason, ev) for reason, ev, comparison in entries if not comparison]
        if len(starts) > 1:
            excluded['conflict'] += len(active)
        elif any(reason == 'no_seal' for reason, _ in active):
            excluded['no_seal'] += len(active)
        elif any(reason for reason, _ in active):
            excluded['unavailable'] += len(active)
        elif any(ev['observed_at'] is None for _, ev in active):
            excluded['no_witness'] += len(active)
        elif any(registered_at is None or not valid_witness(ev['decision_at'], ev['observed_at'], ev['event_start'], registered_at=registered_at) for _, ev in active):
            excluded['order'] += len(active)
        else:
            samples.extend(ev for _, ev in active)
    samples.sort(key=lambda ev: (_utc(ev['event_start']), ev['entity_key']['game'], ev['entity_key']['player'], ev['entity_key']['market'], ev['entity_key']['line'], ev['entity_key']['side']))
    return {'samples': samples, 'excluded': excluded}


def select_nba_production_versions(snapshots, *, registered_at, observation_root=None):
    """Select one witnessed production version per game before testing any leg.

    Each input has entity_key, manifest_bytes and sources, as in
    extract_nba_samples. Inputs with comparison_only participate in conflict
    detection but cannot be selected. Witness errors propagate to the caller.
    """
    groups = {}
    excluded = {'conflict': 0, 'no_seal': 0, 'unavailable': 0, 'no_witness': 0, 'order': 0}
    for snapshot in snapshots:
        key = snapshot['entity_key']
        ok, reasons, ev = validate_sealed_extract(
            'nba', None, key, manifest_bytes=snapshot['manifest_bytes'],
            sources=snapshot['sources'], extractor_id='nba-v1',
            observation_root=observation_root, comparison_only=True)
        groups.setdefault((key['date'], key['game']), []).append(
            (snapshot, ev if ok else None, None if ok else reasons[0]))

    # Different game labels can describe the same ESPN or bookmaker event.
    items = list(groups.values())
    parent = list(range(len(items)))
    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    owners = {}
    for i, entries in enumerate(items):
        for _, ev, _ in entries:
            if ev is None:
                continue
            for field in ('espn_event_id', 'sportsbet_event_id'):
                identity = (field, ev.get(field))
                if identity[1]:
                    if identity in owners:
                        parent[find(i)] = find(owners[identity])
                    else:
                        owners[identity] = i
    clusters = {}
    for i, entries in enumerate(items):
        clusters.setdefault(find(i), []).extend(entries)

    selected = []
    for entries in clusters.values():
        active = [(snap, ev, reason) for snap, ev, reason in entries
                  if not snap.get('comparison_only')]
        starts = {_utc(ev['event_start']) for _, ev, _ in entries if ev is not None}
        # A changed start can cross Sydney midnight, causing normal identity
        # validation to reject that version before it returns time evidence.
        # Unverified claims can only quarantine a game, never admit one.
        for snap, _, _ in entries:
            try:
                seal = _json(snap['sources']['Tip_Off_Times.sealed.json'])
                value = seal['games'][snap['entity_key']['game']]['start_utc']
                starts.add(_utc(value))
            except (KeyError, TypeError, ValueError, UnicodeError, AttributeError):
                pass
        inconsistent_candidates = False
        for snap, ev, _ in entries:
            if ev is None or not ev.get('candidate_only'):
                continue
            try:
                seal = _json(snap['sources']['Tip_Off_Times.sealed.json'])
                times = [_utc(v) for v in seal['candidates'][snap['entity_key']['game']]['times'].values()]
                inconsistent_candidates |= bool(times) and (max(times) - min(times)).total_seconds() > 900
            except (KeyError, TypeError, ValueError, UnicodeError, AttributeError):
                pass
        if len(starts) > 1 or inconsistent_candidates:
            excluded['conflict'] += len(active)
            continue
        eligible = []
        for snap, ev, reason in active:
            if reason:
                excluded['no_seal' if reason == 'no_seal' else 'unavailable'] += 1
            elif ev.get('candidate_only'):
                excluded['unavailable'] += 1
            elif ev.get('observed_at') is None:
                excluded['no_witness'] += 1
            elif registered_at is None or not valid_witness(
                    ev['decision_at'], ev['observed_at'], ev['event_start'], registered_at=registered_at):
                excluded['order'] += 1
            else:
                try:
                    manifest = _json(snap['manifest_bytes'])
                    if manifest.get('snapshot_role') != 'production':
                        raise ValueError('not production')
                except (ValueError, KeyError, TypeError):
                    excluded['unavailable'] += 1
                    continue
                eligible.append((snap, ev))
        if eligible:
            selected.append(min(eligible, key=lambda item: (
                _utc(item[1]['decision_at']), item[1]['manifest_sha256'])))
    return {'versions': selected, 'excluded': excluded}


def extract_nba_forward(atom, snapshots, *, registered_at, observation_root=None):
    """Extract legs only after the game version has been chosen, without outcomes."""
    selected = select_nba_production_versions(
        snapshots, registered_at=registered_at, observation_root=observation_root)
    rows, excluded = [], selected['excluded']
    for snapshot, timing in selected['versions']:
        game = snapshot['entity_key']
        name = f"Game_{game['game']}_Full_Analysis.md.market_legs.json"
        try:
            legs = _json(snapshot['sources'][name])['legs']
            if not isinstance(legs, list):
                raise ValueError('invalid legs')
        except (KeyError, TypeError, ValueError, UnicodeError):
            excluded['unavailable'] += 1
            continue
        seen_keys = set()
        for leg in legs:
            try:
                key = {'date': game['date'], 'game': game['game'], 'player': leg['player'],
                       'market': leg['market'], 'line': leg['line'], 'side': leg.get('side') or 'over'}
                leg_key = tuple(key.values())
                if leg_key in seen_keys:
                    continue
                seen_keys.add(leg_key)
                ok, _, ev = validate_sealed_extract(
                    'nba', atom, key, manifest_bytes=snapshot['manifest_bytes'],
                    sources=snapshot['sources'], extractor_id='nba-v1', observation_root=observation_root,
                    _nba_include_unmatched=True)
                if not ok:
                    raise ValueError('invalid leg')
                if ev['manifest_sha256'] != timing['manifest_sha256']:
                    raise ValueError('version mismatch')
                if not isinstance(ev.get('probability_model_id'), str) or not ev['probability_model_id'].strip():
                    raise ValueError('missing probability model')
                if not 0 < ev['p_final'] < 1:
                    raise ValueError('invalid probability')
                if atom.startswith('gap:') and (type(ev.get('price')) not in (int, float)
                        or not math.isfinite(ev['price']) or ev['price'] <= 1):
                    raise ValueError('missing price')
                rows.append({**ev['entity_key'], 'group': ev['group'], 'p_final': ev['p_final'],
                             'price': ev['price'], 'probability_model_id': ev['probability_model_id'],
                             'snapshot_sha256': ev['manifest_sha256']})
            except (KeyError, TypeError, ValueError, AttributeError):
                excluded['unavailable'] += 1
    return {'samples': rows, 'excluded': excluded}


def extract_tennis_samples(atom, snapshots, *, registered_at, observation_root=None, tennis_db=None):
    """Group all sealed versions by match ID and enforce the earliest known start."""
    excluded = {'no_seal': 0, 'unavailable': 0, 'conflict': 0, 'no_witness': 0, 'order': 0, 'unverifiable': 0, 'missing_receipt': 0, 'invalid_receipt': 0, 'late_receipt': 0}
    groups = {}
    sealed_starts = {}
    for snapshot in snapshots:
        key = snapshot['entity_key']
        args = dict(manifest_bytes=snapshot['manifest_bytes'], sources=snapshot['sources'],
                    extractor_id='tennis-v1', observation_root=observation_root, comparison_only=True,
                    receipt_bytes=snapshot.get('receipt_bytes'), receipt_manifest_bytes=snapshot.get('receipt_manifest_bytes'),
                    seal_dir=snapshot.get('seal_dir'))
        time_ok, _, time_ev = validate_sealed_extract('tennis', None, key, **args)
        ok, reasons, ev = validate_sealed_extract('tennis', atom, key, **args)
        group = groups.setdefault((type(key['match_id']).__name__, key['match_id']), [])
        if time_ok:
            seal = _json(snapshot['sources']['learning_seal.json'])
            event = next(e for e in seal['events'] if type(e.get('event_id')) is type(key['match_id']) and e['event_id'] == key['match_id'])
            values = [event.get('start_utc'), *event.get('candidate_starts', [])]
            sealed_starts.setdefault((type(key['match_id']).__name__, key['match_id']), set()).update(_utc(v) for v in values if v is not None)
        reason = None if ok else reasons[0]
        if ev is not None and ev['status'] != 'ok':
            reason = 'unavailable'
        group.append((reason, ev, time_ev if time_ok else None,
                      snapshot.get('comparison_only') is True))
    samples = []
    db = None
    try:
        if tennis_db is None:
            from learning_split import _tennis_db
            tennis_db = _tennis_db()
        db = sqlite3.connect(Path(tennis_db).resolve().as_uri() + '?mode=ro', uri=True)
        db.execute('SELECT match_id, fixture_json, observed_at, observation_kind FROM fixture_observations LIMIT 0')
    except (OSError, sqlite3.Error, ValueError):
        if db is not None:
            db.close()
        db = None
    for group_key, entries in groups.items():
        starts = [_utc(t['event_start']) for _, _, t, _ in entries if t is not None]
        cutoff = min(starts) if starts else None
        for reason, ev, _, comparison in entries:
            if comparison:
                continue
            if reason:
                excluded[reason if reason in ('no_seal', 'missing_receipt', 'invalid_receipt', 'late_receipt') else 'unavailable'] += 1
            elif ev['observed_at'] is None:
                excluded['no_witness'] += 1
            elif registered_at is None or cutoff is None or not valid_witness(
                    ev['decision_at'], ev['observed_at'], ev['event_start'],
                    registered_at=registered_at, cutoff=cutoff) or _utc(ev['decision_at']) >= cutoff:
                excluded['order'] += 1
            else:
                check = 'checked'
                missed = False
                if db is None:
                    check = 'db_unavailable'
                else:
                    try:
                        rows = db.execute('SELECT fixture_json, observed_at, observation_kind FROM fixture_observations WHERE match_id=?', (group_key[1],)).fetchall()
                        if not rows:
                            raise ValueError('missing fixture history')
                        decided = _utc(ev['decision_at'])
                        for raw, observed, kind in rows:
                            observed_at = _utc(observed)
                            fixture = _json(raw.encode('utf-8'))
                            if (observed_at > decided and
                                    (kind == 'NOT_LISTED' or
                                     (kind == 'REFRESH' and fixture.get('fixture_status') == 'NOT_LISTED'))):
                                # A normal Sportsbet delisting seen AFTER the seal must not change
                                # whether an already-sealed sample qualifies (post-decision leakage).
                                continue
                            if kind not in ('CREATED', 'REFRESH'):
                                missed = True
                            if fixture.get('fixture_status', 'ACTIVE') != 'ACTIVE':
                                missed = True
                            if ev.get('seal_version') in (2, 3):
                                ids = [fixture.get('player_a_id'), fixture.get('player_b_id')]
                                if all(v is not None for v in ids) and ids != ev['player_ids']:
                                    missed = True
                                event_id = fixture.get('market_event_id')
                                if event_id and str(event_id) != str(ev['sportsbet_event_id']):
                                    missed = True
                            value = fixture.get('start_time_utc')
                            if value is None:
                                continue
                            start = _utc(value)
                            cutoff = min(cutoff, start)
                            if start <= _utc(ev['observed_at']) and start not in sealed_starts.get(group_key, set()):
                                missed = True
                    except (sqlite3.Error, ValueError, TypeError, AttributeError, KeyError):
                        check = 'db_unavailable'
                if missed or check != 'checked':
                    excluded['unverifiable'] += 1
                elif ev.get('completed_at') and _utc(ev['completed_at']) >= cutoff:
                    excluded['late_receipt'] += 1
                elif _utc(ev['observed_at']) >= cutoff:
                    excluded['order'] += 1
                else:
                    samples.append({**ev, 'cutoff': cutoff.isoformat(), 'fixture_db_check': check})
    if db is not None:
        db.close()
    samples.sort(key=lambda ev: (_utc(ev['event_start']), str(ev['entity_key']['match_id']), str(ev['entity_key']['prop_id'])))
    return {'samples': samples, 'excluded': excluded}
