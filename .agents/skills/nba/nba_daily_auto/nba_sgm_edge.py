"""Frozen EXP-20261218-09 paper-only SGM edge selection."""
from __future__ import annotations

import math
import statistics
from datetime import datetime
from zoneinfo import ZoneInfo
from nba_identity import player_name_key as _norm
from nba_availability import classify_injury_status, aware_time


def select(sidecar, package, snapshot_at):
    """Select milestone legs using only the inputs available at snapshot time."""
    start = datetime.fromisoformat(sidecar['event_start_time'].replace('Z', '+00:00'))
    if start.utcoffset() is None or snapshot_at.utcoffset() is None or start <= snapshot_at:
        return []
    injuries = package.get('injuries')
    availability = (package.get('meta') or {}).get('availability') or {}
    try:
        captured = datetime.fromisoformat(availability['captured_at'].replace('Z', '+00:00'))
        if not isinstance(injuries, dict) or availability.get('status') != 'verified' or captured.utcoffset() is None or captured > snapshot_at:
            return []
    except (KeyError, TypeError, ValueError):
        return []
    excluded = {_norm(name) for team in injuries.values() if isinstance(team, dict) for name in team}
    players = {_norm(p['name']): p for team in package.get('players', {}).values() for p in team}
    candidates, seen = [], set()
    for leg in sidecar.get('legs', []):
        try:
            name, market, line = _norm(leg['player']), str(leg['market']).lower(), float(leg['line'])
            key = (name, market, line)
            p, odds = float(leg['p_final']), float(leg['price'])
            if (key in seen or market not in ('pts', 'reb', 'ast', 'fg3m') or leg.get('side') != 'over'
                    or not all(map(math.isfinite, (p, odds, line))) or not 0 <= p <= 1 or odds <= 1 or line <= 0):
                continue
            seen.add(key)
            player = players[name]
            if (name in excluded or classify_injury_status(leg.get('availability')) != 'ok'
                    or classify_injury_status(player.get('status')) != 'ok'
                    or player.get('roster_verified') is False):
                continue
            history = player['gamelog']
            mins, dates = history['MIN'], history['l10_dates']
            if len(mins) < 10 or len(dates) < 10:
                continue
            if max(datetime.strptime(d, '%b %d, %Y').date() for d in dates[:10]) >= start.astimezone(ZoneInfo('America/New_York')).date():
                continue
            values = [float(x) for x in mins[:10]]
            mean = statistics.mean(values)
            if not all(map(math.isfinite, values)) or min(values) < 0 or mean <= 0 or statistics.pstdev(values) / mean > .20:
                continue
            edge = p - (1 / odds) / 1.05
            if edge >= .03:
                candidates.append({**leg, 'market': market, 'line': line, 'edge': edge, 'role': mean < 32, '_key': key})
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
    chosen, used, roles = [], set(), 0
    for leg in sorted(candidates, key=lambda x: (-x['edge'], x['_key'])):
        name = leg['_key'][0]
        if name in used or (leg['role'] and roles):
            continue
        used.add(name)
        roles += leg['role']
        chosen.append({k: v for k, v in leg.items() if k != '_key'})
        if len(chosen) == 3:
            break
    return chosen if len(chosen) >= 2 else []


def _atomic_rows(path, rows):
    import json
    import os
    import tempfile
    fd, name = tempfile.mkstemp(prefix='.sgm-edge-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as out:
            for row in rows:
                out.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")
            out.flush()
            os.fsync(out.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def _reference(folder, tag, legs):
    import json
    from nba_identity import cross_book_key
    import nba_market_ledger

    def read(name):
        try:
            value = json.loads((folder / name).read_text())
            return value if isinstance(value, dict) else {}
        except (OSError, ValueError):
            return {}

    odds = read(f'Ladbrokes_Odds_{tag}.json')
    markets = {'pts': 'points', 'reb': 'rebounds', 'ast': 'assists', 'fg3m': 'threes_made'}
    for leg in legs:
        players = (odds.get('two_way') or {}).get(markets[leg['market']], {})
        matches = [v for k, v in players.items() if cross_book_key(k) == cross_book_key(leg['player'])]
        if len(matches) != 1:
            continue
        pair = matches[0]
        try:
            line = float(pair['line'])
            over, under = float(pair['over']['price']), float(pair['under']['price'])
            if line != leg['line'] - .5 or not all(math.isfinite(x) and x > 1 for x in (over, under)):
                continue
            leg['ladbrokes_two_way'] = {'line': line, 'over': over, 'under': under,
                'over_devig': nba_market_ledger.devig_two_way_proportional(over, under),
                'under_devig': nba_market_ledger.devig_two_way_proportional(under, over),
                'captured_at': odds.get('captured_at')}
        except (KeyError, TypeError, ValueError):
            continue
    # This is the existing C-rule quote, not necessarily the selected edge combo.
    return read(f'Ladbrokes_SGM_{tag}.json') or None


def record(day, snapshot, root, *, now=None, quote=None, reference_folder=None, clock=None):
    """Record one paper decision per game from a 21:00 production snapshot."""
    import fcntl
    import json
    from datetime import timedelta, timezone
    from pathlib import Path
    from nba_sgm_quote import quote_combo, quote_valid

    if clock is None:
        clock = (lambda: now) if quote is not None and now is not None else (lambda: datetime.now(timezone.utc))
    now = now or clock()
    snapshot, root = Path(snapshot), Path(root)
    manifest = json.loads((snapshot / 'manifest.json').read_text())
    created = datetime.fromisoformat(manifest['created_at'].replace('Z', '+00:00'))
    if created.utcoffset() is None or now.utcoffset() is None:
        raise ValueError('snapshot_time_not_aware')
    local = created.astimezone(ZoneInfo('Australia/Sydney'))
    day_date = datetime.strptime(day, '%Y-%m-%d').date()
    window_start = datetime.combine(day_date - timedelta(days=1), datetime.min.time(),
                                    tzinfo=ZoneInfo('Australia/Sydney')).replace(hour=21)
    window_end = window_start + timedelta(hours=1)
    if (manifest.get('snapshot_role') != 'production' or manifest.get('target_date') != day
            or local.date() != day_date - timedelta(days=1) or local.hour != 21
            or now < created):
        return 'ineligible_snapshot'
    import hashlib
    entries = {x['name']: x for x in manifest.get('files', [])}
    for tag in manifest.get('game_tags') or []:
        for name in (f'Game_{tag}_Full_Analysis.md.market_legs.json', f'nba_game_data_{tag}.json', f'Sportsbet_Odds_{tag}.json'):
            source = snapshot / name
            if source.exists() and (name not in entries or hashlib.sha256(source.read_bytes()).hexdigest() != entries[name].get('sha256')):
                raise ValueError(f'snapshot_integrity_failed:{name}')
    path = root / 'forward' / 'sgm_edge_v1.jsonl'
    path.parent.mkdir(parents=True, exist_ok=True)
    with (path.parent / '.sgm_edge_v1.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        existing = [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []
        if any(x.get('row_type') == 'snapshot' and x.get('day') == day for x in existing):
            return 'already_recorded'
        rows = [{'row_type': 'snapshot', 'day': day, 'snapshot_id': snapshot.name,
                 'snapshot_at': created.isoformat()}]
        for tag in manifest.get('game_tags') or []:
            sidepath = snapshot / f'Game_{tag}_Full_Analysis.md.market_legs.json'
            packagepath = snapshot / f'nba_game_data_{tag}.json'
            oddspath = snapshot / f'Sportsbet_Odds_{tag}.json'
            try:
                sidecar = json.loads(sidepath.read_text())
                package = json.loads(packagepath.read_text())
                odds = json.loads(oddspath.read_text())
                legs = select(sidecar, package, created)
            except (OSError, KeyError, TypeError, ValueError):
                rows.append({'row_type': 'skipped', 'day': day, 'game_tag': tag, 'reason': 'invalid_inputs'})
                continue
            if len(legs) < 2:
                rows.append({'row_type': 'skipped', 'day': day, 'game_tag': tag, 'reason': 'insufficient_legs'})
                continue
            tip = aware_time(sidecar.get('event_start_time'))
            # Re-read the clock per game (a batch can cross the window edge); tests inject `now`.
            sent = clock()
            if not window_start <= sent < window_end or not tip or sent >= tip:
                rows.append({'row_type': 'decision', 'day': day, 'game_tag': tag, 'snapshot_id': snapshot.name,
                             'legs': legs, 'status': 'late_quote', 'quote': {}})
                continue
            try:
                q = (quote or quote_combo)(odds, legs).quote
                received = clock()
                valid = quote_valid(q, odds, legs, now=received)
            except Exception:
                q, valid, received = {}, False, sent
            captured = aware_time(q.get('captured_at')) if isinstance(q, dict) else None
            # Validate the window against when the price came back, not only when it was requested.
            late = bool(not (max(window_start, created) <= received < min(window_end, tip))
                        or (captured and not (max(window_start, created) <= captured < min(window_end, tip))))
            try:
                reference = _reference(Path(reference_folder) if reference_folder else snapshot, tag, legs)
            except (AttributeError, KeyError, TypeError, ValueError):
                reference = None  # Optional reference data must not prevent a paper decision.
            rows.append({'row_type': 'decision', 'day': day, 'game_tag': tag, 'snapshot_id': snapshot.name,
                         'legs': legs, 'status': 'late_quote' if late else 'quoted' if valid else 'no_quote', 'quote': q,
                         'ladbrokes_sgm_reference': reference})
        _atomic_rows(path, existing + rows)
    return 'recorded'


def settle(day, root, ledger):
    """Settle quoted decisions from the existing ESPN-backed immutable leg ledger."""
    import fcntl
    import json
    from datetime import timezone
    from pathlib import Path
    import nba_market_ledger

    path = Path(root) / 'forward' / 'sgm_edge_v1.jsonl'
    if not path.exists():
        return 0
    with (path.parent / '.sgm_edge_v1.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        rows = [json.loads(x) for x in path.read_text().splitlines()]
        settled = {(x['day'], x['game_tag']) for x in rows if x.get('row_type') == 'settlement'}
        results = nba_market_ledger.read_rows(Path(ledger), day)
        by_key = {nba_market_ledger._leg_key(x): x for x in results if x.get('row_type') == 'settlement'}
        new = []
        for decision in rows:
            tag = decision.get('game_tag')
            if decision.get('row_type') != 'decision' or decision.get('status') != 'quoted' or decision.get('day') != day or (day, tag) in settled:
                continue
            legs = decision['legs']
            matching = [by_key.get((day, tag, x['player'], x['market'], x['line'], 'over')) for x in legs]
            if any(x is None or x.get('outcome') not in ('hit', 'miss', 'void') for x in matching):
                continue
            void = any(x['outcome'] == 'void' for x in matching)
            hit = all(x['outcome'] == 'hit' for x in matching)
            odds = decision['quote']['decimal_odds']
            new.append({'row_type': 'settlement', 'day': day, 'game_tag': tag,
                        'outcome': 'void' if void else 'hit' if hit else 'miss',
                        'pnl': 0 if void else odds - 1 if hit else -1,
                        'settled_at': datetime.now(timezone.utc).isoformat(),
                        'results_sha256': sorted({x['results_sha256'] for x in matching})})
        if new:
            _atomic_rows(path, rows + new)
        return len(new)
