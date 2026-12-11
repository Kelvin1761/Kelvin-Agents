from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[3]
SCRIPTS_DIR = ROOT / ".agents" / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import hkjc_profile_scraper as form_lines


class PointInTimeFormLineTests(unittest.TestCase):
    def test_archive_cutoff_excludes_target_and_opponent_future_results(self) -> None:
        target_entries = [
            {
                "race_link": (
                    "https://racing.hkjc.com/racing/information/English/"
                    "Racing/LocalResults.aspx?RaceDate=2026/07/20&Racecourse=HV&RaceNo=1"
                ),
                "placing": 2,
                "date": "20/07/26",
            },
            {
                "race_link": (
                    "https://racing.hkjc.com/racing/information/English/"
                    "Racing/LocalResults.aspx?RaceDate=2026/06/10&Racecourse=HV&RaceNo=2"
                ),
                "placing": 2,
                "date": "10/06/26",
            },
        ]
        result_rows = [
            {
                "placing": 1,
                "horse_name": "對手甲",
                "horse_id": "HK_2024_X001",
            }
        ]
        opponent_profile = {
            "entries": [
                {"race_date_full": "2026/07/22", "placing": 1, "class_grade": "3"},
                {"race_date_full": "2026/07/10", "placing": 2, "class_grade": "4"},
                {"race_date_full": "2026/06/01", "placing": 1, "class_grade": "4"},
            ]
        }

        with (
            patch.object(form_lines, "scrape_race_result", return_value=result_rows) as result_mock,
            patch.object(form_lines, "scrape_horse_profile", return_value=opponent_profile),
            patch.object(form_lines.time, "sleep"),
        ):
            output = form_lines.compute_form_lines(
                target_entries,
                max_races=5,
                rate_limit=0,
                as_of_date="2026-07-15",
            )

        self.assertEqual(result_mock.call_count, 1)
        self.assertEqual(len(output["queries"]), 1)
        self.assertEqual(output["queries"][0]["race_date"], "2026/06/10")
        joined = "\n".join(output["table_lines"])
        self.assertIn("出 1 次: 0 勝", joined)
        self.assertNotIn("出 2 次", joined)

    def test_invalid_cutoff_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            form_lines.compute_form_lines([], as_of_date="15-Jul-2026")


if __name__ == "__main__":
    unittest.main()


def test_margin_full_extraction_logic_engine_chain():
    root = ROOT / '.agents' / 'skills' / 'hkjc_racing'
    sys.path.insert(0, str(root / 'hkjc_wong_choi' / 'scripts'))
    from create_hkjc_logic_skeleton import parse_formline_table
    from hkjc_racing_engine.engine_core import RacingEngine

    cases = [(1, '---', 0, True), (1, '平頭馬', 0, True),
             (6, 'DH', 0, True), (6, '', None, False),
             (6, '多個馬位', None, False), (6, '5.75', 5.75, False)]
    for placing, raw, expected, competitive in cases:
        entry = {'race_link': 'https://example.org/?RaceDate=2026/06/10&Racecourse=HV&RaceNo=2',
                 'placing': placing, 'date': '10/06/26', 'margin_raw': raw,
                 'margin_numeric': form_lines.parse_margin_cn(raw)}
        opponent = {'placing': 2 if placing == 1 else 1, 'horse_name': '對手', 'horse_id': ''}
        with patch.object(form_lines, 'scrape_race_result', return_value=[opponent]):
            result = form_lines.compute_form_lines([entry], rate_limit=0)
        block = '\n'.join(['🔗 **賽績線:**', '| # | 日期 | 賽事 | 我嘅名次 | 對手 | 後續比賽Class | 對手後續成績 | 強度評估 |',
                           '|---|---|---|---|---|---|---|---|', *result['table_lines']])
        rows = parse_formline_table(block)
        assert rows, (raw, block)
        op = RacingEngine({'_data': {'formline_table': rows}}, {})._formline_summary()['opponents'][0]
        assert op['my_margin'] == expected, raw
        assert op['competitive'] is competitive, raw
        if raw == '多個馬位':
            assert rows[0]['my_finish'] == '6 (-多個馬位)'


def test_unknown_margins_do_not_cause_cap_or_false_claim():
    from hkjc_racing_engine.engine_core import RacingEngine
    def score(finishes):
        rows = [{'my_finish': finish, 'opponents': '[1] 對手'} for finish in finishes]
        return RacingEngine({'_data': {'formline_strength': '強', 'formline_table': rows}}, {})._formline_strength_score()
    unknown = score(['6', '6 (-多個馬位)'])
    assert unknown[0] > 60
    assert '每仗' not in unknown[1]
    mixed = score(['6', '6 (-5.75)'])
    assert mixed[0] == 60
    assert '每仗' not in mixed[1]


def test_failed_lookup_placeholder_is_not_a_close_run():
    """Sol PR-B r3：查唔到賽果嘅頭馬佔位行唔可以令封頂失效（60→78）。"""
    from hkjc_racing_engine.engine_core import RacingEngine
    rows = [{'my_finish': '1', 'opponents': '賽果查詢失敗'},
            {'my_finish': '6 (-5.75)', 'opponents': '[1] 對手'}]
    engine = RacingEngine({'_data': {'formline_strength': '強', 'formline_table': rows}}, {})
    placeholder = engine._formline_summary()['opponents'][0]
    assert placeholder['my_margin'] is None and placeholder['competitive'] is False
    assert engine._formline_strength_score()[0] == 60
