"""An unchanged companion to a refreshed race must keep its existing pointer."""
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import au_daily_schedule as scheduler
import au_research_evidence as evidence
import au_race_versions as versions


@pytest.fixture
def case(tmp_path, monkeypatch):
    folder = tmp_path / '2026-12-20 Test Race 1-2'
    folder.mkdir()
    snap = versions.prediction_snapshot_dir(folder, '_prediction_snapshots') / 'old'
    snap.mkdir(parents=True)
    clock = datetime(2026, 12, 20, 0, 45, tzinfo=timezone.utc)
    off = clock + timedelta(hours=1)
    start = int(off.timestamp())
    runners = {'1': {'horse_name':'Alpha', 'python_auto': {'rank':1,'ability_score':64.61}},
               '2': {'horse_name':'Beta', 'python_auto': {'rank':2,'ability_score':52.86}}}
    sealed = {'races': {'2':off.isoformat()}, 'decision_at':clock.isoformat(), 'missing':[]}
    docs = {'Race_2_Logic.json':json.dumps({'horses':runners}), 'Race_2_Auto_Scoring.csv':'scores',
            'Race_2_Auto_Analysis.md':'analysis', 'Race_Start_Times.sealed.json':json.dumps(sealed)}
    files = []
    for name, text in docs.items():
        (snap / name).write_text(text)
        (folder / name).write_text(text)
        files.append({'name':name, 'sha256':hashlib.sha256(text.encode()).hexdigest()})
    manifest = {'append_only':True, 'domain':'au', 'event_id':folder.name, 'created_at':clock.isoformat(),
                'recommendations':[], 'files':files}
    (snap/'manifest.json').write_text(json.dumps(manifest))
    digest = hashlib.sha256((snap/'manifest.json').read_bytes()).hexdigest()
    record = dict(meeting=folder.name, race=2, snapshot_name='old', prediction_id='published',
                  captured_at=clock.isoformat(), manifest_sha=digest)
    (folder/'Race_Start_Times.json').write_text(json.dumps({'races': {'2':start}}))
    index = Mock()
    index.get_published.return_value = record
    row = {'race_number':2, 'start_time':start, 'horses_count':2, 'horses':[
        {'horse_number':1,'horse_name':'Alpha','rank':1,'ability_score':64.6},
        {'horse_number':2,'horse_name':'Beta','rank':2,'ability_score':52.9}]}
    entry = {'meeting':{'region':'au','venue':'Test','date':'2026-12-20','analysts':['Kelvin']},
             'races_by_analyst':{'Kelvin':[row]}}
    monkeypatch.setattr(evidence, 'validate_snapshot_projection', lambda *args: [2])
    return folder, snap, index, record, row, entry


def test_prior_is_read_twice_and_never_advanced(case):
    folder, _, index, _, _, entry = case
    versions.check_carried_race(index, folder, 2, entry)
    assert index.get_published.call_count == 2
    assert not index.publish.called and not index.write_candidate.called


@pytest.mark.parametrize('mode', ['missing','replaced','manifest','clock','source','local','rank','score',
                                  'name','number','bad_rank','live_start','duplicate','projection'])
def test_missing_or_changed_input_retains_warning(case, mode, monkeypatch):
    folder, snap, index, record, row, entry = case
    if mode == 'missing':
        index.get_published.return_value = None
    if mode == 'replaced':
        index.get_published.side_effect = [record, dict(record, prediction_id='new')]
    if mode == 'manifest':
        (snap/'manifest.json').write_bytes(b'{}')
    if mode == 'clock':
        (snap/'Race_Start_Times.sealed.json').write_bytes(b'{}')
    if mode == 'source':
        (snap/'Race_2_Logic.json').write_bytes(b'{}')
    if mode == 'local':
        (folder/'Race_2_Auto_Scoring.csv').write_bytes(b'changed')
    if mode == 'live_start':
        row['start_time'] += 5
    if mode == 'duplicate':
        entry['races_by_analyst']['Kelvin'].append(row)
    if mode == 'projection':
        monkeypatch.setattr(evidence, 'validate_snapshot_projection', lambda *args: [1])
    for marker, k, v in [('rank','rank',2),('bad_rank','rank',True),('score','ability_score',64.7),
                         ('name','horse_name','Gamma'), ('number','horse_number',2)]:
        if mode == marker:
            row['horses'][0][k] = v
    with pytest.raises(ValueError):
        versions.check_carried_race(index, folder, 2, entry)
    assert not index.publish.called


@pytest.mark.parametrize('changed,expected_prior', [([1],True),([1,2],False),([],False),([True],False)])
def test_only_unchanged_race_in_a_proven_partial_refresh_can_reuse(case, changed, expected_prior, monkeypatch):
    folder, _, index, record, row, entry = case
    monkeypatch.setattr(scheduler,'SHADOW_ONLY',True)
    monkeypatch.setattr(versions, 'RaceVersions', lambda *a, **kw: index)
    log = SimpleNamespace(data={'au_shadow_receipts':[{'meeting':folder.name,'races':[{'race':1}]}],
                                'per_race_refreshed':{folder.name:changed}}, warn=Mock())
    scheduler._shadow_publish(log,[folder],{'races':{scheduler.archive_dashboard_key(folder.name):entry}})
    seen = log.data['au_race_versions_shadow']
    assert seen['errors'] == int(not expected_prior)
    assert seen.get('prior_verified',0) == int(expected_prior)
    assert not index.publish.called


@pytest.mark.parametrize('key,bad', [
    ('date','2026-12-19'), ('region','hkjc'), ('venue','Elsewhere'), ('analysts',['other'])])
def test_prior_needs_deployed_meeting_and_analyst_identity(case, key, bad):
    folder, _, index, _, _, entry = case
    entry['meeting'][key] = bad
    with pytest.raises(ValueError):
        versions.check_carried_race(index, folder, 2, entry)


@pytest.mark.parametrize("change", [
    None, "venue", "analyst", "name", "rank", "score", "start", "receipt_clock",
    "receipt_hash", "changed_id", "duplicate", "unexpected_input"])
def test_new_candidate_requires_matching_deployed_row(case, tmp_path, monkeypatch, change):
    folder, _, _, record, row, entry = case
    index = versions.RaceVersions(tmp_path / 'versions.sqlite')
    captured = datetime.fromisoformat(record['captured_at'])
    start = datetime.fromtimestamp(row['start_time'], timezone.utc)
    index.write_candidate(folder, 2, 'candidate', 'old', record['manifest_sha'], captured, start_at=start)
    monkeypatch.setattr(versions, 'RaceVersions', lambda *a, **kw: index)
    monkeypatch.setattr(versions, '_now_utc', lambda: captured)
    monkeypatch.setattr(scheduler, 'SHADOW_ONLY', True)
    names = [f'Race_2_{x}' for x in ('Logic.json','Auto_Analysis.md','Auto_Scoring.csv')]
    hashes = {n:hashlib.sha256((folder/n).read_bytes()).hexdigest() for n in names}
    item = {'race':2,'prediction_id':'candidate','expected_id':None,'start_at':start.isoformat(),
            'input_hashes':hashes, 'manifest_sha256':record['manifest_sha']}
    if change == "venue":
        entry['meeting']['venue'] = 'Elsewhere'
    elif change == "analyst":
        entry['races_by_analyst']['fake'] = entry['races_by_analyst'].pop('Kelvin')
        entry['meeting']['analysts'] = ['fake']
    elif change == "name":
        row['horses'][0]['horse_name'] = 'Other'
    elif change == "rank":
        row['horses'][1]['rank'] = 1
    elif change == "score":
        row['horses'][0]['ability_score'] = 63.6
    elif change == "start":
        row['start_time'] += 1
    elif change == "receipt_clock":
        item['start_at'] = captured.isoformat()
    elif change == "receipt_hash":
        item['manifest_sha256'] = '0' * 64
    elif change == "changed_id":
        item['prediction_id'] = 'other'
    elif change == "duplicate":
        entry['races_by_analyst']['Kelvin'].append(row)
    elif change == "unexpected_input":
        hashes['../missing'] = hashes.pop(names[0])
    log = SimpleNamespace(data={'au_shadow_receipts':[{'meeting':folder.name,'races':[item]}]},warn=Mock())
    scheduler._shadow_publish(log,[folder],{'races':{scheduler.archive_dashboard_key(folder.name):entry}})
    if change is None:
        assert index.get_published(folder.name, 2)['prediction_id'] == 'candidate'
        assert not log.warn.called
    else:
        assert index.get_published(folder.name, 2) is None
        assert log.data['au_race_versions_shadow']['errors'] == 1
