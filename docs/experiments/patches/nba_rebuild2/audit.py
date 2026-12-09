"""Read-only conservative 21:00 audit. Card date = following Sydney calendar day."""
import argparse, collections, csv, datetime as dt, glob, hashlib, json
from pathlib import Path
from zoneinfo import ZoneInfo

SYD = ZoneInfo('Australia/Sydney')
DEV_END = '2026-10-28'  # old NBA rebuild's dev end; not a new holdout designation

def timestamp(value, local=False):
    if not value: return None
    try:
        x = dt.datetime.fromisoformat(str(value).replace('Z','+00:00'))
        if x.tzinfo is None:
            if not local: return None
            x = x.replace(tzinfo=SYD)
        return x.astimezone(dt.timezone.utc)
    except (TypeError, ValueError): return None

def cutoff(day):
    d = dt.date.fromisoformat(day)-dt.timedelta(days=1)
    return dt.datetime.combine(d,dt.time(21),SYD).astimezone(dt.timezone.utc)

def read(path):
    try: return json.loads(path.read_text())
    except (OSError, ValueError): return None

def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()

def audit_day(day, analysis, ledger):
    c=cutoff(day); folder=analysis / (day+' NBA Analysis'); snapshots=[]
    for manifest in sorted((folder/'_prediction_snapshots').glob('*/manifest.json')):
        m=read(manifest) or {}; t=timestamp(m.get('created_at'))
        if t and t<=c and m.get('target_date')==day: snapshots.append((t,manifest.parent,m))
    games={}; m3=collections.Counter(); versions=collections.Counter()
    # Pick latest eligible snapshot per game, never borrow a later snapshot.
    for t,p,m in sorted(snapshots):
        for tag in m.get('game_tags') or []:
            games[tag]=(t,p,m)
    leg_total=ids=bound=av_games=m3_games=0
    for tag,(t,p,m) in games.items():
        scpath=p/f'Game_{tag}_Full_Analysis.md.market_legs.json'; report=p/f'Game_{tag}_Full_Analysis.md'
        s=read(scpath) or {}; pkg=read(p/f'nba_game_data_{tag}.json') or {}
        manifest_hash={x.get('name'):x.get('sha256') for x in m.get('files',[]) if isinstance(x,dict)}
        valid=bool(s and report.is_file() and manifest_hash.get(scpath.name)==sha(scpath) and s.get('report_sha256')==sha(report))
        if valid: bound+=1
        versions[str(s.get('schema_version') or 'missing')]+=1
        av=(s.get('availability') or {}).get('meta',{}).get('availability',{}) or {}
        at=timestamp(av.get('captured_at')); av_games+=bool(valid and at and at<=c and av.get('status')=='verified')
        context=pkg.get('minutes_context') or {}; m3_games+=bool(context.get('m3_history'))
        names=collections.defaultdict(list)
        for team,players in (pkg.get('players') or {}).items():
            for pl in players:
                names[(team,str(pl.get('name','')).casefold())].append(pl.get('player_id'))
        for leg in s.get('legs') or []:
            if leg.get('market')!='pts': continue
            leg_total+=1; matches=names.get((leg.get('team'),str(leg.get('player','')).casefold()),[])
            ids+=int(len(matches)==1 and matches[0] not in (None,''))
    prices={}; unpaired=set(); dnp=False; all_prices=collections.defaultdict(set); market_games=collections.defaultdict(set); observed_games=set()
    lp=ledger/(day+'.jsonl')
    if lp.exists():
        with lp.open() as f:
            for line in f:
                try: r=json.loads(line)
                except ValueError: continue
                if r.get('row_type')=='settlement' and ('dnp' in str(r.get('outcome','')).lower() or 'dnp' in str(r.get('verify_status','')).lower()): dnp=True
                if r.get('row_type')!='price_obs' or r.get('side')!='over': continue
                t=timestamp(r.get('captured_at')); recorded=timestamp(r.get('recorded_at')); tip=timestamp(r.get('tip_off'))
                if not t or not recorded or t>c or recorded>c or not tip or t>=tip or recorded>=tip or r.get('post_tip'): continue
                observed_games.add(r.get('game_tag'))
                try:
                    l=float(r.get('ou_line')); o=float(r['price']); u=float(r['complement_price']) if r.get('complement_price') else None
                except (ValueError,TypeError,KeyError): continue
                if l%1 != .5: continue
                if r.get('price_source')=='ou_two_way' and o>1 and u and u>1:
                    all_prices[r.get('market')].add((r.get('game_tag'),r.get('player'),l)); market_games[r.get('market')].add(r.get('game_tag'))
                if r.get('market')!='pts': continue
                k=(r.get('game_tag'),r.get('player'),l)
                unpaired.add(k)
                if r.get('price_source')=='ou_two_way' and o>1 and u and u>1:
                    if k not in prices or t>prices[k][0]: prices[k]=(t,o,u)
    g=len(games)
    return dict(date=day,cutoff_utc=c.isoformat(),games=g, price_observed_games=len(observed_games), bound_sidecars=bound,sidecar_pct=round(100*bound/g,1) if g else None,
                injury_verified_games=av_games,injury_pct=round(100*av_games/g,1) if g else None, injury_pct_price_games=round(100*av_games/len(observed_games),1) if observed_games else None,
                only_postgame_dnp=bool(dnp and av_games==0),postgame_dnp_observed=dnp,
                pts_recorded_ou_lines=len(unpaired),pts_paired=len(prices),pts_paired_pct=round(100*len(prices)/len(unpaired),1) if unpaired else None,
                paired_by_market={k:len(v) for k,v in all_prices.items()}, paired_games_by_market={k:len(v) for k,v in market_games.items()},
                pts_sidecar_legs=leg_total,pts_ids=ids,pts_id_pct=round(100*ids/leg_total,1) if leg_total else None,
                m3_history_games=m3_games,versions=dict(versions),snapshots=len(snapshots),
                first_snapshot=min((v[0] for v in games.values()),default=None).isoformat() if games else None,
                last_snapshot=max((v[0] for v in games.values()),default=None).isoformat() if games else None)

def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--data-root',type=Path,default=Path.home()/'WongChoiData'); ap.add_argument('--out',type=Path,required=True); args=ap.parse_args()
    analysis=args.data_root/'Wong Choi NBA Analysis'; ledger=args.data_root/'NBA_Market_Eval'/'ledger'
    days=sorted(p.name[:10] for p in analysis.glob('????-??-?? NBA Analysis') if p.name[:10]<=DEV_END)
    out=[audit_day(day,analysis,ledger) for day in days]
    args.out.write_text(json.dumps(out,ensure_ascii=False,indent=2)+'\n')
    for r in out: print(json.dumps(r,ensure_ascii=False))
if __name__=='__main__': main()
