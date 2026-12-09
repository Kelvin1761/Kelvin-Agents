import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import extract_raw


class ExtractionTests(unittest.TestCase):
    def test_hk_parse_and_missing_card(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            meeting = '2020-09-06_ShaTin'
            (root / meeting).mkdir()
            (root / meeting / '09-06 Race 1 排位表.md').write_text(
                '路程: 1200米\n場地: 草地\n班次: 第四班\n'
                '馬號: 1\n馬名: 甲\n檔位: 5\n騎師: 乙\n', encoding='utf-8')
            with patch.object(extract_raw, 'HK', root):
                rows = extract_raw.hk_card(meeting, 1)
                self.assertEqual(rows[1]['draw'], '5')
                self.assertEqual(rows[1]['distance'], '1200米')
                self.assertEqual(extract_raw.hk_card(meeting, 2), {})

    def test_au_sire_and_ambiguous_meeting(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            meeting = '2026-08-05 Belmont Race 1-8'
            directory = root / 'Archive' / meeting
            directory.mkdir(parents=True)
            (directory / '08-05 Race 1 Racecard.md').write_text(
                'RACE 1 — 1300m\nTrack: Soft 5\n1. Horse (4)\n'
                'Trainer: A | Jockey: B | Weight: 58kg\n', encoding='utf-8')
            (directory / '08-05 Race 1 Formguide.md').write_text(
                '[1] Horse\nSire: Parent\n', encoding='utf-8')
            with patch.object(extract_raw, 'AU', root):
                row = extract_raw.au_card(meeting, 1)[1]
                self.assertEqual((row['draw'], row['jockey'], row['sire']), ('4', 'B', 'Parent'))
                (root / meeting).mkdir()
                self.assertEqual(extract_raw.au_card(meeting, 1), {})


if __name__ == '__main__':
    unittest.main()
