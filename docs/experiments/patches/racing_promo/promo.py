"""獨贏「跑第 2（或 2／3）退 Bonus Bet」：按賽前價位×匹數×模型排名計普通同連退款 ROI。
AU = 朝早 10:30 前 Sportsbet 價（只用語料頭 85% 賽日，尾 15% 唔讀結果）；HKJC dev 四季最終賠率只做市場結構對照。
用法：promo.py au BASE.json ｜ promo.py hkjc base.jsonl"""
import sys
from datetime import date
from pathlib import Path
import numpy as np
ROOT = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(ROOT / '.agents/skills/shared_racing/scripts'), str(ROOT / '.agents/skills/au_racing/au_wong_choi_auto/scripts'),
                str(ROOT), str(ROOT / '.agents/scripts')]
import market_ruler as mr
V = .7
plat, path = sys.argv[1:3]
races = mr._load(path, plat)
key = 'sp'
if plat == 'au':
    import au_early_prices as ep
    days = sorted({r['date'] for r in races})
    cut = days[int(len(days) * .85)]
    races = [r for r in races if r['date'] < cut]
    print('賽日', days[0], '→ <', cut, ep.attach(races))
    key = 'early'
else:
    races = [r for r in races if '2020-08' < r['date'] < '2024-08']
rows, nr = [], 0
for r in races:
    x = r['rows']
    p = [h.get(key) for h in x]
    if len(x) < 5 or any(not isinstance(v, (int, float)) or v <= 1 for v in p) or sum(int(h['pos']) == 1 for h in x) != 1:
        continue
    q = 1 / np.array(p, float)
    q /= q.sum()
    ab = np.array([float(h['ability']) for h in x])
    rk = (-ab).argsort().argsort() + 1
    fr = (-q).argsort(kind='stable').argsort() + 1
    second = [sum(q[j] * q[i] / (1 - q[j]) for j in range(len(q)) if j != i) for i in range(len(q))]
    nr += 1
    for i, h in enumerate(x):
        rows.append((r['date'], p[i], len(x), rk[i], fr[i], int(h['pos']), q[i], second[i], date.fromisoformat(r['date']).weekday() == 5, int(r['race'])))
D = np.array([a[0] for a in rows])
o, n, rk, fr, pos, q, s2, sat, rno = (np.array([a[i] for a in rows], float) for i in range(1, 10))
plain = np.where(pos == 1, o - 1, -1.)
r2 = plain + np.where(pos == 2, V, 0)
r23 = plain + np.where((pos == 2) | (pos == 3), V, 0)
u, inv = np.unique(D, return_inverse=True)
W = np.random.default_rng(20261222).multinomial(len(u), np.ones(len(u)) / len(u), 2000)
mid = u[len(u) // 2]


def ci(m, v):
    a = np.bincount(inv[m], v[m], len(u))
    c = np.bincount(inv[m], minlength=len(u))
    b = W @ a / np.maximum(W @ c, 1)
    return f"{v[m].mean():+.1%} [{np.quantile(b, .025):+.1%},{np.quantile(b, .975):+.1%}]"


def show(name, m):
    if m.sum() < 60:
        return print(f'{name}: {m.sum()} 注（太少）')
    a, b = m & (D < mid), m & (D >= mid)
    print(f"{name}: {m.sum()} 注 均價 {o[m].mean():.2f} 勝 {(pos[m] == 1).mean():.1%} 第2 {(pos[m] == 2).mean():.1%}（市場估 {s2[m].mean():.1%}）"
          f" 第3 {(pos[m] == 3).mean():.1%}｜普通 {ci(m, plain)}｜退第2 {ci(m, r2)} 前 {r2[a].mean():+.1%} 後 {r2[b].mean():+.1%}"
          f"｜退2/3 {ci(m, r23)} 前 {r23[a].mean():+.1%} 後 {r23[b].mean():+.1%}")


print(nr, '場', len(rows), '匹', len(u), '賽日')
BANDS = ((1, 2), (2, 3), (3, 4), (4, 6), (6, 9), (9, 15), (15, 31), (31, 9999))
for lo, hi in BANDS:
    show(f'價 {lo}–{hi}', (o >= lo) & (o < hi))
print('— 8 匹或以上')
for lo, hi in BANDS[:6]:
    show(f'8匹+ 價 {lo}–{hi}', (n >= 8) & (o >= lo) & (o < hi))
print('— 價 2–6 按匹數')
for a, b in ((5, 7), (8, 10), (11, 30)):
    show(f'匹數 {a}–{b}', (o >= 2) & (o < 6) & (n >= a) & (n <= b))
print('— 每場一注')
for k in (1, 2, 3):
    show(f'市場第{k}熱門', fr == k)
show('模型第1', rk == 1)
show('模型第1 而價 2–6', (rk == 1) & (o >= 2) & (o < 6))
show('模型第1兼市場頭2', (rk == 1) & (fr <= 2))
show('市場第1、模型頭3', (fr == 1) & (rk <= 3))
show('市場第1、模型唔喺頭3', (fr == 1) & (rk > 3))
if plat == 'au':
    print('— 星期六頭六場')
    s = (sat == 1) & (rno <= 6)
    for name, m in (('市場第1', fr == 1), ('市場第2', fr == 2), ('模型第1', rk == 1), ('價 2–4', (o >= 2) & (o < 4)), ('價 4–9', (o >= 4) & (o < 9))):
        show('六·頭六場 ' + name, s & m)
    print('— 建議規則：市場第1熱門（按價）')
    for lo, hi in ((1, 2), (2, 3), (3, 4), (4, 9)):
        show(f'熱門 價 {lo}–{hi}', (fr == 1) & (o >= lo) & (o < hi))
    rule = (fr == 1) & (o < 4)
    show('熱門而價 <4', rule)
    show('熱門而價 <4 星期六頭六場', rule & s)
    show('熱門而價 <4 其他', rule & ~s)
    for V in (.65, .75):
        print(f'  退款值 {V:.0%}：退第2', ci(rule, plain + np.where(pos == 2, V, 0)), '｜退2/3', ci(rule, plain + np.where((pos == 2) | (pos == 3), V, 0)))
    print('— 實際條款（Kelvin 12-22）：8 匹或以上退第 2／3，少過 8 匹只退第 2')
    V = .7
    rt = plain + np.where((pos == 2) | ((pos == 3) & (n >= 8)), V, 0)
    def line(name, m):
        a, b = m & (D < mid), m & (D >= mid)
        print(f'{name}: {m.sum()} 注 勝 {(pos[m] == 1).mean():.1%}｜普通 {ci(m, plain)}｜實際退款 {ci(m, rt)} 前 {rt[a].mean():+.1%} 後 {rt[b].mean():+.1%}')
    for name, m in (('熱門 <4 全部', rule), ('　8 匹+', rule & (n >= 8)), ('　5–7 匹', rule & (n < 8)), ('　8 匹+ 價 <2', rule & (n >= 8) & (o < 2)),
                    ('　8 匹+ 價 2–3', rule & (n >= 8) & (o >= 2) & (o < 3)), ('　8 匹+ 價 3–4', rule & (n >= 8) & (o >= 3)),
                    ('　5–7 匹 價 <2', rule & (n < 8) & (o < 2)), ('　5–7 匹 價 2–4', rule & (n < 8) & (o >= 2)),
                    ('星期六頭六場 8 匹+', rule & s & (n >= 8)), ('星期六頭六場 5–7 匹', rule & s & (n < 8)),
                    ('第 2 熱門 <6、8 匹+', (fr == 2) & (o < 6) & (n >= 8))):
        line(name, m)
    print('— 每日只得一注：8 匹或以上、<4 熱門入面揀一隻')
    m0 = rule & (n >= 8)
    gap = np.zeros(len(o))
    for name, score in (('價最低', o), ('價最接近 2.5', np.abs(o - 2.5)), ('價最高（<4）', -o)):
        idx = [np.flatnonzero(m0 & (D == d)) for d in u]
        pickm = np.zeros(len(o), bool)
        pickm[[i[np.argmin(score[i])] for i in idx if len(i)]] = True
        line(name, pickm)
    print('— 8 匹或以上熱門，按價錢分段（探索）')
    for a, b in ((1.0, 1.6), (1.6, 2.0), (2.0, 2.5), (2.5, 3.0), (3.0, 4.0)):
        line(f'{a:.1f}–{b:.1f}', m0 & (o >= a) & (o < b))
