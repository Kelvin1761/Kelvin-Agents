#!/usr/bin/env python3
"""Prepare an explicitly incomplete, code-only Colab pytest experiment.

This tool does not start Colab or replace the local release gate.
"""
from __future__ import annotations

import argparse
from datetime import date

import colab_job
import json
import fnmatch
import io
import re
import shutil
import shlex
import subprocess
import sys
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MAX_FILE = 5 * 1024 * 1024
CUTOFF = date.fromisoformat("2024-07-31")
EXCLUDED_DIRS = ("docs/experiments", "docs/audits", "docs/handoff", "Databases")
# 資料檔掃唔到日期 → 唔上傳；Betfair／benter 快照屬未批准上傳嘅價格資料。
EXCLUDED_SUFFIXES = {".db", ".sqlite", ".gz", ".xlsx", ".pdf", ".parquet", ".npz", ".pkl", ".zip", ".png", ".jpg"}
PRICE_DATA = re.compile(r"(betfair|benter|bsp)", re.I)


def lock_requirements(src, freeze):
    names = set()
    for member in src:
        if member.isfile() and re.fullmatch(r'requirements[^/]*\.txt', Path(member.name).name):
            for line in src.extractfile(member).read().decode('utf-8').splitlines():
                match = re.match(r'^\s*([A-Za-z0-9][A-Za-z0-9_.-]*)(?=\s*(?:[<>=!~;\[]|$))', line)
                if match:
                    names.add(re.sub(r'[-_.]+', '-', match.group(1)).lower())
    pinned = {}
    for line in freeze.splitlines():
        match = re.fullmatch(r'([A-Za-z0-9][A-Za-z0-9_.-]*)==([^\s]+)', line)
        if match:
            key = re.sub(r'[-_.]+', '-', match.group(1)).lower()
            if key in names:
                pinned[key] = line
    return [pinned[k] for k in sorted(pinned)], sorted(names - pinned.keys())


def suites(text):
    text = text.replace('\\\n', ' ')
    result = []
    for line in text.splitlines():
        if not line.startswith('run_suite '):
            continue
        parts = shlex.split(line)
        if len(parts) < 4 or not parts[2].startswith('$REPO_ROOT'):
            raise ValueError('unrecognised suite: ' + line)
        cwd = parts[2][len('$REPO_ROOT'):].lstrip('/') or '.'
        result.append({'name': parts[1], 'cwd': cwd, 'paths': parts[3:]})
    if not result:
        raise ValueError('no suites found')
    return result


def build(commit, output):
    output.mkdir(parents=True, exist_ok=True)
    sha = subprocess.check_output(['git', 'rev-parse', '--verify', commit + '^{commit}'], cwd=ROOT, text=True).strip()
    p = subprocess.Popen(['git', 'archive', '--format=tar', sha], cwd=ROOT, stdout=subprocess.PIPE)
    freeze = subprocess.check_output(['python3', '-m', 'pip', 'freeze'], cwd=ROOT, text=True)
    excluded = []
    archive = output / 'code.tar.gz'
    try:
        with tarfile.open(fileobj=p.stdout, mode='r|') as src, tarfile.open(archive, 'w:gz') as dst:
            for member in src:
                name = member.name
                reason = None
                path = Path(name)
                if any(name == prefix or name.startswith(prefix + '/') for prefix in EXCLUDED_DIRS):
                    reason = 'excluded documentation'
                elif member.isfile() and path.suffix.lower() in EXCLUDED_SUFFIXES:
                    reason = 'unscannable data file'
                elif member.isfile() and PRICE_DATA.search(name) and path.suffix.lower() in {'.json', '.jsonl', '.csv', '.txt'}:
                    reason = 'price data not approved for upload'
                elif path.is_absolute() or '..' in path.parts or any(term in name.lower() for term in colab_job.BLOCKED):
                    reason = 'blocked archive path'
                elif not (member.isfile() or member.isdir()):
                    reason = 'link or special file'
                elif member.isfile() and member.size > MAX_FILE:
                    reason = 'larger than 5 MiB'
                elif member.isfile():
                    data = src.extractfile(member).read()
                    try:
                        content = io.BytesIO(data) if path.suffix.lower() in colab_job.STRUCTURED_SUFFIXES else None
                        try:
                            colab_job.check_dates(name, CUTOFF, allow_unscanned=True, content=content)
                        finally:
                            if content is not None:
                                content.close()
                    except (ValueError, UnicodeError, OSError) as exc:
                        reason = 'date or format check: ' + type(exc).__name__
                if reason:
                    excluded.append({'path': name, 'reason': reason})
                    continue
                dst.addfile(member, io.BytesIO(data) if member.isfile() else None)
    finally:
        if p.stdout:
            p.stdout.close()
        rc = p.wait()
    if rc:
        raise RuntimeError('git archive failed')
    with tarfile.open(archive) as t:
        run_tests = t.extractfile('run_tests.sh').read().decode()
        pins, missing = lock_requirements(t, freeze)
    manifest = {'commit': sha, 'suites': suites(run_tests), 'excluded': excluded,
                'missing_local_dependencies': missing}
    (output / 'excluded.json').write_text(json.dumps(excluded, indent=2, ensure_ascii=False) + '\n')
    (output / 'manifest.json').write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + '\n')
    (output / 'requirements.lock.txt').write_text('\n'.join(pins) + ('\n' if pins else ''))
    (output / 'local_only.json').write_text('[]\n')
    shutil.copyfile(Path(__file__).with_name('colab_tests_runner.py'), output / 'colab_tests_runner.py')
    print(f'{archive}: {archive.stat().st_size} bytes; commit {sha}; excluded {len(excluded)} files')


def compare(local, remote, local_only=None):
    a = json.loads(Path(local).read_text())
    b = json.loads(Path(remote).read_text())
    left, right = a['tests'], b['tests']
    rules = json.loads(Path(local_only).read_text()) if local_only else []
    changed = []
    pending = []
    for key in sorted(set(left) | set(right)):
        x, y = left.get(key), right.get(key)
        status = lambda v: v.get('status') if isinstance(v, dict) else v
        if status(x) != status(y):
            item = {'test': key, 'local': x, 'remote': y}
            changed.append(item)
            if status(x) in ('passed', 'pass') and status(y) in ('failed', 'fail') and not any(fnmatch.fnmatchcase(key, rule['pattern']) for rule in rules):
                pending.append(item)
    print(json.dumps({'differences': changed, '待分類': pending, 'local_count': len(left), 'remote_count': len(right)}, indent=2))
    return bool(changed)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    b = sub.add_parser('build')
    b.add_argument('--commit', default='origin/main')
    b.add_argument('--output', type=Path, required=True)
    c = sub.add_parser('compare')
    c.add_argument('local')
    c.add_argument('remote')
    c.add_argument('--local-only', type=Path)
    p = sub.add_parser('plan')
    p.add_argument('bundle', type=Path)
    v = sub.add_parser('preflight')
    v.add_argument('bundle', type=Path)
    args = parser.parse_args()
    if args.command == 'build':
        build(args.commit, args.output)
    elif args.command == 'compare':
        return int(compare(args.local, args.remote, args.local_only))
    elif args.command == 'preflight':
        colab_job.check_tar(args.bundle / 'code.tar.gz', colab_job.MAX_BYTES, CUTOFF, allow_unscanned=True)
        for name in ('colab_tests_runner.py', 'code.tar.gz', 'manifest.json', 'requirements.lock.txt'):
            colab_job.inspect_file(args.bundle / name)
        colab_job.scan_sensitive_file(args.bundle / 'colab_tests_runner.py')
        for name in ('manifest.json', 'requirements.lock.txt'):
            colab_job.check_dates(args.bundle / name, CUTOFF, allow_unscanned=True)
        print('Local preflight passed')
    else:
        bundle = args.bundle.resolve()
        job = ROOT / '.agents/scripts/colab_job.py'
        command = ['python3', str(job), 'run', '--script', str(bundle / 'colab_tests_runner.py')]
        for name in ('code.tar.gz', 'manifest.json', 'requirements.lock.txt'):
            command += ['--input', str(bundle / name)]
        for name in ('results.json', 'env.json'):
            command += ['--output', '/content/' + name + ':' + str(bundle / name)]
        command += ['--gpu', 'none', '--timeout', '6000', '--allow-unscanned', '--title', 'Colab pytest suites: archive preflight checked']
        print(shlex.join(['python3', str(Path(__file__).resolve()), 'preflight', str(bundle)]) + ' && ' + shlex.join(command))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
