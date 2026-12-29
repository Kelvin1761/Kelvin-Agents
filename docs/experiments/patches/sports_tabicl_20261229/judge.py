"""Local Python 3.9 judge. Supply one or more *exact* result/attempt directories."""
import argparse
import csv
from collections import defaultdict
from datetime import date, timedelta
import gzip
import hashlib
import json
import math
import os
from pathlib import Path
import runpy
import sys
import tempfile

FAMILY = 3
DRAWS = 5000
SEED = 20261229
STATS = ('PTS', 'REB', 'AST', 'FG3M')


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def read(path):
    with gzip.open(path, 'rt', newline='') as f:
        yield from csv.DictReader(f)


def prob(x):
    x = float(x)
    if not 0 <= x <= 1:
        raise ValueError('invalid probability')
    return x


def loss(y, p):
    p = max(1e-4, min(1-1e-4, prob(p)))
    return -math.log(p) if y else -math.log1p(-p)


def interval(pairs, bootstrap):
    result = bootstrap((dict(id=key, date=day, baseline_loss=baseline, candidate_loss=candidate)
                        for key, day, baseline, candidate in pairs), seed=SEED, iterations=DRAWS)
    delta = result['effect_candidate_minus_baseline']
    adjusted_p = min(1., FAMILY * result['p_one_sided'])
    n = result['pairs']
    return dict(rows=n, days=result['days'], delta=delta, ci95=result['ci_95'],
                baseline_loss=math.fsum(row[2] for row in pairs) / n,
                candidate_loss=math.fsum(row[3] for row in pairs) / n,
                adjusted_p=adjusted_p, candidate=delta < 0 and adjusted_p < .05)


def records(pack, manifest, dirs, kind):
    for name,spec in manifest['jobs'].items():
        if spec['kind'] != kind:
            continue
        found=[d for d in dirs if (d/(name+'.json')).exists()]
        if len(found)!=1:
            raise ValueError('missing or ambiguous result: '+name)
        state=json.loads((found[0]/(name+'.json')).read_text())
        path=found[0]/(name+'.csv.gz')
        if (state['complete'] is not True or state['fixture'] != manifest['fixture'] or
            sorted(spec['folds']) != state['folds'] or state['script'] != digest(pack/(name+'.py')) or
            state['script'] != spec['script'] or state['sha256'] != digest(path)):
            raise ValueError('incomplete or mismatched result: '+name)
        seen=set()
        for r in read(path):
            if r['fold'] not in spec['folds']:
                raise ValueError('unexpected fold: '+name)
            seen.add(r['fold'])
            yield spec,r
        if seen != set(spec['folds']):
            raise ValueError('missing fold rows: '+name)


def tennis(pack, m, dirs, emit, bootstrap):
    truth={r['match_id']:r for r in read(pack/'truth-tennis.csv.gz')}
    by=defaultdict(list)
    for _,r in records(pack,m,dirs,'tennis'):
        t=truth.pop(r['match_id'],None)
        warm=r['fold']=='warm'
        if (not t or r['date']!=t['date'] or warm!=(t['warm']=='True') or
                not warm and r['fold']!=r['date'] or float(r['y'])!=int(t['y']) or int(t['y']) not in (0,1)):
            raise ValueError('duplicate/conflicting tennis identity, date or label')
        if not warm and r['a']:
            raise ValueError('unexpected remote test baseline')
        day=date.fromisoformat(t['date'])
        by[day].append((r['match_id'],int(t['y']),prob(t['a'] if not warm else r['a']),prob(r['p']),warm))
    if truth:
        raise ValueError('missing tennis predictions')
    grid=[i/20 for i in range(21)]
    dates=sorted(by)
    sums=[0.]*len(grid)
    first=0
    pairs={'T1':[],'T2':[]}
    for day in dates:
        if by[day][0][-1]:
            continue
        while dates[first] <= day-timedelta(days=14):
            for _,y,a,p,_ in by[dates[first]]:
                for j,w in enumerate(grid):
                    sums[j]+=loss(y,a+w*(p-a))
            first+=1
        if not first:
            raise ValueError('no eligible OOF calibration rows')
        w=grid[min(range(len(grid)),key=sums.__getitem__)]
        for mid,y,a,p,_ in by[day]:
            blend=a+w*(p-a)
            base = loss(y, a)
            pairs['T1'].append((mid, day.isoformat(), base, loss(y, p)))
            pairs['T2'].append((mid, day.isoformat(), base, loss(y, blend)))
            if emit is not None:
                emit.writerow([mid,day,y,a,p,w,blend])
    return {arm:interval(values, bootstrap) for arm,values in pairs.items()}


def nba(pack,m,dirs,bootstrap):
    pooled=[]
    line_totals = defaultdict(lambda: [[0., 0., 0] for _ in range(3)])
    years=sorted(spec['season'] for spec in m['jobs'].values() if spec['kind']=='nba')
    if not m['fixture'] and years!=list(range(2022,2027)):
        raise ValueError('need the five registered NBA seasons')
    for year in years:
        sub=dict(m,jobs={k:v for k,v in m['jobs'].items() if v['season']==year})
        expected={}
        for t in read(pack/f'truth-{year}.csv.gz'):
            key=(t['game_id'],t['player_id'],t['stat'])
            if key in expected:
                raise ValueError('duplicate expected row')
            expected[key]=t
        reference={}
        for kind in ('ref','nba'):
            seen=set()
            for _,r in records(pack,sub,dirs,kind):
                key=(r['game_id'],r['player_id'],r['stat'])
                t=expected.get(key)
                if (t is None or key in seen or r['fold']!=r['stat'] or r['date']!=t['date'] or
                        float(r['y'])!=int(t['y']) or any(int(r['l'+str(k)])!=int(t['l'+str(k)]) for k in range(3))):
                    raise ValueError('NBA row or fixed line mismatch')
                seen.add(key)
                q=[prob(r['p'+str(k)]) for k in range(3)]
                if any(q[i]+1e-12<q[i+1] or
                       (t['l'+str(i)]==t['l'+str(i+1)] and q[i]!=q[i+1]) for i in (0,1)):
                    raise ValueError('inconsistent survival distribution')
                count = int(t['y'])
                losses = [loss(count >= int(t['l'+str(i)]), p) for i, p in enumerate(q)]
                if kind=='ref':
                    old_line, old_p = int(t['old_line']), prob(t['old_p'])
                    same_line = [p for i, p in enumerate(q) if int(t['l'+str(i)]) == old_line]
                    if (int(r['old_line']) != old_line or
                            any(abs(p - old_p) > 5.1e-6 for p in [prob(r['old_p']), *same_line])):
                        raise ValueError('XGBoost failed -47 row parity')
                    reference[key] = losses
                else:
                    baseline = reference[key]
                    pooled.append(('|'.join(key), r['date'], baseline[1], losses[1]))
                    for totals, a, b in zip(line_totals[r['stat']], baseline, losses):
                        totals[0] += a
                        totals[1] += b
                        totals[2] += 1
            if seen != expected.keys():
                raise ValueError('incomplete season '+str(year))
    result=interval(pooled, bootstrap)
    result['descriptive_lines'] = {
        stat: [dict(rows=n, baseline_loss=a/n, candidate_loss=b/n, delta=(b-a)/n)
               for a, b, n in totals] for stat, totals in line_totals.items()
    }
    result['descriptive_delta'] = {stat: lines[1]['delta'] for stat, lines in result['descriptive_lines'].items()}
    return result


def evaluate(pack,dirs,domain,fixture=False,emit=None):
    m=json.loads((pack/'manifest.json').read_text())
    if m['fixture']!=fixture:
        raise ValueError('fixture/production mismatch')
    for name,sha in m['truth'].items():
        if digest(pack/name)!=sha:
            raise ValueError('local truth changed')
    helper=pack/'day_bootstrap.py'
    if not digest(helper) == m['bootstrap'] == '21332074180297fa4f29146ca7ba804c2794a3682b07f72490b53bcc699704f7':
        raise ValueError('bootstrap dependency changed')
    bootstrap=runpy.run_path(str(helper))['paired_bootstrap']
    out={}
    if domain in ('nba','both'):
        out['NBA']=nba(pack,m,dirs,bootstrap)
    if domain in ('tennis','both'):
        out.update(tennis(pack,m,dirs,emit,bootstrap))
    return dict(fixture=fixture, family=FAMILY, bootstrap_iterations=DRAWS, comparisons=out)


def main(argv=None):
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('pack',type=Path)
    ap.add_argument('results',nargs='+',type=Path)
    ap.add_argument('--domain',choices=['nba','tennis','both'],default='both')
    ap.add_argument('--fixture',action='store_true')
    ap.add_argument('--tennis-pred',type=Path,help='write paired T1/T2 probabilities and OOF weight')
    args=ap.parse_args(argv)
    try:
        if args.tennis_pred:
            with tempfile.NamedTemporaryFile(mode='w', newline='', dir=args.tennis_pred.parent) as tmp:
                emit = csv.writer(tmp)
                emit.writerow(['match_id','date','y','A','T1','weight_T1','T2'])
                report = evaluate(args.pack, args.results, args.domain, args.fixture, emit)
                tmp.flush()
                try:
                    os.link(tmp.name, args.tennis_pred)
                except FileExistsError:
                    if digest(Path(tmp.name)) != digest(args.tennis_pred):
                        raise ValueError('existing paired CSV differs from this evaluation')
        else:
            report=evaluate(args.pack,args.results,args.domain,args.fixture)
    except (ValueError,OSError,EOFError,KeyError,TypeError) as exc:
        print(json.dumps(dict(error=str(exc)),ensure_ascii=False))
        return 2
    print(json.dumps(report,allow_nan=False))
    status='模擬測試' if args.fixture else ('值得再驗' if any(x['candidate'] for x in report['comparisons'].values()) else '樣本分唔到')
    print('判決：'+status)
    return 0


if __name__=='__main__':
    sys.exit(main())
