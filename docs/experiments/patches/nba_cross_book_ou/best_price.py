"""單注：已決定落 Sportsbet 價，換去 Ladbrokes 同線同邊高幾多？best_price.py <price.py 輸出>"""
import collections, glob, json, os, statistics as st, sys
sys.path[:0] = ['/Users/imac/wongchoi-scheduler/.agents/skills/nba', '/Users/imac/wongchoi-scheduler/.agents/scripts']
from nba_identity import cross_book_key as K
R = [r for r in json.load(open(sys.argv[1])) if r['sl'] == r['ll']]
def show(n, g): print(n, len(g), 'Ladbrokes 較高', f"{sum(x > .0005 for x in g)/len(g):.0%}", '揀高平均多', f"{st.mean(max(x, 0) for x in g):.2%}", '高 3% 以上', f"{sum(x >= .03 for x in g)/len(g):.0%}") if g else print(n, 0)
show('全部大', [r['lo']/r['so']-1 for r in R]); show('全部細', [r['lu']/r['su']-1 for r in R])
D = collections.defaultdict(list)
for r in R: D[(r['day'], K(r['player']), str(r['m']).upper().replace('FG3M', '3PM'), r['sl'])].append(r)
g = []; n = 0; days = {r['day'] for r in R}
for f in glob.glob(os.path.expanduser('~/WongChoiData/Wong Choi NBA Analysis/* NBA Analysis/Game_*market_legs.json')):
    day = os.path.basename(os.path.dirname(f))[:10]
    if day not in days: continue
    x = json.load(open(f)).get('featured')
    for x in ([x] if isinstance(x, dict) else x or []):
        n += 1; m = {'PTS': 'PTS', 'REB': 'REB', 'AST': 'AST', 'FG3M': '3PM', '3PM': '3PM'}[x['market'].upper()]; h = D.get((day, K(x['player']), m, float(x['ou_line'])))
        if h: r = h[-1]; g.append(r['lo']/r['so']-1 if x['side'] == 'over' else r['lu']/r['su']-1)
print('精選', n); show('精選有同線 Ladbrokes', g)
