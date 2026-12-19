"""Read-only pre-cutoff WTA legacy data integrity census; never reads raw bodies."""
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
import importlib.util
import json
import math
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / '.agents/skills'))
from shared_wong_choi.learning_split import _tennis_db

spec = importlib.util.spec_from_file_location('legacy_serve_qa', ROOT / 'docs/experiments/patches/tennis_serve_qa/audit.py')
qa = importlib.util.module_from_spec(spec)
spec.loader.exec_module(qa)

CUTOFF = '2026-12-01T00:00:00Z'
QUERY = '''SELECT s.tournament_id,s.year,s.wta_match_id,s.side,s.wta_player_id,s.opponent_wta_id,
 s.player_id,s.opponent_id,s.match_date,s.won,s.score,s.stats_status,s.source_provider,
 s.ace_count,s.double_fault_count,s.serve_points,s.first_serves_in,s.first_serve_points_won,
 s.second_serve_points_won,s.service_games_played,s.break_points_saved,s.break_points_faced,
 s.break_points_converted,s.break_points_chances,s.raw_response_id,s.fetched_at,
 r.id AS raw_id,r.provider_name AS raw_provider,r.entity_type AS raw_type,r.status_code AS raw_status,
 r.fetched_at AS raw_fetched_at,r.created_at AS raw_created_at
 FROM wta_match_stats s LEFT JOIN raw_api_responses r ON r.id=s.raw_response_id
 AND julianday(r.fetched_at)<julianday(?) AND julianday(r.created_at)<julianday(?)
 WHERE date(s.match_date)<date(?) AND julianday(s.fetched_at)<julianday(?)
 AND s.source_provider=?'''


def _number(value):
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0 or value != int(value):
        return None
    return int(value)


def _reverse(score):
    sets = qa.parse_score(score, 3)
    if sets:
        return score
    if not isinstance(score, str):
        return None
    tokens = score.split()
    flipped = []
    for token in tokens:
        match = qa.SET.fullmatch(token)
        if not match:
            return None
        suffix = '(' + match[3] + ')' if match[3] is not None else ''
        flipped.append(match[2] + '-' + match[1] + suffix)
    return ' '.join(flipped) if qa.parse_score(' '.join(flipped), 3) else None


def examine(rows):
    statuses = Counter(r['stats_status'] or 'missing' for r in rows)
    groups, counts = defaultdict(list), Counter()
    fields = ('ace_count','double_fault_count','serve_points','first_serves_in','first_serve_points_won',
              'second_serve_points_won','service_games_played','break_points_saved','break_points_faced',
              'break_points_converted','break_points_chances')
    completeness = Counter()
    for r in rows:
        if r['stats_status'] != 'OK':
            continue
        for field in fields:
            completeness[field] += _number(r.get(field)) is not None
        raw_ok = (r.get('raw_id') is not None and r.get('raw_provider') == 'wta_official_stats'
                  and r.get('raw_type') == 'wta_match_stats' and r.get('raw_status') == 200)
        counts['raw_metadata_ok_sides'] += raw_ok
        counts['match_date_has_time_sides'] += len(str(r['match_date'])) > 10
        counts['fetch_same_calendar_day_sides'] += str(r['fetched_at'])[:10] == str(r['match_date'])[:10]
        counts['fetch_later_calendar_day_sides'] += str(r['fetched_at'])[:10] > str(r['match_date'])[:10]
        counts['raw_fetch_same_instant_sides'] += bool(r.get('raw_fetched_at') and
            qa._time(r['raw_fetched_at']) == qa._time(r['fetched_at']))
        sp, first, first_won, second_won, df, aces = (_number(r.get(k)) for k in
            ('serve_points', 'first_serves_in', 'first_serve_points_won', 'second_serve_points_won', 'double_fault_count', 'ace_count'))
        if all(v is not None for v in (sp, first, first_won, second_won, df, aces)):
            counts['service_point_counts_available_sides'] += 1
            if first <= sp and first_won <= first and second_won + df <= sp - first and aces <= first_won + second_won:
                counts['service_point_bounds_consistent_sides'] += 1
        counts['has_raw_id_sides'] += bool(r['raw_response_id'])
        key = (r['tournament_id'], r['year'], r['wta_match_id'])
        if not all(x is not None and str(x).strip() for x in key):
            counts['missing_match_key_sides'] += 1
        else:
            groups[key].append(r)
    diagnosis, issues = Counter(), Counter()
    for pair in groups.values():
        if len(pair) != 2 or {p['side'] for p in pair} != {'A','B'}:
            issues['missing_or_duplicate_side'] += 1
            continue
        a, b = pair
        if {a['won'], b['won']} != {0, 1}:
            issues['winner_missing_or_conflicting'] += 1
            continue
        if (not a['wta_player_id'] or not b['wta_player_id']
                or a['wta_player_id'] != b['opponent_wta_id'] or b['wta_player_id'] != a['opponent_wta_id']
                or a['wta_player_id'] == b['wta_player_id']):
            issues['wta_identity_mismatch'] += 1
            continue
        if a['match_date'] != b['match_date'] or a['score'] != b['score']:
            issues['date_or_score_mismatch'] += 1
            continue
        if a['raw_response_id'] != b['raw_response_id']:
            issues['different_raw_response_id'] += 1
            continue
        counts['paired_matches'] += 1
        if all(p[key] is not None for p in (a, b) for key in ('player_id', 'opponent_id')):
            counts['internal_identity_all_present_matches'] += 1
            if a['opponent_id'] == b['player_id'] and b['opponent_id'] == a['player_id']:
                counts['internal_identity_crosschecked_matches'] += 1
            else:
                counts['internal_identity_conflict_matches'] += 1
        else:
            counts['internal_identity_incomplete_matches'] += 1
        winner, loser = (a, b) if a['won'] == 1 else (b, a)
        raw_score = winner['score']
        normalized = raw_score.replace(',', ' ') if isinstance(raw_score, str) else raw_score
        score = _reverse(normalized)
        if qa.parse_score(normalized, 3):
            counts['score_winner_first_parseable'] += 1
        elif score:
            counts['score_requires_reversal'] += 1
        mapped = {'score': score, 'best_of': 3}
        for prefix, side in (('w',winner),('l',loser)):
            for field, key in (('SvGms','service_games_played'),('bpFaced','break_points_faced'),('bpSaved','break_points_saved')):
                value = _number(side[key])
                mapped[prefix + '_' + field] = None if value is None else str(value)
        label = qa.diagnose(mapped)
        diagnosis[label] += 1
        if label == 'insufficient_score_or_format':
            text = str(raw_score or '').upper()
            if 'RET' in text or 'W/O' in text or 'WALKOVER' in text:
                counts['unparseable_retirement_or_walkover_matches'] += 1
            else:
                counts['unparseable_other_score_matches'] += 1
        if all(_number(p[k]) is not None for p in pair for k in ('break_points_chances','break_points_converted','break_points_faced','break_points_saved')):
            counts['both_return_break_fields_available'] += 1
            if all(_number(p['break_points_chances']) == _number(q['break_points_faced']) and
                   _number(p['break_points_converted']) == _number(q['break_points_faced']) - _number(q['break_points_saved'])
                   for p,q in ((a,b),(b,a))):
                counts['return_break_fields_crosschecked'] += 1
    return {'side_rows':len(rows), 'status_counts':dict(statuses), 'ok_sides':statuses['OK'],
            'ok_key_groups':len(groups), 'field_valid_nonnegative_integer_sides':dict(completeness),
            'counts':dict(counts), 'pair_exclusions':dict(issues), 'diagnosis':dict(diagnosis),
            'limits':['date-only match clock cannot establish exact match time or pre-quote availability',
                      'score orientation inferred from winner-first feasibility, not independently attested',
                      'service-game conservation assumes QA BO3 and excludes tiebreak games',
                      'aggregate arithmetic is not proof of actual games or source identity',
                      'backfilled timestamps are not original historical availability',
                      'raw API bodies not read; no model replay or deployment']}


def audit():
    uri = _tennis_db().resolve().as_uri() + '?mode=ro'
    connection = sqlite3.connect(uri, uri=True, timeout=1)
    connection.row_factory = sqlite3.Row
    connection.execute('PRAGMA query_only=ON')
    connection.execute('PRAGMA trusted_schema=OFF')
    try:
        data = connection.execute(QUERY, (CUTOFF,CUTOFF,CUTOFF,CUTOFF,'wta_official_stats')).fetchall()
        return examine([dict(row) for row in data])
    finally:
        connection.close()


if __name__ == '__main__':
    print(json.dumps(audit(), indent=2, sort_keys=True))
