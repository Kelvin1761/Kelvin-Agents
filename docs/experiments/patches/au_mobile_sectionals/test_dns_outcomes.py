from copy import deepcopy
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

import dns_outcomes as dns
from prior_outcomes import captured_at
from test_prior_outcomes import event, tree


def state(h, name):
    ET.SubElement(h,'ResultState').text=name
    ET.SubElement(h,'ResultSubState',{dns.NIL:'true'})


def finished_tree(n=4):
    root=tree(tuple(range(1,n+1)),tuple(str(i) for i in range(1,n+1)))
    for h in root.findall('./Horses/HorseSummary'): state(h,'Finished')
    return root


def mark_dns(h):
    h.find('ResultState').text='DidNotStart'
    h.set('FinalRank','2147483647')
    h.set('IsFinishTimeOfficial','false')
    h.set('OfficialMarginDecimal','0')
    h.find('FinishTime').set('Time','00:00:00.000')


class DnsTests(unittest.TestCase):
    def test_valid_dns_separated_and_original_tree_preserved(self):
        root=finished_tree()
        horses=root.findall('./Horses/HorseSummary')
        mark_dns(horses[3])
        before=ET.tostring(root)
        ok,n,reasons,counts=dns.dns_quality(root)
        self.assertTrue(ok)
        self.assertEqual(n,3)
        self.assertFalse(reasons)
        self.assertEqual(counts['verified_dns_rows'],1)
        self.assertEqual(ET.tostring(root),before)

    def test_each_dns_marker_must_match(self):
        base=finished_tree()
        mark_dns(base.findall('./Horses/HorseSummary')[3])
        def rank(h):h.set('FinalRank','0')
        def official(h):h.set('IsFinishTimeOfficial','true')
        def time(h):h.find('FinishTime').set('Time','00:00:01.000')
        def margin(h):h.set('OfficialMarginDecimal','0.1')
        def absent_margin(h):h.attrib.pop('OfficialMarginDecimal')
        def substate(h):h.find('ResultSubState').set(dns.NIL,'false')
        def nil_content(h):h.find('ResultSubState').text='contradiction'
        def double_state(h):ET.SubElement(h,'ResultState').text='Finished'
        for mutate in (rank,official,time,margin,absent_margin,substate,nil_content,double_state):
            root=deepcopy(base);mutate(root.findall('./Horses/HorseSummary')[3])
            ok,_,reasons,_=dns.dns_quality(root)
            self.assertFalse(ok,mutate.__name__)
            self.assertGreater(reasons['unresolved_or_nonfinish_status'],0)

    def test_nonfinish_unknown_and_duplicate_code_reject(self):
        for result in ('DidNotFinish','DidNotTrack','Disqualified','Unknown'):
            root=finished_tree()
            root.findall('./Horses/HorseSummary')[3].find('ResultState').text=result
            self.assertFalse(dns.dns_quality(root)[0],result)
        root=finished_tree()
        hs=root.findall('./Horses/HorseSummary')
        mark_dns(hs[3]);hs[3].set('HorseCode',hs[0].get('HorseCode'))
        self.assertFalse(dns.dns_quality(root)[0])

    def test_finished_quality_checks_remain_in_force(self):
        root=finished_tree()
        hs=root.findall('./Horses/HorseSummary');mark_dns(hs[3]);hs[0].set('FinalRank','2')
        ok,_,reasons,_=dns.dns_quality(root)
        self.assertFalse(ok)
        self.assertGreater(reasons['duplicate_rank'],0)

    def test_dns_observation_remains_a_barrier(self):
        first=finished_tree();middle=finished_tree();last=finished_tree()
        m=middle.findall('./Horses/HorseSummary');mark_dns(m[0])
        for i,h in enumerate(m[1:],1):h.set('FinalRank',str(i))
        def collect(metadata,root,event_callback):
            for day,t in [('2026-11-01',first),('2026-11-04',middle),('2026-11-07',last)]:
                capture={'2026-11-01':'2026-11-02T00:00:00Z','2026-11-04':'2026-11-05T00:00:00Z','2026-11-07':'2026-11-08T00:00:00Z'}[day]
                event_callback(event(day),t,captured_at(capture))
            return {'source_selection_sha256':'synthetic','compressed_input_bytes':0,'counts':{}}
        with patch.object(dns.prior,'collect',side_effect=collect):
            result=dns.audit(None,None)
        self.assertEqual(result['schema'],'rq_dns_outcomes_v1')
        self.assertEqual(result['counts']['adjacent_observed_candidates'],8)
        self.assertEqual(len(result['rows']),6)
        self.assertTrue(all(r['days_between']==3 for r in result['rows']))
        self.assertEqual(result['counts']['verified_dns_rows'],1)
        self.assertNotIn('HorseCode',str(result['rows']))

    def test_unresolved_event_is_a_barrier_for_all_runners(self):
        first, middle, last = finished_tree(), finished_tree(), finished_tree()
        middle.findall('./Horses/HorseSummary')[3].find('ResultState').text='DidNotFinish'
        def collect(metadata,root,event_callback):
            for day,t in [('2026-11-01',first),('2026-11-04',middle),('2026-11-07',last)]:
                event_callback(event(day),t,captured_at(day+'T01:00:00Z'))
            return {'source_selection_sha256':'synthetic','compressed_input_bytes':0,'counts':{}}
        with patch.object(dns.prior,'collect',side_effect=collect):
            result=dns.audit(None,None)
        self.assertEqual(result['counts']['adjacent_observed_candidates'],8)
        self.assertEqual(result['rows'],[])

if __name__=='__main__':unittest.main()
