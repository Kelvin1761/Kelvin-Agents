import unittest
from datetime import date
import numpy as np
from run import name_compatible
from r2 import joint_fit, residual_fit, run

class R2Tests(unittest.TestCase):
    def test_name_matching_requires_initial_and_surname(self):
        self.assertTrue(name_compatible('Bautista Agut R.', 'Roberto Bautista Agut'))
        self.assertTrue(name_compatible('De Minaur A.', 'Alex De Minaur'))
        self.assertFalse(name_compatible('De Minaur B.', 'Alex De Minaur'))
        self.assertFalse(name_compatible('Smith A.', 'Alex De Minaur'))

    def test_joint_symmetric_and_updates(self):
        day=date(2022,1,1)
        m={'date':day,'w':'a','l':'b','surface':'Hard','wp':(75,100),'lp':(55,100)}
        f=joint_fit([m],date(2022,2,1))
        self.assertGreater(f('a','b','Hard'),f('b','a','Hard'))
        self.assertEqual(joint_fit([],day)('x','y','Hard'),.64)

    def test_residual_orientation(self):
        rows=[{'x':[1.,-.5], 'offset':.2} for _ in range(50)]
        f=residual_fit(rows)
        self.assertAlmostEqual(f([1.,-.5],.2),1-f([-1.,.5],-.2))
        self.assertTrue(np.isfinite(f([0.,0.],0)))

    def test_reject_later_years(self):
        with self.assertRaises(ValueError): run([{'date':date(2024,1,1)}])

if __name__=='__main__': unittest.main()
