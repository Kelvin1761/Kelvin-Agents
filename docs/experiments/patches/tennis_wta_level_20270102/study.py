"""EXP-20270102-20：WTA 250／500／1000 改用新模型 A（訓練標籤 UNKNOWN），對現時退返嘅舊公式。

正式班將呢啲賽事標 WTA_500 等，A 訓練表全部係 UNKNOWN，所以 ml_alone 拒收、用舊公式。A 只訓練到 2025-12-17。
睇結果之前寫死：樣本一＝A 輸入表 2026 年 WTA／UNKNOWN（Sackmann，1–5 月）；樣本二＝TennisExplorer WTA／TOUR
2026-05-19 至 11-30（Sackmann 停更後，同而家正式資料狀況接近；場地同級別用正式班同一個賽事對照表補，
只收對得上 WTA_250／500／1000 嘅）。A − 正式舊公式（v2 實力分；首版誤用 v1 兼額外收縮，覆核 FAIL 後改正）每場 log-loss，
按開始日聚類 95% CI。兩批合計上界 <0、而且樣本二下界唔 >0 → 對返標籤（試上線）；否則照舊。"""
import argparse
import csv
import re
import sqlite3
import sys
from multiprocessing import Pool
from datetime import date
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve()
sys.path[:0] = [str(HERE.parents[4] / "tennis-wong-choi/src"), str(HERE.parents[1] / "tennis_mlalone_20261227")]
ap = argparse.ArgumentParser()
ap.add_argument("--db", required=True)
ap.add_argument("--table", required=True)
q = ap.parse_args()


def connect():
    c = sqlite3.connect(Path(q.db).as_uri() + "?mode=ro", uri=True)
    c.row_factory = sqlite3.Row
    return c


import tennis_wc.store.db as D  # noqa: E402

D.get_connection = connect                               # 正式模組自己開嘅連線都一律唯讀；要喺載入模型之前換
import vs_production as V  # noqa: E402
from tennis_wc.model import match as M, ml_alone  # noqa: E402
from tennis_wc.model.features import ml_inputs as ml  # noqa: E402
from tennis_wc.sources.confirmed_metadata import tennisdata_competition_meta as meta  # noqa: E402

ml_alone.WTA_STALE_SINCE = "9999"                        # 正式班已按本實驗停用女子賽；量度要照計

_official, _comp = ml.official, {}


def official(*a, **k):                                   # table_row 本身會計一次各加減項：留低，唔使重計
    got = _official(*a, **k)
    _comp["last"] = got[1]
    return got


ml.official = official


def formula(row):
    """正式舊公式（match._shadow_prediction）：v2 實力分 35% 場地＋65% 整體，加同一批加減項；冇額外收縮。回傳 logit。"""
    w = M.SHADOW_SURFACE_WEIGHT
    base = w * row["z_rating_surface"] + (1 - w) * row["z_rating_overall"]
    return M._logit(M._clamp(M._sigmoid(base + M._combine_components(_comp["last"])[2]), .02, .98))


def one(job):
    global CONN, MODEL
    if "CONN" not in globals():
        CONN, MODEL = connect(), ml_alone.load()[0]
    tag, a, b, day, surface, rnd, fmt, y = job
    try:
        row = ml.table_row(CONN, a, b, day, surface, "UNKNOWN", rnd, fmt, "WTA")
        if row is None or row.get("missing"):
            return tag, "缺 v2"
        got = ml_alone.apply(row)
        if not got["used"]:
            return tag, got["reason"]
        z = ml_alone.score(ml_alone.features(row, MODEL), MODEL)
        return tag, (day, y, z, formula(row))
    except (ValueError, TypeError, KeyError) as exc:
        return tag, f"{type(exc).__name__}: {exc}"[:80]


def stat(rows):
    d = np.array([V.loss(y, z) - V.loss(y, o) for _, y, z, o in rows])
    _, i = np.unique([r[0] for r in rows], return_inverse=True)
    s, n = np.bincount(i, d), np.bincount(i)
    j = np.random.default_rng(20270102).integers(0, len(s), (10000, len(s)))
    ci = np.percentile(s[j].sum(1) / n[j].sum(1), [2.5, 97.5])
    old = np.mean([V.loss(y, o) for _, y, _, o in rows])
    return f"場 {len(d)}／日 {len(s)} 舊公式 {old:.5f} A−舊公式 {d.mean():+.5f} [{ci[0]:+.5f}, {ci[1]:+.5f}]"


TE_SQL = """SELECT player_id a, opponent_id b, match_date d, tournament_external_id t, round r, format f, won FROM player_match_history
            WHERE source_provider='tennisexplorer' AND tour='WTA' AND tournament_level='TOUR' AND history_status='ACTIVE'
            AND match_date BETWEEN '2026-05-19' AND '2026-11-30' ORDER BY id"""


def te_job(r, seen):
    key, m = (r["d"], *sorted((r["a"], r["b"]))), meta(r["t"], "WTA")
    if re.search(r" \d+ WTA$", r["t"]):                  # 「Rome 2 WTA」呢類係同城另一個細賽，城市名會配錯級別
        return []
    near = seen.setdefault(key[1:], [])
    if any(abs((date.fromisoformat(r["d"]) - d).days) <= 13 for d in near):      # 同對球員 13 日內＝疑似同一場
        return []
    if r["a"] == r["b"] or not m or m["level"] not in ("WTA_250", "WTA_500", "WTA_1000"):
        return []
    near.append(date.fromisoformat(r["d"]))
    a, b = key[1:]                                       # 方向按編號，唔涉及勝負
    return [("二", a, b, r["d"], m["surface"].lower(), r["r"], r["f"], float(r["won"] if r["a"] == a else 1 - r["won"]))]


def main():
    c = connect()
    jobs = []
    for r in csv.DictReader(open(q.table, encoding="utf-8")):
        if "2026-01-01" <= r["date"] <= "2026-11-30" and r["tour"] == "WTA" and r["tier"] == "UNKNOWN" and r["surface"]:
            h = c.execute("SELECT round, format FROM player_match_history WHERE id=?", (int(r["match_id"]),)).fetchone()
            jobs.append(("一", int(r["subject_id"]), int(r["other_id"]), r["date"], r["surface"], h["round"], h["format"], float(r["y"])))
    seen = {}
    for r in c.execute(TE_SQL):
        jobs += te_job(r, seen)
    out, drop = {"一": [], "二": []}, {}
    with Pool(5) as pool:
        for tag, got in pool.imap_unordered(one, jobs, chunksize=20):
            if isinstance(got, tuple):
                out[tag].append(got)
            else:
                drop[tag, got] = drop.get((tag, got), 0) + 1
    print("候選", len(jobs), "剔走", drop)
    for tag, rows in out.items():
        if rows:
            print("樣本", tag, stat(rows))
    print("合計", stat(out["一"] + out["二"]))


if __name__ == "__main__":
    main()
