"""The two RA scratchings tables contain both race headings and runner rows."""
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import ra_fields as ra  # noqa: E402


def table(title, rows):
    return f'<h3>{title}</h3><table>{rows}</table>'


def row(label, runner):
    return f'<tr><td><span>{label}</span></td><td>{runner}</td></tr>'


NO_LATE = table('Late Scratchings', '<tr><td>There are no late scratchings</td></tr>')
VALID = table('Scratchings', row('Race 3:', '4 RUNNER (19/12 1130)'))


def test_includes_first_and_continuation_but_not_rider_or_meeting_tables():
    normal = (row('Race 3:', '7e TEST ONE (NZ) <span>(19/12 0742)</span>')
              + row('', '8 TEST TWO (Eliminated)')
              + row('Race 6:', '1 ECHO (Ineligible)'))
    late = row('Race 6:', '2 LATE (L/stw 0745)')
    extra = row('Race 7:', '9 RED - Mrs Black') + row('', '1 WHITE')
    html = (table('Meeting', extra) + table('Scratchings', normal) + table('Late Scratchings', late)
            + table('Late Riders/Alterations', extra) + table('Undeclared Riders', extra))
    assert ra.parse_scratchings(html) == {
        3: [{'no': '7', 'horse': 'TEST ONE'}, {'no': '8', 'horse': 'TEST TWO'}],
        6: [{'no': '1', 'horse': 'ECHO'}, {'no': '2', 'horse': 'LATE'}],
    }


def test_empty_must_be_explicit():
    assert ra.parse_scratchings(
        table('Scratchings', '<tr><td>There are no scratchings.</td></tr>') + NO_LATE) == {}


def test_merges_duplicate_same_id_same_name():
    assert ra.parse_scratchings(VALID + VALID.replace('Scratchings', 'Late Scratchings')) == {
        3: [{'no': '4', 'horse': 'RUNNER'}]}


@pytest.mark.parametrize('source', [
    '', VALID, NO_LATE, VALID + VALID + NO_LATE,
    VALID + table('Late Scratchings', row('', '3 NOBODY')),
    VALID + table('Late Scratchings', row('Race 3:', '4 SOMEONE ELSE')),
    VALID + table('Late Scratchings', row('Race 1:', 'no number')),
    VALID + table('Late Scratchings', row('Race 1:', '8 (20/12 0510)')),
    VALID + table('Late Scratchings', row('Race 1:', '6 HELLO') + row('unknown', '3 INELIGIBLE')),
    VALID + table('Late Scratchings', '<tr><td>Error</td></tr>'),
    VALID + '<h3>Late Scratchings</h3>' + table('Undeclared Riders', row('Race 2:', '1 X')),
    VALID + table('Late Scratchings', ''),
])
def test_unknown_or_conflicting_board_is_not_a_clearance(source):
    with pytest.raises(ValueError):
        ra.parse_scratchings(source)


def test_fetch_forces_fresh():
    class Page:
        def get(self, url, *, force):
            assert url.endswith('/FreeFields/Scratchings.aspx?Key=example') and force
            return VALID + NO_LATE
    assert ra.scratchings('example', Page())[3][0] == {'no': '4', 'horse': 'RUNNER'}
