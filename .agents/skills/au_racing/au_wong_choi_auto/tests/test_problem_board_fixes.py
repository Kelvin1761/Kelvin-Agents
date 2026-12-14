from datetime import datetime
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[5]
sys.path[:0] = [str(ROOT / '.agents/scripts'), str(ROOT / '.agents/skills/au_racing'), str(Path(__file__).resolve().parents[1] / 'scripts')]
import inject_fact_anchors as facts
import sb_horse_index as idx
from au_racing_engine.engine_core import formline_headline, RacingEngine
from au_racing_engine.data_prep import _parse_speed_map
from au_racing_engine.track_going import wet_overlay


def test_official_settle_scratchings_and_partial_map():
    horses = [{'num': n, 'barrier': n, 'dossier_entries': [], 'official_speed_pos': p}
              for n, p in [(1, 1), (2, 4), (3, 4)]]
    block, speed = facts.build_au_speed_map_block(horses)
    assert speed['official_settle'] == {1: 1, 2: 2, 3: 2}
    assert _parse_speed_map(block)['official_settle'] == {1: 1, 2: 2, 3: 2}
    horses[2]['official_speed_pos'] = None
    block, speed = facts.build_au_speed_map_block(horses)
    assert speed['official_settle'] == {1: 1}
    assert _parse_speed_map(block)['official_settle'] == {1: 1}


def test_going_display_without_pace_change():
    old, a = facts.build_au_speed_map_block([], 1200, 'Launceston')
    new, b = facts.build_au_speed_map_block([], 1200, 'Launceston', display_going='Soft 6')
    assert '**going:** 未知' in old
    assert '**going:** 未知（官方場地 Soft 6' in new  # B2：going 行亦印真值，但仍以「未知」開頭 = 唔入分
    assert '**場地狀況（顯示）:** Soft 6' in new
    assert a == b
    assert _parse_speed_map(old)["going"] == ""
    assert _parse_speed_map(new)["going"] == ""
    line = '3:1-0-0 | 軟地: 6:0-4-1 | 重地: 3:1-1-0'
    def scored(block):
        engine = RacingEngine({'_data': {'going_stats_line': line}},
                              {'going': 'Good 4', 'speed_map': _parse_speed_map(block)})
        return engine._track_score()[0], wet_overlay(engine._today_going(), line)
    assert scored(old) == scored(new)
    assert scored(old) != scored(new.replace('**going:** 未知（官方場地 Soft 6，顯示用、未入步速圖計分）', '**going:** Soft 6'))


def test_unknown_race_does_not_consume_distinct_known_races():
    entry = {'runs': []}
    for race, partial in [('', True), ('1', True), ('5', False)]:
        idx._merge(entry, {'date': '2026-12-09', 'venue': 'First Start Launceston',
                           'race_no': race, 'finish': 1, 'partial': partial})
    assert len(entry['runs']) == 3
    assert {run['race_no'] for run in entry['runs']} == {'', '1', '5'}
    entry = {'runs': []}
    for race, partial in [('', True), ('1', False)]:
        idx._merge(entry, {'date': '2026-12-09', 'venue': 'Launceston',
                           'race_no': race, 'finish': 1, 'distance': '1200', 'partial': partial})
    assert entry['runs'] == idx.dedupe_runs([
        {'date': '2026-12-09', 'venue': 'Launceston', 'race_no': race,
         'finish': 1, 'distance': '1200', 'partial': partial}
        for race, partial in [('', True), ('1', False)]])[0]


def test_launceston_followups_exclude_trial_duplicates_and_negative(monkeypatch):
    runs = [
        {'date': '2026-09-22', 'venue': 'Barrier Trial Longford', 'finish': 1, 'class': '省賽'},
        {'date': '2026-10-01', 'venue': 'Launceston', 'finish': 2, 'distance': '1200', 'class': '省賽'},
        {'date': '2026-10-01', 'venue': 'First Start Launceston', 'finish': 2, 'distance': '1200', 'class': '省賽', 'partial': True},
        {'date': '2026-10-02', 'venue': 'Launceston', 'finish': -3, 'class': '省賽'},
    ]
    monkeypatch.setattr(facts, '_sb_index_lookup', lambda *args: {'climbeverymountain': {'runs': runs}})
    monkeypatch.setattr(facts, '_AS_OF', '2026-12-09')
    result = facts.compute_form_lines_via_api([{'is_trial': False, 'result_line': '1-Climbeverymountain (57kg)', 'finish_pos': 2, 'date_dt': datetime(2026, 9, 1)}])
    assert len(result['evidence']['rows'][0]['followups']) == 1
    assert '出 1 次' in result['table_lines'][0]


def test_index_marks_trials_and_distinguishes_known_races():
    run = {'header': {'track': 'Longford', 'date': '22/09/2026', 'race': '1'}, 'pos': '1', 'is_trial': True}
    assert idx._run_record(run)['is_trial'] is True
    assert idx._run_record({**run, 'pos': '-3'}) is None
    entry = {'runs': []}
    for venue, race in [('Launceston', '3'), ('First Start Launceston', '3'), ('Launceston', '4')]:
        idx._merge(entry, {'date': '2026-12-09', 'venue': venue, 'race_no': race, 'finish': 1, 'is_trial': False})
    assert len(entry['runs']) == 2


def test_formline_labels_are_compatible():
    for label in ('強組比例', '對手強度分／有效對手數'):
        assert formline_headline(f'❌ 弱 ({label}: 5.5/8)') == '❌ 弱'


def test_launceston_r4_prize_proxy_label():
    assert facts.compute_class_change(31000, 27000) == '='
    horse = {'num': 1, 'name': "Sh'bourne Power", 'barrier': 1, 'weight': 57,
             'last10_raw': '', 'last_finish': None, 'career': '', 'decoded': [],
             'track_stats': '', 'dist_stats': '', 'trkdist_stats': '', 'good_stats': '',
             'soft_stats': '', 'heavy_stats': '', 'first_up': '', 'second_up': ''}
    block = facts.generate_full_block(horse)
    assert '獎金升降（代理）' in block and 'Sportsbet原始班次' in block


def test_facts_to_formline_score_counts_ambiguous_win_once(monkeypatch):
    base = {'date': '2026-10-01', 'venue': 'Launceston', 'finish': 1, 'class': '省賽'}
    runs = [{**base, 'partial': True},
            {**base, 'race_no': '1', 'distance': '1200'},
            {**base, 'race_no': '5', 'distance': '1400'}]
    monkeypatch.setattr(facts, '_sb_index_lookup', lambda *args: {'winner': {'runs': runs}})
    monkeypatch.setattr(facts, '_AS_OF', '2026-12-09')
    result = facts.compute_form_lines_via_api([{'is_trial': False, 'result_line': '1-Winner (57kg)', 'finish_pos': 2, 'date_dt': datetime(2026, 9, 1)}])
    assert len(result['evidence']['rows'][0]['followups']) == 1
    assert '出 1 次: 1 勝' in result['table_lines'][0]
    assert '超強組' not in result['table_lines'][0]
    section = '- **🔗 賽績線**\n' + '\n'.join(result['table_lines']) + '\n- **🔧 引擎與距離**\n'
    engine = RacingEngine({'_data': {'formline_line': result['rating']}}, {})
    engine.facts_section = section
    assert engine._formline_score()[0] < 93.5
