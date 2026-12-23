#!/usr/bin/env python3
"""Standalone Colab pytest runner; inputs and outputs live beside this file."""
import concurrent.futures
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tarfile
import tempfile
import time
import xml.etree.ElementTree as ET

BASE = Path(__file__).resolve().parent


def write_json(path, data):
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + '\n')
    os.replace(temp, path)


def install(lock, deadline):
    from pip._vendor.packaging.version import Version, InvalidVersion
    env = {'packages': {}, 'python': sys.version}
    for line in lock.read_text().splitlines():
        if not line or line.startswith('#'):
            continue
        if time.monotonic() >= deadline:
            break
        name, wanted = line.split('==', 1)
        def pip(*args):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError('total timeout')
            return subprocess.run([sys.executable, '-m', 'pip', *args], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=min(180, remaining))
        result = pip('install', line)
        actual = wanted if result.returncode == 0 else None
        if actual is None:
            versions = pip('index', 'versions', name)
            candidates = []
            for row in versions.stdout.splitlines():
                if row.startswith('Available versions:'):
                    for version in row.partition(':')[2].split(','):
                        try:
                            parsed = Version(version.strip())
                            target = Version(wanted)
                            a, b = parsed.release, target.release
                            distance = tuple(abs((a[i] if i < len(a) else 0) - (b[i] if i < len(b) else 0)) for i in range(max(len(a), len(b), 3)))
                            candidates.append((distance, parsed))
                        except InvalidVersion:
                            continue
            candidates.sort()
            for _, version in candidates:
                if pip('install', name + '==' + str(version)).returncode == 0:
                    actual = str(version)
                    break
        env['packages'][name] = {'requested': wanted, 'installed': actual}
        write_json(BASE / 'env.json', env)
    write_json(BASE / 'env.json', env)


def run_suite(suite, root, deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        return {}, {'status': 'total_timeout'}
    with tempfile.TemporaryDirectory() as temp:
        xml = Path(temp) / 'junit.xml'
        cmd = [sys.executable, '-m', 'pytest', *suite['paths'], '--junitxml=' + str(xml)]
        proc = subprocess.Popen(cmd, cwd=root / suite['cwd'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        try:
            code = proc.wait(timeout=min(900, remaining))
            state = 'completed' if code in (0, 1, 5) else 'error'
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
            code, state = None, 'timeout'
        tests = {}
        if xml.exists():
            for case in ET.parse(xml).iter('testcase'):
                ident = case.get('classname', '') + '::' + case.get('name', '')
                status = 'failed' if case.find('failure') is not None or case.find('error') is not None else 'skipped' if case.find('skipped') is not None else 'passed'
                tests[ident] = {'status': status, 'seconds': float(case.get('time', '0'))}
        return tests, {'status': state, 'exit_code': code}


def main():
    deadline = time.monotonic() + 5400
    manifest = json.loads((BASE / 'manifest.json').read_text())
    if os.environ.get('COLAB_TESTS_SKIP_INSTALL') != '1':
        try:
            install(BASE / 'requirements.lock.txt', deadline)
        except (TimeoutError, subprocess.TimeoutExpired) as exc:
            write_json(BASE / 'env.json', {'error': str(exc)})
    else:
        write_json(BASE / 'env.json', {'install': 'skipped'})
    root = BASE / 'repo'
    root.mkdir(exist_ok=True)
    with tarfile.open(BASE / 'code.tar.gz') as archive:
        for member in archive:
            target = (root / member.name).resolve()
            if not target.is_relative_to(root.resolve()):
                raise ValueError('unsafe archive member: ' + member.name)
            if member.issym() or member.islnk():
                base = target.parent if member.issym() else root
                if not (base / member.linkname).resolve().is_relative_to(root.resolve()):
                    raise ValueError('unsafe archive link: ' + member.name)
            elif not (member.isfile() or member.isdir()):
                raise ValueError('unsafe archive member: ' + member.name)
            archive.extract(member, root)
    result = {'tests': {}, 'suites': {}}
    write_json(BASE / 'results.json', result)
    with concurrent.futures.ThreadPoolExecutor(max_workers=os.cpu_count() or 1) as pool:
        futures = {pool.submit(run_suite, suite, root, deadline): suite for suite in manifest['suites']}
        for future in concurrent.futures.as_completed(futures):
            suite = futures[future]
            try:
                tests, info = future.result()
            except Exception as exc:
                tests, info = {}, {'status': 'error', 'error': str(exc)}
            result['tests'].update(tests)
            result['suites'][suite['name']] = info
            write_json(BASE / 'results.json', result)


if __name__ == '__main__':
    main()
