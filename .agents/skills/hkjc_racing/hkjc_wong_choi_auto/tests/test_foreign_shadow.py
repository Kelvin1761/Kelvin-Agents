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
    assert a['components']['overseas_form'] == (75 * 0.9 + 100 / 2) / (0.9 + 0.5)
    assert a['components']['people'] == 40
    # 騎練入三率 % 唔同尺，唔計入總分（Opus 2026-12-11）
    assert a['score'] == (a['components']['rating'] + a['components']['overseas_form']) / 2
    assert a['people_detail']['trainer']['score'] is None
    assert a['overseas_classes'] == ['G2', 'G1']
    assert not tags._foreign_tag(h)[0]['scored']


def test_missing_data_and_vis():
    h = {'foreign_assessment': {'import_category': 'VIS'}, '_data': {}}
    assert foreign_shadow.is_visitor(h) and tags.is_foreign(h)
    a = foreign_shadow.assess(h, None, {})
    assert a['score'] is None and all(x is None for x in a['components'].values())
    assert tags._foreign_tag(h)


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


def test_real_pdf_ratings_and_shared_mapping():
    text = """12 培育佳法 (XB) 卓珍妮 易健寧 (3) 126 磅
1/6 20/9/26 110 L Nickes Minneslopning 瑞布魯園
1/10 25/10/26 112 G3 里博錦標 意米蘭
1/11 14/11/26 112 G2維托里奧卡普阿錦標 意米蘭
13 星茴香 高野友和 巴米高 (6) 121 磅
5/10 29/6/25 - - 兩歲 新馬賽 日小倉
1/18 12/4/26 116 G1 櫻花賞 日阪神
4/16 27/9/26 110G1短途馬錦標 日中山
3/18 22/11/26 116 G1 一哩冠軍賽 日京都
"""
    crown = foreign_shadow.formsheet_rows(text, 12, '培育佳法', '2026-12-13')
    star = foreign_shadow.formsheet_rows(text, 13, '星茴香', '2026-12-13')
    assert [r['performance_rating'] for r in crown] == [112, 112, 110]
    assert [r['performance_rating'] for r in star] == [116, 110, 116, None]
    h = {'foreign_assessment': {'international_rating': 116}, '_data': {'pdf_overseas_races': star}}
    a = foreign_shadow.assess(h, 120, {}, '2026-12-13')
    assert a['performance_rating'] == 116
    assert a['components']['performance_rating'] == a['components']['rating'] == foreign_shadow.rating_score(116, 120)
    assert '116 →' in tags._foreign_tag(dict(h, horse_code='M901'))[0]['why']


def test_no_performance_and_same_class_preserves_old_score():
    h = {'foreign_assessment': {'international_rating': 110}, '_data': {'pdf_overseas_races': [
        {'date': '2024-02-01', 'rank': '1/12', 'class_level': 'G1'},
        {'date': '2024-01-01', 'rank': '3/10', 'class_level': 'G1'}]}}
    a = foreign_shadow.assess(h, 120, {}, '2025-01-01')
    assert a['components']['performance_rating'] is None
    assert a['score'] == (64 + (100 + 75 / 2) / 1.5) / 2


def test_formsheet_unusual_rating_tokens_still_parse():
    from hkjc_racing_engine import foreign_shadow as fs
    text = ("3 測試馬 (L999) 120磅\n"
            "1/9 01/01/26 — G2 某賽 英雅士谷 1600\n"
            "2/9 01/02/26 110g1 某賽 英雅士谷 1600\n")
    rows = fs.formsheet_rows(text, 3, '測試馬', '2026-12-13')
    assert [(r['class_level'], r['performance_rating']) for r in rows] == [('G1', 110), ('G2', None)]


def test_partial_pdf_rows_merge_with_facts_rows(tmp_path):
    from hkjc_racing_engine import foreign_shadow as fs
    (tmp_path / '12-13 全日出賽馬匹資料 (PDF).md').write_text(
        "3 測試馬 (L999) 120磅\n1/9 01/02/26 110 G1 某賽 英雅士谷 1600\n", encoding='utf-8')
    horse = {'horse_name': '測試馬', 'horse_code': 'L999', 'tags': {'is_foreign': True},
             'foreign_assessment': {'international_rating': 110, 'import_category': 'VIS'},
             '_data': {'pdf_overseas_races': [{'date': '01/02/2026', 'rank': '5/9'},
                                              {'date': '01/01/2026', 'rank': '2/9'}]}}
    fs.apply({'3': horse}, '2026-12-13', history_path=tmp_path / 'none.csv', meeting_dir=tmp_path)
    info = horse['foreign_assessment']
    assert info['overseas_classes'] == ['G1', None]  # Facts 行冇級別欄
    assert info['performance_rating'] == 110


def test_formsheet_details_and_stats_ignore_odds():
    text = '''1 旋律套曲 韋嘉 宋文赫 (6) 126 磅
本會賽績 : - 右轉跑道 : 11 (3-1-4-2-1)
同程 : 10 (1-3-3-3-0) 好地 : 10 (3-2-3-2-0)
一級賽 : 7 (1-1-1-3-1) 久休復出 : 5 (2-1-1-1-0)
3/7 25/4/25 113 G3 哥頓李察錦標 英沙丘園 1990 右 好 128馬昆 6 27.64 25.08 25.082.11.22 - 5 5 3 31.3 4/1我愛惜
2/8 19/8/26 125 G1 國際錦標 英約克 2051 左 好 134宋文赫 4 24.98 24.08 25.512.08.44 - 4 2 2 2頭 14/1重大事項
4/6 17/10/26 120 G1 英國冠軍錦標 英雅士谷 1993 右 好 133宋文赫 1 - - - 2.04.22 - - - - 46 12/1監察官
13/12/26 G1 浪琴香港盃 港沙田 2000 右 126宋文赫 6
'''
    rows = foreign_shadow.formsheet_rows(text, 1, '旋律套曲', '2026-12-13')
    assert len(rows) == 3
    assert rows[1]['beaten_lengths'] == 0.2
    assert rows[2]['venue'] == '英沙丘園'
    assert (rows[2]['finish_position'], rows[2]['runners'], rows[2]['distance'], rows[2]['direction'], rows[2]['going'], rows[2]['weight'], rows[2]['draw']) == (3, 7, 1990, '右', '好', 128, 6)
    assert rows[2]['final_section_position'] == 3 and rows[2]['beaten_lengths'] == 1.3
    assert rows[0]['final_section_position'] is None and rows[0]['beaten_lengths'] == 6
    assert all('odds' not in row for row in rows)
    stats = foreign_shadow.formsheet_stats(text, 1, '旋律套曲')
    assert stats['同程'] == {'starts': 10, 'finishes': [1, 3, 3, 3, 0]}
    assert stats['久休復出']['starts'] == 5


MELODY_PDF = """1 旋律套曲 韋嘉 宋文赫 (6) 126 磅
出道至今 : 16 (4-3-4-4-1) 泥/膠地 : - 好地 : 10 (3-2-3-2-0)
2026 : 5 (1-1-0-3-0) 同程 : 10 (1-3-3-3-0) 黏地 : -
名次 日期 表現評分 級別 賽事名稱 馬場 途程/跑道/場地 負磅 騎師 檔位 賽事分段時間 頭馬時間馬匹末段 分段名次 勝負距離 賠率 冠軍/亞軍
1/7 24/5/26 124 G1 達德素金盃 愛卻拉 2100 右 好 131宋文赫 7 24.36 24.23 23.342.06.80 - 2 1 1 12 13/2名樂隊
2/8 19/8/26 125 G1 國際錦標 英約克 2051 左 好 134宋文赫 4 24.98 24.08 25.512.08.44 - 4 2 2 2頭 14/1重大事項
4/8 12/9/26 115 G1 愛爾蘭冠軍錦標 愛李奧柏 2000 左 好 135宋文赫 8 24.40 24.28 24.382.02.53 - 4 5 4 42 9/2熱似驕陽
4/6 17/10/26 120 G1 英國冠軍錦標 英雅士谷 1993 右 好 133宋文赫 1 - - - 2.04.22 - - - - 46 12/1監察官
13/12/26 G1 浪琴香港盃 港沙田 2000 右 126宋文赫 6
2 星羅圖 (CP) 葛威法 杜俊誠 (10) 126 磅
"""


def test_formsheet_parses_sections_margins_and_stats():
    rows = foreign_shadow.formsheet_rows(MELODY_PDF, '1', '旋律套曲', '2026-12-13')
    assert [r['date'] for r in rows] == ['2026-10-17', '2026-09-12', '2026-08-19', '2026-05-24']
    york = rows[2]
    assert york['distance'] == 2051 and york['final_section_position'] == 2 and york['runners'] == 8
    assert york['beaten_lengths'] < 0.5
    assert rows[1]['beaten_lengths'] == 2.0 and rows[0]['beaten_lengths'] == 6.0
    assert rows[3]['beaten_lengths'] == 0.0
    stats = foreign_shadow.formsheet_stats(MELODY_PDF, '1', '旋律套曲')
    assert stats['同程'] == {'starts': 10, 'finishes': [1, 3, 3, 3, 0]}


def test_dimension_scores_use_class_and_overseas_form():
    rows = foreign_shadow.formsheet_rows(MELODY_PDF, '1', '旋律套曲', '2026-12-13')
    stats = foreign_shadow.formsheet_stats(MELODY_PDF, '1', '旋律套曲')
    dims = foreign_shadow.dimension_scores(rows, stats, 2000, None, 125, 125)
    assert set(dims) == {'stability', 'form_line', 'distance_fit'}   # 段速：分段名次係走位唔係速度 → 中性
    assert 85 <= dims['form_line'][0] <= 96          # 全部 G1、多數輸 5 個馬位以內
    assert dims['distance_fit'][0] == 66.0           # ±200 米逐仗 4 仗 2 次前三（唔用冇日期截點嘅統計行）
    weaker = [dict(r, class_level='其他') for r in rows]
    assert foreign_shadow.dimension_scores(weaker, {}, 2000)['form_line'][0] < dims['form_line'][0]
    assert foreign_shadow.dimension_scores(rows[:1], {}, 2000) == {}   # 一仗唔夠，保持中性


def test_real_formsheet_last_horses_stop_at_race_boundary():
    from pathlib import Path
    text = (Path(__file__).parent / 'fixtures/foreign_20261213_boundaries.txt').read_text()
    for number, name, expected in [('9', '風仙美韻', 10), ('13', '劇唱一姐', 10)]:
        rows = foreign_shadow.formsheet_rows(text, number, name, '2026-12-13')
        assert len(rows) == expected


def test_formsheet_stops_at_next_race_title_without_footer():
    text = "1 測試 馬房 騎師 (1) 126 磅\n3/10 1/1/25 100 G2海外賽\n## --- PAGE 2 ---\n第八場 RACE 8\n1/8 3/1/25 110 G1 海外賽\n"
    assert len(foreign_shadow.formsheet_rows(text, 1, '測試', '2025-12-01')) == 1


def test_formsheet_preserves_continuation_on_same_race_page():
    text = "第五場 RACE 5\n1 測試 馬房 騎師 (1) 126 磅\n3/10 1/1/25 100 G2海外賽\n## --- PAGE 2 ---\n第五場 RACE 5\n2/8 3/1/25 110 G1 海外賽\n第六場 RACE 6\n1/8 4/1/25 110 G1 海外賽\n"
    assert len(foreign_shadow.formsheet_rows(text, 1, '測試', '2025-12-01')) == 2


def test_formsheet_two_section_wind_fairy_10_runs_exact_margins():
    """12-13 PDF 風仙美韻 10 仗（含 28/12/25 平頭馬嗰仗，兩段走位格式）逐仗名次／馬位 = PDF 原文，並核劇唱一姐三段格式。"""
    text = (Path(__file__).parent / 'fixtures/foreign_20261213_boundaries.txt').read_text(encoding='utf-8')
    rows = foreign_shadow.formsheet_rows(text, '9', '風仙美韻', '2026-12-13')
    assert len(rows) == 10
    expected = [
        ('2026-09-27', 3, 16, 3, 0.25),   # 3頸
        ('2026-08-23', 1, 16, 2, 0.0),    # 11.3（勝出）
        ('2026-07-05', 6, 13, 2, 3.8),    # 63.8
        ('2026-04-26', 1, 16, 2, 0.0),    # 1頸（勝出）
        ('2026-03-29', 1, 15, 1, 0.0),    # 10.5（勝出）
        ('2025-12-28', 3, 10, 1, 1.0),    # 3/10(平頭)28/12/25，31 = 輸 1 個馬位
        ('2025-11-23', 9, 16, 5, 3.3),    # 93.3
        ('2025-09-06', 1, 16, 6, 0.0),    # 1頸（勝出）
        ('2025-08-02', 1, 7, 3, 0.0),     # 11.3（勝出）
        ('2025-07-06', 5, 12, 12, 5.5),   # 55.5
    ]
    actual = [
        (r['date'], r['finish_position'], r['runners'], r['final_section_position'], r['beaten_lengths'])
        for r in rows
    ]
    assert actual == expected
    assert all(r['sectional_positions'][0] is None for r in rows)

    # 三段走位（劇唱一姐 10 仗）亦全部精準解析
    minnie = foreign_shadow.formsheet_rows(text, '13', '劇唱一姐', '2026-12-13')
    assert len(minnie) == 10
    assert [r['beaten_lengths'] for r in minnie] == [5.8, 0.0, 4.5, 2.5, 18.0, 4.0, 9.0, 0.0, 4.8, 0.2]


def test_pre_race_rows_single_cutoff_rejects_missing_same_day_future():
    rows = [
        {'date': '2026-12-12', 'rank': '2/10'},
        {'date': '12/12/2026', 'rank': '3/10'},
        {'date': '2026-12-13', 'rank': '1/10'},
        {'date': '2026-12-14', 'rank': '1/10'},
        {'date': '', 'rank': '1/10'},
        {'date': '-', 'rank': '1/10'},
        {'rank': '1/10'},
    ]
    kept = foreign_shadow.pre_race_rows(rows, '2026-12-13')
    assert kept == rows[:2]
    assert foreign_shadow.pre_race_rows(rows, None) == []
    assert foreign_shadow.pre_race_rows(rows, '') == []


def test_formsheet_unrecognized_margin_never_reads_odds():
    """兩段／三段走位：勝負距離只認緊貼名次嘅 margin token；行尾任何數字（含 `- 6 5 4 41.0`）一律唔讀。"""
    tpl = (
        "1 測試馬 馬房 騎師 (1) 122 磅\n"
        "4/16 23/11/25 - - 三捷馬賽 日京都 1200 右 好快 121武豊 7 23.20 22.20 22.601.08.00 {tail}\n"
    )
    for tail_41, tail_49, expected_bl in [
        ("33.60 - 6 5 42 41冠軍馬", "33.60 - 6 5 42 49冠軍馬", 2.0),
        ("33.60 - 6 5 4 41冠軍馬", "33.60 - 6 5 4 49冠軍馬", None),
        ("33.60 - 6 5 - 41冠軍馬", "33.60 - 6 5 - 49冠軍馬", None),
        ("33.60 - 6 5 41.0", "33.60 - 6 5 49.0", None),
        ("- 6 5 42 41冠軍馬", "- 6 5 42 49冠軍馬", 2.0),
        ("- 6 5 4 41 冠軍馬", "- 6 5 4 49 冠軍馬", None),
        ("- 6 5 4 41.0 冠軍馬", "- 6 5 4 49.0 冠軍馬", None),
        ("- 6 5 4 41", "- 6 5 4 49", None),
        ("- 6 5 4 41.0", "- 6 5 4 49.0", None),
        ("- 6 5 41.0", "- 6 5 49.0", None),
        ("- 5 6 5 - 41冠軍馬", "- 5 6 5 - 49冠軍馬", None),
        ("- 5 6 5 4 41.0", "- 5 6 5 4 49.0", None),
        # Astra r3：缺勝負距離欄、賠率後面跟冠軍馬名
        ("33.60 - 6 5 41.0 冠軍馬", "33.60 - 6 5 49.0 冠軍馬", None),
        ("- 6 5 41.0 冠軍馬", "- 6 5 49.0 冠軍馬", None),
    ]:
        r41 = foreign_shadow.formsheet_rows(tpl.format(tail=tail_41), 1, '測試馬', '2026-12-13')
        r49 = foreign_shadow.formsheet_rows(tpl.format(tail=tail_49), 1, '測試馬', '2026-12-13')
        assert len(r41) == 1 and len(r49) == 1
        assert r41[0].get('beaten_lengths') == expected_bl
        assert r49[0].get('beaten_lengths') == expected_bl


def test_formsheet_random_trailing_odds_property_invariance():
    """Property test：隨機改行尾賠率數字（整數／小數／分數／帶冠軍名），解析同維度分全部不變。"""
    import random

    rng = random.Random(20261214)
    odds_pool = ['41.0', '49.0', '41', '49', '4.5', '49.5', '41/2', '4/1', 'EvensF']
    for _ in range(30):
        whole = rng.randint(1, 250)
        frac = rng.randint(0, 9)
        kind = rng.choice(('int', 'dec', 'frac', 'dec_name', 'int_name'))
        if kind == 'int':
            odds_pool.append(str(whole))
        elif kind == 'dec':
            odds_pool.append(f'{whole}.{frac}')
        elif kind == 'frac':
            odds_pool.append(f'{whole}/{rng.randint(1, 9)}')
        elif kind == 'dec_name':
            odds_pool.append(f'{whole}.{frac}冠軍馬')
        else:
            odds_pool.append(f'{whole}冠軍馬')

    pdf_tpl = (
        "1 測試馬 馬房 騎師 (1) 122 磅\n"
        "4/16 23/11/25 105 G2 測試賽 日京都 1200 右 好快 121武豊 7 23.20 22.20 22.601.08.00 {t1}\n"
        "4/16 23/10/25 104 G2 測試賽 日京都 1200 右 好快 121武豊 7 23.20 22.20 22.601.08.00 {t2}\n"
    )
    tail_pairs = [
        ("33.60 - 6 5 42 {odds}", "33.60 - 6 5 4 {odds}"),
        ("- 6 5 42 {odds}", "- 6 5 4 {odds}"),
        ("- 6 5 4 {odds} 冠軍馬", "- 6 5 {odds}"),
        ("- 5 6 5 42 {odds}", "- 5 6 5 4 {odds}"),
        ("- 5 6 5 - {odds}", "33.60 - 6 5 - {odds}"),
    ]
    for t1_tpl, t2_tpl in tail_pairs:
        base_rows = foreign_shadow.formsheet_rows(
            pdf_tpl.format(t1=t1_tpl.format(odds=odds_pool[0]), t2=t2_tpl.format(odds=odds_pool[0])),
            1, '測試馬', '2026-12-13',
        )
        base_sig = [(r.get('beaten_lengths'), r.get('sectional_positions'), r.get('final_section_position')) for r in base_rows]
        base_dims = foreign_shadow.dimension_scores(base_rows, {}, 1200, None, 105, 115)
        for odds in odds_pool[1:]:
            cur_rows = foreign_shadow.formsheet_rows(
                pdf_tpl.format(t1=t1_tpl.format(odds=odds), t2=t2_tpl.format(odds=odds)),
                1, '測試馬', '2026-12-13',
            )
            cur_sig = [(r.get('beaten_lengths'), r.get('sectional_positions'), r.get('final_section_position')) for r in cur_rows]
            assert cur_sig == base_sig, f"odds={odds} changed parsed tail for ({t1_tpl}, {t2_tpl})"
            assert foreign_shadow.dimension_scores(cur_rows, {}, 1200, None, 105, 115) == base_dims


def test_margin_requires_true_odds_column_not_ascii_name():
    """Astra r4：賠率欄只認數字／Evens＋熱門標記＋中文馬名；英文字（Evensong 等）唔算，勝負距離當冇。"""
    import random
    tpl = (
        "1 測試馬 馬房 騎師 (1) 122 磅\n"
        "4/16 23/11/25 - - 三捷馬賽 日京都 1200 右 好快 121武豊 7 23.20 22.20 22.601.08.00 {tail}\n"
    )
    rng = random.Random(7)
    for word in ["Evensong", "Evenstar", "Fast", "Odds", "X", "Mon"] + ["".join(rng.choice("abcdefghij") for _ in range(6)) for _ in range(20)]:
        for odds in ("41.0", "49.0", "7"):
            for tail in (f"33.60 - 6 5 {odds} {word}", f"- 6 5 {odds} {word}"):
                rows = foreign_shadow.formsheet_rows(tpl.format(tail=tail), 1, '測試馬', '2026-12-13')
                assert len(rows) == 1 and rows[0].get('beaten_lengths') is None, (tail, rows)
    # 真格式仍然讀到：margin 後面係賠率（可連中文馬名／熱門標記）
    for tail, bl in (("- 6 5 42 41冠軍馬", 2.0), ("- 6 5 42 EvensF冠軍馬", 2.0), ("- 6 5 42 5JF", 2.0), ("- 6 5 42 2.7FMon", 2.0)):
        rows = foreign_shadow.formsheet_rows(tpl.format(tail=tail), 1, '測試馬', '2026-12-13')
        assert rows[0].get('beaten_lengths') == bl, tail
