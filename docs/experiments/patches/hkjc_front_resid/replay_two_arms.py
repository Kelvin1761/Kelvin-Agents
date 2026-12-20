#!/usr/bin/env python3
"""EXP-20261220-301：HKJC dev 四季現役 code 回放（兩臂 baseline），逐駒多 dump 候選需要嘅欄位。

臂（預先登記）：
  main     — 現有回放負磅（引擎原樣）。
  noweight — 所有負磅換算中性化（baseline 同 candidate 共用）：
             performance_figure.BETA_LB = 0（賽事效應估算＋figW／直路 gap 嘅今仗換算全部唔用負磅），
             scoring.L400_WEIGHT_ADJUST = False（上仗 L400 唔按負磅換算），
             past_runs.WEIGHT_SECONDS_PER_KM_PER_LB = 0（std_pace p2 換算），
             weight_score 冇官方評分差距時嘅負磅後備 → 中性 60（有評分差距嗰支照舊，唔係負磅）。
回放只跑 baseline；candidate = baseline raw + Δ（表現數字係最後一個入 raw 嘅主組件，Δ 加喺佢之後；
見 build_candidate.py）。每個賽日寫一個 part 檔，可中斷續跑。

用法：python3 replay_two_arms.py --arm main|noweight --out-dir <dir> [--workers 1] [--since ... --until ...]
資料：EXP-20261209-01 dev bundle（hkjc-1213-fix-20261216/colab/work 嘅 data／data_root，2024-07-14 截止）；
code：本 worktree（現役）。只限 2020-09-01..2024-07-31。
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

REPO = Path(__file__).resolve().parents[4]
BUNDLE = Path("/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/hkjc-1213-fix-20261216/colab/work")
DEV_START, DEV_END = "2020-09-01", "2024-07-31"
_STATE: dict = {}


def _paths():
    for p in (REPO / ".agents/skills/hkjc_racing/hkjc_reflector/scripts",
              REPO / ".agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts",
              REPO, REPO / ".agents/skills/shared_racing", REPO / ".agents/skills/shared_racing/scripts",
              REPO / ".agents/scripts"):
        if str(p) not in sys.path:
            sys.path.insert(0, str(p))


def _env(data_root: Path):
    os.environ["WONGCHOI_DATA_ROOT"] = str(data_root)
    os.environ["WC_DISABLE_HKJC_PROFILE_ENRICH"] = "1"
    os.environ["WC_DISABLE_POST_SUCCESS_DEPLOY"] = "1"
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
    for k in ("WC_HKJC_GUEST_HISTORY", "WC_HKJC_FIX_SAMEDIST", "WC_HKJC_FIX_FOREIGN_STARTS", "WC_HKJC_LIVE_CARD"):
        os.environ.pop(k, None)


def neutralize_weight():
    """noweight 臂：將所有負磅換算中性化（同場每匹一樣 = 冇換算）。返回改動清單供記錄。"""
    from hkjc_racing_engine import performance_figure, scoring, past_runs
    from hkjc_racing_engine import _leaves
    performance_figure.BETA_LB = 0.0
    scoring.L400_WEIGHT_ADJUST = False
    past_runs.WEIGHT_SECONDS_PER_KM_PER_LB = 0.0
    cls = next(c for c in vars(_leaves).values() if isinstance(c, type) and hasattr(c, "_weight_score"))
    orig = cls._weight_score

    def _ws(self, features):
        gap = self._value("rating_gap")
        try:
            has_gap = gap is not None and str(gap).strip() != "" and float(gap) == float(gap)
        except (TypeError, ValueError):
            has_gap = False
        if has_gap:
            return orig(self, features)
        return 60, "負磅中性化臂：冇官方評分差距，負磅後備改為中性 60。", "missing_neutral"
    cls._weight_score = _ws
    return ["performance_figure.BETA_LB=0", "scoring.L400_WEIGHT_ADJUST=False",
            "past_runs.WEIGHT_SECONDS_PER_KM_PER_LB=0", f"{cls.__name__}._weight_score fallback→60"]


def _init(arm: str):
    data, data_root = BUNDLE / "data", BUNDLE / "data_root"
    _env(data_root)
    _paths()
    import pandas as pd
    import pit_backtest
    import hkjc_history_replay_profile as hprof
    import hkjc_history_replay_pit as hpit
    dev_df = pd.read_csv(data / "pit_rows_dev.csv.gz", low_memory=False)
    dev_df["Date"] = dev_df["Date"].astype(str)
    if "SeasonTag" not in dev_df.columns:
        dev_df["SeasonTag"] = dev_df["Date"].map(pit_backtest._season_tag)
    pit_backtest.load_all_rows = lambda: dev_df
    hpit.load_all_rows_extended = lambda: dev_df
    from hkjc_racing_engine import guest_jockey
    from collections import defaultdict
    histories = defaultdict(list)
    for r in dev_df.itertuples():
        if isinstance(r.Jockey, str) and pd.notna(r.Rank) and float(r.Rank).is_integer() and r.Rank > 0:
            histories[r.Jockey].append({"date": str(r.Date)[:10], "jockey": r.Jockey, "pos": str(int(r.Rank))})
    guest_jockey.load_results = lambda day: histories
    hprof.ARCHIVE = data / "horses_dev.jsonl.gz"
    hprof.install()
    patches = neutralize_weight() if arm == "noweight" else []

    import hkjc_auto_orchestrator as orch
    import hkjc_eval_harness as harn
    import rescore_backtest
    from eval_metrics import race_metrics
    from hkjc_racing_engine import performance_figure
    from hkjc_racing_engine.market_history import horse_code

    orig_apply = performance_figure.apply

    def apply_and_stash(horses, race_context=None):
        pre = {}
        for k, h in horses.items():
            if not isinstance(h, dict) or not isinstance(h.get("python_auto"), dict):
                continue
            d = h.get("_data") if isinstance(h.get("_data"), dict) else {}
            ft = d.get("sectional_ft") or {}
            rs = h["python_auto"].get("run_style") or {}
            pre[k] = {"code": horse_code(h), "first_v": ft.get("first_v"), "total_v": ft.get("total_v"),
                      "ft_points": ft.get("points"), "habit": rs.get("habit"), "tw": performance_figure._weight(h),
                      "raw_pre_pf": h["python_auto"].get("ability_score_raw")}
        n = orig_apply(horses, race_context)
        for k, info in pre.items():
            auto = horses[k]["python_auto"]
            pf = auto.get("performance_figure") or {}
            info["figW"] = pf.get("figure")
            info["pf_delta"] = auto.get("performance_figure_delta")
            auto["_fr301"] = info
        return n
    performance_figure.apply = apply_and_stash

    orch._atomic_write_json = lambda *a, **k: None
    orch.write_prepared_race_outputs = lambda *a, **k: (Path("replay.md"), Path("replay.csv"))
    orch.HKJCAutoOrchestrator._emit_event = lambda *a, **k: None
    _STATE.update(orch=orch, harn=harn, pit=pit_backtest, bt=rescore_backtest, race_metrics=race_metrics,
                  all_rows=pit_backtest.load_all_rows(), patches=patches)


def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f else None


def score_meeting(task):
    md_str, arm, part_dir = task
    md = Path(md_str)
    part = Path(part_dir) / f"{md.name}.jsonl"
    if part.exists():
        return md.name, "skip"
    t0 = time.monotonic()
    if not _STATE:
        _init(arm)
    st = _STATE
    orch, harn, pit, bt, race_metrics = st["orch"], st["harn"], st["pit"], st["bt"], st["race_metrics"]
    day = harn.MEETING_RE.match(md.name).group(1)
    assert DEV_START <= day <= DEV_END, day
    pit.inject_as_of(st["all_rows"], day)
    result_files = [p for p in sorted(md.glob("*全日賽果.json")) if not p.name.startswith("._") and bt.is_materialized_file(p)]
    if len(result_files) != 1:
        raise ValueError(f"expected one results file: {md}")
    actual = bt.load_results(result_files[0])
    orchestrator = orch.HKJCAutoOrchestrator(md)
    rows = []
    for race_file in sorted((p for p in md.glob("Race_*_Logic.json") if not p.name.startswith("._")), key=bt.race_num_from_path):
        race_no = bt.race_num_from_path(race_file)
        if race_no not in actual:
            continue
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                logic = orchestrator.score_race(race_file)
        except Exception as exc:
            rows.append({"meeting": md.name, "race": race_no, "error": f"{type(exc).__name__}: {exc}"[:300]})
            continue
        if not logic:
            rows.append({"meeting": md.name, "race": race_no, "error": "score_race_failed"})
            continue
        positions = actual[race_no]
        picks = harn._ranking(logic)
        metrics = race_metrics(picks, [h for h, p in positions.items() if p <= 3], actual_pos=positions)
        metrics["mean_top3_model_rank"] = metrics.get("top3_mean_model_rank")
        horses = []
        for number, horse in (logic.get("horses") or {}).items():
            auto = horse.get("python_auto") if isinstance(horse, dict) else None
            if not isinstance(auto, dict) or not isinstance(auto.get("matrix_scores"), dict):
                continue
            x = dict(auto.get("_fr301") or {})
            for k in list(x):
                if k != "code":
                    x[k] = _num(x[k])
            horses.append({
                "n": int(number), "pos": positions.get(int(number)), "raw": float(auto.get("ability_score_raw")),
                "debut": any("debut" in str(c).lower() for c in auto.get("reason_codes") or []),
                "m": {k: float(v) for k, v in auto["matrix_scores"].items()},
                "sf_delta": _num(auto.get("straight_figure_delta")),
                "x": x,
            })
        rows.append({"arm": arm, "date": day, "meeting": md.name, "race": race_no, **harn._race_context(logic),
                     "field": len(positions), "picks": picks,
                     **{k: metrics.get(k) for k in ("gold", "gold_strict", "good_positional", "champion", *harn.RANKING_METRICS)},
                     "horses": horses})
    tmp = part.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    tmp.rename(part)
    return md.name, f"{time.monotonic() - t0:.1f}s {len(rows)} rows"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--arm", required=True, choices=["main", "noweight"])
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--meetings-root", required=True)
    ap.add_argument("--workers", type=int, default=1)
    ap.add_argument("--since", default=DEV_START)
    ap.add_argument("--until", default=DEV_END)
    a = ap.parse_args()
    if not (DEV_START <= a.since <= a.until <= DEV_END):
        raise SystemExit("date outside dev")
    _paths()
    import re
    pat = re.compile(r"^(\d{4}-\d{2}-\d{2})_(?:ShaTin|HappyValley)$")
    meetings = [p for p in sorted(Path(a.meetings_root).iterdir())
                if (m := pat.fullmatch(p.name)) and a.since <= m.group(1) <= a.until and p.is_dir()]
    part_dir = Path(a.out_dir) / a.arm
    part_dir.mkdir(parents=True, exist_ok=True)
    tasks = [(str(m), a.arm, str(part_dir)) for m in meetings]
    t0 = time.monotonic()
    print(f"[{a.arm}] {len(tasks)} meetings, workers={a.workers}", flush=True)
    if a.workers <= 1:
        it = map(score_meeting, tasks)
    else:
        ex = ProcessPoolExecutor(max_workers=a.workers)
        it = ex.map(score_meeting, tasks, chunksize=1)
    for i, (name, msg) in enumerate(it, 1):
        print(f"[{a.arm}] {i}/{len(tasks)} {name} {msg} (elapsed {time.monotonic() - t0:.0f}s)", flush=True)
    if a.arm == "noweight":
        print("patches:", neutralize_weight.__doc__, flush=True)


if __name__ == "__main__":
    main()
