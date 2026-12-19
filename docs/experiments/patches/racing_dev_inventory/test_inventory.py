import unittest
from inventory import inventory


def race(day='2026-08-05'):
    return {'date': day, 'meeting': day + ' A', 'race': 1, 'field': 2,
            'rows': [{'n':1,'name':'A','ability':3.,'pos':1,'features':{'x':0}},
                     {'n':2,'name':'B','ability':4.,'pos':2,'features':{}}]}

class TestInventory(unittest.TestCase):
    def test_presence_is_not_pit(self):
        out = inventory([race()])
        self.assertEqual(out['counts']['locally_identifiable_field'], 1)
        self.assertEqual(out['counts']['strict_pit_proven_races'], 0)
        self.assertEqual(out['fields']['x']['observed_runners'], 1)
        self.assertEqual(out['fields']['x']['races_all_observed'], 0)
    def test_duplicate_and_outside(self):
        with self.assertRaises(ValueError): inventory([race(), race()])
        with self.assertRaises(ValueError): inventory([race('2026-11-24')])
    def test_invalid_and_nonfinite(self):
        r = race(); r['rows'][1]['name'] = 'A'; r['rows'][1]['ability'] = float('nan')
        out = inventory([r])
        self.assertEqual(out['counts']['locally_identifiable_field'], 0)
        self.assertEqual(out['counts']['judge_ability_and_unique_winner'], 0)
