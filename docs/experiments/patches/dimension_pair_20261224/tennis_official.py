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
import math
import sqlite3
import sys
import time
from collections import Counter
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "tennis-wong-choi" / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import tennis_replay as base  # noqa: E402  配對、去重
from tennis_wc.model import match as M  # noqa: E402
from tennis_wc.model.features import feature_builder as F, opponent_rank_buckets as R  # noqa: E402


class Conn:
    """一條唯讀連線俾所有正式函數共用；每句完咗就放手，唔會阻住生產寫入。"""
    def __init__(self, path=base.DB):
        self.raw = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=60)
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


def official(conn, a, b, day, surface, level, rnd, fmt):
    context = {k: {"value": v} for k, v in dict(surface=surface, level=level, round=rnd, format=fmt).items()}
    when = date.fromisoformat(day)
    out = []
    for me, other in ((a, b), (b, a)):
        p = F._build_player_payload(conn, me, other, context, when, persist_derived=False)
        if F._elo_as_of(conn, me, when, surface)[0] is None:
            p["overall_elo"]["value"] = p["surface_elo"]["value"] = None
        out.append(p)
    comp = M._component_probabilities({"player_a": out[0], "player_b": out[1], "match_context": context})
    return out, comp, M._combine_components(comp)[0]


RAW = ("z_serve_first", "z_serve_second", "z_serve_return", "z_serve_ace", "z_form_n90", "z_form_win10", "z_form_opponent", "z_level_n", "z_level_surface_n",
       "z_rank_top_n", "z_pressure_tiebreak", "z_pressure_saved", "z_rating_n")
COLUMNS = [c for c in base.COLUMNS if c not in ("z_rest_days_gap", "z_form_n90_gap", "z_form_win10_gap")] + ["z_h2h_n", *RAW]


ROUND_ORDER = {r: i for i, r in enumerate(("Q1", "Q2", "Q3", "RR", "R128", "R64", "R32", "R16", "QF", "SF", "F"))}


def round_order(raw):
    label = base.normalise_round(raw)
    return ROUND_ORDER.get(label if label in ROUND_ORDER else str(raw or "").strip().upper(), -1)


def raw_facts(conn, player, day, surface, level):
    """未入模型嘅原始往績，用正式同一套「賽前已知」規則，近 364 日。"""
    since, near = ((date.fromisoformat(day) - timedelta(days=k)).isoformat() for k in (364, 90))
    rows = [base.clean_history_row(r) for r in conn.execute(
        f"SELECT * FROM player_match_history WHERE player_id = ? AND match_date >= ? AND match_date < ? {F.as_of_clause()} AND {F.active_clause()} "
        "AND source_provider IN ('jeff_sackmann','tennismylife_history')", (player, since, day, *F.as_of_params(day, None))).fetchall()]

    # 同一賽事得一個日期，要照輪次先知邊場最近；Sackmann 由決賽寫起，淨係靠編號會倒轉
    rows.sort(key=lambda r: (r["match_date"], round_order(r["round"]), r["id"]), reverse=True)

    def mean(values, least=5):
        values = [float(v) for v in values if v is not None]
        return sum(values) / len(values) if len(values) >= least else None
    ranks = [R.get_opponent_rank_at_match_date(r["opponent_id"], date.fromisoformat(r["match_date"])) for r in rows]
    aces = [r["ace_count"] / r["service_games_played"] for r in rows if r.get("ace_count") is not None and r.get("service_games_played")]
    faced = sum(r["break_points_faced"] for r in rows if r.get("break_points_saved") is not None and r.get("break_points_faced"))
    saved = sum(r["break_points_saved"] for r in rows if r.get("break_points_saved") is not None and r.get("break_points_faced"))
    return dict(z_serve_first=mean(r["first_serve_points_won_pct"] for r in rows), z_serve_second=mean(r["second_serve_points_won_pct"] for r in rows),
                z_serve_return=mean(r["return_points_won_pct"] for r in rows), z_serve_ace=mean(aces),
                z_form_n90=sum(r["match_date"] >= near for r in rows), z_form_win10=mean((r["won"] for r in rows[:10])),
                z_form_opponent=mean((math.log(x) for x in ranks[:10] if x), 3),
                z_level_n=math.log1p(sum((r["tournament_level"] or "").upper() == level for r in rows)),
                z_level_surface_n=math.log1p(sum((r["surface"] or "").lower() == (surface or "") for r in rows)),
                z_rank_top_n=math.log1p(sum(bool(x and x <= 100) for x in ranks)),
                z_pressure_tiebreak=mean(r["tiebreak_won"] for r in rows), z_pressure_saved=saved / faced if faced >= 20 else None,
                z_rating_n=math.log1p(len(rows)))


FIRST, LAST = "2021-07-01", "2025-12-31"


def population(pairs, conn):
    """只用 2021-07 至 2025 年：嗰段兩個來源都用賽事開始日、幾乎冇重疊。2026 年日期口徑混亂（EXP-20261224-35），成年唔用。
    之前 13 日內（任何來源）同一對球員交過手就剔走，唔理邊個贏：可能係同一場用另一個日子再記一次。"""
    out, dropped = [], Counter()
    for pair in pairs:
        day, a, b = pair[0]["match_date"], pair[0]["player_id"], pair[1]["player_id"]
        if not FIRST <= day <= LAST:
            continue
        if a == b:                                                 # 身份撞咗，正式路徑一樣唔用
            dropped["same_identity"] += 1
        elif conn.execute("""SELECT 1 FROM player_match_history WHERE player_id=? AND opponent_id=? AND history_status='ACTIVE' AND match_date>=date(?,'-13 days')
                             AND (match_date<? OR (match_date=? AND id<?)) AND id NOT IN (?,?)""", (a, b, day, day, day, pair[0]["id"], pair[0]["id"], pair[1]["id"])).fetchone():
            dropped["met_within_13_days"] += 1
        else:
            out.append(pair)
    return out, dropped


def row_for(conn, pair):
    p, q = pair
    match_id, day = min(p["id"], q["id"]), p["match_date"]
    if hashlib.sha256(str(match_id).encode()).digest()[0] & 1:
        p, q = q, p
    surface, level = (p.get("surface") or "").lower() or None, (p.get("tournament_level") or "UNKNOWN").upper()
    rnd = base.normalise_round(p["round"])
    (a, b), comp, prob = official(conn, p["player_id"], q["player_id"], day, surface, level, rnd, p.get("format"))
    by = {c.name: c for c in comp}
    rank = [x["current_rank"]["value"] for x in (a, b)]
    mine, theirs = (raw_facts(conn, x["player_id"], day, surface, level) for x in (p, q))
    active = {c.name for c in comp if M._is_active_component(c)}
    values = [match_id, day, p["tour"].upper(), surface or "", level, p["won"], M._logit(prob),
              *(M._logit(by[k].probability) if k in active else None for k in ("surface_elo_edge", "overall_elo_edge")),
              *(by[k].probability - .5 if k in active else None for k in base.COMPONENTS),
              math.log(rank[1] / rank[0]) if all(rank) else None, int(rank[0] is not None) - int(rank[1] is not None),
              a["head_to_head"]["sample_size"]["value"],
              *(mine[k] - theirs[k] if None not in (mine[k], theirs[k]) else None for k in RAW)]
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
