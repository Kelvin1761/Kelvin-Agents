"""獨立審計第 6–9 項嘅重現測試（2026-12-26）。

6. 非標準賽果（`Finished -3/7`）冇輸距，速度模型當咗 0 輸距 = 同頭馬同時間。
7. `RE_RUN` 嘅 `.*?Jockey` 跨入下一仗，兩仗拼成一仗。
8. `Soft 5`／`Soft5` 兩種寫法各自令唔同欄位消失。
9. 截短騎練名撞名，第二個 ID 被 `setdefault` 食咗，全名錯配第一個人。
"""
from pathlib import Path
import re
import sys
import unittest

ROOT = next(p for p in Path(__file__).resolve().parents if (p / 'AGENTS.md').exists())
sys.path[:0] = [str(ROOT / '.agents/scripts'), str(ROOT / '.agents/skills/au_racing'),
                str(ROOT / '.agents/skills/au_racing/au_wong_choi_auto/scripts')]

from claw_sportsbet_form import (_going_family, _match_person, _parse_flat_runs,  # noqa: E402
                                 _race_is_post_race_page, parse_people, parse_race,
                                 parse_runner_blocks, pit_runner_stats, run_line, to_text)
from inject_fact_anchors import parse_formguide_for_horse  # noqa: E402
from au_racing_engine.engine_core import _parse_formguide_entries  # noqa: E402
from au_racing_engine import winning_time_speed as W  # noqa: E402

# 同 test_history_source_integrity.py 嘅 Inverell 樣本一樣
INVERELL = ("First Start Inverell ( Heavy ) 22/11/2025 Race 2 1050m MDN "
            "Finished -3/7 0.00L $1,425 (of $16,000), Jockey Ben Looker, "
            "Barrier 7, Weight 58.0kg 7.50 In running 800m 7th, 400m 5th "
            "1st Kool Bruce (S Lisnyy 57.0kg) Winning Time 1:02.400 "
            "2nd Version (G Geran 57.0kg) 0.39L 3rd Acira (L Small 56.0kg) 2.35L")


class NonStandardResultSpeedTest(unittest.TestCase):
    """第 6 項。"""

    STANDARDS = ({("Inverell", 1050): 62.0, ("T", 1200): 70.0}, {}, 100)

    def inverell_line(self):
        runs = parse_race(INVERELL)["runs"]
        self.assertEqual(len(runs), 1)
        line, _ = run_line(runs[0])
        self.assertIn("ResultStatus:NON_STANDARD", line)
        self.assertNotIn("margin:", line)
        self.assertIn("WinningTime:1:02.400", line)
        return line

    @staticmethod
    def valid(n):
        return [f"T R{d} 2025-10-{d:02d} 1200m cond:Good4 $20000 margin:{m}L finish:5/10 WinningTime:1:10.00"
                for d, m in zip(range(1, n + 1), (5, 6, 7))]

    def test_non_standard_run_is_not_a_dead_heat_with_the_winner(self):
        ns = self.inverell_line()
        with_ns = W.runner_speed_best3("\n".join(self.valid(3) + [ns]), self.STANDARDS, "2026-10-12")
        without = W.runner_speed_best3("\n".join(self.valid(3)), self.STANDARDS, "2026-10-12")
        self.assertIsNotNone(without)
        self.assertAlmostEqual(with_ns, without, places=9)

    def test_non_standard_run_does_not_count_towards_the_three_run_minimum(self):
        ns = self.inverell_line()
        # 審計重現：兩仗有效 + 一仗非標準，以前夠 3 仗出到速度分
        self.assertIsNone(W.runner_speed_best3("\n".join(self.valid(2) + [ns]), self.STANDARDS, "2026-10-12"))

    def test_race_level_winning_time_still_feeds_the_reference_table(self):
        # 頭馬時間係場級資料，冇錯；只係本駒時間計唔到。
        run = W.parse_run(self.inverell_line())
        self.assertIsNotNone(run)
        self.assertAlmostEqual(run["winning_time"], 62.4)


class RunRegexDoesNotSpanTwoRunsTest(unittest.TestCase):
    """第 7 項。"""

    FIRST = ("Randwick ( Good 4 ) 01/03/2026 Race 3 1200m BM72 "
             "Finished 6/10 3.20L $2,000 (of $50,000), Jockey Alan Rider, Barrier 4, Weight N/A ")
    SECOND = ("Flemington ( Good 4 ) 15/03/2026 Race 5 1600m BM78 "
              "Finished 2/12 0.50L $10,000 (of $100,000), Jockey Bea Rider, Barrier 2, Weight 55.0kg 4.50 "
              "In running Settled 3rd, 800m 3rd, 400m 2nd Sectionals 600m 36.3s "
              "1st Winner One (C Jockey 57.0kg) Winning Time 1:36.80")

    EXPECTED_SECOND = {'pos': '2', 'field': '12', 'margin': '0.50', 'margin_without_field': None,
                    'jockey': 'Bea Rider', 'barrier': '2', 'weight': '55.0', 'sp': '4.50',
                    'header': {'track': 'Flemington', 'going': 'Good 4', 'date': '15/03/2026',
                               'race': '5', 'dist': '1600',
                               'cls': 'BM78 '},
                    'is_trial': False, 'prize': '100,000', 'p1200': None, 'p800': '3rd',
                    'p400': '2nd', 'settled': '3rd', 'l600': '36.3', 'winning_time': '1:36.80',
                    'opponents': [{'ord': '1st', 'name': 'Winner One', 'jockey': 'C Jockey', 'wt': '57.0', 'mgn': None}]}

    def test_first_run_without_weight_is_not_merged_with_the_next(self):
        runs = _parse_flat_runs(self.FIRST + self.SECOND)
        for run in runs:
            hdr = run["header"] or {}
            if hdr.get("dist") == "1200" or run["pos"] == "6":
                self.assertNotEqual(run["jockey"], "Bea Rider")
                self.assertNotEqual(run["weight"], "55.0")
                self.assertNotEqual(run["winning_time"], "1:36.80")
                self.assertIsNone(run["l600"])
        flem = [r for r in runs if (r["header"] or {}).get("dist") == "1600"]
        self.assertEqual(len(flem), 1)
        self.assertEqual(flem[0]["header"]["track"], "Flemington")
        self.assertEqual(flem[0]["header"]["date"], "15/03/2026")
        self.assertEqual((flem[0]["pos"], flem[0]["field"]), ("2", "12"))
        self.assertEqual((flem[0]["jockey"], flem[0]["weight"]), ("Bea Rider", "55.0"))
        self.assertEqual((flem[0]["winning_time"], flem[0]["l600"]), ("1:36.80", "36.3"))
        # 第一仗缺負磅格式，寧可唔出，唔好拼：
        self.assertEqual(len(runs), 1)

    def test_two_complete_runs_still_parse_as_two(self):
        runs = _parse_flat_runs(self.FIRST.replace("Weight N/A", "Weight 57.0kg") + self.SECOND)
        self.assertEqual([r["header"]["track"] for r in runs], ["Randwick", "Flemington"])
        self.assertEqual([r["jockey"] for r in runs], ["Alan Rider", "Bea Rider"])
        self.assertIsNone(runs[0]["winning_time"])

    def test_unmatched_middle_run_does_not_contaminate_previous_run(self):
        first = self.FIRST.replace("Weight N/A", "Weight 57.0kg")
        middle = self.SECOND.replace("Weight 55.0kg", "Weight N/A")
        third = self.SECOND.replace("Flemington", "Caulfield")
        runs = _parse_flat_runs(" ".join(to_text(f"<div>{s}</div>") for s in (first, middle, third)))
        self.assertEqual([r["header"]["track"] for r in runs], ["Randwick", "Caulfield"])
        self.assertIsNone(runs[0]["winning_time"])
        self.assertIsNone(runs[0]["l600"])
        self.assertIsNone(runs[0]["p800"])

    def test_margin_suffix_is_not_part_of_next_venue(self):
        first = self.FIRST.replace("Weight N/A", "Weight 57.0kg")
        runs = _parse_flat_runs(first + "0.85L " + self.SECOND)
        self.assertEqual(runs[-1]["header"]["track"], "Flemington")

    def test_unsupported_going_never_borrows_previous_header(self):
        second = self.SECOND.replace("Good 4", "Soft-5")
        runs = _parse_flat_runs(self.FIRST + second)
        self.assertEqual(len(runs), 1)
        hdr = runs[0]["header"] or {}
        self.assertNotEqual(hdr.get("track"), "Randwick")
        self.assertNotEqual(hdr.get("date"), "01/03/2026")
        html = "\n".join(["Example Horse", "(3)", "T", self.FIRST, second, "end"])
        self.assertTrue(_race_is_post_race_page(parse_runner_blocks(html), "2026-03-15"))

    def test_unparseable_same_day_run_still_marks_post_race(self):
        html = "\n".join(["Example Horse", "(3)", "T", self.FIRST,
                          self.SECOND.replace("15/03/2026", "01/02/2026"), "end"])
        blocks = parse_runner_blocks(html)
        self.assertTrue(_race_is_post_race_page(blocks, "2026-03-01"))

    def test_unsupported_header_and_truncated_jockey_do_not_cross_runs(self):
        first = self.FIRST.split(", Jockey")[0] + ", Jockey Alan Rider "
        second = self.SECOND.replace("Good 4", "Soft (5)")
        html = "".join(f"<div>{s}</div>" for s in (first, second))
        self.assertEqual(_parse_flat_runs(" ".join(to_text(html).splitlines())), [])
        blocks = parse_runner_blocks("<div>Example Horse</div><div>(3)</div><div>T</div>" + html + "<div>end</div>")
        self.assertTrue(_race_is_post_race_page(blocks, "2026-03-15"))

    def test_truncated_previous_run_does_not_pollute_next_venue(self):
        for tail, venue in (("Jockey Alan Rider", "Flemington"),
                            ("Jockey Alan Rider, Weight kg", "Dubbo")):
            first = self.FIRST.split(", Jockey")[0] + ", " + tail
            second = self.SECOND.replace("Flemington", venue)
            html = ("<div>Example Horse</div><div>(3)</div><div>T</div>"
                    + "".join(f"<div>{s}</div>" for s in (first, second))
                    + "<div>end</div>")
            blocks = parse_runner_blocks(html)
            self.assertEqual([r["header"]["track"] for r in blocks[0]["runs"]],
                             (["Randwick", venue] if "Weight kg" in tail else [venue]))
            stats, _ = pit_runner_stats(blocks[0]["runs"], "2026-03-16", venue, 1600, "Bea Rider")
            self.assertEqual(stats["Track"], "1: 0-1-0")

    def test_multiline_html_matches_single_line_at_both_entry_points(self):
        for separator in ("</div><div>", "<br>"):
            for sectionals in (True, False):
                original = self.SECOND
                if not sectionals:
                    original = original.replace(" Sectionals 600m 36.3s", "")
                multiline = original.replace("Bea Rider", "Bea" + separator + "Rider")
                multiline = multiline.replace("Settled 3rd, 800m", "Settled 3rd," + separator + "800m")
                multiline = multiline.replace("400m 2nd Sectionals", "400m 2nd" + separator + "Sectionals")
                multiline = multiline.replace("400m 2nd 1st", "400m 2nd" + separator + "1st")
                expected = [dict(self.EXPECTED_SECOND, l600="36.3" if sectionals else None)]
                html = "<div>" + multiline + "</div>"
                self.assertEqual(parse_race(html)["runs"], expected)
                prefix = "<div>Example Horse</div><div>(3)</div><div>T</div>"
                blocks = parse_runner_blocks(prefix + html + "<div>end</div>")
                self.assertEqual(blocks[0]["runs"], expected)
                self.assertEqual(run_line(blocks[0]["runs"][0]), run_line(expected[0]))

    def test_header_boundaries_isolate_complete_previous_run(self):
        first = self.FIRST.replace("Weight N/A", "Weight 57.0kg")
        variants = (
            self.SECOND.replace("Good 4", "Good<br>4"),
            self.SECOND.replace("Good 4", "<div>Good</div><div>4</div>"),
            self.SECOND.replace("Good 4", "Soft (5)"),
            self.SECOND.replace("15/03/2026", "N/A"),
            self.SECOND.replace("15/03/2026", "15/03/26"),
            self.SECOND[self.SECOND.index("Finished"):],
        )
        for second in variants:
            with self.subTest(second=second):
                html = f"<div>{first}</div><div>{second}</div>"
                for runs in (parse_race(html)["runs"], parse_runner_blocks(
                    "<div>Example Horse</div><div>(3)</div><div>T</div>" + html + "<div>end</div>")[0]["runs"]):
                    self.assertEqual(runs[0]["header"]["track"], "Randwick")
                    for field in ("winning_time", "l600", "p800"):
                        self.assertIsNone(runs[0][field])
                    self.assertEqual(runs[0]["opponents"], [])

    def test_multiline_venue_matches_fixed_baseline_at_both_entrances(self):
        expected = {'pos': '2', 'field': '12', 'margin': '0.50', 'margin_without_field': None,
                    'jockey': 'Bea Rider', 'barrier': '2', 'weight': '55.0', 'sp': '4.50',
                    'header': {'track': 'Coffs Harbour', 'going': 'Good 4', 'date': '15/03/2026',
                               'race': '5', 'dist': '1600', 'cls': 'BM78 '},
                    'is_trial': False, 'prize': '100,000', 'p1200': None, 'p800': '3rd',
                    'p400': '2nd', 'settled': '3rd', 'l600': '36.3', 'winning_time': '1:36.80',
                    'opponents': [{'ord': '1st', 'name': 'Winner One', 'jockey': 'C Jockey', 'wt': '57.0', 'mgn': None}]}
        for separator in ("<br>", "</div><div>"):
            html = "<div>" + self.SECOND.replace("Flemington", "Coffs" + separator + "Harbour").replace("Good 4", "Good" + separator + "4") + "</div>"
            self.assertEqual(parse_race(html)["runs"], [expected])
            blocks = parse_runner_blocks("<div>Example Horse</div><div>(3)</div><div>T</div>" + html + "<div>end</div>")
            self.assertEqual(blocks[0]["runs"], [expected])
            stats, _ = pit_runner_stats(blocks[0]["runs"], "2026-03-16", "Coffs Harbour", 1600, "Bea Rider")
            self.assertEqual(stats["Track"], "1: 0-1-0")

    def test_invalid_finished_header_does_not_consume_next_run(self):
        for suffix in ("", " Finished DNF"):
            first = self.FIRST.split("Finished")[0] + suffix
            html = "".join(f"<div>{s}</div>" for s in (first, self.SECOND))
            self.assertEqual([r["header"]["track"] for r in parse_race(html)["runs"]], ["Flemington"])
            missing_date = self.SECOND.replace("15/03/2026 ", "")
            html = "".join(f"<div>{s}</div>" for s in (first, missing_date))
            self.assertEqual(parse_race(html)["runs"], [])

    def test_review_header_regressions_at_both_entry_points(self):
        prefix = "<div>Example Horse</div><div>(3)</div><div>T</div>"
        for venue in ("Coffs</div>\n<div>Harbour", "Sunshine Coast<br>Poly"):
            name = "Coffs Harbour" if venue.startswith("Coffs") else "Sunshine Coast Poly"
            html = "<div>" + self.SECOND.replace("Flemington", venue) + "</div>"
            expected = dict(self.EXPECTED_SECOND, header=dict(self.EXPECTED_SECOND["header"], track=name))
            for runs in (parse_race(html)["runs"], parse_runner_blocks(prefix + html + "<div>end</div>")[0]["runs"]):
                self.assertEqual(runs, [expected])
                stats, _ = pit_runner_stats(runs, "2026-03-16", name, 1600, "Bea Rider")
                self.assertEqual(stats["Track"], "1: 0-1-0")
        for first, second, expected in (
            (self.FIRST.split("Finished")[0] + "Finished DNF", self.SECOND.replace(" ( Good 4 )", ""), []),
            (self.FIRST.replace("Weight N/A", "Weight 57.0kg"), self.SECOND.replace("2026 Race", "2026Race"), ["Randwick", "Flemington"]),
        ):
            html = "".join(f"<div>{s}</div>" for s in (first, second))
            for runs in (parse_race(html)["runs"], parse_runner_blocks(prefix + html + "<div>end</div>")[0]["runs"]):
                self.assertEqual([r["header"]["track"] for r in runs], expected)

    def test_review_group_a_boundaries(self):
        prefix = "<div>Example Horse</div><div>(3)</div><div>T</div>"
        first = self.FIRST.replace("Weight N/A", "Weight kg")
        for separator in ("<br>", "</span><span>"):
            for venue, markup in (("Flemington", "Flemington"),
                                  ("Coffs Harbour", "Coffs<br>Harbour"),
                                  ("Sunshine Coast Poly", "Sunshine Coast<br>Poly")):
                second = self.SECOND.replace("Flemington", markup)
                html = "<div><span>" + first + separator + second + "</span></div>"
                for runs in (parse_race(html)["runs"], parse_runner_blocks(prefix + html + "<div>end</div>")[0]["runs"]):
                    self.assertEqual([r["header"]["track"] for r in runs], ["Randwick", venue])
                    self.assertEqual(runs[0]["jockey"], "Alan Rider")
                    self.assertIsNone(runs[0]["winning_time"])
        first = self.FIRST.split("Finished")[0]
        second = self.SECOND.replace("1600m", "<span>1600</span>m")
        html = "<div>" + first + "</div><div>" + second + "</div>"
        for runs in (parse_race(html)["runs"], parse_runner_blocks(prefix + html + "<div>end</div>")[0]["runs"]):
            self.assertFalse(any(r["header"]["track"] == "Randwick" for r in runs))
        blocks = parse_runner_blocks(prefix + html + "<div>end</div>")
        self.assertTrue(_race_is_post_race_page(blocks, "2026-03-15"))

    def test_review_new_header_boundaries_and_weightkg(self):
        prefix = "<div>Example Horse</div><div>(3)</div><div>T</div>"
        first = self.FIRST.split("Finished")[0]
        for second in (self.SECOND.replace("1600m", "1,600m"),
                       self.SECOND.replace("Flemington ( Good 4 )", "Randwick (Kensington) ( Good 4 )")):
            html = f"<div>{first}</div><div>{second}</div>"
            for runs in (parse_race(html)["runs"], parse_runner_blocks(prefix + html + "<div>end</div>")[0]["runs"]):
                self.assertFalse(any(r["header"]["date"] == "01/03/2026" for r in runs))
        first = self.FIRST.replace("Weight N/A", "Weightkg")
        html = f"<div>{first}</div><div>{self.SECOND}</div>"
        for runs in (parse_race(html)["runs"], parse_runner_blocks(prefix + html + "<div>end</div>")[0]["runs"]):
            self.assertEqual([r["header"]["track"] for r in runs], ["Randwick", "Flemington"])

    def test_missing_finished_never_borrows_next_race(self):
        prefix = "<div>Example Horse</div><div>(3)</div><div>T</div>"
        first = self.FIRST.split("Finished")[0]
        variants = (self.SECOND.replace("( Good 4 )", "Good 4"),
                    self.SECOND[self.SECOND.index("15/03/2026"):],
                    self.SECOND[self.SECOND.index("Race 5"):].replace("Race 5 1600m", "Race 5 - 1600m"))
        for second in variants:
            html = f"<div>{first}</div><div>{second}</div>"
            for runs in (parse_race(html)["runs"], parse_runner_blocks(prefix + html + "<div>end</div>")[0]["runs"]):
                self.assertFalse(any(r["header"]["date"] == "01/03/2026" for r in runs))

    def test_second_valid_date_stops_borrowing_without_race_marker(self):
        prefix = "<div>Example Horse</div><div>(3)</div><div>T</div>"
        first = self.FIRST.split("Finished")[0]
        for header in ("Flemington Good 4 15/03/2026Race 5 1600m",
                       "Flemington ( Good 4 ) 15/03/2026 1600m",
                       "Flemington ( Good 4 ) 15/03/2026 R5 1600m"):
            second = header + " BM78 " + "Finished" + self.SECOND.split("Finished", 1)[1]
            html = f"<div>{first}</div><div>{second}</div>"
            for _ in range(2):
                for runs in (parse_race(html)["runs"], parse_runner_blocks(prefix + html + "<div>end</div>")[0]["runs"]):
                    self.assertFalse(any(r["header"]["date"] == "01/03/2026" for r in runs))

    def test_header_scan_many_non_header_lines(self):
        import time
        html = "<div>" + "</div><div>".join(["Some words"] * 20 + ["123", self.SECOND]) + "</div>"
        start = time.monotonic()
        self.assertEqual(len(parse_race(html)["runs"]), 1)
        self.assertLess(time.monotonic() - start, 1.0)

    def test_invalid_calendar_date_does_not_mark_post_race(self):
        invalid = self.SECOND.replace("15/03/2026", "31/02/2026")
        html = ("<div>Example Horse</div><div>(3)</div><div>T</div>"
                + f"<div>{invalid}</div><div>end</div>")
        blocks = parse_runner_blocks(html)
        self.assertEqual(blocks[0]["runs"], [])
        self.assertEqual(blocks[0]["history_dates"], [])
        self.assertFalse(_race_is_post_race_page(blocks, "2026-02-25"))

    def test_valid_run_has_all_expected_fields_and_is_repeatable(self):
        html = f"<div>{self.SECOND}</div>"
        flat = " ".join(to_text(html).splitlines())
        expected = self.EXPECTED_SECOND
        self.assertEqual(_parse_flat_runs(flat), [expected])
        self.assertEqual(_parse_flat_runs(flat), [expected])


class GoingSpellingTest(unittest.TestCase):
    """第 8 項。"""

    @staticmethod
    def run_for(going):
        runs = _parse_flat_runs(
            f"Flemington ( {going} ) 20/06/2026 Race 5 1600m BM78 "
            "Finished 4/12 2.10L $1,000 (of $100,000), Jockey Bea Rider, Barrier 2, Weight 55.0kg 4.50 "
            "Winning Time 1:36.80")
        assert len(runs) == 1, runs
        return runs[0]

    def test_both_spellings_survive_facts_and_engine_parsing(self):
        for going in ("Soft 5", "Soft5", "Good 4", "Heavy 9"):
            with self.subTest(going=going):
                line, _ = run_line(self.run_for(going))
                self.assertIn(f"cond:{going.replace(' ', '')} $100000", line)
                text = "[2] Platinum Card (3)\n" + line + "\n1-Winner One (57kg)"
                self.assertEqual(len(parse_formguide_for_horse(text, 2, "Platinum Card", [4],
                                                               as_of="2026-10-12")), 1)
                self.assertEqual(len(_parse_formguide_entries(text, "Platinum Card")), 1)

    def test_both_spellings_get_a_going_family(self):
        for going, family in (("Soft 5", "Soft"), ("Soft5", "Soft"), ("Good4", "Good"),
                              ("Heavy 9", "Heavy"), ("Heavy9", "Heavy"), ("", "")):
            with self.subTest(going=going):
                self.assertEqual(_going_family({"header": {"going": going, "track": "Flemington"}}), family)

    def test_historical_going_record_counts_unspaced_grade(self):
        stats, _ = pit_runner_stats([self.run_for("Soft5")], "2026-10-12", "Flemington", 1600, "Bea Rider")
        self.assertEqual(stats["Soft"], "1: 0-0-0")


class TruncatedPeopleCollisionTest(unittest.TestCase):
    """第 9 項。"""

    HTML = ('<a href="/Trainer/101/">William &amp; Jane...</a>'
            '<a href="/Trainer/102/">William &amp; Jane...</a>'
            '<a href="/Trainer/724/">Ciaron Maher</a>'
            '<a href="/Trainer/724/">Ciaron Maher</a>')

    def test_colliding_truncated_names_match_nobody(self):
        people = parse_people(self.HTML)
        self.assertIsNone(_match_person(people, "Trainer", "William & Jane Smithers"))
        self.assertIsNone(_match_person(people, "Trainer", "William & Jane Brown"))
        self.assertIsNone(_match_person(people, "Trainer", "William & Jane"))

    def test_same_person_linked_twice_still_matches(self):
        self.assertEqual(_match_person(parse_people(self.HTML), "Trainer", "Ciaron Maher"), "724")


if __name__ == "__main__":
    unittest.main()

class BlankTrialFieldsTest(unittest.TestCase):
    def test_blank_jockey_retains_trial_without_borrowing(self):
        first = ('Benalla ( ) 03/12/2026 Race 6 1000m Jump Out - G4 Barrier Trial'
                 '<br>Finished 6/6 0.00L (of 0),<br>Jockey ,<br>Weight kg'
                 '<br>1st Miracle Margie ( n/a) Winning Time 1:02.070')
        second = RunRegexDoesNotSpanTwoRunsTest.SECOND
        html = f'<div>{first}</div><div>{second}</div>'
        prefix = '<div>Example Horse</div><div>(3)</div><div>T</div>'
        for _ in range(2):
            for runs in (parse_race(html)['runs'], parse_runner_blocks(prefix + html + '<div>end</div>')[0]['runs']):
                self.assertEqual(len(runs), 2)
                run = runs[0]
                self.assertEqual((run['header']['track'], run['header']['date'], run['header']['dist'], run['pos'], run['winning_time']),
                                 ('Benalla', '03/12/2026', '1000', '6', '1:02.070'))
                self.assertFalse(run['jockey'])
                self.assertIsNone(run['barrier'])
                self.assertIsNone(run['weight'])
                line, opponents = run_line(run)
                facts = parse_formguide_for_horse('[2] Example Horse (3)\n' + line + '\n' + opponents, 2, 'Example Horse', [], as_of='2026-12-04')
                self.assertEqual(len(facts), 1)
                self.assertFalse(facts[0]['jockey'])
                self.assertEqual(facts[0]['finish_pos'], 6)

    def test_empty_opponent_names_keep_original_ordinals(self):
        html = ('<div>Wangaratta ( ) 04/05/2026 Race 1 1000m Barrier Trial<br>'
                'Finished 3/5 (of 0), Jockey Cassidy Hill, Weight kg<br>'
                '1st ( n/a)<br>2nd (Anthony Darmanin n/a)<br>'
                '3rd Money Bags (Cassidy Hill n/a) Winning Time 1:00.970</div>')
        run = parse_race(html)['runs'][0]
        line, opponents = run_line(run)
        self.assertEqual(opponents, '1-, 2-, 3-Money Bags (Nonekg)')
        facts = parse_formguide_for_horse('[2] Money Bags (3)\n' + line + '\n' + opponents, 2, 'Money Bags', [], as_of='2026-05-05')
        self.assertEqual(len(facts), 1)
        self.assertEqual(facts[0]['finish_pos'], 3)
