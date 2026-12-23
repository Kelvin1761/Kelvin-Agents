"""Colab entry point: use only the archive produced by colab_tests.py build."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile

BASE = Path('/content')
root = BASE / 'mutation-repo'
root.mkdir(exist_ok=True)
with tarfile.open(BASE / 'code.tar.gz') as archive:
    archive.extractall(root, filter='data')
results = BASE / 'mutation-results'
results.mkdir(exist_ok=True)
resume = BASE / 'resume.tar.gz'
if resume.exists():
    with tarfile.open(resume) as archive:
        archive.extractall(results, filter='data')
config_file = BASE / 'mutation-config.json'
config = json.loads(config_file.read_text()) if config_file.exists() else {}
command = [sys.executable, str(BASE / 'run_mutants.py'), '--root', str(root), '--output', str(results), '--scratch', str(BASE / 'mutation-scratch'), '--total-seconds', str(config.get('total_seconds', 5400)), '--workers', str(config.get('workers', os.cpu_count() or 1))]
(BASE / 'mutation-scratch').mkdir(exist_ok=True)
try:
    lock = BASE / 'requirements.lock.txt'
    if lock.exists() and lock.read_text().strip():
        install = subprocess.run([sys.executable, '-m', 'pip', 'install', '-r', str(lock)], cwd=BASE, timeout=600)
        if install.returncode:
            raise RuntimeError('dependency installation failed')
    proc = subprocess.run(command, cwd=BASE)
    (results / 'runner-exit.txt').write_text(str(proc.returncode) + '\n')
finally:
    with tarfile.open(BASE / 'mutation-results.tar.gz', 'w:gz') as archive:
        archive.add(results, arcname='.')
