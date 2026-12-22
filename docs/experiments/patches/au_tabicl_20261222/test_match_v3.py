import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location('match_v3', Path(__file__).with_name('match_v3.py'))
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


def test_gold_coast_poly_wins():
    assigned, dropped = mod.resolve_candidates([
        ('Gold Coast', 'result 1', 5, 7), ('Gold Coast Poly', 'result 1', 7, 7)])
    assert assigned == {'Gold Coast Poly': 'result 1'}
    assert dropped == {'Gold Coast'}


def test_tie_drops_both_and_card_cannot_take_two_results():
    assert mod.resolve_candidates([('a', 'r', 5, 7), ('b', 'r', 5, 7)]) == ({}, {'a', 'b'})
    assert mod.resolve_candidates([('a', 'r1', 5, 7), ('a', 'r2', 5, 7)]) == ({}, {'a'})
