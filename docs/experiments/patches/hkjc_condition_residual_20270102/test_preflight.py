"""Pre-candidate smoke checks. Only synthetic records are constructed here."""
import importlib.util
from pathlib import Path
import sys

import pytest

spec = importlib.util.spec_from_file_location('residual_design', Path(__file__).with_name('power.py'))
design = importlib.util.module_from_spec(spec)
spec.loader.exec_module(design)
sys.path.insert(0, str(design.REPO / '.agents/skills/hkjc_racing/hkjc_daily_auto'))
from hkjc_tabicl_features import past


def records():
    return [dict(date=day, race='1', n='1', x_n_past=str(i))
            for day, i in [('2020-09-01', 3), ('2021-09-01', 0),
                           ('2022-09-01', 2), ('2024-07-31', 3)]]


def test_covariates_only_and_holm_bound():
    counts, eligible = design.coverage(records())
    assert sum(counts.values()) == 3 and sum(eligible.values()) == 1
    assert (counts, eligible) == design.coverage(reversed(records()))
    assert design.holm_power_bound(0) < design.holm_power_bound(1/3)
    assert design.holm_power_bound(1) == pytest.approx(.3858322575)


@pytest.mark.parametrize('problem', ['missing', 'conflicting', 'late', 'no fold'])
def test_unusable_design_input(problem):
    rows = records()
    if problem == 'missing':
        rows[1]['x_n_past'] = ''
    elif problem == 'conflicting':
        rows.append(dict(rows[1], x_n_past='10'))
    elif problem == 'late':
        rows[-1]['date'] = '2024-08-01'
    else:
        rows.pop()
    with pytest.raises(ValueError):
        design.coverage(rows)


def test_sealed_schema_rejects_required_new_fields(tmp_path):
    q = design.queue
    path = tmp_path / 'dev.csv'
    for column in ['horse_id', 'going']:
        path.write_text(f'date,race,n,{column}\n2024-07-31,1,1,1\n')
        with pytest.raises(ValueError, match='column not allowed: ' + column):
            q.validate_domain_csv(path, 'hkjc', q.domain_dev_end('hkjc'), set())
    path.write_text('date,race,n,x_dist\n2024-07-31,1,1,1600\n')
    q.validate_domain_csv(path, 'hkjc', q.domain_dev_end('hkjc'), set())
    script = tmp_path / 'run.py'
    script.write_text('print(1)\n')
    for _ in range(2):
        with pytest.raises(ValueError, match='sealed EXP-20261229-03'):
            q.validate_hkjc_views_pack(script, [path])


def test_different_start_counts_give_identical_approved_history():
    # The approved producer exposes six lags and clips its count at ten.
    runs = [dict(d=f'2023-{m:02d}-10', s='turf', dist=1600, pos=1, wt=125,
                 draw=1, rating=70, cls=3, lbw=0, odds=4, status='1') for m in range(1, 13)]
    def view(history):
        return past(history, '2023-12-10', 'turf', 1600, clean=True)
    assert view(runs)['n_past'] == 10
    assert view(runs[1:]) == view(runs) == view(runs[:-1])
