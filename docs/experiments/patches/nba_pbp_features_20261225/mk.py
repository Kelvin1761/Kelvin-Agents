import sys
W,N,ROWS,COLS,MIN=sys.argv[1:]
s=open(W+'/code/train.py').read()
def r(a,b,n=1):
    global s
    assert s.count(a)==n,(s.count(a),a); s=s.replace(a,b)
r('"""EXP-20261224-47：NBA 球員數據分佈模型（Colab T4）。','"""EXP-20261225-01：同一模型、同一批行，「冇逐球特徵」對「加逐球特徵」（其餘照抄 EXP-20261224-47）。')
r("(356760, 108, '2008-11-03', '2026-06-13')",f"({ROWS}, {COLS}, '{MIN}', '2026-06-13')")
r("X, season = t[F].astype('float32').copy(), t.season.to_numpy()","""XX = {'old': t[[c for c in F if '_pb_' not in c]].astype('float32').copy(), 'new': t[F].astype('float32').copy()}
X, season = None, t.season.to_numpy()                                              # X = 而家行緊嗰邊嘅特徵表
assert XX['new'].shape[1] - XX['old'].shape[1] == 23 and XX['old'].shape[1] == 102""")
i=s.index("    a, b, nmin = fit(dict(objective='multi:softprob'"); j=s.index("    keep = t.iloc[te]")
s=s[:i]+"""    past = np.r_[tr, va]
    mids = np.array([act[past][cls[past] == j].mean() for j in range(len(EDGES) - 1)])
    note, PT = dict(minutes_mae_S=float(np.abs(t.z_minutes_s.to_numpy()[te] - act[te]).mean())), {}
    for arm in XX:
        X = XX[arm]
        a, b, nmin = fit(dict(objective='multi:softprob', num_class=len(EDGES) - 1, eta=.06), tr, va, cls, rounds=600)
        PT[arm] = b.predict(xgb.DMatrix(X.iloc[te]))
        note[f'rounds_minutes_{arm}'], note[f'minutes_mae_{arm}'] = nmin, float(np.abs(PT[arm] @ mids - act[te]).mean())
"""+s[j:]
r("act[te].astype(int), pt @ mids","act[te].astype(int), PT['new'] @ mids\n    keep['em_old'] = PT['old'] @ mids")
i=s.index("        # 兩段式"); j=s.index("        # 基準：正式 S 公式")
body=s[i:j].replace("mixture(b, te, pt,","mixture(b, te, PT[arm],")
s=s[:i]+"        D, note[s] = {}, {}\n        for arm in XX:\n            X = XX[arm]\n"+''.join('    '+l+'\n' for l in body.rstrip('\n').split('\n'))+"""            D['two_' + arm], D['direct_' + arm] = dist, nb_pmf(md, kd, YMAX[s])
            D[arm] = (D['two_' + arm] + D['direct_' + arm]) / 2
            note[s][arm] = dict(rounds=[n1, n2], cal_two=q.tolist(), cal_direct=q3.tolist(),
                                gain={k: float(v) for k, v in sorted(b.get_score(importance_type='gain').items(), key=lambda x: -x[1])[:25]})
"""+s[j:]
r("        D = dict(two=dist, direct=nb_pmf(md, kd, YMAX[s]), base=nb_pmf(ms, ks, YMAX[s]), raw=nb_pmf(z[te], zk[te], YMAX[s]))\n        D['avg'] = (D['two'] + D['direct']) / 2\n","        D['base'] = nb_pmf(ms, ks, YMAX[s])\n")
r("mu_two=mean, mu_direct=md, mu_base=ms","mu_base=ms")
i=s.index("        note[s] = dict(rounds"); j=s.index("        print(T, s,")
s=s[:i]+s[j:]
i=s.index("        if T == TESTS[-1] and s == STATS[-1]:"); j=s.index("    info[T] = note")
s=s[:i]+s[j:]
open(N+'/code/train2.py','w').write(s)

s=open(W+'/code/judge.py').read()
r('"""EXP-20261224-47 判決（預先寫死）。judge.py <pred.csv.gz>"""','"""EXP-20261225-01 判決（預先寫死）：加逐球特徵 − 冇逐球特徵，同一批行、同一條線。judge2.py <pred.csv.gz>"""')
r("('avg', 'two', 'direct', 'base', 'raw')","('new', 'old', 'two_new', 'two_old', 'direct_new', 'direct_old', 'base')")
i=s.index("main = delta("); j=s.index("good = main[2]")
s=s[:i]+"""main = delta(g, 'll_new', 'll_old')
print('主判：加逐球 − 冇逐球', show(main))
print('　　　兩段式', show(delta(g, 'll_two_new', 'll_two_old')), '｜直接式', show(delta(g, 'll_direct_new', 'll_direct_old')), '｜整個分佈 nll', show(delta(g, 'nll_new', 'nll_old')))
print('　　　對重新校準 S：加逐球', show(delta(g, 'll_new', 'll_base')), '｜冇逐球', show(delta(g, 'll_old', 'll_base')))
m = g.drop_duplicates(['game_id', 'player_id'])
m = m.assign(e_new=(m.em - m.MIN).abs(), e_old=(m.em_old - m.MIN).abs())
print('　　　上場時間平均誤差（分鐘）', round(m.e_new.mean(), 4), '對', round(m.e_old.mean(), 4), show(delta(m, 'e_new', 'e_old')))
S = {k: delta(d, 'll_new', 'll_old') for k, d in g.groupby('season')}
K = {k: delta(d, 'll_new', 'll_old') for k, d in g.groupby('stat')}
for k, v in [*S.items(), *K.items()]:
    print('　', k, show(v))
"""+s[j:]
r("值得再驗（下一步：2026-27 dev 同正式 p_final 及現有賠率對照）","值得再驗（逐球特徵留低，入最終模型再同正式機率比）")
open(N+'/code/judge2.py','w').write(s)
