#!/usr/bin/env python3
"""Read-only diagnostic; outputs are research evidence, never trading rules."""
import csv, json, sqlite3, sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / 'tennis-wong-choi/src'))
from tennis_wc.select.prop_seal import first_sealed_rows
from tennis_wc.pricing.families import family_for_market
from tennis_wc.model.serve import ServeReturnProfile, estimate_hold, estimate_hold_fitted
from tennis_wc.model.simulate import simulate_match, FITTED_HOLD_GAP_DISPERSION
from tennis_wc.pricing.props import TRIALS

DB = '/Users/imac/Antigravity-repo/tennis-wong-choi/tennis_wc.db'
OUT = Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/tennis-gt20-rc-20261216')

def buck(x):
    return '≤−10' if x <= -.1 else '−10–10' if x < .1 else '10–20' if x < .2 else '≥20'

def classify_profile(profiles, a, b):
    try:
        aa, bb = (ServeReturnProfile(**profiles[str(p)]) for p in (a,b))
        fitted = (estimate_hold_fitted(aa,bb),estimate_hold_fitted(bb,aa))
        fixed = (estimate_hold(aa,bb,return_weight=.35,elo_weight=.04),estimate_hold(bb,aa,return_weight=.35,elo_weight=.04))
        return aa,bb, fitted, fixed
    except (KeyError, TypeError, ValueError):
        return None

def seal_analysis(c):
    source=first_sealed_rows('/Users/imac/WongChoiData/Wong Choi Tennis Analysis','2026-12-11','2026-12-16')
    rows=[]; rejected=Counter()
    for r in source:
        result=c.execute("SELECT result_status FROM prop_tracker WHERE match_id=? AND market_key=? AND selection=? AND side=?", (r['event_id'],r['market_key'],r['selection'],r['side'])).fetchall()
        if len(result)!=1 or result[0][0] not in ('WON','LOST'):
            rejected['missing or unsettled tracker outcome']+=1; continue
        q=c.execute('SELECT * FROM market_odds_snapshots WHERE id=?',(r['quote_id'],)).fetchone()
        if not q: rejected['quote missing']+=1; continue
        q=dict(q)
        if q['fetched_at']>r['priced_at'] or q['fetched_at']>=r['event_start_utc'] or abs(q['odds']-r['decimal_odds'])>.001:
            rejected['quote time or price mismatch']+=1; continue
        others=[dict(x) for x in c.execute("SELECT * FROM market_odds_snapshots WHERE match_id=? AND raw_response_id=? AND bookmaker=? AND market_key=? AND market_name=?",(q['match_id'],q['raw_response_id'],q['bookmaker'],q['market_key'],q['market_name']))]
        others=[x for x in others if x['id']!=q['id'] and x['selection_name']!=q['selection_name'] and x['odds'] and x['odds']>1 and (q['line'] is None or x['line'] is not None and abs(abs(x['line'])-abs(q['line']))<1e-8)]
        if len(others)!=1: rejected['same-response two-way pair unavailable']+=1;continue
        o=r['decimal_odds']; fair=(1/o)/(1/o+1/others[0]['odds']); edge=r['model_prob_raw']-fair
        rows.append({'date':r['match_date'],'event_id':r['event_id'],'family':family_for_market(r['market_key']),'selection':r['selection'],'odds':o,'model':r['model_prob_raw'],'fair':fair,'edge':edge,'bucket':buck(edge),'result':result[0][0], 'profit':o-1 if result[0][0]=='WON' else -1,'quote_id':q['id'],'peer_quote_id':others[0]['id']})
    with (OUT/'seal_rows.csv').open('w',newline='') as f:
        if rows:
            w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
    groups=defaultdict(list)
    for row in rows: groups[(row['family'],row['bucket'])].append(row)
    with (OUT/'seal_family_buckets.csv').open('w',newline='') as f:
        w=csv.writer(f);w.writerow(['family','bucket','n','wins','profit_units','roi'])
        for (family,b),grp in sorted(groups.items()):
            profit=sum(x['profit'] for x in grp);w.writerow([family,b,len(grp),sum(x['result']=='WON' for x in grp),round(profit,2),round(profit/len(grp),4)])
    totals={}
    for b in ('≤−10','−10–10','10–20','≥20'):
        g=[x for x in rows if x['bucket']==b]; profit=sum(x['profit'] for x in g)
        totals[b]={'n':len(g),'wins':sum(x['result']=='WON' for x in g),'profit':round(profit,2),'roi':round(profit/len(g),4) if g else None}
    return {'sealed_source_rows':len(source),'exclusions':dict(rejected),'buckets':totals,'caveat':'each sealed side is a hypothetical unit bet; opposite sides can share a market; no frozen serve inputs'}

def main():
    if not OUT.is_dir() or not Path('/Volumes/Kelvin Hardisk 1').is_mount():
        raise SystemExit('External volume not mounted or output directory missing')
    c=sqlite3.connect('file:'+DB+'?mode=ro',uri=True); c.row_factory=sqlite3.Row
    rows=[]; exclusions=Counter(); reproduction=Counter({'eligible': 0, 'mismatch_gt_0.1pp': 0})
    sql="""SELECT f.*,p.result_status FROM featured_picks f JOIN prop_tracker p ON p.id=f.prop_id
      WHERE f.match_date >= '2026-11-06' AND p.result_status IN ('WON','LOST') ORDER BY f.id"""
    for raw in c.execute(sql):
        f=dict(raw); odds=f['odds']; prob=f['model_prob']
        if not odds or not prob or not f['feed_selection_name'] or not f['feed_market_name']:
            exclusions['missing frozen pick fields']+=1;continue
        # Same bookmaker response, same event/market, before the pick. Never read tracker prices.
        selected=c.execute('''SELECT * FROM market_odds_snapshots WHERE match_id=? AND market_name=? AND selection_name=?
            AND odds=? AND fetched_at<=? AND fetched_at<? ORDER BY id LIMIT 1''',
            (f['match_id'],f['feed_market_name'],f['feed_selection_name'],odds,f['featured_at'],f['start_time_utc'])).fetchone()
        if not selected: exclusions['matching pre-pick quote missing']+=1;continue
        q=dict(selected)
        peers=[dict(x) for x in c.execute('''SELECT * FROM market_odds_snapshots WHERE match_id=? AND raw_response_id=?
             AND bookmaker=? AND market_key=? AND market_name=? ORDER BY id''',
             (f['match_id'],q['raw_response_id'],q['bookmaker'],q['market_key'],q['market_name']))]
        peers=[x for x in peers if x['id']!=q['id'] and x['selection_name']!=q['selection_name'] and x['odds'] and x['odds']>1 and (q['line'] is None or x['line'] is not None and abs(abs(x['line'])-abs(q['line']))<1e-8)]
        if len(peers)!=1: exclusions['same-response two-way pair unavailable']+=1;continue
        fair=(1/odds)/(1/odds+1/peers[0]['odds']); edge=prob-fair
        d={'id':f['id'],'date':f['match_date'],'match':f['match_label'],'selection':f['selection'],
           'family':family_for_market(f['market_key']),'odds':odds,'model':prob,'fair':fair,'edge':edge,
           'bucket':buck(edge),'result':f['result_status'],'profit':odds-1 if f['result_status']=='WON' else -1,
           'quote_id':q['id'],'peer_quote_id':peers[0]['id'],'quote_response':q['raw_response_id'],
           'tour':'未知','surface':'未知','round':'未知','serve_history_matches':'未知','serve':'未知','hold_a':'','hold_b':'',
           'break_a':'','break_b':'','fallback':'未知','reprice':'不可驗證','freshness':'未知','ranking':'未知'}
        ev=json.loads(f['frozen_evidence_json']) if f['frozen_evidence_json'] else {}
        prop=ev.get('prop') or {}; evidence=json.loads(prop.get('pricing_evidence_json') or '{}')
        fixture=evidence.get('fixture') or {}; profiles=(evidence.get('profiles') or {}).get('serve_return') or {}
        d['tour']=fixture.get('tour') or '未知';d['round']=fixture.get('round') or '未知'
        a=fixture.get('player_a_id');b=fixture.get('player_b_id'); parsed=classify_profile(profiles,a,b)
        if parsed:
            aa,bb,fit,fix=parsed; d['serve_history_matches']=f'{min(aa.matches,bb.matches)}';d['surface']=aa.surface or bb.surface or '未知'
            d['serve']='兩人可用' if aa.is_usable and bb.is_usable else '至少一人不可用'
            d['break_a']=aa.returning.get('break_rate');d['break_b']=bb.returning.get('break_rate')
            d['fallback']='否' if all(h.is_usable for h in fit) else '是或未定價'
            d['hold_a']=round(fit[0].probability,3) if fit[0].is_usable else ''
            d['hold_b']=round(fit[1].probability,3) if fit[1].is_usable else ''
            # Recreate only cases where the full family inputs are frozen, no mutable DB reads.
            pp=None; side=prop.get('side'); line=prop.get('line'); fam=d['family']
            if fam in ('player_game_handicap','player_first_set_game_handicap','player_total_games') and all(h.is_usable for h in fit) and line is not None:
                pid=prop.get('subject_player_id') if fam=='player_total_games' else a
                hs=(fit[0],fit[1]) if pid==a else (fit[1],fit[0])
                sim=simulate_match(round(hs[0].probability,3),round(hs[1].probability,3),trials=TRIALS,dispersion=FITTED_HOLD_GAP_DISPERSION)
                if fam=='player_total_games': pp=sim.player_games_over_a(float(line))
                elif fam=='player_game_handicap': pp=sim.game_handicap_cover_a(-float(line))
                else: pp=sim.first_set_game_handicap_cover_a(-float(line))
                pp=max(.03,min(.97,pp)); pp=pp if side=='over' else 1-pp
            elif fam=='first_set_winner' and all(h.is_usable for h in fix):
                sim=simulate_match(round(fix[0].probability,3),round(fix[1].probability,3),trials=TRIALS)
                pp=max(.03,min(.97,sim.first_set_winner_a()));pp=pp if prop.get('subject_player_id')==a else 1-pp
            if pp is not None:
                d['reprice']=round(pp,4); reproduction['eligible']+=1
                if abs(pp-prob)>.001: reproduction['mismatch_gt_0.1pp']+=1
        rows.append(d)
    dims=['family','tour','surface','round','serve_history_matches','serve','fallback','freshness','ranking']
    with (OUT/'featured_rows.csv').open('w',newline='') as fh:
        w=csv.DictWriter(fh,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
    with (OUT/'dimension_buckets.csv').open('w',newline='') as fh:
        w=csv.writer(fh);w.writerow(['dimension','value','bucket','n','wins','profit_units','roi'])
        for dim in dims:
            groups=defaultdict(list)
            for d in rows: groups[(str(d[dim]),d['bucket'])].append(d)
            for (value,b),grp in sorted(groups.items()):
                w.writerow([dim,value,b,len(grp),sum(x['result']=='WON' for x in grp),round(sum(x['profit'] for x in grp),3),round(sum(x['profit'] for x in grp)/len(grp),4)])
    totals={}
    for b in ('≤−10','−10–10','10–20','≥20'):
        g=[x for x in rows if x['bucket']==b]
        totals[b]={'n':len(g),'wins':sum(x['result']=='WON' for x in g),'profit':round(sum(x['profit'] for x in g),2),'roi':round(sum(x['profit'] for x in g)/len(g),4) if g else None}
    high=sorted((x for x in rows if x['bucket']=='≥20'),key=lambda x:-x['edge'])[:20]
    (OUT/'top20.json').write_text(json.dumps(high,ensure_ascii=False,indent=2))
    summary={'seals':seal_analysis(c),'population':'featured settled WON/LOST; frozen pick prices; quote pair same raw response before pick/start','excluded':dict(exclusions),'buckets':totals,'repricing':dict(reproduction),'high_family':{},'top20':high}
    for fam in sorted({x['family'] for x in rows}):
        g=[x for x in rows if x['bucket']=='≥20' and x['family']==fam]
        if g:summary['high_family'][fam]={'n':len(g),'wins':sum(x['result']=='WON' for x in g),'profit':round(sum(x['profit'] for x in g),2)}
    (OUT/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2))
    print(json.dumps({k:v for k,v in summary.items() if k!='top20'},ensure_ascii=False,indent=2))
if __name__=='__main__':main()
