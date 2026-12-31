"""描述：現行底公式自稱優勢 ≥5pp 嘅雙邊線，預計對實中同 ROI（同 recal.py 同一批線）。"""
import sys
from recal import load, boot
R = load(sys.argv[1], sys.argv[2]); f = lambda a: '%+.1f%% [%+.1f,%+.1f]' % tuple(100 * x for x in a[:3])
for e in (.03, .05):
    z = []
    for r in R:
        g = r['off'] - r['q']
        if abs(g) < e: continue
        un = g < 0; h = 1 - r['y'] if un else r['y']; pr = r['u'] if un else r['o']
        z.append({**r, 'p': 1 - r['off'] if un else r['off'], 'k': 1 - r['q'] if un else r['q'], 'h': h, 'roi': pr - 1 if h else -1})
    n = len(z); print(f'優勢≥{e:.0%}: {n} 注 預計 {sum(x["p"] for x in z)/n:.1%} 市場 {sum(x["k"] for x in z)/n:.1%} 實中 {sum(x["h"] for x in z)/n:.1%}；預計−實中', f(boot(z, lambda r: r['p'] - r['h'])), '實中−市場', f(boot(z, lambda r: r['h'] - r['k'])), 'ROI', f(boot(z, lambda r: r['roi'])))
