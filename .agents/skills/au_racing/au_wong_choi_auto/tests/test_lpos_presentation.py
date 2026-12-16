import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1] / 'scripts'))
from au_racing_engine.renderer import _display_tags, _tag_lines


def test_lpos_tag_single_scored_chip_and_tooltip():
    auto = {'lpos_adj': -0.25, 'lpos_avg4': 1.23, 'tags': {'good': []}}
    tags = _display_tags(auto)
    assert len(tags['bad']) == 1
    tag = tags['bad'][0]
    assert tag['label'] == '末段扣位 Lpos 1.23（-0.2500 分）'
    assert tag['why'] == '試上線・forward 監察中（EXP-20261216-08，2,500 場判，約 2027-01 尾）'
    assert tag['scored'] and tag['impact'] == -0.25
    assert tag['why'] in ''.join(_tag_lines(auto))


def test_lpos_no_chip_when_missing_or_unchanged():
    for auto in ({}, {'lpos_avg4': 1, 'lpos_adj': 0}, {'lpos_adj': 1}):
        assert not _display_tags(auto)
