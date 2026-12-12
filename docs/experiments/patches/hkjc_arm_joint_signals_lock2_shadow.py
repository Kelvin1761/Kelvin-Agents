"""Lock baseline ranks 1–2 and 7+, reorder ranks 3–6 using J1.

Derived from forward shadow `joint_signals_shadow`（EXP-20261117-05 J1；Kelvin 2026-11-17「refit，factor in all components that has signals」）。

13 個「有訊號但單獨入唔到分」嘅特徵一齊加（線性 L2，β = 2026/27 walk-forward 值，fit 2019/20–2025/26）。
回放 v4：dev Δlog-loss −0.00062 [−0.00105,−0.00018]（Holm p≈0.0015）；holdout −0.00108 [−0.00164,−0.00050]、AUC +0.0019，
但 Good −0.29 [−1.28,+0.65] 下界穿咗 −1pp 護欄 → 按規則 REJECT，所以只做 forward shadow（唔入分）。
live 定義（同回放近似）：事件報告表（R／W／B／S 旗）、form_patterns（贏馬分）、排位表配備代碼（- 除去、1 首次）、
`_data.prev_distance`、`_data.current_rating`＋班次、休賽日數。全部場內減場均。
Δ = 候選 − live；forward Gold／Good／NDCG@5 全部 ≥ 0 → 建議入分（Kelvin 決定）。
"""
import json
from pathlib import Path

ARM_NAME = "joint_signals_lock2_shadow"
from hkjc_racing_engine.joint_lock2 import BETA, BAND_HIGH, _num, features

_STATE = {"cls": None, "date": None, "dist": None, "dir": None, "race": None}


def apply():
    import importlib.util
    import hkjc_auto_orchestrator as orch
    from hkjc_racing_engine.scoring import compute_grade, to_display_scale
    orig_score = orch.HKJCAutoOrchestrator.score_race
    spec = importlib.util.spec_from_file_location("j1_original_arm", Path(__file__).with_name("hkjc_arm_joint_signals_shadow.py"))
    joint = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(joint)

    def score_race(self, race_file, *a, **k):
        try:
            ra = json.load(open(race_file, encoding="utf-8")).get("race_analysis") or {}
            _STATE.update(cls=ra.get("race_class"), date=str(ra.get("race_date") or "")[:10] or None,
                          dist=ra.get("distance"), dir=Path(race_file).parent, race=ra.get("race_number"))
        except Exception:
            _STATE.update(cls=None, date=None, dist=None, dir=None, race=None)
        logic = orig_score(self, race_file, *a, **k)
        if not logic:
            return logic
        # Score a second copy through the original J1 arm, including all later
        # adjustments. Restore both hooks even when that replay fails.
        saved_score, saved_sip = orch.HKJCAutoOrchestrator.score_race, orch._apply_sip_enhancements
        try:
            orch.HKJCAutoOrchestrator.score_race = orig_score
            joint.apply()
            j1_logic = orch.HKJCAutoOrchestrator.score_race(self, race_file, *a, **k)
        finally:
            orch.HKJCAutoOrchestrator.score_race = saved_score
            orch._apply_sip_enhancements = saved_sip
        if not j1_logic:
            raise ValueError("J1 replay failed")
        j1_horses = j1_logic.get("horses") or {}
        horses = logic.get("horses") or {}
        items = [(no, h) for no, h in horses.items() if isinstance(h, dict)
                 and (h.get("python_auto") or {}).get("ability_score_raw") is not None]
        if not items:
            return logic
        if any(no not in j1_horses or (j1_horses[no].get("python_auto") or {}).get("ability_score_raw") is None for no, _ in items):
            raise ValueError("J1 replay missing baseline horse score")
        feats = [None] * len(items)
        # Keep the baseline score slots, so no horse can cross either boundary.
        # Match the harness tie-break: numeric horse number ascending.
        ranked = sorted(zip(items, feats), key=lambda x: (-float(x[0][1]["python_auto"]["ability_score_raw"]), int(x[0][0])))
        middle = ranked[2:6]
        slots = [float(h["python_auto"]["ability_score_raw"]) for (no, h), f in middle]
        # Equal raw slots cannot encode arbitrary ordering under the harness tie-break.
        # Break ties only if doing so remains strictly within neighbouring boundaries.
        desired = sorted(middle, key=lambda x: (
            -float(j1_horses[x[0][0]]["python_auto"]["ability_score_raw"]), int(x[0][0])))
        if (len(set(slots)) != len(slots)
                or (len(ranked) > 2 and float(ranked[1][0][1]["python_auto"]["ability_score_raw"]) == slots[0])
                or (len(ranked) > 6 and float(ranked[6][0][1]["python_auto"]["ability_score_raw"]) == slots[-1])):
            # Preserve tied races rather than risking a boundary or tie-break violation.
            return logic
        for ((no, h), f), raw in zip(desired, slots):
            auto = h["python_auto"]
            old = float(auto["ability_score_raw"])
            if raw == old:
                continue
            auto["ability_score_raw"] = raw
            auto["ability_score"] = round(to_display_scale(raw), 2)
            auto["grade"] = compute_grade(auto["ability_score"])
            auto.setdefault("sip_flags", []).append({"reason": ARM_NAME, "boost": round(raw - old, 4), "boost_scale": "raw"})

        return logic

    orch.HKJCAutoOrchestrator.score_race = score_race
