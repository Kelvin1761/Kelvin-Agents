#!/usr/bin/env python3
"""混合排名（D11）試上線撤回監察：同一場、同一份賽前快照，已發佈混合分 vs 純引擎分。

收據式（K187）：快照入面嘅引擎檔永遠純引擎；混合分由同一份快照嘅 `Race_N_Blend_Receipt.json`
經 `blend_receipt.check()` 重新核對（封印、digest、重算 delta）先計。冇收據 = engine_only；收據壞咗 = invalid。

預先寫死（未有任何一場結果之前）：
- 樣本：悉尼時間賽日 11:30 前最後一份全場快照（晚更口徑，不包括逐場快照）入面有用混合嘅場次，
  按日期、場次排，由頭開始收齊結果嘅賽事；早更逐場更新唔會納入，
  收到夠 1,000 場**而且**夠 10 個賽日嗰一場為止（1,000 場未夠 10 日就繼續收，唔會卡死）。
- 主指標：頭馬 log-loss 差（引擎 − 混合；正數 = 混合好），兩邊都用凍結 engine_weight 轉機率。
- 按賽日 bootstrap 10,000 次、seed 20261222，95% 信賴區間；只判一次，判完凍結。
- 2026-12-29 起，上界 < 0 兼歷史重跑確認 = 建議撤回；下界 > 0 = 留低；跨零 = 未分到，維持現狀。未夠數之前唔出任何表現數字。
只讀、唔改模型；撤唔撤由 Kelvin 決定。
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import math
import os
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILLS = HERE.parents[1]
for item in (SKILLS.parents[1], SKILLS.parent / "scripts", HERE.parent / "au_wong_choi_auto/scripts", SKILLS / "shared_racing", SKILLS / "shared_racing/scripts",
             SKILLS / "shared_racing/race_reflector/scripts"):
    if str(item) not in sys.path:
        sys.path.insert(0, str(item))

from au_lpos_live_forward import join_results  # noqa: E402
if str(SKILLS / 'shared_wong_choi') not in sys.path:  # 排最後：入面有同名 colab_job.py
    sys.path.append(str(SKILLS / 'shared_wong_choi'))
import rollback_verdict as rollback  # noqa: E402
import blend_receipt  # noqa: E402
from eval_metrics import race_metrics  # noqa: E402

EXPERIMENT_ID = "EXP-20261224-61"
START_DATE = "2026-12-26"
TARGET_RACES = 1000
MIN_DAYS = 10            # 太少賽日 bootstrap 冇意思
BOOTSTRAP, SEED = 10000, 20261222
METRICS = ("champion", "gold", "good_positional", "top2_any_hit")


def collect(root, start: str = START_DATE) -> tuple[list[dict], dict]:
    """→ (有用混合嘅賽事, {場次數, 冇用混合場數, 壞場})。只讀賽前快照，唔讀賽果。"""
    from corpus_paths import meeting_dirs
    from live_record_exclusions import is_excluded
    from unified_reflector_core import select_prerace_snapshot

    races, usage = [], {"applied": 0, "engine_only": 0, "invalid": []}
    for meeting in meeting_dirs(Path(root)):
        if meeting.name[:10] < start or is_excluded("au", meeting.name):
            continue
        snapshot, created, cutoff = select_prerace_snapshot(meeting, "au", required_glob="Race_*_Logic.json")
        if not snapshot or not created or not cutoff or created >= cutoff:
            continue
        for path in sorted(snapshot.glob("Race_*_Logic.json"), key=lambda p: int(p.name.split("_")[1])):
            number = int(path.name.split("_")[1])
            # 收據式（K187）：快照入面嘅純 Logic ＋ 收據，用 official() 重新核對同計分
            official, reason = blend_receipt.check(snapshot, number, meeting=meeting.name)
            if official is None and reason == "missing":
                usage["engine_only"] += 1
                continue
            try:
                if official is None:
                    raise ValueError(f"收據無效（{reason}）")
                logic = json.loads(path.read_text(encoding="utf-8"))
                rows = []
                for key, horse in logic["horses"].items():
                    if not isinstance(horse, dict) or str(key) not in official.score:
                        continue
                    row = {"n": int(horse.get("horse_number") or key), "name": horse.get("horse_name", ""),
                           "old": official.engine[str(key)], "new": official.score[str(key)]}
                    if not (math.isfinite(row["old"]) and math.isfinite(row["new"])):
                        raise ValueError("nonfinite score")
                    rows.append(row)
                if len(rows) < 2:
                    raise ValueError("no runners")
            except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
                usage["invalid"].append(f"{meeting.name} R{number}: {type(exc).__name__}: {str(exc)[:80]}")
                continue
            usage["applied"] += 1
            races.append({"date": meeting.name[:10], "meeting": meeting.name, "meeting_path": meeting, "race": number, "rows": rows})
    return sorted(races, key=lambda r: (r["date"], r["meeting"], r["race"])), usage


def _score(race: dict, weight: float) -> dict:
    rows = race["rows"]
    winners = [x["n"] for x in rows if x["pos"] == 1]
    out = {}
    for arm in ("old", "new"):
        logits = {x["n"]: weight * x[arm] / 10 for x in rows}
        top = max(logits.values())
        log_z = top + math.log(sum(math.exp(v - top) for v in logits.values()))
        picks = [x["n"] for x in sorted(rows, key=lambda x: (-x[arm], x["n"]))]
        found = race_metrics(picks, [x["n"] for x in rows if x["pos"] <= 3], actual_pos={x["n"]: x["pos"] for x in rows})
        out[arm] = {"loss": sum(log_z - logits[n] for n in winners) / len(winners), **{k: float(found[k]) for k in METRICS}}
    return out


def evaluate(races: list[dict]) -> dict:
    import numpy as np

    weight = blend_receipt.frozen()["engine_weight"]
    days = defaultdict(list)
    for race in races:
        days[race["date"]].append(_score(race, weight))
    gains = [np.array([s["old"]["loss"] - s["new"]["loss"] for s in v]) for v in days.values()]
    sums, counts = np.array([g.sum() for g in gains]), np.array([len(g) for g in gains])
    pick = np.random.default_rng(SEED).integers(0, len(days), size=(BOOTSTRAP, len(days)))
    low, high = np.quantile(sums[pick].sum(axis=1) / counts[pick].sum(axis=1), [.025, .975])
    everything = [s for v in days.values() for s in v]
    mean = float(sums.sum() / counts.sum())
    decision = rollback.assess("model_blend_live", EXPERIMENT_ID, "win_ll_gain", mean,
                               [float(low), float(high)], harm="below", passed=low > 0, since=START_DATE)
    return {"verdict": "留低" if decision["state"] == rollback.PASS else decision["state"],
            "rollback_decision": decision,
            "races": len(everything), "days": len(days), "win_ll_gain": mean, "ci95": [float(low), float(high)],
            "metrics": {arm: {k: sum(s[arm][k] for s in everything) / len(everything) for k in METRICS} for arm in ("old", "new")}}


def pick_cohort(good: list[dict]) -> list[dict] | None:
    """夠場數兼夠賽日嘅最短開頭一段；未夠 = None。"""
    days = set()
    for count, race in enumerate(good, 1):
        days.add(race["date"])
        if count >= TARGET_RACES and len(days) >= MIN_DAYS:
            return good[:count]
    return None


def verdict_path() -> Path:
    import codex_delegate
    return codex_delegate.control_root() / "forward_verdicts" / f"{EXPERIMENT_ID}-live.json"


def _atomic(path: Path, data: dict) -> None:
    temp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        temp.write_text(json.dumps(data, ensure_ascii=False, indent=1, allow_nan=False), encoding="utf-8")
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def run(root, output, *, verdict_file=None) -> dict:
    verdict_file = Path(verdict_file or verdict_path())
    verdict_file.parent.mkdir(parents=True, exist_ok=True)
    with open(f"{verdict_file}.lock", "a", encoding="utf-8") as lock:      # 兩個 run 同時夠數都只判一次
        fcntl.flock(lock, fcntl.LOCK_EX)
        if verdict_file.exists():
            status = json.loads(verdict_file.read_text(encoding="utf-8"))
        else:
            races, usage = collect(root)
            checked = join_results(races)
            good = [r for r in checked if not r.get("excluded_reason")]
            excluded = defaultdict(int)
            for r in checked:
                if r.get("excluded_reason"):
                    excluded[r["excluded_reason"]] += 1
            cohort = pick_cohort(good)
            status = {"experiment": EXPERIMENT_ID, "start_date": START_DATE, "target_races": TARGET_RACES, "target_days": MIN_DAYS,
                      "race_days": len({r["date"] for r in good}), "ready": cohort is not None,
                      "races_collected": len(good), "excluded": dict(excluded), "usage": usage, "outcomes_visible": False,
                      "generated_at": datetime.now(timezone.utc).isoformat()}
            if cohort is not None:
                sample = [[r["date"], r["meeting"], r["race"], r["rows"]] for r in cohort]
                status.update(outcomes_visible=True, evaluation=evaluate(cohort), races_collected=len(cohort),
                              race_days=len({r["date"] for r in cohort}),
                              cohort=[row[:3] for row in sample],
                              cohort_sha256=hashlib.sha256(json.dumps(sample, sort_keys=True).encode()).hexdigest())
                _atomic(verdict_file, status)
        Path(output).parent.mkdir(parents=True, exist_ok=True)
        _atomic(Path(output), {k: v for k, v in status.items() if k != "cohort"})
    return status


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root")
    parser.add_argument("--output", required=True)
    args = parser.parse_args(argv)
    from au_archive_calibrator import ARCHIVE_ROOT
    # 指定咗第二個資料根 = 試跑：判決寫喺輸出檔隔籬，唔准掂正式凍結判決
    run(args.data_root or ARCHIVE_ROOT, args.output,
        verdict_file=Path(args.output).with_suffix(".verdict.json") if args.data_root else None)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
