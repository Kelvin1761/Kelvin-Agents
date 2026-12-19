from datetime import datetime, timezone, timedelta
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import au_lpos_timing_audit as audit

NOW = datetime(2026, 12, 18, 2, tzinfo=timezone.utc)


class Seal:
    created = NOW
    completed = NOW + timedelta(minutes=1)
    def __init__(self, has_id=True):
        source = {'source': 'sportsbet-allracing', 'venue': 'Venue',
                  'events': {'1': {'id': 123}} if has_id else {}}
        self.raw = json.dumps(source).encode()
    def verified(self, name):
        if name == 'Race_Start_Times.json': return self.raw
        if name == 'Race_Start_Times.sealed.json':
            return json.dumps({'source': {'name':'Race_Start_Times.json',
                              'sha256':hashlib.sha256(self.raw).hexdigest()}}).encode()
        raise KeyError(name)


def race(signal=False, has_id=True):
    return {'date':'2026-12-18', 'venue':'Venue', 'race':1, 'seal':Seal(has_id),
            'jump': NOW + timedelta(hours=1), 'rows':[{'status':'ok' if signal else 'no_prerace_page'}]}


def page(minutes=-1):
    return {'day':'2026-12-18', 'venue':'Venue', 'race':1, 'event_id':123,
            'fetched_at':(NOW + timedelta(minutes=minutes)).isoformat(), 'runners':[]}


def test_timing_classes_and_immutable_signal():
    for minutes, status in [(-1,'before_seal_no_signal'), (0,'after_seal_start'),
                            (30,'after_seal_start'), (60,'after_jump')]:
        out = audit.audit([race()], [page(minutes)])
        assert out[status] == 1 and out['races'] == 1
    out = audit.audit([race(True)], [page()])
    assert out['before_seal_with_signal'] == out['sealed_signal'] == 1
    assert audit.audit([race()], [])['missing_page'] == 1


def test_ambiguous_identity_or_time_fails_closed():
    assert audit.audit([race()], [page(), page()])['unknown'] == 1
    assert audit.audit([race(has_id=False)], [page()])['unknown'] == 1
    assert audit.audit([race()], [{**page(), 'event_id':124}])['unknown'] == 1
    assert audit.audit([race()], [{**page(), 'fetched_at':'2026-12-18T01:59:00'}])['unknown'] == 1
    assert audit.audit([race()], [{}])['unknown'] == 1
    r = race(); r['seal'].completed = None
    assert audit.audit([r], [page()])['unknown'] == 1


def test_timetable_hash_guard_and_no_sensitive_output():
    r = race(); r['seal'].raw = b'{}'
    assert audit.audit([r], [page()])['unknown'] == 1
    result = audit.audit([race()], [page()])
    assert all(type(v) is int for v in result.values())
    assert 'Venue' not in str(result) and '123' not in str(result)
