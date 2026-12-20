from copy import deepcopy
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dev_ou_decomposition as lab


def case(version):
    config = lab.model.config()
    key, layer, fn = lab.versions()[version]
    p = fn("AST", 1.85, .34562, config)
    entry = dict(key=("P", "ast", 6), team="AAA", version=version, model=round(1-p, 4),
                 market=.52, selected="under", price_over=1.85)
    leg = dict(player="P", market="ast", line=6, team="AAA", price=1.85, p_market=round(1/1.85,4),
               probability_model_id=version, p_final=round(p, 4))
    leg[key] = .3456
    return entry, leg, config


@pytest.mark.parametrize("version", list(lab.versions()))
def test_exact_fold_without_mutating_model_or_dropping_rounding(version):
    e, l, cfg = case(version)
    old = deepcopy(cfg)
    r = lab.decompose(e, l, lab.versions(), cfg)
    assert cfg == old and r["equal_price"] and r["raw"] < 0 and r["intercept"] > 0
    assert r["raw"] + r["shape"] + r["intercept"] + r["rounding"] == pytest.approx(r["edge"])
    assert lab.summarize([r])["same"] == 1
    assert lab.decompose(dict(e, version="other"), l, lab.versions(), cfg) == "unsupported"
    assert lab.decompose(e, dict(l, p_final=.98), lab.versions(), cfg) == "unmatched_formula"
    assert lab.decompose(e, dict(l, p_market=.8), lab.versions(), cfg) == "unmatched_price"
    assert lab.decompose(e, dict(l, price=None), lab.versions(), cfg) == "missing_input"
    with pytest.raises(ValueError):
        lab.decompose(e, dict(l, team="XXX"), lab.versions(), cfg)
