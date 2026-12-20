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
                  'races': {'1': int(NOW.timestamp()) + 3600},
                  'fetched_at': (NOW - timedelta(minutes=5)).isoformat(),
                  'events': {'1': {'id': 123}} if has_id else {}}
        self.raw = json.dumps(source).encode()
    def verified(self, name):
        if name == 'Race_Start_Times.json': return self.raw
        if name == 'Race_Start_Times.sealed.json':
            return json.dumps({'tz_basis': {'timezone': 'Australia/Sydney'},
                               'source': {'name':'Race_Start_Times.json',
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


def _sectional_run(day='2026-12-10', distance=1200):
    labels = ('1000m', '800m', '600m', '400m', '200m', 'Fnsh')
    return {'date': day, 'distance': distance, 'time': 72,
            'split': dict.fromkeys(labels, 12.), 'kmh': dict.fromkeys(labels, 60.)}


def _coverage_case():
    r = race()
    r['rows'] = [{'n': 1, 'name': 'FIRST', 'status': 'ok'},
                 {'n': 2, 'name': 'SECOND', 'status': 'ok'}]
    p = page()
    p['runners'] = [{'number': 1, 'name': 'First', 'runs': [_sectional_run()]},
                    {'number': 2, 'name': 'Second', 'runs': [_sectional_run()]}]
    return r, p, [('2026-12-18', 'Venue', 1)]


def test_segment_coverage_complete_and_anonymous():
    r, p, expected = _coverage_case()
    p['runners'][1]['runs'][0]['distance'] = 1000
    out = audit.segment_coverage([r], [p], expected=expected)
    assert out['verified_races'] == 1 and out['verified_runners'] == 2
    assert out['cell_valid'] == 11 and out['cell_insufficient_distance'] == 1
    assert out['runner_first'] == out['runner_last'] == 2 and out['runner_middle'] == 1
    assert out['runner_all_three_same_run'] == out['runner_six_same_run'] == 1
    assert out['runs_all_three_same_run'] == out['runs_six_same_run'] == 1
    assert out['independent_start_data'] == 0
    assert 'FIRST' not in str(out) and 'Venue' not in str(out)


def test_segment_coverage_timing_identity_and_expected_inventory():
    r, p, expected = _coverage_case()
    assert audit.segment_coverage([], [], expected=expected)['missing_sealed_race'] == 1
    assert audit.segment_coverage([r, r], [p], expected=expected)['duplicate_sealed_race'] == 1
    late = dict(p, fetched_at=NOW.isoformat())
    assert audit.segment_coverage([r], [late], expected=expected)['race_after_seal_start'] == 1
    p['runners'][0]['name'] = 'Different'
    assert audit.segment_coverage([r], [p], expected=expected)['race_roster_unverified'] == 1
    r, p, expected = _coverage_case()
    p['runners'][1]['number'] = 1
    assert audit.segment_coverage([r], [p], expected=expected)['race_roster_unverified'] == 1


def test_segment_coverage_duplicates_future_and_bad_cells_do_not_affect_others():
    r, p, expected = _coverage_case()
    prior = _sectional_run()
    bad = _sectional_run('2026-12-11', 800)
    bad['split']['400m'] = 999
    bad['split']['200m'] = .7
    bad['split']['Fnsh'] = None
    p['runners'][0]['runs'] = [prior, dict(prior), _sectional_run('2026-12-18'), bad]
    out = audit.segment_coverage([r], [p], expected=expected)
    assert out['duplicate_date_runs'] == 2 and out['invalid_or_nonprior_runs'] == 1
    assert out['cell_insufficient_distance'] == 2
    assert out['cell_missing'] == 1 and out['cell_invalid'] == 2
    assert out['runner_six_same_run'] == 1 and out['runs_six_same_run'] == 1


def test_segment_coverage_does_not_combine_runs_for_three_or_six():
    r, p, expected = _coverage_case()
    a = _sectional_run('2026-12-10', 1000)
    b = _sectional_run('2026-12-11', 1000)
    for label in ('400m', 'Fnsh'):
        a['split'][label] = None
    b['split']['800m'] = None
    p['runners'][0]['runs'] = [a, b]
    out = audit.segment_coverage([r], [p], expected=expected)
    assert out['runner_first'] == out['runner_last'] == 2 and out['runner_middle'] == 1
    assert out.get('runner_all_three_same_run', 0) == 0 and out['runner_six_same_run'] == 1


def test_only_verified_scratched_extras_may_be_omitted():
    r, p, expected = _coverage_case()
    p["runners"].append({"number": 3, "name": "Third", "runs": [_sectional_run()]})
    original = r["seal"].verified

    def check(text):
        def verified(name):
            if name == "12-18 Race 1 Racecard.md":
                if text is None:
                    raise ValueError("checksum")
                return text.encode()
            return original(name)
        r["seal"].verified = verified
        return audit.segment_coverage([r], [p], expected=expected)

    active = "1. First (1)\n2. Second (3)\n"
    third = "3. Third - status:Scratched\n"
    for text in (None, third, active + third * 2, active + "3. Third (2)",
                 active + "3. Different - status:Scratched",
                 active.replace("Second", "Other") + third):
        assert check(text)["race_roster_unverified"] == 1
    result = check(active + third)
    assert result["races_with_verified_withdrawals"] == result["withdrawn_excluded"] == 1
    assert result["verified_runners"] == result["valid_prior_runs"] == 2
    assert result["first_candidate"] == result["first_valid"] == 2
    assert result["first_invalid"] == result["first_blank"] == 0


def test_lead_in_is_not_a_measured_first_and_requires_all_tail_cells():
    r, p, expected = _coverage_case()
    for row in p['runners']:
        run = row['runs'][0]
        run['distance'], run['time'] = 1000, 60.
        run['split']['800m'] = None
    p['runners'][1]['runs'][0]['kmh']['400m'] = .7
    result = audit.segment_coverage([r], [p], expected=expected)
    assert result['first_blank'] == 2 and result['runner_first'] == 0
    assert result['runner_lead_to_800'] == result['lead_to_800_residual_200'] == 1
    assert result['lead_to_800_missing_mobile'] == 1
    assert result['runner_lead_to_600_disjoint'] == 1
    assert result['runner_lead_to_400_disjoint'] == 0
    assert result['lead_to_1000_outside'] == 2


def test_lead_in_rejects_nonpositive_and_invalid_totals():
    r, p, expected = _coverage_case()
    p['runners'][0]['runs'][0]['time'] = float('nan')
    p['runners'][1]['runs'][0]['time'] = 36.
    result = audit.segment_coverage([r], [p], expected=expected)
    assert result['lead_to_600_invalid_total'] == result['lead_to_600_nonpositive'] == 1
    assert result['runner_lead_to_600'] == 0 and result['runner_first'] == 2


def test_positive_lead_in_can_still_be_physically_inconsistent():
    r, p, expected = _coverage_case()
    run = p["runners"][0]["runs"][0]
    run["time"] = 36.
    assert audit.cumulative_start(run, 400) == ("invalid_total", None)
    assert audit.cumulative_start(run, 600) == ("nonpositive", None)
    run["time"] = 70.
    assert audit.cumulative_start(run, 400) == ("invalid_total", None)  # six observed cells sum to 72
    run["time"] = 72.
    assert audit.cumulative_start(run, 400) == ("estimated", (800, 48.))
    run["time"] = 68.
    run["split"]["1000m"] = None
    # Plausible full race, but a 200m start in 8s exceeds the common 85 km/h limit.
    assert audit.cumulative_start(run, 1000) == ("invalid_total", None)


def test_reject_event_alias_and_wrong_day_or_postseal_timetable():
    p = page()
    for other in (dict(p, race=2), dict(p, venue="Unrelated"), {"event_id": 123}):
        assert audit.audit([race()], [p, other])["unknown"] == 1
    for change in ({"races": {"1": int(NOW.timestamp()) - 86400}},
                   {"fetched_at": (NOW + timedelta(seconds=1)).isoformat()}):
        r = race()
        r["seal"].raw = json.dumps({**json.loads(r["seal"].raw), **change}).encode()
        assert audit.audit([r], [p])["unknown"] == 1
