"""An active journal or a later recovery drill cannot erase an earlier failure."""
from datetime import datetime
import json
import os
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import job_freshness as jobs
import offsite_receipt as read

LABEL = 'central-wong-choi.offsite-backup'
NOW = datetime.fromisoformat("2026-12-20T07:45:00+11:00").timestamp()


@pytest.fixture
def site(tmp_path, monkeypatch):
    monkeypatch.setattr(jobs, "control_root", lambda: tmp_path)
    monkeypatch.setattr(jobs, "sleep_windows", lambda: [])
    monkeypatch.setitem(jobs.REGISTRY, LABEL, ([str(tmp_path/"runs/central/*/offsite-backup/attempt-*.json"),
                                               str(tmp_path/"offsite_backup_state.json")],30))
    monkeypatch.setattr(jobs, "PLIST_DIR", tmp_path)
    return tmp_path


def receipt(site, which, state='ok', day='2026-12-20', change=None):
    path = site / 'runs' / 'central' / day / 'offsite-backup' / f'attempt-{which}.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = dict(state=state, status=state, started_at=day+'T04:00:00+11:00')
    if state != 'running':
        doc['completed_at'] = day+'T04:42:00+11:00'
    if change:
        doc.update(change)
    path.write_text(json.dumps(doc))
    return path


def test_recent_failed_attempt_stands_even_when_journal_and_a_drill_are_newer(site):
    receipt(site,1,day="2026-12-19")
    failed = receipt(site,2,'failed',change={'error':'synthetic-private'})
    os.utime(failed,(NOW-6*3600,NOW-6*3600))
    (site/'offsite_backup_state.json').write_text(json.dumps({'last_drill':{'ok':True}}))
    summary = read.latest(site,NOW)
    assert 'synthetic-private' not in str(summary)
    assert summary['state']=='failed' and summary['path']==str(failed)
    assert jobs.check(LABEL,NOW)['age_hours']==3.05
    assert jobs.classify(LABEL,0,NOW)[0]=='bad'


def test_numeric_attempt_order_beats_rewritten_older_file(site):
    receipt(site,10)
    receipt(site,9,'failed')
    assert jobs.check(LABEL,NOW)['state']=='ok'
    assert jobs.classify(LABEL,0,NOW)[0]=='ok'
    receipt(site,11,'running')
    assert jobs.check(LABEL,NOW)['state']=='running'
    assert jobs.classify(LABEL,1,NOW)[0]!='ok'


@pytest.mark.parametrize('bad', [
    {'status':'failed'}, {'started_at':'2026-12-20T04:00:00'}, {'completed_at':None},
    {'started_at':'2026-12-19T04:00:00+11:00'}, {'completed_at':'2026-12-20T03:00:00+11:00'},
    {'completed_at':'2026-12-20T08:00:00+11:00'}, {'error':'sensitive'}])
def test_incoherent_receipt_cannot_fall_back_to_older_success(site,bad):
    receipt(site,1)
    receipt(site,2,change=bad)
    assert read.latest(site,NOW)=={'state':'invalid'}
    assert jobs.classify(LABEL,0,NOW)[0]=='bad'


def test_invalid_damaged_and_redirected_attempts_do_not_leak(site):
    original = receipt(site,1)
    new = receipt(site,2)
    raw = new.read_text()
    for data in ('{',raw.replace('{"state":', '{"state":"failed","state":'), ' '*1048577):
        new.write_text(data)
        assert read.latest(site,NOW)=={'state':'invalid'}
    new.unlink()
    new.symlink_to(original)
    assert read.latest(site,NOW)=={'state':'invalid'}


def test_state_only_install_uses_success_time_never_mtime(site):
    assert read.latest(site,NOW) is None
    state = site/'offsite_backup_state.json'
    state.write_text(json.dumps({'last_success':'2026-12-17T05:00:00+11:00'}))
    os.utime(state,(NOW,NOW))
    assert not jobs.check(LABEL,NOW)['fresh']
    state.write_text(json.dumps({'last_success':'2026-12-20T07:30:00'}))
    assert jobs.classify(LABEL,0,NOW)[0]=='bad'


@pytest.mark.parametrize("exit_code", [None, 0, 1])
def test_unfinished_is_not_evidence_of_success_regardless_of_exit_code(site, exit_code):
    receipt(site, 1, "failed")
    receipt(site, 2, "running")
    assert jobs.classify(LABEL, exit_code, NOW)[0] == "warn"
    assert jobs.classify(LABEL, exit_code, NOW+31*3600)[0] == "bad"


def test_unrelated_empty_date_directory_has_no_effect_but_bad_attempt_date_does(site):
    receipt(site, 1)
    (site / "runs/central/2026-13-01").mkdir()
    assert read.latest(site, NOW)["state"] == "ok"
    receipt(site, 2, day="2026-13-01")
    assert read.latest(site, NOW) == {"state": "invalid"}
