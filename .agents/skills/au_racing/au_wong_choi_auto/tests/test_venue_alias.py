"""I353：場名別名只得一個入口（`au_result_identity.venue_alias`），逐對審核，唔估前綴。"""
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / 'scripts'))
from au_result_identity import select_venue_rows, venue_alias  # noqa: E402


@pytest.mark.parametrize('a,b', [('Morphettville', 'Morphettville Parks'),
                                 ('Esperance Bay', 'Esperance'),
                                 ('Beaumont', 'Newcastle'),
                                 ('Sandown', 'Sandown Hillside'), ('Sandown Lakeside', 'Sandown'),
                                 ('Murray Bdge', 'Murray Bridge')])
def test_audited_pairs_are_aliases(a, b):
    assert venue_alias(a, b)


@pytest.mark.parametrize('a,b', [('Gold Coast', 'Gold Coast Poly'),
                                 ('Sandown Hillside', 'Sandown Lakeside'),
                                 ('Morphettville', 'Morphettville'),       # 相同名唔算別名
                                 ('Esperance', 'Esperance Downs'),         # 冇審核就唔估
                                 ('', 'Morphettville Parks')])
def test_unaudited_or_different_tracks_are_not_aliases(a, b):
    assert not venue_alias(a, b)


def test_result_rows_still_exact_only():
    """別名表唔流入賽果配對：賽果照舊要完全同名。"""
    rows = [{'track': 'Morphettville Parks'}, {'track': 'Morphettville'}]
    assert select_venue_rows(rows, 'Morphettville') == [{'track': 'Morphettville'}]
