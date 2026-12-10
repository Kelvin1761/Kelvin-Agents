import csv
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from hkjc_racing_engine import foreign_shadow, tags


def test_components_missing_and_simple_mean():
    h = {'horse_code': 'M901', 'jockey': '甲', 'trainer': '乙',
         'foreign_assessment': {'international_rating': 110},
         '_data': {'pdf_overseas_races': [{'rank': '1/12', 'class_level': 'G1'}, {'rank': '3/10', 'class_level': 'G2'}]}}
    a = foreign_shadow.assess(h, 120, {('Jockey', '甲'): [5, 2], ('Trainer', '乙'): [4, 4]})
    assert a['rating_gap'] == 10 and a['components']['rating'] == 64
    assert a['components']['overseas_form'] == (100 + 75 / 2) / 1.5
    assert a['components']['people'] == 40
    # 騎練入三率 % 唔同尺，唔計入總分（Opus 2026-12-11）
    assert a['score'] == (a['components']['rating'] + a['components']['overseas_form']) / 2
    assert a['people_detail']['trainer']['score'] is None
    assert a['overseas_classes'] == ['G1', 'G2']
    assert not tags._foreign_tag(h)[0]['scored']


def test_missing_data_and_vis():
    h = {'foreign_assessment': {'import_category': 'VIS'}, '_data': {}}
    assert foreign_shadow.is_visitor(h) and not tags.is_foreign(h)
    a = foreign_shadow.assess(h, None, {})
    assert a['score'] is None and all(x is None for x in a['components'].values())
    assert '資料不足' in tags._foreign_tag(h)[0]['why']


def test_history_only_past_international_meeting_days(tmp_path):
    p = tmp_path / 'history.csv'
    with p.open('w', newline='', encoding='utf-8') as f:
        w = csv.DictWriter(f, fieldnames=['Date', 'Course', 'Rank', 'Jockey', 'Trainer'])
        w.writeheader()
        for date, course in [('2024-12-08', '浪琴香港盃'), ('2025-12-14', '浪琴香港盃'), ('2024-12-09', '普通賽')]:
            for _ in range(5):
                w.writerow({'Date': date, 'Course': course, 'Rank': 2, 'Jockey': '甲', 'Trainer': '乙'})
    assert foreign_shadow.international_day_stats(str(p), '2025-01-01')[('Jockey', '甲')] == [5, 5]


def test_formsheet_orders_and_excludes_local_and_future():
    text = """1 測試 馬房 騎師 (1) 126 磅
3/10(平頭) 1/1/25 100 G2海外賽
1/8 2/1/25 110 G1 港沙田
2/9 4/1/25 110 G1 海外賽
1/8 4/1/26 110 G1 海外賽
2 第二 馬房 騎師 (2) 126 磅
1/8 3/1/25 110 G1 海外賽
"""
    rows = foreign_shadow.formsheet_rows(text, 1, '測試', '2025-12-01')
    assert [(r['rank'], r['class_level']) for r in rows] == [('2/9', 'G1'), ('3/10', 'G2')]
