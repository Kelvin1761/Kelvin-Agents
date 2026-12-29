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


def test_b8_last10_zero_value_unchanged():
    assert facts.parse_last10('0x31') == [1, 3, 10]       # 數值照舊（入分 fallback）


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


# ── Facts → 入分 端到端（Sol r1：近績序列行會被 data_prep 送入 scoring）──────────
import re  # noqa: E402
from au_racing_engine.data_prep import _parse_horse_sections  # noqa: E402
from au_racing_engine.engine_core import RacingEngine  # noqa: E402

OLD_SEQ_LINE = "  - 近績序列解讀: `{seq}` (最新→最舊, 已跳過試閘, 0=10th)"


def _facts_block(last10, *, sportsbet_last6=False):
    horse = {
        'num': 13, 'name': 'Hamilton Shape', 'barrier': 4, 'jockey': 'J', 'trainer': 'T',
        'weight': 57.0, 'last10_raw': last10, 'sportsbet_last6': sportsbet_last6, 'last_finish': None, 'last_is_trial': False,
        'last_field': 0, 'last_venue': '', 'last_dist': '', 'career': '11:0-1-1',
        'track_stats': '-', 'dist_stats': '-', 'trkdist_stats': '-', 'good_stats': '-',
        'soft_stats': '-', 'heavy_stats': '-', 'first_up': '-', 'second_up': '-',
        'decoded': facts.parse_last10(last10), 'dossier_entries': [],
    }
    return facts.generate_full_block(horse, 1200, 5)


def _score_inputs(block):
    sec = _parse_horse_sections(block)['13']
    horse = {'horse_name': 'Hamilton Shape', 'career_race_starts': 11, 'career_tag': 'ESTABLISHED',
             '_data': {'recent_form': sec['recent_form'], 'recent_form_format': 'positions',
                       'career_record_line': '11:0-1-1'}}
    eng = RacingEngine(horse, {}, facts_section=block)
    return sec['recent_form'], eng._consistency_score()[0]


def test_facts_recent_form_line_stays_numeric_and_scores_identically():
    last10 = '20x0107'   # decoded 最新→最舊 = 7-1-0→10…；含兩個 0（=第10名或之後）
    new_block = _facts_block(last10)
    seq = re.search(r"近績序列解讀: `([^`]+)`", new_block).group(1)
    assert '≥' not in seq and re.fullmatch(r"\d+(?:-\d+)*", seq)
    old_block = re.sub(r"  - 近績序列解讀: `[^`]+`[^\n]*", OLD_SEQ_LINE.format(seq=seq), new_block)
    assert old_block != new_block                       # 說明文字有變
    assert _score_inputs(old_block) == _score_inputs(new_block)
    assert '10' in seq.split('-')                       # 真係包含 0→10 呢個情況
    assert '序列內嘅 10 = 第10名或之後' in new_block     # 顯示說明喺 backtick 外


def test_facts_distance_and_engine_lines_do_not_change_engine_inputs():
    from au_racing_engine.data_prep import _extract_distance_profile_line, _extract_target_distance_line
    block = ("- **🔧 引擎與距離:**\n  - 距離分佈: ≤1100m: 1場 (0-0-1)\n"
             "  - 今仗 1200m (≤1100m): 1場 (0-0-1)\n\n### x")
    new = block.replace("(0-0-1)\n  - 今仗", "(勝0-2/3名0-未上名1)\n  - 距離分佈註: x\n  - 今仗") \
               .replace("1場 (0-0-1)\n\n", "1場 (0-0-1) [勝-2/3名-未上名]\n\n")
    # 今仗行：入分用到嘅 target_distance_line 只係多咗尾註，數字部分不變
    assert _extract_target_distance_line(new).startswith(_extract_target_distance_line(block))
    assert '1場 (0-0-1)' in _extract_target_distance_line(new)
    assert _extract_distance_profile_line(new).startswith('≤1100m')


def test_last6_and_archived_sequence_feed_identical_facts_and_scores():
    for label in ('Sportsbet last6', 'Last 10'):
        horse = {'num': 13}
        text = f'[13] Hamilton Shape (4)\nCareer: 11:0-1-1   {label}: 0x31  Prize: $12000\n'
        for _ in range(2):
            facts._enrich_last10_from_formguide(text, horse)
            assert (horse['last10_raw'], horse['decoded']) == ('0x31', [1, 3, 10])
        facts._enrich_last10_from_formguide(text.replace('0x31', '-'), horse)
        assert horse['last10_raw'] == '0x31'
    assert '最多六個字元' not in _facts_block('871560x1')
    new = _facts_block('0x31', sportsbet_last6=True)
    old = new.replace('Sportsbet last6 字串', 'Last 10 字串')
    assert '最多六個字元，含休賽符號' in new
    assert _parse_horse_sections(old)['13']['last10_raw'] == _parse_horse_sections(new)['13']['last10_raw'] == '0x31'
    assert _score_inputs(old) == _score_inputs(new)


def test_pi_dates_and_span_use_each_metrics_own_formal_starts():
    rows = [dict(is_trial=False, date=f'2026-12-{20-i:02d}', pi=i if i in (1, 5, 8, 10) else None,
                 l400_pi=0 if i == 3 else None) for i in range(1, 11)]
    rows.insert(2, dict(is_trial=True, pi=99, l400_pi=99, date='2026-12-18'))
    trends = facts.compute_pi_trends(rows)
    assert trends['pi_values'] == [1, 5, 8, 10]
    assert trends['pi_coverage'] == '涵蓋最近 10 場，2026-12-19、2026-12-15、2026-12-12、2026-12-10'
    assert trends['l400_pi_values'] == [0] and trends['l400_pi_coverage'] == '涵蓋最近 3 場，2026-12-17'
    assert facts.compute_pi_trends([])['pi_coverage'] == ''
