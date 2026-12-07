#!/usr/bin/env python3
"""Read bounded ESPN cached box scores; never fetch or inspect later game dates."""
import sys, json, hashlib
from pathlib import Path
from collections import Counter
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from export_cached_2026 import CACHE, SITE, FIELDS, TEAM_NAMES, stats, dump

OUT=Path('/private/tmp/nba-hist')
def main():
    index={}; invalid=[]; players=[]; teams=[]; counts=Counter(); duplicate_ids=set()
    for path in sorted((CACHE/'espn_box/scoreboard').glob('*.json')):
        day=path.stem
        if not '2026-10-20' <= day <= '2026-11-27': continue
        counts['scoreboard_dates']+=1
        for event in json.loads(path.read_text()):
            if not event.get('final') or event.get('season_type') not in (2,3): continue
            gid=str(event.get('id') or '')
            if not gid or gid in index or gid in duplicate_ids:
                invalid.append(dict(game_id=gid,date=day,reason='duplicate_or_missing_index_id')); index.pop(gid,None); duplicate_ids.add(gid); continue
            index[gid]=(day,event['season_type'])
    counts['indexed']=len(index)
    for gid,(day,kind) in sorted(index.items(),key=lambda x:(x[1][0],x[0])):
        try:
            url=SITE+gid; path=CACHE/'espn_http/responses'/f'{hashlib.sha256(url.encode()).hexdigest()}.json'
            e=json.loads(path.read_text()); assert e['url']==url,'url_mismatch'
            payload=e['payload']; box=payload['boxscore']; comp=payload['header']['competitions'][0]
            assert str(comp['id'])==gid,'game_id_mismatch'
            assert comp.get('status',{}).get('type',{}).get('completed') is True,'not_final'
            sides={str(c['team']['id']):c for c in comp['competitors']}
            assert len(sides)==2 and len(box['players'])==2 and len(box['teams'])==2,'missing_sides'
            assert {str(b['team']['id']) for b in box['players']}==set(sides)=={str(b['team']['id']) for b in box['teams']},'side_mismatch'
            end=[v.get('wallclock') for v in payload.get('plays',[]) if v.get('type',{}).get('text')=='End Game' and v.get('wallclock')]
            end=end[-1] if end else None
            fetched=e.get('fetched_at'); assert fetched,'missing_fetch_time'
            common=dict(season=2027,season_type=kind,game_id=gid,date=day,tip_utc=comp.get('date'),end_utc=end,fetched_at=fetched)
            pp=[]; tt=[]; seen=set()
            for b in box['players']:
                tid=str(b['team']['id']); opp=next(t for t in sides if t!=tid)
                for group in b.get('statistics',[]):
                    for a in group.get('athletes',[]):
                        athlete=a.get('athlete') or {}; aid=str(athlete.get('id') or ''); name=athlete.get('displayName'); dnp=a.get('didNotPlay')
                        assert aid and name and dnp in (True,False),'missing_player_identity_or_status'
                        assert aid not in seen,'duplicate_player_id'
                        seen.add(aid); row=common|dict(team_id=tid,opponent_team_id=opp,home_away=sides[tid].get('homeAway'),athlete_id=aid,name=name,starter=a.get('starter'),did_not_play=dnp,reason=a.get('reason') if dnp else None)
                        row.update(stats(group.get('names',[]),a.get('stats',[])))
                        if not dnp:
                            assert all(row.get(c) not in (None,'','--') for c in FIELDS),'missing_played_stat'
                            for c in FIELDS: float(row[c])
                        pp.append(row)
            for b in box['teams']:
                tid=str(b['team']['id']); opp=next(t for t in sides if t!=tid)
                row=common|dict(team_id=tid,opponent_team_id=opp,home_away=sides[tid].get('homeAway'),PTS=sides[tid].get('score'),team_abbr=sides[tid]['team'].get('abbreviation'))
                for s in b.get('statistics',[]):
                    keys=TEAM_NAMES.get(s.get('name')); value=str(s.get('displayValue') or '')
                    if keys:
                        v=value.split('-') if len(keys)==2 else [value]
                        if len(v)==len(keys): row.update(dict(zip(keys,v)))
                assert all(row.get(c) not in (None,'','--') for c in FIELDS if c!='MIN'),'missing_team_stat'
                assert sum(float(p['PTS']) for p in pp if p['team_id']==tid and not p['did_not_play'])==float(row['PTS']),'score_mismatch'
                tt.append(row)
            assert len(pp)>0,'no_players'
            players.extend(pp);teams.extend(tt);counts['exported']+=1
            if end is None: counts['missing_end_time']+=1
        except (OSError,ValueError,KeyError,IndexError,TypeError,AssertionError) as exc:
            invalid.append(dict(game_id=gid,date=day,reason=str(exc) or type(exc).__name__))
    common=['season','season_type','game_id','date','tip_utc','end_utc','fetched_at','team_id','opponent_team_id','home_away']
    dump(OUT/'players_2027_market.csv.gz',players,common+['athlete_id','name','starter','did_not_play','reason']+FIELDS)
    dump(OUT/'teams_2027_market.csv.gz',teams,common+['team_abbr']+[x for x in FIELDS if x!='MIN'])
    dump(OUT/'quarantine_2027_market.csv.gz',invalid,['game_id','date','reason'])
    report=dict(counts=counts,quarantine=len(invalid),reasons=dict(Counter(x['reason'] for x in invalid)),bounds=['2026-10-20','2026-11-27'],note='only indexed finals; end and fetch time required per cutoff, missing dates are not proof of no games')
    (OUT/'inventory_2027_market.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report,indent=2))
if __name__=='__main__': main()
