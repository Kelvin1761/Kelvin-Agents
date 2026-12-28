"""已判 1,000 場使用舊尺；三個未判 fixed_rule 對照共用同一把撤回尺。"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import au_debut_neutral_forward as debut
import au_lpos_live_forward as lpos
import au_overseas_proxy_forward as proxy
import au_speed_forward as speed
import rollback_verdict as rule


@pytest.mark.parametrize("module,key", [
    (debut, "debut_neutral"), (proxy, "overseas_rating_proxy"), (lpos, "lpos_live_forward")])
def test_fixed_rule_preserves_win_and_requires_same_metric(monkeypatch, module, key):
    import au_eval
    import model_evaluation_decision as model

    m = dict(delta=-.04, ci_low=-.07, ci_high=.01, p_value=.1)
    detail = dict(primary={"gold": m}, ranking={}, metrics=["gold"])
    verdict = dict(reason="primary_regression", verdict="REJECT", detail=detail)
    monkeypatch.setattr(model, "evaluate_full_record", lambda **kw: verdict)
    monkeypatch.setattr(au_eval, "_counts", lambda *args: {})
    monkeypatch.setattr(au_eval, "_stage4_metric_rows", lambda *args: [])
    def evaluate():
        return module.evaluate([]) if module is lpos else module.evaluate([], [])

    history = dict(key=key, metric="good_positional", experiment=module.EXPERIMENT_ID, harm="below",
                   commit=rule.MODEL_COMMIT, version=rule.MODEL_COMMIT, estimate=-.1, ci95=[-.2, -.01],
                   corpus="fixture", date_range=["2026-01-01", "2026-01-31"])
    monkeypatch.setattr(rule, "load_history", lambda _: [history])
    assert evaluate()["keep"] is True
    m.update(ci_high=-.01)
    assert "未有歷史重跑" in evaluate()["rollback_decision"]["note"]
    history["metric"] = "gold"
    assert evaluate()["keep"] is False
    m.update(delta=.04, ci_low=.01, ci_high=.07)
    verdict.update(reason="gold_or_good_supported_gain", verdict="PRIMARY_WIN")
    assert evaluate()["rollback_decision"]["state"] == rule.PASS


def test_speed_extension_only(monkeypatch):
    import au_logloss_ruler as ruler

    value = dict(verdict="REJECT", dlogloss=[0, -.01, .01], checks={"auc_guardrail": False},
                 gold_pp=[-1], good_pp=[-1])
    monkeypatch.setattr(ruler, "evaluate", lambda *args, **kwargs: value)
    assert speed.evaluate([], 1000)["SPEED"]["rollback_recommended"]
    assert not speed.evaluate([], 2000)["SPEED"]["rollback_recommended"]
    value["dlogloss"] = [.04, .01, .08]
    assert "未有歷史重跑" in speed.evaluate([], 2000)["SPEED"]["rollback_decision"]["note"]


def test_speed_ruler_numpy_estimate_and_missing_calibration(monkeypatch):
    import numpy as np
    import au_logloss_ruler as ruler

    value = {"verdict": "PASS", "dlogloss": [np.float64(-.03), -.04, -.02]}
    monkeypatch.setattr(ruler, "evaluate", lambda *args, **kwargs: value)
    assert speed.evaluate([], 2000)["SPEED"]["rollback_decision"]["state"] == rule.PASS
    value.clear()
    value.update(verdict="REJECT", reason="no_scored_races", races=0)
    assert speed.evaluate([], 2000)["SPEED"]["rollback_decision"]["state"] == rule.UNDECIDED


@pytest.mark.parametrize("module", [debut, proxy, speed])
def test_concurrent_manual_retry_cannot_overwrite_frozen_result(module, tmp_path, monkeypatch):
    from threading import Event, Thread

    output = tmp_path / "status.json"
    target = 2000 if module is speed else module.TARGET_RACES
    races = [{"date": "2026-12-29", "rows": []}] * target
    entered, release = Event(), Event()
    calls = []
    def collect(*args, **kwargs):
        calls.append(True)
        if len(calls) == 1:
            entered.set()
            assert release.wait(5)
        return races if module is speed else (races, races, {})

    monkeypatch.setattr(module, "collect", collect)
    monkeypatch.setattr(module, "evaluate", lambda *args: {"keep": True, "reason": "test", "verdict": "test"})
    args = [module.__name__, "--output", str(output), "--data-root", str(tmp_path)]
    monkeypatch.setattr(sys, "argv", args + (["--target-races", "2000"] if module is speed else []))
    worker = Thread(target=module.main)
    worker.start()
    try:
        assert entered.wait(5)
        with pytest.raises(RuntimeError, match="owned by another monitor"):
            module.main()
    finally:
        release.set()
        worker.join(5)
    original = output.read_bytes()
    module.main()
    assert calls == [True] and output.read_bytes() == original
