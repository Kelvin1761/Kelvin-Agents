import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from hkjc_formline_dedupe import dedupe_opponents, strength_rating


def test_latest_and_distinct_names_without_ids():
    rows = [dict(date='01/01/23', opponents='[1] 甲 (頭馬)', strength='✅ 強組'),
            dict(date='10/01/23', opponents='[2] 甲 (亞軍)', strength='❌ 弱組'),
            dict(date='05/01/23', opponents='[3] 乙 (季軍)', strength='✅ 強組')]
    kept = dedupe_opponents(rows)
    assert kept == rows[1:]
    assert strength_rating(kept) == ('✅ 強', '1/2')


def test_id_matches_even_if_name_changes_and_unknown_is_preserved():
    rows = [dict(date='01/01/23', horse_id='A', horse_name='甲'),
            dict(date='02/01/23', horse_id='A', horse_name='新甲'),
            dict(date='03/01/23', horse_id='B', horse_name='乙'),
            dict(date='04/01/23', opponents='未知')]
    assert dedupe_opponents(rows) == rows[1:]


def test_scraper_deduplicates_even_when_entries_are_not_sorted(monkeypatch):
    import hkjc_profile_scraper as scraper
    entries = [dict(date='01/01/23', placing=2, race_link='?RaceDate=2023/01/01&Racecourse=ST&RaceNo=1'),
               dict(date='10/01/23', placing=2, race_link='?RaceDate=2023/01/10&Racecourse=ST&RaceNo=1')]
    monkeypatch.setattr(scraper, 'scrape_race_result', lambda _: [dict(placing=1, horse_name='甲', horse_id='A')])
    monkeypatch.setattr(scraper, 'scrape_horse_profile', lambda _: {'entries': [dict(race_date_full='2023/01/05', placing=1, class_grade='4')]})
    monkeypatch.setattr(scraper.time, 'sleep', lambda _: None)
    result = scraper.compute_form_lines(entries, rate_limit=0)
    assert len(result['table_lines']) == 1
    assert '2023/01/10' in result['table_lines'][0]
    assert result['stats'] == 'N/A'


def test_blank_names_remain_distinct():
    rows = [dict(date='01/01/23', opponents=''), dict(date='02/01/23', opponents='')]
    assert dedupe_opponents(rows) == rows


def test_scraper_facts_roundtrip(monkeypatch):
    import hkjc_profile_scraper as scraper
    import importlib.util
    root = Path(__file__).resolve().parents[3]
    path = root / '.agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts/hkjc_auto_orchestrator.py'
    sys.path.insert(0, str(path.parent))
    import hkjc_auto_orchestrator as orch
    entries = [dict(date='wrong', placing=2, race_link='?RaceDate=2023/01/01&Racecourse=ST&RaceNo=1')]
    monkeypatch.setattr(scraper, 'scrape_race_result', lambda _: [dict(placing=1, horse_name='甲', horse_id='A'), dict(placing=3, horse_name='甲', horse_id='B')])
    monkeypatch.setattr(scraper, 'scrape_horse_profile', lambda _: {'entries': [dict(race_date_full='2023/01/05', placing=1, class_grade='4')]})
    monkeypatch.setattr(scraper.time, 'sleep', lambda _: None)
    result = scraper.compute_form_lines(entries, rate_limit=0, as_of_date='2023-01-20')
    table = '\n'.join(['🔗 **賽績線:**', '| # | 日期 | 賽事 | 我嘅名次 | 對手 | 後續比賽Class | 對手後續成績 | 強度評估 |', '|---|---|---|---|---|---|---|---|'] + result['table_lines'])
    rows = dedupe_opponents(orch._parse_formline_rows(table))
    assert len(rows) == 2 and all(row['date'] == '2023/01/01' for row in rows)
    assert strength_rating(rows) == (result['rating'], result['stats'])
    assert orch._build_formline_opponent_summary(rows, orch._class_rank('第四班'))['formline_same_win_count'] == 2
