"""混合排名：頭三校準未夠數，或者機率唔係純引擎嗰套，就唔出組合預覽（λ 係用純引擎擬合）。"""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from services import ticket_display as T  # noqa: E402


@pytest.mark.parametrize("change,why", [({"top3": None, "fit_until": None}, "not ready"), ({"model_id": "engine+blend:x"}, "changed")])
def test_blended_probabilities_never_reach_the_combination_model(change, why):
    T._mp(), T._au_scripts()
    field = {n: {"model_probability": {"win": .25, "top3": .75, "model_id": "engine", "field_n": 4, "fit_until": "2026-12-20", **change}} for n in range(1, 5)}
    with pytest.raises(ValueError, match=why):
        T._au_dist(field, {}, "2026-12-26", "engine")


START = datetime(2099, 1, 1, tzinfo=timezone.utc)


@pytest.mark.parametrize("fit", [None, {"ok": 1}])
@pytest.mark.parametrize("shadow,quotes,kept", [
    ({"status": "ok"}, (START, START - timedelta(hours=1)), True),
    ({"status": "ok"}, (START + timedelta(minutes=5), START - timedelta(hours=1)), False),   # 改咗開跑時間
    ({"status": "ok"}, (START, START), False),                                              # 開跑後先封存
    ({"status": "ok"}, None, False),                                                         # 名單變咗
    ({"status": "unavailable", "reason": "no_early_odds"}, None, True),                      # 冇價狀態照留
])
def test_blended_race_pauses_preview_but_keeps_only_a_valid_shadow(monkeypatch, fit, shadow, quotes, kept):
    def quote(*_a):
        if quotes is None:
            raise ValueError("field changed")
        return ({}, *quotes)

    monkeypatch.setattr(T, "au_fit", lambda *_a: fit)
    monkeypatch.setattr(T, "_start", lambda *_a: START)
    monkeypatch.setattr(T, "_field", lambda race: {1: {}, 2: {}})
    monkeypatch.setattr(T, "_au_dist", lambda *_a: pytest.fail("混合機率唔准入組合模型"))
    monkeypatch.setattr(T, "_au_quotes", quote)
    race = {"race_number": 1, "horses": [{}], "model_blend": {"label": "x"}, "au_exotic_shadow": shadow}
    T.attach_tickets(SimpleNamespace(folder_paths={"k": "/x/2026-12-28 Y"}), {"region": "au", "date": "2026-12-28"},
                     {"races_by_analyst": {"k": [race]}})
    assert race["ticket_preview"] == {"unavailable": True, "notice": "blend_uncalibrated"}
    assert ("au_exotic_shadow" in race) is kept
