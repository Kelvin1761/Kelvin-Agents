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
    notes=Counter(); missing=[]; days=[]; mismatches=[]; games=[]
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
                        games.append({'day':day,'tag':tag,'chosen':chosen,'available':available,'odds':rec['odds'],'hit':int(rec['state']=='won'),'kind':rec.get('tracking_kind')})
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
    rng=random.Random(20261220)
    draws=[Counter(rng.choice(days) for _ in days) for _ in range(2000)]
    def avg(rows, metric, weights=None):
        weights=weights or {d:1 for d in days}
        n=sum(weights.get(x['day'],0) for x in rows)
        return sum(weights.get(x['day'],0)*(x['hit'] if metric=='hit' else x['price']*x['hit']-1) for x in rows)/n if n else float('nan')
    def diff(a,b,metric):
        point=avg(a,metric)-avg(b,metric)
        vals=[avg(a,metric,w)-avg(b,metric,w) for w in draws]
        return f'{point:+.1%} [{percentile(vals,.025):+.1%}, {percentile(vals,.975):+.1%}]'
    def summary(rows):
        h,p,r,_=metrics(rows)
        return f'{len(rows)} / {p:.2f} / {h:.1%} / {r:.1%}'
    lines=['','## 補充：差值、同場與折扣組合（事後探索）','','差值一律為高緩衝減現行，正數代表高緩衝較高；相同賽日 cluster 重抽樣 2,000 次，seed 20261220，直接對差值取 95% percentile CI，保留同日相關。','', '|比較|高緩衝數 / 均價 / 命中 / ROI|現行數 / 均價 / 命中 / ROI|命中差（95% CI）|ROI 差（95% CI）|','|---|---|---|---|---|']
    for t in (1,2,3):
        a=groups[f'≥{t} 腳']; b=groups['現行腳']
        lines.append(f'|全樣本 ≥{t}|{summary(a)}|{summary(b)}|{diff(a,b,"hit")}|{diff(a,b,"roi")}|')
        for label,price_filter in [('同場',False),('同場＋價 1.25–1.60',True)]:
            a=[x for g in games for x in g['available'] if x['hit'] is not None and x['buffer']>=t and x['median']>x['line'] and (not price_filter or 1.25<=x['price']<=1.60)]
            b=[x for g in games for x in g['chosen']]
            lines.append(f'|{label} ≥{t}|{summary(a)}|{summary(b)}|{diff(a,b,"hit")}|{diff(a,b,"roi")}|')
    lines += ['',f'同場以成功對上 21:00 production 快照、腳及結果的 {len(games)} 場現行 SGM 為準；候選是這些比賽內全部已結算合格腳，可與現行腳重疊；各場候選數不一，為每腳加權，不是逐場配對。價錢區間為事後篩選，不能保證完整分佈匹配。原研究有 {len(mismatches)} 條 dashboard 對帳不符被排除，未核驗 publication firewall，不能視為可交易結果。','']
    valid=[g for g in games if 2<=len(g['chosen'])<=4 and num(g['odds']) and g['odds']>1 and all(num(x['price']) and x['price']>1 for x in g['chosen'])]
    counts=Counter(len(g['chosen']) for g in valid); kinds=Counter(g['kind'] for g in valid)
    def ratio(g): return g['odds']/math.prod(x['price'] for x in g['chosen'])
    lines += [f'dashboard 有實際組合報價、選腳及腳數；21:00 對帳成功、報價有效的 2–4 腳組合共 {len(valid)} 場，腳數 {dict(sorted(counts.items()))}，記錄類型 {dict(kinds)}（research 是研究觀察單，不代表正式發出）；全樣本真報價／單腳價乘積平均 {sum(map(ratio,valid))/len(valid):.3f}（範圍 {min(map(ratio,valid)):.3f}–{max(map(ratio,valid)):.3f}）。', '', '|替換門檻|可配對場數|平均報價比|現行 ROI|估計 ROI|估計－現行 ROI（95% CI）|','|---|---:|---:|---:|---:|---|']
    for t in (1,2,3):
        pairs=[]; insuff=0; unsettled=0
        for g in valid:
            eligible=[x for x in g['available'] if x['buffer']>=t and x['median']>x['line']]
            eligible.sort(key=lambda x:(-x['buffer'],-x['p'],x['player'],x['key'][2],x['line']))
            chosen=[]
            for x in eligible:
                if not any(y['player']==x['player'] for y in chosen): chosen.append(x)
                if len(chosen)==len(g['chosen']): break
            if len(chosen)<len(g['chosen']): insuff+=1; continue
            if any(x['hit'] is None for x in chosen): unsettled+=1; continue
            pairs.append((g,chosen))
        if not pairs: lines.append(f'|≥{t}|0|—|—|—|—|'); continue
        def calc(weights):
            n=sum(weights.get(g['day'],0) for g,c in pairs)
            if not n: return (float('nan'),)*3
            discount=sum(weights.get(g['day'],0)*ratio(g) for g,c in pairs)/n
            base=sum(weights.get(g['day'],0)*(g['odds']*g['hit']-1) for g,c in pairs)/n
            estimate=sum(weights.get(g['day'],0)*(math.prod(x['price'] for x in c)*discount*math.prod(x['hit'] for x in c)-1) for g,c in pairs)/n
            return discount,base,estimate
        discount,base,estimate=calc({d:1 for d in days})
        boot=[]
        for w in draws:
            _,b,a=calc(w); boot.append(a-b)
        lines.append(f'|≥{t}|{len(pairs)}|{discount:.3f}|{base:.1%}|{estimate:.1%}|{estimate-base:+.1%} [{percentile(boot,.025):+.1%}, {percentile(boot,.975):+.1%}]|')
        lines.append(f'|≥{t} 排除|候選不足 {insuff}；選中未結算 {unsettled}|||||')
    lines += ['', '估計方法：同場按緩衝、p_final 降序選不同球員，腳數跟現行一致，先選後排除未結算；估計組合價＝候選單腳價乘積 × 可配對樣本內現行真報價／現行單腳價乘積的算術平均。bootstrap 每次重算平均比率及兩邊 ROI，保持配對和賽日相關。這是假設相同平均折扣適用新組合，真實相關性、莊家限制及報價可能不同，並非真實報價或可交易回測；低價且高緩衝的排序亦屬事後探索。','']
    previous=OUT.read_text().split('\n## 補充：差值、同場與折扣組合（事後探索）')[0].rstrip()
    OUT.write_text(previous+'\n'+'\n'.join(lines)+'\n')
    print('\n'.join(lines),flush=True)
if __name__=='__main__': main()
