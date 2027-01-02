"""EXP-20270102-20 跟手診斷（探索，唔作判決）：A 對舊公式，分男女、分 2026-05-18 前後，連 A 嘅輸入一齊輸出 JSONL。

男子用 A 輸入表本身嘅級別（A 正式收嘅級別）；女子大滿貫／UNKNOWN 1–5 月亦用表；女子 5 月 19 日後用 study 樣本二。
用法同 study.py 一樣，另加 --out。男子每段抽最多 500 場（固定種子）。"""
import json
import random
import sys
from multiprocessing import Pool

OUT = None                                               # spawn 子程序收到嘅 argv 已經冇咗 --out
if "--out" in sys.argv:
    OUT = sys.argv.pop(sys.argv.index("--out") + 1)
    sys.argv.remove("--out")
import study as S  # noqa: E402


def one(job):
    global CONN, MODEL
    if "CONN" not in globals():
        CONN, MODEL = S.connect(), S.ml_alone.load()[0]
    tag, a, b, day, surface, level, rnd, fmt, tour, y = job
    try:
        row = S.ml.table_row(CONN, a, b, day, surface, level, rnd, fmt, tour)
        if row is None or row.get("missing") or not S.ml_alone.apply(row)["used"]:
            return None
        x = S.ml_alone.features(row, MODEL)
        return dict(tag=tag, day=day, tour=tour, tier=row["tier"], y=y, z=S.ml_alone.score(x, MODEL), old=S.formula(row),
                    row={k: v for k, v in row.items() if k.startswith("z_")})
    except (ValueError, TypeError, KeyError):
        return None


def main():
    c, jobs = S.connect(), {}
    for r in S.csv.DictReader(open(S.q.table, encoding="utf-8")):
        if not ("2026-01-01" <= r["date"] <= "2026-11-30" and r["surface"]):
            continue
        late = r["date"] > "2026-05-18"
        h = c.execute("SELECT round, format FROM player_match_history WHERE id=?", (int(r["match_id"]),)).fetchone()
        group = r["tour"] + ("挑戰賽" if r["tier"] == "CHALLENGER" else "大滿貫" if r["tier"] == "GRAND_SLAM" else "")
        tag = group + ("後" if late else "前")
        jobs.setdefault(tag, []).append((tag, int(r["subject_id"]), int(r["other_id"]), r["date"], r["surface"], r["tier"],
                                         h["round"], h["format"], r["tour"], float(r["y"])))
    seen = {}
    for r in c.execute(S.TE_SQL):
        for job in S.te_job(r, seen):
            jobs.setdefault("WTA後", []).append((job[0] and "WTA後", *job[1:5], "UNKNOWN", *job[5:7], "WTA", job[7]))
    print({k: len(v) for k, v in jobs.items()}, flush=True)
    todo = [j for v in jobs.values() for j in random.Random(20270102).sample(v, min(len(v), 500))]
    got = {}
    with Pool(6) as pool, open(OUT, "w", encoding="utf-8") as f:
        for r in pool.imap_unordered(one, todo, chunksize=20):
            if r:
                got.setdefault(r["tag"], []).append((r["day"], r["y"], r["z"], r["old"]))
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
    for k, v in sorted(got.items()):
        print(k, S.stat(v))


if __name__ == "__main__":
    main()
