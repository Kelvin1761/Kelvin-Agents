import json
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import market_assist_diagnostic as m


def test_light_mixture_keeps_model_selection_separate():
    model, market, assist = m.probabilities([70, 69], [5, 1.2])
    assert np.argmax(model) == 0 and np.argmax(market) == 1
    assert np.allclose(assist, 0.9 * model + 0.1 * market)
    assert sum(assist) == pytest.approx(1)


def test_reject_missing_or_invalid_prices():
    for odds in ([2], [2, float("nan")], [2, 1]):
        with pytest.raises(ValueError):
            m.probabilities([70, 69], odds)


def test_same_day_pre_cutoff_and_unambiguous_snapshot(tmp_path):
    file = tmp_path / "Odds.json"
    entries = [
        {"captured_at": "2026-08-05T10:29:00+10:00", "races": {"1": {}}},
        {"captured_at": "2026-08-05T10:30:00+10:00", "races": {}},
        {"captured_at": "2026-08-05T10:29:30", "races": {}},
    ]
    file.write_text(json.dumps({"snapshots": entries}))
    assert m.snapshot(file, "2026-08-05") == entries[0]
    file.write_text(json.dumps({"snapshots": [entries[0], entries[0]]}))
    with pytest.raises(ValueError, match="ambiguous"):
        m.snapshot(file, "2026-08-05")


def test_unrecognised_source_fails_closed(tmp_path):
    source = tmp_path / "unverified.json"
    source.write_text("{}")
    with pytest.raises(ValueError, match="hash"):
        m.run(source, tmp_path)
