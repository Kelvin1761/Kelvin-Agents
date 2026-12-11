from pathlib import Path
import sys
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))

from au_racing_engine.data_prep import _load_formguide_digests
from au_racing_engine.engine_core import RacingEngine


def test_surface_career_digest(tmp_path: Path):
    (tmp_path / '12-09 Race 8 Formguide.md').write_text(
        '[16] Horse (4)\nSynth: 0: 0-0-0\nWinRange: - Turf: 19: 2-6-2\n'
        '[17] Other (5)\nTurf: - Synth: 2: 0-0-0\n', encoding='utf-8')
    result = _load_formguide_digests(tmp_path / '12-09 Race 8 Facts.md', 8)
    assert result['16']['career_turf_starts'] == 19
    assert result['16']['career_synthetic_starts'] == 0
    assert result['17']['career_turf_starts'] is None
    assert result['17']['career_synthetic_starts'] == 2


def test_surface_flag_requires_unverified_current_surface():
    entry = {'is_trial': False, 'going': 'Synthetic', 'placing': '3', 'field_size': 10,
             'class': '', 'kind': '', 'date': '', 'venue': '', 'prize': ''}
    for starts, expected in [(19, False), (0, True), (None, True)]:
        horse = {'career_race_starts': 19, '_data': {'career_turf_starts': starts}}
        eng = RacingEngine(horse, {'going': 'Good 4'})
        with patch.object(eng, '_official_entries', return_value=[entry]):
            eng._form_score()
        assert ('surface_transfer_unverified' in eng.risk_flags) is expected
