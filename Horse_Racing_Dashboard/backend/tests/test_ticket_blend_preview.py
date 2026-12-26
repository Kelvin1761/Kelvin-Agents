"""混合排名：頭三校準未夠數，或者機率唔係純引擎嗰套，就唔出組合預覽（λ 係用純引擎擬合）。"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from services import ticket_display as T  # noqa: E402


@pytest.mark.parametrize("change,why", [({"top3": None, "fit_until": None}, "not ready"), ({"model_id": "engine+blend:x"}, "changed")])
def test_blended_probabilities_never_reach_the_combination_model(change, why):
    T._mp(), T._au_scripts()
    field = {n: {"model_probability": {"win": .25, "top3": .75, "model_id": "engine", "field_n": 4, "fit_until": "2026-12-20", **change}} for n in range(1, 5)}
    with pytest.raises(ValueError, match=why):
        T._au_dist(field, {}, "2026-12-26", "engine")


@pytest.mark.parametrize("bad_shadow", [False, True])
def test_blended_race_pauses_preview_but_keeps_the_sealed_shadow(monkeypatch, bad_shadow):
    from types import SimpleNamespace
    monkeypatch.setattr(T, "au_fit", lambda *_a: {"ok": 1})
    monkeypatch.setattr(T, "_start", lambda *_a: __import__("datetime").datetime(2099, 1, 1, tzinfo=__import__("datetime").timezone.utc))
    monkeypatch.setattr(T, "_field", lambda race: {1: {}, 2: {}})
    monkeypatch.setattr(T, "_au_dist", lambda *_a: pytest.fail("混合機率唔准入組合模型"))

    def quotes(*_a):
        if bad_shadow:
            raise ValueError("field changed")

    monkeypatch.setattr(T, "_au_quotes", quotes)
    race = {"race_number": 1, "horses": [{}], "model_blend": {"label": "x"}, "au_exotic_shadow": {"status": "ok"}}
    T.attach_tickets(SimpleNamespace(folder_paths={"k": "/x/2026-12-28 Y"}), {"region": "au", "date": "2026-12-28"}, {"races_by_analyst": {"k": [race]}})
    assert race["ticket_preview"]["unavailable"]
    assert ("au_exotic_shadow" in race) is (not bad_shadow)
    if not bad_shadow:
        assert race["ticket_preview"]["notice"] == "blend_uncalibrated"
