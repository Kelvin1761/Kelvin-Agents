#!/usr/bin/env python3
"""網球歷史重播：逐場直接叫正式賽前函數（EXP-20261224-34 網球部分）。

    python3 tennis_official.py <輸出資料夾> [--part i/n] [--limit N]

唔另寫計法，所以冇「忠實度」落差。只讀生產資料庫。同正式唯一分別：冇「嗰日之前」嘅 Elo 就當冇，
唔退用球員現時 Elo（退用等於偷睇未來）。A／B 由編號雜湊決定，同勝負無關。
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import sqlite3
import sys
import time
from collections import Counter
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "tennis-wong-choi" / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import tennis_replay as base  # noqa: E402  配對、去重
from tennis_wc.model.features import feature_builder as F, opponent_rank_buckets as R  # noqa: E402
# 計欄嗰段（official／raw_facts／row_for 嘅數）已搬入正式模組（EXP-20261227-02 上線），每日賽前同一份 code
from tennis_wc.model.features.ml_inputs import RAW, ROUND_ORDER, edge_values, official, raw_facts, round_order  # noqa: E402,F401


class Conn:
    """一條唯讀連線俾所有正式函數共用；每句完咗就放手，唔會阻住生產寫入。"""
    def __init__(self, path=base.DB):
        self.raw = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=60)
        self.raw.row_factory = sqlite3.Row
        self.raw.execute("PRAGMA query_only = ON")
        self.raw.execute("PRAGMA cache_size = -200000")

    def execute(self, *a):
        return self.raw.execute(*a)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def close(self):
        pass

    commit = close


def patch(conn):
    for name, module in list(sys.modules.items()):
        if name.startswith("tennis_wc.") and hasattr(module, "get_connection"):
            module.get_connection = lambda: conn
    # 出處資料只影響顯示；唔使每場讀原文
    F._raw_meta = lambda *_: {}
    F._latest_history_prov = lambda *_: {}
    receipts, init = {}, F.RankingReader.__init__

    def shared(self, c):
        init(self, c)
        self.receipts = receipts
    F.RankingReader.__init__ = shared
    cached = lru_cache(maxsize=400000)(R.get_opponent_rank_at_match_date)
    for module in list(sys.modules.values()):
        if getattr(module, "get_opponent_rank_at_match_date", None) is R.get_opponent_rank_at_match_date and module is not R:
            module.get_opponent_rank_at_match_date = cached
    R.get_opponent_rank_at_match_date = cached


COLUMNS = [c for c in base.COLUMNS if c not in ("z_rest_days_gap", "z_form_n90_gap", "z_form_win10_gap")] + ["z_h2h_n", *RAW]


FIRST, LAST = "2021-07-01", "2025-12-31"


def population(pairs, conn, *, last=LAST):
    """只用 2021-07 至 2025 年：嗰段兩個來源都用賽事開始日、幾乎冇重疊。2026 年日期口徑混亂（EXP-20261224-35），成年唔用。
    之前 13 日內（任何來源）同一對球員交過手就剔走，唔理邊個贏：可能係同一場用另一個日子再記一次。"""
    out, dropped = [], Counter()
    for pair in pairs:
        day, a, b = pair[0]["match_date"], pair[0]["player_id"], pair[1]["player_id"]
        if not FIRST <= day <= last:
            continue
        if a == b:                                                 # 身份撞咗，正式路徑一樣唔用
            dropped["same_identity"] += 1
        elif conn.execute("""SELECT 1 FROM player_match_history WHERE player_id=? AND opponent_id=? AND history_status='ACTIVE' AND match_date>=date(?,'-13 days')
                             AND (match_date<? OR (match_date=? AND id<?)) AND id NOT IN (?,?)""", (a, b, day, day, day, pair[0]["id"], pair[0]["id"], pair[1]["id"])).fetchone():
            dropped["met_within_13_days"] += 1
        else:
            out.append(pair)
    return out, dropped


def row_for(conn, pair, *, ranking_reader=None):
    p, q = pair
    match_id, day = min(p["id"], q["id"]), p["match_date"]
    if hashlib.sha256(str(match_id).encode()).digest()[0] & 1:
        p, q = q, p
    surface, level = (p.get("surface") or "").lower() or None, (p.get("tournament_level") or "UNKNOWN").upper()
    rnd = base.normalise_round(p["round"])
    values = [match_id, day, p["tour"].upper(), surface or "", level, p["won"],
              *edge_values(conn, p["player_id"], q["player_id"], day, surface, level, rnd, p.get("format"), ranking_reader=ranking_reader)]
    assert len(values) == len(COLUMNS)
    return dict(zip(COLUMNS, values))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("output")
    ap.add_argument("--part", default="0/1")
    ap.add_argument("--limit", type=int)
    args = ap.parse_args()
    part, parts = map(int, args.part.split("/"))
    pairs, counts = base.paired(base.read_db()[0])
    conn = Conn()
    pairs, dropped = population(pairs, conn)
    print("母體", len(pairs), dict(counts), dict(dropped), flush=True)
    pairs = pairs[part * len(pairs) // parts:(part + 1) * len(pairs) // parts]
    if args.limit:
        pairs = pairs[::max(1, len(pairs) // args.limit)][:args.limit]
    patch(conn)
    Path(args.output).mkdir(parents=True, exist_ok=True)
    began = time.time()
    with open(Path(args.output) / f"tennis.{part}.csv", "w", newline="") as f:
        w = csv.DictWriter(f, COLUMNS)
        w.writeheader()
        for i, pair in enumerate(pairs, 1):
            w.writerow(row_for(conn, pair))
            if i % 250 == 0 or i == len(pairs):
                f.flush()
                print(i, "/", len(pairs), pair[0]["match_date"], round((time.time() - began) / i, 3), "秒／場", flush=True)


if __name__ == "__main__":
    main()
