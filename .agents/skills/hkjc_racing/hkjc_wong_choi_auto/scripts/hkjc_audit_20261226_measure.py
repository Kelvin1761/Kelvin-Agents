#!/usr/bin/env python3
"""2026-12-26 香港評分引擎審計：修正影響量度（只讀，唔寫任何檔）。

範圍：dev 期 2020-09-01 → 2024-07-31 嘅本機賽日資料夾（`YYYY-MM-DD_ShaTin|HappyValley`，
要有 Race_*_Logic.json）。日期 ≥ 2024-08-01（holdout）一律唔讀，撞到即停。
時間上限 50 秒；超時就停低，輸出標 `truncated: true`。

逐項量（全部係「已存 Logic → 新規則」嘅邊際影響，唔重跑成條 pipeline）：
  #1 換馬身份：Logic 烙號 ≠ 排位表烙號嘅匹數（新規則會拒絕重評該場，分數冇得比）。
  #3 有港績馬嘅同日／未來海外列：受影響匹數；RacingEngine 截前／截後原始分差；場內首選／頭四變動。
  #4 舊檔未來往績（假設馬匹頁讀唔到）：受影響匹數；轉場＋同程場地＋大幅增程三個後置組件場內差。
  #5 TabICL 轉場扣返：非零 surface_move_delta 匹數同幅度。
  #6 賽果庫空白拆段速：全場冇表現數字但有拆段速嘅場（上限估計），sectional_removed 幅度。
  #7 場地英文代碼：受影響場數；檔位 × 跑法（跑法表唔讀 → 全部當 U，只量逐檔格）＋轉場＋同程場地差。
  #8 路程影子漏馬：漏馬場數；補返正式分之後影子頭四變唔變。
  #9 封頂後影子／顯示：顯示尺唔符匹數；影子套封頂後頭四變唔變（按 profile）。
  #10 初出馬：匹數（只修契約，唔改分）。
用法：python3 hkjc_audit_20261226_measure.py [--root HK_RACING]
"""
from __future__ import annotations

import argparse
import copy
import json
import re
import statistics
import sys
import time
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[4]
for _p in (HERE, REPO, REPO / ".agents" / "scripts"):
    sys.path.insert(0, str(_p))

DEV_START, DEV_END = "2020-09-01", "2024-07-31"
HOLDOUT_START = "2024-08-01"
MEETING_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})_(ShaTin|HappyValley)$")
BUDGET_SECONDS = 50.0


def _dist(values):
    vals = sorted(abs(float(v)) for v in values)
    if not vals:
        return {"n": 0}
    return {"n": len(vals), "mean": round(statistics.fmean(vals), 4), "median": round(statistics.median(vals), 4),
            "p90": round(vals[min(len(vals) - 1, int(0.9 * len(vals)))], 4), "max": round(vals[-1], 4)}


def _top(scores: dict, k=4):
    return [n for n, _ in sorted(scores.items(), key=lambda kv: (-kv[1], int(kv[0]) if str(kv[0]).isdigit() else 999))][:k]


def _rank_change(base: dict, delta: dict):
    new = {k: base[k] + delta.get(k, 0.0) for k in base}
    a, b = _top(base), _top(new)
    return {"top1": bool(a[:1] != b[:1]), "top4_set": set(a) != set(b), "top4_order": a != b}


# ---- 舊版（修正前）邏輯，只喺記憶體用嚟對比 ----
def _old_today_surface(ctx):
    venue = str(ctx.get("venue") or "")
    track = str(ctx.get("track") or ctx.get("surface") or "")
    if "全天候" in track or "AWT" in track.upper() or "泥" in track:
        return "泥地"
    if "跑馬地" in venue:
        return "谷草"
    if "沙田" in venue:
        return "田草"
    return None


def _old_draw_group(ctx):
    track = str(ctx.get("track") or ctx.get("surface") or "")
    m = re.search(r"\d{3,4}", str(ctx.get("distance") or ""))
    if not m:
        return None
    dist = int(m.group())
    awt = "全天候" in track or "AWT" in track.upper() or "ALL WEATHER" in track.upper()
    g = "HV" if "跑馬地" in str(ctx.get("venue") or "") else ("AWT" if awt else ("STR" if dist == 1000 else "ST"))
    return g + ("S" if dist <= 1200 else "L")


def _post_component_adds(horses, ctx, today, *, draw_group=None):
    """轉場＋同程場地＋大幅增程（＋可選檔位 × 跑法）嘅場內加減分；組件關咗就當 0。"""
    from hkjc_racing_engine import distance_move, draw_style, surface_move, venue_distance
    total = {k: 0.0 for k in horses}
    if surface_move.ENABLED and today is not None:
        for k, v in surface_move.adjustments(horses, today)[0].items():
            total[k] += v
    if venue_distance.ENABLED and today is not None:
        for k, v in venue_distance.adjustments(horses, today, ctx.get("distance"))[0].items():
            total[k] += v
    if getattr(distance_move, "ENABLED", True):
        for k, v in distance_move.adjustments(horses, ctx.get("distance")).items():
            total[k] += v
    if draw_group is not None and draw_style.ENABLED:
        original = draw_style.group
        draw_style.group = draw_group          # 只改記憶體入面嘅函數參照，量完即還原
        try:
            for k, v in draw_style.adjustments(horses, ctx, str(ctx.get("race_date") or "")[:10], None)[0].items():
                total[k] += v
        finally:
            draw_style.group = original
    return total


def main():
    raise RuntimeError("量度暫停：引擎外部資料未隔離 dev，統計亦未核實；不可用作審批")
    import hkjc_auto_orchestrator as orch
    from hkjc_racing_engine import draw_style, foreign_scored, foreign_shadow, scoring
    from hkjc_racing_engine.engine_core import RacingEngine
    from hkjc_racing_engine.venue_names import canonical_venue

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=None)
    args = parser.parse_args()
    if args.root is None:
        import wongchoi_paths
        args.root = Path(wongchoi_paths.HK_RACING)

    import logging
    logging.disable(logging.WARNING)     # 逐匹「已剔走」警告唔洗印
    started = time.monotonic()
    out = {"root": str(args.root), "window": [DEV_START, DEV_END], "meetings": 0, "races": 0, "horses": 0,
           "truncated": False, "errors": 0}
    acc = {k: {"races": set(), "horses": 0, "diffs": [], "top1": 0, "top4_set": 0, "top4_order": 0}
           for k in ("1", "3", "4", "5", "6", "7", "8", "9")}
    acc["9"]["display_mismatch"] = 0
    acc["9"]["by_profile"] = {}
    acc["10"] = {"horses": 0}

    def hit(key, race_id, n_horses=0, diffs=(), change=None):
        acc[key]["races"].add(race_id)
        acc[key]["horses"] += n_horses
        acc[key]["diffs"].extend(diffs)
        if change:
            for flag in ("top1", "top4_set", "top4_order"):
                acc[key][flag] += int(change[flag])

    meetings = []
    for path in sorted(args.root.iterdir()):
        m = MEETING_RE.match(path.name)
        if not m or not path.is_dir():
            continue
        day = m.group(1)
        if day >= HOLDOUT_START:
            continue                      # holdout 同之後：唔讀
        if DEV_START <= day <= DEV_END:
            meetings.append((day, path))

    for day, meeting in meetings:
        if time.monotonic() - started > BUDGET_SECONDS:
            out["truncated"] = True
            break
        assert day < HOLDOUT_START
        out["meetings"] += 1
        race_day = date.fromisoformat(day)
        for logic_path in sorted(meeting.glob("Race_*_Logic.json")):
            rn = re.fullmatch(r"Race_(\d+)_Logic\.json", logic_path.name)
            if not rn:
                continue
            race_id = f"{day}#R{rn.group(1)}"
            try:
                logic = json.loads(logic_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                out["errors"] += 1
                continue
            horses = {k: h for k, h in (logic.get("horses") or {}).items() if isinstance(h, dict)}
            ctx = dict(logic.get("race_analysis") or {}, race_date=day)
            scored = {k: h for k, h in horses.items() if isinstance(h.get("python_auto"), dict)
                      and h["python_auto"].get("ability_score_raw") is not None}
            out["races"] += 1
            out["horses"] += len(horses)
            base = {k: float(h["python_auto"]["ability_score_raw"]) for k, h in scored.items()}
            try:
                # ---- #1
                cards = list(meeting.glob(f"* Race {rn.group(1)} 排位表.md"))
                if cards:
                    _cls, info = orch._parse_racecard_meta(cards[0].read_text(encoding="utf-8"))
                    n = sum(1 for k, h in horses.items()
                            if (o := orch._runner_brands(h)) and (c := orch._runner_brands(info.get(str(k)) or {}))
                            and not o & c)
                    if n:
                        hit("1", race_id, n)

                # ---- #3
                delta3 = {}
                for k, h in scored.items():
                    rows = [*((h.get("_data") or {}).get("pdf_overseas_races") or []), *(h.get("pdf_overseas_races") or [])]
                    if not rows or len(foreign_shadow._drop_same_day_and_future(rows, day)) == len(rows):
                        continue
                    if foreign_shadow.is_visitor(h) or foreign_scored.is_zero_hk_pp(h):
                        continue
                    before = copy.deepcopy(h)
                    after = copy.deepcopy(h)
                    foreign_shadow.truncate_foreign_overseas_rows({"x": after}, day)
                    ra = RacingEngine(before, ctx).analyze_horse()["ability_score_raw"]
                    rb = RacingEngine(after, ctx).analyze_horse()["ability_score_raw"]
                    delta3[k] = float(rb) - float(ra)
                if delta3:
                    hit("3", race_id, len(delta3), delta3.values(), _rank_change(base, delta3))

                # ---- #4（假設馬匹頁讀唔到，沿用舊檔往績）
                cleaned, n4 = dict(scored), 0
                for k, h in scored.items():
                    hist = (h.get("_data") or {}).get("hk_history")
                    if not isinstance(hist, list) or not any(
                            isinstance(r, dict) and (d := orch._profile_entry_date(str(r.get("date") or "")[:10]))
                            and d >= race_day for r in hist):
                        continue
                    copied = {**h, "_data": copy.deepcopy(h["_data"])}
                    orch._filter_fallback_history(copied, race_day)
                    cleaned[k] = copied
                    n4 += 1
                if n4:
                    today = _old_today_surface(ctx)
                    old = _post_component_adds(scored, ctx, today)
                    new = _post_component_adds(cleaned, ctx, today)
                    delta4 = {k: new[k] - old[k] for k in scored}
                    hit("4", race_id, n4, [v for v in delta4.values() if abs(v) > 1e-9], _rank_change(base, delta4))

                # ---- #5
                d5 = [float(h["python_auto"].get("surface_move_delta") or 0.0) for h in scored.values()]
                d5 = [v for v in d5 if abs(v) > 1e-9]
                if d5:
                    hit("5", race_id, len(d5), d5)

                # ---- #6（上限估計：全場冇表現數字但有拆段速）
                pfs = [h["python_auto"].get("performance_figure") for h in scored.values()]
                if pfs and all(isinstance(p, dict) and p.get("figure") is None for p in pfs):
                    removed = [float(p.get("sectional_removed") or 0.0) for p in pfs]
                    if any(abs(v) > 1e-9 for v in removed):
                        delta6 = {k: -float(p.get("sectional_removed") or 0.0) for k, p in zip(scored, pfs)}
                        hit("6", race_id, len(scored), removed, _rank_change(base, delta6))

                # ---- #7
                venue_raw = str(ctx.get("venue") or "")
                venue_new = canonical_venue(venue_raw)
                old_group, new_group = _old_draw_group(ctx), draw_style.group(dict(ctx, venue=venue_new))
                old_today = _old_today_surface(ctx)
                new_today = _old_today_surface(dict(ctx, venue=venue_new))
                if (old_group != new_group or old_today != new_today) and scored:
                    ctx_new = dict(ctx, venue=venue_new)
                    old = _post_component_adds(scored, ctx, old_today, draw_group=_old_draw_group)
                    new = _post_component_adds(scored, ctx_new, new_today, draw_group=draw_style.group)
                    delta7 = {k: new[k] - old[k] for k in scored}
                    hit("7", race_id, sum(abs(v) > 1e-9 for v in delta7.values()),
                        [v for v in delta7.values() if abs(v) > 1e-9], _rank_change(base, delta7))

                # ---- #8
                v2 = (logic.get("python_auto_shadow_verdicts") or {}).get("distance_suitability_v2") or {}
                ranked = {str(r.get("horse_number")): float(r.get("ability_score", 0.0)) for r in v2.get("ranking") or []}
                missing = [k for k in scored if k not in ranked]
                if ranked and missing:
                    filled = dict(ranked, **{k: float(scored[k]["python_auto"].get("ability_score", 0.0)) for k in missing})
                    a, b = _top(ranked), _top(filled)
                    acc["8"]["races"].add(race_id)
                    acc["8"]["horses"] += len(missing)
                    acc["8"]["top4_set"] += int(set(a) != set(b))
                    acc["8"]["top4_order"] += int(a != b)
                    acc["8"]["top1"] += int(a[:1] != b[:1])

                # ---- #9
                before9, after9 = {}, {}
                for k, h in scored.items():
                    auto = h["python_auto"]
                    rob = auto.get("race_shape_robustness") or {}
                    shape_raw = (auto.get("matrix_scores") or {}).get("race_shape")
                    disp = (auto.get("matrix_scores_display") or {}).get("race_shape")
                    if shape_raw is not None and disp is not None:
                        want = scoring.to_dimension_display("race_shape", shape_raw)
                        if want is not None and abs(float(disp) - round(want, 2)) > 0.01:
                            acc["9"]["display_mismatch"] += 1
                            acc["9"]["races"].add(race_id)
                    debut = any("debut" in str(c).lower() for c in auto.get("reason_codes") or [])
                    acc["10"]["horses"] += int(debut)
                    for name, cand in (auto.get("shadow_profiles") or {}).items():
                        if not isinstance(cand, dict) or name == "race_shape_legacy_unbounded":
                            continue
                        try:
                            before9.setdefault(name, {})[k] = float(cand["ability_score_raw"])
                        except (KeyError, TypeError, ValueError):
                            continue
                        c2 = copy.deepcopy(cand)
                        if rob.get("applied"):
                            weight = (scoring.DEBUT_MATRIX_WEIGHTS if debut else scoring.MATRIX_WEIGHTS)["race_shape"]
                            orch._cap_shadow_race_shape(c2, float(rob["meeting_median"]), float(rob["cap"]),
                                                        float(rob["base_race_shape"]), weight)
                        after9.setdefault(name, {})[k] = float(c2["ability_score_raw"])
                for name in before9:
                    if len(before9[name]) != len(scored):
                        continue
                    diffs = [after9[name][k] - before9[name][k] for k in before9[name]]
                    a, b = _top(before9[name]), _top(after9[name])
                    rec = acc["9"]["by_profile"].setdefault(name, {"races_changed_raw": 0, "top4_set": 0, "top1": 0, "diffs": []})
                    if any(abs(d) > 1e-9 for d in diffs):
                        rec["races_changed_raw"] += 1
                        rec["diffs"].extend(d for d in diffs if abs(d) > 1e-9)
                    rec["top4_set"] += int(set(a) != set(b))
                    rec["top1"] += int(a[:1] != b[:1])
            except Exception as exc:  # 量度唔可以因一場壞檔停；記數
                out["errors"] += 1
                out.setdefault("error_samples", []).append(f"{race_id}: {type(exc).__name__}: {exc}"[:200])

    for key, rec in acc.items():
        if key == "10":
            out["item_10"] = rec
            continue
        item = {"races": len(rec["races"]), "horses": rec["horses"]}
        if rec.get("diffs"):
            item["abs_raw_diff"] = _dist(rec["diffs"])
        for flag in ("top1", "top4_set", "top4_order"):
            if rec.get(flag):
                item[f"races_{flag}_changed"] = rec[flag]
        if key == "9":
            item["display_mismatch_horses"] = rec["display_mismatch"]
            item["shadow_by_profile"] = {n: {**{k: v for k, v in r.items() if k != "diffs"}, "abs_raw_diff": _dist(r["diffs"])}
                                         for n, r in rec["by_profile"].items()}
        out[f"item_{key}"] = item
    out["seconds"] = round(time.monotonic() - started, 1)
    out.setdefault("error_samples", [])
    out["error_samples"] = out["error_samples"][:10]
    print(json.dumps(out, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
