#!/usr/bin/env python3
"""Exploratory replay from matching, sealed production snapshots; no production writes."""
import hashlib
import json
import math
import random
import sys
from collections import Counter, defaultdict
from datetime import date, timedelta, datetime
from pathlib import Path
from types import SimpleNamespace

REPO = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(REPO / '.agents/skills/nba'), str(REPO / '.agents/skills/nba/nba_daily_auto'), str(REPO / 'Horse_Racing_Dashboard/backend')]
from nba_engine.featured import candidates, daily_top
from nba_engine.featured_strategy_shadow import signed_buffer
from nba_engine.model import nb_median
from nba_engine.slips.selection import featured_game
from nba_engine.slips.policies import policy
from nba_engine.legs import MARKET
from services.nba_tracking import _verified_settlement, _key, _featured_records

ROOTS = [Path.home() / 'WongChoiData/Wong Choi NBA Analysis', Path('/Users/imac/wongchoi-scheduler')]
LEDGER = Path.home() / 'WongChoiData/NBA_Market_Eval/ledger'
DUMP = Path('/private/tmp/claude-501/s/685317910620/featured-dump.json')
OUT = Path('/private/tmp/claude-501/s/685317910620/scratchpad/fv2-backtest.md')
START, END = date(2026,11,11), date(2026,12,19)
NAMES = ('v1', 'v2@0.5 換注', 'v2@1.0 換注', 'v2@0.5 唔換', 'v2@1.0 唔換')

def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()
def identity(p): return (p.get('player'),p.get('market'),p.get('ou_line'),p.get('side'),p.get('price'))
def allowed(p, legs, threshold):
    buffer = signed_buffer(p, legs)
    if buffer is None: return None
    mu = p['ou_line'] + buffer if p['side'] == 'over' else p['ou_line'] - buffer
    median = nb_median(mu, {'pts':'PTS','reb':'REB','ast':'AST','fg3m':'FG3M'}[p['market']])
    return buffer >= threshold and (median > p['ou_line'] if p['side'] == 'over' else median < p['ou_line'])

def snapshot(day):
    found=[]
    for root in ROOTS:
        folder=root / (day+' NBA Analysis') / '_prediction_snapshots'
        ds={}
        for path in folder.glob('*/manifest.json'):
            m=json.loads(path.read_text())
            if m.get('snapshot_role') == 'production' and m.get('target_date') == day:
                ds[path.parent.name]=(path,m)
        found.append(ds)
    common = sorted(set(found[0]) & set(found[1]))
    if not common: return None
    matched=[key for key in common if sha(found[0][key][0]) == sha(found[1][key][0])]
    if len(matched) != 1 or len(found[0]) != 1 or len(found[1]) != 1:
        raise ValueError(f'{day}: ambiguous or unequal production manifests')
    path,m=found[0][matched[0]]
    captured=datetime.fromisoformat(m['created_at'])
    if captured.hour != 21 or captured.date() != date.fromisoformat(day)-timedelta(days=1):
        raise ValueError(f'{day}: production not previous 21:00: {captured}')
    return path.parent,m

def main():
    published=json.loads(DUMP.read_text())
    pub={(r['day'],r['game_tag']):r for r in published if START.isoformat() <= r['day'] <= END.isoformat()}
    rows={n:[] for n in NAMES}; differences=[]; missing=[]; warnings=Counter(); days=[]
    for offset in range((END-START).days+1):
        day=(START+timedelta(days=offset)).isoformat(); snap=snapshot(day)
        if snap is None: missing.append(day); continue
        folder,manifest=snap; entries={e['name']:e for e in manifest['files']}; game_rows={n:[] for n in NAMES}; game_legs={}
        actuals={}; ledger=LEDGER / (day+'.jsonl')
        if ledger.exists():
            with ledger.open() as f:
                for line in f:
                    if '"settlement"' not in line: continue
                    r=json.loads(line)
                    if r.get('row_type') == 'settlement' and r.get('target_date')==day and _verified_settlement(r): actuals.setdefault(_key(r.get('game_tag'),r)[:3],r)
        for tag in manifest.get('game_tags',[]):
            if tag in manifest.get('blocked_game_tags',[]): warnings['blocked_games']+=1; continue
            names=[f'Game_{tag}_Full_Analysis.md',f'Game_{tag}_Full_Analysis.md.market_legs.json',f'Sportsbet_Odds_{tag}.json']
            for name in names:
                p=folder/name; e=entries[name]
                if not p.is_file() or p.stat().st_size != e['bytes'] or sha(p)!=e['sha256']: raise ValueError(f'{day} {tag}: seal failure {name}')
            report=folder/names[0]; side=json.loads((folder/names[1]).read_text()); odds=json.loads((folder/names[2]).read_text())
            game_legs[tag] = side['legs']
            if datetime.fromisoformat(manifest['created_at']) >= datetime.fromisoformat(odds['event_start_time'].replace('Z','+00:00')): warnings['post_tip']+=1; continue
            legs=[SimpleNamespace(player=l['player'],stat=next((k for k,v in MARKET.items() if v==l.get('market')),None),line=l['line'],team=l.get('team'),p_final=l.get('p_final'),availability=l.get('availability')) for l in side.get('legs',[]) if 'player' in l and 'line' in l]
            pool=candidates(odds,legs); best=featured_game(pool,policy('featured_ou'))
            elig={}
            for threshold in (0.5,1.0):
                filtered=[]
                for p in pool:
                    if p['edge'] < .05 or p['price'] > 3: continue
                    ok=allowed(p,side['legs'],threshold)
                    if ok is None: warnings[f'unknown_{threshold}']+=1
                    elif ok: filtered.append(p)
                elig[threshold]=featured_game(filtered,policy('featured_ou'))
            for name,p in zip(NAMES,(best,elig[.5],elig[1.0])):
                if p: game_rows[name].append((p,tag,report,odds,manifest['created_at']))
        capped_tags = {p['game_tag'] for p in daily_top([{**p, 'game_tag': tag} for p, tag, *_ in game_rows['v1']])}
        for p, tag, report, odds, captured in game_rows['v1']:
            if tag not in capped_tags:
                continue
            for name, threshold in ((NAMES[3], .5), (NAMES[4], 1.0)):
                if allowed(p, game_legs[tag], threshold):
                    game_rows[name].append((p, tag, report, odds, captured))
        sources=[root/(day+' NBA Analysis') for root in ROOTS]
        for name in NAMES:
            rr=_featured_records(day,game_rows[name],actuals,sources)
            for r in rr:
                if r['state']=='pending': warnings[name+'_pending']+=1
            rows[name].extend(rr)
        reconstructed={r['game_tag']:r for r in rows['v1'] if r['day']==day}
        for tag in sorted(set(reconstructed) | {tag for d,tag in pub if d==day}):
            a=reconstructed.get(tag); b=pub.get((day,tag))
            def fields(r):
                if not r:return None
                l=r['legs'][0];return (identity({**l,'price':r['odds']}),r['state'],r['profit'],r.get('snapshot_id'))
            if fields(a)!=fields(b): differences.append(f'{day} {tag}: 重砌 {fields(a)}；帳 {fields(b)}')
        days.append(day)
    rnd=random.Random(20261120); draws=[[rnd.choice(days) for _ in days] for _ in range(2000)]
    def perday(rs):
        out=defaultdict(list)
        for r in rs:
            if r['state'] in ('won','lost'): out[r['day']].append(r)
        return out
    maps={n:perday(rows[n]) for n in NAMES}
    def val(ds,daymap):
        rr=[r for d in ds for r in daymap[d]]
        return sum(r['profit'] for r in rr)/len(rr) if rr else float('nan')
    def interval(xs):
        xs=sorted(x for x in xs if math.isfinite(x)); return (xs[int(.025*len(xs))], xs[int(.975*len(xs))-1]) if xs else (float('nan'),float('nan'))
    text=['# NBA 精選 v2 事後探索回測','',f'範圍 {START} 至 {END}；缺 production：{", ".join(missing)}。門檻事後選擇，不可視作有效性證明。',
          '每份 production manifest 兩份副本 SHA256 相同；回測用報告、sidecar、賠率檔另驗證 manifest 所列 SHA256、大小及開賽前，未重跑 publication firewall。按 sidecar 已四捨五入的模型機率、mu、分鐘比例重建；歷史 dispersion 三組參數由 11/11 前至 HEAD 無變，使用現行設定。',
          '按賽日配對抽樣 2,000 次（seed 20261120），CI 為每注 ROI。換注只揀當時合資格次高 edge；所有版本套用每日 10 注上限。後備注沒有獨立的盤口撤銷監測，結算可能高估可下注性。', '',
          '|策略|注|中|ROI|平均賠率|每日注|ROI 95% CI|對 v1 ROI 差（95% CI）|','|---|---:|---:|---:|---:|---:|---|---|']
    base=val(days,maps['v1']); baseboot=[val(d,maps['v1']) for d in draws]
    for name in NAMES:
        rr=[r for r in rows[name] if r['state'] in ('won','lost')]; ro=val(days,maps[name]); boot=[val(d,maps[name]) for d in draws]; lo,hi=interval(boot); dl,dh=interval([a-b for a,b in zip(boot,baseboot)])
        text.append(f'|{name}|{len(rr)}|{sum(r["state"]=="won" for r in rr)}|{ro:.1%}|{sum(r["odds"] for r in rr)/len(rr) if rr else float("nan"):.2f}|{len(rr)/len(days):.2f}|[{lo:.1%}, {hi:.1%}]|{ro-base:+.1%} [{dl:+.1%}, {dh:+.1%}]|')
    text += ['',f'核查：{dict(warnings)}。v1 與帳逐條差異 {len(differences)} 項；缺日帳項另列：']
    text += [f'- {d} {tag}: 帳 {identity({**r["legs"][0],"price":r["odds"]})} {r["state"]}' for (d,tag),r in sorted(pub.items()) if d in missing]
    text += ['','## v1 對帳差異'] + (['- '+x for x in differences] or ['無'])
    OUT.write_text('\n'.join(text)+'\n'); print('\n'.join(text[:14]));print('difference_count',len(differences))
if __name__=='__main__': main()
