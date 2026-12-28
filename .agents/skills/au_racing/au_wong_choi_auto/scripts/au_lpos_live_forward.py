#!/usr/bin/env python3
"""EXP-20261216-08: monitor frozen pre-race Logic; outcomes are sealed until 2,500 races."""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import math
import os
import sys
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILLS = HERE.parents[2]
REPO = SKILLS.parents[1]
for p in (HERE, SKILLS / 'shared_racing', SKILLS / 'shared_racing' / 'scripts',
          SKILLS / 'shared_racing' / 'race_reflector' / 'scripts', REPO):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

if str(SKILLS / 'shared_wong_choi') not in sys.path:  # 排最後：入面有同名 colab_job.py
    sys.path.append(str(SKILLS / 'shared_wong_choi'))
import rollback_verdict as rollback  # noqa: E402

EXPERIMENT_ID = 'EXP-20261216-08'
START_DATE = '2026-12-16'
TARGET_RACES = 2500


def collect(root, start=START_DATE):
    """Read only pre-race snapshots, never results or mutable meeting Logic."""
    from au_lpos_common import LPOS_STATUSES
    from corpus_paths import meeting_dirs
    from live_record_exclusions import is_excluded
    from engine_score import engine_score, require_complete_delta
    from unified_reflector_core import select_prerace_snapshot
    from sealed_snapshot import SealedSnapshot

    races = []
    for meeting in meeting_dirs(root):
        day = meeting.name[:10]
        if day < start or is_excluded('au', meeting.name):
            continue
        snapshot, created, cutoff = select_prerace_snapshot(meeting, 'au', required_glob='Race_*_Logic.json')
        if not snapshot or not created or not cutoff or created >= cutoff:
            continue
        sealed = SealedSnapshot(snapshot)
        docs = [(snapshot / name, json.loads(sealed.read(name)))
                for name in sealed.names('Race_*_Logic.json')]
        # Snapshots before the live implementation are outside the forward period.
        if not any('lpos_status' in (h.get('python_auto') or {})
                   for _, doc in docs for h in (doc.get('horses') or {}).values() if isinstance(h, dict)):
            continue
        for path, logic in docs:
            number = int(path.name.split('_')[1])
            rows = []
            require_complete_delta([h.get('python_auto') or {} for h in (logic.get('horses') or {}).values() if isinstance(h, dict) and not h.get('scratched')])
            for key, horse in (logic.get('horses') or {}).items():
                if not isinstance(horse, dict) or horse.get('scratched'):
                    continue
                auto = horse.get('python_auto') or {}
                if auto.get('ability_score') is None:
                    rows = []
                    break
                # An older or partial snapshot must not be silently counted as zero coverage.
                if auto.get('lpos_status') not in LPOS_STATUSES:
                    raise ValueError(f'{path}: missing Lpos status')
                base, cand = float(auto['score_pre_lpos']), engine_score(auto)
                if not math.isfinite(base) or not math.isfinite(cand):
                    raise ValueError(f'{path}: nonfinite score')
                n = int(horse.get('horse_number') or key)
                rows.append({'n': n, 'name': horse.get('horse_name', ''), 'base': base, 'cand': cand, 'status': auto['lpos_status']})
            if rows:
                rows.sort(key=lambda row: row['n'])
                races.append({'date': day, 'meeting': meeting.name, 'meeting_path': meeting,
                              'race': number, 'rows': rows})
    return sorted(races, key=lambda r: (r['date'], r['meeting'], r['race']))


def coverage(races):
    horses = sum(len(r['rows']) for r in races)
    ok = sum(x['status'] == 'ok' for r in races for x in r['rows'])
    def order(r, key):
        return [x['n'] for x in sorted(r['rows'], key=lambda x: (-x[key], x['n']))]
    return {'horses': horses, 'horses_with_lpos': ok, 'lpos_share': ok / horses if horses else None,
            'races_order_changed': sum(order(r, 'base') != order(r, 'cand') for r in races)}


def join_results(races):
    """Mark unusable races so they do not occupy places in the cohort."""
    from unified_reflector_core import find_existing_results_file, load_structured_results
    from au_lpos_common import _norm
    cache, joined = {}, []
    for race in races:
        meeting = race['meeting_path']
        if meeting not in cache:
            path = find_existing_results_file('au', meeting)
            cache[meeting] = load_structured_results('au', Path(path)) if path else {}
        result = cache[meeting].get(race['race']) or {}
        try:
            timetable = json.loads((meeting / 'Race_Start_Times.json').read_text(encoding='utf-8'))
        except (OSError, ValueError, TypeError):
            timetable = {}
        meta = result.get('meta') or {}
        cancelled = (str(race['race']) in {str(n) for n in timetable.get('abandoned', [])}
                     or str(meta.get('status') or '').lower() in ('b', 'abandoned', 'cancelled', 'canceled'))
        scratched = {str(n) for n in result.get('scratched_horse_numbers') or []}
        entries = result.get('results') or []
        actual = {}
        reason = None
        try:
            for entry in entries:
                no = str(entry.get('horse_no') or '')
                pos = int(entry.get('placing') or 0)
                marker = str(entry.get('finish_marker') or entry.get('status') or '').upper()
                name = _norm(entry.get('horse_name'))
                if not no or no in actual or not name or (not 0 < pos < 90 and marker not in ('DNF', 'LR')):
                    raise ValueError('incomplete')
                actual[no] = (name, pos if 0 < pos < 90 else 99)
            runners = [x for x in race['rows'] if str(x['n']) not in scratched]
            if len(runners) != len(actual) or len({str(x['n']) for x in runners}) != len(runners):
                raise ValueError('incomplete')
            if any(str(x['n']) not in actual or _norm(x.get('name')) != actual[str(x['n'])][0] for x in runners):
                reason = 'identity_mismatch'
            positions = [pos for _, pos in actual.values() if pos < 90]
            if set(positions) != set(range(1, max(positions, default=0) + 1)) or len(positions) < 3:
                raise ValueError('incomplete')
            rows = [dict(x, pos=actual[str(x['n'])][1]) for x in runners]
        except (ValueError, TypeError, KeyError):
            rows, reason = [], 'incomplete_results'
        if cancelled or reason or not rows:
            joined.append(dict(race, excluded_reason='cancelled' if cancelled else reason or 'incomplete_results'))
        else:
            joined.append(dict(race, rows=rows))
    return joined


def verdict_path():
    from wongchoi_paths import DATA_ROOT
    return Path(DATA_ROOT) / 'WongChoiControl' / 'forward_verdicts' / f'{EXPERIMENT_ID}.json'


def evaluate(races):
    from au_lpos_forward import evaluate as evaluate_existing
    result = evaluate_existing(races)
    group = {"primary_regression": "primary", "ranking_metric_harm": "ranking"}.get(result["reason"])
    decision = rollback.fixed_rule_judgment("lpos_live_forward", EXPERIMENT_ID, START_DATE,
                                            result, result[group] if group else ())
    return {**result, "keep": decision["state"] != rollback.ROLLBACK, "rollback_decision": decision}


def run(root, output, *, today=None, verdict_file=None):
    output = Path(output)
    verdict_file = Path(verdict_file or verdict_path())
    verdict_file.parent.mkdir(parents=True, exist_ok=True)
    # Hold the lock across evaluation so concurrent runs cannot judge twice.
    with open(str(verdict_file) + '.lock', 'a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        today = today or datetime.now(__import__('zoneinfo').ZoneInfo('Australia/Sydney')).date()
        frozen = json.loads(verdict_file.read_text(encoding='utf-8')) if verdict_file.exists() else None
        if frozen:
            status = dict(frozen['status'])
            status.update(state='evaluated', outcomes_visible=True, evaluation=frozen['evaluation'])
        else:
            cohort_file = verdict_file.with_suffix('.cohort.json')
            races = json.loads(cohort_file.read_text(encoding='utf-8')) if cohort_file.exists() else collect(Path(root))
            first = (today - timedelta(days=6)).isoformat()
            recent = [r for r in races if first <= r['date'] <= today.isoformat()]
            checked = races if cohort_file.exists() else join_results(races)
            included = [r for r in checked if not r.get('excluded_reason')]
            excluded = [r for r in checked if r.get('excluded_reason')]
            status = {'experiment': EXPERIMENT_ID, 'start_date': START_DATE, 'target_races': TARGET_RACES,
                      'races_collected': len(included), 'races_snapshotted': len(races),
                      'excluded': [{'meeting': r['meeting'], 'race': r['race'],
                                    'excluded_reason': r['excluded_reason']} for r in excluded],
                      'coverage': coverage(races), 'coverage_7d': coverage(recent),
                      'coverage_7d_end': today.isoformat(), 'outcomes_visible': False,
                      'state': 'collecting', 'generated_at': datetime.now(timezone.utc).isoformat()}
            if cohort_file.exists():
                cohort_bytes = cohort_file.read_bytes()
                cohort = json.loads(cohort_bytes)
                if len(cohort) != TARGET_RACES:
                    raise ValueError('frozen cohort size mismatch')
            elif len(included) >= TARGET_RACES:
                cohort = [dict(r, meeting_path=str(r['meeting_path'])) for r in included[:TARGET_RACES]]
                cohort_bytes = json.dumps(cohort, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()
                fd, temp = tempfile.mkstemp(dir=verdict_file.parent, prefix='.lpos-cohort-')
                try:
                    with os.fdopen(fd, 'wb') as fh:
                        fh.write(cohort_bytes)
                        fh.flush()
                        os.fsync(fh.fileno())
                    os.link(temp, cohort_file)
                finally:
                    os.unlink(temp)
            else:
                cohort = None
            if cohort is not None:
                status['races_collected'] = TARGET_RACES
                frozen = {'experiment': EXPERIMENT_ID, 'cohort_sha256': hashlib.sha256(cohort_bytes).hexdigest(),
                          'included': [{'meeting': r['meeting'], 'race': r['race']} for r in cohort],
                          'status': status, 'evaluation': evaluate(cohort)}
                fd, temp = tempfile.mkstemp(dir=verdict_file.parent, prefix='.lpos-verdict-')
                try:
                    with os.fdopen(fd, 'w', encoding='utf-8') as fh:
                        json.dump(frozen, fh, ensure_ascii=False, indent=1)
                        fh.flush()
                        os.fsync(fh.fileno())
                    os.link(temp, verdict_file)
                finally:
                    os.unlink(temp)
                status.update(state='evaluated', outcomes_visible=True, evaluation=frozen['evaluation'])
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(status, ensure_ascii=False, indent=1), encoding='utf-8')
    return status


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument('--data-root')
    parser.add_argument('--output', required=True)
    args = parser.parse_args(argv)
    from au_archive_calibrator import ARCHIVE_ROOT
    run(args.data_root or ARCHIVE_ROOT, args.output)
    return 0


if __name__ == '__main__':
    sys.exit(main())
