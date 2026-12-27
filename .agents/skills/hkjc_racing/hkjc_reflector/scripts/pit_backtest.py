#!/usr/bin/env python3
"""pit_backtest.py — point-in-time HKJC Auto backtest（乾淨基準線）

問題：comprehensive_stats CSV 而家 static，一 `--write` 就會將 backtest set
自己嘅結果焗入 rating/先驗 → lookahead 污染，153 場數字唔再係 forward test。

呢個 harness score 每個賽日嗰陣，只用「嗰日之前」嘅結果重建騎師/練馬師連續
評分 + 騎練組合 / 同程 / 換騎先驗，逐個賽日 as-of 注入引擎再評分，攞返一條
可信嘅 forward 基準線。

原始 rows 由 build_comprehensive_stats 嘅 load_base_rows + append_new_meetings
攞（含 race_results 主表 + full_day_results.json 追加賽日，到 07-04）。
連續評分數學／參數由 live_priors.JT_RATING_PARAMS 引入，同 production 一致。

PIT loader additionally verifies local result copies and supplements missing
meeting dates / distance metadata with exact horse identity. Missing metadata
stays missing. Historical derived features still require a provenance audit;
PIT aggregate rebuilding alone does not prove a leakage-free model.

用法：
  python3 pit_backtest.py <meeting_dir> [<meeting_dir> ...] [--json]
"""
from __future__ import annotations
import argparse
import contextlib
from datetime import date
import importlib.util
import os
import sys
from pathlib import Path

os.environ.setdefault("PYTHONUTF8", "1")
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import pandas as pd

_HERE = Path(__file__).resolve()
# parents: 0=scripts 1=hkjc_reflector 2=hkjc_racing 3=skills 4=.agents 5=repo root
_ENGINE = _HERE.parents[2] / "hkjc_wong_choi_auto" / "scripts" / "hkjc_racing_engine"
_SCRIPTS = _HERE.parents[4] / "scripts"   # .agents/scripts
_REPO = _HERE.parents[5]
sys.path.insert(0, str(_ENGINE.parent))
sys.path.insert(0, str(_REPO))            # repo root (wongchoi_paths)

import rescore_backtest as bt  # noqa: E402 (sibling module)
from pit_sources import season_tag  # noqa: E402 (sibling module)
from hkjc_racing_engine import live_priors, engine_core  # noqa: E402
from hkjc_racing_engine.live_priors import JT_RATING_PARAMS  # noqa: E402

# import build_comprehensive_stats by path
_spec = importlib.util.spec_from_file_location(
    "build_comprehensive_stats", _SCRIPTS / "build_comprehensive_stats.py"
)
bcs = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bcs)


def load_all_rows() -> pd.DataFrame:
    """所有已發現季度 rows + identity-checked local supplements，帶來源 manifest。"""
    frames = []
    for season in bcs.SEASONS:
        base = bcs.load_base_rows(season)
        base, _ = bcs.append_new_meetings(season, base)
        base = base.copy()
        base["SeasonTag"] = season
        frames.append(base)
    df = pd.concat(frames, ignore_index=True)
    df["Date"] = df["Date"].astype(str)
    from pit_sources import supplement_rows
    sys.path.insert(0, str(_REPO / ".agents/skills/shared_racing/scripts"))
    from corpus_paths import logic_files
    paths = list(map(Path, logic_files(bcs.HK_RACING)))
    results = [path for md in {p.parent for p in paths}
               for path in md.glob("*全日賽果.json")]
    for season in bcs.SEASONS.values():
        results.extend((bcs.DB_ROOT / season["results_dir"]).glob("*/full_day_results.json"))
    # 排位表要由**所有**場次資料夾攞，唔可以只攞有 Logic 嗰啲 —— 冇 Logic 就係
    # metadata 缺口嘅成因（2026-07-15 跑馬地 107 行距離／班次 100% 空白）。
    from corpus_paths import meeting_dirs
    racecards = [card for md in meeting_dirs(bcs.HK_RACING)
                 for card in md.glob("*排位表.md")]
    return supplement_rows(df, results, paths, racecards)


def _eb_score(wins, starts, places, g_win, g_place, neg_scale, floor):
    p = JT_RATING_PARAMS
    win_sh = (wins + p["k"] * g_win) / (starts + p["k"])
    place_sh = (places + p["k"] * g_place) / (starts + p["k"])
    delta = p["b_win"] * (win_sh - g_win) * 100 + p["a_place"] * (place_sh - g_place) * 100
    if delta < 0:
        delta *= neg_scale
    score = 60.0 + delta
    if floor:
        score = max(score, floor)
    return max(0.0, min(100.0, score))


_season_tag = season_tag   # 單一定義喺 pit_sources；舊名保留畀 hkjc_history_replay_pit 等呼叫位


def _season_weight_fn(group: str, current_tag: str):
    """Mirror production's J/T season weighting exactly.

    Production weights seasons by age (EXP-20261010-01) once
    ``live_priors.season_weight`` exists; before that release it used the
    hard-coded "24_25" label. The replay follows whichever production has, so
    the ruler never runs ahead of the model.
    """
    weigh = getattr(live_priors, "season_weight", None)
    if weigh is not None:
        return lambda tag: weigh(group, tag, current_tag)
    legacy = JT_RATING_PARAMS.get(f"{group}_w24", 1.0)
    return lambda tag: legacy if tag == "24_25" else 1.0


def build_ratings(sub: pd.DataFrame, group: str, current_tag: str | None = None) -> dict:
    p = JT_RATING_PARAMS
    col = "Jockey" if group == "jockey" else "Trainer"
    neg = p["jockey_neg_scale"] if group == "jockey" else p["trainer_neg_scale"]
    floor = 0.0 if group == "jockey" else p["trainer_floor"]
    if current_tag is None:
        current_tag = _season_tag(str(pd.to_datetime(sub["Date"]).max().date()))
    d = sub[[col, "SeasonTag", "Win", "Place"]].copy()
    d["w"] = d["SeasonTag"].map(_season_weight_fn(group, current_tag))
    d = d[d["w"] > 0]
    d["Wins"] = d["Win"] * d["w"]
    d["Starts"] = d["w"]
    d["Places"] = d["Place"] * d["w"]
    g = d.groupby(col)[["Wins", "Starts", "Places"]].sum().reset_index()
    tot = g["Starts"].sum() or 1.0
    g_win, g_place = g["Wins"].sum() / tot, g["Places"].sum() / tot
    out = {}
    for r in g.to_dict("records"):
        s = r["Starts"]
        if s <= 0:
            continue
        out[str(r[col]).strip()] = {
            "score": _eb_score(r["Wins"], s, r["Places"], g_win, g_place, neg, floor),
            "starts": s,
            "win_rate": r["Wins"] / s * 100.0,
            "place_rate": r["Places"] / s * 100.0,
        }
    return out


def _grouped_priors(sub: pd.DataFrame, keys: list[str]) -> dict:
    d = sub.dropna(subset=keys)
    g = d.groupby(keys).agg(wins=("Win", "sum"), starts=("Win", "count"),
                            places=("Place", "sum")).reset_index()
    out = {}
    for r in g.to_dict("records"):
        s = float(r["starts"])
        if s <= 0:
            continue
        key = tuple(str(r[k]).strip() for k in keys)
        if len(key) == 2 and keys[1] == "Distance":
            # Distance 由 float 1650.0 → "1650"
            key = (key[0], str(int(float(r[keys[1]]))))
        out[key if len(key) > 1 else key[0]] = {
            "starts": s, "wins": float(r["wins"]), "places": float(r["places"]),
            "win_rate": r["wins"] / s * 100.0, "place_rate": r["places"] / s * 100.0,
        }
    return out


def build_change(sub: pd.DataFrame) -> dict:
    d = sub.sort_values("Date").copy()
    d["Prev"] = d.groupby("Horse")["Jockey"].shift(1)
    d = d[d["Prev"].notna()]
    d["Changed"] = d["Jockey"] != d["Prev"]
    g = d.groupby("Changed").agg(wins=("Win", "sum"), starts=("Win", "count"),
                                 places=("Place", "sum")).reset_index()
    out = {}
    for r in g.to_dict("records"):
        s = float(r["starts"]) or 1.0
        out[bool(r["Changed"])] = {
            "starts": s, "wins": float(r["wins"]), "places": float(r["places"]),
            "win_rate": r["wins"] / s * 100.0, "place_rate": r["places"] / s * 100.0,
        }
    return out


class _Ratings:
    def __init__(self, jockey, trainer, as_of_date):
        self.jockey, self.trainer = jockey, trainer
        self.temporal_mode = "point_in_time"
        self.as_of_date = as_of_date

    def lookup(self, group, raw_name):
        table = self.jockey if group == "jockey" else self.trainer
        name = str(raw_name or "").strip()
        if not name:
            return None
        if name in table:
            return table[name]
        for k, v in table.items():
            if k and (k in name or name in k):
                return v
        return None


class _Priors:
    def __init__(self, combo, jd, td, change, as_of_date):
        self.combo, self.jockey_distance, self.trainer_distance, self.jockey_change = combo, jd, td, change
        self.temporal_mode = "point_in_time"
        self.as_of_date = as_of_date


def inject_as_of(all_rows: pd.DataFrame, meeting_date: str):
    # Missing/malformed cutoffs must not accidentally admit the full archive.
    if date.fromisoformat(meeting_date).isoformat() != meeting_date:
        raise ValueError("PIT cutoff must be an ISO meeting date")
    # Lexical cutoff and downstream date sorting require canonical day strings.
    # Validate every row before publishing either set of production priors.
    for source_date in all_rows["Date"]:
        if (not isinstance(source_date, str)
                or date.fromisoformat(source_date).isoformat() != source_date):
            raise ValueError("PIT source dates must be ISO meeting dates")
    sub = all_rows[all_rows["Date"] < meeting_date]
    if sub.empty:
        raise PointInTimePriorsMissing(f"{meeting_date} 之前冇逐日賽果，拒絕重評")
    jockey = build_ratings(sub, "jockey", _season_tag(meeting_date))
    trainer = build_ratings(sub, "trainer", _season_tag(meeting_date))
    if not jockey or not trainer:
        raise PointInTimePriorsMissing(f"{meeting_date} 逐日騎師或練馬師評分為空，拒絕重評")
    ratings = _Ratings(jockey, trainer, meeting_date)
    priors = _Priors(
        _grouped_priors(sub, ["Jockey", "Trainer"]),
        _grouped_priors(sub, ["Jockey", "Distance"]),
        _grouped_priors(sub, ["Trainer", "Distance"]),
        build_change(sub),
        meeting_date,
    )
    live_priors._JT_RATINGS, engine_core._TRAINER_SIGNAL_PRIORS = ratings, priors
    return len(sub)


class PointInTimePriorsMissing(RuntimeError):
    """Historical replay would score J/T from the current snapshot.

    ``live_priors`` blocks the current snapshot for any historical race date
    (and, since 2026-12-27, for same-day re-scores whose ``stats_meta.json``
    already contains that day).  The engine then silently falls back to
    neutral J/T scores, so a replay that forgot ``inject_as_of`` measures a
    different model.  Replay tools call this instead of trusting the guard.
    """


def require_point_in_time_priors(meeting_date: str) -> None:
    """Raise unless both injected J/T sources are point-in-time for ``meeting_date``."""
    sources = (
        ("live_priors._JT_RATINGS（騎練評分）", live_priors._JT_RATINGS),
        ("engine_core._TRAINER_SIGNAL_PRIORS（騎練組合／同程／換騎先驗）", engine_core._TRAINER_SIGNAL_PRIORS),
    )
    for label, source in sources:
        mode = getattr(source, "temporal_mode", None)
        as_of = getattr(source, "as_of_date", None)
        if mode != "point_in_time" or str(as_of or "") != str(meeting_date):
            raise PointInTimePriorsMissing(
                f"{label} 唔係 {meeting_date} 嘅逐日統計（temporal_mode={mode!r}, as_of_date={as_of!r}）"
                " —— 用現有統計重評舊賽日，騎練分會靜靜退中性；先行 pit_backtest.inject_as_of"
            )

    ratings = live_priors._JT_RATINGS
    if not getattr(ratings, "jockey", None) or not getattr(ratings, "trainer", None):
        raise PointInTimePriorsMissing(f"{meeting_date} 逐日騎師或練馬師評分為空，拒絕重評")


@contextlib.contextmanager
def preserved_priors():
    """Restore the process-wide J/T sources after an in-process PIT replay.

    A PIT source left behind would be served to a later live card in the same
    process (its ``latest_result_date`` is unknown, so the same-day guard lets
    it through).
    """
    saved = (live_priors._JT_RATINGS, engine_core._TRAINER_SIGNAL_PRIORS)
    try:
        yield
    finally:
        live_priors._JT_RATINGS, engine_core._TRAINER_SIGNAL_PRIORS = saved


def meeting_date_from_dir(md: Path) -> str:
    import re
    m = re.match(r"(\d{4}-\d{2}-\d{2})", md.name)
    return m.group(1) if m else ""


def main() -> int:
    ap = argparse.ArgumentParser(description="point-in-time HKJC Auto backtest")
    ap.add_argument("meeting_dirs", nargs="+")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--include-legacy", action="store_true",
                    help="Include sparse-schema races; report their limitations separately")
    args = ap.parse_args()

    try:
        all_rows = load_all_rows()
    except (OSError, RuntimeError) as exc:
        raise SystemExit(f"PIT source preflight failed: {exc}") from exc
    print(f"raw rows: {len(all_rows)}  date range {all_rows['Date'].min()}→{all_rows['Date'].max()}")

    all_races, errors, skipped = [], [], []
    with preserved_priors():
        for d in sorted(args.meeting_dirs):
            md = Path(d)
            mdate = meeting_date_from_dir(md)
            if not mdate:
                continue
            n_prior = inject_as_of(all_rows, mdate)
            require_point_in_time_priors(mdate)
            # rescore_logic already strips embedded aggregate combo priors. Do not
            # globally replace an engine method (that contaminates later callers).
            races, errs = bt.rescore_meeting(md, include_legacy=args.include_legacy)
            all_races.extend(races)
            for e in errs:
                (skipped if e.startswith("SKIP ") else errors).append(e)
            print(f"  {md.name}: as-of<{mdate} 用 {n_prior} 行先驗，{len(races)} 場")

    agg = bt.evaluate(all_races)
    n = agg["races"] or 1
    line = " ".join(f"{m}={agg[m]}({100*agg[m]/n:.1f}%)" for m in bt.METRICS)
    print("\nPOINT-IN-TIME (no lookahead):")
    print(f"  races={agg['races']} {line}")
    if args.json:
        import json
        print(json.dumps({m: round(100*agg[m]/n, 1) for m in bt.METRICS} | {"races": agg["races"]},
                         ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
