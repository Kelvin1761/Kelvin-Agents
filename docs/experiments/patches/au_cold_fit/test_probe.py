import unittest
from probe import Probe


class Clock:
    def __init__(self): self.t = 0
    def now(self): return self.t
    def advance(self, n): self.t += n


class ProbeTest(unittest.TestCase):
    def test_synthetic_cold_and_warm_are_separate_and_nested(self):
        c = Clock(); p = Probe(clock=c.now)
        def history(): c.advance(60)
        def fit(): c.advance(73)
        def worker():
            p.call('context', lambda: p.call('history', history))
            p.call('fit_cache', lambda: p.call('fit_compute', fit))
            return 'ok'
        self.assertEqual(p.call('worker', worker), 'ok')
        s = p.summary()
        self.assertEqual(s['stages']['worker']['seconds'], 133)
        self.assertEqual(s['stages']['history']['seconds'], 60)
        self.assertTrue(s['timings_are_inclusive'])
        self.assertGreater(s['stages']['worker']['seconds'], 120)
        p.call('worker', lambda: c.advance(2))
        self.assertEqual(p.summary()['stages']['worker']['calls'], 2)

    def test_errors_propagate_without_capturing_arguments(self):
        c = Clock(); p = Probe(clock=c.now)
        def fail(secret):
            c.advance(3)
            raise RuntimeError(secret)
        with self.assertRaises(RuntimeError): p.call('history', fail, 'private')
        row = p.summary()['stages']['history']
        self.assertEqual(row, {'calls': 1, 'errors': 1, 'seconds': 3.0})
        self.assertNotIn('private', str(p.summary()))
        with self.assertRaises(ValueError): p.call('private', lambda: None)


if __name__ == '__main__': unittest.main()
