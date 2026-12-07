import unittest
from qualifying_load import compatible, dt, fit, site, summary

class QualifyingTests(unittest.TestCase):
    def test_names_and_site(self):
        self.assertTrue(compatible('Oscar Otte', 'Oscar Otte'))
        self.assertFalse(compatible('Oscar Otte', 'Jurij Rodionov'))
        self.assertNotEqual(site('Adelaide 1'), site('Adelaide 2'))
    def test_missing_date(self):
        self.assertIsNone(dt(''))
    def test_fit_requires_two_sided_information(self):
        self.assertIsNone(fit([{'x':1,'market':0}], 'market'))
        b=fit([{'x':1,'market':0},{'x':-1,'market':0}], 'market')
        self.assertAlmostEqual(b, 0.)
    def test_bootstrap_needs_two_weeks(self):
        x={'week':'2022-01-01','market':0.,'coef_market':0.,'x':2}
        self.assertIsNone(summary([x], 'market')['ci95'])

if __name__ == '__main__': unittest.main()
