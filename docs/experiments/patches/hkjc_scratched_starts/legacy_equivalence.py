#!/usr/bin/env python3
"""Rebuild three HKJC cards in isolation and compare every JSON/CSV value.

The input allowlist excludes meeting results and result databases. All runtime
state and outputs live under --work-dir; no deployment or network refresh.
"""
import argparse
import collections
import csv
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[4]
MAIN = Path.home() / 'wt/hkjc-main-equiv'
SOURCE = Path.home() / 'WongChoiData/Wong Choi Horse Race Analysis/HK_Racing'
DAYS = ('2026-12-13_ShaTin', '2026-12-09_HappyValley', '2026-12-06_ShaTin')

def prepare(source, target):
    target.mkdir(parents=True)
    for p in source.iterdir():
        if p.is_symlink():
            raise ValueError(f'symlink in meeting: {p}')
        if p.is_file() and (re.search(r' Race \d+ (?:賽績|排位表|晨操)\.(?:md|json)$', p.name) or p.name == 'Draw_Stats.json' or p.name.endswith('全日出賽馬匹資料 (PDF).md')):
            shutil.copy2(p, target / p.name)
    cache = source / '.hkjc_cache/profile_cache.json'
    if cache.is_file() and not cache.is_symlink():
        (target / '.hkjc_cache').mkdir()
        cached = json.loads(cache.read_text(encoding='utf-8'))
        # Freeze the existing cache contents for all three runs; otherwise the
        # normal 48h TTL causes network refreshes and non-identical inputs.
        for entry in cached.values():
            entry['_ts'] = time.time()
        (target / '.hkjc_cache/profile_cache.json').write_text(json.dumps(cached, ensure_ascii=False), encoding='utf-8')

def diff(a, b, path, out):
    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(a.keys() | b.keys()):
            if k not in a or k not in b:
                out.append((f'{path}.{k}', a.get(k, '<missing>'), b.get(k, '<missing>')))
            else:
                diff(a[k], b[k], f'{path}.{k}', out)
    elif isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            out.append((path + '.length', len(a), len(b)))
        for i, (x, y) in enumerate(zip(a, b)):
            diff(x, y, f'{path}[{i}]', out)
    elif type(a) in (int, float) and type(b) in (int, float):
        if not math.isclose(a, b, rel_tol=0, abs_tol=1e-9):
            out.append((path, a, b))
    elif isinstance(a, str) and isinstance(b, str) and re.fullmatch(r'[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?', a) and re.fullmatch(r'[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?', b):
        if not math.isclose(float(a), float(b), rel_tol=0, abs_tol=1e-9):
            out.append((path, a, b))
    elif a != b or type(a) is not type(b):
        out.append((path, a, b))

def load(path):
    if path.suffix == '.json':
        return json.loads(path.read_text(encoding='utf-8'))
    with path.open(encoding='utf-8-sig', newline='') as f:
        reader = csv.DictReader(f)
        if not reader.fieldnames or not {'race_number', 'horse_number'}.issubset(reader.fieldnames):
            raise ValueError(f'CSV missing identity columns: {path}')
        rows, order = {}, []
        for row in reader:
            key = f"{row['race_number']}:{row['horse_number']}"
            if key in rows or None in row:
                raise ValueError(f'CSV duplicate identity or malformed row: {path}: {key}')
            rows[key] = row
            order.append(key)
        return {'columns': reader.fieldnames, 'row_order': order, 'rows': rows}

def compare(left, right):
    patterns = ('Race_*_Logic.json', '*_Auto_Scoring.csv')
    a = {p.name: p for pattern in patterns for p in left.glob(pattern)}
    b = {p.name: p for pattern in patterns for p in right.glob(pattern)}
    if not all(any(left.glob(pattern)) and any(right.glob(pattern)) for pattern in patterns) or a.keys() != b.keys():
        raise RuntimeError(f'Output files missing or differ: {a.keys() ^ b.keys()}')
    rows = []
    for name in sorted(a):
        diff(load(a[name]), load(b[name]), name, rows)
    return rows

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--work-dir', type=Path, required=True, help='New directory inside TMPDIR')
    ap.add_argument('--main', type=Path, default=MAIN)
    ap.add_argument('--day', choices=DAYS, action='append', help='Limit to selected meetings')
    args = ap.parse_args()
    tmp = Path(os.environ.get('TMPDIR', '/tmp')).resolve()
    work = args.work_dir.resolve()
    if not work.is_relative_to(tmp) or work == tmp or work.exists():
        raise ValueError('work-dir must be a new directory inside TMPDIR')
    work.mkdir(parents=True)
    # Validation nonce hashes time.time(); freeze it identically, rather than
    # omitting that field from the comparison. Monotonic time is unaffected.
    site = work / 'site'
    site.mkdir()
    (site / 'sitecustomize.py').write_text('import time\ntime.time = lambda: 1797470000.0\n', encoding='utf-8')
    stats_source = SOURCE / 'HKJC_Race_Results_Database/comprehensive_stats'
    stats = work / 'hk/HKJC_Race_Results_Database/comprehensive_stats'
    for p in stats_source.rglob('*.csv'):
        # These are race-level results, not aggregated jockey/trainer statistics.
        if p.is_symlink():
            raise ValueError(f'symlink in stats: {p}')
        if 'result' in p.name.lower() or p.parts[-2] == 'Full':
            continue
        dest = stats / p.relative_to(stats_source)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(p, dest)
    env = os.environ.copy()
    for key in ('WC_HKJC_LIVE_CARD', 'WC_HKJC_FREEZE_STATS_TO', 'WC_HKJC_SHADOW', 'WC_HKJC_STATS_ROOT', 'WC_HKJC_PROFILE_CACHE_DIR'):
        env.pop(key, None)
    env.update(WONGCHOI_DATA_ROOT=str(work / 'data'), WONGCHOI_HK_DATA_ROOT=str(work / 'hk'),
               WONGCHOI_CONTROL_STATE_ROOT=str(work / 'control'), WC_DISABLE_POST_SUCCESS_DEPLOY='1',
               PYTHONPYCACHEPREFIX=str(work / 'pycache'), PYTHONHASHSEED='0',
               HTTP_PROXY='http://127.0.0.1:9', HTTPS_PROXY='http://127.0.0.1:9', NO_PROXY='',
               PYTHONPATH=str(site) + os.pathsep + env.get('PYTHONPATH', ''))
    summary = {}
    for day in args.day or DAYS:
        outputs = {}
        for label, repo, legacy in (('main', args.main, '1'), ('legacy', ROOT, '1'), ('new', ROOT, '0')):
            dest = work / label / day
            prepare(SOURCE / day, dest)
            this_env = dict(env, WC_HKJC_LEGACY_SCRATCH_COUNT=legacy)
            scripts = repo / '.agents/scripts'
            orch = repo / '.agents/skills/hkjc_racing/hkjc_wong_choi/scripts/hkjc_orchestrator.py'
            commands = [[sys.executable, str(scripts / 'run_prerace_pipeline.py'), str(dest), '--skip-std-times', '--skip-draw', '--skip-stats', '--inject-workers', '2'],
                        [sys.executable, str(orch), str(dest), '--auto', '--skip-facts', '--skip-cloudflare-deploy']]
            with (work / f'{day}-{label}.log').open('w') as log:
                for cmd in commands:
                    print(f'{day} {label}: {Path(cmd[1]).name}', flush=True)
                    subprocess.run(cmd, cwd=work, env=this_env, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=1200)
            outputs[label] = dest
        legacy_diffs = compare(outputs['main'], outputs['legacy'])
        new_diffs = compare(outputs['main'], outputs['new'])
        summary[day] = {'legacy_count': len(legacy_diffs), 'new_count': len(new_diffs),
                        'legacy_differences': legacy_diffs, 'new_differences': new_diffs}
        (work / 'differences.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
        print(f'{day}: legacy={len(legacy_diffs)}, new={len(new_diffs)}', flush=True)
    return int(any(v['legacy_count'] for v in summary.values()))

if __name__ == '__main__':
    sys.exit(main())
