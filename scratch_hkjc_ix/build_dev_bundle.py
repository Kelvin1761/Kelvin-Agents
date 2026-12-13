#!/usr/bin/env python3
"""Package only dated, original race cards/results; never open mixed-date sources."""
from __future__ import annotations
import hashlib
import json
import re
import subprocess
import tarfile
from pathlib import Path

ROOT = Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/hkjc-history/replay_all')
VOLUME = '/Volumes/Kelvin Hardisk 1'
OUTPUT = Path(VOLUME) / 'WongChoi-Archive/scratch/hkjc-ix-20261214/dev_bundle.tar.gz'
LOW, HIGH = '2019-09-01', '2024-07-31'
DAY = re.compile(r'^(\d{4}-\d{2}-\d{2})_(ShaTin|HappyValley)$')
RACE = re.compile(r'^(\d{2}-\d{2}) Race (\d+) (排位表|賽績)\.md$')


def main():
    mounts = subprocess.check_output(['mount'], text=True)
    if not any(f' on {VOLUME} (' in line for line in mounts.splitlines()):
        raise RuntimeError('external volume is not mounted')
    selected = []
    for meeting in sorted(ROOT.iterdir()):
        match = DAY.fullmatch(meeting.name)
        if not match or not LOW <= match[1] <= HIGH or meeting.is_symlink() or not meeting.is_dir():
            continue
        races = set()
        files = []
        for path in sorted(meeting.iterdir()):
            m = RACE.fullmatch(path.name)
            if m and m[1] == match[1][5:] and not path.is_symlink() and path.is_file():
                files.append(path)
                if m[3] == '賽績':
                    races.add(int(m[2]))
        selected.append((meeting, files, races))
    if not selected or not all(files and races for _, files, races in selected):
        raise RuntimeError('empty selection or meeting without race inputs')
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(OUTPUT, 'w:gz') as archive:
        for meeting, files, _ in selected:
            for path in files:
                archive.add(path, arcname=f'replay_all/{meeting.name}/{path.name}', recursive=False)
    digest_state = hashlib.sha256()
    with OUTPUT.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest_state.update(chunk)
    digest = digest_state.hexdigest()
    print(json.dumps({'output': str(OUTPUT), 'sha256': digest,
                      'meeting_days': len({m.name[:10] for m, _, _ in selected}),
                      'meetings': len(selected), 'races': sum(len(r) for _, _, r in selected),
                      'excluded': ['all JSON/JSONL, including Race_*_Logic.json and daily results',
                                   'Facts.md, horse profiles, mixed-date indexes and fit resources'],
                      'complete_for_replay': False}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
