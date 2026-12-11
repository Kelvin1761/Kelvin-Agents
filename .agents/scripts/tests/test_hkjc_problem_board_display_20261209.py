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
