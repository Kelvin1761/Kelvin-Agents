"""Conservative dev-only score coverage from timestamped result observations.

This is a partial lower-bound inventory, not the full TennisExplorer history loader.
No raw body, unobserved current result, or post-cutoff row is used.
"""
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
import importlib.util
import json
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / 'tennis-wong-choi/src'))
from tennis_wc.model.serve import serve_return_profile

spec = importlib.util.spec_from_file_location('te_link_evaluate', ROOT / 'docs/experiments/patches/tennis_te_link/evaluate.py')
old = importlib.util.module_from_spec(spec)
spec.loader.exec_module(old)
CUTOFF = '2026-12-01T00:00:00Z'


def stamp(s):
    try:
        x = datetime.fromisoformat(s.replace('Z', '+00:00'))
        return x.astimezone(timezone.utc) if x.utcoffset() is not None else None
    except (TypeError, ValueError, AttributeError):
        return None


def complete(s, winner, a, b):
    try:
        d = json.loads(s)
        if any(d.get(key) not in (None, False) for key in ('retired', 'walkover', 'incomplete_scoreline')):
            return None
        sets = d['sets']
        if not isinstance(sets, list) or len(sets) not in (2, 3):
            return None
        aw = bw = 0
        for i, st in enumerate(sets):
            x, y = st['player_a_games'], st['player_b_games']
            if type(x) is not int or type(y) is not int:
                return None
            hi, lo = max(x, y), min(x, y)
            if not (hi == 6 and 0 <= lo <= 4 or hi == 7 and lo in (5, 6)):
                return None
            aw += x > y
            bw += y > x
            if (aw == 2 or bw == 2) and i != len(sets) - 1:
                return None
        if max(aw, bw) != 2 or (winner == a) != (aw > bw) or winner not in (a, b):
            return None
        return tuple((x['player_a_games'], x['player_b_games']) for x in sets)
    except (ValueError, KeyError, TypeError):
        return None


def run(db):
    from datetime import date, timedelta
    conn = sqlite3.connect(Path(db).resolve().as_uri() + '?mode=ro', uri=True)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA query_only=ON')
    conn.execute('PRAGMA trusted_schema=OFF')
    # Select only the pre-seal history, and deduplicate across source IDs by date and player pair.
    sql = '''SELECT m.id,m.match_date,m.player_a_id a,m.player_b_id b,m.fixture_status,
        r.winner_player_id winner,r.score_json,NULL observed_at,NULL observation_kind
        FROM matches m JOIN match_results r ON r.match_id=m.id
        WHERE m.match_date < '2026-12-01' AND r.score_json IS NOT NULL
        UNION ALL
        SELECT m.id,m.match_date,m.player_a_id,m.player_b_id,m.fixture_status,
        r.winner_player_id,r.score_json,r.observed_at,r.observation_kind
        FROM matches m JOIN result_observations r ON r.match_id=m.id
        WHERE m.match_date < '2026-12-01' AND r.score_json IS NOT NULL
          AND (r.player_a_id IS NULL OR r.player_a_id=m.player_a_id)
          AND (r.player_b_id IS NULL OR r.player_b_id=m.player_b_id)'''
    variants = defaultdict(list)
    for r in conn.execute(sql):
        if r['a'] == r['b'] or r['fixture_status'] in ('DISPUTED','QUARANTINED','SUPERSEDED'): continue
        sets = complete(r['score_json'], r['winner'], r['a'], r['b'])
        if not sets: continue
        a,b=sorted((r['a'],r['b']))
        norm=sets if r['a']==a else tuple((y,x) for x,y in sets)
        variants[(r['match_date'],a,b)].append((r['winner'],norm,stamp(r['observed_at']) if r['observation_kind']=='OBSERVED' else None))
    hist=defaultdict(list); conflicts=0
    for (day,a,b), vv in variants.items():
        if len({(v[0],v[1]) for v in vv}) != 1:
            conflicts+=1; continue
        times=[v[2] for v in vv if v[2] is not None]
        when=min(times) if times else None
        hist[a].append((day,when)); hist[b].append((day,when))
    targets = conn.execute('''SELECT m.id,m.match_date,m.player_a_id a,m.player_b_id b,
        m.start_time_utc start,t.name, (SELECT p.created_at FROM predictions p WHERE p.match_id=m.id AND p.created_at<m.start_time_utc AND p.model_probability>0 AND p.model_probability<1 AND p.selection_player_id IN (m.player_a_id,m.player_b_id) ORDER BY p.id LIMIT 1) prediction FROM matches m JOIN tournaments t ON t.id=m.tournament_id
        WHERE m.source_provider='sportsbet' AND m.match_date < '2026-12-01'
          AND m.created_at < m.start_time_utc AND m.created_at < ? AND m.start_time_utc < ? AND m.fixture_status='ACTIVE' ''',(CUTOFF,CUTOFF)).fetchall()
    out=Counter(); cache={}
    for r in targets:
        level=old.level(r['name'] or '')
        if level not in ('ITF','UTR') or r['a']==r['b']: continue
        start=stamp(r['start'])
        if not start: continue
        key=(r['a'],r['b'],r['match_date'],r['start'])
        both=all(serve_return_profile(conn,p,r['match_date'],start_time=r['start']).is_usable for p in (r['a'],r['b']))
        group='complete' if both else 'missing'
        limit=(date.fromisoformat(r['match_date'])-timedelta(days=2)).isoformat()
        for mode in ('main','observed'):
            counts=[sum(day <= limit and (mode=='main' or (at is not None and stamp(r['prediction']) is not None and at < stamp(r['prediction']))) for day,at in hist[p]) for p in (r['a'],r['b'])]
            out[(mode,level,group,'targets')]+=1
            for n in (3,5,10):
                if min(counts)>=n: out[(mode,level,group,str(n))]+=1
    print(json.dumps({'valid_unique_history':len(variants)-conflicts,'conflicts_excluded':conflicts,
      'coverage':{' / '.join(k):v for k,v in sorted(out.items())}},ensure_ascii=False,indent=2))

if __name__ == '__main__':
    run(sys.argv[1])
