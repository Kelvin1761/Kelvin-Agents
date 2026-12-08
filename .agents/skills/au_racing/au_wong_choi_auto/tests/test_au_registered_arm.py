import copy
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from au_registered_arm import compile_au_arm, mappable_templates
from au_hypothesis_forward import ARMS


def manifest():
    return {'arm_id': 'au-new', 'dsl': {'domain': 'au', 'template_id': 'days_ind',
            'cohort': ['days:隔 36–89 日'], 'direction': 'model_over', 'params': {}}}


def test_existing_mechanism_is_a_new_arm():
    result = compile_au_arm(manifest())
    assert result.term == ARMS['EXP-20261201-07'].terms[0]
    assert result.same_mechanism_as == 'EXP-20261201-07'
    assert result.arm_id != result.same_mechanism_as
    assert mappable_templates() == ('days_ind',)


@pytest.mark.parametrize(('changes', 'reason'), [
    ({'domain': 'hkjc'}, 'cross-domain'),
    ({'template_id': 'unknown'}, 'unsupported AU template'),
    ({'cohort': ['days:隔 36–89 日', 'other']}, 'exactly one cohort'),
    ({'direction': 'model_under'}, 'model_over'),
])
def test_reject_unsupported(changes, reason):
    obj = copy.deepcopy(manifest())
    obj['dsl'].update(changes)
    with pytest.raises(ValueError, match=reason):
        compile_au_arm(obj)


def test_reject_reuse_old_id():
    obj = manifest()
    obj['arm_id'] = 'EXP-20261201-07'
    with pytest.raises(ValueError, match='new arm ID'):
        compile_au_arm(obj)


# ---------------------------------------------------------------- fit_weights (SL-PR3c-1)
import hashlib as _hashlib
import json as _json

import numpy as _np
import pytest as _pytest

import au_registered_arm as _ra


def _corpus(effect, *, days=40, start="2026-08-10", seed=7):
    """Synthetic BASE-style corpus: horses with days 36–89 place less often than
    ability implies when effect < 0 (model overrates them)."""
    from datetime import date, timedelta
    rng = _np.random.default_rng(seed)
    races = []
    d0 = date.fromisoformat(start)
    for d in range(days):
        day = (d0 + timedelta(days=d)).isoformat()
        for r in range(8):
            n = 10
            ability = rng.normal(0, 1, n)
            gap = rng.choice([10, 20, 50, 60, 120], n)
            cohort = (gap >= 36) & (gap <= 89)
            latent = 1.2 * ability + effect * cohort + rng.gumbel(size=n)
            order = _np.argsort(-latent)
            pos = _np.empty(n, int); pos[order] = _np.arange(1, n + 1)
            rows = [{"n": i + 1, "pos": int(pos[i]), "ability": float(ability[i]), "features": {},
                     "days_since_last": float(gap[i])} for i in range(n)]
            races.append({"date": day, "meeting": f"M{d}", "race": r + 1, "rows": rows})
    return _json.dumps({"races": races}).encode()


def _rows(race, arm):
    return [{"days_since_last": x["days_since_last"]} for x in race["rows"]]


def _compiled():
    from au_registered_arm import compile_au_arm
    return compile_au_arm({"arm_id": "au-new", "dsl": {"domain": "au", "template_id": "days_ind",
                           "cohort": ["days:隔 36–89 日"], "direction": "model_over", "params": {}}})


def test_fit_recovers_negative_weight_and_seals_once(tmp_path):
    raw = _corpus(-0.8)
    doc = _ra.fit_weights(_compiled(), raw, fit_cutoff="2026-11-30", born="2026-12-01T00:00:00+00:00",
                          direction="model_over", field_rows=_rows)
    w = doc["weights"]["days36_89"]
    assert w < 0 and doc["fit"]["devdata_sha256"] == _hashlib.sha256(raw).hexdigest()
    sha = _ra.seal_frozen(tmp_path, doc)
    assert _ra.seal_frozen(tmp_path, doc) == sha            # idempotent
    assert _ra.load_frozen(tmp_path, "au-new", sha)["weights"] == doc["weights"]
    refit = dict(doc, weights={"days36_89": w * 2})
    with _pytest.raises(ValueError, match="refit"):
        _ra.seal_frozen(tmp_path, refit)
    path = tmp_path / "learning" / "frozen" / "au-new" / (sha + ".json")
    path.write_bytes(path.read_bytes() + b" ")
    with _pytest.raises(ValueError, match="hash"):
        _ra.load_frozen(tmp_path, "au-new", sha)


def test_fit_rejects_wrong_direction_and_late_dates():
    with _pytest.raises(ValueError, match="contradicts"):
        _ra.fit_weights(_compiled(), _corpus(+0.8), fit_cutoff="2026-11-30", born="2026-12-01T00:00:00+00:00",
                        direction="model_over", field_rows=_rows)
    with _pytest.raises(ValueError, match="on/after"):
        _ra.fit_weights(_compiled(), _corpus(-0.8), fit_cutoff="2026-09-01", born="2026-12-01T00:00:00+00:00",
                        direction="model_over", field_rows=_rows)
    # born (Sydney date) also caps the window even when fit_cutoff is later.
    with _pytest.raises(ValueError, match="on/after"):
        _ra.fit_weights(_compiled(), _corpus(-0.8), fit_cutoff="2026-12-31", born="2026-09-01T00:00:00+00:00",
                        direction="model_over", field_rows=_rows)


def test_fit_rejects_empty_cohort():
    raw = _json.loads(_corpus(-0.8))
    for race in raw["races"]:
        for x in race["rows"]:
            x["days_since_last"] = 10.0
    with _pytest.raises(ValueError):
        _ra.fit_weights(_compiled(), _json.dumps(raw).encode(), fit_cutoff="2026-11-30",
                        born="2026-12-01T00:00:00+00:00", direction="model_over", field_rows=_rows)
