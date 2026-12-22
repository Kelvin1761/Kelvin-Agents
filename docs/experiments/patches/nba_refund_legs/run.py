"""EXP-20261222-18。run.py quote <map目錄> <out.json>；run.py eval <out.json>"""
import collections, glob, json, math, os, random, statistics as st, sys
B = {3: (1.22, 1.42), 4: (1.15, 1.30), 5: (1.12, 1.24), 6: (1.09, 1.20)}; rnd = random.Random(20261222)
if sys.argv[1] == 'quote':
    sys.path.insert(0, sys.argv[2]); import sgm
    out = []
    for f, tag in (('indlal', 'IND_LAL'), ('denlac', 'DEN_LAC')):
        pr = json.load(open(sgm.OD % tag))['sgm_pricing']; ev = dict(classExternalId=pr['class_external_id'], competitionExternalId=pr['competition_external_id'], eventExternalId=pr['event_external_id'])
        L = [(k, v['MS']) for k, v in sgm.load(f'{sys.argv[2]}/{f}.json').items() if 'MS' in v and k[1] in ('P', 'R', 'A', 'T')]
        for n, (lo, hi) in B.items():
            by = collections.defaultdict(list)
            for k, v in L:
                if lo <= v['o'] < hi: by[k[0]].append((k, v))
            if len(by) < n: print(tag, n, '球員唔夠', len(by)); continue
            for _ in range(7):
                t = [rnd.choice(by[p]) for p in rnd.sample(sorted(by), n)]; q = sgm.quote(ev, [x[1] for x in t]); out.append(dict(n=n, tag=tag, q=q, prod=math.prod(x[1]['o'] for x in t)))
    json.dump(out, open(sys.argv[3], 'w'))
    for n in B: x = [r['q']/r['prod'] for r in out if r['n'] == n and r['q']]; print(n, '成功', len(x), '/', sum(r['n'] == n for r in out), 'm 中位', round(st.median(x), 3) if x else None, '範圍', [round(min(x), 3), round(max(x), 3)] if x else None)
else:
    Q = json.load(open(sys.argv[2])); M = {n: st.median([r['q']/r['prod'] for r in Q if r['n'] == n and r['q']]) for n in B}
    legs = collections.defaultdict(lambda: collections.defaultdict(list))
    for f in sorted(glob.glob(os.path.expanduser('~/WongChoiData/NBA_Market_Eval/ledger/2026-1[12]-*.jsonl'))):
        day = os.path.basename(f)[:10]
        if day > '2026-12-07': break
        mo, act = {}, {}
        for line in open(f):
            if '"row_type": "model_obs"' in line and '"snapshot_role": "production"' in line:
                r = json.loads(line)
                if r.get('post_tip') or r.get('late_write') or not r.get('price_at_model'): continue
                k = (r['game_tag'], r['player'], r['market'], float(r['line']))
                if k not in mo or r['recorded_at'] < mo[k]['recorded_at']: mo[k] = r
            elif '"row_type": "settlement"' in line:
                r = json.loads(line)
                if r.get('actual') is not None and r.get('outcome') in ('hit', 'miss'): act[(r['game_tag'], r['player'], r['market'])] = float(r['actual'])
        for k, r in mo.items():
            if k[:3] in act: legs[(day, k[0])][k[1]].append((r['price_at_model'], act[k[:3]] >= k[3]))
    res = collections.defaultdict(dict); S = collections.defaultdict(list)
    for g, by in legs.items():
        for n, (lo, hi) in B.items():
            c = {p: [x for x in v if lo <= x[0] < hi] for p, v in by.items()}; c = {p: v for p, v in c.items() if v}
            if len(c) < n: continue
            t = []
            for _ in range(200):
                L = [rnd.choice(c[p]) for p in rnd.sample(sorted(c), n)]; o = math.prod(x[0] for x in L)*M[n]; h = sum(x[1] for x in L)
                if o >= 2: t.append((o-1 if h == n else -1, o-1 if h == n else -.3 if h == n-1 else -1, h == n, h == n-1, o))
            if len(t) >= 20: res[g][n] = [st.mean(z) for z in zip(*t)]
    days = sorted({g[0] for g in res}); boot = [[rnd.choice(days) for _ in days] for _ in range(2000)]
    def ci(d):
        f = lambda D: st.mean([d[x] for x in D if x in d]); b = sorted(f(D) for D in boot); return f'{f(days):+.3f} [{b[50]:+.3f},{b[1949]:+.3f}]'
    def daily(f, ok): 
        z = collections.defaultdict(list)
        for g, r in res.items():
            if ok(r): z[g[0]].append(f(r))
        return {d: st.mean(v) for d, v in z.items()}
    print('m', {n: round(m, 3) for n, m in M.items()}, '日', len(days))
    for n in B:
        a = [r[n] for r in res.values() if n in r]; print(f"{n} 腳 場 {len(a)} 均價 {st.mean(x[4] for x in a):.2f} 全中 {st.mean(x[2] for x in a):.1%} 錯一 {st.mean(x[3] for x in a):.1%} 普通 {ci(daily(lambda r: r[n][0], lambda r: n in r))} 連退款 {ci(daily(lambda r: r[n][1], lambda r: n in r))}")
    for n in (4, 5, 6):
        d = daily(lambda r: r[n][1]-r[3][1], lambda r: n in r and 3 in r); a = [v for k, v in d.items() if k <= '2026-11-19']; b = [v for k, v in d.items() if k > '2026-11-19']
        print(f'{n} 減 3：連退款 {ci(d)} 前 {st.mean(a):+.3f} 後 {st.mean(b):+.3f}｜普通 {ci(daily(lambda r: r[n][0]-r[3][0], lambda r: n in r and 3 in r))}')
