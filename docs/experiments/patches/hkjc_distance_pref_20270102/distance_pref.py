"""香港逐駒路程偏好（Benter DP6A 重開）本機研究腳本。Python 3.9。

兩段，輸入一律用參數傳路徑：
  power  只印樣本數、覆蓋、真候選逐賽日差嘅 SE 同改善 .0005／.001 時嘅功效；
         唔印方向、點估計、係數、逐季差。
  judge  先計功效；.001 功效 < 50% 即停單（exit 3），唔印結果。過咗先印主判準同 ΔR² 副報。

固定窗 2020-09-01 至 2024-07-31；任何輸入一遇到窗外日期即停（唔會讀落去）。
唔寫任何檔；結果印 stdout（JSON）。
"""
import argparse
import csv
import gzip
import json
import math
import re
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

# 官方出賽狀態同名次：跟 EXP-20270102-08 local_data.py 用同一批正式 helper（只讀，唔改）。
_HK = Path(__file__).resolve().parents[4] / ".agents/skills/hkjc_racing"
sys.path[:0] = [str(_HK / "hkjc_daily_auto"), str(_HK / "hkjc_race_extractor/scripts"),
                str(_HK / "hkjc_wong_choi_auto/scripts")]
from hkjc_result_position import result_position  # noqa: E402
from hkjc_pit_sections_build import official_start_price  # noqa: E402

START, END = "2020-09-01", "2024-07-31"
BLIND_FROM = "2023-09-01"            # D27 clean-refit/2023 末季 F2 pos 遮蓋
UNPLACED = 99                        # 實際出賽但冇名次（同 -08 一樣記 99）
BLEND_CAVEAT = ("正式混合比重由 2021/22–2023/24 三季合併擬合，用過評估季（2022/23、2023/24）結果；"
                "今次比較屬 dev 篩選，唔係完全逐季樣本外，偏差幅度未量。")
SEASONS = (2020, 2021, 2022, 2023)   # 季 = 九月起；2020 = 2020/21
RESID_SEASONS = (2021, 2022, 2023)   # 有更早完整季可擬合第一段 → 有樣本外殘差
BETA_FIRST = 2021                    # 加入係數最早可用嘅訓練季（2020/21 冇殘差）
EVAL_SEASONS = (2022, 2023)          # 實際有效評估季
SEED = 20270102
REPS = 2000
L2 = 1.0
SCALE_M = 400.0
SHRINK_K = 5.0
CLIP = 3.0
MIN_PAST = 3
MIN_FIELD = 4
GAINS = (0.0005, 0.001)
GATE_GAIN, GATE_POWER = 0.001, 0.5
Z975 = 1.959963984540054
DIST_PATTERN = re.compile(r"dist|trip|路程|途程|距離|增程|減程", re.I)
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
ID_RE = re.compile(r"^(\d+)(?:\.0+)?$")
KEY_COLS = ("date", "meeting", "number", "n", "race", "id", "sp", "status")


class StopError(Exception):
    """輸入或者協議唔符合；即停，唔出判決。"""


# ---------------------------------------------------------------- 讀入同核對

def _open(path):
    path = Path(path)
    if path.suffix == ".gz":
        return gzip.open(path, "rt", encoding="utf-8", newline="")
    return path.open(encoding="utf-8", newline="")


def check_day(day, where):
    if not isinstance(day, str) or not DATE_RE.match(day):
        raise StopError(f"{where}：日期格式唔啱 {day!r}")
    try:
        date.fromisoformat(day)
    except ValueError:
        raise StopError(f"{where}：日期無效 {day!r}")
    if not START <= day <= END:
        raise StopError(f"{where}：窗外資料 {day}，即停（唔准讀 holdout／窗外）")
    return day


def season_of(day):
    return int(day[:4]) - (int(day[5:7]) < 9)


def as_int(value, where):
    text = str(value).strip() if value is not None else ""
    m = ID_RE.match(text)
    if not m:
        raise StopError(f"{where}：缺值或者唔係整數 {value!r}")
    return int(m.group(1))


def as_float(value, where, allow_nan=True):
    text = "" if value is None else str(value).strip()
    if text == "" or text.lower() == "nan":
        if allow_nan:
            return math.nan
        raise StopError(f"{where}：缺值")
    try:
        x = float(text)
    except ValueError:
        raise StopError(f"{where}：唔係數字 {value!r}")
    if math.isinf(x) or (math.isnan(x) and not allow_nan):
        raise StopError(f"{where}：無限或者缺值 {value!r}")
    return x


def read_formal(path):
    """正式混合回放 JSONL。保留全部馬（冇名次記 99）；邊匹出賽由官方 status 決定，唔由名次決定。"""
    rows, races, unplaced = [], set(), 0
    with _open(path) as stream:
        for k, line in enumerate(stream, 1):
            if not line.strip():
                continue
            r = json.loads(line)
            where = f"formal 第{k}行"
            day = check_day(r.get("date"), where)
            if r.get("race_date_mismatch"):
                raise StopError(f"{where}：race_date_mismatch")
            meeting, number = str(r.get("meeting", "")), as_int(r.get("race"), where + " race")
            if not meeting.startswith(day):
                raise StopError(f"{where}：meeting 同日期唔夾")
            if (day, meeting, number) in races:
                raise StopError(f"{where}：重複場次")
            races.add((day, meeting, number))
            placed, ns = 0, set()
            for h in r.get("horses", []):
                n = as_int(h.get("n"), where + " n")
                if n in ns:
                    raise StopError(f"{where}：重複馬號 {n}")
                ns.add(n)
                pos = h.get("pos")
                if pos in (None, "", 0) or isinstance(pos, bool):
                    pos = UNPLACED
                    unplaced += 1
                else:
                    pos = as_int(pos, where + " pos")
                    if not 1 <= pos < UNPLACED:
                        raise StopError(f"{where}：名次唔啱 {pos}")
                    placed += 1
                raw = as_float(h.get("raw"), where + f" 馬號{n} raw", allow_nan=False)
                rows.append((day, meeting, number, n, raw, pos))
            if r.get("field") != placed:
                raise StopError(f"{where}：field {r.get('field')} ≠ 有名次匹數 {placed}")
    df = pd.DataFrame(rows, columns=["date", "meeting", "number", "n", "raw", "formal_pos"])
    return df, {"formal_races": len(races), "formal_unplaced_rows": unplaced}


def norm_race(value, where):
    """race id：整數樣（"3"、"3.0"）統一做 "3"；其他非空字串原樣。"""
    text = "" if value is None else str(value).strip()
    if not text:
        raise StopError(f"{where}：缺值")
    m = ID_RE.match(text)
    return str(int(m.group(1))) if m else text


def read_keys(path, keep_price):
    rows, seen_a, seen_b = [], set(), set()
    with _open(path) as stream:
        rd = csv.DictReader(stream)
        missing = set(KEY_COLS) - set(rd.fieldnames or [])
        if missing:
            raise StopError(f"keys 缺欄 {sorted(missing)}")
        for k, r in enumerate(rd, 2):
            where = f"keys 第{k}行"
            day = check_day(r["date"], where)
            meeting = r["meeting"]
            if not meeting.startswith(day):
                raise StopError(f"{where}：meeting 同日期唔夾")
            number, n = as_int(r["number"], where + " number"), as_int(r["n"], where + " n")
            race = norm_race(r["race"], where + " race")
            horse = (r["id"] or "").strip()
            if not horse:
                raise StopError(f"{where}：缺馬匹身份")
            a, b = (day, meeting, number, n), (day, race, n)
            if a in seen_a or b in seen_b:
                raise StopError(f"{where}：重複鍵 {a}／{b}")
            seen_a.add(a)
            seen_b.add(b)
            sp = as_float(r["sp"], where + " sp") if keep_price else math.nan
            status = (r["status"] or "").strip()
            try:   # 同 -08：官方 status 分出賽／退出；judge 段順手核 status 同賠率有冇矛盾
                _, started, _ = official_start_price(dict(pos=status, win_odds=None if math.isnan(sp) else sp))
            except ValueError as e:
                raise StopError(f"{where}：官方 status／賠率唔啱 {status!r}（{e}）")
            label = result_position(status) or UNPLACED
            rows.append((day, meeting, number, n, race, horse, sp, bool(started), int(label)))
    return pd.DataFrame(rows, columns=["date", "meeting", "number", "n", "race", "id", "sp", "started", "label"])


def read_exclude(path):
    if path is None:
        return set()
    with open(path, encoding="utf-8") as stream:
        return {s.split("#", 1)[0].strip() for s in stream} - {""}


def feature_columns(header, distance_col, exclude):
    unknown = exclude - set(header)
    if unknown:
        raise StopError(f"exclude 有唔存在嘅欄 {sorted(unknown)}")
    if distance_col not in header:
        raise StopError(f"F2 冇路程欄 {distance_col}")
    used, dropped = [], []
    for c in header:
        if c in ("date", "race", "n", "pos"):
            continue
        if c.startswith("x_") and c != distance_col and c not in exclude and not DIST_PATTERN.search(c):
            used.append(c)
        else:
            dropped.append(c)
    if not used:
        raise StopError("第一段冇可用因素")
    return used, dropped


def read_features(paths, distance_col, exclude):
    header, rows, seen = None, [], set()
    for path in paths:
        with _open(path) as stream:
            rd = csv.reader(stream)
            head = next(rd)
            if header is None:
                header = head
                for c in ("date", "race", "n", "pos"):
                    if c not in header:
                        raise StopError(f"F2 缺欄 {c}")
                used, dropped = feature_columns(header, distance_col, exclude)
                at = {c: header.index(c) for c in header}
            elif head != header:
                raise StopError(f"{path}：欄序同第一個 shard 唔同")
            for k, r in enumerate(rd, 2):
                where = f"{Path(path).name} 第{k}行"
                if len(r) != len(header):
                    raise StopError(f"{where}：欄數唔啱")
                day = check_day(r[at["date"]], where)
                key = (day, norm_race(r[at["race"]], where + " race"), as_int(r[at["n"]], where + " n"))
                if key in seen:
                    raise StopError(f"{where}：重複鍵 {key}")
                seen.add(key)
                dist = as_float(r[at[distance_col]], where + " 路程")
                f2_pos = as_float(r[at["pos"]], where + " pos")   # 只做同官方 status 交叉核對
                rows.append((*key, dist, f2_pos, *[as_float(r[at[c]], f"{where} {c}") for c in used]))
    frame = pd.DataFrame(rows, columns=["date", "race", "n", "dist", "f2_pos", *used])
    return frame, used, dropped


def join(formal, keys, feats):
    """主幹＝官方 status 判定嘅賽前出賽名單（包括冇名次嘅出賽馬，剔走退出馬）。
    成場冇配到嘅剔走並列出，一場入面部分配唔到即停；官方 status、正式名次、F2 已揭盲名次要互相吻合。"""
    rk = ["date", "meeting", "number"]
    df = formal.merge(keys, on=["date", "meeting", "number", "n"], how="left", validate="one_to_one", indicator=True)
    df, dropped_k = _drop_whole_races(df, rk, "keys")
    matched_keys = len(df)
    df["started"] = df.started.astype(bool)
    df["label"] = df.label.astype(int)
    if not df.label.eq(df.formal_pos).all():
        raise StopError("官方 status 名次同正式回放名次唔夾")
    withdrawn = int((~df.started).sum())
    df = df.loc[df.started].drop(columns=["started", "formal_pos"]).rename(columns={"label": "pos"})
    df = df.merge(feats, on=["date", "race", "n"], how="left", validate="one_to_one", indicator=True)
    df, dropped_f = _drop_whole_races(df, rk, "F2")
    if df.groupby(rk).race.nunique().gt(1).any() or df.groupby(["date", "race"]).number.nunique().gt(1).any():
        raise StopError("keys 嘅 race 同 (日期, 場地, 場次) 唔係一對一")
    size = df.groupby(["date", "race"]).size()
    if not feats.groupby(["date", "race"]).size().reindex(size.index).eq(size).all():
        raise StopError("F2 場內匹數同官方出賽名單唔夾")
    blind = df.date.ge(BLIND_FROM)
    if not df.f2_pos.isna().eq(blind).all() or not df.f2_pos[~blind].eq(df.pos[~blind]).all():
        raise StopError("F2 已揭盲名次同官方 status 唔夾，或者遮蓋界唔啱")
    df = df.drop(columns="f2_pos")
    if not np.isfinite(df.dist).all() or df.dist.le(0).any():
        raise StopError("出賽馬缺今仗路程")
    if df.duplicated(["date", "id"]).any():
        raise StopError("同一匹馬同日出現兩次")
    info = {"races_without_keys": dropped_k, "races_without_F2": dropped_f,
            "keys_rows_unused": int(len(keys) - matched_keys), "F2_rows_unused": int(len(feats) - len(df)),
            "withdrawn_rows": withdrawn, "unplaced_starters": int(df.pos.eq(UNPLACED).sum())}
    return df, info


def _drop_whole_races(df, rk, what):
    hit = df.pop("_merge").eq("both")
    by = hit.groupby([df[c] for c in rk])
    partial = by.any() & ~by.all()
    if partial.any():
        raise StopError(f"{what}：有場次只配到部分馬 {list(partial[partial].index)[:5]}")
    none = by.any()[~by.any()]
    keep = hit.groupby([df[c] for c in rk]).transform("all")
    return df.loc[keep].copy(), [list(map(str, k)) for k in none.index]


# ---------------------------------------------------------------- 第一段：無路程線性模型

class Ridge:
    """連續欄訓練期中位數補值＋缺失指示，標準化，L2=1，截距唔罰。"""

    def __init__(self, X, y, lam=L2):
        ok = ~np.isnan(X)
        self.med = np.array([np.median(c[m]) if m.any() else 0.0 for c, m in zip(X.T, ok.T)])
        A = self._design(X)
        self.mu, sd = A.mean(0), A.std(0)
        self.sd = np.where(sd > 1e-12, sd, np.inf)
        S = (A - self.mu) / self.sd
        self.b0 = float(y.mean())
        self.w = np.linalg.solve(S.T @ S + lam * np.eye(S.shape[1]), S.T @ (y - self.b0))

    def _design(self, X):
        miss = np.isnan(X)
        return np.hstack([np.where(miss, self.med, X), miss.astype(float)])

    def predict(self, X):
        return self.b0 + ((self._design(X) - self.mu) / self.sd) @ self.w


def oof_residuals(df, X):
    resid = np.full(len(df), np.nan)
    ok = np.isfinite(df.perf.to_numpy(float))   # 冇名次出賽馬冇殘差標籤
    for s in RESID_SEASONS:
        tr = ok & (df.season < s).to_numpy()
        te = ok & (df.season == s).to_numpy()
        model = Ridge(X[tr], df.perf.to_numpy()[tr])
        resid[te] = df.perf.to_numpy()[te] - model.predict(X[te])
    return resid


# ---------------------------------------------------------------- 路程偏好

def slope_score(past_dist, resid, today_dist):
    """殘差對相似度 exp(−|米差|/400) 嘅 OLS 斜率／SE，乘 n/(n+5)，截 ±3；唔夠就 0。"""
    n = len(resid)
    if n < MIN_PAST:
        return 0.0
    s = np.exp(-np.abs(np.asarray(past_dist, float) - today_dist) / SCALE_M)
    r = np.asarray(resid, float)
    sc = s - s.mean()
    sxx = float(sc @ sc)
    if not sxx > 1e-12:
        return 0.0
    b = float(sc @ (r - r.mean())) / sxx
    e = r - r.mean() - b * sc
    se = math.sqrt(float(e @ e) / (n - 2) / sxx)
    if not (math.isfinite(se) and se > 0):
        return 0.0
    return float(np.clip(b / se * n / (n + SHRINK_K), -CLIP, CLIP))


def preference(df):
    """每匹今仗只用同一匹馬、嚴格更早日期、有樣本外殘差嘅過往仗。"""
    pref = np.zeros(len(df))
    npast = np.zeros(len(df), dtype=int)
    day = df.date.to_numpy()
    dist = df.dist.to_numpy(float)
    res = df.resid.to_numpy(float)
    for idx in df.groupby("id").indices.values():
        idx = idx[np.argsort(day[idx], kind="stable")]
        for i in idx:
            prior = idx[(day[idx] < day[i]) & np.isfinite(res[idx])]
            npast[i] = len(prior)
            pref[i] = slope_score(dist[prior], res[prior], dist[i])
    return pref, npast


# ---------------------------------------------------------------- 擬合工具

def newton(f, k):
    """f(w) → (對數似然, 梯度, 負 Hessian)；凹函數，步長減半。"""
    w = np.zeros(k)
    val, g, H = f(w)
    for _ in range(200):
        step = np.linalg.solve(H + 1e-9 * np.eye(k), g)
        if np.max(np.abs(step)) < 1e-9:
            return w
        t, tol = 1.0, 1e-10 * max(1.0, abs(val))
        while True:
            nw = w + t * step
            nval, ng, nH = f(nw)
            if nval >= val - tol:
                break
            t /= 2
            if t < 1e-10:
                raise StopError("Newton 搵唔到上升步")
        w, val, g, H = nw, nval, ng, nH
    raise StopError("Newton 未收斂")


def logistic_obj(X, y):
    def f(w):
        eta = X @ w
        p = 1.0 / (1.0 + np.exp(-eta))
        val = float(np.sum(y * eta - np.logaddexp(0.0, eta)))
        return val, X.T @ (y - p), (X * (p * (1 - p))[:, None]).T @ X
    return f


def clogit_parts(X, g, R, w):
    eta = X @ w
    mx = np.full(R, -np.inf)
    np.maximum.at(mx, g, eta)
    e = np.exp(eta - mx[g])
    den = np.bincount(g, e, R)
    return eta - mx[g] - np.log(den[g]), e / den[g]


def clogit_obj(X, g, R, win):
    def f(w):
        logp, p = clogit_parts(X, g, R, w)
        px = np.column_stack([np.bincount(g, p * X[:, j], R) for j in range(X.shape[1])])
        grad = X[win].sum(0) - px.sum(0)
        H = (X * p[:, None]).T @ X - px.T @ px
        return float(logp[win].sum()), grad, H
    return f


def phi(x):
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


# ---------------------------------------------------------------- 研究主體

def build(args, keep_price):
    formal, info = read_formal(args.formal)
    keys = read_keys(args.keys, keep_price)
    feats, used, dropped = read_features(args.features, args.distance_column, read_exclude(args.exclude))
    df, jinfo = join(formal, keys, feats)
    info.update(jinfo)
    df["season"] = df.date.map(season_of)
    if set(df.season) != set(SEASONS):
        raise StopError(f"季數唔齊：{sorted(set(df.season))}")
    df = df.sort_values(["date", "meeting", "number", "n"]).reset_index(drop=True)
    df["rid"] = df.groupby(["date", "meeting", "number"]).ngroup()
    df["N"] = df.groupby("rid").n.transform("size")              # 賽前出賽匹數（含冇名次出賽馬）
    placed = df.pos.lt(UNPLACED)
    df["Np"] = placed.groupby(df.rid).transform("sum")             # 有名次匹數：只用嚟做殘差標籤
    if df.pos[placed].gt(df.Np[placed]).any():
        raise StopError("名次大過有名次匹數")
    df["perf"] = np.where(placed & df.Np.ge(2), (df.Np - df.pos) / (df.Np - 1).clip(lower=1), np.nan)
    df["resid"] = oof_residuals(df, df[used].to_numpy(float))
    df["pref"], df["npast"] = preference(df)
    by = df.groupby("rid")
    df["pref_c"] = df.pref - by.pref.transform("mean")
    df["rawc"] = df.raw - by.raw.transform("mean")
    df["lnN"] = np.log(3.0 / np.maximum(df.N - 3, 1e-9))   # logit(3/N)
    df["y"] = df.pos.le(3).astype(float)
    info.update(first_stage_columns=len(used), dropped_columns=dropped)
    return df, info


def primary(df):
    ev = df[df.N >= MIN_FIELD]
    out, coefs = [], {}
    for s in EVAL_SEASONS:
        tr, te = ev[ev.season.between(BETA_FIRST, s - 1)], ev[ev.season == s]
        if tr.empty or te.empty:
            raise StopError(f"{s} 季主判準訓練或者評估冇場（N ≥ {MIN_FIELD} 過濾後）")
        ll = {}
        for arm, cols in (("base", ["rawc", "lnN"]), ("cand", ["rawc", "lnN", "pref_c"])):
            Xt = np.column_stack([np.ones(len(tr)), tr[cols].to_numpy()])
            w = newton(logistic_obj(Xt, tr.y.to_numpy()), Xt.shape[1])
            Xe = np.column_stack([np.ones(len(te)), te[cols].to_numpy()])
            eta = Xe @ w
            ll[arm] = np.logaddexp(0.0, eta) - te.y.to_numpy() * eta
            coefs[f"{s}/{arm}"] = w.tolist()
        out.append(te[["date", "season", "rid", "pref", "npast"]].assign(d=ll["cand"] - ll["base"]))
    return pd.concat(out, ignore_index=True), coefs


def day_table(runs):
    t = runs.groupby("date").agg(D=("d", "sum"), n=("d", "size"), season=("season", "first"))
    return t.sort_index()


def ratio_se(D, n, strata):
    R = D.sum() / n.sum()
    z = D - R * n
    var = 0.0
    for s in EVAL_SEASONS:   # 逐個指定評估季巡，零日嗰季都要停
        zs = z[strata == s]
        if len(zs) < 2:
            raise StopError("有評估季少過兩個賽日")
        var += len(zs) / (len(zs) - 1) * float(((zs - zs.mean()) ** 2).sum())
    return math.sqrt(var) / n.sum()


def power_report(df, info, runs, days):
    se = ratio_se(days.D.to_numpy(), days.n.to_numpy(float), days.season.to_numpy())
    if not (math.isfinite(se) and se > 0):
        raise StopError("SE 唔係有限正數（候選同基準冇分別？）")
    power = {f"{g:.4f}": phi(g / se - Z975) for g in GAINS}
    cover = {}
    for s in SEASONS:
        part = df[df.season == s]
        cover[f"{s}/{(s + 1) % 100:02d}"] = dict(
            starters=int(len(part)), placed_rows=int(part.pos.lt(UNPLACED).sum()), races=int(part.rid.nunique()),
            nonneutral_share=float(part.pref.ne(0).mean()),
            median_prior_residuals=float(part.npast.median()))
    return dict(
        stage="power",
        window=[START, END],
        effective_eval_seasons=[f"{s}/{(s + 1) % 100:02d}" for s in EVAL_SEASONS],
        eval_runners=int(days.n.sum()), eval_days=int(len(days)),
        eval_days_by_season={str(k): int(v) for k, v in days.groupby("season").size().items()},
        se_per_runner=se, power_two_sided_05=power,
        gate=dict(gain=GATE_GAIN, min_power=GATE_POWER, passed=phi(GATE_GAIN / se - Z975) >= GATE_POWER),
        coverage=cover, inputs=info, limitation=BLEND_CAVEAT)


def boot_weights(strata, reps=REPS, seed=SEED):
    rng = np.random.default_rng(seed)
    W = np.zeros((reps, len(strata)))
    for s in np.unique(strata):
        idx = np.flatnonzero(strata == s)
        draws = rng.integers(0, len(idx), size=(reps, len(idx)))
        for r in range(reps):
            W[r, idx] += np.bincount(draws[r], minlength=len(idx))
    return W


def summary(num, den, W):
    draws = (W @ num) / (W @ den)
    lo, hi = np.percentile(draws, [2.5, 97.5])
    return dict(estimate=float(num.sum() / den.sum()), ci95=[float(lo), float(hi)])


def market_increment(df, day_index):
    """加最終獨贏價後 ΔR²：只用全場有價、唯一頭馬、≥4 匹嘅場；係數只用更早季。"""
    ev = df[df.N >= MIN_FIELD].copy()
    bad = ~np.isfinite(ev.sp) | ev.sp.le(1)
    wins = ev.pos.eq(1).groupby(ev.rid).transform("sum")
    ok = ~bad.groupby(ev.rid).transform("any") & wins.eq(1)
    in_eval = ev.season.isin(EVAL_SEASONS)
    counts = dict(races=int(ev.loc[ok & in_eval, "rid"].nunique()),
                  races_excluded=int(ev.loc[in_eval, "rid"].nunique() - ev.loc[ok & in_eval, "rid"].nunique()),
                  train_races_excluded=int(ev.loc[~in_eval, "rid"].nunique() - ev.loc[ok & ~in_eval, "rid"].nunique()))
    ev = ev.loc[ok].copy()
    if ev.empty:
        raise StopError("市場副報：冇任何全場有價嘅場")
    inv = 1.0 / ev.sp
    ev["logq"] = np.log(inv / inv.groupby(ev.rid).transform("sum"))
    arms = {"mkt": ["logq"], "base": ["rawc", "logq"], "cand": ["rawc", "pref_c", "logq"]}
    races, coefs = [], {}
    for s in EVAL_SEASONS:
        tr, te = ev[ev.season.between(BETA_FIRST, s - 1)], ev[ev.season == s]
        if tr.empty or te.empty:
            raise StopError(f"市場副報：{s} 季訓練或者評估冇全場有價嘅場")
        lp = {}
        for arm, cols in arms.items():
            gt, Rt = pd.factorize(tr.rid)[0], tr.rid.nunique()
            w = newton(clogit_obj(tr[cols].to_numpy(), gt, Rt, tr.pos.eq(1).to_numpy()), len(cols))
            ge, Re = pd.factorize(te.rid)[0], te.rid.nunique()
            logp, _ = clogit_parts(te[cols].to_numpy(), ge, Re, w)
            lp[arm] = logp[te.pos.eq(1).to_numpy()]
            coefs[f"{s}/{arm}"] = w.tolist()
        first = te[te.pos.eq(1)]
        races.append(pd.DataFrame(dict(date=first.date.to_numpy(), den=np.log(first.N.to_numpy(float)),
                                       base=lp["base"] - lp["mkt"], cand=lp["cand"] - lp["mkt"])))
    r = pd.concat(races).groupby("date").sum().reindex(day_index, fill_value=0.0)
    return r, counts, coefs


def judge_report(df, info, runs, days, pcoefs):
    rep = power_report(df, info, runs, days)
    W = boot_weights(days.season.to_numpy())
    D, n = days.D.to_numpy(), days.n.to_numpy(float)
    main = summary(D, n, W)
    lo, hi = main["ci95"]
    verdict = ("值得再驗（名義改善；仍要另跑 v5.2 全閘、市場尺，最終判決交總指揮）" if hi < 0
               else "REJECT（明顯變差）" if lo > 0 else "樣本分唔到")
    by_season = {}
    for s in EVAL_SEASONS:
        m = days.season.to_numpy() == s
        by_season[str(s)] = float(D[m].sum() / n[m].sum())
    mk, mcounts, mcoefs = market_increment(df, days.index)
    den = mk.den.to_numpy()
    if not (den.sum() > 0 and np.isfinite(mk[["base", "cand"]].to_numpy()).all()):
        raise StopError("市場副報：ΔR² 分母唔係正數或者結果非有限")
    rep.update(
        stage="judge",
        primary=dict(metric="入頭三 log-loss 差（候選−基準，每匹；負＝改善）", **main, by_season=by_season,
                     bootstrap=dict(reps=REPS, seed=SEED, resample="季內按賽日")),
        verdict=verdict,
        delta_r2=dict(**mcounts,
                      note="ΔR² = Σ(log p合併頭馬 − log p校準市場頭馬) / Σlog(出賽匹數)；increment = cand − base",
                      base=summary(mk.base.to_numpy(), den, W), cand=summary(mk.cand.to_numpy(), den, W),
                      increment=summary(mk.cand.to_numpy() - mk.base.to_numpy(), den, W)),
        coefficients=dict(primary=pcoefs, market=mcoefs))
    return rep


def run(args, stage):
    df, info = build(args, keep_price=(stage == "judge"))
    runs, pcoefs = primary(df)   # 係數含方向：power 段唔印
    days = day_table(runs)
    if stage == "power":
        return power_report(df, info, runs, days), 0
    rep = power_report(df, info, runs, days)
    if not rep["gate"]["passed"]:
        rep["stage"] = "judge"
        rep["verdict"] = "停單：.001 改善功效低過 50%，唔印結果"
        return rep, 3
    return judge_report(df, info, runs, days, pcoefs), 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("stage", choices=["power", "judge"])
    ap.add_argument("--formal", required=True, help="正式混合回放 x_full.jsonl")
    ap.add_argument("--keys", required=True, help="runner_keys.csv(.gz)：date,meeting,number,n,race,id,sp")
    ap.add_argument("--features", required=True, nargs="+", help="F2 shard CSV（同一欄序）")
    ap.add_argument("--distance-column", default="x_dist")
    ap.add_argument("--exclude", help="額外剔走欄（一行一個）")
    args = ap.parse_args(argv)
    try:
        rep, code = run(args, args.stage)
    except StopError as e:
        print(json.dumps({"stage": args.stage, "stopped": str(e)}, ensure_ascii=False))
        return 2
    print(json.dumps(rep, ensure_ascii=False, indent=1, sort_keys=True))
    return code


if __name__ == "__main__":
    sys.exit(main())
