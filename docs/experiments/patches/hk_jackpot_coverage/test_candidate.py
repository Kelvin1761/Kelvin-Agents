import copy
import unittest

from candidate import candidate, official_link, roster_match


class CandidateTest(unittest.TestCase):
    def setUp(self):
        self.target = dict(day='2023-12-10', venue='ST', decision_at='2023-12-10T11:00:00+08:00',
                           start_at='2023-12-10T12:00:00+08:00', pool='3T', ordinal=1,
                           legs=[4, 5, 6], amount_kind='jackpot_hkd')
        self.doc = dict(url='https://racing.hkjc.com/zh-hk/local/info/summary', sha256='a' * 64,
                        captured_at='2023-12-10T10:55:00+08:00', day='2023-12-10', venue='ST',
                        records=[dict(pool='3T', ordinal=1, legs=[4, 5, 6],
                                      amount_kind='jackpot_hkd', amount_hkd=1000000)])

    def test_unverified_even_when_matching(self):
        got = candidate(self.doc, self.target)
        self.assertEqual(got['status'], 'candidate_unverified')
        self.assertTrue(got['requires_external_receipt'])
        self.assertEqual(got['amount_hkd'], 1000000)

    def test_wrong_timing_and_identity_fail_closed(self):
        for key, val in [('captured_at', '2023-12-10T11:00:01+08:00'),
                         ('captured_at', '2023-12-10T10:55:00'), ('day', '2023-12-11'),
                         ('venue', 'HV'), ('published_at', '2023-12-10T10:56:00+08:00'),
                         ('sha256', 'a' * 63)]:
            with self.subTest(key=key, val=val):
                doc = copy.deepcopy(self.doc); doc[key] = val
                with self.assertRaises(ValueError): candidate(doc, self.target)
        target = copy.deepcopy(self.target); target['start_at'] = '2023-12-11T12:00:00+08:00'
        with self.assertRaises(ValueError): candidate(self.doc, target)

    def test_market_amount_and_ambiguity(self):
        for key, val in [('pool', 'DT'), ('legs', [4, 6, 7]), ('ordinal', True),
                         ('amount_hkd', None), ('amount_hkd', -1), ('amount_hkd', True),
                         ('amount_kind', 'estimated_dividend_hkd')]:
            with self.subTest(key=key, val=val):
                doc = copy.deepcopy(self.doc); doc['records'][0][key] = val
                with self.assertRaises(ValueError): candidate(doc, self.target)
        doc = copy.deepcopy(self.doc); doc['records'].append(copy.deepcopy(doc['records'][0]))
        with self.assertRaises(ValueError): candidate(doc, self.target)
        target = copy.deepcopy(self.target); target.update(pool='SIX_UP', legs=[1, 2, 3, 4, 5, 6])
        doc = copy.deepcopy(self.doc); doc['records'][0].update(pool='SIX_WIN_BONUS', legs=target['legs'])
        with self.assertRaises(ValueError): candidate(doc, target)

    def test_official_host_is_narrow_and_not_authentication(self):
        for value in ('https://racing.hkjc.com.evil/zh-hk/local/info/summary',
                      'https://racing.hkjc.com@evil.com/zh-hk/local/info/summary',
                      'http://racing.hkjc.com/zh-hk/local/info/summary',
                      'https://racing.hkjc.com:444/zh-hk/local/info/summary',
                      'https://racing.hkjc.com/zh-hk/local/info/summary#fragment',
                      'https://racing.hkjc.com/other'):
            self.assertFalse(official_link(value), value)
        self.assertTrue(official_link(self.doc['url']))

    def test_roster_requires_exact_ids_names_status_and_pre_race(self):
        left = dict(day='2023-12-10', venue='ST', race=4, start_at='2023-12-10T12:00:00+08:00',
                    captured_at='2023-12-10T10:00:00+08:00', runners=[
                        dict(number=1, horse_id='H111', name_en='Horse One', name_zh='馬一', status='active'),
                        dict(number=2, horse_id='H222', name_en='Horse Two', name_zh='馬二', status='active')])
        right = copy.deepcopy(left)
        self.assertEqual(roster_match(left, right)['status'], 'candidate_unverified')
        for key, value in [('horse_id', 'H333'), ('name_zh', '馬三'), ('status', 'scratched'), ('number', 2)]:
            with self.subTest(key=key):
                right = copy.deepcopy(left); right['runners'][0][key] = value
                with self.assertRaises(ValueError): roster_match(left, right)
        right = copy.deepcopy(left); right['captured_at'] = right['start_at']
        with self.assertRaises(ValueError): roster_match(left, right)
        right = copy.deepcopy(left); right['runners'].pop()
        with self.assertRaises(ValueError): roster_match(left, right)


if __name__ == '__main__':
    unittest.main()
