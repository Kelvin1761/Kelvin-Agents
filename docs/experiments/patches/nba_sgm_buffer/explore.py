#!/usr/bin/env python3
"""Retrospective NBA SGM milestone exploration; reads sealed snapshots only."""
import importlib.util
import json
import math
import random
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
spec = importlib.util.spec_from_file_location('v2_backtest', ROOT / 'docs/experiments/patches/nba_featured_v2/backtest.py')
v2 = importlib.util.module_from_spec(spec); spec.loader.exec_module(v2)
from services.nba_tracking import build_tracking, _firewall, _key, _verified_settlement

OUT = Path('/private/tmp/claude-501/s/685317910620/scratchpad/sgm-buffer.md')
CACHE = Path('/private/tmp/nba-sgm-buffer-cache')
START, END = v2.START, v2.END
STATS = {'pts':'PTS', 'reb':'REB', 'ast':'AST', 'fg3m':'FG3M'}

def num(x): return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)
def legkey(tag, x): return _key(tag, x)
def percentile(xs, q):
    xs = sorted(x for x in xs if math.isfinite(x))
    return xs[min(int(q * len(xs)), len(xs)-1)] if xs else float('nan')
def metrics(rows):
    if not rows: return (float('nan'),)*4
    return (sum(x['hit'] for x in rows)/len(rows), sum(x['price'] for x in rows)/len(rows),
            sum(x['price']*x['hit']-1 for x in rows)/len(rows),
            sum(x['p'] for x in rows)/len(rows) if all(num(x.get('p')) for x in rows) else float('nan'))
def main():
    CACHE.mkdir(parents=True, exist_ok=True)
    groups = {x: [] for x in ('現行腳','≥1 腳','≥2 腳','≥3 腳','現行組合','≥1 組合','≥2 組合','≥3 組合')}
    notes=Counter(); missing=[]; days=[]; mismatches=[]
    for i in range((END-START).days+1):
        day=(START+timedelta(days=i)).isoformat(); snap=v2.snapshot(day)
        if not snap: missing.append(day); continue
        folder, manifest=snap; entries={e['name']:e for e in manifest['files']}
        track=build_tracking(v2.ROOTS, v2.LEDGER.parent, _firewall(), cache_dir=CACHE, cards_only=True, target_date=day)
        notes['dashboard_warnings'] += len(track['warnings'])
        records={r['game_tag']:r for r in track['records'] if r.get('state') in ('won','lost')}
        settlements={}; excluded=set(); ledger=v2.LEDGER / (day+'.jsonl')
        if ledger.exists():
            with ledger.open() as f:
                for line in f:
                    if '"settlement"' not in line and '"no_prediction"' not in line: continue
                    r=json.loads(line)
                    if r.get('target_date')!=day: continue
                    if r.get('row_type')=='no_prediction': excluded.add(r.get('game_tag'))
                    elif r.get('row_type')=='settlement' and r.get('outcome') in ('hit','miss','void') and _verified_settlement(r):
                        settlements.setdefault(legkey(r.get('game_tag'),r),r)
        if None in excluded: notes['excluded_days']+=1; continue
        days.append(day)
        for tag in manifest.get('game_tags',[]):
            if tag in excluded or tag in manifest.get('blocked_game_tags',[]): continue
            names=[f'Game_{tag}_Full_Analysis.md',f'Game_{tag}_Full_Analysis.md.market_legs.json',f'Sportsbet_Odds_{tag}.json']
            for name in names:
                p=folder/name; e=entries[name]
                if not p.is_file() or p.stat().st_size!=e['bytes'] or v2.sha(p)!=e['sha256']: raise ValueError(f'seal failure {day} {tag} {name}')
            side=json.loads((folder/names[1]).read_text()); odds=json.loads((folder/names[2]).read_text())
            if datetime.fromisoformat(manifest['created_at']) >= datetime.fromisoformat(odds['event_start_time'].replace('Z','+00:00')):
                notes['post_tip']+=1; continue
            available=[]; indexed=defaultdict(list)
            for l in side.get('legs',[]): indexed[legkey(tag,l)].append(l)
            for key, vals in indexed.items():
                if len(vals)!=1: notes['duplicate_leg']+=1; continue
                l=vals[0]; line=l.get('line'); price=l.get('price'); p=l.get('p_final'); market=l.get('market')
                if market not in STATS or l.get('side','over')!='over' or not num(line) or not float(line).is_integer() or not num(price) or price<=1 or not num(p) or not 0<=p<=1: continue
                pick={'player':l.get('player'),'market':market,'ou_line':line,'side':'over'}
                buf=v2.signed_buffer(pick, side['legs'])
                if buf is None: notes['unknown_buffer']+=1; continue
                median=v2.nb_median(line+buf, STATS[market]); settlement=settlements.get(key)
                hit=None
                if not settlement or settlement.get('outcome')=='void': notes['unsettled_or_void']+=1
                else:
                    hit=int(settlement['actual']>=line)
                    if (settlement['outcome']=='hit') != bool(hit): notes['settlement_conflict']+=1; hit=None
                available.append({'day':day,'tag':tag,'key':key,'player':l['player'],'price':price,'p':p,'hit':hit,'buffer':buf,'median':median,'line':line})
            lookup={x['key']:x for x in available}
            rec=records.pop(tag,None)
            if rec:
                # Exact dashboard selection and exact production snapshot, not a guessed combo.
                rec_keys=[legkey(tag,l) for l in rec['legs']]
                if rec.get('snapshot_id')!=folder.name or any(k not in lookup or lookup[k]['hit'] is None for k in rec_keys):
                    mismatches.append(f'{day} {tag}: dashboard snapshot={rec.get("snapshot_id")}, production={folder.name}, missing legs={sum(k not in lookup for k in rec_keys)}'); rec = None
                if rec:
                    chosen=[lookup[k] for k in rec_keys]
                    if any((l['state']=='won')!=bool(x['hit']) for l,x in zip(rec['legs'],chosen)):
                        mismatches.append(f'{day} {tag}: dashboard leg result conflict')
                    else:
                        groups['現行腳'].extend(chosen)
                        groups['現行組合'].append({'day':day,'hit':int(rec['state']=='won'),'price':rec['odds'],'p':None})
            for threshold in (1,2,3):
                eligible=[x for x in available if x['buffer']>=threshold and x['median']>x['line']]
                groups[f'≥{threshold} 腳'].extend(x for x in eligible if x['hit'] is not None)
                eligible.sort(key=lambda x:(-x['buffer'], -x['p'], x['player'], x['key'][2], x['line']))
                pair=[]
                for x in eligible:
                    if not any(y['player']==x['player'] for y in pair): pair.append(x)
                    if len(pair)==2: break
                if len(pair)==2 and all(x['hit'] is not None for x in pair):
                    groups[f'≥{threshold} 組合'].append({'day':day,'hit':pair[0]['hit']*pair[1]['hit'],'price':pair[0]['price']*pair[1]['price'],'p':None})
                elif len(pair)==2:
                    notes[f'pair_unsettled_{threshold}']+=1
        for tag,r in records.items(): mismatches.append(f'{day} {tag}: dashboard record not in production manifest')
        print(day, flush=True)
    rng=random.Random(20261220); draws=[[rng.choice(days) for _ in days] for _ in range(2000)]
    def ci(rows, metric):
        byday=defaultdict(list)
        for r in rows: byday[r['day']].append(r)
        totals={d:(len(rs), sum(x['hit'] if metric == 0 else x['price']*x['hit']-1 for x in rs))
                for d,rs in byday.items()}
        vals=[]
        for draw in draws:
            n=sum(totals.get(d,(0,0))[0] for d in draw)
            vals.append(sum(totals.get(d,(0,0))[1] for d in draw)/n if n else float('nan'))
        return f'[{percentile(vals,.025):.1%}, {percentile(vals,.975):.1%}]'
    lines=['# NBA SGM 緩衝腳事後探索','',f'{START} 至 {END}；缺 21:00 production：{", ".join(missing)}。事後探索，門檻並非預先登記，不可當證明；NBA SGM 只追蹤。',
           '快照沿 v2 雙副本 manifest、檔案大小／SHA、開賽前規則；dashboard 用同一服務實際紀錄，21:00 無法對帳的記錄排除並列明。以 ledger 已核驗 final 實際數值結算；未重跑獨立 publication firewall。',
           '中位數按 mu×分鐘比及目前 dispersion 計；緩衝門檻及中位數均使用 milestone X+ 的 X。每場先按緩衝最高選不同球員兩腳，再排除未結算組合；腳表只計已結算腳。可能有結算缺失偏差，不是可交易回測。賽日 cluster bootstrap 2,000 次，seed 20261220。','',
           '|腳|數|命中率（95% CI）|平均價|單腳 ROI（95% CI）|平均 p_final|','|---|---:|---|---:|---|---:|']
    for name in list(groups)[:4]:
        r=groups[name]; hit,price,roi,p=metrics(r); lines.append(f'|{name}|{len(r)}|{hit:.1%} {ci(r,0)}|{price:.2f}|{roi:.1%} {ci(r,2)}|{p:.1%}|')
    lines += ['','|組合|數|命中率（95% CI）|平均價|ROI（95% CI）|','|---|---:|---|---:|---|']
    for name in list(groups)[4:]:
        r=groups[name]; hit,price,roi,_=metrics(r); lines.append(f'|{name}|{len(r)}|{hit:.1%} {ci(r,0)}|{price:.2f}|{roi:.1%} {ci(r,2)}|')
    lines += ['', '高緩衝組合使用單腳價相乘，只係估算，並非真實 SGM 報價；同場相關性可令乘積高估實際報價，但不能保證每場都高估，不能視為嚴格上限。現行組合使用 dashboard 真報價。腳及組合樣本、價位和篩選不同，不能直接推斷策略較佳。',f'核查：{dict(notes)}；對帳不符 {len(mismatches)} 條。',''] + ['- '+s for s in mismatches]
    OUT.write_text('\n'.join(lines)+'\n'); print('\n'.join(lines[:18]))
if __name__=='__main__': main()
