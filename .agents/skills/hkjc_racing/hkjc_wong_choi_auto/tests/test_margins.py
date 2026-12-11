import sys
from pathlib import Path
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from hkjc_racing_engine.margins import to_lengths

@pytest.mark.parametrize("text,value", [("平頭馬", 0), ("鼻位", .05), ("短馬頭位", .1), ("頭位", .2), ("頸位", .25), ("N", .05), ("NOSE", .05), ("SH", .1), ("HD", .2), ("NK", .25), ("DH", 0), ("1-1/4", 1.25), ("3/4", .75), ("2", 2), ("1¼", 1.25), ("4 1/4L", 4.25), ("半個馬位", .5), ("多個馬位", None), ("1.25", 1.25), ("1.25馬位", 1.25), ("-", None), ("N/A", None), ("", None), ("1/0", None)])
def test_real_and_edge_tokens(text, value):
    assert to_lengths(text) == value


@pytest.mark.parametrize('text,value', [('1-1/4lL', 1.25), ('1/2LL', .5), ('3lL', 3)])
def test_trial_repeated_length_suffix(text, value):
    assert to_lengths(text) == value


def test_many_is_explicit_opt_in():
    assert to_lengths("多個馬位", many=8.0) == 8.0

@pytest.mark.parametrize('finish,expected,competitive', [
    ('6 (-鼻位)', .05, True), ('6 (-1/0)', None, False),
    ('1 (5.75)', 0, True), ('6 (5.75)', 5.75, False),
    ('6 (-多個馬位)', None, False), ('6 (-5.75)', 5.75, False),
    ('6 (壞值)', None, False), ('1 (壞值)', 0, True),
])
def test_formline_full_margin_and_finish(finish, expected, competitive):
    from hkjc_racing_engine.engine_core import RacingEngine
    row = {'my_finish': finish, 'opponents': '[1] 對手', 'next_performance': '後賽: 1 勝'}
    result = RacingEngine({'_data': {'formline_table': [row]}}, {})._formline_summary()
    assert result['opponents'][0]['my_margin'] == expected
    assert result['opponents'][0]['competitive'] is competitive
    assert result['validated'] == int(competitive)


def test_trend_skips_unknown_many_and_respects_winner():
    sys.path.insert(0, str(Path(__file__).resolve().parents[4] / 'scripts'))
    from scrape_hkjc_horse_profile import compute_margin_trend
    entries = [{'placing': 1, 'margin_raw': '鼻位'},
               {'placing': 6, 'margin_raw': '多個馬位', 'margin_numeric': 8.0},
               {'placing': 6, 'margin_raw': '1/0'},
               {'placing': 6, 'margin_raw': '5.75'}]
    assert compute_margin_trend(entries)['numeric'] == [-.05, 5.75]
