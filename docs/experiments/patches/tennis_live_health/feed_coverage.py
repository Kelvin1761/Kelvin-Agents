"""Public fixture-label and bounded composite-cache coverage, 17–19 Dec Sydney.

Aggregate only; no participant names, prices, stakes, prediction or raw bodies
are returned. Cached IDs and labels are not independent event attestation.
"""
from collections import Counter
from pathlib import Path
import json
import re
import sqlite3
import sys
import time

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / '.agents/skills'))
from shared_wong_choi.learning_split import _tennis_db
START, END = '2026-12-17','2026-12-19'
UTC_START, UTC_END = '2026-12-16T13:00:00Z','2026-12-19T13:00:00Z'


def label(title):
    if not isinstance(title, str):
        return 'unknown'
    upper = title.strip().upper()
    return 'ITF_label' if upper.startswith('ITF ') else 'UTR_label' if upper.startswith('UTR ') else 'other_or_unknown'


def public_title(title):
    """Allow only conventionally formatted competition titles, never names."""
    if isinstance(title,str) and re.fullmatch(r'(?:ITF [MW]\d{2,3}|UTR (?:Men|Women)) [A-Za-z0-9 .\-]{1,80}',title):
        return title
    return None


def inspect(db=None):
    c=sqlite3.connect(Path(db if db is not None else _tennis_db()).resolve().as_uri()+'?mode=ro',uri=True,timeout=1)
    c.row_factory=sqlite3.Row
    c.execute('PRAGMA query_only=ON');c.execute('PRAGMA trusted_schema=OFF')
    end=time.monotonic()+15
    c.set_progress_handler(lambda:int(time.monotonic()>end),10000)
    try:
        pending='''WITH p AS (SELECT match_date,match_id FROM prop_tracker p
            WHERE match_date BETWEEN ? AND ? AND result_status='PENDING'
              AND NOT EXISTS(SELECT 1 FROM match_results r WHERE r.match_id=p.match_id AND r.winner_player_id IS NOT NULL)
            GROUP BY match_date,match_id) '''
        groups=c.execute(pending+'''SELECT p.match_date,m.tour,m.fixture_status,m.source_provider,t.source_provider tournament_provider,
                 t.name title,COUNT(*) n,
                 SUM(CASE WHEN m.market_event_id IS NOT NULL AND TRIM(m.market_event_id)<>'' THEN 1 ELSE 0 END) event_id_present,
                 SUM(CASE WHEN t.external_id IS NOT NULL AND TRIM(t.external_id)<>'' THEN 1 ELSE 0 END) tournament_id_present
            FROM p LEFT JOIN matches m ON m.id=p.match_id LEFT JOIN tournaments t ON t.id=m.tournament_id
            GROUP BY 1,2,3,4,5,6 ORDER BY 1,2,3,4,5,6 LIMIT 1001''',(START,END)).fetchall()
        if len(groups)>1000: raise ValueError('group limit exceeded')
        counts=Counter(); titles=Counter(); identity=Counter()
        for row in groups:
            day=row['match_date']; kind=label(row['title']); tour=row['tour'] if row['tour'] in ('ATP','WTA') else 'UNKNOWN'
            status=row['fixture_status'] if row['fixture_status'] in ('ACTIVE','NOT_LISTED','DISPUTED','SUPERSEDED') else 'OTHER_OR_MISSING'
            source=row['source_provider'] if row['source_provider'] in ('sportsbet','composite') else 'other_or_missing'
            counts[(day,kind,tour,status,source)] += row['n']
            identity[(day,kind,'event_id_present')] += row['event_id_present'] or 0
            identity[(day,kind,'tournament_id_present')] += row['tournament_id_present'] or 0
            identity[(day,kind,'sportsbet_tournament_provider')] += row['n'] if row['tournament_provider']=='sportsbet' else 0
            title=public_title(row['title'])
            if title: titles[(day,title)] += row['n']
        raw=c.execute('''SELECT id,fetched_at,length(CAST(response_json AS BLOB)) bytes,
                CASE WHEN length(CAST(response_json AS BLOB))<=1000000 THEN json_valid(response_json) ELSE 0 END valid
            FROM raw_api_responses WHERE provider_name='composite' AND entity_type='match_history'
              AND julianday(fetched_at)>=julianday(?) AND julianday(fetched_at)<julianday(?)
              AND julianday(created_at)>=julianday(?) AND julianday(created_at)<julianday(?) AND status_code=200
            ORDER BY fetched_at DESC,id DESC LIMIT 1''',(UTC_START,UTC_END,UTC_START,UTC_END)).fetchone()
        cache={'status':'missing'}
        if raw:
            cache={'status':'unavailable_or_oversize','fetched_at':raw['fetched_at'],'bytes':raw['bytes']}
            if raw['valid'] and 0<raw['bytes']<=1_000_000:
                kind,nrows=c.execute('SELECT json_type(response_json),json_array_length(response_json) FROM raw_api_responses WHERE id=?',(raw['id'],)).fetchone()
                if kind != 'array' or nrows is None or nrows>5000: raise ValueError('raw row budget')
                # Extract only provider IDs/tour/date, never names, scores or body.
                sql='''WITH x AS (SELECT json_extract(j.value,'$.match_date') day,json_extract(j.value,'$.tour') tour,
                    json_extract(j.value,'$.player_id') pid,json_extract(j.value,'$.opponent_id') oid,
                    json_extract(j.value,'$.tournament_id') tid FROM raw_api_responses r,json_each(r.response_json) j
                    WHERE r.id=? AND json_extract(j.value,'$.match_date') BETWEEN ? AND ?)
                    SELECT x.day,x.tour,COUNT(*) n,SUM(p1.internal_entity_id IS NOT NULL) player_map,
                    SUM(p2.internal_entity_id IS NOT NULL) opponent_map,SUM(t.internal_entity_id IS NOT NULL) tournament_map
                    FROM x LEFT JOIN provider_entities p1 ON p1.provider_name='composite' AND p1.entity_type='player' AND p1.provider_entity_id=CAST(x.pid AS TEXT)
                    LEFT JOIN provider_entities p2 ON p2.provider_name='composite' AND p2.entity_type='player' AND p2.provider_entity_id=CAST(x.oid AS TEXT)
                    LEFT JOIN provider_entities t ON t.provider_name='composite' AND t.entity_type='tournament' AND t.provider_entity_id=CAST(x.tid AS TEXT)
                    GROUP BY 1,2 ORDER BY 1,2 LIMIT 101'''
                mapped=c.execute(sql,(raw['id'],START,END)).fetchall()
                if len(mapped)>100: raise ValueError('raw group budget')
                cache={'status':'inspected','fetched_at':raw['fetched_at'],'bytes':raw['bytes'],
                       'projected_rows':[dict(r) for r in mapped]}
                near='''WITH x AS (SELECT json_extract(j.value,'$.match_date') day,json_extract(j.value,'$.tour') tour,
                    json_extract(j.value,'$.player_id') pid,json_extract(j.value,'$.opponent_id') oid,json_extract(j.value,'$.tournament_id') tid
                    FROM raw_api_responses r,json_each(r.response_json) j WHERE r.id=? AND json_extract(j.value,'$.match_date') BETWEEN ? AND ?),
                    p AS (SELECT match_date,match_id FROM prop_tracker p WHERE match_date BETWEEN ? AND ? AND result_status='PENDING'
                        AND NOT EXISTS(SELECT 1 FROM match_results r WHERE r.match_id=p.match_id AND r.winner_player_id IS NOT NULL) GROUP BY 1,2)
                    SELECT x.day,COUNT(DISTINCT p.match_id) n FROM x
                    JOIN provider_entities p1 ON p1.provider_name='composite' AND p1.entity_type='player' AND p1.provider_entity_id=CAST(x.pid AS TEXT)
                    JOIN provider_entities p2 ON p2.provider_name='composite' AND p2.entity_type='player' AND p2.provider_entity_id=CAST(x.oid AS TEXT)
                    JOIN provider_entities t ON t.provider_name='composite' AND t.entity_type='tournament' AND t.provider_entity_id=CAST(x.tid AS TEXT)
                    JOIN p ON p.match_date=x.day JOIN matches m ON m.id=p.match_id AND m.tour=x.tour AND m.tournament_id=t.internal_entity_id
                    AND ((m.player_a_id=p1.internal_entity_id AND m.player_b_id=p2.internal_entity_id)
                      OR (m.player_a_id=p2.internal_entity_id AND m.player_b_id=p1.internal_entity_id)) GROUP BY x.day'''
                cache['same_day_pair_and_tournament_near_candidates']=[dict(r) for r in c.execute(near,(raw['id'],START,END,START,END))]
                # Bounded join keys only, never names, scores or a per-player output.
                projected=c.execute('''WITH x AS (SELECT json_extract(j.value,'$.match_date') day,
                    json_extract(j.value,'$.tour') tour,json_extract(j.value,'$.player_id') pid,
                    json_extract(j.value,'$.opponent_id') oid,json_extract(j.value,'$.tournament_id') tid
                    FROM raw_api_responses r,json_each(r.response_json) j
                    WHERE r.id=? AND json_extract(j.value,'$.match_date') BETWEEN ? AND ?)
                    SELECT x.day,x.tour,x.tid,p1.internal_entity_id p1,p2.internal_entity_id p2 FROM x
                    LEFT JOIN provider_entities p1 ON p1.provider_name='composite' AND p1.entity_type='player' AND p1.provider_entity_id=CAST(x.pid AS TEXT)
                    LEFT JOIN provider_entities p2 ON p2.provider_name='composite' AND p2.entity_type='player' AND p2.provider_entity_id=CAST(x.oid AS TEXT)
                    LIMIT 5001''',(raw['id'],START,END)).fetchall()
                hist=c.execute('''SELECT match_date,tour,tournament_external_id,player_id,opponent_id
                    FROM player_match_history WHERE match_date BETWEEN ? AND ?
                    AND source_provider='composite' AND history_status='ACTIVE' LIMIT 5001''',(START,END)).fetchall()
                if len(projected)>5000 or len(hist)>5000: raise ValueError('projection row budget')
                keys={(h['match_date'],h['tour'],str(h['tournament_external_id']),h['player_id'],h['opponent_id']) for h in hist}
                linked=Counter()
                for r in projected:
                    if r['p1'] is None or r['p2'] is None or r['tid'] is None:
                        linked[(r['day'],'unmapped')] += 1
                    elif (r['day'],r['tour'],str(r['tid']),r['p1'],r['p2']) in keys:
                        linked[(r['day'],'history_key_found')] += 1
                    else:
                        linked[(r['day'],'history_key_missing')] += 1
                cache['raw_to_active_history_key_counts']=[{'day':k[0],'status':k[1],'rows':n} for k,n in sorted(linked.items())]
        itf_utr=c.execute('''SELECT COUNT(*) FROM raw_api_responses
            WHERE julianday(fetched_at)>=julianday(?) AND julianday(fetched_at)<julianday(?)
            AND (LOWER(provider_name) LIKE '%itf%' OR LOWER(provider_name) LIKE '%utr%'
              OR LOWER(endpoint) LIKE '%itftennis%' OR LOWER(endpoint) LIKE '%utrsports%')''',
            (UTC_START,UTC_END)).fetchone()[0]
        return {'scope':'Sydney 17–19 Dec 2026; current metadata; no winner-result pending cohort',
            'groups':[{'day':k[0],'provider_title_label':k[1],'current_tour':k[2],'status':k[3],'provider':k[4],'matches':n} for k,n in sorted(counts.items())],
            'identity_coverage':[{'day':k[0],'provider_title_label':k[1],'metric':k[2],'matches':n} for k,n in sorted(identity.items())],
            'public_tournament_titles':[{'day':k[0],'title':k[1],'matches':n} for k,n in sorted(titles.items())],
            'latest_composite_history_cache':cache,'itf_utr_named_provider_or_host_fetches':itf_utr,
            'exact_event_match_verified':False,
            'limitations':['provider_labels_not_official_classification','provider_ids_not_cross_source_identity',
              'cache_is_not_complete_feed','near_candidate_is_not_identity_proof','current_data_not_historical_attestation']}
    finally: c.close()


if __name__ == '__main__':
    print(json.dumps(inspect(),sort_keys=True,indent=2))
