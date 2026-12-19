import json
import sys
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import au_exotic_recovery as recovery


def inputs(tmp_path):
    meeting = tmp_path / '2026-12-18 Randwick Race 1-1'
    meeting.mkdir()
    start = '2026-12-18T12:00:00+11:00'
    price = {'price': 4.0, 'price_captured_at': '2026-12-18T11:00:00+11:00'}
    race = {'race_start': start, 'sealed_at': '2026-12-18T10:00:00+11:00',
            'runners': [{'no': str(n), 'name': name} for n, name in enumerate(['Alpha', 'Beta', 'Gamma', 'Delta'], 1)],
            'Q': [{**price, 'combo': [1, 3]}, {**price, 'combo': [3, 4]}],
            'Exacta': [], 'Trifecta': []}
    (meeting / 'AU_Exotic_Shadow.json').write_text(json.dumps({'races': {'1': race}}))
    (meeting / 'Race_Results_Reflector.md').write_text('## Race 1\n1st: #1 Alpha\n2nd: #2 Beta\n')
    corrected = tmp_path / 'corrected.md'
    corrected.write_text('## Race 1\n1st: #1 Alpha\n2nd: #2 Beta\n3rd: #3 Gamma\n')
    official = tmp_path / 'official.html'
    result_rows = ''.join(f'<tr><td></td><td><span class="Finish">{n}</span></td><td>{n}</td>'
                          f'<td class="horse">{name}</td></tr>' for n, name in [(1, 'Alpha'), (2, 'Beta'), (3, 'Gamma')])
    official.write_text('<title>Racing Australia</title><p>Randwick Friday, 18 December 2026</p><table>'
                        '<tr><th>Race 1 - 12:00 PM</th></tr>'
                        '<tr><td>Official Comments: Late Scratching (Delta)</td></tr>' + result_rows + '</table>')
    selections = [{'runnerNumber': n, 'name': name, 'statusCode': 'S', 'result': 'V' if n == 4 else 'W' if n == 1 else 'L'}
                  for n, name in enumerate(['Alpha', 'Beta', 'Gamma', 'Delta'], 1)]
    event = {'id': 88, 'country': 'Australia', 'competitionName': 'Randwick', 'raceNumber': 1,
             'startTime': int(datetime.fromisoformat(start).timestamp()), 'statusCode': 'R',
             'nonLivePriceSettled': True, 'livePriceResultConfirmed': True,
             'markets': [{'name': 'Win or Place', 'selections': selections}],
             'results': [{'runnerNumber': n, 'name': name, 'place': n}
                         for n, name in [(1, 'Alpha'), (2, 'Beta'), (3, 'Gamma')]]}
    source = tmp_path / 'event.json'
    source.write_text(json.dumps({'racecardEvent': event}))
    return meeting, corrected, official, source


def test_overlay_recovery_is_idempotent_and_does_not_mutate_sources(tmp_path):
    meeting, corrected, official, source = inputs(tmp_path)
    before = {p: p.read_bytes() for p in (meeting / 'AU_Exotic_Shadow.json', meeting / 'Race_Results_Reflector.md', source)}
    path, first = recovery.recover_pending(meeting, corrected, official, {1: source}, tmp_path / 'output')
    assert [r['result'] for r in first['changes']] == ['loss', 'void']
    assert recovery.recover_pending(meeting, corrected, official, {1: source}, tmp_path / 'output') == (path, first)
    assert all(p.read_bytes() == raw for p, raw in before.items())
    assert not (meeting / 'AU_Exotic_Shadow_Settlement.json').exists()


@pytest.mark.parametrize('change', ['not_final', 'wrong_start', 'mismatched_horse', 'conflicting_result', 'dead_heat'])
def test_ambiguous_sources_cannot_recover(tmp_path, change):
    meeting, corrected, official, source = inputs(tmp_path)
    payload = json.loads(source.read_text())
    event = payload['racecardEvent']
    if change == 'not_final': event['livePriceResultConfirmed'] = False
    if change == 'wrong_start': event['startTime'] += 60
    if change == 'mismatched_horse': event['markets'][0]['selections'][0]['name'] = 'Wrong'
    if change == 'conflicting_result': corrected.write_text('## Race 1\n1st: #1 Alpha\n2nd: #2 Beta\n3rd: #4 Delta\n')
    if change == 'dead_heat': corrected.write_text('## Race 1\n1st=: #1 Alpha\n1st=: #2 Beta\n3rd: #3 Gamma\n')
    source.write_text(json.dumps(payload))
    with pytest.raises(ValueError): recovery.recover_pending(meeting, corrected, official, {1: source}, tmp_path / 'out')


def test_status_s_or_unconfirmed_v_never_voids(tmp_path):
    meeting, corrected, official, source = inputs(tmp_path)
    p = json.loads(source.read_text())
    p['racecardEvent']['markets'][0]['selections'][3]['result'] = 'L'
    source.write_text(json.dumps(p))
    _, report = recovery.recover_pending(meeting, corrected, official, {1: source}, tmp_path / 'out')
    assert [r['result'] for r in report['changes']] == ['loss']
    p['racecardEvent']['markets'][0]['selections'][3]['result'] = 'V'
    source.write_text(json.dumps(p))
    official.write_text(official.read_text().replace('Late Scratching (Delta)', 'No scratching confirmed'))
    _, report = recovery.recover_pending(meeting, corrected, official, {1: source}, tmp_path / 'out')
    assert [r['result'] for r in report['changes']] == ['loss']


def test_never_writes_output_into_source_meeting(tmp_path):
    meeting, corrected, official, source = inputs(tmp_path)
    with pytest.raises(ValueError, match='outside'):
        recovery.recover_pending(meeting, corrected, official, {1: source}, meeting / 'sub')


def test_official_missing_finish_overlay_keeps_original_unchanged(tmp_path):
    meeting, corrected, official, _ = inputs(tmp_path)
    logic = {'horses': {str(n): {'horse_name': name} for n, name in [(1, 'Alpha'), (2, 'Beta'), (3, 'Gamma'), (4, 'Delta')]}}
    (meeting / 'Race_1_Logic.json').write_text(json.dumps(logic))
    original = (meeting / 'Race_Results_Reflector.md').read_bytes()
    path, doc = recovery.recover_official_results(meeting, corrected, official, tmp_path / 'out')
    assert doc['added_finishes'] == [{'race': 1, 'horse_number': 3, 'position': 3, 'horse_name': 'Gamma'}]
    assert (meeting / 'Race_Results_Reflector.md').read_bytes() == original
    assert recovery.recover_official_results(meeting, corrected, official, tmp_path / 'out')[0] == path
    logic['horses']['3']['horse_name'] = 'Wrong'
    (meeting / 'Race_1_Logic.json').write_text(json.dumps(logic))
    with pytest.raises(ValueError, match='identity'):
        recovery.recover_official_results(meeting, corrected, official, tmp_path / 'out')


def test_quote_before_seal_stays_pending(tmp_path):
    meeting, corrected, official, source = inputs(tmp_path)
    path = meeting / 'AU_Exotic_Shadow.json'
    shadow = json.loads(path.read_text())
    shadow['races']['1']['Q'][0]['price_captured_at'] = '2026-12-18T09:59:59+11:00'
    path.write_text(json.dumps(shadow))
    _, report = recovery.recover_pending(meeting, corrected, official, {1: source}, tmp_path / 'out')
    assert [r['result'] for r in report['changes']] == ['void']


def test_missing_shadow_name_is_not_an_identity_match(tmp_path):
    meeting, corrected, official, source = inputs(tmp_path)
    path = meeting / 'AU_Exotic_Shadow.json'
    shadow = json.loads(path.read_text())
    shadow['races']['1']['runners'][0]['name'] = None
    path.write_text(json.dumps(shadow))
    with pytest.raises(ValueError, match='shadow runner identity'):
        recovery.recover_pending(meeting, corrected, official, {1: source}, tmp_path / 'output')
    assert not (tmp_path / 'output').exists()


@pytest.mark.parametrize('stamp', ['8', '08'])
def test_single_day_is_bounded_and_accepts_both_styles(tmp_path, stamp):
    _, _, official, _ = inputs(tmp_path)
    raw = official.read_bytes()
    with pytest.raises(ValueError, match='identity'):
        recovery._ra_races(raw, '2026-12-08', 'Randwick')
    assert recovery._ra_races(raw.replace(b'18 December', stamp.encode() + b' December'),
                               '2026-12-08', 'Randwick')[1]['rows'][3][0] == 3


def test_race_day_is_in_venue_time_and_unknown_venue_fails_closed(tmp_path):
    meeting, corrected, official, source = inputs(tmp_path)
    event = json.loads(source.read_bytes())
    race = json.loads((meeting / 'AU_Exotic_Shadow.json').read_bytes())['races']['1']
    race['race_start'] = '2026-12-18T22:10:00+08:00'
    event['racecardEvent'].update(competitionName='Ascot',
                                startTime=int(datetime.fromisoformat(race['race_start']).timestamp()))
    result = recovery._ra_races(official.read_bytes(), '2026-12-18', 'Randwick')[1]
    rows = recovery._result_sections(corrected.read_text())[1]
    def verify(venue, day):
        event['racecardEvent']['competitionName'] = venue
        return recovery._verify_event(json.dumps(event), day, venue, 1, race, result, rows)
    assert verify('Ascot', '2026-12-18')[0] == {4}
    with pytest.raises(ValueError, match='identity'):
        verify('Ascot', '2026-12-19')
    with pytest.raises(ValueError, match='timezone'):
        verify('Unknown Ascot Course', '2026-12-18')


@pytest.mark.parametrize('late', [False, True])
def test_deduction_risk_without_void_blocks_winning_overlay_only(tmp_path, late):
    meeting, corrected, official, source = inputs(tmp_path)
    event = json.loads(source.read_bytes())
    event['racecardEvent']['markets'][0]['selections'][-1]['result'] = 'L'
    source.write_text(json.dumps(event))
    original = meeting / 'Race_Results_Reflector.md'
    original.write_text('## Race 1\n1st: #1 Alpha\n')
    shadow = meeting / 'AU_Exotic_Shadow.json'
    raw = json.loads(shadow.read_bytes())
    raw['races']['1']['Q'][0]['combo'] = [1, 2]
    shadow.write_text(json.dumps(raw))
    if not late:
        official.write_text(official.read_text().replace('Late Scratching (Delta)', 'All clear'))
    _, overlay = recovery.recover_pending(meeting, corrected, official, {1: source}, tmp_path / 'out')
    assert [r['result'] for r in overlay['changes']] == ([] if late else ['win'])


@pytest.mark.parametrize('code', ['-4th', '未列名次（來源代碼 -4）', '未列名次（來源代碼 0）'])
def test_irregular_race_preserved_while_other_race_recovers(tmp_path, code):
    meeting, corrected, official, source = inputs(tmp_path)
    original = meeting / 'Race_Results_Reflector.md'
    for path in (original, corrected):
        path.write_text(path.read_text() + f'\n## Race 2\n{code}: #5 Echo\n')
    _, overlay = recovery.recover_pending(meeting, corrected, official, {1: source}, tmp_path / 'out')
    assert [r['result'] for r in overlay['changes']] == ['loss', 'void']
    corrected.write_text(corrected.read_text().replace(code, '4th'))
    with pytest.raises(ValueError, match='changes existing placing'):
        recovery.recover_pending(meeting, corrected, official, {1: source}, tmp_path / 'wrong')
