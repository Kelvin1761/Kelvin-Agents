import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location('ops_offsite', ROOT / '.agents/scripts/offsite_backup.py')
ob = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ob)


def test_restore_path_marker(monkeypatch, tmp_path):
    old = '/Users/old'
    new = tmp_path / 'new'
    root = tmp_path / 'restore'
    (root / 'home').mkdir(parents=True)
    (root / '_manifest.json').write_text(json.dumps({'home': old, 'items': {'home': old}}))
    (root / 'home/.wongchoi_au_data_root').write_text(old + '/data\n')
    (root / 'home/.wongchoi_notify.env').write_text('TEXT=' + old + '/data\n')
    monkeypatch.setattr(ob, 'HOME', new)
    ob.place_system(root)
    assert (new / '.wongchoi_au_data_root').read_text() == str(new) + '/data\n'
    assert (new / '.wongchoi_notify.env').read_text() == 'TEXT=' + old + '/data\n'
    assert ob.place_system(root)['skipped_existing'] == 2


def test_backup_and_verify(tmp_path):
    script = (ROOT / '備份.sh').read_text()
    start = script.index('check_disk() {')
    end = script.index('check_disk "${SOURCES[@]}" || exit 1', start)
    script = script[:start] + 'check_disk() { return 0; }\n' + script[end:]
    script = script.replace('DISK="/Volumes/Kelvin Hardisk 1"', f'DISK="{tmp_path}/disk"')
    script = script.replace('"/Users/imac/Antigravity-repo"', f'"{tmp_path}/src"').replace('"/Users/imac/WongChoiData"', f'"{tmp_path}/src2"')
    script = script.replace('python3 .agents/skills/central_wong_choi/scripts/central_wong_choi.py', 'true')
    p = tmp_path / 'backup.sh'; p.write_text(script)
    (tmp_path / 'src').mkdir(); (tmp_path / 'src2').mkdir()
    binpath = tmp_path / 'bin'; binpath.mkdir()
    rsync = binpath / 'rsync'; rsync.write_text('#!/bin/sh\nexit "${MOCK_RC:-0}"\n'); rsync.chmod(0o755)
    env = dict(os.environ, PATH=str(binpath) + ':' + os.environ['PATH'])
    marker = tmp_path / 'disk/Antigravity-Backup/.last_backup'
    proc = subprocess.run(['bash', str(p)], env=dict(env, MOCK_RC='23'), capture_output=True, text=True)
    assert proc.returncode != 0 and not marker.exists()
    # 24 = 備份途中有暫存檔消失，其他照抄齊，屬正常
    assert subprocess.run(['bash', str(p)], env=dict(env, MOCK_RC='24'), capture_output=True).returncode == 0
    assert marker.exists(); marker.unlink()
    assert subprocess.run(['bash', str(p)], env=env, capture_output=True).returncode == 0
    assert marker.exists()
    assert subprocess.run(['bash', str(p), '--verify'], env=env, capture_output=True).returncode != 0
    for name in ('src', 'src2'): (marker.parent / name).mkdir()
    assert subprocess.run(['bash', str(p), '--verify'], env=env, capture_output=True).returncode == 0
    proc = subprocess.run(['bash', str(p), '--verify'], env=dict(env, MOCK_RC='23'), capture_output=True, text=True)
    assert proc.returncode != 0 and 'rsync' in proc.stdout


def test_backup_reports_when_last_backup_time_cannot_be_written(tmp_path):
    """I473：rsync 全部成功但寫唔到 .last_backup → 要報錯、exit 非 0；寫得到就照舊 exit 0。"""
    script = (ROOT / '備份.sh').read_text()
    start = script.index('check_disk() {')
    end = script.index('check_disk "${SOURCES[@]}" || exit 1', start)
    script = script[:start] + 'check_disk() { return 0; }\n' + script[end:]
    script = script.replace('DISK="/Volumes/Kelvin Hardisk 1"', f'DISK="{tmp_path}/disk"')
    script = script.replace('"/Users/imac/Antigravity-repo"', f'"{tmp_path}/src"').replace('"/Users/imac/WongChoiData"', f'"{tmp_path}/src2"')
    script = script.replace('python3 .agents/skills/central_wong_choi/scripts/central_wong_choi.py', 'true')
    p = tmp_path / 'backup.sh'; p.write_text(script)
    (tmp_path / 'src').mkdir(); (tmp_path / 'src2').mkdir()
    binpath = tmp_path / 'bin'; binpath.mkdir()
    rsync = binpath / 'rsync'; rsync.write_text('#!/bin/sh\nexit 0\n'); rsync.chmod(0o755)
    env = dict(os.environ, PATH=str(binpath) + ':' + os.environ['PATH'])
    marker = tmp_path / 'disk/Antigravity-Backup/.last_backup'
    # 正例：寫得到 → exit 0，有時間
    ok = subprocess.run(['bash', str(p)], env=env, capture_output=True, text=True)
    assert ok.returncode == 0 and marker.read_text().strip(), ok.stdout + ok.stderr
    assert '寫唔到備份時間' not in ok.stderr
    # 反例：.last_backup 位置係資料夾（寫唔落）→ 報錯兼 exit 非 0，唔准再印「已記錄」
    marker.unlink(); marker.mkdir()
    bad = subprocess.run(['bash', str(p)], env=env, capture_output=True, text=True)
    assert bad.returncode != 0, bad.stdout
    assert '寫唔到備份時間' in bad.stderr
    assert '備份時間記錄喺' not in bad.stdout
    assert '✅ 完成' not in bad.stdout


@pytest.mark.skipif(not Path('/bin/zsh').exists(), reason='排程腳本用 zsh')
def test_sunday_drill_still_runs_after_incomplete_backup(tmp_path):
    """I477：星期日已發布但有遺漏（exit 3，例如有資料夾讀唔到）都照做演練兼標明；退出碼照跟備份。
    反例：平日唔演練；備份成功就唔加標記；演練失敗就跟演練失敗。"""
    rel = Path('.agents/skills/central_wong_choi/scripts/run_offsite_backup.sh')
    script = tmp_path / rel
    script.parent.mkdir(parents=True)
    script.write_text((ROOT / rel).read_text())
    (tmp_path / '.agents/scripts').mkdir(parents=True)
    fake_py = tmp_path / 'fake_python'
    fake_py.write_text('#!/bin/sh\necho "$@" >> "$CALLS"\n'
                       'if [ "$2" = run ]; then case " $* " in *" --partial-exit-code "*) exit "${RUN_RC:-0}";; *) exit 99;; esac; fi\n[ "$2" = drill ] && exit "${DRILL_RC:-0}"\nexit 0\n')
    wc = tmp_path / '.agents/scripts/wc_python.sh'
    wc.write_text(f'#!/bin/sh\necho "{fake_py}"\n')
    for path in (fake_py, wc):
        path.chmod(0o755)

    def run(weekday, run_rc, drill_rc=0):
        calls = tmp_path / f'calls-{weekday}-{run_rc}-{drill_rc}'
        proc = subprocess.run(['/bin/zsh', str(script)], capture_output=True, text=True,
                              env=dict(os.environ, CALLS=str(calls), RUN_RC=str(run_rc), DRILL_RC=str(drill_rc),
                                       WC_OFFSITE_WEEKDAY=str(weekday)))
        return proc, calls.read_text().splitlines()

    # 磁碟不足及撞鎖都返回 2，唔可以誤當已發布嘅部分備份。
    proc, calls = run(7, 2)
    assert proc.returncode == 2 and [c.split()[1] for c in calls] == ['run']
    proc, calls = run(7, 3)
    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert any(c.split()[1] == 'drill' and '--backup-incomplete' in c.split() for c in calls), calls
    assert '照做可做嘅還原演練' in proc.stdout
    proc, calls = run(7, 0)
    assert proc.returncode == 0 and len(calls) == 2
    assert '--backup-incomplete' not in calls[1].split() and '照做可做嘅還原演練' not in proc.stdout
    proc, calls = run(3, 3)
    assert proc.returncode == 2 and [c.split()[1] for c in calls] == ['run']
    proc, calls = run(7, 3, drill_rc=1)
    assert proc.returncode == 1 and len(calls) == 2


def test_drill_failure_warning():
    script = (ROOT / '健康.sh').read_text().split("<<'PYOFF'\n", 1)[1].split('\nPYOFF', 1)[0]
    data = {'configured': True, 'fresh': True, 'last_drill_ok': False, 'drill_overdue': False}
    result = subprocess.run([sys.executable, '-', json.dumps(data)], input=script, text=True, capture_output=True)
    assert result.returncode == 10


def test_health_labels_drill_done_after_incomplete_backup():
    """I477：健康檢查標明演練係喺備份未完全成功嗰日做；正常演練唔標，紅黃燈唔變。"""
    script = (ROOT / '健康.sh').read_text().split("<<'PYOFF'\n", 1)[1].split('\nPYOFF', 1)[0]
    base = {'configured': True, 'fresh': True, 'last_drill_ok': True, 'drill_overdue': False}
    for flag, shown in ((True, True), (False, False)):
        result = subprocess.run([sys.executable, '-', json.dumps(base | {'last_drill_backup_incomplete': flag})],
                                input=script, text=True, capture_output=True)
        assert result.returncode == 0, result.stdout
        assert ('當日備份未完全成功' in result.stdout) is shown


def test_marker_interrupted_before_replace_is_retryable(monkeypatch, tmp_path):
    root = tmp_path / 'restore'; (root / 'home').mkdir(parents=True)
    (root / '_manifest.json').write_text(json.dumps({'home': '/Users/old', 'items': {'home': '/Users/old'}}))
    (root / 'home/.wongchoi_data_root').write_text('/Users/old/data\n')
    new = tmp_path / 'new'; monkeypatch.setattr(ob, 'HOME', new)
    original = os.replace
    def fail(*args):
        raise OSError('interrupted')
    monkeypatch.setattr(os, 'replace', fail)
    with pytest.raises(OSError):
        ob.place_system(root)
    assert not (new / '.wongchoi_data_root').exists()
    monkeypatch.setattr(os, 'replace', original)
    ob.place_system(root)
    assert (new / '.wongchoi_data_root').read_text() == str(new) + '/data\n'


def test_drill_checks_manifest_group_when_planning_changes(monkeypatch, tmp_path):
    source = tmp_path / 'source'; source.mkdir()
    (source / 'file').write_text('good')
    st = (source / 'file').stat()
    key = tmp_path / 'key'; key.write_text('key')
    payload = tmp_path / 'payload'; payload.write_text('payload')
    group = {'name': 'data/month/2026-12', 'files': [['file', st.st_size, st.st_mtime_ns]],
             'objects': [{'key': 'object', 'sha256': ob._sha256(payload), 'bytes': payload.stat().st_size}]}
    class Backend:
        def get(self, key, path): path.write_bytes(payload.read_bytes())
    class Lock:
        def close(self): pass
    monkeypatch.setattr(ob, 'backend_for', lambda _: Backend())
    monkeypatch.setattr(ob, '_workroot', lambda *args: tmp_path)
    monkeypatch.setattr(ob, '_remote_manifest', lambda *args: ('generation', {'groups': [group]}))
    monkeypatch.setattr(ob, 'plan_groups', lambda *args: [{'name': 'data/month', 'base': str(source)}])
    def unpack(parts, key, out):
        out.mkdir(); (out / 'file').write_text('evil')
    monkeypatch.setattr(ob, 'unpack', unpack)
    monkeypatch.setattr(ob, '_lock', lambda **kwargs: Lock())
    monkeypatch.setattr(ob, 'read_state', lambda: {})
    monkeypatch.setattr(ob, 'write_state', lambda value: None)
    result = ob.cmd_drill(cfg={'backend': 'local:test', 'key_file': str(key)}, sources=[('data', source)])
    assert result['groups'][0]['content_checked'] == 1
    assert result['groups'][0]['content_mismatch'] == 1
    assert not result['ok']


def test_unreadable_directory_publishes_baseline_objects_and_warns(monkeypatch, tmp_path):
    source = tmp_path / "source"
    (source / "group" / "bad").mkdir(parents=True)
    (source / "group" / "good").write_text("good")
    key = tmp_path / "key"; key.write_text("key")
    state = {}; objects = {}; notices = []
    class Backend:
        def put(self, name, path): objects[name] = path.read_bytes()
        def delete(self, name): objects.pop(name, None)
    monkeypatch.setattr(ob, "read_state", lambda: dict(state))
    monkeypatch.setattr(ob, "write_state", lambda value: (state.clear(), state.update(value)))
    monkeypatch.setattr(ob, "_workroot", lambda *args: tmp_path)
    def pack(group, files, key, directory):
        part = directory / "part"; part.write_text(json.dumps(files)); return [part]
    monkeypatch.setattr(ob, "_pack_with_relisting", pack)
    monkeypatch.setattr(ob, "_encrypt_json", lambda manifest, key, path: path.write_text(json.dumps(manifest)))
    original = ob.os.walk
    def walk(path, **kwargs):
        iterator = original(path, **kwargs)
        for root, dirs, files in iterator:
            if "bad" in dirs:
                dirs.remove("bad")
                kwargs["onerror"](PermissionError(13, "denied", str(Path(root) / "bad")))
            yield root, dirs, files
    monkeypatch.setattr(ob.os, "walk", walk)
    cfg = {"backend": "local:test", "key_file": str(key)}
    result = ob._run_locked(False, cfg, Backend(), [("data", source)])
    manifest_key = next(k for k in objects if k.startswith("manifests/") and k.endswith(".enc"))
    manifest = json.loads(objects[manifest_key])
    assert [g["name"] for g in manifest["groups"]] == ["data/group"]
    assert manifest["groups"][0]["files"][0][0] == "group/good"
    assert all(o["key"] in objects for g in manifest["groups"] for o in g["objects"])
    assert result["unreadable_directories"] == [str(source / "group" / "bad")]
    assert state["last_summary"]["unreadable_directories"] == result["unreadable_directories"]
    assert "manifests/LATEST" in objects
    # Compare the publication with the baseline under the same simulated omission.
    import types
    baseline = types.ModuleType("baseline_offsite")
    baseline.__file__ = str(ROOT / ".agents/scripts/offsite_backup.py")
    code = subprocess.check_output(["git", "show", "3d3ad3499:.agents/scripts/offsite_backup.py"], cwd=ROOT, text=True)
    exec(compile(code, baseline.__file__, "exec"), baseline.__dict__)
    baseline_objects = {}; baseline_state = {}
    class BaselineBackend:
        def put(self, name, path): baseline_objects[name] = path.read_bytes()
        def delete(self, name): baseline_objects.pop(name, None)
    monkeypatch.setattr(baseline, "read_state", lambda: dict(baseline_state))
    monkeypatch.setattr(baseline, "write_state", lambda value: (baseline_state.clear(), baseline_state.update(value)))
    monkeypatch.setattr(baseline, "_workroot", lambda *args: tmp_path)
    monkeypatch.setattr(baseline, "_pack_with_relisting", pack)
    monkeypatch.setattr(baseline, "_encrypt_json", lambda manifest, key, path: path.write_text(json.dumps(manifest)))
    # Baseline os.walk has no callback: emulate the same omitted directory.
    def baseline_walk(path, **kwargs):
        for root, dirs, files in original(path, **kwargs):
            if "bad" in dirs: dirs.remove("bad")
            yield root, dirs, files
    monkeypatch.setattr(ob.os, "walk", baseline_walk)
    baseline._run_locked(False, cfg, BaselineBackend(), [("data", source)])
    baseline_manifest = json.loads(next(v for k, v in baseline_objects.items() if k.startswith("manifests/") and k.endswith(".enc")))
    def normalized(m):
        for group in m["groups"]:
            for obj in group["objects"]:
                obj["key"] = obj["key"].rsplit("/", 1)[0]
        return m["groups"]
    assert normalized(manifest) == normalized(baseline_manifest)
    assert sorted(v for k, v in objects.items() if k.startswith("objects/")) == sorted(v for k, v in baseline_objects.items() if k.startswith("objects/"))
    monkeypatch.setattr(ob, "cmd_run", lambda *args: result)
    monkeypatch.setattr(ob, "_notify", notices.append)
    assert ob.main(["run", "--notify"]) == 2
    assert notices and str(source / "group" / "bad") in notices[0]


def test_mixed_failures_report_both_and_limit_display(monkeypatch, capsys):
    paths = [f'/unreadable/{n}' for n in range(7)]
    result = {'unreadable_directories': paths, 'failed_groups': [{'name': 'upload-timeout'}]}
    notices = []
    class Lock:
        def close(self): pass
    monkeypatch.setattr(ob, 'backend_for', lambda _: object())
    monkeypatch.setattr(ob, '_lock', lambda: Lock())
    monkeypatch.setattr(ob, '_run_locked', lambda *args: result)
    monkeypatch.setattr(ob, '_notify', notices.append)
    original_cmd_run = ob.cmd_run
    run_result = lambda: original_cmd_run(True, {'backend': 'fake'})
    assert run_result() == result
    assert '/unreadable/5' not in capsys.readouterr().err
    monkeypatch.setattr(ob, 'cmd_run', lambda *args: run_result())
    assert ob.main(['run', '--notify', '--partial-exit-code']) == 3
    assert ob.main(['run', '--notify', '--partial-exit-code', '--dry-run']) == 2
    output = capsys.readouterr()
    assert '/unreadable/5' not in output.out + output.err
    assert len(notices) == 2 and 'upload-timeout' in notices[0]
    assert '/unreadable/0' in notices[0] and '/unreadable/5' not in notices[0]
    assert result['unreadable_directories'] == paths
    result['failed_groups'] = []
    assert ob.main(['run', '--notify']) == 2
    output = capsys.readouterr()
    assert '/unreadable/0' in output.err and '/unreadable/5' not in output.err
    result['unreadable_directories'] = []
    assert ob.main(['run', '--notify']) == 0


@pytest.mark.parametrize("reason", ["暫存空間不足，外置碟未掛載", "另一個異地備份 run 進行緊"])
def test_scheduled_run_hard_failure_never_signals_published(monkeypatch, reason):
    def fail(*args):
        raise ob.BackupError(reason)
    monkeypatch.setattr(ob, "cmd_run", fail)
    assert ob.main(["run", "--partial-exit-code"]) == 2
