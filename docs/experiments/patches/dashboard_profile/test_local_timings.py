import types
import unittest
from local_timings import Probe

class FakeClock:
    def __init__(self): self.t = 0.
    def __call__(self): return self.t
    def advance(self, n): self.t += n

class Tests(unittest.TestCase):
    def test_nested_exclusive_and_restoration(self):
        clock=FakeClock(); m=types.SimpleNamespace()
        def inner(): clock.advance(2); return 'result'
        def outer():
            clock.advance(1); result=m.export_nba_snapshot();clock.advance(3);return result
        m.build_multisport_feed=outer;m.export_nba_snapshot=inner
        with Probe({'feed':m},clock=clock) as probe:
            self.assertEqual(m.build_multisport_feed(),'result')
        self.assertIs(m.build_multisport_feed,outer)
        t=probe.snapshot()['timings']
        self.assertEqual(t['feed.build_multisport_feed']['inclusive_s'],6)
        self.assertEqual(t['feed.build_multisport_feed']['exclusive_s'],4)
        self.assertEqual(t['feed.export_nba_snapshot']['exclusive_s'],2)
    def test_error_return_and_no_arguments_reported(self):
        clock=FakeClock(); m=types.SimpleNamespace()
        def bad(secret): clock.advance(1); raise ValueError(secret)
        m.export_nba_snapshot=bad
        with Probe({'feed':m},clock=clock) as probe:
            with self.assertRaisesRegex(ValueError,'synthetic-secret'):
                m.export_nba_snapshot('synthetic-secret')
        result=probe.snapshot()
        self.assertEqual(result['timings']['feed.export_nba_snapshot']['errors'],1)
        self.assertNotIn('synthetic-secret',str(result))
        self.assertIs(m.export_nba_snapshot,bad)
    def test_restore_does_not_clobber_another_patch(self):
        original=lambda:1; replacement=lambda:2
        m=types.SimpleNamespace(export_tracking=original)
        with Probe({'tracking':m}) as probe:
            m.export_tracking=replacement
        self.assertIs(m.export_tracking,replacement)
        self.assertEqual(probe.snapshot()['restore_conflicts'],1)
    def test_unknown_role_and_detail_opt_in(self):
        with self.assertRaises(ValueError): Probe({'secret':object()})
        m=types.SimpleNamespace(clv_for=lambda:1)
        with Probe({'clv':m}) as probe:
            self.assertEqual(m.clv_for(),1)
        self.assertNotIn('clv.clv_for',probe.snapshot()['timings'])
        with Probe({'clv':m},detail=True) as probe:
            m.clv_for()
        self.assertEqual(probe.snapshot()['timings']['clv.clv_for']['calls'],1)

    def test_multiple_threads_and_empty_reentry(self):
        from concurrent.futures import ThreadPoolExecutor
        m = types.SimpleNamespace(export_tracking=lambda x: x+1)
        with Probe({'tracking':m}) as p:
            with ThreadPoolExecutor(max_workers=3) as pool:
                self.assertEqual(list(pool.map(m.export_tracking, range(9))),list(range(1,10)))
        self.assertEqual(p.snapshot()['timings']['tracking.export_tracking']['calls'],9)
        empty=Probe({'feed':types.SimpleNamespace()})
        with empty:
            with self.assertRaises(RuntimeError):
                empty.__enter__()
