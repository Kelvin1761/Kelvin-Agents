"""Run independent mutants in isolated copies. Results are resumable JSON files."""
import argparse
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import shutil
import site
import subprocess
import sys
import tempfile
import time
import mutate

TESTS = '.agents/skills/hkjc_racing/hkjc_wong_choi_auto/tests'
DEFAULT = [[sys.executable, '-m', 'pytest', '-q', TESTS], [sys.executable, '.agents/skills/shared_racing/scripts/golden_scoring.py', '--platform', 'hkjc']]


def write_json(path, data):
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n')
    os.replace(tmp, path)


def run_one(root, commands, mutant, timeout, scratch):
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix='mutant-', dir=scratch) as temp:
        work = Path(temp) / 'repo'
        def ignore(directory, names):
            ignored = {n for n in names if n in ('.git', '__pycache__', '.pytest_cache', '.mypy_cache', '.ruff_cache', '.venv', 'venv') or n.endswith('.pyc') or (Path(directory) / n).is_symlink()}
            # Experiment artifacts are irrelevant and may include user data.
            if Path(directory).relative_to(root) == Path('docs'):
                ignored.add('experiments')
            return ignored
        shutil.copytree(root, work, ignore=ignore, symlinks=False)
        if mutant:
            path = work / mutant['file']
            path.write_text(mutate.apply(path.read_text(), mutant))
        env = os.environ.copy()
        env.update(PYTHONDONTWRITEBYTECODE='1', PYTHONPYCACHEPREFIX=str(Path(temp) / 'pycache'), HOME=str(Path(temp)), PYTEST_DISABLE_PLUGIN_AUTOLOAD='1')
        env['PYTHONPATH'] = os.pathsep.join(filter(None, [site.getusersitepackages(), env.get('PYTHONPATH', '')]))
        outputs = []
        status = 'survived'
        for command in commands:
            remaining = timeout - (time.monotonic() - started)
            if remaining <= 0:
                status = 'timeout'
                break
            try:
                p = subprocess.run(command, cwd=work, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=remaining)
            except subprocess.TimeoutExpired as exc:
                outputs.append({'command': command, 'output': (exc.stdout or b'').decode(errors='replace')[-12000:] if isinstance(exc.stdout, bytes) else (exc.stdout or '')[-12000:]})
                status = 'timeout'
                break
            outputs.append({'command': command, 'exit': p.returncode, 'output': p.stdout[-12000:]})
            if p.returncode:
                # pytest exit 1 = test failures; collection/configuration errors are inconclusive.
                caught = (('-m' in command and 'pytest' in command and p.returncode == 1) or ('golden_scoring.py' in ' '.join(command) and p.returncode == 1 and '評分 golden 唔一致' in p.stdout))
                if not caught:
                    status = 'error'
                elif status != 'error':
                    status = 'killed'
        return {'mutant': mutant, 'status': status, 'seconds': round(time.monotonic()-started, 2), 'outputs': outputs}


def source_digest(root):
    digest = hashlib.sha256()
    for directory, dirs, files in os.walk(root):
        base = Path(directory)
        dirs[:] = sorted(d for d in dirs if d not in ('.git', '__pycache__', '.pytest_cache', '.mypy_cache', '.ruff_cache', '.venv', 'venv') and not (base / d).is_symlink() and not (base.relative_to(root) == Path('docs') and d == 'experiments'))
        for name in sorted(files):
            path = base / name
            if path.is_symlink() or name.endswith('.pyc'):
                continue
            digest.update(str(path.relative_to(root)).encode() + b'\0')
            with path.open('rb') as f:
                for chunk in iter(lambda: f.read(1024 * 1024), b''):
                    digest.update(chunk)
    return digest.hexdigest()


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--root', type=Path, default=Path.cwd())
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--scratch', type=Path, required=True)
    p.add_argument('--workers', type=int, default=os.cpu_count() or 1)
    p.add_argument('--timeout', type=float, default=180)
    p.add_argument('--total-seconds', type=float, default=3600)
    p.add_argument('--seed', type=int, default=20261222)
    p.add_argument('--per-file', type=int, default=40, choices=range(1, 41))
    p.add_argument('--max-mutants', type=int)
    p.add_argument('--commands-json', type=Path, help='JSON list of argv lists, for controlled fixture suites')
    args = p.parse_args()
    if args.workers < 1 or args.timeout <= 0 or args.total_seconds <= 0 or (args.max_mutants is not None and args.max_mutants < 1):
        p.error('limits must be positive')
    root, output, scratch = args.root.resolve(), args.output.resolve(), args.scratch.resolve()
    if root == output or root in output.parents or root == scratch or root in scratch.parents:
        p.error('output and scratch must be outside root to avoid recursive copying')
    output.mkdir(parents=True, exist_ok=True)
    scratch.mkdir(parents=True, exist_ok=True)
    commands = json.loads(args.commands_json.read_text()) if args.commands_json else DEFAULT
    mutants = mutate.sample(root, args.seed, args.per_file)
    if args.max_mutants is not None:
        mutants = mutants[:args.max_mutants]
    config = {'commands': commands, 'timeout': args.timeout, 'mutants': mutants, 'source_digest': source_digest(root)}
    signature = hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()
    manifest = output / 'manifest.json'
    if manifest.exists() and json.loads(manifest.read_text())['signature'] != signature:
        raise SystemExit('Run configuration or source changed; use a new output directory')
    write_json(manifest, {'signature': signature, **config})
    start = time.monotonic()
    baseline = run_one(root, commands, None, min(args.timeout, args.total_seconds), scratch)
    write_json(output / 'baseline.json', baseline)
    if baseline['status'] != 'survived':
        raise SystemExit('Baseline failed or incomplete; no mutants run')
    pending = [m for m in mutants if not (output / (m['id'] + '.json')).exists()]
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
        running = {}
        while pending or running:
            while pending and len(running) < args.workers and time.monotonic()-start < args.total_seconds:
                m = pending.pop(0)
                remaining = args.total_seconds - (time.monotonic()-start)
                running[pool.submit(run_one, root, commands, m, min(args.timeout, remaining), scratch)] = m
            if not running:
                break
            done, _ = concurrent.futures.wait(running, return_when=concurrent.futures.FIRST_COMPLETED)
            for f in done:
                m = running.pop(f)
                try:
                    result = f.result()
                except Exception as exc:
                    result = {'mutant': m, 'status': 'error', 'error': repr(exc)}
                write_json(output / (m['id'] + '.json'), result)
                print(m['id'], result['status'], flush=True)
    print(f'completed {len(mutants)-len(pending)}/{len(mutants)}; remaining {len(pending)}')


if __name__ == '__main__':
    main()
