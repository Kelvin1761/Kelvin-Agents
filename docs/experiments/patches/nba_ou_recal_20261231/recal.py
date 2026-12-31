"""大細雙邊盤重新校準：擬合（11 月開發期）、逐日向前診斷、確認窗功效。判決程式另開，唔喺呢度睇 12 月。
候選：p大 = σ(a + b·logit(去水雙邊價) + c·logit(傷停版模型 m))，單一截距、四項共用。
現行 O：正式公式 ms2_prob(項目, 單邊「X+」價, 傷停版 m)。"""
import csv, math, os, random, sys, json, collections
from datetime import datetime
from zoneinfo import ZoneInfo
HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.abspath(os.path.join(HERE, *['..'] * 4))
sys.path[:0] = [os.path.join(ROOT, '.agents/skills/nba'), os.path.join(HERE, '../nba_absence_share_20261231'), HERE]
from nba_engine import model as M  # noqa: E402
import judge as J  # noqa: E402
SYD = ZoneInfo('Australia/Sydney')
lg = lambda p: math.log(min(max(p, 1e-4), 1 - 1e-4) / (1 - min(max(p, 1e-4), 1 - 1e-4)))
sg = lambda z: 1 / (1 + math.exp(-z))
ll = lambda p, y: -math.log(p if y else 1 - p)


def fit(rows):
    return J.fit([[1., lg(r['q']), lg(r['m'])] for r in rows], [r['y'] for r in rows])


def cand(w, r):
    return sg(w[0] + w[1] * lg(r['q']) + w[2] * lg(r['m']))


def day_quotes(path):
    """每場鎖最早一份合資格 21 時正式快照；雙邊價只准用快照時間或之前最後一份，冇就剔。回 {(場,名,項目,X+線): (單邊價, 大價, 細價, p_final)}、計數。"""
    obs, two, n = {}, collections.defaultdict(list), collections.Counter()
    for t in open(path):
        if '"model_obs"' not in t and '"ou_two_way"' not in t:
            continue
        x = json.loads(t)
        if x.get('side') != 'over' or x.get('post_tip') or x.get('late_write') or x.get('tip_unknown'):
            continue
        k = (x['game_tag'], x['player'], x['market'], float(x['line']))
        if x['row_type'] == 'model_obs' and x.get('snapshot_role') == 'production':
            obs.setdefault(x['game_tag'], {}).setdefault((x['snapshot_created_at'], x['snapshot_id']), {})[k] = x
        elif x['row_type'] == 'price_obs' and x.get('complement_price'):
            two[k].append((datetime.fromisoformat(x['captured_at']), float(x['price']), float(x['complement_price']), x.get('ou_line')))
    out = {}
    for g, snaps in obs.items():
        ok = sorted((datetime.fromisoformat(a), b, a) for a, b in snaps if datetime.fromisoformat(a).astimezone(SYD).hour == 21)
        if not ok:
            n['冇 21 時快照場次'] += 1
            continue
        at, sid, raw = ok[0]
        for k, x in snaps[raw, sid].items():
            q = [z for z in two.get(k, []) if z[0] <= at and z[3] == k[3] - .5]
            if not q:
                n['快照前冇雙邊價'] += 1
            elif not x.get('price_at_model'):
                n['冇單邊價'] += 1
            else:
                out[k] = (float(x['price_at_model']), *max(q)[1:3], x.get('p_final'))
    return out, n


def load(folder, ledger):
    exp = {(r['date'], r['player'], r['stat'], r['line']): r for r in csv.DictReader(open(os.path.join(folder, 'expected.csv'))) if r['reason'] == 'ok'}
    Q, n = {}, collections.Counter()
    for d in sorted({k[0] for k in exp}):
        assert '2026-10-21' <= d <= '2026-11-30' and d not in J.HOLD
        Q[d], c = day_quotes(os.path.join(ledger, d + '.jsonl')); n += c
    out = []
    for r in csv.DictReader(open(os.path.join(folder, 'lines_L.csv'))):
        e = exp[r['date'], r['player'], r['stat'], r['line']]
        z = Q[r['date']].get((r['game'], e['name'], r['stat'].lower(), float(r['line']) + .5))
        if not z:
            n['剔走線'] += 1
            continue
        mp, o, u, pf = z; m = float(r['m'])
        n['價同舊口徑唔同'] += (o, u) != (float(r['over']), float(r['under']))
        out.append(dict(d=r['date'], s=r['stat'], y=int(r['y']), o=o, u=u, q=(1 / o) / (1 / o + 1 / u), m=m, pf=pf, off=M.ms2_prob(r['stat'], mp, m)))
    print(f'{len(out)} 條線、{len({r["d"] for r in out})} 日；{dict(n)}')
    return out


def boot(rows, f, B=4000, days=None, seed=11, shift=0.):
    g = collections.defaultdict(lambda: [0., 0])
    for r in rows:
        g[r['d']][0] += f(r); g[r['d']][1] += 1
    v = list(g.values()); rng = random.Random(seed); n = days or len(v); b = []
    for _ in range(B):
        s = rng.choices(v, k=n); b.append(sum(x[0] for x in s) / sum(x[1] for x in s))
    b.sort(); return sum(x[0] for x in v) / sum(x[1] for x in v), b[int(.025 * B)], b[int(.975 * B) - 1], v


if __name__ == '__main__':
    R = load(sys.argv[1], sys.argv[2]); w = fit(R); print('凍結係數（11 月全部）', [round(x, 4) for x in w])
    days = sorted({r['d'] for r in R}); W = []
    for d in days[10:]:
        k = fit([r for r in R if r['d'] < d]); W += [{**r, 'c': cand(k, r)} for r in R if r['d'] == d]
    f = lambda a: '%+.5f [%+.5f,%+.5f]' % a[:3]
    print('逐日向前', len(W), '條', len(days) - 10, '日')
    d0 = boot(W, lambda r: ll(r['c'], r['y']) - ll(r['off'], r['y'])); print(' 候選 − 現行', f(d0)); print(' 候選 − 淨市場', f(boot(W, lambda r: ll(r['c'], r['y']) - ll(r['q'], r['y']))))
    for n, k in (('候選', 'c'), ('現行', 'off'), ('淨市場', 'q')): print(f' {n} 估大−實際', f(boot(W, lambda r: r[k] - r['y'])))
    z = [r for r in W if r['pf']]; print(' 候選 − 當時 p_final（大細 SGM 用，只報）', len(z), f(boot(z, lambda r: ll(r['c'], r['y']) - ll(r['pf'], r['y']))))
    for e in (.03, .05):
        for n, k in (('候選', 'c'), ('現行', 'off')):
            z = [r for r in W if abs(r[k] - r['q']) >= e]
            if z: print(f' {n} 優勢≥{e:.0%}: {len(z)} 注、買細 {sum(r[k] < r["q"] for r in z)}')
    # 功效：確認窗 N 日、真效果 = 開發期點估計／其一半
    v = d0[3]; mu = d0[0]; tot = sum(x[1] for x in v); res = [(a - mu * n, n) for a, n in v]
    rng = random.Random(3)
    for N in (60, 90):
        for frac in (1, .5):
            ok = 0
            for _ in range(200):
                s = [(a + mu * frac * n, n) for a, n in rng.choices(res, k=N)]; b = sorted(sum(x[0] for x in t) / sum(x[1] for x in t) for t in (rng.choices(s, k=N) for _ in range(200)))
                ok += b[194] < 0
            print(f' 功效 {N} 日、效果 ×{frac}: {ok / 200:.0%}')
