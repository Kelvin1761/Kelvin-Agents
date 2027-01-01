import argparse
import json
import pytest
import re
import subprocess
from pathlib import Path
import sys
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import colab_job as job


def args(script, **kw):
    values = dict(script=str(script), input=[], input_dir=[], repo_bundle=[], allow_dirty=False,
                  workdir='/content/repo', holdout_after='2024-07-31', allow_post_holdout=False,
                  output=[], gpu='T4', timeout=30, title='測試', pip=[], dry_run=False)
    values.update(kw)
    return argparse.Namespace(**values)


def finished(fake):
    """假 CLI 行完 exec 冇錯就補返完成標記（真 Colab 係由包裝程式印）。"""
    def run(cmd, **kwargs):
        wrapper = Path(cmd[cmd.index('-f') + 1]).read_text() if cmd[1] == 'exec' else ''
        proc = fake(cmd, **kwargs)
        found = re.search(r'WC_DONE ([0-9a-f]{32})', wrapper)
        if found and proc.returncode == 0:
            proc.stdout = f'{proc.stdout or ""}\nWC_DONE {found[1]} 0\n'
        return proc
    return run


def test_dry_run_and_gpu(tmp_path, capsys):
    script = tmp_path / 'study.py'
    script.write_text('print(1)')
    assert job.run_job(args(script, dry_run=True)) == 0
    text = capsys.readouterr().out
    assert '--gpu T4' in text and 'colab stop' in text and 'colab exec' in text


@pytest.mark.parametrize('flags, expected', [
    (['--dry-run', 'run', '--script', 'example.py'], True),
    (['run', '--script', 'example.py', '--dry-run'], True),
    (['--dry-run', 'run', '--script', 'example.py', '--dry-run'], True),
    (['run', '--script', 'example.py'], False),
])
def test_main_preserves_dry_run_across_parser_boundary(monkeypatch, flags, expected):
    calls = []
    monkeypatch.setattr(job, 'run_job', lambda parsed: calls.append(parsed.dry_run) or 0)
    for _ in range(2):
        assert job.main(flags) == 0
    assert calls == [expected, expected]


def test_reject_sensitive_and_directories(tmp_path):
    secret = tmp_path / 'HOLDOUT.csv'
    secret.write_text('x')
    assert job.run_job(args(secret)) == 2
    assert job.run_job(args(tmp_path)) == 2


def test_reject_sensitive_assignments_in_uploaded_script(tmp_path):
    import pytest

    script = tmp_path / 'arm.py'
    for assignment in (
        'BETFAIR_PASSWORD="synthetic"', 'TELEGRAM_BOT_TOKEN="synthetic"',
        'SERVICE_SECRET=synthetic', 'CUSTOM_KEY: synthetic', 'API_KEY="x"',
        'Authorization: Bearer synthetic', '-----BEGIN RSA PRIVATE KEY-----',
    ):
        script.write_text(assignment)
        with pytest.raises(ValueError, match='敏感'):
            job.scan_sensitive_file(script)


def test_invalid_date_arrays_fail_closed(tmp_path):
    from datetime import date
    import pytest

    p = tmp_path / 'dates.json'
    for value in (['invalid'], [None, False, 123], [['bad']]):
        p.write_text(json.dumps({'race_date': value}))
        with pytest.raises(ValueError, match='未掃描'):
            job.check_dates(p, date(2024, 7, 31))
        result = job.check_dates(p, date(2024, 7, 31), allow_post_holdout=True)
        assert result['unscanned'] and result['unparsed'] > 0


def test_failure_always_stops_and_records(tmp_path, monkeypatch):
    script = tmp_path / 'study.py'
    script.write_text('print(1)')
    monkeypatch.setattr(job.delegate, 'control_root', lambda: tmp_path)
    monkeypatch.setattr(job.delegate, 'read_colab_usage', lambda runner=None: {'balance': 50})
    calls = []
    def fake(cmd, **kwargs):
        calls.append(cmd)
        return SimpleNamespace(returncode=int(cmd[1] == 'upload'), stderr='失敗', stdout='')
    assert job.run_job(args(script), fake) == 1
    assert calls[-1][1] == 'stop'
    entry = json.loads((tmp_path / 'colab_jobs.jsonl').read_text())
    assert not entry['ok'] and entry['script']['sha256']


def test_dry_run_rejects_offsite_key_input(tmp_path, capsys):
    script = tmp_path / 'study.py'; script.write_text('pass')
    secret = tmp_path / '.wongchoi_offsite.key'; secret.write_text('synthetic')
    assert job.main(['run', '--script', str(script), '--input', str(secret), '--dry-run']) == 2
    assert '禁止上傳' in capsys.readouterr().err


def test_dates_and_directory(tmp_path, capsys):
    script = tmp_path / 'run.py'
    script.write_text('pass')
    data = tmp_path / 'data'
    data.mkdir()
    csv = data / 'data.csv'
    csv.write_text('meeting_date,x\n2024-07-31,1\n2024-08-01,2\n')
    assert job.run_job(args(script, input_dir=[str(data)], dry_run=True)) == 2
    csv.write_text('meeting_date,x\n2024-07-31,1\n')
    assert job.run_job(args(script, input_dir=[str(data)], dry_run=True)) == 0
    assert 'wc-input-0.tar.gz' in capsys.readouterr().out
    jsonl = data / 'data.jsonl'
    jsonl.write_text('{"race_date":"2024-08-02"}\n')
    assert job.run_job(args(script, input=[str(jsonl)], dry_run=True)) == 2
    assert job.run_job(args(script, input=[str(jsonl)], allow_post_holdout=True, title='', dry_run=True)) == 2
    assert job.run_job(args(script, input=[str(jsonl)], allow_post_holdout=True, title='原因：測試', dry_run=True)) == 0


def test_bundle_clean_dirty_and_blocked(tmp_path):
    import subprocess
    import tarfile
    import pytest
    repo = tmp_path / 'repo'
    repo.mkdir()
    def git(*argv):
        subprocess.run(['git', '-C', str(repo), *argv], check=True, capture_output=True)
    git('init')
    git('config', 'user.email', 'test@example.invalid')
    git('config', 'user.name', 'Test')
    (repo / 'code').mkdir()
    file = repo / 'code' / 'run.py'
    file.write_text('version = 1')
    git('add', 'code')
    tree = subprocess.check_output(['git', '-C', str(repo), 'write-tree']).decode().strip()
    raw = (f'tree {tree}\nauthor Test <test@example.invalid> 1700000000 +0000\n'
           f'committer Test <test@example.invalid> 1700000000 +0000\n\nfixture\n')
    sha = subprocess.check_output(['git', '-C', str(repo), 'hash-object', '-t', 'commit', '-w', '--stdin'], input=raw.encode()).decode().strip()
    git('update-ref', 'HEAD', sha)
    bundle = tmp_path / 'bundle.tar.gz'
    sha, dirty = job.build_bundle(repo, ['code'], bundle, False)
    assert len(sha) == 40 and not dirty
    with tarfile.open(bundle) as archive:
        assert archive.extractfile('code/run.py').read() == b'version = 1'
    file.write_text('version = 2')
    with pytest.raises(ValueError, match='allow-dirty'):
        job.build_bundle(repo, ['code'], bundle, False)
    assert job.build_bundle(repo, ['code'], bundle, True)[1]
    with tarfile.open(bundle) as archive:
        assert archive.extractfile('code/run.py').read() == b'version = 2'
    (repo / '.gitattributes').write_text('code/keep_* export-ignore\n')     # 同 git archive 一樣唔准入包
    (repo / 'code' / 'keep_home.json').write_text('{}')
    job.build_bundle(repo, ['code'], bundle, True)
    with tarfile.open(bundle) as archive:
        assert archive.getnames() == ['code/run.py']
    (repo / 'code' / 'secret.txt').write_text('x')
    with pytest.raises(ValueError, match='禁止'):
        job.build_bundle(repo, ['code'], bundle, True)


def test_fake_runner_uploads_and_wrapper(tmp_path, monkeypatch):
    script = tmp_path / 'run.py'
    script.write_text('pass')
    data = tmp_path / 'data'
    data.mkdir()
    (data / 'input.csv').write_text('date\n2024-01-01\n')
    monkeypatch.setattr(job.delegate, 'control_root', lambda: tmp_path)
    monkeypatch.setattr(job.delegate, 'read_colab_usage', lambda runner=None: None)
    calls = []
    def fake(cmd, **kwargs):
        calls.append(cmd)
        if cmd[1] == 'exec':
            code = Path(cmd[cmd.index('-f') + 1]).read_text()
            assert "os.chdir('/content/repo')" in code
            assert "sys.path[:0] = ['/content/repo']" in code
            assert "wc-input-0.tar.gz" in code
        return SimpleNamespace(returncode=0, stdout='', stderr='')
    assert job.run_job(args(script, input_dir=[str(data)]), finished(fake)) == 0
    assert [c[1] for c in calls] == ['new', 'upload', 'upload', 'exec', 'stop']


def test_chunk_upload_reassembles_and_rejects_corruption(tmp_path, monkeypatch):
    import shutil
    script = tmp_path / 'run.py'
    script.write_text("open('ran', 'w').write('yes')\n")
    source = tmp_path / 'data.csv'
    source.write_text('date,value\n2024-01-01,' + 'abc' * 100 + '\n')
    monkeypatch.setattr(job.delegate, 'control_root', lambda: tmp_path)
    monkeypatch.setattr(job.delegate, 'read_colab_usage', lambda runner=None: None)
    remote = tmp_path / 'remote'
    remote.mkdir()
    calls = []
    corrupt = False
    def fake(cmd, **kwargs):
        calls.append(cmd[1])
        if cmd[1] == 'upload':
            assert Path(cmd[-2]).stat().st_size <= 64
            shutil.copyfile(cmd[-2], remote / Path(cmd[-1]).name)
        if cmd[1] == 'exec':
            if corrupt:
                part = next(remote.glob('*.part'))
                part.write_bytes(b'corrupted')
            code = Path(cmd[cmd.index('-f') + 1]).read_text().replace('/content/', str(remote) + '/')
            import os
            cwd, paths, pythonpath = os.getcwd(), sys.path[:], os.environ.get('PYTHONPATH')
            try:
                exec(compile(code, 'remote-wrapper', 'exec'), {})
            except Exception as exc:
                return SimpleNamespace(returncode=1, stdout='', stderr=str(exc))
            finally:
                os.chdir(cwd)
                sys.path[:] = paths
                if pythonpath is None:
                    os.environ.pop('PYTHONPATH', None)
                else:
                    os.environ['PYTHONPATH'] = pythonpath
        return SimpleNamespace(returncode=0, stdout='', stderr='')
    assert job.run_job(args(script, input=[str(source)], upload_chunk_bytes=64), finished(fake)) == 0
    assert (remote / 'data.csv').read_bytes() == source.read_bytes()
    assert (remote / 'repo' / 'ran').read_text() == 'yes'
    assert not list(remote.glob('*.part'))
    shutil.rmtree(remote)
    remote.mkdir()
    calls.clear()
    corrupt = True
    assert job.run_job(args(script, input=[str(source)], upload_chunk_bytes=64), finished(fake)) == 1
    assert not (remote / 'repo' / 'ran').exists()
    assert calls[-1] == 'stop'
    assert 'SHA-256 mismatch' in json.loads((tmp_path / 'colab_jobs.jsonl').read_text().splitlines()[-1])['error']
    assert job.run_job(args(script, upload_chunk_bytes=0), finished(fake)) == 2


def test_check_tar_reads_each_member_once_and_still_runs_both_checks(tmp_path, monkeypatch):
    import tarfile
    from datetime import date

    def pack(name, files):
        dest = tmp_path / name
        with tarfile.open(dest, 'w:gz') as archive:
            for member, text in files.items():
                source = tmp_path / 'member'
                source.write_text(text)
                archive.add(source, arcname=member)
        return dest

    reads = []
    original = tarfile.TarFile.extractfile
    monkeypatch.setattr(tarfile.TarFile, 'extractfile', lambda self, member: reads.append(member.name) or original(self, member))
    clean = {f'corpus/{i}.csv': 'date,value\n2024-01-01,1\n' for i in range(5)}
    assert job.check_tar(pack('clean.tar.gz', clean), job.MAX_BYTES, date(2024, 7, 31), scan_all_values=True) == []
    assert sorted(reads) == sorted(clean)
    with pytest.raises(ValueError, match='超出日期限制'):
        job.check_tar(pack('late.tar.gz', {**clean, 'corpus/z.csv': 'date,value\n2024-08-01,1\n'}), job.MAX_BYTES, date(2024, 7, 31))
    with pytest.raises(ValueError, match='敏感'):
        job.check_tar(pack('secret.tar.gz', {**clean, 'corpus/z.csv': 'date,value\n2024-01-01,-----BEGIN PRIVATE KEY-----\n'}), job.MAX_BYTES, date(2024, 7, 31))


def test_default_upload_is_small_pieces_and_retries_a_dropped_write(tmp_path, monkeypatch):
    # 2026-12-23：6 MB 檔一次過傳撞正 CLI 30 秒寫入死線，跑馬地混合評分兩晚冇套用
    script = tmp_path / 'run.py'
    script.write_text('print(1)\n')
    source = tmp_path / 'data.csv'
    source.write_text('date,value\n' + '2024-01-01,1\n' * 400000)
    monkeypatch.setattr(job.delegate, 'control_root', lambda: tmp_path)
    monkeypatch.setattr(job.delegate, 'read_colab_usage', lambda runner=None: None)
    monkeypatch.delenv('WC_COLAB_UPLOAD_CHUNK_BYTES', raising=False)
    sent, failures = [], 0

    def fake(cmd, **kwargs):
        if cmd[1] == 'upload':
            sent.append((cmd[-1], Path(cmd[-2]).stat().st_size))
            if len(sent) <= failures:
                return SimpleNamespace(returncode=1, stdout='', stderr='The write operation timed out')
        return SimpleNamespace(returncode=0, stdout='', stderr='')

    failures = 2
    assert job.run_job(args(script, input=[str(source)]), finished(fake)) == 0
    assert max(size for _, size in sent) <= 1024 ** 2
    assert len({name for name, _ in sent}) >= 4 and sent[0][0] == sent[1][0] == sent[2][0]
    sent.clear()
    failures = 99
    assert job.run_job(args(script, input=[str(source)]), finished(fake)) == 1
    assert len(sent) == 6


def test_split_large_directory_keeps_paths_and_validates_every_part(tmp_path, monkeypatch):
    import tarfile
    monkeypatch.setattr(job, 'MAX_BYTES', 2048)
    monkeypatch.setattr(job.delegate, 'control_root', lambda: tmp_path)
    monkeypatch.setattr(job.delegate, 'read_colab_usage', lambda runner=None: None)
    script = tmp_path / 'run.py'
    script.write_text('pass')
    data = tmp_path / 'data'
    data.mkdir()
    for name in ('a', 'b', 'c'):
        (data / f'{name}.csv').write_text('date,value\n2024-01-01,' + name * 1200 + '\n')
    calls, members = [], {}
    def fake(cmd, **kwargs):
        calls.append(cmd)
        if cmd[1] == 'upload' and cmd[-1].endswith('.tar.gz'):
            with tarfile.open(cmd[-2]) as archive:
                for member in archive:
                    members[member.name] = archive.extractfile(member).read()
        return SimpleNamespace(returncode=0, stdout='', stderr='')
    assert job.run_job(args(script, input_dir=[str(data)]), finished(fake)) == 2
    assert not calls
    assert job.run_job(args(script, input_dir=[str(data)], split_input_dirs=True), finished(fake)) == 0
    assert set(members) == {f'data/{name}.csv' for name in ('a', 'b', 'c')}
    assert all(members[f'data/{name}.csv'] == (data / f'{name}.csv').read_bytes() for name in ('a', 'b', 'c'))
    assert sum(c[1] == 'upload' for c in calls) == 4
    (data / 'c.csv').write_text('date\n2025-01-01\n' + 'c' * 1200)
    calls.clear()
    assert job.run_job(args(script, input_dir=[str(data)], split_input_dirs=True), finished(fake)) == 2
    assert not calls


def test_archive_rejects_sensitive_and_links(tmp_path):
    import io
    import tarfile
    import pytest
    path = tmp_path / 'bundle.tar.gz'
    with tarfile.open(path, 'w:gz') as archive:
        entry = tarfile.TarInfo('code/secret.txt')
        entry.size = 1
        archive.addfile(entry, io.BytesIO(b'x'))
    with pytest.raises(ValueError, match='禁止'):
        job.check_tar(path, job.BUNDLE_MAX)
    with tarfile.open(path, 'w:gz') as archive:
        entry = tarfile.TarInfo('code/link')
        entry.type = tarfile.SYMTYPE
        entry.linkname = '/etc/passwd'
        archive.addfile(entry)
    with pytest.raises(ValueError, match='連結'):
        job.check_tar(path, job.BUNDLE_MAX)


def test_recursive_json_date_and_unknown_format(tmp_path):
    from datetime import date
    import pytest
    p = tmp_path / 'nested.json'
    p.write_text('{"items":[{"RACE_DATE":"2025-01-01"}]}')
    with pytest.raises(ValueError, match='超出日期'):
        job.check_dates(p, date(2024, 7, 31))
    p = tmp_path / 'input.parquet'
    p.write_bytes(b'')
    with pytest.raises(ValueError, match='未支援'):
        job.check_dates(p, date(2024, 7, 31))
    job.check_dates(p, date(2024, 7, 31), allow_unscanned=True)


def test_gpu_503_retries_then_fallback(tmp_path, monkeypatch):
    script = tmp_path / 'run.py'
    script.write_text('pass')
    monkeypatch.setattr(job.delegate, 'control_root', lambda: tmp_path)
    monkeypatch.setattr(job.delegate, 'read_colab_usage', lambda runner=None: None)
    calls = []
    def fake(cmd, **kwargs):
        calls.append((cmd, kwargs))
        unavailable = cmd[1] == 'new' and cmd[-1] == 'A100'
        return SimpleNamespace(returncode=int(unavailable), stderr='HTTP 503' if unavailable else '', stdout='')
    assert job.run_job(args(script, gpu='A100', gpu_fallbacks=['T4']), finished(fake)) == 0
    assert [c[0][-1] for c in calls if c[0][1] == 'new'] == ['A100', 'T4']
    assert next(kw['timeout'] for cmd, kw in calls if cmd[1] == 'exec') == 90
    entry = json.loads((tmp_path / 'colab_jobs.jsonl').read_text())
    assert entry['gpu_requested'] == 'A100' and entry['gpu'] == 'T4' and entry['gpu_503'] == ['A100']


def test_tar_content_scanned(tmp_path):
    import io
    import tarfile
    import pytest
    from datetime import date
    path = tmp_path / 'bundle.tar.gz'
    data = b'{"nested":{"MEETING_DATE":"2025-01-01"}}'
    with tarfile.open(path, 'w:gz') as archive:
        entry = tarfile.TarInfo('data/file.json')
        entry.size = len(data)
        archive.addfile(entry, io.BytesIO(data))
    with pytest.raises(ValueError, match='超出日期'):
        job.check_tar(path, job.BUNDLE_MAX, date(2024, 7, 31))


def test_check_dates_multi_format_and_unparsed(tmp_path):
    from datetime import date
    import pytest
    cutoff = date(2024, 7, 31)
    p = tmp_path / 'multi.csv'
    p.write_text('meeting_date,x\n31/07/2024,1\n20240730,2\n2024/07/29,3\n2024-07-28T10:00:00Z,4\nN/A,5\n,6\nbad,7\n')
    res = job.check_dates(p, cutoff)
    assert res['parsed'] == 4 and res['unparsed'] == 3 and not res['unscanned']
    for bad_day in ('01/08/2024', '20240801', '2024/08/01'):
        p.write_text(f'date,x\n{bad_day},1\n')
        with pytest.raises(ValueError, match='超出日期'):
            job.check_dates(p, cutoff)


def test_check_dates_jsonl_recursive_and_date_dict(tmp_path):
    from datetime import date
    import pytest
    cutoff = date(2024, 7, 31)
    p = tmp_path / 'meta.jsonl'
    p.write_text('{"date":{}}\n{"date":[]}\n')
    res = job.check_dates(p, cutoff)
    assert res['parsed'] == 0 and res['unparsed'] == 0 and not res['has_date_field']
    p.write_text('{"rows":[{"meta":{"date":"31/07/2024"}},{"meta":{"date":"N/A"}}]}\n')
    res = job.check_dates(p, cutoff)
    assert res['parsed'] == 1 and res['unparsed'] == 1
    p.write_text('{"rows":[{"meta":{"race_date":"01/08/2024"}}]}\n')
    with pytest.raises(ValueError, match='超出日期'):
        job.check_dates(p, cutoff)


def test_check_dates_unparsed_only_fail_closed_unless_post_holdout(tmp_path):
    from datetime import date
    import pytest
    cutoff = date(2024, 7, 31)
    script = tmp_path / 'run.py'
    script.write_text('pass')
    p = tmp_path / 'empty_dates.csv'
    p.write_text('meeting_date,x\nN/A,1\n,2\n')
    with pytest.raises(ValueError, match='未掃描'):
        job.check_dates(p, cutoff)
    res = job.check_dates(p, cutoff, allow_post_holdout=True)
    assert res['parsed'] == 0 and res['unparsed'] == 2 and res['unscanned']
    assert job.run_job(args(script, input=[str(p)], dry_run=True)) == 2
    assert job.run_job(args(script, input=[str(p)], allow_post_holdout=True, title='原因：允許', dry_run=True)) == 0
    jl = tmp_path / 'bad.jsonl'
    jl.write_text('{"date":"N/A"}\n')
    with pytest.raises(ValueError, match='未掃描'):
        job.check_dates(jl, cutoff)
    assert job.check_dates(jl, cutoff, allow_post_holdout=True)['unparsed'] == 1


def test_allowed_text_formats_warn_unscanned_in_dry_run_unknown_rejected(tmp_path, capsys):
    script = tmp_path / 'run.py'
    script.write_text('pass')
    files = []
    for name in ('notes.txt', 'cfg.yaml', 'cfg2.yml', 'pyproject.toml'):
        f = tmp_path / name
        f.write_text('label: value\n')
        files.append(str(f))
    assert job.run_job(args(script, input=files, dry_run=True)) == 0
    out = capsys.readouterr().out
    assert '未做日期掃描' in out
    for name in ('notes.txt', 'cfg.yaml', 'cfg2.yml', 'pyproject.toml'):
        assert name in out
    unknown = tmp_path / 'raw.bin'
    unknown.write_bytes(b'\x00\x01')
    assert job.run_job(args(script, input=[str(unknown)], dry_run=True)) == 2


def test_gpu_fallback_dedup_cap_and_new_timeout(tmp_path, monkeypatch):
    script = tmp_path / 'run.py'
    script.write_text('pass')
    monkeypatch.setattr(job.delegate, 'control_root', lambda: tmp_path)
    monkeypatch.setattr(job.delegate, 'read_colab_usage', lambda runner=None: None)
    calls = []
    def fake(cmd, **kwargs):
        calls.append((cmd, kwargs))
        return SimpleNamespace(returncode=1 if cmd[1] == 'new' else 0, stderr='HTTP 503', stdout='')
    rc = job.run_job(args(script, gpu='A100', gpu_fallbacks=['A100', 'L4', 'T4', 'L4', 'G4'], timeout=3600), fake)
    assert rc == 1
    new_calls = [(cmd, kw) for cmd, kw in calls if cmd[1] == 'new']
    assert [cmd[-1] for cmd, _ in new_calls] == ['A100', 'L4', 'T4', 'T4', 'G4']
    assert all(kw['timeout'] <= 600 for _, kw in new_calls)
    entry = json.loads((tmp_path / 'colab_jobs.jsonl').read_text())
    assert entry['gpu_requested'] == 'A100' and entry['gpu_503'] == ['A100', 'L4', 'T4', 'G4']


def test_three_high_gpus_503_still_opens_t4(tmp_path, monkeypatch):
    script = tmp_path / 'run.py'
    script.write_text('pass')
    monkeypatch.setattr(job.delegate, 'control_root', lambda: tmp_path)
    monkeypatch.setattr(job.delegate, 'read_colab_usage', lambda runner=None: None)
    calls = []
    t4_tries = 0
    def fake(cmd, **kwargs):
        nonlocal t4_tries
        calls.append(cmd)
        if cmd[1] == 'new':
            gpu = cmd[-1]
            if gpu in ('A100', 'L4', 'G4'):
                return SimpleNamespace(returncode=1, stderr='HTTP 503', stdout='')
            if gpu == 'T4':
                t4_tries += 1
                if t4_tries == 1:
                    return SimpleNamespace(returncode=1, stderr='HTTP 503', stdout='')
        return SimpleNamespace(returncode=0, stderr='', stdout='')
    # 未明確俾 T4 fallback 時自動加喺尾，而且 T4 503 重試一次後成功
    rc = job.run_job(args(script, gpu='A100', gpu_fallbacks=['L4', 'G4']), finished(fake))
    assert rc == 0
    assert [cmd[-1] for cmd in calls if cmd[1] == 'new'] == ['A100', 'L4', 'G4', 'T4', 'T4']
    entry = json.loads((tmp_path / 'colab_jobs.jsonl').read_text())
    assert entry['ok'] and entry['gpu_requested'] == 'A100' and entry['gpu'] == 'T4'
    assert entry['gpu_503'] == ['A100', 'L4', 'G4']


def test_t4_guaranteed_even_when_high_gpu_cap_exceeded(tmp_path, monkeypatch):
    script = tmp_path / 'run.py'
    script.write_text('pass')
    monkeypatch.setattr(job.delegate, 'control_root', lambda: tmp_path)
    monkeypatch.setattr(job.delegate, 'read_colab_usage', lambda runner=None: None)
    calls = []
    def fake(cmd, **kwargs):
        calls.append(cmd)
        if cmd[1] == 'new' and cmd[-1] != 'T4':
            return SimpleNamespace(returncode=1, stderr='HTTP 503', stdout='')
        return SimpleNamespace(returncode=0, stderr='', stdout='')
    rc = job.run_job(args(script, gpu='A100', gpu_fallbacks=['H1', 'H2', 'H3', 'H4', 'H5', 'H6', 'H7', 'T4']), finished(fake))
    assert rc == 0
    new_gpus = [cmd[-1] for cmd in calls if cmd[1] == 'new']
    assert new_gpus == ['A100', 'H1', 'H2', 'H3', 'H4', 'H5', 'T4']


def test_no_t4_fallback_and_cpu_job_skip_auto_t4(tmp_path, monkeypatch):
    script = tmp_path / 'run.py'
    script.write_text('pass')
    monkeypatch.setattr(job.delegate, 'control_root', lambda: tmp_path)
    monkeypatch.setattr(job.delegate, 'read_colab_usage', lambda runner=None: None)
    calls = []
    def fake(cmd, **kwargs):
        calls.append(cmd)
        return SimpleNamespace(returncode=1 if cmd[1] == 'new' else 0, stderr='HTTP 503', stdout='')
    rc = job.run_job(args(script, gpu='A100', no_t4_fallback=True), fake)
    assert rc == 1
    assert [cmd[-1] for cmd in calls if cmd[1] == 'new'] == ['A100']
    lines = (tmp_path / 'colab_jobs.jsonl').read_text().splitlines()
    entry = json.loads(lines[-1])
    assert entry['gpu_requested'] == 'A100' and entry['gpu'] == 'A100' and entry['gpu_503'] == ['A100']

    calls.clear()
    rc_cpu = job.run_job(args(script, gpu='none'), fake)
    assert rc_cpu == 1
    cpu_new = [cmd for cmd in calls if cmd[1] == 'new']
    assert len(cpu_new) == 1 and '--gpu' not in cpu_new[0]
    assert job.main(['run', '--script', str(script), '--gpu', 'A100', '--no-t4-fallback', '--dry-run']) == 0


def test_input_single_chunked_hash_and_tar_streaming(tmp_path, monkeypatch):
    import hashlib
    import io
    import tarfile
    from datetime import date
    script = tmp_path / 'run.py'
    script.write_text('pass')
    big = tmp_path / 'data.csv'
    big.write_text('date,pad\n' + ('2024-07-01,' + 'a' * 1000 + '\n') * 1200)
    real_sha256 = hashlib.sha256
    hash_calls = []
    class _CountingHash:
        def __init__(self):
            self._h = real_sha256()
            self.chunk_sizes = []
        def update(self, data):
            self.chunk_sizes.append(len(data))
            return self._h.update(data)
        def hexdigest(self):
            return self._h.hexdigest()
    def counting_sha256():
        h = _CountingHash()
        hash_calls.append(h)
        return h
    monkeypatch.setattr(job.hashlib, 'sha256', counting_sha256)
    assert job.run_job(args(script, input=[str(big)], dry_run=True)) == 0
    # 1 for script + 1 for input (not 2 for input); input hashed in <=1MB chunks
    assert len(hash_calls) == 2
    assert len(hash_calls[1].chunk_sizes) >= 2 and max(hash_calls[1].chunk_sizes) <= 1024 * 1024

    tar_path = tmp_path / 'stream.tar.gz'
    payload = b'{"date":"2024-07-01"}\n' * 100
    with tarfile.open(tar_path, 'w:gz') as archive:
        entry = tarfile.TarInfo('data/rows.jsonl')
        entry.size = len(payload)
        archive.addfile(entry, io.BytesIO(payload))
    seen_sizes = []
    real_extractfile = tarfile.TarFile.extractfile
    class _ChunkTracker:
        def __init__(self, inner):
            self._inner = inner
        def readable(self):
            return self._inner.readable()
        def writable(self):
            return self._inner.writable()
        def seekable(self):
            return self._inner.seekable()
        def flush(self):
            return self._inner.flush()
        def read(self, size=-1):
            seen_sizes.append(size)
            return self._inner.read(size)
        def read1(self, size=-1):
            seen_sizes.append(size)
            return self._inner.read1(size)
        def close(self):
            return self._inner.close()
        @property
        def closed(self):
            return self._inner.closed
        def __getattr__(self, name):
            return getattr(self._inner, name)
    monkeypatch.setattr(tarfile.TarFile, 'extractfile', lambda self, member: _ChunkTracker(real_extractfile(self, member)))
    job.check_tar(tar_path, job.BUNDLE_MAX, date(2024, 7, 31))
    assert seen_sizes and all(s > 0 for s in seen_sizes)


def test_date_key_detection_by_token():
    import colab_job as cj
    for k in ('date', 'Date', 'meeting_date', 'Race Date', 'raceDate', 'RACE_DATE', '開賽日期', 'race_dt'):
        assert cj.is_date_key(k), k
    for k in ('updated', 'candidate', 'mandate_id', 'horse', 'odds'):
        assert not cj.is_date_key(k), k


def test_csv_with_spaced_date_column_blocks_post_holdout(tmp_path):
    import colab_job as cj
    import pytest
    from datetime import date
    f = tmp_path / 'x.csv'
    f.write_text('Race Date,horse\n2024-01-01,a\n2025-02-01,b\n')
    with pytest.raises(ValueError):
        cj.check_dates(f, date(2024, 7, 31))


def test_forbidden_dates_apply_even_with_cutoff_and_post_override(tmp_path):
    from datetime import date
    import json
    import pytest
    path = tmp_path / 'dev.jsonl'
    path.write_text(json.dumps({'target_date': '2026-11-04'}) + '\n')
    forbidden = {date(2026, 11, 2)}
    job.check_dates(path, date(2026, 12, 7), forbidden_dates=forbidden)
    path.write_text(json.dumps({'target_date': '2026-11-02'}) + '\n')
    with pytest.raises(ValueError, match='禁止日期'):
        job.check_dates(path, date(2026, 12, 7), allow_post_holdout=True, forbidden_dates=forbidden)


def test_timeout_does_not_claim_or_stop_existing_session(tmp_path, monkeypatch):
    import subprocess
    script = tmp_path / 'run.py'; script.write_text('pass')
    monkeypatch.setattr(job.delegate, 'control_root', lambda: tmp_path)
    monkeypatch.setattr(job.delegate, 'read_colab_usage', lambda runner=None: None)
    calls = []
    def fake(cmd, **kwargs):
        calls.append(cmd)
        if cmd[1] == 'new':
            raise subprocess.TimeoutExpired(cmd, 1)
        return SimpleNamespace(returncode=0, stdout='[same] endpoint | Hardware: CPU', stderr='')
    a = args(script, session_name='same')
    assert job.run_job(a, fake) == 1
    assert not a.result_record['owned'] and a.result_record['unverified']
    assert not any(c[1] == 'stop' for c in calls)


def test_done_wrapper_hides_notebook_kernel_argv(tmp_path):
    """notebook 核心 argv 帶 -f kernel.json；冇處理嘅 parse_args() 一樣要行到（I481，12-28 用咗一次機位先知）。"""
    script = tmp_path / 'script.py'
    script.write_text("import argparse, sys\np = argparse.ArgumentParser()\np.add_argument('--n', type=int, default=3)\n"
                      "print('N', p.parse_args().n, sys.argv)\n", encoding='utf-8')
    wrapper = tmp_path / 'wrapper.py'
    wrapper.write_text('import runpy\n' + job.done_wrapper(str(script), 'abc', str(tmp_path / 'result.json')), encoding='utf-8')
    proc = subprocess.run([sys.executable, str(wrapper), '-f', '/root/kernel-1.json'], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    assert f"N 3 ['{script}']" in proc.stdout


@pytest.mark.parametrize('body,code', [
    ('print("正常")', 0),
    ('raise ValueError("壞數據")', 1),
    ('raise SystemExit(3)', 3),
    ('raise SystemExit', 0),
    ('raise SystemExit("錯誤訊息")', 1),
    ('import sys; sys.exit(0)', 0),
])
def test_done_wrapper_always_prints_marker_and_result_file(tmp_path, body, code):
    """真係行包裝程式：成功、拋錯、SystemExit 都一定印 `WC_DONE <nonce> <退出碼>` 兼寫結果檔，退出碼唔准被吞。"""
    script = tmp_path / 'study.py'
    script.write_text(body, encoding='utf-8')
    result = tmp_path / 'done.json'
    nonce = 'ab' * 16
    wrapper = tmp_path / 'wrap.py'
    wrapper.write_text('import runpy\n' + job.done_wrapper(str(script), nonce, str(result)), encoding='utf-8')
    proc = subprocess.run([sys.executable, str(wrapper)], capture_output=True, text=True, timeout=60)
    assert re.search(rf'^WC_DONE {nonce} {code}$', proc.stdout, re.M)
    assert proc.returncode == code
    assert json.loads(result.read_text()) == {'nonce': nonce, 'exit_code': code}


def test_research_result_saved_before_stop_and_usage(tmp_path, monkeypatch):
    """執行結果先入 result_record，之後先停機、查用量；停機卡死（真 TimeoutExpired 類）＝基建錯。"""
    script = tmp_path / 'run.py'; script.write_text('pass')
    monkeypatch.setattr(job.delegate, 'control_root', lambda: tmp_path)
    a = args(script)
    seen, usage_seen = {}, []

    def usage(runner=None):
        usage_seen.append(dict(getattr(a, 'result_record', {})))
        return None
    monkeypatch.setattr(job.delegate, 'read_colab_usage', usage)

    def fake(cmd, **kwargs):
        if cmd[1] == 'exec':
            nonce = re.search(r'WC_DONE ([0-9a-f]{32})', Path(cmd[cmd.index('-f') + 1]).read_text()).group(1)
            return SimpleNamespace(returncode=0, stdout=f'WC_DONE {nonce} 0\n', stderr='')
        if cmd[1] == 'stop':
            seen.update(a.result_record)
            raise subprocess.TimeoutExpired(cmd, 60)
        return SimpleNamespace(returncode=0, stdout='', stderr='')
    assert job.run_job(a, fake) == 1
    assert seen['execution_ok'] is True and seen['outcome'] == 'ok'
    assert usage_seen[1]['outcome'] == 'ok'          # 查用量嗰陣已經有結果
    assert a.result_record['outcome'] == 'infra' and a.result_record['execution_ok'] is True


def test_script_upload_scanned_and_python_only(tmp_path):
    script = tmp_path / 'run.py'; script.write_text('API_KEY="synthetic"')
    assert job.run_job(args(script), lambda *a, **k: pytest.fail('unexpected upload')) == 2
    data = tmp_path / 'run.json'; data.write_text('{"date":"2025-01-01"}')
    assert job.run_job(args(data), lambda *a, **k: pytest.fail('unexpected upload')) == 2


def test_ownership_callback_before_upload(tmp_path, monkeypatch):
    script = tmp_path / 'run.py'; script.write_text('pass')
    monkeypatch.setattr(job.delegate, 'control_root', lambda: tmp_path)
    monkeypatch.setattr(job.delegate, 'read_colab_usage', lambda runner=None: None)
    events = []
    def fake(cmd, **kwargs):
        events.append(cmd[1])
        return SimpleNamespace(returncode=0, stdout='', stderr='')
    a = args(script, ownership_callback=lambda name, ts: events.append(('owned', name, ts)))
    assert job.run_job(a, finished(fake)) == 0
    assert events[0] == 'new' and events[1][0] == 'owned' and events[2] == 'upload'


def test_review_archive_python_sensitive(tmp_path):
    import io
    import tarfile
    archive_path = tmp_path / 'bundle.tar.gz'
    with tarfile.open(archive_path, 'w:gz') as archive:
        payload = b'API_KEY="synthetic"'
        member = tarfile.TarInfo('code/run.py')
        member.size = len(payload)
        archive.addfile(member, io.BytesIO(payload))
    with pytest.raises(ValueError):
        job.check_tar(archive_path, job.BUNDLE_MAX)


@pytest.mark.parametrize('name,content', [
    ('x.csv', 'date,date\n2025-01-01,2024-01-01\n'),
    ('x.json', '{"nested":{"date":"2025-01-01","date":"2024-01-01"}}'),
    ('x.jsonl', '{"date":"2025-01-01","date":"2024-01-01"}\n'),
])
def test_review_duplicate_fields_rejected(tmp_path, name, content):
    from datetime import date
    p = tmp_path / name
    p.write_text(content)
    with pytest.raises(ValueError):
        job.check_dates(p, date(2024, 7, 31))


def test_review_duplicate_output_destination(tmp_path):
    script = tmp_path / 'run.py'
    script.write_text('pass')
    out = str(tmp_path / 'out')
    assert job.run_job(args(script, output=['/content/a:' + out, '/content/b:' + str(tmp_path) + '/./out']),
                       lambda *a, **k: pytest.fail('dispatched')) == 2


@pytest.mark.parametrize('name,content', [('settings.json', '{"API_KEY":"synthetic"}'), ('config.yaml', 'PASSWORD: synthetic'), ('data.txt', 'TOKEN=synthetic')])
def test_r6_sensitive_direct_and_tar(tmp_path, name, content):
    import io
    import tarfile
    script = tmp_path / 'run.py'
    script.write_text('pass')
    source = tmp_path / name
    source.write_text(content)
    assert job.run_job(args(script, input=[str(source)], dry_run=True)) == 2
    archive = tmp_path / 'input.tar.gz'
    with tarfile.open(archive, 'w:gz') as tar:
        info = tarfile.TarInfo(name)
        data = content.encode()
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))
    with pytest.raises(ValueError, match='敏感'):
        job.check_tar(archive, job.MAX_BYTES)


def test_r6_compact_date_key_forbidden(tmp_path):
    from datetime import date
    source = tmp_path / 'data.json'
    source.write_text('{"20250101":{"value":1}}')
    with pytest.raises(ValueError, match='禁止日期'):
        job.check_dates(source, date(2099, 1, 1), scan_all_values=True, forbidden_dates=frozenset({date(2025, 1, 1)}))


def test_r6_gzip_sensitive_and_dates(tmp_path):
    import gzip
    script = tmp_path / 'run.py'
    script.write_text('pass')
    source = tmp_path / 'data.json.gz'
    with gzip.open(source, 'wt') as stream:
        stream.write('{"API_KEY":"synthetic"}')
    assert job.run_job(args(script, input=[str(source)], dry_run=True)) == 2
    with gzip.open(source, 'wt') as stream:
        stream.write('{"date":"2025-01-01"}')
    assert job.run_job(args(script, input=[str(source)], dry_run=True)) == 2


def test_r6_forbidden_static_metadata(tmp_path):
    from datetime import date
    source = tmp_path / 'data.json'
    source.write_text('{"meta":{"update_date":"2025-01-01"}}')
    with pytest.raises(ValueError, match='禁止日期'):
        job.check_dates(source, date(2024, 7, 31), metadata_fields={('meta', 'update_date')}, scan_all_values=True, forbidden_dates={date(2025, 1, 1)})


def test_r6_result_refuses_symlink(tmp_path):
    source = tmp_path / 'actual'
    source.write_text('abc')
    result = tmp_path / 'result'
    result.symlink_to(source)
    with pytest.raises(OSError):
        job.inspect_result(result, tmp_path.resolve())


def test_r6_strict_tar_rejects_unknown_and_scans_gzip(tmp_path):
    import gzip
    import io
    import tarfile
    path = tmp_path / 'data.tar.gz'
    for name, data in [('data.bin', b'data'), ('config.yaml.gz', gzip.compress(b'PASSWORD: synthetic'))]:
        with tarfile.open(path, 'w:gz') as tar:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        with pytest.raises(ValueError):
            job.check_tar(path, job.MAX_BYTES, strict_formats=True)


@pytest.mark.parametrize('column', ['password', 'API_KEY', 'access_token', 'client_secret'])
def test_csv_credential_columns_are_refused(tmp_path, column):
    import gzip
    import tarfile

    from datetime import date

    plain = tmp_path / 'data.csv'
    plain.write_text(f'date,username,{column}\n2024-01-01,user,synthetic\n')
    zipped = tmp_path / 'data.csv.gz'
    zipped.write_bytes(gzip.compress(plain.read_bytes()))
    for path in (plain, zipped):
        with pytest.raises(ValueError, match='帳密欄名'):
            job.check_dates(path, date(2024, 7, 31))
    bundle = tmp_path / 'pack.tar.gz'
    with tarfile.open(bundle, 'w:gz') as archive:
        archive.add(zipped, arcname='data.csv.gz')
    with pytest.raises(ValueError, match='帳密欄名'):
        job.check_tar(bundle, job.MAX_BYTES, date(2024, 7, 31))


def test_csv_similar_but_harmless_columns_are_allowed(tmp_path):
    from datetime import date

    path = tmp_path / 'ok.csv'
    path.write_text('date,tokens_per_s,key,race_key\n2024-01-01,1,2,3\n')
    job.check_dates(path, date(2024, 7, 31))


@pytest.mark.parametrize('name,text,blocked', [
    ('a.py', "rows.sort(key=lambda r: r['x'])\nprice_key='sp'\ntoken = parse(text)", False),
    ('a.json', '{"key": "jockey_score"}', False),
    ('a.py', "API_KEY = 'abcd1234efgh'", True),
    ('a.json', '{"betfair_app_key": "abcd1234efgh"}', True),
    ('a.yaml', 'client_secret: abcd1234efgh', True),
    ('a.txt', 'export SESSION_TOKEN=abcd1234efgh', True),
    ('a.py', 'PASSWORD="two words here"', True),
    ('a.py', 'PASSWORD="abc123"', True),
    ('a.json', '{"accessToken":"synthetic123456"}', True),
    ('a.yaml', '- password: synthetic12345', True),
    ('a.sh', 'API_TOKEN=synthetic12345', True),
    ('a.yaml', '- password: ab cd', True),
    ('a.yaml', 'password: test phrase\r\n', True),
    ('a.yaml', "password: test phrase's", True),
    ('a.yaml', 'token:\n  other: value', False),
    ('a.md', 'Authorization: Bearer abcdefghijklmnopqrstu', True),
])
def test_bundle_scan_blocks_credentials_without_blocking_ordinary_code(name, text, blocked):
    if blocked:
        with pytest.raises(ValueError, match='敏感'):
            job.scan_sensitive_text(text, name=name)
    else:
        job.scan_sensitive_text(text, name=name)


@pytest.mark.parametrize('name', ['a.sh', 'a.js', 'a.html', 'a.sh.gz'])
def test_script_like_text_is_credential_scanned(name):
    assert job.input_kind(name) == 'text'
    assert job._CREDENTIAL_COLUMN.search('refreshToken') and not job._CREDENTIAL_COLUMN.search('race_key')


@pytest.mark.parametrize('name', ['a.sh.gz', 'a.txt.gz', 'a.ini'])
def test_unscannable_formats_still_need_override(name, tmp_path):
    path = tmp_path / name
    path.write_bytes(b'x')
    with pytest.raises(ValueError, match='allow-unscanned'):
        job.check_dates(path, job.DEFAULT_HOLDOUT_AFTER)

@pytest.mark.parametrize('directory', [False, True])
def test_strict_rejects_unscanned_yaml_and_allows_requirements(tmp_path, directory):
    script = tmp_path / 'main.py'
    script.write_text('print(1)')
    root = tmp_path / 'data'
    root.mkdir()
    source = root / 'data.yaml'
    source.write_text('date: 2025-01-01\n')
    upload = {'input_dir': [str(root)]} if directory else {'input': [str(source)]}
    assert job.run_job(args(script, queue_strict=True, dry_run=True, **upload)) == 2
    source.unlink()
    requirements = root / 'requirements-extra.txt'
    requirements.write_text('numpy==1.0\n')
    upload = {'input_dir': [str(root)]} if directory else {'input': [str(requirements)]}
    assert job.run_job(args(script, queue_strict=True, dry_run=True, **upload)) == 0


def test_queue_hash_checks_bytes_written_to_archive(tmp_path, monkeypatch):
    import tarfile
    script = tmp_path / 'main.py'
    script.write_text('print(1)')
    root = tmp_path / 'data'
    root.mkdir()
    source = root / 'a.csv'
    source.write_text('date,value\n2024-01-01,1\n')
    expected = [job.inspect_file(script), {**job.inspect_file(source), 'input_dir': str(root), 'relative_path': 'a.csv'}]
    original_add = tarfile.TarFile.add
    def replace_then_add(self, name, *a, **kw):
        source.write_text('date,value\n2024-01-01,2\n')
        return original_add(self, name, *a, **kw)
    monkeypatch.setattr(tarfile.TarFile, 'add', replace_then_add)
    assert job.run_job(args(script, input_dir=[str(root)], queue_strict=True, expected_hashes=expected, dry_run=True)) == 2

@pytest.mark.parametrize('mismatch', ['extra', 'missing'])
def test_queue_hash_rejects_added_or_missing_archive_members(tmp_path, mismatch):
    script = tmp_path / 'main.py'
    script.write_text('print(1)')
    root = tmp_path / 'data'
    root.mkdir()
    source = root / 'a.csv'
    source.write_text('date,value\n2024-01-01,1\n')
    member = {**job.inspect_file(source), 'input_dir': str(root), 'relative_path': 'a.csv'}
    expected = [job.inspect_file(script), member]
    if mismatch == 'extra':
        (root / 'b.csv').write_text('date,value\n2024-01-01,2\n')
    else:
        source.unlink()
    assert job.run_job(args(script, input_dir=[str(root)], queue_strict=True, expected_hashes=expected, dry_run=True)) == 2


def test_large_input_manifest_is_stored_beside_the_ledger(tmp_path):
    import gzip
    small = [{'path': 'a', 'bytes': 1, 'sha256': 'x'}]
    assert job.store_inputs(tmp_path, 's1', small) == {}                 # 細清單照舊寫喺帳簿
    big = [{'path': f'/data/{i}', 'bytes': i, 'sha256': 'x' * 64} for i in range(500)]
    row = job.store_inputs(tmp_path, 's1', big)
    assert row['inputs'] == [] and row['inputs_count'] == 500 and len(json.dumps(row)) < 400
    raw = gzip.decompress((tmp_path / row['inputs_file']).read_bytes())
    assert json.loads(raw) == big and job.hashlib.sha256(raw).hexdigest() == row['inputs_sha256']


def test_final_tar_scanned_even_when_expected_hash_matches(tmp_path):
    script = tmp_path / 'main.py'
    script.write_text('print(1)')
    root = tmp_path / 'data'
    root.mkdir()
    source = root / 'a.csv'
    source.write_text('date,value\n2025-01-01,1\n')
    expected = [job.inspect_file(script), {**job.inspect_file(source), 'input_dir': str(root), 'relative_path': 'a.csv'}]
    assert job.run_job(args(script, input_dir=[str(root)], queue_strict=True,
                            expected_hashes=expected, dry_run=True)) == 2


def test_bundle_pinned_commit_ignores_later_worktree(tmp_path):
    import subprocess
    import tarfile
    repo = tmp_path / 'repo'
    repo.mkdir()
    def git(*argv, data=None):
        return subprocess.check_output(['git', '-C', str(repo), *argv], input=data).decode().strip()
    git('init')
    (repo / 'code').mkdir()
    source = repo / 'code' / 'run.py'
    source.write_text('version = 1')
    git('add', 'code')
    tree = git('write-tree')
    def fixture_commit(tree, message):
        raw = (f'tree {tree}\nauthor Test <test@example.invalid> 1700000000 +0000\n'
               f'committer Test <test@example.invalid> 1700000000 +0000\n\n{message}\n')
        return git('hash-object', '-t', 'commit', '-w', '--stdin', data=raw.encode())
    old = fixture_commit(tree, 'old')
    git('update-ref', 'HEAD', old)
    source.write_text('version = 2')
    git('add', 'code')
    new = fixture_commit(git('write-tree'), 'new')
    git('update-ref', 'HEAD', new)
    source.write_text('version = 3')
    for n in range(2):
        bundle = tmp_path / f'bundle{n}.tar.gz'
        sha, dirty = job.build_bundle(repo, ['code'], bundle, False, old)
        assert sha == old and not dirty
        with tarfile.open(bundle) as archive:
            assert archive.extractfile('code/run.py').read() == b'version = 1'


def test_actual_hkjc_bundle_sanitizes_only_comments(tmp_path):
    import tarfile
    from datetime import date
    import colab_replay
    repo = Path(__file__).resolve().parents[3]
    archive = tmp_path / 'repo.tar.gz'
    changes = []
    sha, dirty = job.build_bundle(repo, colab_replay.HKJC_REPO_BUNDLE, archive, False,
                                  hkjc_static_metadata=True, sanitized=changes)
    assert not dirty and len(sha) == 40
    assert len(changes) == 3
    job.check_tar(archive, job.BUNDLE_MAX, date(2024, 7, 31),
                  hkjc_static_metadata=True, scan_all_values=True, strict_formats=True)
    with tarfile.open(archive, 'r:gz') as tar:
        for entry in changes:
            original = json.loads(job.git(repo, 'show', sha + ':' + entry['path']))
            actual = json.load(tar.extractfile(entry['path']))
            for field in ('experiment', 'fit', 'source'):
                if field in entry['fields']:
                    del original[field]
            if 'cells.*.source' in entry['fields']:
                assert sum(cell.pop('source', None) is not None for cell in original['cells']) == entry['fields']['cells.*.source']
            assert original == actual


def test_sanitize_rejects_other_future_values_and_links(tmp_path):
    import io
    import tarfile
    from datetime import date
    field_path = next(iter(job.SANITIZE_FIELDS))
    field = job.SANITIZE_FIELDS[field_path][0][0]
    patterns = next(x for x in job.SANITIZE_FIELDS if x.endswith('trainer_patterns.json'))
    for name, data, link in [(field_path, {field: 'EXP-20261116-01', 'other': '2026-11-11'}, False),
                             ('other.json', {'x': 'EXP-20261116-01'}, False),
                             ('other.json', {field: 'EXP-20261116-01'}, False),
                             (patterns, {'cells': [{'source': 'x', 'n': '2026-11-11'}]}, False),
                             (patterns, {'other': [{'source': 'EXP-20261116-01'}]}, False),
                             (field_path, {}, True)]:
        path = tmp_path / 'bundle.tar.gz'
        raw = json.dumps(data).encode()
        with tarfile.open(path, 'w:gz') as tar:
            member = tarfile.TarInfo(name)
            if link:
                member.type = tarfile.SYMTYPE
                member.linkname = 'other'
                tar.addfile(member)
            else:
                member.size = len(raw)
                tar.addfile(member, io.BytesIO(raw))
        if link:
            with pytest.raises(ValueError): job.sanitize_bundle(path)
        else:
            job.sanitize_bundle(path)
            with pytest.raises(ValueError):
                job.check_tar(path, job.BUNDLE_MAX, date(2024, 7, 31), scan_all_values=True, strict_formats=True)


def test_sanitize_rejects_duplicate_keys(tmp_path):
    import io
    import tarfile
    path = tmp_path / 'bundle.tar.gz'
    raw = b'{"experiment": "a", "experiment": "b"}'
    with tarfile.open(path, 'w:gz') as tar:
        member = tarfile.TarInfo(next(iter(job.SANITIZE_FIELDS)))
        member.size = len(raw)
        tar.addfile(member, io.BytesIO(raw))
    with pytest.raises(ValueError, match='duplicate'):
        job.sanitize_bundle(path)


def test_sanitized_resources_load_the_same_in_engine(tmp_path):
    """三個引擎載入器讀清理副本，除註解外結果要同原檔一樣。"""
    import subprocess
    import sys
    import tarfile
    import colab_replay
    repo = Path(__file__).resolve().parents[3]
    archive = tmp_path / 'repo.tar.gz'
    job.build_bundle(repo, colab_replay.HKJC_REPO_BUNDLE, archive, False, hkjc_static_metadata=True)
    clean = tmp_path / 'clean'
    with tarfile.open(archive, 'r:gz') as tar:
        for name in job.SANITIZE_FIELDS:
            target = clean / Path(name).name
            target.parent.mkdir(exist_ok=True)
            target.write_bytes(tar.extractfile(name).read())
    probe = tmp_path / 'probe.py'
    probe.write_text("""
import json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from hkjc_racing_engine import draw_style, model_blend, trainer_patterns
root = Path(sys.argv[2])
def strip(x):
    return {k: v for k, v in x.items() if k not in ('experiment', 'fit', 'source')}
assert draw_style.FROZEN_PATH.name == 'hkjc_draw_style.json' and model_blend.FROZEN_PATH.name == 'hkjc_model_blend.json'
for path in (draw_style.FROZEN_PATH, model_blend.FROZEN_PATH):
    assert strip(json.loads(path.read_text())) == json.loads((root / path.name).read_text())
before = trainer_patterns.table()
cells = json.loads((root / 'hkjc_trainer_patterns.json').read_text())['cells']
after = {(c['trainer'], c['pattern']): c for c in cells}
assert len(before) > 1 and {k: strip(v) for k, v in before.items()} == after
""", encoding='utf-8')
    scripts = repo / '.agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts'
    result = subprocess.run([sys.executable, str(probe), str(scripts), str(clean)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_result_file_failure_does_not_print_success(tmp_path):
    script = tmp_path / 'study.py'
    script.write_text('pass')
    wrapper = tmp_path / 'wrap.py'
    wrapper.write_text('import runpy\n' + job.done_wrapper(str(script), 'abc', str(tmp_path / 'missing' / 'result.json')))
    proc = subprocess.run([sys.executable, str(wrapper)], capture_output=True, text=True)
    assert proc.returncode != 0
    assert 'WC_DONE abc 0' not in proc.stdout


def test_research_error_marker_survives_result_file_failure(tmp_path):
    script = tmp_path / 'study.py'
    script.write_text("raise ValueError('study failed')")
    wrapper = tmp_path / 'wrap.py'
    wrapper.write_text('import runpy\n' + job.done_wrapper(str(script), 'abc', str(tmp_path / 'missing' / 'result.json')))
    proc = subprocess.run([sys.executable, str(wrapper)], capture_output=True, text=True)
    assert 'WC_DONE abc 1' in proc.stdout


def test_preflight_failure_records_stage_and_error(tmp_path, monkeypatch):
    """I248：開機前失敗都要留低原因，隊列先寫得入 latest.json。"""
    script = tmp_path / 'study.py'
    script.write_text('print(1)')
    def no_space(*a, **kw):
        raise OSError('disk full')
    monkeypatch.setattr(job, 'copy_and_hash', no_space)
    a = args(script)
    assert job.run_job(a) == 2
    assert a.result_record['error_stage'] == 'preflight'
    assert 'OSError' in a.result_record['error'] and 'disk full' in a.result_record['error']


def test_nonresearch_error_is_redacted(tmp_path, monkeypatch, capsys):
    script = tmp_path / 'study.py'
    script.write_text('print(1)')
    monkeypatch.setattr(job.delegate, 'control_root', lambda: tmp_path)
    monkeypatch.setattr(job.delegate, 'read_colab_usage', lambda runner=None: {'balance': 50})
    secret = 'synthetic_password_123'
    def fake(cmd, **kwargs):
        return SimpleNamespace(returncode=int(cmd[1] == 'upload'), stderr='token=' + secret, stdout='')
    assert job.run_job(args(script), fake) == 1
    assert secret not in (tmp_path / 'colab_jobs.jsonl').read_text()
    assert secret not in capsys.readouterr().out


@pytest.mark.parametrize('message', [
    'proxy=http://user:proxysecret@host:80,token="tokensecret"',
    "proxy=http://user'name:proxysecret@host:80",
    'proxy=http://host:80,token="tokensecret"',
])
def test_proxy_error_redaction_preserves_adjacent_secrets(message):
    for _ in range(2):
        message = job.redact(message)
        assert 'proxysecret' not in message
        assert 'tokensecret' not in message
        assert 'host:80' not in message


def test_redact_existing_only_counts(tmp_path, monkeypatch, capsys):
    ledger = tmp_path / 'colab_jobs.jsonl'
    content = json.dumps({'error': 'token=synthetic_password_123'}) + '\n' + json.dumps({'error': 'ordinary'}) + '\n'
    ledger.write_text(content)
    monkeypatch.setattr(job.delegate, 'control_root', lambda: tmp_path)
    for _ in range(2):
        assert job.main(['--redact-existing', '--dry-run']) == 0
        output = capsys.readouterr().out
        assert '1' in output and 'synthetic_password_123' not in output
        assert ledger.read_text() == content


@pytest.mark.parametrize('message', [
    'proxy=http://user,name:syntheticpass@host:80',
    'proxy=http://user:syntheticpass,tailsecret@host:80',
    'proxy=http://host:80;token="synthetictoken"',
    'proxy=http://host:80;Cookie=session=syntheticcookie',
])
def test_proxy_credentials_and_following_fields_redacted(message):
    for _ in range(2):
        message = job.redact(message)
        assert all(secret not in message for secret in ('syntheticpass', 'tailsecret', 'synthetictoken', 'syntheticcookie', 'host:80'))


@pytest.mark.parametrize('error', [
    '--runtime-proxy-url https://proxy.invalid/path/fixture_private',
    'https://abc.colab.googleusercontent.com/runtime/fixture_private/api',
    'GET https://example.invalid/upload?auth=fixture_private&retry=1',
    'upload --authorization fixture_private',
    'partner proxy=https%3A%2F%2Ffixture_private.example%2Fupload',
    'redirect failed: oauth_code=fixture_private',
    'runtime https://proxy.invalid/path,auth="fixture_private"',
    'runtime https://proxy.invalid/path;oauth_code= fixture_private',
    'auth=https://proxy.invalid/path?mode=test&next=fixture_private',
    'access_token=https://proxy.invalid/path?mode=test&next=fixture_private',
])
def test_upload_diagnostics_hide_proxy_and_auth_before_clipping(tmp_path, monkeypatch, capsys, error):
    script = tmp_path / 'study.py'
    script.write_text('print(1)')
    monkeypatch.setattr(job.delegate, 'control_root', lambda: tmp_path)
    monkeypatch.setattr(job.delegate, 'read_colab_usage', lambda runner=None: {'balance': 50})
    def runner(cmd, **kwargs):
        return SimpleNamespace(returncode=int(cmd[1] == 'upload'), stderr='upload failed ' + error, stdout='')
    request = args(script)
    assert job.run_job(request, runner) == 1
    assert 'fixture_private' not in (tmp_path / 'colab_jobs.jsonl').read_text()
    assert 'fixture_private' not in capsys.readouterr().out
    assert 'upload failed' in request.result_record['error']


@pytest.mark.parametrize('column', ['datetime', 'timestamp', 'start_time', 'commence_time', 'race_datetime', 'startUTC'])
@pytest.mark.parametrize('ext', ['csv', 'json', 'jsonl'])
def test_queue_date_alias_cutoff_and_conflict(tmp_path, column, ext):
    source = tmp_path / ('events.' + ext)
    for stamp, late in [('2024-07-31T23:59:59Z', False), ('2024-08-01 00:00', True)]:
        row = {'date': '2024-07-31', column: stamp}
        source.write_text(','.join(row) + '\n' + ','.join(row.values()) if ext == 'csv' else json.dumps(row))
        if late:
            with pytest.raises(ValueError, match='超出日期'):
                job.validate_queue_member(source, job.DEFAULT_HOLDOUT_AFTER)
        else:
            job.validate_queue_member(source, job.DEFAULT_HOLDOUT_AFTER)


@pytest.mark.parametrize('name,body', [
    ('events.csv', 'event_marker,horse\n2024-07-31,a'),
    ('events.csv', 'date,horse\n2024-07-31,a\n01-02-2025,b'),
    ('events.csv', 'horse,date\na,2024-07-31\nb'),
    ('events.csv', 'date,start_time\n2024-07-31,2024-07-31Tbad'),
    ('events.json', '{"rows":[{"date":"2024-07-31"},{"horse":"b"}]}'),
    ('events.json', '[{"date":"2024-07-31"},{"date":[]}]'),
    ('events.jsonl', '{"date":"2024-07-31"}\n{"horse":"b"}'),
    ('events.jsonl', '{"date":"2024-07-31"}\n{"date":null}'),
    ('events.json', '{"event_marker":"unknown"}'),
    ('events.json', '{"date":"2024-07-31","start_time":{"value":"unknown"}}'),
    ('events.json', '{"rows":[{"event_marker":"2024-07-31"}]}'),
    ('events.json', '{"rows":[{"date":"2024-07-31"},null]}'),
    ('events.jsonl', '{"meta":{"date":"2024-07-31"},"rows":[{"tag":"a"},{"tag":"b"}]}'),
    ('events.jsonl', '["2024-07-31","bad"]'),
    ('events.json', '{"race_dates":["2024-07-30","unknown"]}'),
    ('events.json', '{"unidentified":["2024-07-30","unknown"]}'),
    ('events.csv', 'date,other\n2024-07-31,2024-08-01T00:00:00'),
    ('events.csv', 'date,id\n2024-07-31,1,2025-01-01'),
    ('events.csv', 'date,horse\n2024-07-31,"a\n2024-08-01,b'),
    *(('events.json', json.dumps({'date': '2024-07-31', field: 'unknown'}))
      for field in ('as_of', 'first_seen', 'race_start_time')),
])
@pytest.mark.parametrize('all_values', [False, True])
def test_queue_date_incomplete_input(tmp_path, name, body, all_values):
    source = tmp_path / name
    source.write_text(body)
    with pytest.raises(ValueError, match='日期'):
        job.validate_queue_member(source, job.DEFAULT_HOLDOUT_AFTER, scan_all_values=all_values)


@pytest.mark.parametrize('kind', ['input', 'input_dir', 'tar'])
def test_queue_date_rechecks_staged_bytes_on_retry(tmp_path, kind):
    import gzip
    import tarfile
    script = tmp_path / 'main.py'
    script.write_text('pass')
    directory = tmp_path / 'corpus'
    directory.mkdir()
    source = directory / 'rows.jsonl.gz'
    archive = tmp_path / 'data.tar.gz'
    for tail, expected in [('2024-07-31', 0), ('unknown', 2), ('unknown', 2), ('2024-07-30', 0)]:
        with gzip.open(source, 'wt') as stream:
            for stamp in ['2024-07-31', tail]:
                stream.write(json.dumps({'timestamp': stamp}) + '\n')
        if kind == 'tar':
            with tarfile.open(archive, 'w:gz') as bundle:
                bundle.add(source, arcname=source.name)
        if kind == 'input_dir':
            member = {**job.inspect_file(source), 'relative_path': source.name, 'input_dir': str(directory)}
            inputs = dict(input_dir=[str(directory)], expected_hashes=[job.inspect_file(script), member])
        else:
            inputs = dict(input=[str(archive if kind == 'tar' else source)])
        assert job.run_job(args(script, queue_strict=True, dry_run=True, **inputs)) == expected


@pytest.mark.parametrize('name,data', [
    ('hkjc_reference_sectionals.json', b'{"event_marker":"unknown"}'),
    ('hkjc_standard_times.json', b'[{"date":"2024-07-31","meta":{"update_date":"2024-08-01"}}]'),
])
def test_queue_date_static_resources_bind_bytes_and_exact_metadata_paths(tmp_path, name, data):
    import io
    import tarfile
    archive = tmp_path / 'repo.tar.gz'
    with tarfile.open(archive, 'w:gz') as bundle:
        member = tarfile.TarInfo('.agents/scripts/' + name)
        member.size = len(data)
        bundle.addfile(member, io.BytesIO(data))
    with pytest.raises(ValueError, match='日期'):
        job.check_tar(archive, job.BUNDLE_MAX, job.DEFAULT_HOLDOUT_AFTER, strict_formats=True,
                      hkjc_static_metadata=True, scan_all_values=True)


def test_queue_date_replay_table_date_keys(tmp_path):
    path = tmp_path / 'sections.json'
    for dates, valid in [(['2024-07-30', '2024-07-31'], True),
                         (['2024-07-31', 'unknown'], False),
                         (['2024-07-31', '2024-08-01'], False)]:
        path.write_text(json.dumps({'variant': {day + '|ST': {'speed': 1} for day in dates}}))
        if valid:
            job.validate_queue_member(path, job.DEFAULT_HOLDOUT_AFTER, scan_all_values=True)
        else:
            with pytest.raises(ValueError, match='日期'):
                job.validate_queue_member(path, job.DEFAULT_HOLDOUT_AFTER, scan_all_values=True)


def test_queue_date_replay_positional_rows(tmp_path):
    path = tmp_path / 'trials.json'
    for stamp in ['2024-07-31', '01-02-2025']:
        path.write_text(json.dumps({'horses': {'A': [['2024-07-01', 1], [stamp, 2]]}}))
        if stamp == '2024-07-31':
            job.validate_queue_member(path, job.DEFAULT_HOLDOUT_AFTER, scan_all_values=True)
        else:
            with pytest.raises(ValueError, match='日期'):
                job.validate_queue_member(path, job.DEFAULT_HOLDOUT_AFTER, scan_all_values=True)


def test_queue_date_replay_formline_and_boolean_diagnostic(tmp_path):
    path = tmp_path / 'base.jsonl'
    def write(day, **extra):
        path.write_text(json.dumps({'formline_table': [{'date': day}], **extra}))
    write('05/07/20', date='2024-07-31', race_date_mismatch=False)
    job.validate_queue_member(path, job.DEFAULT_HOLDOUT_AFTER, scan_all_values=True)
    for day, extra in [('01/08/24', {'date': '2024-07-31'}), ('?', {'date': '2024-07-31'}),
                       ('05/07/20', {}), ('05/07/20', {'date': '2024-07-31', 'race_date_mismatch': 'late'})]:
        write(day, **extra)
        with pytest.raises(ValueError, match='日期'):
            job.validate_queue_member(path, job.DEFAULT_HOLDOUT_AFTER, scan_all_values=True)


def test_queue_date_empty_replay_table_preserves_previous_gate(tmp_path):
    path = tmp_path / 'rail.csv'
    path.write_text('Date,RaceNo,HorseNo\n')
    job.validate_queue_member(path, job.DEFAULT_HOLDOUT_AFTER, scan_all_values=True)
    with pytest.raises(ValueError, match='日期'):
        job.validate_queue_member(path, job.DEFAULT_HOLDOUT_AFTER)


@pytest.mark.parametrize('body', ['datetime,horse\n2024-08-01 00:00,a',
                                  'date,horse\n2024-07-31,a\n01-02-2025,b'])
def test_queue_date_cannot_admit_incomplete_scan_report(tmp_path, body):
    path = tmp_path / 'races.csv'
    path.write_text(body)
    with pytest.raises(ValueError, match='日期'):
        job.reject_queue_unscanned(path, job.check_dates(path, job.DEFAULT_HOLDOUT_AFTER))


def test_queue_date_supported_timestamp_precision_and_zone(tmp_path):
    path = tmp_path / 'races.csv'
    path.write_text('timestamp\n2024-07-31T23:59:59.1Z\n2024-07-31T23:59:59.123456789+0800\n')
    job.validate_queue_member(path, job.DEFAULT_HOLDOUT_AFTER)


def test_queue_date_alias_checks_forbidden_day_before_cutoff(tmp_path):
    from datetime import date
    path = tmp_path / 'race.csv'
    path.write_text('start_time\n2024-07-30T12:00:00+08:00\n')
    with pytest.raises(ValueError, match='禁止日期'):
        job.validate_queue_member(path, job.DEFAULT_HOLDOUT_AFTER, forbidden_dates={date(2024, 7, 30)})


def test_queue_date_sealed_replay_uses_its_meeting_day(tmp_path, monkeypatch):
    from datetime import date
    script = tmp_path / 'main.py'
    script.write_text('pass')
    name = 'replay/2024-07-31_ShaTin/Race_1_Logic.json'
    source = tmp_path / name
    source.parent.mkdir(parents=True)
    source.write_bytes(b'{"race_analysis":{"race_number":1}}')
    digest = job.inspect_file(source)['sha256']
    monkeypatch.setattr(job, 'HKJC_UNDATED_REPLAY', {name: {digest}}, raising=False)
    cutoff = date(2024, 7, 31)
    job.validate_queue_member(source, cutoff, scan_all_values=True)
    assert job.run_job(args(script, input=[str(source)], hkjc_static_metadata=True,
                            queue_strict=True, dry_run=True)) == 0
    for day, blocked in [(date(2024, 7, 30), set()), (cutoff, {cutoff})]:
        with pytest.raises(ValueError, match='日期'):
            job.validate_queue_member(source, day, scan_all_values=True, forbidden_dates=blocked)
    renamed = tmp_path / source.name
    renamed.write_bytes(source.read_bytes())
    with pytest.raises(ValueError, match='日期'):
        job.validate_queue_member(renamed, cutoff, scan_all_values=True)
    source.write_bytes(source.read_bytes() + b' ')
    with pytest.raises(ValueError, match='日期'):
        job.validate_queue_member(source, cutoff, scan_all_values=True)


def test_queue_date_list_of_days_on_cutoff(tmp_path):
    path = tmp_path / 'days.json'
    for data in (['2024-07-30', '2024-07-31'], {'race_dates': ['2024-07-30', '2024-07-31']}):
        path.write_text(json.dumps(data))
        job.validate_queue_member(path, job.DEFAULT_HOLDOUT_AFTER)
