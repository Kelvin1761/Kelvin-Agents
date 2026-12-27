#!/usr/bin/env python3
"""只讀量度：2026-12-26 審計 #1／#5（修正前後段速輸入）同 #7（上仗賠率口徑，只量唔改）。

* 只用 dev 期（hkjc_replay_compare_v5.WIN["dev"] = 2020-09-01..2024-07-31）本機資料；
  讀到任何 dev_end 之後嘅日子即刻停（HoldoutLeak），唔會靜靜跳過。
* 唔寫任何檔；結果印去 stdout（JSON）。
* #1／#5：每場用同一份 Logic `_data`，
    舊 = 按馬號配對、賽績檔頂部負磅（修正前 `past_runs.attach` 嘅行為）；
    新 = `past_runs.attach`（表頭／馬名核對＋排位表實際負磅）。
  比較 L400 入分值同 SpeedScorer 段速維度分（未經權重、未計最終排名 —— 要成條評分線先知，一分鐘內做唔到）。
* #7：每匹馬每仗，「最近一仗有數字名次」（現行 market_history 表口徑）vs
  「最近一仗 starts.is_valid_start」嘅獨贏賠率；數有幾多匹次唔同，同 β·Δlog 賠率（只計自己嗰項，未扣場均）。

    必須提供 --meeting-root、--results-root、--dev-sectional-rows（只含 dev 或之前嘅 rows JSON）。
"""
from __future__ import annotations

import argparse
import copy
import json
import math
import re
import sys
import time
from collections import Counter
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[4]
AUTO = REPO / ".agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts"
for p in (HERE, AUTO, REPO / ".agents/skills/hkjc_racing/hkjc_wong_choi/scripts",
          REPO / ".agents/scripts", REPO):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

DEV_START, DEV_END = "2020-09-01", "2024-07-31"   # 同 hkjc_replay_compare_v5.WIN["dev"]；下面會對返
MEETING_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})_(ShaTin|HappyValley)$")
VENUE = {"ShaTin": "沙田", "HappyValley": "跑馬地"}


class HoldoutLeak(RuntimeError):
    pass


def _guard(day: str, where: str) -> None:
    if day > DEV_END:
        raise HoldoutLeak(f"{where}: {day} 喺 dev_end {DEV_END} 之後")


def _validate_sectional_rows(rows) -> None:
    if not isinstance(rows, list) or not rows:
        raise ValueError("dev 段速 rows 冇樣本")
    for row in rows:
        day = date.fromisoformat(row["date"])
        _guard(day.isoformat(), "dev 段速 rows")
        if row["season"] != day.year - (day.month < 9):
            raise ValueError(f"段速季節同日期唔一致：{day}")


def _check_window() -> None:
    import hkjc_replay_compare_v5 as v5
    if tuple(v5.WIN["dev"]) != (DEV_START, DEV_END):
        raise SystemExit(f"dev 窗口唔一致：{v5.WIN['dev']} vs {(DEV_START, DEV_END)}")


def _pct(values: list[float]) -> dict:
    if not values:
        return {"n": 0}
    v = sorted(values)
    q = lambda f: round(v[min(len(v) - 1, int(f * (len(v) - 1) + 0.5))], 4)  # noqa: E731
    return {"n": len(v), "p50": q(0.5), "p90": q(0.9), "p99": q(0.99), "max": round(v[-1], 4),
            "mean": round(sum(v) / len(v), 4)}


def _speed(data: dict, ctx: dict) -> tuple[float, float | None]:
    from hkjc_racing_engine.features import speed
    score, _ = speed.SpeedScorer({"_data": data}, ctx).compute()
    adj = speed.l400_weight_adjustment(data)
    return float(score), (adj["adjusted"] if adj else speed.parse_float(data.get("raw_l400")))


def measure_past_runs(root: Path, rows: list) -> dict:
    """用明確驗證過嘅 dev rows，並還原呼叫前嘅段速快取。"""
    _validate_sectional_rows(rows)
    sys.path.insert(0, str(REPO / ".agents/skills/hkjc_racing/hkjc_race_extractor/scripts"))
    import hkjc_pit_sections_build
    from hkjc_racing_engine import pit_sections
    previous = pit_sections._TABLE
    try:
        pit_sections._TABLE = hkjc_pit_sections_build.build(rows)
        return _measure_past_runs(root)
    finally:
        pit_sections._TABLE = previous


def _measure_past_runs(root: Path) -> dict:
    import hkjc_auto_orchestrator as orch
    from hkjc_racing_engine import past_runs

    stats = Counter()
    races_hit = {"identity": set(), "name": set(), "weight": set(), "any_score": set()}
    speed_diff, l400_diff = {"identity": [], "name": [], "weight": []}, {"identity": [], "name": [], "weight": []}
    for md in sorted(root.iterdir()):
        m = MEETING_RE.match(md.name)
        if not m or not md.is_dir() or not (DEV_START <= m.group(1) <= DEV_END):
            continue
        _guard(m.group(1), str(md))
        day = date.fromisoformat(m.group(1))
        stats["meetings"] += 1
        for logic_path in sorted(md.glob("Race_*_Logic.json")):
            try:
                logic = json.loads(logic_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                stats["logic_unreadable"] += 1
                continue
            ctx = dict(logic.get("race_analysis") or {})
            rno = re.search(r"Race_(\d+)_Logic", logic_path.name).group(1)
            ctx.setdefault("race_number", int(rno))
            ctx["venue"] = VENUE[m.group(2)]
            stats["races"] += 1
            fg_paths = list(md.glob(f"*Race {rno} 賽績.md"))
            if len(fg_paths) != 1:
                stats["races_no_formguide"] += 1
                continue
            text = fg_paths[0].read_text(encoding="utf-8")
            rc_paths = list(md.glob(f"*Race {rno} 排位表.md"))
            rc_info = orch._parse_racecard_meta(rc_paths[0].read_text(encoding="utf-8"))[1] if len(rc_paths) == 1 else {}
            stats["races_with_racecard"] += bool(rc_info)
            header_problem = past_runs.identity_error(past_runs.formguide_header(text), ctx, day)
            parsed = past_runs.parse_formguide(text)
            today_class = past_runs.class_code(ctx.get("race_class"))
            key = f"{m.group(1)} R{rno}"
            new_horses, old_rows = {}, {}
            for num, horse in (logic.get("horses") or {}).items():
                if not isinstance(horse, dict) or not str(num).isdigit():
                    continue
                base = {k: v for k, v in copy.deepcopy(horse.get("_data") or {}).items()
                        if k not in past_runs.PAST_RUN_KEYS}
                info = rc_info.get(str(num)) or {}
                name = info.get("horse_name") or horse.get("horse_name")
                entry = parsed.get(int(num))
                if not entry:
                    continue
                stats["horses"] += 1
                old = copy.deepcopy(base)
                past_runs.attach_entry(old, entry, day, today_class, entry["today_weight"])   # 修正前：淨按馬號
                old_rows[str(num)] = old
                new = copy.deepcopy(base)
                if info.get("weight") is not None:
                    new["racecard_carried_weight"] = int(info["weight"])
                new_horses[str(num)] = {"horse_name": name, "_data": new}
            nctx = dict(ctx)
            past_runs.attach(text, new_horses, nctx, day)
            mismatched = {r["horse_number"] for r in nctx.get("past_runs_name_mismatch", [])}
            for num, old in old_rows.items():
                new = new_horses[num]["_data"]
                info = rc_info.get(num) or {}
                if (not header_problem and num not in mismatched
                        and info.get("weight") is not None
                        and parsed[int(num)]["today_weight"] is not None):
                    stats["weight_comparable_horses"] += 1
                if header_problem:
                    kind = "identity"
                elif num in mismatched:
                    kind = "name"
                elif old.get("formguide_today_weight") != new.get("formguide_today_weight"):
                    kind = "weight"
                else:
                    continue
                stats[f"horses_{kind}"] += 1
                races_hit[kind].add(key)
                s_old, l_old = _speed(old, ctx)
                s_new, l_new = _speed(new, ctx)
                speed_diff[kind].append(s_new - s_old)
                if l_old is not None and l_new is not None:
                    l400_diff[kind].append(l_new - l_old)
                if abs(s_new - s_old) > 1e-9:
                    stats[f"horses_{kind}_speed_changed"] += 1
                    races_hit["any_score"].add(key)
    if not stats["horses"]:
        raise ValueError("回放冇可量度樣本")
    return {
        "counts": dict(stats),
        "weight_coverage": {"comparable_horses": stats["weight_comparable_horses"],
                            "status": "measured" if stats["weight_comparable_horses"] else "unmeasurable"},
        "races_affected": {k: len(v) for k, v in races_hit.items()},
        "speed_score_delta_new_minus_old": {k: _pct(v) for k, v in speed_diff.items()},
        "speed_score_abs_delta": {k: _pct([abs(x) for x in v]) for k, v in speed_diff.items()},
        "l400_input_delta_seconds": {k: _pct(v) for k, v in l400_diff.items()},
        "note": "段速維度分（未乘權重、未計最終排名）；identity=成場表頭唔啱，name=同號唔同馬，weight=排位表實際負磅≠賽績檔頂部負磅",
    }


def measure_prev_odds(root: Path) -> dict:
    from hkjc_racing_engine.market_history import BETA_LOG_ODDS
    from hkjc_racing_engine.starts import is_valid_start

    folder = root / "_research_old_season_results"
    runs: dict[str, list] = {}
    seen = Counter()
    for fp in sorted(folder.glob("*.json")):
        day = fp.stem
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day) or day > DEV_END:
            continue            # dev_end 之後嘅檔一律唔開
        _guard(day, str(fp))
        try:
            data = json.loads(fp.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            seen["unreadable"] += 1
            continue
        for race_key, race in data.items():
            if not isinstance(race, dict):
                continue
            for row in race.get("results", []):
                code = re.search(r"\(([A-Z]\d{3})\)\s*$", str(row.get("horse_name", "")))
                if not code:
                    continue
                raw = str(row.get("pos", "")).strip()
                digits = re.sub(r"\D", "", raw)
                numeric = bool(digits) and int(digits) > 0
                try:
                    odds = float(row.get("win_odds"))
                    odds = odds if odds > 0 else None
                except (TypeError, ValueError):
                    odds = None
                seen["rows"] += 1
                seen["rows_non_numeric_valid_start"] += (not numeric and is_valid_start(raw))
                seen["rows_non_numeric_valid_start_with_odds"] += (not numeric and is_valid_start(raw) and odds is not None)
                runs.setdefault(code.group(1), []).append((day, f"{race_key}", numeric, is_valid_start(raw), odds))
    records_changed, odds_changed, races, shift, kinds = 0, 0, set(), [], Counter()
    targets = 0
    for code, rows in runs.items():
        rows.sort()
        cur = alt = None   # (day, odds)
        for day, race_key, numeric, valid, odds in rows:
            if DEV_START <= day <= DEV_END and valid:
                targets += 1
                cur_d = cur[0] if cur else None
                alt_d = alt[0] if alt else None
                if cur_d != alt_d:
                    records_changed += 1
                if (cur[1] if cur else None) != (alt[1] if alt else None):
                    odds_changed += 1
                    races.add(f"{day} R{race_key}")
                    if cur is None:
                        kinds["現行冇上仗賠率→改口徑有"] += 1
                        shift.append(abs(BETA_LOG_ODDS * math.log(alt[1])))   # 粗略：未計 missing 指示同場均
                    else:
                        kinds["現行讀上上仗→改口徑讀真上仗"] += 1
                        shift.append(abs(BETA_LOG_ODDS * (math.log(alt[1]) - math.log(cur[1]))))
            # dev 開始前（2019/20）嘅仗只當歷史，唔做目標；都係 dev_end 之前。
            if numeric and odds is not None:
                cur = (day, odds)
            if valid and odds is not None:
                alt = (day, odds)
    if not targets:
        raise ValueError("舊季賽果冇可量度樣本")
    return {"rows_seen": dict(seen), "target_starts": targets, "records_changed": records_changed, "odds_changed": odds_changed,
            "races_affected": len(races), "kinds": dict(kinds),
            "abs_raw_shift_own_term": _pct(shift),
            "note": "β·Δlog 賠率只計自己嗰項（未扣場均、未計 missing 指示變化）；只量唔改，口徑由 Kelvin 定"}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--meeting-root", required=True)
    ap.add_argument("--results-root", required=True)
    ap.add_argument("--dev-sectional-rows", required=True, help="只含 dev 或以前、供段速表 builder 用嘅 rows JSON")
    args = ap.parse_args()
    _check_window()
    root = Path(args.meeting_root)
    rows = json.loads(Path(args.dev_sectional_rows).read_text(encoding="utf-8"))
    t0 = time.monotonic()
    out = {"dev_window": [DEV_START, DEV_END], "root": str(root)}
    out["audit_1_5_past_runs"] = measure_past_runs(root, rows)
    out["audit_7_prev_odds"] = measure_prev_odds(Path(args.results_root))
    out["elapsed_seconds"] = round(time.monotonic() - t0, 1)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
