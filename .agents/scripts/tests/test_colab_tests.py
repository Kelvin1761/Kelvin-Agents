import importlib.util
import json
import io
import tarfile
import os
import subprocess
import sys
from pathlib import Path

import pytest

PATH = Path(__file__).resolve().parents[1] / 'colab_tests.py'
sys.path.insert(0, str(PATH.parent))
spec = importlib.util.spec_from_file_location('colab_tests', PATH)
colab_tests = importlib.util.module_from_spec(spec)
spec.loader.exec_module(colab_tests)


def test_reads_suite_declarations_and_multiline_arguments():
    text = '''run_suite "A suite" "$REPO_ROOT" a \\
 b
run_suite "Tennis" "$REPO_ROOT/tennis-wong-choi" tests
'''
    assert colab_tests.suites(text) == [
        {'name': 'A suite', 'cwd': '.', 'paths': ['a', 'b']},
        {'name': 'Tennis', 'cwd': 'tennis-wong-choi', 'paths': ['tests']},
    ]


def test_unrecognised_suite_fails_closed():
    with pytest.raises(ValueError):
        colab_tests.suites('run_suite "broken" "$OTHER" tests')


def test_archive_filters_and_reports_exclusions(tmp_path, monkeypatch):
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode='w') as tar:
        for name, content in [('run_tests.sh', b'run_suite "Tiny" "$REPO_ROOT" tests\n'),
                              ('module.py', b'value = 1\n'), ('fixture.json', b'{}'),
                              ('docs/experiments/x.md', b'doc'), ('secret_file.py', b'x'),
                              ('later.json', b'{"date": "2025-01-01"}')]:
            info = tarfile.TarInfo(name)
            info.size = len(content)
            tar.addfile(info, io.BytesIO(content))
    class FakeProcess:
        stdout = io.BytesIO(stream.getvalue())
        def wait(self):
            return 0
    monkeypatch.setattr(colab_tests.subprocess, 'Popen', lambda *a, **k: FakeProcess())
    monkeypatch.setattr(colab_tests.subprocess, 'check_output', lambda args, **k: 'abc123\n' if args[0] == 'git' else 'pytest==8.0\n')
    out = tmp_path / 'output'
    colab_tests.build('HEAD', out)
    with tarfile.open(out / 'code.tar.gz') as tar:
        assert tar.extractfile('module.py').read() == b'value = 1\n'
        assert 'fixture.json' in tar.getnames()
    manifest = json.loads((out / 'manifest.json').read_text())
    assert manifest['commit'] == 'abc123'
    assert manifest['suites'][0]['name'] == 'Tiny'
    excluded = json.loads((out / 'excluded.json').read_text())
    assert {entry['path'] for entry in excluded} == {'docs/experiments/x.md', 'secret_file.py', 'later.json'}
    assert manifest['excluded'] == excluded


def test_compare_reports_missing_and_different_status(tmp_path, capsys):
    a, b = tmp_path / 'a.json', tmp_path / 'b.json'
    a.write_text(json.dumps({'tests': {'one': 'passed', 'two': 'passed'}}))
    b.write_text(json.dumps({'tests': {'one': 'failed', 'three': 'passed'}}))
    assert colab_tests.compare(a, b)
    report = json.loads(capsys.readouterr().out)
    assert [x['test'] for x in report['differences']] == ['one', 'three', 'two']


def test_lock_uses_installed_versions(tmp_path):
    path = tmp_path / 'r.tar'
    with tarfile.open(path, 'w') as tar:
        data = b'PyTest>=7\nnumpy\nmissing-package\n'
        info = tarfile.TarInfo('requirements.txt')
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))
    with tarfile.open(path) as tar:
        pins, missing = colab_tests.lock_requirements(tar, 'pytest==8.1\nnumpy==1.2\nextra==3\n')
    assert pins == ['numpy==1.2', 'pytest==8.1']
    assert missing == ['missing-package']


def test_runner_end_to_end(tmp_path):
    import shutil
    shutil.copyfile(PATH.with_name('colab_tests_runner.py'), tmp_path / 'runner.py')
    data = b'def test_ok():\n    assert True\n\ndef test_bad():\n    assert False\n'
    with tarfile.open(tmp_path / 'code.tar.gz', 'w:gz') as tar:
        info = tarfile.TarInfo('test_fake.py')
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))
    (tmp_path / 'manifest.json').write_text(json.dumps({'suites': [{'name': 'fake', 'cwd': '.', 'paths': ['test_fake.py']}]}))
    (tmp_path / 'requirements.lock.txt').write_text('')
    env = dict(os.environ, COLAB_TESTS_SKIP_INSTALL='1', PYTHONDONTWRITEBYTECODE='1')
    subprocess.run([sys.executable, str(tmp_path / 'runner.py')], env=env, check=True, timeout=60)
    result = json.loads((tmp_path / 'results.json').read_text())
    assert result['suites']['fake']['status'] == 'completed'
    assert sorted(t['status'] for t in result['tests'].values()) == ['failed', 'passed']


def test_compare_pending_respects_local_only(tmp_path, capsys):
    a, b, rules = [tmp_path / name for name in ('a', 'b', 'rules')]
    a.write_text(json.dumps({'tests': {'one': {'status': 'passed', 'seconds': 1}, 'two': {'status': 'passed', 'seconds': 2}}}))
    b.write_text(json.dumps({'tests': {'one': {'status': 'failed', 'seconds': 3}, 'two': {'status': 'failed', 'seconds': 4}}}))
    rules.write_text(json.dumps([{'pattern': 'one', 'reason': 'local'}]))
    colab_tests.compare(a, b, rules)
    assert [x['test'] for x in json.loads(capsys.readouterr().out)['待分類']] == ['two']
