"""No private or stored exercise data needed for the aggregate guard."""
import hashlib
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / '.agents/skills/shared_racing/scripts'))
import leader_blocks as blocks
import leader_replay


def data(monkeypatch):
    a = [[0.] * 12 + [28 + int(i < 14)] for i in range(86)]
    raw = json.dumps(a, separators=(',', ':'), allow_nan=False).encode('ascii')
    monkeypatch.setattr(blocks, 'DIGEST', hashlib.sha256(raw).hexdigest())
    return a


@pytest.mark.parametrize('case', ['extra', 'label', 'nan', 'brier', 'digest', 'boolean', 'day', 'race'])
def test_replay_totals_exclude_identifiers_and_bad_days(monkeypatch, case):
    a = data(monkeypatch)
    assert blocks.check(a) == a
    if case == 'extra':
        a[1].append(1.)
    elif case == 'label':
        a[1][0] = 'identifier'
    elif case == 'nan':
        a[1][1] = float('nan')
    elif case == 'brier':
        a[1][2] = 40.
    elif case == 'digest':
        a[1][1] = .001
    elif case == 'boolean':
        a[1][0] = False
    elif case == 'day':
        a.pop()
    else:
        a[0][-1] += 1
    with pytest.raises(ValueError):
        blocks.check(a)


def test_changed_replay_denominator_cannot_be_sent(monkeypatch):
    monkeypatch.setattr(leader_replay, 'paired_replay',
                        lambda *a, **kw: {'price_index_sha256': 'different'})
    with pytest.raises(ValueError, match='coverage'):
        leader_replay.replay(None, None, None)
