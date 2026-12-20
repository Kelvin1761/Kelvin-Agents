"""Offline dev-only serve/game consistency diagnostic; never changes a model.

SvGms is assumed to mean ordinary service games played; tiebreaks are excluded.
Unknown formats, scores, and stats are insufficient, not successes. Aggregate
arithmetic cannot independently validate source semantics, identities or time.
"""
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
import json
import re
import sqlite3
import sys
import time

ROOT = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(ROOT / '.agents/skills'), str(ROOT / 'tennis-wong-choi/src')]
sys.path.insert(0, str(ROOT / 'docs/experiments/patches/tennis_retained_source'))
from retained_source import raw_json
from shared_wong_choi.learning_split import read_split
from shared_wong_choi.research_tennis_source import _time
from tennis_wc.sources.ingest_sackmann import _metrics
from tennis_wc.model.history import clean_history_row

DB = Path('/Users/imac/Antigravity-repo/tennis-wong-choi/tennis_wc.db')
CONTROL = Path.home() / 'WongChoiData/WongChoiControl'
PIN = '67fdb5158f8aa9667f3884d9093ab339f2f8d60d8c34649cff1f078faccc769c'
CUTOFF = '2026-12-01T00:00:00+00:00'
SET = re.compile(r'^(\d+)[-:](\d+)(?:\((\d+)\))?$')
FIELDS = ('w_SvGms', 'l_SvGms', 'w_bpFaced', 'w_bpSaved', 'l_bpFaced', 'l_bpSaved')


def parse_score(score, best_of):
    if not isinstance(score, str) or str(best_of) not in ('3', '5'):
        return None
    tokens = score.strip().split()
    if not 1 <= len(tokens) <= int(best_of):
        return None
    sets = []
    wins = [0, 0]
    target = int(best_of) // 2 + 1
    for token in tokens:
        match = SET.fullmatch(token)
        if not match or max(wins) >= target:
            return None
        a, b = int(match[1]), int(match[2])
        high, low = max(a, b), min(a, b)
        if not ((high == 6 and 0 <= low <= 4) or (high == 7 and low in (5, 6))):
            return None
        if match[3] is not None and (high, low) != (7, 6):
            return None
        wins[0 if a > b else 1] += 1
        sets.append((a, b))
    if wins[0] != target or wins[1] >= target:
        return None
    return sets


def _number(value):
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return None
    if not re.fullmatch(r'\d+', str(value).strip()):
        return None
    return int(str(value).strip())


def diagnose(row):
    sets = parse_score(row.get('score'), row.get('best_of'))
    if not sets:
        return 'insufficient_score_or_format'
    values = {k: _number(row.get(k)) for k in FIELDS}
    if any(v is None for v in values.values()):
        return 'insufficient_stats'
    ws, ls, wf, wb, lf, lb = (values[k] for k in FIELDS)
    if wb > wf or lb > lf or wf - wb > ws or lf - lb > ls:
        return 'conflict_breakpoint_arithmetic'
    ordinary = [a + b - int(max(a, b) == 7 and min(a, b) == 6) for a, b in sets]
    possible = {0}
    for n in ordinary:
        possible = {x + side for x in possible for side in (n // 2, (n + 1) // 2)}
    if ws + ls != sum(ordinary) or ws not in possible or ls != sum(ordinary) - ws:
        return 'conflict_service_game_count'
    tie_won = sum(a == 7 and b == 6 for a, b in sets)
    wgames = sum(a for a, _ in sets)
    if ws - (wf - wb) + (lf - lb) + tie_won != wgames:
        return 'conflict_score_break_conservation'
    return 'consistent_under_assumptions'



def analyze_rows(rows, captured):
    """Counts overlap in detail and cross-tabs; diagnoses stay mutually exclusive."""
    captured_date = _time(captured).date()
    counts, detail = Counter(), Counter()
    hold_cross = defaultdict(Counter)
    ids = Counter()
    for row in rows:
        day = row.get('tourney_date')
        try:
            parsed = datetime.strptime(day, '%Y%m%d').date()
            if parsed.strftime('%Y%m%d') != day:
                raise ValueError()
        except (ValueError, TypeError):
            counts['insufficient_invalid_date'] += 1
            continue
        if parsed > captured_date:
            counts['insufficient_future_date_key'] += 1
            continue
        tid, num = row.get('tourney_id'), row.get('match_num')
        if tid not in (None, '') and num not in (None, ''):
            ids[(str(tid), str(num))] += 1
        else:
            detail['missing_event_key'] += 1
        status = diagnose(row)
        counts[status] += 1
        try:
            usable = [clean_history_row(_metrics(row, side, other))['hold_rate'] is not None
                      for side, other in (('w', 'l'), ('l', 'w'))]
        except (ValueError, TypeError, OverflowError):
            usable = [False, False]
        hold = 'both' if all(usable) else 'one' if any(usable) else 'neither'
        hold_cross[hold][status] += 1
        if not status.startswith('conflict_'):
            continue
        sets = parse_score(row.get('score'), row.get('best_of'))
        if not sets:
            continue
        tie_count = sum({a,b} == {6,7} for a,b in sets)
        detail[status + ('_with_tiebreak' if tie_count else '_without_tiebreak')] += 1
        ws, ls, wf, wb, lf, lb = (_number(row.get(k)) for k in FIELDS)
        if status == 'conflict_service_game_count':
            expected = sum(x + y - int({x,y} == {6,7}) for x,y in sets)
            delta = ws + ls - expected
            label = 'equal_total_wrong_split' if delta == 0 else 'excess' if delta > 0 else 'deficit'
            detail['service_game_total_' + label] += 1
            if tie_count and delta == tie_count:
                detail['service_game_excess_equals_tiebreaks'] += 1
        elif status == 'conflict_score_break_conservation':
            predicted = ws - (wf-wb) + (lf-lb) + sum(x == 7 and y == 6 for x,y in sets)
            delta = predicted - sum(x for x,_ in sets)
            detail['conservation_' + ('over' if delta > 0 else 'under')] += 1
            reverse_expected = sum(y for _,y in sets)
            reverse_predicted = ws - (wf-wb) + (lf-lb) + sum(y == 7 and x == 6 for x,y in sets)
            if reverse_predicted == reverse_expected:
                detail['hypothetical_score_side_reversal_fits'] += 1
    detail['duplicate_event_key_groups'] = sum(n > 1 for n in ids.values())
    detail['duplicate_event_key_rows'] = sum(n for n in ids.values() if n > 1)
    return {'counts': dict(sorted(counts.items())), 'conflict_detail': dict(sorted(detail.items())),
            'original_hold_usability_by_diagnosis': {k: dict(sorted(v.items())) for k,v in sorted(hold_cross.items())}}

def audit(control=CONTROL, db=DB):
    split = read_split(control, 'tennis')
    if (split.get('keys_sha256') != PIN or len(split.get('keys', [])) != 216
            or split.get('source_summary', {}).get('settlement_cutoff') != CUTOFF):
        raise ValueError('unexpected dev split')
    conn = sqlite3.connect(Path(db).resolve().as_uri() + '?mode=ro', uri=True, timeout=1)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA query_only=ON')
    conn.execute('PRAGMA trusted_schema=OFF')
    end = time.monotonic() + 30
    conn.set_progress_handler(lambda: int(time.monotonic() > end), 10000)
    try:
        fields = ('tourney_date','tourney_id','match_num','score','best_of',*FIELDS)
        projection = ','.join("json_extract(j.value, '$." + f + "') AS " + f for f in fields)
        reports = {}
        total_counts = Counter()
        total_bytes = 0
        all_keys = Counter()
        calendar_counts, calendar_detail = defaultdict(Counter), defaultdict(Counter)
        for year in range(2020, 2027):
            raw = conn.execute("""SELECT id, fetched_at, created_at, status_code,
                       CASE WHEN length(CAST(response_json AS BLOB)) <= 4000000 THEN response_json ELSE NULL END body
                  FROM raw_api_responses WHERE provider_name=? AND entity_type=? AND entity_external_id=?
                  AND julianday(fetched_at)<julianday(?) AND julianday(created_at)<julianday(?)
                  ORDER BY fetched_at DESC,id DESC LIMIT 1""",
                  ('jeff_sackmann', 'match_history', f'WTA-{year}', CUTOFF, CUTOFF)).fetchone()
            if (not raw or raw['status_code'] != 200
                    or _time(raw['fetched_at']) >= _time(CUTOFF) or _time(raw['created_at']) >= _time(CUTOFF)):
                reports[str(year)] = {'status': 'raw_missing_invalid_or_oversize'}
                continue
            body, nbytes, valid = raw_json(conn, raw['id'], raw['body'], 4_000_000)
            if not valid or not nbytes:
                reports[str(year)] = {'status': 'raw_missing_invalid_or_oversize'}
                continue
            total_bytes += nbytes
            if total_bytes > 20_000_000:
                raise ValueError('total byte limit')
            excluded = conn.execute("SELECT COUNT(*) FROM json_each(?) j WHERE (json_extract(j.value,'$.tourney_date') IS NULL OR json_extract(j.value,'$.tourney_date') < ? OR json_extract(j.value,'$.tourney_date') >= ?)", (body, '20200101', '20261201')).fetchone()[0]
            rows = conn.execute('SELECT ' + projection + " FROM json_each(?) j WHERE json_extract(j.value,'$.tourney_date') >= ? AND json_extract(j.value,'$.tourney_date') < ? LIMIT 10001", (body, '20200101', '20261201')).fetchall()
            if len(rows) > 10000:
                raise ValueError('row limit')
            records = [dict(row) for row in rows]
            all_keys.update((str(r['tourney_id']), str(r['match_num'])) for r in records
                            if r.get('tourney_id') not in (None, '') and r.get('match_num') not in (None, ''))
            breakdown = analyze_rows(records, raw['fetched_at'])
            total_counts.update(breakdown['counts'])
            for calendar in range(2020, 2027):
                batch = [r for r in records if str(r.get('tourney_date') or '')[:4] == str(calendar)]
                if batch:
                    part = analyze_rows(batch, raw['fetched_at'])
                    calendar_counts[str(calendar)].update(part['counts'])
                    calendar_detail[str(calendar)].update({k:v for k,v in part['conflict_detail'].items() if not k.startswith('duplicate_event_key')})
            reports[str(year)] = {'status': 'inspected', 'raw_fetched_at': raw['fetched_at'],
                                  'raw_bytes': nbytes, 'rows': len(rows), 'excluded_date_key': excluded,
                                  **breakdown}
        return {'cutoff': CUTOFF, 'scope': 'latest pre-cutoff WTA 2020-2026 cached season responses; dev only',
                'raw_bytes': total_bytes, 'years': reports, 'counts': dict(sorted(total_counts.items())),
                'calendar_years': {k: {'rows': sum(v.values()), 'counts': dict(sorted(v.items())),
                                       'conflict_detail': dict(sorted(calendar_detail[k].items()))}
                                   for k,v in sorted(calendar_counts.items())},
                'all_files_duplicate_key_groups': sum(n > 1 for n in all_keys.values()),
                'all_files_duplicate_key_rows': sum(n for n in all_keys.values() if n > 1),
                'repair_authorized': False,
                'limitations': ['source_semantics_unconfirmed', 'no_identity_attestation',
                  'mutable_cache_not_independent_timestamp', 'not_a_full_dev_census',
                  'set_server_order_relaxed', 'same_day_event_time_unverified']}
    finally:
        conn.close()


if __name__ == '__main__':
    print(json.dumps(audit(), sort_keys=True, indent=2))
