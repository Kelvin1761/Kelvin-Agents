"""AU Facts 顯示層修正（B2／B4／B8，2026-12-10）：只改文字，唔郁入分數值。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[5]
sys.path[:0] = [str(ROOT / '.agents/scripts'), str(ROOT / '.agents/skills/au_racing'),
                str(Path(__file__).resolve().parents[1] / 'scripts')]
import inject_fact_anchors as facts
from au_racing_engine.data_prep import _parse_speed_map


def _entry(d, pos, trial=False, style='未知', settled=None):
    return {'dist_m': d, 'finish_pos': pos, 'is_trial': trial,
            'run_profile': {'run_style': style}, 'settled': settled}


def test_b2_going_line_shows_real_value_but_scores_unknown():
    block, _ = facts.build_au_speed_map_block([], 1200, 'Dalby', display_going='Soft 5')
    assert '- **going:** 未知（官方場地 Soft 5' in block
    assert '**場地狀況（顯示）:** Soft 5' in block
    assert _parse_speed_map(block)['going'] == ''   # 入分一側仍然冇 going
    bare, _ = facts.build_au_speed_map_block([], 1200, 'Dalby')
    assert '- **going:** 未知\n' in bare and _parse_speed_map(bare)['going'] == ''


def test_b4_distance_bands_show_ranges_and_unplaced_label():
    entries = [_entry(1103, 1), _entry(1235, 4), _entry(1300, 5), _entry(1800, 2)]
    r = facts.compute_distance_aptitude(entries, 1200)
    joined = ' | '.join(r['dist_lines'])
    assert '1101–1300m: 3場 (勝1-2/3名0-未上名2)' in joined
    assert '1701–1900m: 1場 (勝0-2/3名1-未上名0)' in joined
    assert '「1200m」' not in joined and '1200m:' not in joined
    assert r['today_record'] == [1, 0, 2]          # 數值唔變
    assert r['n_real'] == 4


def test_b4_today_marker_kept_for_engine_parsers():
    r = facts.compute_distance_aptitude([_entry(1200, 4)], 1200)
    assert '← 今仗 ❌' in r['dist_lines'][0]


def test_b4_trials_excluded_from_n_real():
    r = facts.compute_distance_aptitude([_entry(1200, 1, trial=True), _entry(1200, 2)], 1200)
    assert r['n_real'] == 1 and r['today_record'] == [0, 1, 0]


def test_b8_last10_zero_displays_as_at_least_10():
    assert facts.parse_last10('0x31') == [1, 3, 10]       # 數值照舊（入分 fallback）
    assert facts.last10_display([1, 3, 10]) == '1-3-≥10'


def test_b8_engine_evidence_counts_formal_races_once():
    # 4 場正式賽，全部無 video，其中 2 場有 settled：舊版會寫「中4/後…」合共 > 4
    entries = [_entry(1200, 3, settled=8), _entry(1200, 2, settled=9),
               _entry(1200, 5), _entry(1200, 6), _entry(1200, 1, trial=True, style='前領')]
    res = facts.classify_engine_type(entries)
    text = ' '.join(res['evidence'])
    assert '正式賽4場' in text
    assert '前0/居中前0/中0/後2/無走位2' in text
    assert '/7' not in text and '/6' not in text


def test_b8_engine_type_unchanged_by_display_fix():
    entries = [_entry(1200, 3, settled=8), _entry(1200, 2, settled=9),
               _entry(1200, 5, settled=7), _entry(1200, 6, settled=1)]
    res = facts.classify_engine_type(entries)
    assert res['type'] in {'A', 'B', 'C', 'A/B'}  # 分類仍照舊邏輯（golden 守住數值）
