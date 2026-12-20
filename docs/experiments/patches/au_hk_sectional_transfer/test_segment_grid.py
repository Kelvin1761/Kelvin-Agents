import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'au_mobile_sectionals'))
from test_rq_split_quality import horse
from segment_grid import grid_event, summarize
import xml.etree.ElementTree as ET

class GridTest(unittest.TestCase):
    def test_grid_alignment_and_field_reference(self):
        root = ET.Element('RaceSummary'); horses = ET.SubElement(root,'Horses')
        for name, code, times in [('A','A',[6,12,12,12,12]),('B','B',[6,12,12,12,12]),('C','C',[6,12,12,12,12])]:
            h=horse([100,300,500,700,900],times,54)
            h.attrib.update(Name=name,HorseCode=code); horses.append(h)
        got=grid_event({'distance':900}, root)
        self.assertEqual(set(got['A']),{(800,600),(600,400),(400,200),(200,0)})
        self.assertTrue(all(abs(x)<1e-12 for x in got['A'].values()))
    def test_missing_reference_and_pair_denominator(self):
        old={'event':('a',),'day':'2026-11-01'};new={'event':('b',),'day':'2026-11-03'}
        pair=[('A',old,new),('B',old,new)]
        grid={('a',):{'A':{(200,0):0.1},'B':{(200,0):0.2}},('b',):{'A':{(200,0):0.2}}}
        out=summarize(pair,grid)
        self.assertEqual(out[0]['pairs'],1)
        self.assertEqual(out[0]['missing_pairs'],1)
        self.assertIsNone(out[0]['correlation'])
    def test_two_competitors_not_a_reference(self):
        root=ET.Element('RaceSummary');hs=ET.SubElement(root,'Horses')
        for name in ('A','B'):
            h=horse([100,300,500,700,900],[6,12,12,12,12],54)
            h.attrib.update(Name=name,HorseCode=name);hs.append(h)
        self.assertEqual(grid_event({'distance':900},root),{})
