"""Experimental PTS skeleton. Explicit PIT inputs only; not a trained or deployable model."""
import math
from audit import timestamp

TYPES=('two','three','ft')

def valid_num(x, low=0):
    return isinstance(x,(int,float)) and not isinstance(x,bool) and math.isfinite(x) and x>=low

def pick_events(events, cutoff):
    """No timestamp, no event; unknown time cannot be treated as an old observation."""
    c=timestamp(cutoff)
    if c is None: raise ValueError('cutoff must be timezone-aware')
    selected={}
    for event in events:
        t=timestamp(event.get('observed_at'))
        if t is None or t>c: continue
        key=event.get('player_id')
        if not key: continue
        if key in selected and t==selected[key][0] and event != selected[key][1]:
            raise ValueError('ambiguous equal-time injury events')
        if key not in selected or t>selected[key][0]: selected[key]=(t,event)
    return {k:v[1] for k,v in selected.items()}

def nb_tail(line, mu, k):
    if not valid_num(mu) or not valid_num(k,1e-12) or not valid_num(line): raise ValueError('invalid NB')
    n=math.floor(line)+1
    if n<=0: return 1.
    p=k/(k+mu); term=p**k; s=term
    for i in range(1,n):
        term*=((i-1+k)/i)*(1-p); s+=term
    return min(1.,max(0.,1.-s))

def weights(roster, kind, absent=frozenset()):
    # Complete roster and M3 minutes required; no player left outside the denominator.
    raw={}
    for p in roster:
        pid=p.get('player_id'); minutes=p.get('minutes_m3'); rate=(p.get('attempts_per_min') or {}).get(kind)
        if not pid or not valid_num(minutes) or not valid_num(rate): return None
        raw[pid]=0. if pid in absent else minutes*rate
    total=sum(raw.values())
    return {k:v/total for k,v in raw.items()} if total>0 else None

def shadow_leg(leg, roster, events, cutoff, team_attempts, injuries_verified, roster_complete=False):
    """All arms use exactly the same supplied M3 minutes. NB k is an explicit placeholder."""
    out={'player_id':leg.get('player_id'),'team':leg.get('team'),'line':leg.get('line'),
         'p_final':leg.get('p_final'),'p_season':None,'p_shots':None,'p_injury':None,
         'market_no_vig':None,'minutes_m3':None,'minutes_interval':None,
         'expected_attempts':None,'missing_reasons':[], 'model_label':'skeleton_unfitted_nb'}
    o,u=leg.get('over'),leg.get('under')
    if valid_num(o,1.00000001) and valid_num(u,1.00000001): out['market_no_vig']=(1/o)/((1/o)+(1/u))
    else: out['missing_reasons'].append('missing_two_way_price')
    ids=[p.get('player_id') for p in roster]
    if not ids or None in ids or len(ids)!=len(set(ids)):
        out['missing_reasons'].append('roster_missing_or_duplicate_id'); return out
    players=[p for p in roster if p['player_id']==leg.get('player_id')]
    if len(players)!=1: out['missing_reasons'].append('player_id_unmatched'); return out
    p=players[0]; m=p.get('minutes_m3'); interval=p.get('minutes_interval'); k=leg.get('nb_k')
    if not valid_num(m) or not (isinstance(interval,list) and len(interval)==2 and all(valid_num(x) for x in interval) and interval[0]<=m<=interval[1]):
        out['missing_reasons'].append('missing_m3_minutes_or_interval'); return out
    out['minutes_m3']=m; out['minutes_interval']=interval
    line=leg.get('line')
    if not valid_num(line) or line%1!=.5 or not valid_num(k,1e-12):
        out['missing_reasons'].append('missing_half_line_or_nb_dispersion'); return out
    rate=p.get('pts_per_min')
    if valid_num(rate): out['p_season']=nb_tail(line,m*rate,k)
    else: out['missing_reasons'].append('missing_season_rate')
    if not roster_complete:
        out['missing_reasons'].append('roster_completeness_unverified'); return out
    base={kind:weights(roster,kind) for kind in TYPES}
    if not all(base.values()) or not all(valid_num(team_attempts.get(t)) for t in TYPES):
        out['missing_reasons'].append('missing_complete_team_attempt_inputs'); return out
    eff=p.get('conversion') or {}
    if not all(valid_num(eff.get(t)) and eff[t]<=1 for t in TYPES):
        out['missing_reasons'].append('missing_conversion'); return out
    def calc(shares):
        attempts={t:team_attempts[t]*shares[t][p['player_id']] for t in TYPES}
        mu=2*attempts['two']*eff['two']+3*attempts['three']*eff['three']+attempts['ft']*eff['ft']
        return attempts,nb_tail(line,mu,k)
    out['expected_attempts'],out['p_shots']=calc(base)
    if not injuries_verified:
        out['missing_reasons'].append('injury_snapshot_not_verified'); return out
    selected=pick_events(events,cutoff)
    absent={pid for pid,e in selected.items() if str(e.get('status','')).lower()=='out'}
    adj={kind:weights(roster,kind,absent) for kind in TYPES}
    if not all(adj.values()): out['missing_reasons'].append('no_active_team_shares'); return out
    out['injury_expected_attempts'],out['p_injury']=calc(adj)
    return out
