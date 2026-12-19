from collections import Counter
from pathlib import Path
import sys
import xml.etree.ElementTree as ET

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_dns_outcomes import finished_tree, mark_dns
from test_marker_prediction import dataset
from position_markers import recorded, walk, usable, ARMS
from marker_brier_blocks import POSITION, verify


def sample():
    tree = finished_tree()
    for i, h in enumerate(tree.findall('./Horses/HorseSummary'), 1):
        for j, section in enumerate(h.findall('./Sections/SectionSummary')):
            ET.SubElement(section, 'Rank').text = str(i)
            ET.SubElement(section, 'IntermediateTime', Time='0:' + str(j*12+6))
    return tree


def test_rank_is_percentile_of_verified_starters_not_size_including_scratches():
    tree = sample()
    mark_dns(tree.findall('./Horses/HorseSummary')[3])
    stats = Counter()
    result = recorded(tree, 900, stats)
    assert [result[str(i)]['pos800'] for i in (1,2,3)] == [1, .5, 0]
    assert result['2']['pos400'] == .5 and '4' not in result and stats['accepted'] == 1


@pytest.mark.parametrize('issue', ['blank', 'missing', 'after', 'two', 'repeated', 'gap', 'bad_speed', 'no_rank'])
def test_any_missing_row_blocks_whole_field(issue):
    tree = sample()
    first = tree.find('./Horses/HorseSummary/Sections/SectionSummary')
    if issue == 'blank':
        first.find('Rank').text = ''
    if issue == 'missing':
        first.remove(first.find('IntermediateTime'))
    if issue == 'after':
        first.find('IntermediateTime').set('Time', '0:09.5')
    if issue == 'two':
        ET.SubElement(first, 'Rank').text = '1'
    if issue == 'repeated':
        first.find('Rank').text = '2'
    if issue == 'gap':
        first.find('Rank').text = '5'
    if issue == 'bad_speed':
        first.find('SectionTime').set('Time', '0:00')
    if issue == 'no_rank':
        first.remove(first.find('Rank'))
    assert recorded(tree, 900, Counter()) == {}


def test_aligned_windows_and_all_sixteen_same_cohort():
    source = dataset()
    for row in source['rows']:
        row['prior_markers'].update(pos800=.3, pos400=.25)
    report = walk(source)
    assert len(report['daily']) == 2 and len(report['daily'][0]) == 48
    assert set(r['key'][-1] for r in report['summary']) == set(ARMS)
    assert len(report['summary']) == 16 and all(r['n'] == 40 for r in report['summary'])
    assert all(abs(r['brier_delta']) < 1e-12 for r in report['summary'])
    source['rows'].reverse()
    assert walk(source) == report
    source['rows'][0]['prior_markers']['pos800'] = 1.5
    with pytest.raises(ValueError):
        usable(source)


def test_unapproved_aggregate_inputs_not_interchangeable():
    data = [[40 if i < 13 else 28, 3., 4.]*16 for i in range(14)]
    with pytest.raises(ValueError, match='wrong release'):
        verify(data, digest=POSITION)
    with pytest.raises(ValueError, match='sample size'):
        verify(data)
    with pytest.raises(ValueError, match='unknown study'):
        verify(data, digest='a'*64)
