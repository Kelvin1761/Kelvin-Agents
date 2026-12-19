import unittest
import xml.etree.ElementTree as ET
from rq_split_quality import row_quality


def horse(points, times, finish):
    h = ET.Element('HorseSummary')
    s = ET.SubElement(h, 'Sections')
    for p, t in zip(points, times):
        e = ET.SubElement(s, 'SectionSummary', CumulatedDistance=str(p))
        ET.SubElement(e, 'SectionTime', Time='0:' + str(t))
    ET.SubElement(h, 'FinishTime', Time='0:' + str(finish))
    return h

class TestQuality(unittest.TestCase):
    def test_first_short_and_sum(self):
        c = row_quality(horse([100, 300, 500, 700, 900], [6, 12, 12, 12, 12], 54))
        self.assertEqual(c['first_length_100'], 1)
        self.assertEqual(c['last_200'], 1)
        self.assertEqual(c['middle_200'], 3)
    def test_gap_and_reverse(self):
        self.assertEqual(row_quality(horse([100, 300, 700, 900, 1100], [6,12,12,12,12], 54))['distance_grid_invalid'], 1)
        self.assertEqual(row_quality(horse([100, 300, 500, 500, 900], [6,12,12,12,12], 54))['distance_grid_invalid'], 1)
    def test_negative_and_sum_failure(self):
        points = [100, 300, 500, 700, 900]
        self.assertEqual(row_quality(horse(points, [6,-1,12,12,12], 54))['missing_or_invalid'], 1)
        self.assertEqual(row_quality(horse(points, [6,12,12,12,12], 55))['sum_over_005'], 1)

class TestSourceIsolation(unittest.TestCase):
    def test_bad_zip_and_cross_source(self):
        from collections import Counter
        from io import BytesIO
        from zipfile import ZipFile
        from rq_split_quality import verified_events
        url = 'https://www.racingqueensland.com.au/RacingFile.ashx?path=/Sectional/20261118_Doomben_T.zip'
        c = Counter()
        self.assertEqual(list(verified_events(b'bad zip', url, '2026-11-18', c)), [])
        self.assertEqual(c['invalid_zip'], 1)
        b = BytesIO()
        with ZipFile(b, 'w') as z:
            z.writestr('20261118_Ipswich_T_R01.xml', '<RaceSummary EventDate="2026-11-18"/>')
            z.writestr('20261118_Doomben_T_R02.xml', '<bad')
        c = Counter()
        self.assertEqual(list(verified_events(b.getvalue(), url, '2026-11-18', c)), [])
        self.assertEqual(c['cross_source_member'], 1)
        self.assertEqual(c['xml_invalid'], 1)

    def test_bad_clock_is_rejected(self):
        from rq_split_quality import safe_seconds
        for clock in ('-1:70', '0:-5', '00:00:60', '1:60:01'):
            with self.assertRaises(ValueError):
                safe_seconds(clock)

    def test_mixed_date_and_duplicate_race_isolate(self):
        from collections import Counter
        from io import BytesIO
        from zipfile import ZipFile
        from unittest.mock import patch
        from rq_split_quality import verified_events
        url = 'https://www.racingqueensland.com.au/RacingFile.ashx?path=/Sectional/20261118_Doomben_T.zip'
        b = BytesIO()
        with ZipFile(b, 'w') as z:
            z.writestr('20261118_Doomben_T_R01.xml', '<RaceSummary EventDate="2026-11-18" RaceCode="same"/>')
            z.writestr('20261118_Doomben_T_R02.xml', '<RaceSummary EventDate="2026-11-18" RaceCode="same"/>')
            z.writestr('20261118_Doomben_T_R03.xml', '<RaceSummary EventDate="2026-11-19"/>')
        def parser(raw, source):
            return {'key': ('track', '2026-11-18', 1 if '_R01.' in source else 2, 1000)}
        c = Counter()
        with patch('rq_split_quality.parse_xml', parser):
            self.assertEqual(list(verified_events(b.getvalue(), url, '2026-11-18', c)), [])
        self.assertEqual(c['date_mismatch'], 1)
        self.assertEqual(c['duplicate_race_identity'], 2)
