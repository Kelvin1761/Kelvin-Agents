"""同一件事（球員 stat ≥ n）喺 Sportsbet 唔同盤嘅價；同埋最好大＋最好細嘅抽水。"""
import json,re,sys,collections,statistics as st
N={'Points':'P','Rebounds':'R','Assists':'A','Made Threes':'T','Threes':'T','Pts + Reb + Ast':'PRA','Pts + Reb':'PR','Pts + Ast':'PA','Reb + Ast':'RA','Steals':'S','Blocks':'B'}
def load(f):
    q=collections.defaultdict(lambda:collections.defaultdict(list)); seen=set()
    for g,ms in json.load(open(f)).items():
        for m in ms:
            if m['id'] in seen or m.get('statusCode')!='A': continue
            seen.add(m['id']); n=m['name']
            for s in m['selections']:
                if s.get('statusCode')!='A' or not (s.get('price') or {}).get('winPrice'): continue
                o=1+s['price']['winPriceNum']/s['price']['winPriceDen'] if s['price'].get('winPriceDen') else s['price']['winPrice']
                a=re.fullmatch(r'(.+) - (Alt )?(.+)',n); b=re.fullmatch(r'To (?:Score|Record) (\d+)\+ (.+)',n) or re.fullmatch(r'(\d+)\+ (Made Threes)',n)
                if a and a[3] in N:
                    t=re.fullmatch(r'(.+) (Over|Under)(?: ([\d.]+))?',s['name'])
                    if not t: continue
                    l=float(t[3] or s['unformattedHandicap']); q[(a[1],N[a[3]],l)][t[2]].append((round(o,3),'Alt' if a[2] else 'OU',m['sameGameMultiEnabled']))
                elif b and b[2] in N: q[(s['name'].strip(),N[b[2]],int(b[1])-.5)]['Over'].append((round(o,3),'里程碑',m['sameGameMultiEnabled']))
    return q
if __name__=='__main__':
    for f in sys.argv[1:]:
        q=load(f); print(f.split('/')[-1],'事件',len(q)); r=collections.defaultdict(list); vig=collections.defaultdict(list); v2=collections.defaultdict(list)
        for k,v in q.items():
            o=v['Over']
            if len(o)>1:
                d={x[1]:x[0] for x in o}; r[tuple(sorted(d))].append((max(d.values())/min(d.values()),k,d))
            if o and v['Under']:
                ou=[x[0] for x in o if x[1]=='OU']; u=max(x[0] for x in v['Under'])
                if ou: vig[k[1]].append(1/ou[0]+1/u-1); v2[k[1]].append(1/max(x[0] for x in o)+1/u-1)
        for a,b in r.items(): print(' 重複',a,len(b),'價差中位',round(st.median(x[0] for x in b),3),'最大',[(round(x[0],3),x[1],x[2]) for x in sorted(b,key=lambda t:-t[0])[:3]])
        for k in vig: print(' 抽水',k,len(vig[k]),round(st.mean(vig[k]),4),'揀最好大',round(st.mean(v2[k]),4),'最低',round(min(v2[k]),4))
        print(' 可砌 SGM',collections.Counter((k[1],x[1],x[2]) for k,v in q.items() for z in v.values() for x in z if k[1] not in'SB').most_common(24))
