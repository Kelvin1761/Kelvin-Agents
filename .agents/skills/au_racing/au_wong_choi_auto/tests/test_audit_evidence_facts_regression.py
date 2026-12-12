import sys
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[5]
sys.path[:0] = [str(ROOT / '.agents/scripts'), str(Path(__file__).resolve().parents[1] / 'scripts')]
import inject_fact_anchors as facts
from au_racing_engine.engine_core import RacingEngine


def engine():
    return RacingEngine({'horse_name': 'Example', 'trainer': 'Trainer', '_data': {}},
                        {'distance': '1200m', 'field_summary': {}})


def test_trainer_blend_evidence_preserves_base_source():
    eng = engine()
    with patch('au_racing_engine.engine_core._people.prize_leaf_blend', side_effect=lambda kind, who, base, date: (base / 2 + 40, 80) if kind == 'trainer' else (base, None)):
        eng._score_features()
    assert eng.evidence_state['trainer_score'] == 'derived'
    assert eng.people_prize_evidence['trainer_score']['base_state'] == 'fallback'
    assert eng.people_prize_evidence['trainer_score']['prize_score'] == 80


def test_trial_speed_missing_evidence():
    eng = engine()
    result = eng.analyze_horse()
    assert result['feature_evidence_state']['trial_speed_score'] == 'missing'


def test_alias_duplicate_formguide_rows():
    row = 'R14 2026-08-01 1200m cond:Good $100000 J Doe (4) 58kg finish:3/10'
    text = '\n'.join(['[4] Example (12)', 'Cranbourne ' + row, 'Southside Cranbourne ' + row])
    rows = facts.parse_formguide_for_horse(text, 4, 'Example', [3, 3], as_of='2026-08-09')
    assert len(rows) == 1



def test_alias_duplicate_trials_do_not_shift_form_positions():
    text = "\n".join([
        "[4] Example (12)",
        "Cranbourne **(TRIAL)** R1 2026-08-01 1000m cond:Good $0 J Doe (4) 58kg finish:3/10",
        "Southside Cranbourne **(TRIAL)** R1 2026-08-01 1000m cond:Good $0 J Doe (4) 58kg finish:3/10",
        "Flemington R2 2026-07-01 1200m cond:Good $100000 J Doe (4) 58kg",
    ])
    rows = facts.parse_formguide_for_horse(text, 4, "Example", [5], as_of="2026-08-09")
    assert len(rows) == 2
    assert rows[0]["is_trial"]
    assert rows[1]["finish_pos"] == 5
