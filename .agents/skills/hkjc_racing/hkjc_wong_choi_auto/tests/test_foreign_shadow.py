import csv
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from hkjc_racing_engine import foreign_shadow, tags


def test_components_missing_and_simple_mean():
    h = {'horse_code': 'M901', 'jockey': '甲', 'trainer': '乙',
         'foreign_assessment': {'international_rating': 110},
         '_data': {'pdf_overseas_races': [{'date': '2024-01-01', 'rank': '1/12', 'class_level': 'G1'}, {'date': '2024-02-01', 'rank': '3/10', 'class_level': 'G2'}]}}
    a = foreign_shadow.assess(h, 120, {('Jockey', '甲'): [5, 2], ('Trainer', '乙'): [4, 4]}, '2025-01-01')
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
    assert not foreign_shadow.is_visitor(h) and not tags.is_foreign(h)
    a = foreign_shadow.assess(h, None, {})
    assert a['score'] is None and all(x is None for x in a['components'].values())
    assert tags._foreign_tag(h) == []


def test_history_only_past_international_meeting_days(tmp_path):
    p = tmp_path / 'history.csv'
    with p.open('w', newline='', encoding='utf-8') as f:
        w = csv.DictWriter(f, fieldnames=['Date', 'Course', 'RaceName', 'Rank', 'Jockey', 'Trainer'])
        w.writeheader()
        for date, course in [('2024-12-08', '浪琴香港盃'), ('2025-12-14', '浪琴香港盃'), ('2024-12-09', '普通賽')]:
            for _ in range(5):
                w.writerow({'Date': date, 'Course': course, 'RaceName': '普通賽', 'Rank': 2, 'Jockey': '甲', 'Trainer': '乙'})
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


def test_formsheet_includes_listed_and_attached_or_other_classes():
    text = '''12 培育佳法 (XB) 卓珍妮 易健寧 (3) 126 磅
8/15 7/2/26 103 L 阿布達比金盃 酋阿布達比 1600 右 好
1/6 20/9/26 110 L Nickes Minneslopning 瑞布魯園 1600 左 泥地
1/10 25/10/26 112 G1高松宮紀念賽 日中京
5/10 29/6/26 - 3yo 新馬賽 日小倉
'''
    rows = foreign_shadow.formsheet_rows(text, 12, '培育佳法', '2026-12-13')
    assert [r['class_level'] for r in rows] == ['G1', 'L', '其他', 'L']


def test_past_filter_rejects_missing_same_day_future():
    rows = [{'date': d, 'rank': '1/10'} for d in ('2025-01-01', '2025-01-02', '2025-01-03', '', 'invalid')]
    assert foreign_shadow.past_rows(rows, '2025-01-02') == rows[:1]
    assert foreign_shadow.past_rows(rows, '') == []
    h = {'_data': {'pdf_overseas_races': rows}}
    assert foreign_shadow.assess(h, None, {}, '2025-01-02')['overseas_classes'] == [None]


def test_spring_international_meetings_use_race_names(tmp_path):
    p = tmp_path / 'history.csv'
    with p.open('w', newline='', encoding='utf-8') as f:
        w = csv.DictWriter(f, fieldnames=['Date', 'Course', 'RaceName', 'Rank', 'Jockey', 'Trainer'])
        w.writeheader()
        for i, name in enumerate(('富衛保險冠軍一哩賽', '主席短途獎', '富衛保險女皇盃', '浪琴香港盃')):
            w.writerow({'Date': f'2024-04-0{i+1}', 'Course': name, 'RaceName': '普通賽', 'Rank': 1, 'Jockey': '甲'})
            w.writerow({'Date': f'2024-04-0{i+1}', 'Course': '普通賽', 'RaceName': '香港盃', 'Rank': 2, 'Jockey': '甲'})
        w.writerow({'Date': '2024-05-01', 'Course': '普通賽', 'RaceName': '香港盃', 'Rank': 1, 'Jockey': '甲'})
    assert foreign_shadow.international_day_stats(str(p), '2025-01-01')[('Jockey', '甲')] == [8, 8]


def test_past_rows_accepts_facts_dmy_dates_and_still_cuts():
    rows = [{'date': '20/07/2024'}, {'date': '13/12/2026'}, {'date': '14/12/26'}, {'date': '-'}, {'date': '2026-11-01'}]
    kept = foreign_shadow.past_rows(rows, '2026-12-13')
    assert [r['date'] for r in kept] == ['20/07/2024', '2026-11-01']
