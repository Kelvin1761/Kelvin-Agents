"""K28：大細盤精選跨場 multi（描述性；v2 門檻係事後揀，每日總注 1 單位平均分俾全部組合）。"""
import itertools, json, pathlib, random, statistics as st, sys
src=pathlib.Path('docs/experiments/patches/nba_featured_v2/backtest.py').resolve(); S=pathlib.Path(sys.argv[1])  # scratch 輸出位
code=src.read_text().replace("published=json.loads(DUMP.read_text())","published=[]").replace("if __name__=='__main__': main()","").replace("    OUT.write_text(","    globals()['ROWS']=rows; globals()['DAYS']=days\n    OUT.write_text(")
g={'__file__':str(src),'__name__':'bt'}; exec(compile(code,str(src),'exec'),g); g['OUT']=S/'bt.md'; g['main']()
rows,days=g['ROWS'],g['DAYS']
(S/'rows.json').write_text(json.dumps(rows,ensure_ascii=False,default=str))
rnd=random.Random(20261222); draws=[[rnd.choice(days) for _ in days] for _ in range(2000)]
print('\n規則 | 種類 | 張／日 | 中 | 平均賠率 | ROI | 95% CI')
for name in ('v1','v2@0.5 唔換'):
    by={d:[r for r in rows[name] if r['day']==d and r['state'] in('won','lost')] for d in days}
    def edge(r): return r['legs'][0].get('edge') or 0
    for k in (1,2,3):
        for mode in ('全部組合',):
            if k==1 and mode!='全部組合': continue
            t={}
            for d,rr in by.items():
                rr=sorted(rr,key=edge,reverse=True)
                cs=[rr[:k]] if mode.startswith('頭') and len(rr)>=k else list(itertools.combinations(rr,k)) if mode=='全部組合' else []
                out=[]
                for c in cs:
                    o=1
                    for r in c:o*=r['odds']
                    out.append((o,all(r['state']=='won' for r in c)))
                # 每日總注固定 1 單位，避免多場日主導
                t[d]=out
            def roi(ds):
                v=[st.mean(o*w-1 for o,w in t[d]) for d in ds if t[d]]; return st.mean(v) if v else float('nan')
            n=[x for d in days for x in t[d]]; b=sorted(x for x in map(roi,draws) if x==x)
            print(f"{name} | {k} 腳 {mode} | {len(n)}/{sum(bool(v) for v in t.values())} 日 | {sum(w for _,w in n)} | {st.mean(o for o,_ in n):.2f} | {roi(days):+.1%} | [{b[50]:+.1%}, {b[-50]:+.1%}]")
