"""Read-only prediction-time availability and paired dev replay. Times are UTC."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import sqlite3
import sys
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[3] / 'tennis-wong-choi/src'),
                str(HERE.parent / 'tennis_mlalone_20261227')]
from vs_production import DB, readonly
from tennis_wc.model import ml_alone
from tennis_wc.model.features import cross_week_fatigue as fatigue
from tennis_wc.model.features.round_labels import normalise_round
from tennis_wc.sources.ingest_tennismylife import _in_tournament_window, _tournament_alias_agrees
from tennis_wc.sources.confirmed_metadata import _challenger_location, is_doubles_competition
from tennis_wc.pricing.props import tier_of
from tennis_wc.select.featured import _utc
from tennis_wc.select.prop_seal import _load
from tennis_wc.select.learning_seal import earliest_known_start, resolve_event_start

SINCE, UNTIL = '2026-11-15', '2026-12-28'
DEV_END = '2026-11-30'
CENSUS = '2026-12-30T00:00:00Z'


def decisions(conn, since=SINCE, until=UNTIL):
    """First demonstrably pre-start forecast per fixture, using its sealed sides."""
    picked = set()
    for r in conn.execute("""
        SELECT id,match_id,created_at,pricing_json FROM predictions
        WHERE created_at>=? AND created_at<? ORDER BY created_at,id
    """, (since, until)):
        if r['match_id'] in picked:
            continue
        payload = _load(r['pricing_json'])
        fixture = payload.get('fixture_at_prediction')
        if not isinstance(fixture, dict):
            continue
        cut = r['created_at']
        start = fixture.get('start_time_utc')
        if (fixture.get('id') != r['match_id'] or fixture.get('fixture_status') != 'ACTIVE'
                or not _utc(start) or not _utc(cut) or _utc(cut) >= _utc(start)
                or not fixture.get('player_a_id') or not fixture.get('player_b_id')
                or fixture['player_a_id'] == fixture['player_b_id']):
            continue
        snapshot = payload.get('feature_snapshot') or {}
        if not isinstance(snapshot, dict):
            continue
        collected = snapshot.get('ml_alone_inputs') or {}
        if not isinstance(collected, dict):
            continue
        if 'fatigue_as_of' in collected:
            priced = _utc(collected['fatigue_as_of'])
            if priced is None or priced > _utc(cut) or priced >= _utc(start):
                continue
            cut = collected['fatigue_as_of']
        event = resolve_event_start(conn, r['match_id'], _utc(cut))
        if event['status'] != 'ok' or _utc(event['start_utc']) != _utc(start):
            continue
        earliest = earliest_known_start(conn, r['match_id'], _utc(cut))
        if earliest is None or _utc(r['created_at']) >= earliest:
            continue
        if conn.execute("SELECT 1 FROM match_results WHERE match_id=? AND "
                        "coalesce(julianday(created_at)<=julianday(?),1) LIMIT 1",
                        (r['match_id'], r['created_at'])).fetchone():
            continue
        o = conn.execute("SELECT fixture_json,observation_kind FROM fixture_observations WHERE id=?",
                         (event['source_observation_id'],)).fetchone()
        if o['observation_kind'] not in ('CREATED', 'REFRESH'):
            continue
        observed = json.loads(o['fixture_json'])
        if any(observed.get(k) != fixture[k] for k in ('player_a_id','player_b_id','match_date','start_time_utc')):
            continue
        tid = observed.get('tournament_id')
        ctx = snapshot.get('match_context') or {}
        name = (ctx.get('tournament') or {}).get('value')
        level = (ctx.get('level') or {}).get('value')
        if not name:
            # Immutable fixture-observation FK and Sportsbet competition slug.
            t = conn.execute("SELECT external_id FROM tournaments WHERE id=? AND source_provider='sportsbet' "
                             "AND julianday(created_at)<=julianday(?)", (tid, cut)).fetchone()
            if t and t[0].startswith('competition-'):
                name = t[0][len('competition-'):].replace('-', ' ')
        picked.add(r['match_id'])
        yield dict(fixture, tournament_id=tid, tour=(ctx.get('tour') or {}).get('value') or observed.get('tour'),
                   name=name, level=level, round=observed.get('round'),
                   prediction_id=r['id'], decision=cut, tier=tier_of(name, level))


def delays(conn):
    """First generation only, one observation per public event. Exclude revised legacy rows."""
    groups = defaultdict(list)
    for tour, level, event, delay in conn.execute("""
        SELECT json_extract(o.payload_json,'$.tour'),json_extract(o.payload_json,'$.tournament_level'),
               json_extract(o.payload_json,'$.canonical_event_key'),
               min(julianday(o.observed_at)-julianday(h.match_date))
        FROM player_match_history h JOIN history_observations o ON o.history_id=h.id
        WHERE h.match_date>=? AND h.match_date<? AND h.source_provider IN (?,?)
          AND h.supersedes_history_id IS NULL AND o.observation_kind='CREATED'
          AND o.observed_at=h.created_at AND json_extract(o.payload_json,'$.canonical_event_key') IS NOT NULL
          AND json_extract(o.payload_json,'$.match_date')=h.match_date
          AND json_extract(o.payload_json,'$.source_provider')=h.source_provider
          AND julianday(o.observed_at)<julianday(?)
        GROUP BY 1,2,3
    """, (SINCE, UNTIL, *sorted(fatigue.PUBLIC), CENSUS)):
        groups[tour, level].append(delay)
    return {'/'.join(k): [len(ds), *[round(sorted(ds)[math.ceil(len(ds)*q)-1], 2)
                                      for q in (.5, .9, 1)], sum(d > 14 for d in ds)]
            for k, ds in sorted(groups.items())}


def audit(conn):
    counts = defaultdict(Counter)
    by_tour = defaultdict(Counter)
    # The later public archive is a denominator only. It never enters for_fixture().
    end = conn.execute("SELECT julianday(?)", (CENSUS,)).fetchone()[0]
    for f in decisions(conn):
        day, cut, start = f['match_date'], f['decision'], f['start_time_utc']
        rows = Counter()
        rows['matches'] += 1
        fields = fatigue.forecast_fields(conn, f, f['name'], f['level'], day, cut, start)
        rows.update(k for k, v in fields.items() if v is not None)
        station = fatigue.public_station(conn, f['tournament_id'], cut)
        tier = fatigue.fixture_tier(f['name'], f['level'])
        when = conn.execute("SELECT julianday(?)", (cut,)).fetchone()[0]
        for side in ('player_a_id','player_b_id'):
            history = fatigue.generations(conn, f[side], day, end)
            other = [(r, fatigue.station_relation(r, day, station, tier)) for r in history
                     if r['retired'] is None or r['retired'] >= end]
            eligible = [(r, relation) for r, relation in other if relation is not False]
            if not eligible:
                continue
            latest = max(r['match_date'] for r, _ in eligible)
            previous = [r for r, relation in eligible if r['match_date'] == latest and relation]
            if (any(relation is None and r['match_date'] == latest for r, relation in eligible)
                    or len({r['tournament_external_id'] for r in previous}) != 1):
                rows['unresolved_sides'] += 1
                continue
            rows['previous_sides'] += 1
            edition = previous[0]['tournament_external_id']
            if any(r['tournament_external_id'] == edition and r['seen'] < when
                   and (r['retired'] is None or r['retired'] >= when) for r in history):
                rows['visible_sides'] += 1
        counts[f['tier']].update(rows)
        by_tour[(f['tour'] or 'UNKNOWN') + '/' + f['tier']].update(rows)
    return dict(delay=delays(conn), forecast=counts, by_tour=by_tour)


# Independently sealed I476 "after" table. Never substitute the pre-repair table.
I476_AFTER = 'be8af89fc2b245887f7c8c119bf04f0025b2bbc113abf57af3a7d5c0d7cb2703'
PHASE2 = (
    '77a52a0d208e05cea3341e8b980d29efd4d794524a8febcda66b96f84f3452e3',
    'a97e90b6b9cb372de88202b5602a243b6a6557d7251e7732ef51e98805dad8e9',
    'a2b1ce1132a0b636d74a19a0d00eab08bc32a6a73ee3fcdf111a9a042753bae8',
)

def research(conn, a, b, day, station):
    import build_extra_table as original
    return fatigue.difference(*(fatigue.facts(original.fetch_player_rows(conn, p, station, day)[1], day)
                                for p in (a, b)))


def archived_check(conn, folder):
    """Compare saved values (not just two functions) at each chunk's endpoints."""
    import build_extra_table as original
    result = []
    files = sorted(folder.glob('tennis_ext.*.csv'))
    if tuple(hashlib.sha256(p.read_bytes()).hexdigest() for p in files) != PHASE2:
        raise ValueError('unrecognized phase-2 dev files')
    for path in files:
        with path.open() as stream:
            reader = csv.DictReader(stream)
            first = last = next(reader)
            for last in reader:
                pass
        for r in (first, last):
            a, b = original.find_pair(conn, int(r['match_id']))
            if a['match_date'] != r['date'] or b['tour'] != r['tour']:
                raise ValueError('archive fixture changed')
            got = research(conn, a['player_id'], b['player_id'], r['date'], a['tournament_external_id'])
            mismatch = [k for k in got if not equal(float(r[k]) if r[k] else None, got[k])]
            result.append(dict(id=r['match_id'], date=r['date'], mismatch=mismatch))
    return result


def equal(a, b):
    return a == b or (a is not None and b is not None and abs(a-b) <= 1e-9)


def dev_targets(table):
    if hashlib.sha256(table.read_bytes()).hexdigest() != I476_AFTER:
        raise ValueError('expected I476 post-repair dev table')
    pairs = defaultdict(list)
    with table.open() as stream:
        for r in csv.DictReader(stream):
            if r['date'] > DEV_END:
                raise ValueError('outside registered dev')
            key = tuple(sorted((int(r['subject_id']), int(r['other_id']))))
            pairs[key].append(r)
    return pairs


def same_edition(conn, r, f):
    """Research-side matching only. Never pass retrospective edition identity into live inputs."""
    if not f['name'] or is_doubles_competition(f['name']):
        return None
    target = conn.execute("""
        SELECT h.player_id,h.opponent_id,h.tour,h.source_provider,h.tournament_external_id,h.round,t.name
        FROM player_match_history h JOIN tournaments t ON t.source_provider=h.source_provider
        AND t.external_id=h.tournament_external_id WHERE h.id=? AND h.history_status='ACTIVE'
    """, (r['match_id'],)).fetchone()
    if (not target or {target['player_id'], target['opponent_id']} != {int(r['subject_id']), int(r['other_id'])}
            or target['tour'] != r['tour'] or f['tour'] not in (r['tour'], 'UNKNOWN')):
        return None
    rounds = {normalise_round(f['round']), normalise_round(target['round'])}
    if len(rounds) > 1 and 'UNKNOWN' not in rounds:
        return None
    if f['tier'] != tier_of(None, r['tier']):
        return None
    if f['tier'] == 'CHALLENGER':
        location = _challenger_location(target['name'])
        exact = bool(location) and location == _challenger_location(f['name'])
    else:
        exact = _tournament_alias_agrees({'tourney_name': target['name']},
                                         dict(tournament_name=f['name'], tour=r['tour'], match_date=f['match_date']))
    return (target['source_provider'], target['tournament_external_id']) if exact else None


def aligned(conn, table, since=SINCE):
    targets = dev_targets(table)
    groups = defaultdict(list)
    for f in decisions(conn, since=since, until='2026-12-01'):
        if f['match_date'] > DEV_END:
            continue
        a, b = f['player_a_id'], f['player_b_id']
        possible = [r for r in targets[tuple(sorted((a, b)))] if _in_tournament_window(r['date'], {f['match_date']})]
        matches = [(r, station) for r in possible if (station := same_edition(conn, r, f))]
        if len(matches) == 1:
            r, station = matches[0]
            groups[r['match_id']].append((r, station, f))
    # Ambiguous fixture version or two published IDs for one research row.
    for items in groups.values():
        if len(items) == 1:
            yield items[0]


def oriented_live(conn, r, f):
    inputs = ml_alone.with_fatigue(conn, {}, f, f['name'], f['level'], f['match_date'],
                                   f['decision'], f['start_time_utc'])
    if 'fatigue_error' in inputs or inputs.get('fatigue_as_of') != f['decision']:
        raise ValueError(inputs.get('fatigue_error', 'fatigue collection disabled'))
    fields = {k: inputs[k] for k in fatigue.COLUMNS}
    if (int(r['subject_id']), int(r['other_id'])) == (f['player_a_id'], f['player_b_id']):
        return fields
    if (int(r['subject_id']), int(r['other_id'])) != (f['player_b_id'], f['player_a_id']):
        raise ValueError('forecast and dev sides disagree')
    return {k: -v if v is not None else None for k, v in fields.items()}


def comparison(conn, r, station, f):
    a, b = int(r['subject_id']), int(r['other_id'])
    day, cut, start = f['match_date'], f['decision'], f['start_time_utc']
    ref = research(conn, a, b, r['date'], station[1])
    dated = research(conn, a, b, day, station[1]) if day != r['date'] else ref
    observed = fatigue.for_fixture(conn, a, b, day, cut, start, station=station)
    live = oriented_live(conn, r, f)
    reasons = {}
    for k in fatigue.COLUMNS:
        if not equal(ref[k], live[k]):
            reasons[k] = [label for label, x, y in (
                ('fixture_day', ref, dated), ('first_visibility_or_version', dated, observed),
                ('unproven_edition', observed, live)) if not equal(x[k], y[k])]
    return dict(match_id=int(r['match_id']), prediction_id=f['prediction_id'], fixture_id=f['id'],
                subject_id=a, other_id=b, date=r['date'], fixture_day=day, decision=cut, start=start,
                research=ref, live=live, differences=reasons)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--db', type=Path, default=DB)
    ap.add_argument('--phase2', type=Path, help='verify saved original columns')
    ap.add_argument('--i476', type=Path, help='pair actual dev forecasts to the sealed post-repair table')
    ap.add_argument('--limit', type=int, help='small wiring sample in original forecast order')
    args = ap.parse_args()
    os.environ[ml_alone.FATIGUE_SWITCH] = '1'  # this offline process only
    sys.path.insert(0, str(HERE.parent / 'tennis_factors_20261228'))
    with closing(readonly(args.db)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute('BEGIN')
        if args.phase2:
            print(json.dumps(archived_check(conn, args.phase2)))
        if args.i476:
            import itertools
            for r, station, f in itertools.islice(aligned(conn, args.i476), args.limit):
                print(json.dumps(comparison(conn, r, station, f)))
        if not args.i476 and not args.phase2:
            print(json.dumps(audit(conn), indent=1))


if __name__ == '__main__':
    main()
