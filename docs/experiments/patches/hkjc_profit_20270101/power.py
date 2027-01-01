"""獨贏池推算 p 對 QIN 池自己機率 q：若 p 係真、或真相係兩者中間，要幾多場先量到（唔讀賽果）。"""
import io, contextlib, numpy as np
src = open("crosspool.py").read().replace("        n += 1; E = {}", "        n += 1; E = {}; KEEP.append(got)")
KEEP = []; g = {"KEEP": KEEP, "__name__": "x"}
with contextlib.redirect_stdout(io.StringIO()): exec(compile(src, "crosspool", "exec"), g)
rng = np.random.default_rng(7); P = []
for got in KEEP:
    win, x = got["pre"]; p = g["probs"](win)["QIN"]; o = {tuple(int(z) for z in c.split(",")): v for c, v in x["QIN"]["odds"].items()}
    k = [c for c in p if g["ok"](o.get(c))]; a = np.array([p[c] for c in k]); q = np.array([1 / o[c] for c in k]) ** 1.05
    P.append((a / a.sum(), q / q.sum()))
print("場", len(P), "KL(p|q) 平均 %.4f" % np.mean([(a * np.log(a / q)).sum() for a, q in P]))
for share in (1., .5, .25):
    for N in (150, 300, 600, 1200):
        hit = 0
        for _ in range(400):
            v = []
            for i in rng.integers(0, len(P), N):
                a, q = P[i]; t = share * a + (1 - share) * q; c = rng.choice(len(t), p=t / t.sum()); m = np.sqrt(a * q); m /= m.sum()
                v.append(np.log(m[c] / q[c]))
            v = np.array(v); hit += v.mean() - 1.96 * v.std() / N ** .5 > 0
        print(f"獨贏池佔真相 {share:.0%} {N} 場 過關機會 {hit/4:.0f}%")
