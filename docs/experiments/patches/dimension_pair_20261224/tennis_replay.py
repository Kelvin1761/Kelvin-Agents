#!/usr/bin/python3
"""Experimental historical replay. See report before using its output."""
from __future__ import annotations
import argparse
import bisect
import csv
import hashlib
import json
import math
import sqlite3
import sys
from collections import Counter, defaultdict
from datetime import date, timedelta
from itertools import groupby
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / 'tennis-wong-choi' / 'src'))
from tennis_wc.model.match import _component_probabilities, _combine_components, _logit
from tennis_wc.model.history import clean_history_row
from tennis_wc.model.features.common import shrink_rate
from tennis_wc.model.features.big_match import is_big_match
from tennis_wc.model.features.opponent_rank_buckets import nested_rank_buckets, RANK_BUCKETS
from tennis_wc.model.features.round_labels import normalise_round

DB = '/Users/imac/Antigravity-repo/tennis-wong-choi/tennis_wc.db'
COLUMNS = ['match_id','date','tour','surface','tier','y','z_rating_model','z_rating_surface','z_rating_overall','z_serve_edge','z_form_edge','z_rank_edge','z_level_edge','z_round_edge','z_pressure_edge','z_pressure_big','z_h2h_edge','z_rest_edge','z_rating_rank_gap','z_rating_has_rank','z_rest_days_gap','z_form_n90_gap','z_form_win10_gap']
COMPONENTS = ['serve_return_edge','recent_form_edge','opponent_rank_bucket_edge','tournament_level_edge','round_performance_edge','pressure_edge','big_match_edge','head_to_head_edge','fatigue_edge']


def read_db(path=DB):
    c = sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True)
    c.row_factory = sqlite3.Row
    try:
        rows = [clean_history_row(x) for x in c.execute("""SELECT * FROM player_match_history WHERE history_status='ACTIVE' AND source_provider IN ('jeff_sackmann','tennismylife_history') AND match_date >= '2020-01-01' AND match_date <= '2026-11-30' ORDER BY match_date,id""")]
        ranks = defaultdict(list)
        for p, d, rank, i in c.execute("SELECT player_id,ranking_date,rank,id FROM rankings_history WHERE lower(source_provider) NOT LIKE '%mock%' ORDER BY id"):
            if len(d)==8 and d.isdigit(): d=d[:4]+'-'+d[4:6]+'-'+d[6:]
            if len(d)==10: ranks[p].append((d,i,rank))
        for values in ranks.values(): values.sort()
        elos = defaultdict(list)
        for p,d,s,r in c.execute('SELECT player_id,as_of_date,surface,rating FROM player_elo_history ORDER BY as_of_date'):
            elos[(p,s.lower())].append((d,r))
        return rows, ranks, elos
    finally: c.close()


def rank_at(ranks, player, stamp, inclusive=False):
    seq = ranks.get(player, ())
    i = bisect.bisect_right(seq,(stamp,math.inf,math.inf)) if inclusive else bisect.bisect_left(seq,(stamp,))
    return seq[i-1][2] if i else None


def elo_at(elos, player, stamp, surface):
    def find(s):
        seq=elos.get((player,s), ())
        i=bisect.bisect_left(seq,(stamp,))
        return seq[i-1][1] if i else None
    overall=find('')
    return overall, (find(surface) if surface else overall) or overall


def paired(rows):
    """Pair source perspectives, then de-duplicate across sources within one day."""
    groups=defaultdict(list); counts=Counter()
    for r in rows:
        # A provider match identifier normally has a winner/loser suffix.
        ref=r.get('canonical_event_key') or r['provider_match_id'].removesuffix('-winner').removesuffix('-loser')
        groups[(r['source_provider'],ref,tuple(sorted((r['player_id'],r['opponent_id']))))].append(r)
    candidates=[]
    for group in groups.values():
        if len(group)!=2 or group[0]['player_id']!=group[1]['opponent_id'] or group[1]['player_id']!=group[0]['opponent_id']:
            counts['unpaired_or_ambiguous']+=1; continue
        if set(r['won'] for r in group)!={0,1} or group[0]['match_date']!=group[1]['match_date']:
            counts['contradictory_or_date_mismatch']+=1; continue
        candidates.append(sorted(group,key=lambda r:r['player_id']))
    candidates.sort(key=lambda x:(x[0]['match_date'],x[0]['id']))
    seen=defaultdict(list); canon={}; result=[]; rejected=set()
    for pair in candidates:
        r=pair[0]; key=(r['tour'],r['player_id'],r['opponent_id'])
        d=date.fromisoformat(r['match_date']); ck=r.get('canonical_event_key')
        previous=canon.get(ck) if ck else None
        if previous is None:
            previous=next((old for old in seen[key] if abs((d-old[0]).days)<=1 and old[1][0]['source_provider']!=r['source_provider']),None)
        if previous is not None:
            old=previous[1]
            if old[0]['won'] != r['won']:
                rejected.add(min(old[0]['id'],old[1]['id']))
                counts['cross_source_conflicting_result']+=1
            else: counts['duplicate_cross_source']+=1
            continue
        entry=(d,pair); seen[key].append(entry)
        if ck: canon[ck]=entry
        result.append(pair)
    result=[pair for pair in result if min(pair[0]['id'],pair[1]['id']) not in rejected]
    return result,counts


def mean(rows,key):
    vals=[float(r[key]) for r in rows if r.get(key) is not None]
    return sum(vals)/len(vals) if vals else None


def winrate(rows):
    return sum(r['won'] for r in rows)/len(rows) if rows else None


def payload(history, player, opponent, d, surface, level, rnd, ranks, elos):
    cutoff=(date.fromisoformat(d)-timedelta(days=13)).isoformat()
    allrows=[r for r in history.get(player, []) if r['match_date'] < d and (r['match_date'] < cutoff or str(r.get('created_at') or '') < d+'T00:00:00Z')]
    start=(date.fromisoformat(d)-timedelta(days=364)).isoformat()
    window=[r for r in allrows if r['match_date']>=start]
    surf=[r for r in window if not surface or (r.get('surface') or '').lower()==surface]
    overall,on_surface=elo_at(elos,player,d,surface)
    buckets={k:[] for k in RANK_BUCKETS}
    for r in surf:
        for k in nested_rank_buckets(rank_at(ranks,r['opponent_id'],r['match_date'],True)): buckets[k].append(r)
    prior=winrate(surf) or .5
    bucket_data={k:{'shrinked_win_rate':shrink_rate(winrate(v),len(v),prior) if v else None} for k,v in buckets.items()}
    lev=[r for r in window if (r['tournament_level'] or '').upper()==level]
    levsurf=[r for r in lev if not surface or (r.get('surface') or '').lower()==surface]
    chosen=(levsurf if len(levsurf)>=10 else lev) if level!='UNKNOWN' else []
    lv=winrate(chosen)
    level_data={'hold_rate':mean(chosen,'hold_rate'),'break_rate':mean(chosen,'break_rate'),'shrinked_win_rate':shrink_rate(lv,len(chosen),winrate(lev) or .5) if lv is not None and level!='UNKNOWN' else None}
    rr=[r for r in window if normalise_round(r['round'])==normalise_round(rnd)]
    lr=[r for r in rr if r['tournament_level']==level]; rr=lr or rr
    sr=[r for r in rr if (r.get('surface') or '').lower()==surface] if surface else []
    rr=sr or rr; rw=winrate(rr)
    big=[r for r in surf if is_big_match(r,rank_at(ranks,r['opponent_id'],r['match_date'],True),r.get('opponent_elo'))]
    def ratio(numer,denom):
        n=sum(float(r[numer]) for r in surf if r.get(numer) is not None)
        v=sum(float(r[denom]) for r in surf if r.get(denom) is not None)
        return n/v if v else None
    parts=[ratio('break_points_saved','break_points_faced'),ratio('break_points_converted','break_points_chances')]
    for key in ('tiebreak_won','deciding_set_won'):
        vals=[r[key] for r in surf if r.get(key) is not None]; parts.append(sum(bool(x) for x in vals)/len(vals) if vals else None)
    com=[r for r in surf if r.get('lost_first_set')]; parts.append(sum(bool(r.get('comeback_after_losing_first_set')) for r in com)/len(com) if com else None)
    parts=[x for x in parts if x is not None]
    hh=[r for r in allrows if r['opponent_id']==opponent]; hs=[r for r in hh if surface and (r.get('surface') or '').lower()==surface]; hh=hs if len(hs)>=2 else hh
    rest=(date.fromisoformat(d)-date.fromisoformat(allrows[-1]['match_date'])).days if allrows else None
    n90=[r for r in allrows if r['match_date'] >= (date.fromisoformat(d)-timedelta(days=90)).isoformat()]
    return {'current_rank':rank_at(ranks,player,d),'overall_elo':overall,'surface_elo':on_surface,'opponent_rank_buckets':bucket_data,'tournament_level_stats':level_data,'round_stats':{'shrinked_win_rate':shrink_rate(rw,len(rr),.5) if rw is not None else None},'big_match_stats':{'win_rate':winrate(big)},'pressure_stats':{'pressure_score':sum(parts)/len(parts) if parts else None},'head_to_head':{'win_rate':winrate(hh),'sample_size':len(hh)},'fatigue':{'rest_days':rest},'_n90':len(n90),'_win10':winrate(allrows[-10:])}


def replay(rows,ranks,elos,limit=None):
    pairs,counts=paired(rows); history=defaultdict(list); output=[]
    for day, day_pairs in groupby(pairs,key=lambda x:x[0]['match_date']):
        day_pairs=list(day_pairs)
        if day.endswith('-01'): print('replaying',day,'rows',len(output),flush=True)
        for pair in day_pairs:
            if day<'2021-07-01': continue
            p,q=pair
            match_id=min(p['id'],q['id'])
            if hashlib.sha256(str(match_id).encode()).digest()[0]&1: p,q=q,p
            surface=(p.get('surface') or '').lower(); level=(p.get('tournament_level') or 'UNKNOWN').upper(); rnd=normalise_round(p['round'])
            a=payload(history,p['player_id'],q['player_id'],day,surface,level,rnd,ranks,elos)
            b=payload(history,q['player_id'],p['player_id'],day,surface,level,rnd,ranks,elos)
            comp={c.name:c for c in _component_probabilities({'player_a':a,'player_b':b,'match_context':{'surface':surface,'round':rnd}})}
            prob=_combine_components(list(comp.values()))[0]
            ar,br=a['current_rank'],b['current_rank']; ad,bd=a['fatigue']['rest_days'],b['fatigue']['rest_days']
            values=[match_id,day,p['tour'].upper(),surface,level,p['won'],_logit(prob),_logit(comp['surface_elo_edge'].probability),_logit(comp['overall_elo_edge'].probability)]
            values += [comp[k].probability-.5 for k in COMPONENTS]
            values += [math.log(br/ar) if ar and br else None,int(ar is not None)-int(br is not None),ad-bd if ad is not None and bd is not None else None,a['_n90']-b['_n90'],a['_win10']-b['_win10'] if a['_win10'] is not None and b['_win10'] is not None else None]
            output.append(dict(zip(COLUMNS,values)))
            if limit is not None and len(output)>=limit: return output,counts
        for pair in day_pairs:
            for r in pair: history[r['player_id']].append(r)
    return output,counts



def main():
    ap=argparse.ArgumentParser(); ap.add_argument('output'); ap.add_argument('--limit',type=int); args=ap.parse_args()
    if args.limit is not None and args.limit<1: ap.error('--limit must be positive')
    rows,ranks,elos=read_db(); results,counts=replay(rows,ranks,elos,args.limit)
    out=Path(args.output); out.mkdir(parents=True,exist_ok=True)
    for i in range(0,len(results),30000):
        with (out / ('tennis.%d.csv' % (i//30000))).open('w',newline='') as f:
            w=csv.DictWriter(f,fieldnames=COLUMNS); w.writeheader(); w.writerows(results[i:i+30000])
    report={'fidelity':{'status':'not verified', 'reason':'Archived predictions use different inputs and cannot validate this replay.'}, 'rows':len(results),'years':dict(Counter(r['date'][:4] for r in results)),'excluded':dict(counts),'status':'EXPERIMENTAL: fidelity not yet verified; do not use for research decisions'}
    (out/'replay-report.json').write_text(json.dumps(report,indent=2)+'\n'); print(json.dumps(report,indent=2))
if __name__=='__main__': main()
