"""Facts regression using 9 December problem-board examples."""
import importlib.util
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
spec = importlib.util.spec_from_file_location('hkjc_facts_display', Path(__file__).resolve().parents[1] / 'inject_hkjc_fact_anchors.py')
facts = importlib.util.module_from_spec(spec)
spec.loader.exec_module(facts)


def test_rating_and_gear_do_not_claim_class_or_first_use():
    # R6 #12 ratings and R2 #11 gear history, as recorded in PRE Facts.
    horse = {'num': 12, 'name': '例子', 'jockey': '騎師', 'weight': 120,
             'barrier': 1, 'today_gear': 'B/TT', 'races': []}
    entries = [{'date': d, 'placing': 5, 'distance': 1200, 'rating': n, 'gear': g}
               for d, n, g in zip(('22/11/26', '08/11/26', '11/10/26', '21/06/26', '31/05/26', '03/05/26'),
                                  (43, 45, 47, 49, 49, 51), ('TT', 'TT', 'B-', 'B', 'B', 'B'))]
    block = facts.generate_horse_block(horse, '沙田', 1200, profile_data={'entries': entries}, race_date='2026-12-09')
    assert '43→45→47→49→49→51 → 評分下降' in block
    assert '重戴 B' in block   # B9：歷史戴過 B（11-10 B-），今仗再戴 = 重戴，唔係初戴
    assert '初戴 B' not in block
    assert '降班中' not in block


def test_middle_section_from_r3_facts_is_not_a_late_fade():
    # R3 #5: 400-800m +0.53s, 800-1200m -0.16s.
    assert facts._slow_section_description(1, 3) == '中段較慢'
    assert facts._slow_section_description(2, 3) == '末段較慢'


def test_l400_context_preserves_scoring_trend_and_aligns_missing_runs():
    races = [
        {'sectionals': {'L400': 23.1}, 'venue': 'HV', 'distance': 1650, 'energy': 0, 'date': '01/11/2026'},
        {'sectionals': {}, 'venue': 'ST', 'distance': 1200, 'energy': 0, 'date': '01/11/2026'},
        {'sectionals': {'L400': 22.5}, 'venue': 'ST', 'distance': 1600, 'energy': 0, 'date': '01/11/2026'},
    ]
    horse = {'num': 1, 'name': '例子', 'jockey': '騎師', 'weight': 120, 'barrier': 1, 'races': races}
    block = facts.generate_horse_block(horse, '跑馬地', 1650, race_date='2026-12-09')
    assert '22.50→23.10 → 趨勢: 衰退中' in block
    assert '沙田 1600m → 跑馬地 1650m' in block
    assert '沙田 1200m →' not in block


def test_weighted_formline_score_explains_weak_opponents():
    from hkjc_formline_dedupe import strength_rating
    rows = [{'strength': '超強組'}] * 6 + [{'strength': '中組'}] * 2 + [{'strength': '弱組'}] * 5
    assert strength_rating(rows) == ('✅✅ 極強', '13/13')
    horse = {'num': 1, 'name': '例子', 'jockey': '騎師', 'weight': 120, 'barrier': 1, 'races': []}
    data = {'rating': '✅✅ 極強', 'stats': '13/13', 'table_lines': []}
    block = facts.generate_horse_block(horse, '跑馬地', 1650, profile_data={'entries': [{'date': '01/11/26'}]}, form_lines_data=data, race_date='2026-12-09')
    assert '超強組 2 分' in block and '弱組 0 分' in block


def test_l400_context_line_does_not_change_skeleton_trend_parse():
    """新加嘅「L400 各仗場地／路程」顯示行唔可以被 skeleton 當成 l400_trend（入分輸入）。"""
    import importlib.util as iu
    p = Path(__file__).resolve().parents[2] / 'skills/hkjc_racing/hkjc_wong_choi/scripts/create_hkjc_logic_skeleton.py'
    sp = iu.spec_from_file_location('hk_skel_guard', p); sk = iu.module_from_spec(sp); sp.loader.exec_module(sk)
    block = ("  L400: （最舊 → 最新）23.10→22.90 → 趨勢: 上升軌 ✅\n"
             "  L400 各仗場地／路程（最舊 → 最新）: 沙田草地 1200m → 跑馬地 1650m；跨場地或路程比較須小心\n")
    assert sk.parse_trends(block)['l400_trend'] == '（最舊 → 最新）23.10→22.90 → 趨勢: 上升軌 ✅'
