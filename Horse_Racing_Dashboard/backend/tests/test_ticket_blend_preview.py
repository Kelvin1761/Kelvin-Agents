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
