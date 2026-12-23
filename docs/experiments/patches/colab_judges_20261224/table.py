"""逐匹頭三 log-loss 對照（賽日 bootstrap）。
消融：table.py ablation <pred.csv> ；澳洲因素：table.py factor <pred_placebo.csv> <pred_real.csv>（先睇雜訊，功效唔夠就唔開 real）"""
import sys
import numpy as np, pandas as pd
rng = np.random.default_rng(20261224)


def load(path):
    d = pd.read_csv(path); d = d.rename(columns={"race": "race_id", "n": "horse_no", "p": "p_top3"}); hk = "finish_pos" not in d
    if hk:
        import glob
        f = pd.concat([pd.read_csv(q, usecols=["race", "n", "pos"]) for q in glob.glob("/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/hkjc-ablation-20261223/features_*.csv")])
        d = d.merge(f.rename(columns={"race": "race_id", "n": "horse_no", "pos": "finish_pos"}), on=["race_id", "horse_no"], how="left", validate="many_to_one")
    c = d.groupby(["arm", "seed"]).size(); assert c.nunique() == 1 and c.groupby("arm").size().eq(3).all(), "種子／版本未齊"
    k = d.pivot(index=["race_id", "horse_no"], columns=["arm", "seed"], values="p_top3"); assert k.notna().all().all(), "各版本／種子嘅馬唔一致"
    load.raw = d; return d.groupby(["arm", "race_id", "date", "horse_no", "finish_pos"], as_index=False, dropna=False)[[k for k in ("p_top3", "p_win") if k in d]].mean()


def loss(d):
    d = d[d.finish_pos.notna()]
    p = d.p_top3.clip(1e-4, 1 - 1e-4); y = d.finish_pos <= 3
    return d.assign(l=-np.where(y, np.log(p), np.log(1 - p))).pivot(index=["date", "race_id", "horse_no"], columns="arm", values="l")


def boot(x, days):
    g = pd.DataFrame({"x": x.to_numpy(), "d": days}).groupby("d").x.agg(["sum", "count"]).to_numpy(float); w = rng.integers(0, len(g), (10000, len(g)))
    b = g[w, 0].sum(1) / g[w, 1].sum(1); return x.mean(), np.quantile(b, .025), np.quantile(b, .975), b.std()


def win(d, a, b):
    q = d.assign(s=d.p_win / d.groupby(["arm", "race_id"]).p_win.transform("sum")); q = q[q.finish_pos == 1]
    v = q.assign(l=-np.log(q.s.clip(1e-6))).groupby(["date", "race_id", "arm"]).l.mean().unstack()      # 全場做分母；平頭取平均
    x = (v[a] - v[b]).dropna(); return boot(x, x.index.get_level_values(0))


show = lambda n, r: print(f"{n:<20} {r[0]:+.5f} [{r[1]:+.5f}, {r[2]:+.5f}]")
if sys.argv[1] == "ablation":
    d = load(sys.argv[2]); L = loss(d); days = L.index.get_level_values(0); print("匹", len(L), "日", len(set(days)), "｜正＝拆走之後變差（有獨立資訊）")
    raw = load.raw; per = raw.fold if "fold" in raw else pd.to_datetime(raw.date).map(lambda t: t.year - (t.month < 8)); raw = raw.assign(per=per)
    au = "p_win" in d; m = (lambda q, a, b: win(q, a, b)) if au else (lambda q, a, b: (lambda l: boot(l[a] - l[b], l.index.get_level_values(0)))(loss(q)))
    mean = lambda q: q.groupby(["arm", "race_id", "date", "horse_no", "finish_pos"], as_index=False, dropna=False)[[c for c in ("p_top3", "p_win") if c in q]].mean()
    P = [mean(q) for _, q in raw.groupby("per")]; S = [mean(q) for _, q in raw.groupby("seed")]
    print("主指標：" + ("每場頭馬 log-loss" if au else "每匹頭三 log-loss") + f"｜括號＝{len(P)} 段時間／3 個種子入面幾多個變差")
    pairs = [("O 對 N（有無總分）", "N", "O"), *((k, k, "N") for k in L if k not in "ON")]; R = [(n, m(d, a, b), a, b) for n, a, b in pairs]
    for n, r, a, b in [R[0], *sorted(R[1:], key=lambda q: -q[1][0])]:
        show(n, r); print(" " * 20, f"（{sum(m(q, a, b)[0] > 0 for q in P)}/{len(P)}，{sum(m(q, a, b)[0] > 0 for q in S)}/3）", "" if not au else "頭三 %+.5f [%+.5f, %+.5f]" % boot(L[a] - L[b], days)[:3])
else:
    from math import erf
    d = load(sys.argv[2]); L = loss(d); days = L.index.get_level_values(0); sd = np.mean([boot(L[k] - L.O, days)[3] for k in ("P1", "P2")])
    power = .5 * (1 + erf((.001 / sd - 1.96) / 2 ** .5)); print("匹", len(L), "日", len(set(days)), f"雜訊 SD {sd:.5f}｜真差 −0.0010 量到嘅機會 {power:.0%}")
    if power < .5: print("判決：樣本分唔到（冇開真結果）"); sys.exit()
    r = pd.concat([d, load(sys.argv[3])]); c = r.pivot(index=["race_id", "horse_no"], columns="arm", values="p_top3"); assert set(c) == {"O", "P1", "P2", "A"} and c.notna().all().all(), "真欄位同打亂版嘅馬唔一致"; L = loss(r); a, p1, p2 = boot(L.A - L.O, days), boot(L.A - L.P1, days), boot(L.A - L.P2, days)
    w = win(r, "A", "O"); show("A 對 O 頭三", a); show("A 對打亂 1", p1); show("A 對打亂 2", p2); show("A 對 O 頭馬", w)
    print("判決：" + ("值得再驗" if a[2] < 0 and p1[0] < 0 and p2[0] < 0 and w[1] <= 0 else "REJECT"))
