"""Exploratory NBA blind-spot probe using frozen pregame evidence.

An observation timestamp is not an announcement timestamp.  This module treats
it only as an upper bound on when information first became visible to us.
Use production snapshots as in nba_tracking.py. The cutoff is the earlier of
snapshot creation (or its explicitly linked pregame run start, when available)
and 21:00 Sydney on the pregame run day (the day before target_date).
Only the latest complete injury table observed by that cutoff is eligible;
retain first observations and hashes. The 3PA baseline uses box scores from
strictly earlier game dates (baseline_asof: game_date), not availability time.
"""
from __future__ import annotations

import hashlib
import fcntl
import json
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo


def _time(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        return None
    return parsed.astimezone(timezone.utc) if parsed.tzinfo else None


def _odds_time(value):
    """Sidecar odds_extraction_time; naive values are Sydney local time (as nba_market_ledger reads them)."""
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        from zoneinfo import ZoneInfo
        parsed = parsed.replace(tzinfo=ZoneInfo('Australia/Sydney'))
    return parsed.astimezone(timezone.utc)


def availability_observation(path: Path, cutoff: str) -> dict | None:
    """Read frozen sidecar availability only if its capture predates cutoff.

    Returns the source SHA and observation time, not a claim about the time the
    injury was originally announced. Reject incomplete/unverified observations.
    """
    try:
        raw = Path(path).read_bytes()
        source = json.loads(raw)
        availability = source['availability']
        metadata = availability['meta']['availability']
        injuries = availability['injuries']
        cutoff_at = _time(cutoff)
        if metadata.get('status') != 'verified' or not isinstance(injuries, dict) or cutoff_at is None:
            return None
        team_times = metadata.get('team_captured_at')
        if not isinstance(team_times, dict):
            team_times = {}
        fallback = _time(metadata.get('captured_at_max'))
        times = {team: _time(team_times.get(team)) or fallback for team in injuries}
        injuries = {team: players for team, players in injuries.items()
                    if times[team] is not None and times[team] <= cutoff_at}
        if not injuries:
            return None
        observed_at = max(times[team] for team in injuries)
        return {'source_sha256': hashlib.sha256(raw).hexdigest(),
                'observed_at': observed_at.isoformat(),
                'prediction_cutoff': cutoff_at.isoformat(), 'injuries': injuries,
                'rosters': metadata.get('rosters'),
                'team_observed_at': {team: times[team].isoformat() for team in injuries}}
    except (OSError, ValueError, KeyError, TypeError):
        return None


def first_observations(paths, cutoff: str) -> list[dict]:
    """First verified observation of each team/player/status across one game's snapshots.

    Callers must supply snapshots for the same game only. An observation is
    evidence of visibility, not the time at which the injury was announced.
    Preserve the status: a later Out must not inherit an earlier Questionable.
    """
    first = {}
    for path in sorted(map(Path, paths), key=str):
        observation = availability_observation(path, cutoff)
        if observation is None:
            continue
        for team, players in observation['injuries'].items():
            if not isinstance(team, str) or not isinstance(players, dict):
                continue
            for player, status in players.items():
                if not all(isinstance(x, str) and x.strip() for x in (player, status)):
                    continue
                key = (team.strip().casefold(), player.strip().casefold(), status.strip().casefold())
                item = {'team': team, 'player': player, 'status': status,
                        'observed_at': observation['team_observed_at'][team],
                        'source_sha256': observation['source_sha256'],
                        'source_path': str(path)}
                previous = first.get(key)
                if previous is None or (item['observed_at'], item['source_path']) < (previous['observed_at'], previous['source_path']):
                    first[key] = item
    return [first[key] for key in sorted(first)]

# Exploratory diagnostics only; none of these results authorize model changes.
import argparse
import math
import os
import random
import re
import sys
from collections import Counter, defaultdict
from datetime import date, timedelta


def _read_json(path):
    try:
        return json.loads(path.read_bytes())
    except (OSError, ValueError, UnicodeError):
        return None


def snapshot_file(snapshot, name, cutoff=None):
    """Only use a file from a pre-cutoff manifest with a matching content hash."""
    manifest = _read_json(snapshot / 'manifest.json')
    if not isinstance(manifest, dict):
        return None
    created, end = _time(manifest.get('created_at')), _time(cutoff)
    if created is None or (cutoff is not None and (end is None or created > end)):
        return None
    entries = [x for x in manifest.get('files', []) if isinstance(x, dict) and x.get('name') == name]
    if len(entries) != 1 or Path(name).name != name:
        return None
    path = snapshot / name
    try:
        raw = path.read_bytes()
    except OSError:
        return None
    if len(raw) != entries[0].get('bytes') or hashlib.sha256(raw).hexdigest() != entries[0].get('sha256'):
        return None
    return path


def snapshot_observations(snapshots, tag, cutoff):
    """Reconstruct only evidence already captured in sealed snapshots by cutoff."""
    name = f'Game_{tag}_Full_Analysis.md.market_legs.json'
    paths = [p for snap in snapshots if (p := snapshot_file(snap, name, cutoff)) is not None]
    return first_observations(paths, cutoff)


def latest_availability(snapshots, tag, cutoff):
    """Latest complete tables from snapshots already verified pregame for this tag."""
    name = f'Game_{tag}_Full_Analysis.md.market_legs.json'
    valid = []
    for snap in snapshots:
        path = snapshot_file(snap, name, cutoff)
        obs = availability_observation(path, cutoff) if path else None
        if obs and all(isinstance(obs['injuries'].get(t), dict) for t in tag.split('_')):
            valid.append((obs['observed_at'], str(path), obs))
    if not valid:
        return None
    valid.sort(key=lambda x: (x[0], x[1]))
    if len(valid) > 1 and valid[-1][0] == valid[-2][0] and valid[-1][2]['injuries'] != valid[-2][2]['injuries']:
        return None
    latest = valid[-1][2]
    latest['source_path'] = valid[-1][1]
    latest['first_observations'] = first_observations([p for _, p, _ in valid], cutoff)
    return latest


def prediction_cutoff(manifest, target_day, run_started_at=None):
    """Use the seal time as decision time; require a seal by Sydney 21:00."""
    created = _time(manifest.get('created_at'))
    started = _time(manifest.get('run_started_at')) or _time(run_started_at)
    if created is None or (started is not None and started > created):
        return None
    run_day = date.fromisoformat(target_day) - timedelta(days=1)
    scheduled = datetime.combine(run_day, datetime.min.time(), ZoneInfo('Australia/Sydney')).replace(hour=21)
    return created if created <= scheduled.astimezone(timezone.utc) else None


def run_starts(log_dirs):
    """Map a snapshot to its creating pregame run, never a later reuse."""
    starts = defaultdict(set)
    for directory in log_dirs:
        for path in Path(directory).glob('run-*-pregame.json'):
            log = _read_json(path)
            if not isinstance(log, dict) or log.get('mode') != 'pregame':
                continue
            started = _time(log.get('started_at'))
            if started is None:
                continue
            for step in log.get('steps', []):
                if (isinstance(step, dict) and step.get('step') == 'prediction_snapshot'
                        and step.get('status') in ('ok', 'partial') and step.get('snapshot')):
                    key = (log.get('target_date'), Path(step['snapshot']).name)
                    starts[key].add(started.isoformat())
    return {key: next(iter(values)) for key, values in starts.items() if len(values) == 1}


def matched_groups(rows):
    """Match event and control on recorded pregame role and prop market.

    Unknown event status is deliberately neither an event nor a control. Rows
    need both residuals; otherwise there is no comparable joint observation.
    """
    groups = defaultdict(lambda: {'event': [], 'control': []})
    for row in rows:
        if (row.get('starter_out') not in (True, False) or
            not row.get('role') or not row.get('market') or not row.get('day')):
            continue
        if not all(type(row.get(k)) in (int, float) and math.isfinite(row[k])
                   for k in ('three_pa_residual', 'leg_residual')):
            continue
        group = groups[(row['role'], row['market'])]
        group['event' if row['starter_out'] else 'control'].append(row)
    return {key: value for key, value in groups.items() if value['event'] and value['control']}


def day_bootstrap(rows, field, iterations=2000, seed=20261207):
    """Resample whole dates jointly; conditional on samples containing both arms."""
    days = sorted({r['day'] for r in rows})
    by_day = {day: [r for r in rows if r['day'] == day] for day in days}
    def difference(items):
        a = [r[field] for r in items if r['starter_out'] is True]
        b = [r[field] for r in items if r['starter_out'] is False]
        return sum(a)/len(a) - sum(b)/len(b) if a and b else None
    estimate = difference(rows)
    if len(days) < 2 or estimate is None:
        return None
    rng, samples = random.Random(seed), []
    for _ in range(iterations):
        sample = [r for _ in days for r in by_day[rng.choice(days)]]
        value = difference(sample)
        if value is not None:
            samples.append(value)
    if len(samples) < iterations * .9:
        return None
    samples.sort()
    return {'estimate': estimate, 'low': samples[int(.025 * (len(samples)-1))],
            'high': samples[int(.975 * (len(samples)-1))], 'days': len(days),
            'valid_replicates': len(samples), 'iterations': iterations, 'seed': seed}


def done_before(ledger, index, candidate_key):
    """Exact structured cohort identity; expose related index entries for review."""
    matches, related = [], []
    try:
        lines = ledger.read_text(encoding='utf-8').splitlines()
    except FileNotFoundError:
        lines = []
    for line in lines:
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict) and record.get('domain', '').lower() == 'nba':
            if (record.get('candidate_key') == candidate_key or record.get('cohort') == candidate_key
                    or (isinstance(record.get('cohort'), list) and candidate_key in record['cohort'])):
                matches.append(str(record.get('id', 'unknown')))
    try:
        for line in index.read_text(encoding='utf-8').splitlines():
            if re.search(r'NBA', line, re.I) and re.search(r'absence|injur|傷|缺陣|3PA', line, re.I):
                ids = re.findall(r'EXP-\d{8}-\d+', line)
                related.extend(ids[:1])
    except FileNotFoundError:
        pass
    return {'exact': sorted(set(matches)), 'related_for_review': sorted(set(related))}


def _root():
    marker = Path(__file__).resolve().parents[3] / '.wongchoi_data_root'
    try:
        return Path(marker.read_text().strip()).expanduser()
    except OSError:
        return Path.home() / 'WongChoiData'


def inventory(data_root, since):
    """Read frozen NBA prediction bundles and final result briefs, never holdout."""
    root = data_root / 'Wong Choi NBA Analysis'
    counts = Counter()
    for meeting in sorted(root.glob('????-??-?? NBA Analysis')):
        day = meeting.name[:10]
        if day < since:
            continue
        snapshots = sorted((meeting / '_prediction_snapshots').glob('*/manifest.json'))
        snapshots = [x.parent for x in snapshots]
        if not snapshots:
            continue
        counts['days_with_snapshots'] += 1
        games = {}
        for snap in snapshots:
            manifest = _read_json(snap / 'manifest.json')
            if not isinstance(manifest, dict) or manifest.get('snapshot_role') != 'production':
                continue
            cutoff = manifest.get('created_at')
            if _time(cutoff) is None:
                continue
            for tag in manifest.get('game_tags', []):
                if not isinstance(tag, str) or not re.fullmatch(r'[A-Z0-9]{2,4}_[A-Z0-9]{2,4}', tag):
                    continue
                name = f'Game_{tag}_Full_Analysis.md.market_legs.json'
                path = snapshot_file(snap, name, cutoff)
                if path is None:
                    counts['invalid_sidecars'] += 1
                    continue
                current = games.get(tag)
                if current is None or _time(cutoff) < _time(current[0]):
                    games[tag] = (cutoff, path)
        for tag, (cutoff, path) in sorted(games.items()):
            counts['games'] += 1
            observations = snapshot_observations(snapshots, tag, cutoff)
            counts['first_observations'] += len(observations)
            counts['out_observations'] += sum(x['status'].casefold() == 'out' for x in observations)
            side = _read_json(path)
            if not isinstance(side, dict):
                continue
            game_date = _time(side.get('game_date'))
            if game_date is None:
                counts['missing_game_date'] += 1
                continue
            # game_date is UTC; NBA games can cross UTC midnight. The analysis
            # convention uses the previous US calendar day; never infer from UTC.
            us_date = (date.fromisoformat(day) - timedelta(days=1)).isoformat()
            result = _read_json(meeting / f'Results_Brief_{us_date}.json')
            if not isinstance(result, dict):
                counts['missing_results_games'] += 1
                continue
            found = [g for g in result.get('games', []) if isinstance(g, dict)
                     and g.get('status') == 'Final'
                     and {g.get('away', {}).get('team'), g.get('home', {}).get('team')} == set(tag.split('_'))]
            if len(found) != 1:
                counts['unmatched_results_games'] += 1
                continue
            players = {(p.get('name'), p.get('team')): p for p in found[0].get('players', []) if isinstance(p, dict)}
            for leg in side.get('legs', []):
                if not isinstance(leg, dict):
                    continue
                player = players.get((leg.get('player'), leg.get('team')))
                stat, line, prob, price = leg.get('market'), leg.get('line'), leg.get('p_final'), leg.get('price')
                if not player or type(line) not in (int, float) or type(prob) not in (int, float) or type(price) not in (int, float) or not all(math.isfinite(x) for x in (line, prob, price)) or not 0 <= prob <= 1 or price <= 1 or stat not in ('pts','reb','ast','fg3m') or leg.get('side') != 'over':
                    continue
                actual = player.get(stat)
                if type(actual) not in (int, float) or not player.get('minutes') or player.get('minutes') in ('0', '0:00'):
                    continue
                counts['settled_over_legs'] += 1
                # Integer over thresholds in this feed mean >=, not strict >.
                won = actual >= line if float(line).is_integer() else actual > line
                # A single-sided price contains bookmaker margin: report only
                # a raw-price proxy, not a de-vigged market probability.
                market = 1 / price
                if ((market >= .5 and won and prob < .5) or
                    (market < .5 and not won and prob >= .5)):
                    counts['market_right_model_wrong_proxy'] += 1
                if not won and abs(prob - market) >= .20:
                    counts['large_disagreement_losses_proxy'] += 1
                if 'fg3a' not in player:
                    counts['legs_missing_actual_3pa'] += 1
    return dict(sorted(counts.items()))


def _name(value):
    return re.sub(r"[^a-z0-9]", "", value.casefold())


def cached_games(cache):
    """Read ESPN's completed, parsed box-score cache without network or writes."""
    games = []
    for path in (cache / 'games').glob('*.json'):
        game = _read_json(path)
        if isinstance(game, dict) and game.get('date', '').startswith('2026-') and isinstance(game.get('players'), list):
            games.append({**game, 'event_id': path.stem})
    return sorted(games, key=lambda g: (g['date'], g['event_id']))


def cohort(data_root, since, games):
    """Current-season pre-cutoff histories; one representative FG3M line per player/game."""
    nba_dir = Path(__file__).resolve().parents[1] / 'nba'
    sys.path.insert(0, str(nba_dir))
    import nba_minutes
    repo_root = Path(__file__).resolve().parents[3]
    sys.path.insert(0, str(repo_root / 'Horse_Racing_Dashboard'))
    from backend.services.nba_published_analysis import verified_published_reports
    from backend.services.multisport_exporter import nba_publication_firewall
    counts, rows, events = Counter(), [], set()
    log_dirs = [nba_dir / 'nba_daily_auto' / 'logs',
                Path.home() / 'wongchoi-scheduler/.agents/skills/nba/nba_daily_auto/logs']
    starts = run_starts(log_dirs)
    for meeting in sorted((data_root / 'Wong Choi NBA Analysis').glob('????-??-?? NBA Analysis')):
        day = meeting.name[:10]
        if day < since:
            continue
        snapshots = [p.parent for p in sorted((meeting / '_prediction_snapshots').glob('*/manifest.json'))]
        selected = {}
        verified = {(tag, report.parent) for tag, report, _, _ in
                    verified_published_reports(meeting, day, nba_publication_firewall, all_publications=True)}
        for snap in snapshots:
            manifest = _read_json(snap / 'manifest.json') or {}
            if manifest.get('snapshot_role') != 'production':
                continue
            for tag in manifest.get('game_tags', []):
                if not isinstance(tag, str) or not re.fullmatch(r'[A-Z0-9]{2,4}_[A-Z0-9]{2,4}', tag):
                    continue
                if (tag, snap) not in verified:
                    counts['invalid_pregame_snapshot'] += 1
                    continue
                path = snapshot_file(snap, f'Game_{tag}_Full_Analysis.md.market_legs.json')
                side = _read_json(path) if path else None
                cutoff = prediction_cutoff(manifest, day, starts.get((day, snap.name))) if isinstance(side, dict) else None
                if cutoff is None:
                    counts['missing_prediction_time'] += 1
                    continue
                # Master rule: the sidecar itself must be sealed by the cutoff.  Everything inside it (injuries,
                # odds, player history, p_final) existed at seal time, so this covers every input-timing leak.
                if snapshot_file(snap, f'Game_{tag}_Full_Analysis.md.market_legs.json', cutoff.isoformat()) is None:
                    counts['sealed_after_cutoff'] += 1
                    continue
                if tag not in selected or cutoff < _time(selected[tag][0]):
                    selected[tag] = (cutoff.isoformat(), path)
        for tag, (cutoff, path) in sorted(selected.items()):
            counts['games'] += 1
            side = _read_json(path) or {}
            capture = _time(cutoff)
            start = _time(side.get('game_date'))
            if start is None or capture >= start:
                counts['invalid_start_or_cutoff'] += 1
                continue
            # Odds used to pick legs and score residuals must also predate the cutoff (naive = Sydney,
            # same as nba_market_ledger).  Missing or late odds time → whole game excluded.
            odds_at = _odds_time(side.get('odds_extraction_time'))
            if odds_at is None or odds_at > capture:
                counts['odds_after_cutoff'] += 1
                continue
            us_day = (date.fromisoformat(day) - timedelta(days=1)).isoformat()
            result = _read_json(meeting / f'Results_Brief_{us_day}.json') or {}
            found = [g for g in result.get('games', []) if g.get('status') == 'Final' and
                     {g.get('away', {}).get('team'), g.get('home', {}).get('team')} == set(tag.split('_'))]
            if len(found) != 1:
                counts['missing_final'] += 1
                continue
            event_id = str(found[0].get('game_id', '')).removeprefix('espn:')
            actuals = [g for g in games if g['event_id'] == event_id and g['date'] == us_day and set(g.get('teams', {})) == set(tag.split('_'))]
            if len(actuals) != 1:
                counts['missing_espn_box'] += 1
                continue
            actual = actuals[0]
            # Whole US dates only; conservative if a prior game occurred on cutoff date.
            past = [g for g in games if '2026-10-01' <= g['date'] < us_day]
            eligible_snapshots = [snap for snap in snapshots if (tag, snap) in verified]
            latest = latest_availability(eligible_snapshots, tag, cutoff)
            if latest is None:
                counts['missing_complete_injury_table'] += 1
                continue
            # The engine dropped legs / moved p_final using the injury table inside the SAME sidecar, so
            # grouping must use that sidecar's table; a table from another snapshot could post-date it (Sol r5).
            if latest.get('source_path') != str(path):
                counts['availability_legs_mismatch'] += 1
                continue
            if not isinstance(latest.get('rosters'), dict):
                counts['missing_verified_availability'] += 1
                continue
            for team in tag.split('_'):
                history = defaultdict(list)
                for g in past:
                    for p in g['players']:
                        if p.get('team') == team and p.get('espn_id') and isinstance(p.get('MIN'), (int, float)) and p['MIN'] > 0 and isinstance(p.get('FG3A'), (int, float)):
                            history[p['espn_id']].append((g['date'], p))
                roster = {_name(n) for n in latest['rosters'].get(team, []) if isinstance(n, str)}
                if not roster:
                    counts['missing_roster'] += 1
                    continue
                eligible = {}
                for pid, hist in history.items():
                    if len(hist) < nba_minutes.MIN_GAMES or (date.fromisoformat(us_day) - date.fromisoformat(hist[-1][0])).days > nba_minutes.REGULAR_DAYS:
                        continue
                    name = hist[-1][1]['name']
                    if _name(name) not in roster:
                        continue
                    all_mins = [p['MIN'] for _, p in hist]
                    hist = hist[-10:]
                    mins = all_mins[-10:]
                    weights = [0.5 ** (i / nba_minutes.HALF_LIFE) for i in range(len(all_mins))]
                    weighted = sum(w*m for w,m in zip(weights, reversed(all_mins))) / sum(weights)
                    avg = sum(mins) / len(mins)
                    if avg < nba_minutes.REGULAR_MINUTES:
                        continue
                    eligible[pid] = {'name': name, 'role': 'starter' if weighted >= nba_minutes.STARTER else 'bench',
                                     'attempts': sum(p['FG3A'] for _, p in hist) / len(hist),
                                     'baseline': sum(p['FG3A'] for _, p in hist) / sum(mins)}
                leaders = [(v['attempts'], pid) for pid, v in eligible.items() if v['role'] == 'starter']
                if not leaders:
                    counts['missing_leader'] += 1
                    continue
                _, leader = max(leaders, key=lambda x: (x[0], x[1]))
                lead_name = _name(eligible[leader]['name'])
                status = [v for n, v in latest['injuries'][team].items() if _name(n) == lead_name and isinstance(v, str)]
                distinct = {v.casefold() for v in status}
                if len(distinct) > 1:
                    counts['ambiguous_status'] += 1
                    continue
                is_out = distinct == {'out'}
                if distinct and not is_out and distinct != {'available'}:
                    counts['uncertain_leader'] += 1
                    continue
                if is_out:
                    events.add((day, tag, team))
                actual_by_name = defaultdict(list)
                for p in actual['players']:
                    if p.get('team') == team:
                        actual_by_name[_name(p.get('name', ''))].append(p)
                by_name = defaultdict(list)
                for pid, info in eligible.items():
                    by_name[_name(info['name'])].append((pid, info))
                candidates = defaultdict(list)
                for leg in side.get('legs', []):
                    if leg.get('team') != team or leg.get('market') != 'fg3m' or leg.get('side') != 'over':
                        continue
                    key = _name(leg.get('player', ''))
                    if len(by_name[key]) != 1:
                        continue
                    pid, info = by_name[key][0]
                    player = actual_by_name[key][0] if len(actual_by_name[key]) == 1 else {}
                    line, prob = leg.get('line'), leg.get('p_final')
                    if pid == leader or not all(type(x) in (int, float) and math.isfinite(x) for x in (line, prob, leg.get('price'))) or not 0 <= prob <= 1 or leg['price'] <= 1:
                        continue
                    valid_actual = all(type(player.get(k)) in (int, float) and math.isfinite(player[k]) for k in ('FG3A', 'FG3M', 'MIN')) and player['MIN'] > 0
                    won = (player['FG3M'] >= line if float(line).is_integer() else player['FG3M'] > line) if valid_actual else None
                    candidates[pid].append((abs(prob - .5), line, prob, info, player, won))
                for pid, lines in candidates.items():
                    _, line, prob, info, player, won = min(lines, key=lambda x: (x[0], x[1], x[2]))
                    rows.append({'day': day, 'game': tag, 'team': team, 'player_id': pid,
                                 'role': info['role'], 'market': 'fg3m', 'starter_out': is_out,
                                 'three_pa_residual': player['FG3A'] / player['MIN'] - info['baseline'] if won is not None else None,
                                 'leg_residual': float(won) - prob if won is not None else None, 'line': line,
                                 'baseline_asof': 'game_date',
                                 'availability_sha256': latest['source_sha256'], 'availability_observed_at': latest['observed_at'],
                                 'first_observations': latest['first_observations']})
    counts['events'] = len(events)
    counts['event_player_games'] = sum(r['starter_out'] for r in rows)
    counts['control_player_games'] = sum(not r['starter_out'] for r in rows)
    counts['unsettled_player_games'] = sum(r['leg_residual'] is None for r in rows)
    return rows, dict(counts)


def analyze(rows, ledger, index):
    results, nominations = [], []
    for (role, market), arms in sorted(matched_groups(rows).items()):
        cohort_rows = arms['event'] + arms['control']
        key = f'primary_3pa_starter_out:{role}:{market}'
        attempt = day_bootstrap(cohort_rows, 'three_pa_residual')
        leg = day_bootstrap(cohort_rows, 'leg_residual')
        prior = done_before(ledger, index, key)
        item = {'candidate_key': key, 'event_count': len(arms['event']), 'control_count': len(arms['control']),
                'event_days': len({r['day'] for r in arms['event']}), 'control_days': len({r['day'] for r in arms['control']}),
                'three_pa_per_minute': attempt, 'leg_residual': leg, 'prior': prior}
        results.append(item)
        # Exploratory screening, not a pre-registered causal test or deployment authority.
        if (item['event_days'] >= 20 and item['control_days'] >= 20 and attempt and leg and
                attempt['low'] > 0 and leg['low'] > 0 and not prior['exact']):
            nominations.append({'domain': 'nba', **item, 'status': 'exploratory'})
    return results, nominations


def main(argv=None):
    parser = argparse.ArgumentParser(description='Exploratory NBA blind-spot inventory')
    parser.add_argument('domain', choices=['nba'])
    parser.add_argument('--since', required=True, type=date.fromisoformat)
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args(argv)
    data_root = _root()
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from hypothesis_judge import control_root
    control = control_root()
    cache = Path(os.environ.get('WC_NBA_ESPN_BOX_DIR') or Path.home() / '.cache/wongchoi/espn_box')
    rows, counts = cohort(data_root, args.since.isoformat(), cached_games(cache))
    root = Path(__file__).resolve().parents[3]
    results, nominations = analyze(rows, control / 'learning/hypotheses.jsonl', root / 'docs/experiments/INDEX.md')
    report = {'domain': 'nba', 'since': args.since.isoformat(), 'counts': counts,
              'groups': results, 'nominations': nominations, 'status': 'exploratory',
              'baseline_asof': 'game_date',
              'availability_evidence': list({(r['day'], r['game'], r['team']): {
                  'day': r['day'], 'game': r['game'], 'team': r['team'],
                  'source_sha256': r['availability_sha256'], 'observed_at': r['availability_observed_at'],
                  'first_observations': r['first_observations']} for r in rows}.values()),
              'limitations': ['starter is pregame minutes-model proxy, not confirmed lineup',
                              '基線按賽日 as-of：只用嚴格早於今場賽日的箱分；不保證版本截點前可見',
                              'unsettled pregame selections excluded from residual analysis; selection bias remains',
                              'one FG3M line per player-game nearest model probability 0.5',
                              'raw model residual, no de-vigging; exploratory thresholds']}
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    if not args.dry_run and nominations:
        target = control / 'learning' / 'blindspot_candidates.jsonl'
        target.parent.mkdir(parents=True, exist_ok=True)
        with (target.parent / '.blindspot_candidates.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            known = set()
            if target.exists():
                for line in target.read_text(encoding='utf-8').splitlines():
                    try:
                        entry = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(entry, dict):
                        known.add(entry.get('candidate_key'))
            with target.open('a', encoding='utf-8') as handle:
                for row in nominations:
                    if row['candidate_key'] not in known:
                        handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + '\n')
                        known.add(row['candidate_key'])
    return 0


if __name__ == '__main__':
    sys.exit(main())
