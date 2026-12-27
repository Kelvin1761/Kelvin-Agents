import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import reflector_auto_stats as stats


def test_json_dead_heats_keep_all_placed_horses(tmp_path):
    path = tmp_path / 'results.json'
    path.write_text(json.dumps({'1': {'results': [
        {'pos': '1 平頭馬', 'horse_no': '1'},
        {'pos': '1 平頭馬', 'horse_no': '9'},
        {'pos': '3', 'horse_no': '2'},
        {'pos': '4', 'horse_no': '3'},
    ]}}))
    assert [(pos, no) for pos, no, _ in stats.parse_results_file(str(path))[1]] == [(1, 1), (1, 9), (3, 2), (4, 3)]


def test_each_dead_heat_winner_counts_as_champion():
    picks = [(1, 9, 'B')]
    result = [(1, 1, 'A'), (1, 9, 'B'), (3, 2, 'C')]
    assert stats.compute_race_stats(picks, result, {}).champion_hit
    assert stats.compute_race_stats(picks, result, {}).top3_has_champ
    assert not stats.compute_race_stats([(1, 2, 'C')], result[2:], {}).champion_hit
