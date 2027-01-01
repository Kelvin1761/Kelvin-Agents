"""網球機器學習（EXP-20261227-02 A）嘅輸入欄：訓練表（tennis2）同每日賽前用同一份 code。

搬特徵照 EXP-20261226-11 第 10 節第 2 步：
- `raw_facts`、`official`、`edge_values` 由 docs/experiments/patches/dimension_pair_20261224/tennis_official.py
  原封不動搬過嚟（`row_for` 計欄嗰段），研究程式而家 import 返呢度，只得一份。
- `v2_probabilities` 由 docs/experiments/patches/dim_confirm_20261226/build.py `tennis()` 搬過嚟
  （兩項實力分換開波前 v2 評分），build.py 而家 import 返呢度。
- `table_row` = 上面兩樣砌成 tennis2 表一行（主體＝player_a），所有數字照 build.py 寫 CSV 嘅 `%.7g` 進位，
  所以每日輸入同 Colab 讀到嘅表係同一套數。

資料時點（同訓練一樣）：往績只讀 `match_date < 當日`，而且「當日 00:00 UTC 前已入庫，或者 13 日前」
（`as_of_clause`，冇開賽時間）；評分 = 當日開波前 v2。日期用 `matches.match_date`（真比賽日）；
訓練表嘅日期係賽事開始日（來源只有開始日），所以比較遲嘅輪次每日版會多睇到同一賽事較早輪次——呢個係已知差異，
parity 腳本會量。
"""
from __future__ import annotations

import math
from datetime import date, timedelta
from functools import lru_cache

RAW = ("z_serve_first", "z_serve_second", "z_serve_return", "z_serve_ace", "z_form_n90", "z_form_win10", "z_form_opponent", "z_level_n", "z_level_surface_n",
       "z_rank_top_n", "z_pressure_tiebreak", "z_pressure_saved", "z_rating_n")
# 同 tennis_replay.COMPONENTS 一樣次序（z_serve_edge … z_rest_edge）
COMPONENTS = ("serve_return_edge", "recent_form_edge", "opponent_rank_bucket_edge", "tournament_level_edge", "round_performance_edge",
              "pressure_edge", "big_match_edge", "head_to_head_edge", "fatigue_edge")
# `edge_values` 回傳嘅欄（同 tennis_official.COLUMNS 由 z_rating_model 起一樣次序）
EDGE_COLUMNS = ("z_rating_model", "z_rating_surface", "z_rating_overall", "z_serve_edge", "z_form_edge", "z_rank_edge", "z_level_edge",
                "z_round_edge", "z_pressure_edge", "z_pressure_big", "z_h2h_edge", "z_rest_edge", "z_rating_rank_gap", "z_rating_has_rank",
                "z_h2h_n", *RAW)

ATP_QUALIFIER_TIERS = frozenset({"ATP_250", "ATP_500"})
ROUND_ORDER = {r: i for i, r in enumerate(("Q1", "Q2", "Q3", "RR", "R128", "R64", "R32", "R16", "QF", "SF", "F"))}


def round_order(raw):
    from tennis_wc.model.features.round_labels import normalise_round
    label = normalise_round(raw)
    return ROUND_ORDER.get(label if label in ROUND_ORDER else str(raw or "").strip().upper(), -1)


@lru_cache(maxsize=256)
def frozen_level(level, raw_round, tour):
    """ATP 250/500 identified qualifiers only in the frozen table. None means an ambiguous draw."""
    from tennis_wc.model.features.round_labels import QUALIFYING_ROUNDS, draw_round

    tag = str(level or "").strip().upper()
    if tag == "TEAM_EVENT":
        return "UNKNOWN"
    if tag not in ATP_QUALIFIER_TIERS:
        return level
    if str(tour or "").upper() != "ATP":
        return None
    token = str(raw_round or "").strip().upper()
    label = draw_round(token)
    if label in QUALIFYING_ROUNDS or token in {"Q", "QR1", "QR2", "QR3"}:
        return tag
    return "UNKNOWN" if label != "UNKNOWN" or token == "BR" else None


def frozen_round(raw_round):
    from tennis_wc.model.features.round_labels import normalise_round

    label = normalise_round(raw_round)
    return "UNKNOWN" if label == "QUALIFYING" else label  # Training Q1/Q2/Q3 all had a missing round edge.


def _history_level(row):
    return frozen_level(row["tournament_level"], row["round"], row["tour"])


def same_history_cutoff(conn, players, day, start_time):
    """兩個截點揀到同一批有效往績先可以重用球員特徵。"""
    from tennis_wc.model.history import active_clause, as_of_clause, as_of_params

    if not start_time:
        return True
    cutoff = as_of_clause()
    return bool(conn.execute(f"""
        SELECT julianday(?) IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM player_match_history
            WHERE player_id IN (?, ?) AND match_date < ? AND {active_clause()}
              AND coalesce((1 {cutoff}), 0) != coalesce((1 {cutoff}), 0)
        )
    """, (start_time, *players, day, *as_of_params(day, start_time), *as_of_params(day, None))).fetchone()[0])


def official(conn, a, b, day, surface, level, rnd, fmt, *, previous=None, reuse=False, ranking_reader=None, history_level=None):
    from tennis_wc.model import match as M
    from tennis_wc.model.features import feature_builder as F
    context = {k: {"value": v} for k, v in dict(surface=surface, level=level, round=rnd, format=fmt).items()}
    when = date.fromisoformat(day)
    payloads = previous
    if not reuse:
        # 往績來源資料唔受場地／截點影響，alternate 場地唔使再掃一次來源。
        payloads = [F._build_player_payload(conn, me, other, context, when, persist_derived=False,
                                           ranking_reader=ranking_reader, history_level=history_level,
                                           history_prov=old.get("serve_return", {}).get("provenance"))
                    for (me, other), old in zip(((a, b), (b, a)), previous or ({}, {}))]
    out = []
    for p in payloads:
        overall = p["overall_elo"]
        if overall["value"] is None or "elo_not_as_of" in M._provenance_warnings(overall):
            # 訓練唔用可變 Elo 後備。另開 datapoint，避免改到舊公式用嘅快照。
            p = {**p, **{k: {**p[k], "value": None} for k in ("overall_elo", "surface_elo")}}
        out.append(p)
    comp = M._component_probabilities({"player_a": out[0], "player_b": out[1], "match_context": context})
    return out, comp, M._combine_components(comp)[0]


def raw_facts(conn, player, day, surface, level, *, ranking_reader=None, history_level=None):
    """未入模型嘅原始往績，用正式同一套「賽前已知」規則，近 364 日。"""
    from tennis_wc.model.history import clean_history_row
    from tennis_wc.model.features import feature_builder as F, opponent_rank_buckets as R
    since, near = ((date.fromisoformat(day) - timedelta(days=k)).isoformat() for k in (364, 90))
    rows = [clean_history_row(r) for r in conn.execute(
        f"SELECT * FROM player_match_history WHERE player_id = ? AND match_date >= ? AND match_date < ? {F.as_of_clause()} AND {F.active_clause()} "
        "AND source_provider IN ('jeff_sackmann','tennismylife_history')", (player, since, day, *F.as_of_params(day, None))).fetchall()]

    # 同一賽事得一個日期，要照輪次先知邊場最近；Sackmann 由決賽寫起，淨係靠編號會倒轉
    rows.sort(key=lambda r: (r["match_date"], round_order(r["round"]), r["id"]), reverse=True)

    def mean(values, least=5):
        values = [float(v) for v in values if v is not None]
        return sum(values) / len(values) if len(values) >= least else None
    rank_at = R.get_opponent_rank_at_match_date if ranking_reader is None else ranking_reader.historical_rank
    ranks = [rank_at(r["opponent_id"], date.fromisoformat(r["match_date"])) for r in rows]
    aces = [r["ace_count"] / r["service_games_played"] for r in rows if r.get("ace_count") is not None and r.get("service_games_played")]
    faced = sum(r["break_points_faced"] for r in rows if r.get("break_points_saved") is not None and r.get("break_points_faced"))
    saved = sum(r["break_points_saved"] for r in rows if r.get("break_points_saved") is not None and r.get("break_points_faced"))
    levels = (history_level(r) if history_level else r["tournament_level"] for r in rows)
    return dict(z_serve_first=mean(r["first_serve_points_won_pct"] for r in rows), z_serve_second=mean(r["second_serve_points_won_pct"] for r in rows),
                z_serve_return=mean(r["return_points_won_pct"] for r in rows), z_serve_ace=mean(aces),
                z_form_n90=sum(r["match_date"] >= near for r in rows), z_form_win10=mean((r["won"] for r in rows[:10])),
                z_form_opponent=mean((math.log(x) for x in ranks[:10] if x), 3),
                z_level_n=math.log1p(sum((v or "").upper() == level for v in levels)),
                z_level_surface_n=math.log1p(sum((r["surface"] or "").lower() == (surface or "") for r in rows)),
                z_rank_top_n=math.log1p(sum(bool(x and x <= 100) for x in ranks)),
                z_pressure_tiebreak=mean(r["tiebreak_won"] for r in rows), z_pressure_saved=saved / faced if faced >= 20 else None,
                z_rating_n=math.log1p(len(rows)))


def edge_values(conn, me, other, day, surface, level, rnd, fmt, *, previous=None, reuse=False, ranking_reader=None, history_level=None):
    """`tennis_official.row_for` 計欄嗰段（主體 me 減對手 other），次序 = EDGE_COLUMNS。"""
    from tennis_wc.model import match as M
    (a, b), comp, prob = official(conn, me, other, day, surface, level, rnd, fmt,
                                  previous=previous, reuse=reuse, ranking_reader=ranking_reader, history_level=history_level)
    by = {c.name: c for c in comp}
    rank = [x["current_rank"]["value"] for x in (a, b)]
    mine, theirs = (raw_facts(conn, x, day, surface, level, ranking_reader=ranking_reader, history_level=history_level) for x in (me, other))
    active = {c.name for c in comp if M._is_active_component(c)}
    values = [M._logit(prob),
              *(M._logit(by[k].probability) if k in active else None for k in ("surface_elo_edge", "overall_elo_edge")),
              *(by[k].probability - .5 if k in active else None for k in COMPONENTS),
              math.log(rank[1] / rank[0]) if all(rank) else None, int(rank[0] is not None) - int(rank[1] is not None),
              a["head_to_head"]["sample_size"]["value"],
              *(mine[k] - theirs[k] if None not in (mine[k], theirs[k]) else None for k in RAW)]
    assert len(values) == len(EDGE_COLUMNS)
    return values


def v2_probabilities(conn, a, b, day, surface):
    """build.py：兩位都有開波前整體評分先用 v2；場地評分冇就用整體。回傳 (場地勝算, 整體勝算)，否則 None。"""
    from tennis_wc.model.elo_history import start_of_day_rating
    from tennis_wc.model.features.elo import elo_probability
    o = [start_of_day_rating(conn, x, day) for x in (a, b)]
    if None in o:
        return None
    s = [start_of_day_rating(conn, x, day, surface) for x in (a, b)]
    s = [q if q is not None else k for q, k in zip(s, o)]
    return elo_probability(*map(float, s)), elo_probability(*map(float, o))


def _logit4(p):
    """build.py 嘅 logit：上下限 1e-4。"""
    p = min(max(p, 1e-4), 1 - 1e-4)
    return math.log(p / (1 - p))


def _g7(v):
    """build.py 寫 CSV 用 float_format='%.7g'；Colab 讀到嘅就係呢個數。"""
    if v is None:
        return None
    v = float(v)
    return v if math.isnan(v) else float(f"{v:.7g}")


def table_row(conn, a, b, day, surface, level, rnd, fmt, tour, *, snapshot=None, ranking_reader=None):
    """tennis2 表一行（主體 a）。冇開波前 v2 評分 → None：訓練表嗰啲行用舊評分，正式唔用，該場退返舊公式。
    z_rating_model（舊公式 logit）A 唔用，唔放入去，免得有人當輸入。"""
    surface = (surface or "").strip().lower() or None
    level = (level or "UNKNOWN").upper()
    level = frozen_level(level, rnd, tour)
    if level is None:
        return {"missing": "ATP 250／500 嘅巡迴賽或正賽／資格賽身份未確認"}
    rnd = frozen_round(rnd)
    v2 = v2_probabilities(conn, a, b, day, surface)
    if v2 is None:
        return None
    previous = None
    reuse = False
    if snapshot is not None:
        previous = (snapshot["player_a"], snapshot["player_b"])
        context = snapshot["match_context"]
        old_surface = (context["surface"]["value"] or "").lower() or None
        # Those tiers can contain newly reclassified history even when the fixture label is identical.
        # UNKNOWN with no round has neither component; raw counts are always rebuilt below.
        reuse = (old_surface == surface and context["level"]["value"] == level
                 and context["round"]["value"] == rnd
                 and level not in ATP_QUALIFIER_TIERS
                 and (level != "UNKNOWN" or rnd == "UNKNOWN")
                 and same_history_cutoff(conn, (a, b), day, context["start_time_utc"]["value"]))
    row = dict(zip(EDGE_COLUMNS, edge_values(conn, a, b, day, surface, level, rnd, fmt,
                                           previous=previous, reuse=reuse, ranking_reader=ranking_reader, history_level=_history_level)))
    row["z_rating_surface"], row["z_rating_overall"] = (_logit4(p) for p in v2)
    del row["z_rating_model"]
    return {"date": day, "tour": str(tour or "").upper(), "tier": level, "surface": surface or "",
            **{k: _g7(v) for k, v in row.items()}}
