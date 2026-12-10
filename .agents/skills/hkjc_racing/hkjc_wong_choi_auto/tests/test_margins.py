import sys
from pathlib import Path
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from hkjc_racing_engine.margins import to_lengths

@pytest.mark.parametrize("text,value", [("平頭馬", 0), ("鼻位", .05), ("短馬頭位", .1), ("頭位", .2), ("頸位", .25), ("N", .05), ("NOSE", .05), ("SH", .1), ("HD", .2), ("NK", .25), ("DH", 0), ("1-1/4", 1.25), ("3/4", .75), ("2", 2), ("1¼", 1.25), ("4 1/4L", 4.25), ("半個馬位", .5), ("多個馬位", 8), ("1.25", 1.25), ("1.25馬位", 1.25), ("-", None), ("N/A", None), ("", None), ("1/0", None)])
def test_real_and_edge_tokens(text, value):
    assert to_lengths(text) == value


@pytest.mark.parametrize('text,value', [('1-1/4lL', 1.25), ('1/2LL', .5), ('3lL', 3)])
def test_trial_repeated_length_suffix(text, value):
    assert to_lengths(text) == value
