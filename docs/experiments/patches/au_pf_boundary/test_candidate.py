import json
import pytest
from candidate import load, select

NAME = '2026-06-15 Synthetic'

def data(run_date='2026-06-10', known_as_of='2026-06-12', target='2026-06-15', name=NAME):
    return {name: {'target_date': target, 'races': {'1': {'7': {'runs': [
        {'run_date': run_date, 'known_as_of': known_as_of, 'l600': 33}]}}}}}


def test_explicit_opt_in():
    assert select(data(), NAME, 1) == {}
    assert len(select(data(), NAME, 1, enabled=True)['7']) == 1


@pytest.mark.parametrize('run,known', [('', '2026-06-12'), ('2026-6-10', '2026-06-12'),
    ('2026-02-30', '2026-06-12'), ('2026-06-15', '2026-06-15'),
    ('2026-06-16', '2026-06-16'), ('2026-06-10', ''),
    ('2026-06-10', '2026-02-30'), ('2026-06-10', '2026-06-15'),
    ('2026-06-10', '2026-06-09'), ('2026-06-10', None)])
def test_reject_invalid_or_late_dates(run, known):
    assert select(data(run, known), NAME, 1, enabled=True) == {}


@pytest.mark.parametrize('name,target', [('Synthetic', '2026-06-15'),
    ('2026-06-15 and 2026-06-14', '2026-06-15'),
    (NAME, ''), (NAME, '2026-02-30'), (NAME, '2026-06-14')])
def test_reject_ambiguous_meeting(name, target):
    assert select(data(target=target, name=name), name, 1, enabled=True) == {}


def test_root_switch_does_not_reuse_cached_meetings(tmp_path):
    roots = [tmp_path / 'a', tmp_path / 'b']
    for i, root in enumerate(roots):
        root.mkdir()
        (root / 'cache.json').write_text(json.dumps({'meetings': {'marker': i}}))
    assert load(roots[0], 'cache.json') == {'marker': 0}
    assert load(roots[1], 'cache.json') == {'marker': 1}
    assert load(tmp_path / 'missing', 'cache.json') == {}
