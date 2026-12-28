#!/usr/bin/env python3
"""練馬師剩餘表現表：新版 vs 上一版 shadow 比較＋自動回退（EXP-20261125-08）。排程每晚重建表之後跑。

比咩（預先登記，改呢度 = 改規則，要開新實驗號）：
  * 只比**改寫咗舊歷史**嘅版本（`au_residual_versions.commit` 標 `shadow: pending`）。純追加新一日嘅重建
    唔比 —— 呢個表本身就係要每晚加新賽果，「多一日資料有冇用」唔係呢度要答嘅問題，而且晚晚比會變成
    晚晚做一次假設檢定（一個月 30 次，2.5% 單邊 → 好大機會亂咁回退）。
  * 新表**截到上一版 `as_of`** 先比：兩邊用同一個資訊截止日，差異 = 純粹「重建改寫咗舊紀錄」。
  * 窗口 = 啟用日（悉尼日期）**之後**嘅有賽果賽日，每 K = 7 個一個窗口、唔重疊，每個改寫版本最多 3 個窗口（頭 21 個賽日）。
    兩版都喺嗰啲賽日之前建好，查表又只攞賽日之前嘅紀錄，所以冇未來資料。每個窗口夠 7 日判一次就凍結
    （冇 optional stopping）。之後再有改寫版本或者回退 = 舊版本嘅窗口停（superseded），唔再判。
    點解要 3 個窗口：之後嘅重建通常係純追加，唔會再比，所以一個壞改寫只有自己嘅窗口可以捉到佢。
  * 只計兩版令最少一匹馬 overlay 唔同嘅場次；Δ = 每匹 Δlog-loss（新 − 舊），賽日 bootstrap 2,000（seed 0）。

近似（為咗平，唔重跑引擎）：
  1. 其他 leaf 全部凍結喺儲存值：分數 = 儲存 `ability_score` − 儲存 `trainer_residual_feature` + 該版 overlay。
  2. 校準 (a, α, γ) 兩邊共用 = `au_logloss_ruler.calibrations(…, "v2")` 喺儲存 live 分數上 walk-forward fit
     （只用之前賽日），唔係每邊各自 refit。overlay 差異相對成個分數細，共用校準嘅偏差細；而且偏差對兩邊一樣方向。
  3. 場內平均用有賽果嘅出賽馬（退出馬唔計），引擎 live 用成個 field —— 兩邊同一個近似。

判法：
  * 2026-12-29 起，Δ 95% CI 下界 > 0，而且相同新舊版本嘅歷史重跑亦確認傷害先自動退回。
  * 連續 3 個有差異窗口點估計 > 0 只發提示。每個新窗口封存當時證據。
  回退 = 指針指返（第一個）失敗版本嘅上一版＋鎖定；之後重建照存版本但唔啟用，直到 Kelvin `unpin`。

    python3 au_residual_shadow.py --data-root DIR --output STATUS.json [--apply]
"""
from __future__ import annotations

import argparse
import copy
import json
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
sys.path.insert(0, str(SCRIPT_DIR.parents[2] / "shared_racing"))
sys.path.insert(0, str(SCRIPT_DIR.parents[2] / "shared_racing" / "scripts"))

sys.path.append(str(SCRIPT_DIR.parents[2] / "shared_wong_choi"))  # 排最後：入面有同名 colab_job.py，唔准頂替正式嗰個
import rollback_verdict as rollback
import au_residual_versions as versions  # noqa: E402
from au_racing_engine import people_overlays as people  # noqa: E402

K_DAYS = 7
WINDOWS = 3          # 每個改寫版本最多判 3 個唔重疊窗口（頭 21 個賽日）
CONSECUTIVE = 3
BOOTSTRAP = 2000
EXPERIMENT = versions.EXPERIMENT


def overlay(trainer: str, field: list[str], date: str, table: dict) -> float:
    """同 `people_overlays.trainer_feature` 一樣（唔睇 live 開關，開關由 caller 檢查）。"""
    field = [t for t in field if t] or [trainer]
    mean = sum(people.trainer_raw(t, date, table) for t in field) / len(field)
    return round(people.TRAINER_BETA * (people.trainer_raw(trainer, date, table) - mean), 4)


def window_days(races: list[dict], activated_on: str, k: int = K_DAYS) -> list[str]:
    """啟用日之後（嚴格大過）頭 k 個有賽果嘅賽日。"""
    return sorted({r["date"] for r in races if str(r["date"]) > str(activated_on)})[:k]


def evaluate_window(races: list[dict], cal: dict, new_table: dict, prev_table: dict, *, seed: int = 0) -> dict:
    """races：窗口場次，rows 要有 live、tres、trainer、pos。→ {races_differ, runners, dlogloss: [pt, lo, hi]}。"""
    from au_logloss_ruler import _nll

    deltas, by_day = [], defaultdict(list)
    for race in races:
        if race["date"] not in cal:
            continue
        field = [x["trainer"] for x in race["rows"]]
        base = np.array([x["live"] - x["tres"] for x in race["rows"]], float)
        old = np.array([overlay(x["trainer"], field, race["date"], prev_table) for x in race["rows"]])
        new = np.array([overlay(x["trainer"], field, race["date"], new_table) for x in race["rows"]])
        if not (old != new).any():
            continue
        lo, n = _nll(race, cal[race["date"]], base + old, "v2")
        ln, _ = _nll(race, cal[race["date"]], base + new, "v2")
        by_day[race["date"]].append(len(deltas))
        deltas.append((ln - lo, n))
    if not deltas:
        return {"races_differ": 0, "runners": 0, "days": 0, "dlogloss": None}
    d = np.array([x[0] for x in deltas])
    n = np.array([x[1] for x in deltas], float)
    days = sorted(by_day)
    rng = np.random.default_rng(seed)
    boot = []
    for _ in range(BOOTSTRAP):
        ii = np.concatenate([by_day[days[j]] for j in rng.integers(0, len(days), len(days))])
        boot.append(d[ii].sum() / n[ii].sum())
    return {"races_differ": len(deltas), "runners": int(n.sum()), "days": len(days),
            "dlogloss": [float(d.sum() / n.sum()), float(np.percentile(boot, 2.5)), float(np.percentile(boot, 97.5))]}


def _comparison(last, since, history):
    point, low, high = last["result"]["dlogloss"]
    previous = (last.get("previous") or {}).get("version")
    return rollback.judge("trainer_residual_autorollback", EXPERIMENT, "dlogloss_per_runner", point,
                          [low, high], harm="above", passed=high < 0, since=since, history=history,
                          version=f"{last['version']}/{previous}")


def decide(evaluated, since):
    """首次判新窗口。舊窗口只供數連續次數，兼保留每個已判窗口嘅原判。"""
    scored = [e for e in evaluated if e["result"].get("dlogloss") and not e["result"].get("acted")]
    if not scored or scored[-1] is not evaluated[-1]:
        return None
    last = scored[-1]
    previous = (last.get("previous") or {}).get("version")
    version = last["version"]
    decision = _comparison(last, since, rollback.load_history("trainer_residual_autorollback"))
    if decision["state"] == rollback.ROLLBACK and previous:
        return {"rule": "ci_lower_above_0", "failed": [version], "to": previous, "decision": decision}
    tail = scored[-CONSECUTIVE:]
    streak = len(tail) == CONSECUTIVE and all(e["result"]["dlogloss"][0] > 0 for e in tail)
    if streak or decision["forward_harm"]:
        return {"warning": ("連續三個窗口點估計變差；" if streak else "") + decision["note"],
                "decision": decision}
    return None


def run(live: Path, races: list[dict] | None, *, apply: bool, collect=None, now=None) -> dict:
    """更新 pending 窗口、判、（apply 先）回退。races None 就有需要先 collect。→ 狀態。"""
    original = versions.load_pointer(live)
    ptr = copy.deepcopy(original)
    status = {"experiment": EXPERIMENT, "target_races": K_DAYS, "unit": "賽日", "outcomes_visible": False,
              "races_collected": 0, "active_version": (ptr or {}).get("version"), "pinned": bool((ptr or {}).get("pinned")),
              "pending": 0, "evaluations": [], "rollback_now": None, "state": "no_pointer"}
    if not ptr:
        return status
    if not people.trainer_residual_live():
        status["state"] = "overlay_off"
        return status
    history = ptr.get("history") or []
    pending = [e for e in history if e.get("shadow") == "pending"]
    status["pending"] = len(pending)
    changed = False
    if pending and not ptr.get("pinned"):
        if races is None:
            races = collect()
        from au_logloss_ruler import calibrations, eligible
        races = eligible(races)
        cal = calibrations([{**r, "rows": [{**x, "ability": x["live"]} for x in r["rows"]]} for r in races], "v2")
        for entry in pending:
            later = history[history.index(entry) + 1:]
            superseded = any(e.get("history_rewritten") or e.get("event") == "rollback" for e in later)
            done = entry.setdefault("windows", [])
            days = window_days(races, entry["activated_on"], K_DAYS * WINDOWS)
            status["races_collected"] = max(status["races_collected"], len(days) - K_DAYS * len(done))
            prev = entry.get("previous") or {}
            new_t = versions.read_table(live, entry["file"])
            prev_t = versions.read_table(live, prev.get("file") or "")
            if new_t is None or prev_t is None:
                status["version_missing"] = True
                continue
            cutoff = prev.get("as_of")
            while len(done) < WINDOWS and len(days) >= K_DAYS * (len(done) + 1) and not superseded:
                w = days[K_DAYS * len(done):K_DAYS * (len(done) + 1)]
                win = [r for r in races if r["date"] in set(w)]
                done.append({"window": w, "cutoff": cutoff,
                             **evaluate_window(win, cal, versions.truncate(new_t, cutoff), versions.truncate(prev_t, cutoff))})
                evaluated = [{"version": e["version"], "previous": e.get("previous"), "result": result}
                             for e in history for result in e.get("windows", [])]
                done[-1]["rollback_check"] = decide(evaluated, done[0]["window"][0])
                changed = True
            if len(done) >= WINDOWS or superseded:
                entry["shadow"] = "done"
                entry["superseded"] = superseded and len(done) < WINDOWS
                changed = True
    windows = [{"version": e["version"], "previous": e.get("previous"), "result": w, "entry": e, "index": i}
               for e in history for i, w in enumerate(e.get("windows") or [])]
    status["evaluations"] = [{"version": w["version"], "previous": (w["previous"] or {}).get("version"),
                              "window_no": w["index"] + 1, **w["result"]} for w in windows[-10:]]
    status["pending"] = sum(e.get("shadow") == "pending" for e in history)
    if windows and not status["pending"]:
        status["races_collected"] = K_DAYS
    decision = None
    status["window_warnings"] = {}
    # 純追加版本沿用監察。新改寫或回退會取代舊比較，唔執行過期嘅指示。
    latest = next((e for e in reversed(history) if e.get("history_rewritten") or e.get("event") == "rollback"), None)
    for w in windows:
        check = w["result"].get("rollback_check") or {}
        if check.get("warning"):
            key = f"{w['version']}/{w['index'] + 1}/{w['result']['window'][-1]}"
            status["window_warnings"][key] = f"練馬師版本 {key}：{check['warning']}"
        if (w["entry"] is latest and not ptr.get("pinned") and not w["result"].get("acted")
                and check.get("to") and decision is None):
            # 寫指針之前，用已封存嘅歷史證據核對實際窗口、新版同目的版本。
            first_window = w["entry"]["windows"][0].get("window") or []
            stored = check.get("decision") or {}
            if (first_window and check["to"] == (w["previous"] or {}).get("version")
                    and stored == _comparison(w, first_window[0], [stored.get("history")])
                    and stored.get("state") == rollback.ROLLBACK):
                decision = {**check, "window": w["result"]["window"],
                            "races_differ": w["result"].get("races_differ")}
    if decision and decision.get("to"):
        event_log_error = None
        if apply:
            rb_evidence = decision
            try:
                candidate = copy.deepcopy(ptr)
                for entry in candidate.get("history", []):
                    for result in entry.get("windows", []):
                        result["acted"] = True
                rb_ptr = versions.rollback(live, to_version=decision["to"], reason=decision["rule"],
                                           evidence=rb_evidence,
                                           now=now, pointer=candidate, expected=original)
                event_log_error = rb_ptr.get("event_log_error") if isinstance(rb_ptr, dict) else None
                changed = False
            except (OSError, ValueError) as exc:
                decision = {**decision, "error": f"{type(exc).__name__}: {exc}"}
                try:   # 指針其實已回退並鎖定就唔准再用舊指針覆蓋
                    cur = versions.load_pointer(live) or {}
                    event = cur.get("rollback") or {}
                    if (cur.get("pinned") and event.get("to") == decision["to"]
                            and event.get("evidence") == rb_evidence):
                        decision.pop("error")
                        decision["event_log_error"] = f"{type(exc).__name__}: {exc}"
                        event_log_error = decision["event_log_error"]
                        changed = False
                except Exception:   # noqa: BLE001
                    pass
        rb_status = {**decision, "applied": apply and "error" not in decision}
        if event_log_error:
            rb_status["event_log_error"] = event_log_error
            rb_status["warning"] = f"事件日誌寫入失敗（回退已生效）：{event_log_error}"
        status["rollback_now"] = rb_status
    if changed and apply:
        versions._write_pointer(live, ptr, original)
    status["state"] = ("rolled_back" if (status["rollback_now"] or {}).get("applied") else "pinned" if ptr.get("pinned")
                       else "pending" if any(e.get("shadow") == "pending" for e in history) else "ok")
    return status


def telegram_text(status: dict) -> str:
    rb = status["rollback_now"]
    warn = f"\n⚠️ 事件日誌寫入失敗：{rb['event_log_error']}" if rb.get("event_log_error") else ""
    return (f"⏪ 練馬師剩餘表現表自動回退（{EXPERIMENT}）\n"
            f"{rb['decision']['note']}\n規則：{rb['rule']}；失敗版本 {', '.join(rb['failed'])} → 指返 {rb['to']} 並鎖定\n"
            f"觸發窗口 {rb['window'][0]} 至 {rb['window'][-1]}，差異場次 {rb.get('races_differ')}\n"
            "新重建照存但唔啟用；查清點解重建改寫咗舊紀錄之後先 "
            f"`au_residual_versions.py unpin --actor kelvin`{warn}")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data-root", default=None)
    ap.add_argument("--output", required=True)
    ap.add_argument("--table", default=None)
    ap.add_argument("--apply", action="store_true", help="判到要回退就真係郁指針（排程用）")
    args = ap.parse_args(argv)
    from au_trainer_residual_table import collect

    live = Path(args.table) if args.table else people.live_table_path()

    def _collect():
        from au_archive_calibrator import ARCHIVE_ROOT
        return collect(Path(args.data_root) if args.data_root else ARCHIVE_ROOT)

    status = run(live, None, apply=args.apply, collect=_collect)
    if status["rollback_now"]:
        status["telegram"] = telegram_text(status)
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(status, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: status[k] for k in ("state", "races_collected", "pending", "rollback_now")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
