"""Bounded, aggregate-only WTA serve lineage check as of the sealed dev cutoff.

Only dates, source metadata and serve-stat columns are projected; no result or
participant columns are selected. Active DB timestamps are not independent
historical attestations. Diagnostic only, never permission to modify a model.
"""
from collections import Counter
from datetime import datetime
from pathlib import Path
import json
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

CUTOFF = '2026-12-01T00:00:00+00:00'
PIN = '67fdb5158f8aa9667f3884d9093ab339f2f8d60d8c34649cff1f078faccc769c'
DB = Path('/Users/imac/Antigravity-repo/tennis-wong-choi/tennis_wc.db')
CONTROL = Path.home() / 'WongChoiData/WongChoiControl'
MAX_BYTES = 2_000_000
MAX_ROWS = 3000


def serve_counts(rows):
    """Apply actual parser and cleaning to a bounded projected raw sample."""
    counts = Counter()
    latest = None
    for row in rows:
        day = row['tourney_date']
        if not isinstance(day, str) or len(day) != 8 or not day.isdigit() or day >= '20261201':
            counts['invalid_or_out_of_scope_date'] += 1
            continue
        try:
            datetime.strptime(day, '%Y%m%d')
        except ValueError:
            counts['invalid_or_out_of_scope_date'] += 1
            continue
        counts['source_matches'] += 1
        latest = max(latest or day, day)
        if day > '20260518':
            counts['after_may18_matches'] += 1
        for side, other in (('w', 'l'), ('l', 'w')):
            necessary = [row.get(f'{side}_{field}') for field in ('SvGms', 'bpSaved', 'bpFaced')]
            if all(v not in (None, '') for v in necessary):
                counts['serve_input_triplets_present'] += 1
            metrics = clean_history_row(_metrics(row, side, other))
            if metrics['hold_rate'] is not None:
                counts['parser_usable_hold'] += 1
    return {'counts': dict(sorted(counts.items())), 'latest_tournament_date': latest}


def audit(control=CONTROL, db=DB):
    split = read_split(control, 'tennis')
    if (split.get('keys_sha256') != PIN or len(split.get('keys', [])) != 216
            or split.get('source_summary', {}).get('settlement_cutoff') != CUTOFF):
        raise ValueError('unexpected dev split')
    c = sqlite3.connect(Path(db).resolve().as_uri() + '?mode=ro', uri=True, timeout=1)
    c.row_factory = sqlite3.Row
    c.execute('PRAGMA query_only=ON')
    c.execute('PRAGMA trusted_schema=OFF')
    deadline = time.monotonic() + 12
    c.set_progress_handler(lambda: int(time.monotonic() > deadline), 10000)
    try:
        sources = c.execute('''SELECT provider_name, COUNT(*) n, MAX(fetched_at) latest_fetch
            FROM raw_api_responses WHERE entity_type='match_history'
              AND julianday(fetched_at) < julianday(?) AND julianday(created_at) < julianday(?)
            GROUP BY provider_name ORDER BY provider_name''', (CUTOFF, CUTOFF)).fetchall()
        raw = c.execute('''SELECT id, fetched_at, created_at, status_code,
              CASE WHEN length(CAST(response_json AS BLOB)) <= 2000000 THEN response_json ELSE NULL END body
            FROM raw_api_responses WHERE provider_name=? AND entity_type=? AND entity_external_id=?
              AND julianday(fetched_at) < julianday(?) AND julianday(created_at) < julianday(?)
            ORDER BY fetched_at DESC,id DESC LIMIT 1''',
            ('jeff_sackmann', 'match_history', 'WTA-2026', CUTOFF, CUTOFF)).fetchone()
        if raw is None or raw['status_code'] != 200:
            raise ValueError('raw response missing, invalid, or exceeds byte budget')
        if not (_time(raw['fetched_at']) < _time(CUTOFF) and _time(raw['created_at']) < _time(CUTOFF)):
            raise ValueError('unverifiable capture time')
        body, nbytes, valid = raw_json(c, raw['id'], raw['body'], MAX_BYTES)
        if not valid or not nbytes:
            raise ValueError('raw response missing, invalid, or exceeds byte budget')
        # SQL returns only date and serve inputs, never raw JSON, identities or outcomes.
        fields = ('w_SvGms','w_bpSaved','w_bpFaced','l_SvGms','l_bpSaved','l_bpFaced')
        projection = ','.join("json_extract(j.value, '$." + field + "') AS " + field for field in fields)
        rows = c.execute("SELECT json_extract(j.value, '$.tourney_date') AS tourney_date," + projection +
            " FROM json_each(?) j WHERE "
            "json_extract(j.value, '$.tourney_date') < ? LIMIT ?",
            (body, '20261201', MAX_ROWS + 1)).fetchall()
        if len(rows) > MAX_ROWS:
            raise ValueError('raw row budget exceeded')
        parsed = serve_counts([dict(row) for row in rows])
        history = c.execute('''SELECT source_provider, history_status, COUNT(*) n,
            MAX(match_date) latest_match,
            SUM(CASE WHEN typeof(hold_rate) IN ('integer','real') AND hold_rate BETWEEN 0 AND 1
                     THEN 1 ELSE 0 END) usable_hold,
            MAX(CASE WHEN typeof(hold_rate) IN ('integer','real') AND hold_rate BETWEEN 0 AND 1
                     THEN match_date END) latest_usable_hold
            FROM player_match_history WHERE tour='WTA' AND match_date>=? AND match_date<?
              AND julianday(created_at) < julianday(?)
            GROUP BY source_provider,history_status ORDER BY source_provider,history_status''',
            ('2026-05-19', '2026-12-01', CUTOFF)).fetchall()
        linked = c.execute("""SELECT history_status,COUNT(*) n,
            SUM(CASE WHEN typeof(hold_rate) IN ('integer','real') AND hold_rate BETWEEN 0 AND 1
                     THEN 1 ELSE 0 END) usable_hold
            FROM player_match_history WHERE tour='WTA' AND raw_response_id=? AND match_date<?
              AND julianday(created_at)<julianday(?) GROUP BY history_status ORDER BY history_status""",
            (raw['id'], '2026-12-01', CUTOFF)).fetchall()
        before = c.execute('''SELECT MAX(match_date) FROM player_match_history
            WHERE tour='WTA' AND source_provider='jeff_sackmann' AND history_status='ACTIVE'
              AND player_id<>opponent_id AND match_date<? AND julianday(created_at)<julianday(?)
              AND typeof(hold_rate) IN ('integer','real') AND hold_rate BETWEEN 0 AND 1''',
            ('2026-12-01', CUTOFF)).fetchone()[0]
        return {'cutoff': CUTOFF, 'raw_2026': {'fetched_at': raw['fetched_at'],
                    'bytes': nbytes, **parsed},
                'source_fetches': [dict(x) for x in sources],
                'wta_history_after_may18': [dict(x) for x in history],
                'history_referencing_cached_response': [dict(x) for x in linked],
                'latest_active_sackmann_usable_hold': before,
                'scope': 'local WTA-2026 cached response and pre-cutoff ingested WTA history',
                'blockers': ['cache_not_upstream_availability_proof', 'no_identity_linkage_audited',
                             'no_independent_capture_clock', 'other_raw_sources_not_inspected'],
                'repair_authorized': False}
    finally:
        c.close()


if __name__ == '__main__':
    print(json.dumps(audit(), sort_keys=True, indent=2))
