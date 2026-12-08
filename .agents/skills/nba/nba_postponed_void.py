"""Shared, clock-only decision for an NBA game without a final result.

Callers must persist a void decision before treating it as settled.  This
function alone cannot preserve the decision if a later result appears.
"""
from datetime import datetime, timedelta, timezone


def _utc(value):
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except ValueError:
            return None
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        return None
    return value.astimezone(timezone.utc)


def postponed_void(now, tip, has_final):
    """Return whether a game without a final has reached tip + 48 hours.

    Missing, malformed or timezone-naive times are never guessed. Callers
    must separately report those cases as diagnostics.
    """
    now, tip = _utc(now), _utc(tip)
    return bool(not has_final and now is not None and tip is not None
                and now >= tip + timedelta(hours=48))


# The decision file is append-only: a late box score cannot revoke a decision.
VOID_FILE = 'Postponed_Voids.json'


def read_with_sha(day_dir):
    """Read evidence and return a per-game hash map."""
    import json
    from pathlib import Path
    path = Path(day_dir) / VOID_FILE
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return {}, None
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError(f'invalid postponed void evidence: {path}')
    return data, {tag: entry_sha(entry) for tag, entry in data.items()}


def entry_sha(entry):
    import hashlib
    import json
    raw = json.dumps(entry, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    return hashlib.sha256(raw).hexdigest()


def read(day_dir):
    return read_with_sha(day_dir)[0]


def verdict_for(day_dir, tag):
    """Return the durable decision and its exact entry digest, if present."""
    from nba_schedule import canonical_game_tag
    tag = canonical_game_tag(tag)
    entries, hashes = read_with_sha(day_dir)
    if tag not in entries:
        return None
    return {**entries[tag], 'game_tag': tag, 'evidence_file': VOID_FILE, 'sha256': hashes[tag]}


def verified_game_tags(rows, now):
    import math
    import re
    from nba_schedule import canonical_game_tag
    now = _utc(now)
    return {canonical_game_tag(row.get('game_tag')) for row in rows
            if row.get('row_type') == 'settlement' and row.get('outcome') in ('hit', 'miss')
            and _utc(row.get('settled_at')) is not None and _utc(row.get('settled_at')) <= now
            and re.fullmatch(r'[0-9a-f]{64}', str(row.get('results_sha256') or ''))
            and isinstance(row.get('actual'), (int, float)) and not isinstance(row.get('actual'), bool)
            and math.isfinite(row['actual'])}


def resolve(day_dir, tag, settled_rows):
    """Resolve one game; verified game-level settlements always win conflicts."""
    from nba_schedule import canonical_game_tag
    tag = canonical_game_tag(tag)
    if tag not in read(day_dir):
        return "normal"
    if tag in verified_game_tags(settled_rows, datetime.now(timezone.utc)):
        return "conflict"
    return "void"


def sweep(day_dir, now, *, schedule=None, tracking=(), espn_status=None, settlements=(), results_dir=None):
    """Persist 48h decisions from game odds and locally available final results.

    A missing or invalid tip is counted, never inferred. Existing decisions are
    preserved under a process lock, including when several writers overlap.
    """
    import fcntl
    import json
    import os
    import re
    import tempfile
    from pathlib import Path
    from nba_schedule import canonical_team_abbr, canonical_game_tag

    folder = Path(day_dir)
    now = _utc(now)
    if now is None:
        raise ValueError('now must be timezone-aware')
    games = []
    for path in Path(results_dir or folder).glob('Results_Brief_*.json'):
        brief = json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(brief, dict) or brief.get('_version') != 'RESULTS_BRIEF_V1' or not isinstance(brief.get('games'), list):
            raise ValueError(f'invalid results brief: {path}')
        games.extend(brief['games'])

    def final(tag):
        away, _, home = tag.partition('_')
        return any(canonical_team_abbr((g.get('away') or {}).get('team')) == canonical_team_abbr(away)
                   and canonical_team_abbr((g.get('home') or {}).get('team')) == canonical_team_abbr(home)
                   and re.fullmatch(r'final(?:/\d*ot|\s+\([^()]+\))?', str(g.get('status') or '').strip().lower())
                   for g in games)

    # Merge known tags from schedule, captured odds, frozen reports and tracking.
    # Prefer the original captured start to a subsequently rescheduled ESPN time.
    starts = {canonical_game_tag(tag): _utc(tip) for tag, tip in (schedule or {}).items()}
    for row in tracking:
        tag = canonical_game_tag(row.get('game_tag'))
        if tag and '_' in tag:
            starts.setdefault(tag, _utc(row.get('start_time_utc')))
    for path in sorted(folder.rglob('Game_*_Full_Analysis*')):
        match = re.match(r'Game_(.+?)_Full_Analysis', path.name)
        if match:
            starts.setdefault(canonical_game_tag(match.group(1)), None)
    for path in sorted(folder.rglob('Sportsbet_Odds_*.json')):
        tag = canonical_game_tag(path.stem.removeprefix('Sportsbet_Odds_'))
        odds = json.loads(path.read_text(encoding='utf-8'))
        tip = _utc(odds.get('event_start_time'))
        if tip is not None:
            starts[tag] = min(tip, starts[tag]) if starts.get(tag) is not None else tip
        else:
            starts.setdefault(tag, None)
    verified = verified_game_tags(settlements, now)
    candidates, missing, espn_final_local_missing, blocked = {}, 0, 0, set()
    unconfirmed = []
    for tag, tip in starts.items():
        if tip is None:
            missing += 1
        elif (espn_status or {}).get(tag, {}).get('completed') or (espn_status or {}).get(tag, {}).get('status_name') == 'STATUS_FINAL':
            if not final(tag):
                espn_final_local_missing += 1
        elif (espn_status or {}).get(tag, {}).get('state') == 'in':
            continue
        elif postponed_void(now, tip, final(tag)):
            evidence = (espn_status or {}).get(tag, {})
            status = evidence.get('status_name')
            moved = evidence.get('moved_sydney_day') is True
            if not evidence.get('event_id') or not (status in {'STATUS_POSTPONED', 'STATUS_CANCELED', 'STATUS_SUSPENDED'} or moved):
                unconfirmed.append(tag)
                continue
            if tag in verified:
                blocked.add(tag)
            else:
                candidates[tag] = {'void_reason': 'postponed_no_result', 'tip_utc': tip.isoformat(),
                                   'decided_at_utc': now.isoformat(), 'rule': '48h',
                                   'espn_event_id': str(evidence['event_id']), 'espn_status': status,
                                   'moved_sydney_day': moved}
    added = 0
    with (folder / (VOID_FILE + '.lock')).open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        decisions = read(folder)
        for tag, entry in candidates.items():
            if tag not in decisions:
                decisions[tag] = entry
                added += 1
        if added:
            temp_name = None
            try:
                with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=folder, prefix=VOID_FILE + '.', delete=False) as temp:
                    temp_name = temp.name
                    json.dump(decisions, temp, ensure_ascii=False, indent=2, sort_keys=True)
                    temp.write('\n')
                    temp.flush()
                    os.fsync(temp.fileno())
                os.replace(temp_name, folder / VOID_FILE)
            finally:
                if temp_name and os.path.exists(temp_name):
                    os.unlink(temp_name)
    conflicts = sorted(blocked | verified.intersection(decisions))
    result = {'added': added, 'missing_tip': missing, 'conflicts': conflicts}
    if espn_status is not None:
        result['espn_final_local_missing'] = espn_final_local_missing
        result['unconfirmed'] = sorted(unconfirmed)
    return result
