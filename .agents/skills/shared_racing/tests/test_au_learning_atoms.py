import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from au_learning_atoms import ATOMS, atom_value


def test_closed_atoms_and_missing_values():
    horse = {'horse_number': 3, 'career_race_starts': 0,
             '_data': {'career_record_line': '0 : 0-0-0'},
             'python_auto': {'score_provenance': {'jockey_score': 'missing_neutral', 'sectional_score': 'missing_neutral', 'pace_figure_score': 'pf'},
                             'feature_evidence_state': {'jockey_score': 'missing', 'sectional_score': 'missing', 'pace_figure_score': 'observed'}}}
    race = {'speed_map': {'official_settle': {'3': 2}, 'our_settle': {'3': 6}}}
    assert [atom_value(horse, race, a) for a in ATOMS] == [True, False, True, True, True]
    horse['_data']['career_record_line'] = ''
    assert atom_value(horse, race, ATOMS[0]) is None
    assert atom_value(horse, {}, ATOMS[-1]) is None
    horse['python_auto']['feature_evidence_state'].pop('sectional_score')
    assert atom_value(horse, race, ATOMS[3]) is None
