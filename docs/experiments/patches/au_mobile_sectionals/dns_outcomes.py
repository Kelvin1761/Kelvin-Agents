"""Exploratory RQ sensitivity audit with explicitly evidenced DidNotStart rows."""
from collections import Counter
from copy import deepcopy
from decimal import Decimal, InvalidOperation
import argparse
import json
import re
import secrets

import prior_outcomes as prior
from strict_outcomes import event_quality, strict_pairs

NIL = '{http://www.w3.org/2001/XMLSchema-instance}nil'


def state(horse):
    states=horse.findall('./ResultState')
    substates=horse.findall('./ResultSubState')
    if len(states)!=1 or len(substates)!=1:
        return None
    s, sub=states[0],substates[0]
    if list(s) or s.attrib or s.text is None:
        return None
    if list(sub) or (sub.text and sub.text.strip()) or sub.attrib != {NIL:'true'}:
        return None
    return s.text.strip()


def explicit_dns(horse):
    """Require all independent DNS markers; section placeholders are irrelevant."""
    if state(horse) != 'DidNotStart': return False
    if horse.attrib.get('FinalRank') != '2147483647': return False
    if horse.attrib.get('IsFinishTimeOfficial') != 'false': return False
    times=horse.findall('./FinishTime')
    if (len(times)!=1 or times[0].attrib != {'Time':'00:00:00.000'}
            or list(times[0]) or (times[0].text and times[0].text.strip())):
        return False
    margin=horse.attrib.get('OfficialMarginDecimal')
    try:
        v=Decimal(margin)
        if not v.is_finite() or v != 0: return False
    except (TypeError, InvalidOperation, ValueError):
        return False
    return True


def dns_quality(tree):
    """Apply EXP-51 unchanged to finishers after separating proven DNS only."""
    reasons=Counter()
    parents=tree.findall('./Horses')
    if len(parents)!=1:
        return False, 0, Counter({'invalid_horse_container':1}), Counter()
    horses=parents[0].findall('./HorseSummary')
    codes=Counter(h.attrib.get('HorseCode','') for h in horses)
    states=Counter()
    remove=[]
    for i,h in enumerate(horses):
        code=h.attrib.get('HorseCode','')
        if not re.fullmatch(r'[1-9]\d*',code) or codes[code]!=1:
            reasons['invalid_or_duplicate_code']+=1
        status=state(h)
        if status=='Finished':
            states['finished_rows']+=1
        elif status=='DidNotStart' and explicit_dns(h):
            states['verified_dns_rows']+=1
            remove.append(i)
        else:
            states['unresolved_rows']+=1
            reasons['unresolved_or_nonfinish_status']+=1
    if reasons:
        return False, len(horses)-len(remove), reasons, states
    filtered=deepcopy(tree)
    holder=filtered.findall('./Horses')[0]
    filtered_horses=holder.findall('./HorseSummary')
    for i in reversed(remove): holder.remove(filtered_horses[i])
    ok, size, quality_reasons=event_quality(filtered)
    reasons.update(quality_reasons)
    return ok,size,reasons,states


def audit(metadata, source_root, *, expect_capture_sha256=None, prior_measure=None):
    records, quality, counts = [], {}, Counter()
    def callback(event, tree, captured):
        ok, size, reasons, states=dns_quality(tree)
        quality[tuple(event['key'])]=(ok,size,reasons)
        counts['events_seen']+=1
        counts['events_quality_pass' if ok else 'events_quality_rejected']+=1
        if states['verified_dns_rows']: counts['events_with_verified_dns']+=1
        for key,val in states.items(): counts[key]+=val
        for key,val in reasons.items(): counts['event_rows_'+key]+=val
        # Original complete event, including DNS and unresolved runners, remains
        # in the observation sequence; an event is never skipped as a barrier.
        observations=prior.event_observations(event,tree,captured,Counter())
        dns_codes={h.attrib.get('HorseCode') for h in tree.findall('./Horses/HorseSummary') if explicit_dns(h)}
        for row in observations:
            if not ok or row['code'] in dns_codes:
                row['stage']=None
                row['outcome']=None
        if ok and prior_measure is not None:
            values = prior_measure(tree, event['distance'])
            for row in observations:
                if row['stage'] is not None and row['outcome'] is not None:
                    row['prior_markers'] = values.get(row['code'])
        records.extend(observations)
    options={} if expect_capture_sha256 is None else {'expect_capture_sha256':expect_capture_sha256}
    baseline=prior.collect(metadata,source_root,event_callback=callback,**options)
    rows=strict_pairs(records,quality,secrets.token_bytes(32),counts)
    return {'schema':'rq_dns_outcomes_v1',
            'source_selection_sha256':baseline['source_selection_sha256'],
            'selection_capture_sha256':baseline.get('selection_capture_sha256'),
            'capture_digest_status':baseline.get('capture_digest_status'),
            'compressed_input_bytes':baseline['compressed_input_bytes'],
            'exp49_counts':baseline['counts'], 'counts':dict(sorted(counts.items())), 'rows':rows,
            'limitations':['Sensitivity analysis only; this schema cannot be substituted for EXP-51.',
                           'DNS classification requires all explicit markers; other nonfinishers are unresolved.',
                           'Observed RQ next event and full race roster are not independently proven.',
                           'Source capture is unverified; same-day target off time is unknown.',
                           'Individual derived rows may be reidentified.']}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--metadata',required=True)
    p.add_argument('--source-root',required=True)
    p.add_argument('--out',required=True,help='new file in /private/tmp')
    p.add_argument('--expect-capture-sha256',help='compare against a separately retained capture-selection digest')
    a=p.parse_args()
    result=audit(a.metadata,a.source_root,expect_capture_sha256=a.expect_capture_sha256)
    prior.write_isolated(a.out,result)
    print(json.dumps({'counts':result['counts'],'exp49_counts':result['exp49_counts'],
                      'source_selection_sha256':result['source_selection_sha256'],
                      'selection_capture_sha256':result['selection_capture_sha256'],
                      'capture_digest_status':result['capture_digest_status']},sort_keys=True))

if __name__=='__main__': main()
