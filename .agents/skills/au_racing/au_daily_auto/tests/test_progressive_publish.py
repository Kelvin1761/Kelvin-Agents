"""No network: real inputs/IPC plus deterministic deployment-boundary fakes."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import au_daily_schedule as S
import au_progressive_publish as P


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("WC_AU_SCHED_LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setattr(S, "WORK_DIR", tmp_path / "work")
    monkeypatch.setattr(S, "LOG_DIR", tmp_path / "logs")


def meeting(tmp_path, name="Alpha", races=2):
    folder = tmp_path / f"2026-10-24 {name} Race 1-{races}"
    folder.mkdir(parents=True)
    for race in range(1, races + 1):
        for suffix, content in (("Logic.json", '{"horses":{}}'),
                                ("Auto_Analysis.md", "original analysis"),
                                ("Auto_Scoring.csv", "horse,score\nA,60\n")):
            (folder / f"Race_{race}_{suffix}").write_text(content)
    (folder / "odds_history.json").write_text('{}')
    return folder


def job(tmp_path, name, number):
    source = meeting(tmp_path / "source", name)
    frozen = tmp_path / "spool" / "inputs" / str(number) / source.name
    digest, size = P.freeze_meeting(source, frozen)
    return {"id": str(number), "meeting": source.name, "folder": str(frozen),
            "digest": digest, "bytes": size, "queued_at": time.time()}


def queue(root, jobs):
    P.atomic_json(root / "queue.json", {
        "review_day": "2026-10-23", "started_at": S.stamp(),
        "archived": [], "jobs": jobs})


def record_test_evidence(log, folders):
    log.step("prediction-evidence", "ok", meetings=[
        {"meeting": f.name, "snapshot": str(f)} for f in folders])
    return True


def result_ok(log):
    log.data["cloudflare_deployment"] = {"ok": True, "verified": {"ok": True}}
    log.data["dashboard_validation"] = {"ok": True}
    return True


def test_freeze_has_no_live_references_or_nested_corpus(tmp_path):
    source = meeting(tmp_path)
    history = source / "_prediction_snapshots"
    history.mkdir()
    (history / "huge.json").write_text("do not copy")
    target = tmp_path / "frozen" / source.name
    digest, size = P.freeze_meeting(source, target)
    (source / "Race_1_Auto_Analysis.md").write_text("changed by next analysis")
    assert (target / "Race_1_Auto_Analysis.md").read_text() == "original analysis"
    assert not (target / "_prediction_snapshots").exists()
    assert digest == P.meeting_digest(target)
    assert size == sum(p.stat().st_size for p in target.iterdir())


@pytest.mark.parametrize("suffix", ["Logic.json", "Auto_Analysis.md", "Auto_Scoring.csv"])
def test_incomplete_meeting_never_enters_queue(tmp_path, suffix):
    source = meeting(tmp_path)
    (source / f"Race_2_{suffix}").unlink()
    with pytest.raises(ValueError, match="incomplete"):
        P.freeze_meeting(source, tmp_path / "frozen")


def test_pending_analysis_never_enters_queue(tmp_path):
    source = meeting(tmp_path)
    (source / S.ANALYSIS_PENDING).touch()
    with pytest.raises(ValueError, match="pending"):
        P.freeze_meeting(source, tmp_path / "frozen")


def test_large_copy_fails_before_writing(tmp_path, monkeypatch):
    source = meeting(tmp_path)
    monkeypatch.setattr(P, "MAX_MEETING_BYTES", 1)
    with pytest.raises(ValueError, match="64 MiB"):
        P.freeze_meeting(source, tmp_path / "frozen")
    assert not (tmp_path / "frozen").exists()


def test_worker_coalesces_arrivals_and_keeps_prior_published_meetings(tmp_path, monkeypatch):
    root = tmp_path / "spool"
    jobs = [job(tmp_path, name, i) for i, name in enumerate(("Alpha", "Beta", "Gamma"), 1)]
    queue(root, jobs[:1])
    batches = []

    def publish(log, folders, archived, **kwargs):
        batches.append([p.name for p in folders])
        assert kwargs == {"recover_unpublished": False, "isolate_failures": True,
                          "retain_intermediates": False}
        if len(batches) == 1:
            queue(root, jobs)
            (root / "done").touch()
        return result_ok(log)

    monkeypatch.setattr(S, "step_dashboard", publish)
    assert P.run_worker(root, S, poll_seconds=0) == 0
    result = P.read_json(root / "result.json")
    assert batches == [[jobs[0]["meeting"]], [j["meeting"] for j in jobs]]
    assert len(result["published"]) == 3
    assert result["batch_count"] == result["deployment_count"] == 2
    assert result["complete"] and result["finished"]
    assert not (root / "build").exists()
    assert len(list((root / "batches").glob('*.json'))) == 2


def test_seven_arrivals_wait_for_done_including_late_seventh(tmp_path, monkeypatch):
    root = tmp_path / 'spool'
    jobs = [job(tmp_path, 'Venue' + str(i), i) for i in range(1, 8)]
    queue(root, jobs[:1])
    batches = []
    sleeps = []

    def publish(log, folders, archived, **kwargs):
        batches.append([p.name for p in folders])
        return result_ok(log)

    def advance(_):
        sleeps.append(1)
        if len(sleeps) <= 6:
            queue(root, jobs[:len(sleeps) + 1])
        if len(sleeps) == 6:
            (root / 'done').touch()

    monkeypatch.setattr(S, 'step_dashboard', publish)
    monkeypatch.setattr(P.time, 'sleep', advance)
    P.run_worker(root, S, poll_seconds=0)
    assert batches == [[jobs[0]['meeting']], [j['meeting'] for j in jobs]]
    assert P.read_json(root / 'result.json')['complete']


def test_waiting_job_is_published_after_window_without_done(tmp_path, monkeypatch):
    root = tmp_path / 'spool'
    jobs = [job(tmp_path, name, i) for i, name in enumerate(('Alpha', 'Beta'), 1)]
    queue(root, jobs[:1])
    batches = []

    def publish(log, folders, archived, **kwargs):
        batches.append([p.name for p in folders])
        if len(batches) == 1:
            jobs[1]['queued_at'] = time.time() - 61
            queue(root, jobs)
        else:
            (root / 'done').touch()
        return result_ok(log)

    monkeypatch.setenv('WC_AU_PUBLICATION_COALESCE_SECONDS', '60')
    monkeypatch.setattr(S, 'step_dashboard', publish)
    P.run_worker(root, S, poll_seconds=0)
    assert len(batches) == 2 and batches[1] == [j['meeting'] for j in jobs]


def test_failed_first_batch_retries_on_next_arrival_then_coalesces(tmp_path, monkeypatch):
    """首批失敗：第二場一到即刻再試（唔等 60 分鐘、唔等 done）；成功之後先開始合批。"""
    root = tmp_path / 'spool'
    jobs = [job(tmp_path, 'Venue' + str(i), i) for i in range(1, 5)]
    queue(root, jobs[:1])
    batches, ticks = [], []

    def publish(log, folders, archived, **kwargs):
        batches.append((len(ticks), [p.name for p in folders]))
        if len(batches) == 1:
            log.error('deploy', 'transient upload failure')
            return False
        return result_ok(log)

    def advance(_):
        ticks.append(1)
        assert len(ticks) < 20
        queue(root, jobs[:min(4, len(ticks) + 1)])
        if len(ticks) == 5:
            (root / 'done').touch()

    monkeypatch.setattr(S, 'step_dashboard', publish)
    monkeypatch.setattr(P.time, 'sleep', advance)
    P.run_worker(root, S, poll_seconds=0)
    names = [j['meeting'] for j in jobs]
    assert batches == [(0, names[:1]), (1, names[:2]), (5, names)]
    assert P.read_json(root / 'result.json')['complete']


@pytest.mark.parametrize('section', ['absent', 'meetings', 'races', 'consensus'])
def test_prune_only_skipped_when_key_absent_from_every_section(tmp_path, monkeypatch, section):
    key = '2026-10-23|Old'
    payload = {'meetings': [], 'races': {}, 'consensus': {}}
    if section == 'meetings':
        payload['meetings'] = [{'date': '2026-10-23', 'venue': 'Old', 'region': 'AU'}]
    elif section == 'races':
        payload['races'][key] = {}
    elif section == 'consensus':
        payload['consensus'][key + '|R1'] = {}
    base = tmp_path / 'live.json'
    base.write_text(json.dumps(payload))
    calls = []

    def run(cmd, **kwargs):
        calls.append(cmd)
        Path(cmd[cmd.index('--output-json') + 1]).write_text('{}')
        return 0, ''

    monkeypatch.setattr(S, 'download_live_snapshot', lambda *a: base)
    monkeypatch.setattr(S, 'run_cmd', run)
    log = S.RunLog('evening', S.date(2026, 10, 23), tmp_path / 'run.json', notify=False)
    result, drops, _ = S.build_snapshot(log, [], [key], recover_unpublished=False)
    assert drops == [key]  # final absent verification still receives the key
    assert bool(calls) == (section != 'absent')
    assert result == (base if section == 'absent' else S.WORK_DIR / 'pruned.json')


def test_failed_upload_does_not_discard_new_or_previous_jobs(tmp_path, monkeypatch):
    root = tmp_path / "spool"
    jobs = [job(tmp_path, name, i) for i, name in enumerate(("Alpha", "Beta"), 1)]
    queue(root, jobs[:1])
    batches = []

    def publish(log, folders, archived, **kwargs):
        batches.append([p.name for p in folders])
        if len(batches) == 1:
            queue(root, jobs)
            (root / "done").touch()
            log.error("deploy", "transient upload failure")
            return False
        return result_ok(log)

    monkeypatch.setattr(S, "step_dashboard", publish)
    P.run_worker(root, S, poll_seconds=0)
    result = P.read_json(root / "result.json")
    assert batches[1] == [j["meeting"] for j in jobs]
    assert result["complete"] and not result["pending"]
    assert len(result["published"]) == 2


def test_bad_meeting_is_quarantined_while_healthy_meetings_publish(tmp_path, monkeypatch):
    root = tmp_path / "spool"
    jobs = [job(tmp_path, name, i) for i, name in enumerate(("Alpha", "Bad", "Gamma"), 1)]
    queue(root, jobs)
    (root / "done").touch()

    def publish(log, folders, archived, **kwargs):
        S.reject_publication(log, folders[1], "dead-field")
        return result_ok(log)

    monkeypatch.setattr(S, "step_dashboard", publish)
    P.run_worker(root, S, poll_seconds=0)
    result = P.read_json(root / "result.json")
    assert set(result["published"]) == {jobs[0]["meeting"], jobs[2]["meeting"]}
    assert result["rejected"] == {jobs[1]["meeting"]: "dead-field"}
    assert not result["complete"]


def test_changed_frozen_input_is_rejected_before_deploy(tmp_path, monkeypatch):
    root = tmp_path / "spool"
    j = job(tmp_path, "Alpha", 1)
    (Path(j["folder"]) / "Race_1_Logic.json").write_text("changed")
    queue(root, [j])
    (root / "done").touch()
    seen = []

    def publish(log, folders, archived, **kwargs):
        seen.extend(folders)
        return result_ok(log)

    monkeypatch.setattr(S, "step_dashboard", publish)
    P.run_worker(root, S, poll_seconds=0)
    result = P.read_json(root / "result.json")
    assert not seen and not result["published"]
    assert "digest changed" in result["rejected"][j["meeting"]]


def test_unresolved_upload_is_reported_as_pending_not_success(tmp_path, monkeypatch):
    root = tmp_path / "spool"
    j = job(tmp_path, "Alpha", 1)
    queue(root, [j])
    (root / "done").touch()
    monkeypatch.setattr(S, "step_dashboard", lambda *a, **k: False)
    P.run_worker(root, S, poll_seconds=0)
    result = P.read_json(root / "result.json")
    assert not result["complete"] and result["pending"] == [j["meeting"]]


def test_empty_queue_still_publishes_archive_pruning(tmp_path, monkeypatch):
    root = tmp_path / "spool"
    queue(root, [])
    data = P.read_json(root / "queue.json")
    data["archived"] = ["2026-10-23 Old Race 1-2"]
    P.atomic_json(root / "queue.json", data)
    (root / "done").touch()
    seen = []

    def publish(log, folders, archived, **kwargs):
        seen.extend(archived)
        return result_ok(log)

    monkeypatch.setattr(S, "step_dashboard", publish)
    P.run_worker(root, S, poll_seconds=0)
    assert seen == data["archived"]
    assert P.read_json(root / "result.json")["complete"]


def wait_for(path, timeout=5):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and not path.exists():
        time.sleep(.02)
    assert path.exists()


def test_real_child_does_not_block_analysis_and_finish_drains_it(tmp_path, monkeypatch):
    stub = tmp_path / "worker.py"
    stub.write_text('''import json,sys,time
from pathlib import Path
root=Path(sys.argv[1])
(root/'entered').touch()
while not (root/'done').exists(): time.sleep(.02)
q=json.loads((root/'queue.json').read_text())
(root/'result.json').write_text(json.dumps({'complete':True,'finished':True,
    'published':{j['meeting']:j['id'] for j in q['jobs']},'batch_count':1}))
''')
    real_popen = subprocess.Popen

    def spawn(command, **kwargs):
        assert kwargs['start_new_session'] is True
        root = Path(command[command.index('--spool') + 1])
        return real_popen([sys.executable, str(stub), str(root)], **kwargs)

    monkeypatch.setattr(P.subprocess, "Popen", spawn)
    monkeypatch.setattr(S, "step_prediction_evidence", record_test_evidence)
    log = S.RunLog("evening", S.date(2026, 10, 23), tmp_path / "run.json", notify=False)
    original_work = S.WORK_DIR
    publisher = P.ProgressivePublisher(S, log, [])
    try:
        first, second = meeting(tmp_path, "Alpha"), meeting(tmp_path, "Beta")
        publisher.submit(first)
        wait_for(publisher.root / "entered")
        before = time.monotonic()
        publisher.submit(second)
        publisher.submit(second)  # Retry rounds cannot queue the same meeting twice.
        assert time.monotonic() - before < .5
        assert publisher.process.poll() is None
        assert S.WORK_DIR == original_work
        result = publisher.finish()
        assert len(result['published']) == 2 and result['complete']
        assert result['copy_seconds'] < .5
    finally:
        publisher.abort()


def test_summary_never_claims_everything_live_when_one_meeting_is_rejected():
    import au_run_summary
    text = au_run_summary.evening({
        'races_added':[{'meeting':'2026-10-24 Bad Race 1-2','races':[1,2]}],
        'cloudflare_deployment':{'ok':True,'verified':{'ok':True}},
        'publication_rejected':{'2026-10-24 Bad Race 1-2':'dead-field'},
        'progressive_publication':{'published':{'2026-10-24 Alpha Race 1-2':'1'}},
    })
    assert '部分上線' in text and 'Bad：未更新上線' in text
    assert '✅ 已上線並核實' not in text


def test_required_input_symlink_is_not_treated_as_a_frozen_file(tmp_path):
    source = meeting(tmp_path)
    logic = source / 'Race_1_Logic.json'
    logic.unlink()
    target = tmp_path / 'other.json'
    target.write_text('{}')
    logic.symlink_to(target)
    with pytest.raises(ValueError, match='incomplete'):
        P.freeze_meeting(source, tmp_path / 'frozen')


def test_abort_kills_worker_and_its_upload_descendants(tmp_path, monkeypatch):
    marker = tmp_path / 'late-upload'
    stub = tmp_path / 'worker.py'
    child = f"import time; from pathlib import Path; time.sleep(1); Path({str(marker)!r}).touch()"
    stub.write_text("import subprocess,sys,time\nfrom pathlib import Path\n"
                    + f"subprocess.Popen([sys.executable,'-c',{child!r}])\n"
                    + "Path(sys.argv[1],'entered').touch()\ntime.sleep(60)\n")
    real_popen = subprocess.Popen

    def spawn(command, **kwargs):
        root = command[command.index('--spool') + 1]
        return real_popen([sys.executable, str(stub), root], **kwargs)

    monkeypatch.setattr(P.subprocess, 'Popen', spawn)
    monkeypatch.setattr(S, 'step_prediction_evidence', record_test_evidence)
    log = S.RunLog('evening', S.date(2026,10,23), tmp_path/'run.json', notify=False)
    publisher = P.ProgressivePublisher(S, log, [])
    try:
        publisher.submit(meeting(tmp_path))
        wait_for(publisher.root/'entered')
        publisher.abort()
        assert publisher.process.poll() is not None
        time.sleep(1.1)
        assert not marker.exists()
    finally:
        publisher.abort()


def test_drain_timeout_cannot_leave_an_upload_running(tmp_path, monkeypatch):
    stub = tmp_path/'worker.py'
    stub.write_text("import time; time.sleep(60)")
    real_popen = subprocess.Popen
    monkeypatch.setattr(P.subprocess, 'Popen',
                        lambda command, **kw: real_popen([sys.executable,str(stub)], **kw))
    monkeypatch.setattr(S, 'step_prediction_evidence', record_test_evidence)
    monkeypatch.setenv('WC_AU_PUBLICATION_DRAIN_SECONDS', '.05')
    log = S.RunLog('evening', S.date(2026,10,23), tmp_path/'run.json', notify=False)
    publisher = P.ProgressivePublisher(S, log, [])
    try:
        publisher.submit(meeting(tmp_path))
        # worker 已寫低嘅拒收（完成咗嘅批次＋做緊嗰批）唔可以跟住超時一齊唔見
        P.atomic_json(publisher.root/'result.json', {'rejected': {'Beta': 'digest'}})
        (publisher.root/'batches').mkdir(exist_ok=True)
        P.atomic_json(publisher.root/'batches'/'0002.json', {'publication_rejected': {'Gamma': 'dead field'}})
        result = publisher.finish()
        assert result['timeout'] and not result['complete']
        assert 'deadline' in result['worker_error']
        assert result['pending'] == [publisher.queue['jobs'][0]['meeting']]
        assert log.data['publication_rejected'] == {'Beta': 'digest', 'Gamma': 'dead field'}
        assert publisher.process.poll() is not None
    finally:
        publisher.abort()


@pytest.mark.parametrize('died_before_finish', [True, False])
def test_dead_worker_still_hands_back_its_rejections(tmp_path, monkeypatch, died_before_finish):
    stub = tmp_path/'worker.py'
    stub.write_text("import time; time.sleep(%s); raise SystemExit(3)" % (0 if died_before_finish else 1.5))
    real_popen = subprocess.Popen
    monkeypatch.setattr(P.subprocess, 'Popen',
                        lambda command, **kw: real_popen([sys.executable,str(stub)], **kw))
    monkeypatch.setattr(S, 'step_prediction_evidence', record_test_evidence)
    log = S.RunLog('evening', S.date(2026,10,23), tmp_path/'run.json', notify=False)
    publisher = P.ProgressivePublisher(S, log, [])
    try:
        publisher.submit(meeting(tmp_path))
        (publisher.root/'batches').mkdir(exist_ok=True)
        P.atomic_json(publisher.root/'batches'/'0001.json', {'publication_rejected': {'Gamma': 'dead field'}})
        if died_before_finish:
            publisher.process.wait(timeout=20)
            with pytest.raises(RuntimeError, match='exited before'):
                publisher.finish()
        else:
            assert publisher.finish()['complete'] is False
        assert log.data['publication_rejected'] == {'Gamma': 'dead field'}
    finally:
        publisher.abort()


def test_owner_death_stops_orphaned_publisher_and_descendants(tmp_path):
    marker = tmp_path/'late-upload'
    pidfile = tmp_path/'worker.pid'
    module_dir = str(Path(P.__file__).parent)
    upload = f"import time; from pathlib import Path; time.sleep(1.2); Path({str(marker)!r}).touch()"
    worker = (f"import sys,os,threading,subprocess,time; sys.path.insert(0,{module_dir!r}); "
              "from au_progressive_publish import guard_owner; "
              "threading.Thread(target=guard_owner,args=(int(sys.argv[1]),.02),daemon=True).start(); "
              f"subprocess.Popen([sys.executable,'-c',{upload!r}]); "
              "time.sleep(60)")
    owner = ("import subprocess,sys,os,time; from pathlib import Path; "
             f"p=subprocess.Popen([sys.executable,'-c',{worker!r},str(os.getpid())],start_new_session=True); "
             f"Path({str(pidfile)!r}).write_text(str(p.pid)); time.sleep(60)")
    process = subprocess.Popen([sys.executable,'-c',owner], stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, start_new_session=True)
    try:
        wait_for(pidfile)
        time.sleep(.1)
        process.kill()  # Simulate a hard scheduler crash, bypassing finally.
        process.communicate(timeout=3)
        time.sleep(1.3)
        assert not marker.exists()
    finally:
        if process.poll() is None:
            process.kill()
        process.wait()
        if pidfile.exists():
            try:
                os.killpg(int(pidfile.read_text()), 9)
            except ProcessLookupError:
                pass


def test_done_barrier_cannot_skip_a_last_concurrent_queue_update(tmp_path, monkeypatch):
    root = tmp_path/'spool'
    jobs = [job(tmp_path,name,i) for i,name in enumerate(('Alpha','Beta'),1)]
    queue(root,jobs[:1])
    original_read = P.read_json
    reads = []

    def racing_read(path, default=None):
        data = original_read(path,default)
        if path.name == 'queue.json':
            reads.append(1)
            if len(reads) == 2:
                queue(root,jobs)
                (root/'done').touch()
                # The just-completed read still observes the previous version.
        return data

    monkeypatch.setattr(P,'read_json',racing_read)
    monkeypatch.setattr(S,'step_dashboard',lambda log,*a,**k: result_ok(log))
    P.run_worker(root,S,poll_seconds=0)
    result = original_read(root/'result.json')
    assert result['complete'] and len(result['published']) == 2


def test_freeze_can_use_immutable_evidence_instead_of_mutable_live_folder(tmp_path):
    source = meeting(tmp_path)
    evidence = tmp_path/'prediction-snapshot'
    shutil = __import__('shutil')
    shutil.copytree(source,evidence)
    (source/'Race_1_Auto_Analysis.md').write_text('mutated after evidence registration')
    target = tmp_path/'frozen'/source.name
    P.freeze_meeting(evidence,target,meeting_name=source.name)
    assert (target/'Race_1_Auto_Analysis.md').read_text() == 'original analysis'


def test_changed_evidence_manifest_hash_is_rejected(tmp_path):
    import hashlib
    source = meeting(tmp_path)
    file = source/'Race_1_Logic.json'
    (source/'manifest.json').write_text(json.dumps({'files':[
        {'name':file.name,'sha256':hashlib.sha256(file.read_bytes()).hexdigest()}]}))
    file.write_text('corrupted after prediction registration')
    with pytest.raises(ValueError,match='evidence hash changed'):
        P.freeze_meeting(source,tmp_path/'frozen')


def test_parent_rejects_a_finished_result_that_omits_a_queued_meeting(tmp_path, monkeypatch):
    stub = tmp_path/'worker.py'
    stub.write_text('pass')
    real_popen = subprocess.Popen
    monkeypatch.setattr(P.subprocess, 'Popen',
                        lambda command, **kw: real_popen([sys.executable,str(stub)], **kw))
    monkeypatch.setattr(S, 'step_prediction_evidence', record_test_evidence)
    log = S.RunLog('evening', S.date(2026,10,23), tmp_path/'run.json', notify=False)
    publisher = P.ProgressivePublisher(S, log, [])
    source = meeting(tmp_path)
    publisher.submit(source)
    # An apparently successful but incomplete child receipt cannot authorize all-live.
    P.atomic_json(publisher.root/'result.json',
                  {'finished':True,'complete':True,'published':{}})
    monkeypatch.setattr(publisher, '_start', lambda: None)
    result = publisher.finish()
    assert not result['complete'] and result['pending'] == [source.name]


def test_live_timetable_is_frozen_with_the_evidence_snapshot(tmp_path):
    """2026-11-03：快照冇 Race_Start_Times.json，晚更每次合併都洗走 dashboard 開跑時間。"""
    import shutil
    source = meeting(tmp_path)
    evidence = tmp_path / 'prediction-snapshot'
    shutil.copytree(source, evidence)
    timetable = source / S.RACE_START_TIMES_FILE
    timetable.write_text('{"races": {"1": 1793676300, "2": 1793680440}}')
    (source / 'Race_1_Auto_Analysis.md').write_text('mutated after evidence registration')
    target = tmp_path / 'frozen' / source.name
    digest, _size = P.freeze_meeting(evidence, target, meeting_name=source.name,
                                     live_extras=(timetable,))
    assert (target / S.RACE_START_TIMES_FILE).read_text() == timetable.read_text()
    assert (target / 'Race_1_Auto_Analysis.md').read_text() == 'original analysis'
    assert digest == P.meeting_digest(target), 'publish_batch would reject the job'


def test_missing_live_timetable_is_not_an_error(tmp_path):
    source = meeting(tmp_path)
    target = tmp_path / 'frozen' / source.name
    P.freeze_meeting(source, target, live_extras=(source / S.RACE_START_TIMES_FILE,))
    assert not (target / S.RACE_START_TIMES_FILE).exists()


def test_submit_freezes_the_live_timetable(tmp_path, monkeypatch):
    import shutil
    source = meeting(tmp_path)
    evidence = tmp_path / 'evidence' / source.name
    shutil.copytree(source, evidence)
    (source / S.RACE_START_TIMES_FILE).write_text('{"races": {"1": 1793676300}}')

    def evidence_receipt(log, folders):
        log.step("prediction-evidence", "ok", meetings=[
            {"meeting": f.name, "snapshot": str(evidence)} for f in folders])
        return True

    monkeypatch.setattr(S, 'step_prediction_evidence', evidence_receipt)
    log = S.RunLog('evening', S.date(2026, 11, 3), tmp_path / 'run.json', notify=False)
    publisher = P.ProgressivePublisher(S, log, [])
    monkeypatch.setattr(publisher, '_start', lambda: None)
    publisher.submit(source)
    frozen = Path(publisher.queue['jobs'][0]['folder'])
    assert (frozen / S.RACE_START_TIMES_FILE).exists()
    assert P.meeting_digest(frozen) == publisher.queue['jobs'][0]['digest']


def test_cleanup_retains_recent_six_and_undrained(tmp_path):
    import json
    import os
    now = 2_000_000_000
    for i in range(10):
        folder = tmp_path / str(i)
        folder.mkdir()
        (folder / 'done').touch()
        (folder / 'queue.json').write_text(json.dumps({'jobs': [{'id': '1', 'meeting': 'M'}]}))
        (folder / 'result.json').write_text(json.dumps({'finished': True, 'complete': True, 'published': {'M': '1'}}))
        os.utime(folder, (now - 400000 - i, now - 400000 - i))
    (tmp_path / '8' / 'done').unlink()
    P.cleanup_completed_spools(tmp_path, tmp_path / '9', now=now)
    assert all((tmp_path / str(i)).exists() for i in list(range(6)) + [8, 9])
    assert not (tmp_path / '6').exists() and not (tmp_path / '7').exists()


def test_cleanup_failure_is_nonfatal(tmp_path, monkeypatch, caplog):
    import json
    import os
    for i in range(7):
        folder = tmp_path / str(i)
        folder.mkdir()
        (folder / 'done').touch()
        (folder / 'queue.json').write_text(json.dumps({'jobs': []}))
        (folder / 'result.json').write_text(json.dumps({'finished': True, 'complete': True, 'published': {}}))
        os.utime(folder, (100 + i, 100 + i))
    def fail(path):
        raise OSError('denied')
    monkeypatch.setattr(P.shutil, 'rmtree', fail)
    P.cleanup_completed_spools(tmp_path, tmp_path / '6', now=1000000)
    assert 'denied' in caplog.text


def test_cleanup_never_follows_symlinks(tmp_path):
    import json
    import os
    outside = tmp_path / 'outside'
    outside.mkdir()
    (outside / 'keep.txt').write_text('x')
    base = tmp_path / 'base'
    base.mkdir()
    for i in range(8):
        folder = base / str(i)
        folder.mkdir()
        (folder / 'queue.json').write_text(json.dumps({'jobs': []}))
        (folder / 'result.json').write_text(json.dumps({'finished': True, 'complete': True, 'published': {}}))
        os.utime(folder, (100 + i, 100 + i))
    # 7: real done marker; 6: done marker is a symlink -> must be kept.
    (base / '0' / 'done').touch()
    (base / '1' / 'done').symlink_to(outside / 'keep.txt')
    for i in range(2, 8):
        (base / str(i) / 'done').touch()
    for i in range(8):
        os.utime(base / str(i), (100 + i, 100 + i))
    P.cleanup_completed_spools(base, base / '7', now=10_000_000)
    assert not (base / '0').exists()
    assert (base / '1').exists()
    assert (outside / 'keep.txt').exists()


def test_cleanup_ignores_linked_base_and_non_regular_evidence(tmp_path):
    import json
    import os
    base = tmp_path / 'base'
    base.mkdir()
    for i in range(8):
        folder = base / str(i)
        folder.mkdir()
        (folder / 'done').touch()
        (folder / 'queue.json').write_text(json.dumps({'jobs': []}))
        (folder / 'result.json').write_text(json.dumps({'finished': True, 'complete': True, 'published': {}}))
    # 1: result.json is a FIFO -> must be kept without reading (would block).
    (base / '1' / 'result.json').unlink()
    os.mkfifo(base / '1' / 'result.json')
    for i in range(8):
        os.utime(base / str(i), (100 + i, 100 + i))
    # Linked base: spool 0 is eligible, yet nothing may be removed through the link.
    link = tmp_path / 'linked'
    link.symlink_to(base, target_is_directory=True)
    P.cleanup_completed_spools(link, link / '7', now=10_000_000)
    assert (base / '0').exists()
    # Real base: 0 removed, FIFO spool 1 kept.
    P.cleanup_completed_spools(base, base / '7', now=10_000_000)
    assert not (base / '0').exists()
    assert (base / '1').exists()

@pytest.mark.parametrize('contents', [None, '{broken', json.dumps({'published': {}}),
                                      json.dumps({'published': {}, 'rejected': {'Alpha': None}})])
def test_timeout_missing_or_corrupt_result_fails_closed(tmp_path, monkeypatch, contents):
    log = S.RunLog('evening', S.date(2026, 10, 23), tmp_path / 'run.json', notify=False)
    publisher = P.ProgressivePublisher(S, log, [])
    publisher.queue['jobs'] = [{'id': '1', 'meeting': 'Alpha'}]
    process = Mock(returncode=-15)
    publisher.process = process
    monkeypatch.setattr(publisher, '_start', lambda: None)
    monkeypatch.setattr(publisher, 'abort', lambda: None)
    monkeypatch.setenv('WC_AU_PUBLICATION_DRAIN_SECONDS', '0')
    if contents is not None:
        (publisher.root / 'result.json').write_text(contents)
    result = publisher.finish()
    assert result['timeout'] and not result['complete']
    assert not result.get('published')
    assert result['pending'] == ['Alpha']
    assert '未確認上網：Alpha' in str(log.data['errors'])


def test_timeout_pending_is_derived_from_exact_job_ids(tmp_path, monkeypatch):
    log = S.RunLog('evening', S.date(2026, 10, 23), tmp_path / 'run.json', notify=False)
    publisher = P.ProgressivePublisher(S, log, [])
    publisher.queue['jobs'] = [{'id': '1', 'meeting': 'Alpha'}, {'id': '2', 'meeting': 'Beta'}]
    publisher.process = Mock(returncode=-15)
    monkeypatch.setattr(publisher, '_start', lambda: None)
    monkeypatch.setattr(publisher, 'abort', lambda: None)
    monkeypatch.setenv('WC_AU_PUBLICATION_DRAIN_SECONDS', '0')
    P.atomic_json(publisher.root / 'result.json', {
        'published': {'Alpha': '1', 'Beta': 'old'}, 'pending': ['Alpha'], 'rejected': {}})
    result = publisher.finish()
    assert result['pending'] == ['Beta']
    assert result['published'] == {'Alpha': '1'}
    assert result['timeout'] and not result['complete']
    text = str(log.data['errors'])
    assert '已確認上網：Alpha' in text and '未確認上網：Beta' in text
