#!/usr/bin/env python3
"""Read-only production inputs; replay into external scratch, compare old and new."""
import collections
import json
import math
import os
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve()
NEW = HERE.parents[4]
SCRATCH = Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/au-port4')
OLD = SCRATCH / 'old-git'
ROOT = Path.home() / 'WongChoiData/Wong Choi Horse Race Analysis/AU_Racing'
LOGS = Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/betfair-market-log')
FILES = ('AU_Benter_Stage2.jsonl', 'AU_Benter_Stage2_Results.jsonl')
DAYS = ('2026-12-16', '2026-12-17', '2026-12-18', '2026-12-19', '2026-12-20')


def read(path):
    return [json.loads(x) for x in path.read_text().splitlines() if x.strip()]


def worker(repo, side):
    scripts = repo / '.agents/skills/au_racing/au_wong_choi_auto/scripts'
    sys.path.insert(0, str(scripts))
    import au_benter_stage2 as stage
    import au_fit_calibration_forward as calibration
    output = SCRATCH / side
    output.mkdir(parents=True, exist_ok=True)
    seeds = {f: read(SCRATCH / 'inputs' / f) for f in FILES}
    all_rows = {}
    statuses = {}
    for day in DAYS:
        dest = output / day
        dest.mkdir(exist_ok=True)
        for name in FILES:
            (dest / name).write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in seeds[name] if r.get('day', '') < day))
        statuses[day] = stage.run_day(day, data_root=ROOT, output_root=dest, log_root=LOGS)
        all_rows[day] = {f: [r for r in read(dest / f) if r.get('day') == day] for f in FILES}
        print(side, day, statuses[day], flush=True)
    frozen = set(json.loads((SCRATCH / 'inputs/EXP-20261208-02.frozen-exclusions.json').read_text()))
    rows, counts, blocked = calibration.collect(ROOT, today='2026-12-21', frozen=frozen)
    result = {'stage': all_rows, 'stage_status': statuses,
              'calibration': rows, 'calibration_counts': counts, 'blocked': blocked}
    (output / 'output.json').write_text(json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False))


def differences(a, b, path=''):
    if isinstance(a, (int, float)) and not isinstance(a, bool) and isinstance(b, (int, float)) and not isinstance(b, bool):
        return [] if math.isclose(a, b, rel_tol=0, abs_tol=1e-9) else [path]
    if type(a) != type(b):
        return [path]
    if isinstance(a, dict):
        result = [path + '/' + str(k) for k in a.keys() ^ b.keys()]
        for k in a.keys() & b.keys():
            result.extend(differences(a[k], b[k], path + '/' + str(k)))
        return result
    if isinstance(a, list):
        if len(a) != len(b):
            return [path + '/length']
        result = []
        for i, (x, y) in enumerate(zip(a, b)):
            result.extend(differences(x, y, path + '/' + str(i)))
        return result
    return [] if a == b else [path]


def keyed(rows):
    result = {}
    for row in rows:
        key = '|'.join(str(row.get(k, '')) for k in ('day', 'meeting', 'race', 'arm'))
        if key in result:
            raise ValueError('duplicate stage key: ' + key)
        result[key] = row
    return result


def archive_comparison(archive, replay):
    original, rerun = keyed(archive), keyed(replay)
    changes, categories = {}, collections.Counter()
    for key in sorted(original.keys() | rerun.keys()):
        if key not in original:
            paths, category = ['missing archive row'], 'missing_archive_row'
        elif key not in rerun:
            paths, category = ['missing replay row'], 'missing_replay_row'
        else:
            paths = differences(original[key], rerun[key])
            if not paths:
                continue
            before, after = original[key].get('status'), rerun[key].get('status')
            if before == 'settle_error' and after == 'matched':
                category = 'settle_error_to_matched_possible_environment_or_later_data'
            elif before != after:
                category = f'status_{before}_to_{after}'
            else:
                category = 'same_status_field_differences'
        categories[category] += 1
        changes[key] = {'category': category, 'paths': paths}
    return {'archive_rows': len(original), 'replay_rows': len(rerun),
            'different_rows': len(changes), 'categories': dict(sorted(categories.items())),
            'differences': changes}


def main():
    if len(sys.argv) == 4 and sys.argv[1] == '--worker':
        worker(Path(sys.argv[2]), sys.argv[3])
        return
    if not os.path.ismount('/Volumes/Kelvin Hardisk 1') or not (OLD / '.agents').is_dir():
        raise RuntimeError('external disk or origin/main checkout unavailable')
    inputs = SCRATCH / 'inputs'
    inputs.mkdir(parents=True, exist_ok=True)
    for name in FILES:
        (inputs / name).write_bytes((ROOT / name).read_bytes())
    frozen_path = Path.home() / 'WongChoiData/WongChoiControl/forward_verdicts/EXP-20261208-02.frozen-exclusions.json'
    (inputs / frozen_path.name).write_bytes(frozen_path.read_bytes())
    for repo, side in ((OLD, 'old-run'), (NEW, 'new-run')):
        subprocess.run([sys.executable, str(HERE), '--worker', str(repo), side], check=True, env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1', 'TMPDIR': str(SCRATCH)})
    old = json.loads((SCRATCH / 'old-run/output.json').read_text())
    new = json.loads((SCRATCH / 'new-run/output.json').read_text())
    report = {'tolerance_absolute': 1e-9, 'days_requested': DAYS, 'source_counts': {}, 'stage': {}, 'calibration': {}}
    for name in FILES:
        report['source_counts'][name] = dict(sorted(collections.Counter(r.get('day') for r in read(inputs / name)).items()))
    for day in DAYS:
        report['stage'][day] = {}
        for name in FILES:
            a, b = (keyed(x['stage'][day][name]) for x in (old, new))
            keys = a.keys() | b.keys()
            changed = {k: differences(a[k], b[k]) if k in a and k in b else ['missing row'] for k in keys}
            changed = {k: v for k, v in changed.items() if v}
            report['stage'][day][name] = {'old_rows': len(a), 'new_rows': len(b), 'different_rows': len(changed), 'differences': changed}
    report['archive_comparison'] = {}
    for day in DAYS:
        report['archive_comparison'][day] = {}
        for name in FILES:
            archived = [r for r in read(inputs / name) if r.get('day') == day]
            report['archive_comparison'][day][name] = archive_comparison(
                archived, new['stage'][day][name])
    # Rows contain no runner identifier: compare ordered outputs, explicitly recording length mismatches.
    a, b = old['calibration'], new['calibration']
    changed = {str(i): differences(x, y) for i, (x, y) in enumerate(zip(a, b))}
    changed = {k: v for k, v in changed.items() if v}
    report['calibration'] = {'days_old': sorted({x['date'] for x in a}), 'days_new': sorted({x['date'] for x in b}), 'old_rows': len(a), 'new_rows': len(b), 'different_rows_paired': len(changed), 'unpaired_rows': abs(len(a)-len(b)), 'differences': changed, 'metadata_differences': differences({k: old[k] for k in ('calibration_counts','blocked')}, {k: new[k] for k in ('calibration_counts','blocked')})}
    report['status_differences'] = differences(old['stage_status'], new['stage_status'])
    text = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True)
    (SCRATCH / 'results.json').write_text(text + '\n')
    (HERE.parent / 'results.json').write_text(text + '\n')
    print('results written', flush=True)


if __name__ == '__main__':
    main()
