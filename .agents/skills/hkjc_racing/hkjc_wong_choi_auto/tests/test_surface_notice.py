"""Surface notices are display-only and use strictly earlier valid starts."""
import copy
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from hkjc_racing_engine.surface_notice import notice
from hkjc_racing_engine import renderer, summary
from test_tags import _entry, _horse, _meeting

DATE = '2026-11-11'


def entries(tracks):
    return [_entry(f'{i + 1:02d}/10/2026', track, 1200, '巴度', place)
            for i, (track, place) in enumerate(tracks)]


def get(rows, track='Turf', venue='沙田'):
    return notice({'entries': rows}, {'race_date': DATE, 'venue': venue, 'track': track})


def test_dirt_to_turf_and_full_record():
    rows = entries([('沙田全天候', 4)] * 5 + [('沙田草地', 1)])
    result = get(rows)
    assert (result['label'], result['tone']) == ('近仗多跑泥地', 'bad')
    assert '泥地 5 仗、草地 1 仗' in result['why'] and '1 戰 1 勝、入位 1 次' in result['why']
    assert get(rows[:5])['label'] == '首跑草地'


def test_happy_valley_is_weaker_evidence():
    result = get(entries([('沙田全天候', 4)] * 5 + [('跑馬地草地', 5)]), venue='跑馬地')
    assert (result['label'], result['tone']) == ('近仗多跑泥地', 'note')


def test_turf_to_dirt_only_when_recent_form_good():
    assert get(entries([('沙田草地', 2)] * 4 + [('沙田全天候', 3)]), 'AWT')['label'] == '近仗多跑草地'
    assert get(entries([('沙田草地', 2)] * 2), 'AWT')['label'] == '首跑泥地'
    assert get(entries([('沙田草地', 9)] * 5), 'AWT') is None


def test_exact_two_thirds_threshold():
    rows = entries([('沙田全天候', 4), ('沙田全天候', 5), ('沙田草地', 3)])
    assert get(rows)['label'] == '近仗多跑泥地'   # 上仗已跑草地，唔叫「轉」
    rows.append(_entry('04/10/2026', '沙田草地', 1200, '巴度', 4))
    assert get(rows) is None


def test_last_start_on_other_ground_is_a_move():
    rows = entries([('沙田草地', 3), ('沙田全天候', 4), ('沙田全天候', 5), ('沙田全天候', 6)])
    assert get(rows)['label'] == '泥地轉沙田草地'
    rows = entries([('沙田全天候', 4), ('沙田全天候', 5), ('跑馬地草地', 5)])   # 轉場 chip 已講跑馬地轉沙田草地
    assert get(rows)['label'] == '近仗多跑泥地'


def test_withdrawal_unknown_and_future_are_ignored():
    rows = entries([('沙田全天候', 4), ('沙田全天候', 4), ('沙田草地', '退出'), ('不明', 5)])
    rows.append(_entry('11/11/2026', '沙田草地', 1200, '巴度', 1))
    assert get(rows)['label'] == '首跑草地'
    assert get(entries([('沙田全天候', 4), ('不明', 5)])) is None
    assert get(entries([('沙田草地', 4)] * 6)) is None


def test_summary_tag_does_not_change_scores_or_ranking(tmp_path):
    from test_tags import _hh
    horse = _horse('甲', '巴度', hid='H1', hk_starts=5)
    horse['_data'].update(_hh(*[('泥地', '4', 1200, 5, 'A')] * 5))
    horse['python_auto'].update(ability_score=72.34, ability_score_raw=73.4567, grade='A', rank=2)
    rows = entries([('沙田全天候', 4)] * 5)
    logic, meeting = _meeting(tmp_path, {'1': horse}, {'H1': rows}, venue='沙田', track='Turf')
    before = copy.deepcopy(horse['python_auto'])
    summary.attach(logic, meeting)
    auto = horse['python_auto']
    assert {k: auto[k] for k in before} == before
    t = [t for t in auto['summary']['tags']['bad'] if t['key'] == 'surface_notice']
    assert len(t) == 1 and t[0]['label'] == '首跑草地、初次沙田草地' and not t[0]['scored']
    assert '首跑草地、初次沙田草地（未入分）' in '\n'.join(renderer._horse_summary_lines(auto['summary']))


def test_venue_transitions_first_and_score_invariance(tmp_path):
    from hkjc_racing_engine import tags
    from test_tags import _hh
    import copy
    cases = [('谷草', '沙田', '跑馬地轉沙田草地', '初次沙田草地'),
             ('田草', '跑馬地', '沙田草地轉跑馬地', '初次跑馬地')]
    for index, (previous, venue, transition, first) in enumerate(cases):
        horse = _horse('甲', '巴度', hid='H1', hk_starts=1)
        horse['_data'].update(_hh((previous, '4', 1200, 5, 'A')))
        horse['python_auto'].update(ability_score=72.34, ability_score_raw=73.4567, rank=2)
        before = copy.deepcopy(horse['python_auto'])
        path = tmp_path / str(index)
        path.mkdir()
        track = '跑馬地草地' if previous == '谷草' else '沙田草地'
        logic, meeting = _meeting(path, {'1': horse}, {'H1': entries([(track, 5)])}, venue=venue)
        out = tags.race_tags(logic, meeting)
        chip = next(t for t in out['1']['note'] if t['key'] == 'venue_notice')
        assert transition in chip['label'] and first in chip['label']
        assert not chip['scored'] and '未入分' in chip['why']
        assert horse['python_auto'] == before


def test_venue_notice_merges_dirt_and_avoids_incomplete_first(tmp_path):
    from hkjc_racing_engine import tags
    from test_tags import _hh
    horse = _horse('甲', '巴度', hid='H1', hk_starts=3)
    horse['_data'].update(_hh(('泥地', '4', 1200, 5, 'A'), ('泥地', '4', 1200, 5, 'A')))
    logic, meeting = _meeting(tmp_path, {'1': horse}, {'H1': entries([('沙田全天候', 4)] * 2)}, venue='沙田')
    out = tags.race_tags(logic, meeting)
    surface = [t for tone in out['1'].values() for t in tone if t['key'] in ('surface_notice', 'venue_notice')]
    assert len(surface) == 1 and '初次沙田草地' not in surface[0]['label'] and '首跑' not in surface[0]['label']   # 往績唔齊
    horse['_data']['hk_starts'] = 2
    out = tags.race_tags(logic, meeting)
    surface = [t for tone in out['1'].values() for t in tone if t['key'] in ('surface_notice', 'venue_notice')]
    assert len(surface) == 1 and '初次沙田草地' in surface[0]['label']
    assert '未入分' in surface[0]['why'] and not surface[0]['scored']
