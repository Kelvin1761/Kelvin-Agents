"""Classify supplied aggregate research status; no access to jobs or private rows.

Input must already be a small, aggregate-only JSON object. This is an offline
snapshot classifier, not a queue reader, scheduler, approval, or verdict.
"""
from collections import Counter
from datetime import datetime, timezone
import argparse
import json
import math

SCREEN_STATES = {'blocked_full_dev_unverified', 'blocked_no_dev_adapter', 'pending_review'}


def _time(value):
    try:
        t = datetime.fromisoformat(value.replace('Z', '+00:00'))
        return t if t.utcoffset() is not None else None
    except (ValueError, AttributeError, TypeError):
        return None


def audit(snapshot, *, now, stale_hours):
    if not isinstance(now, datetime) or now.utcoffset() is None:
        raise ValueError('aware now required')
    if type(stale_hours) not in (int, float) or not math.isfinite(stale_hours) or stale_hours <= 0:
        raise ValueError('invalid diagnostic horizon')
    if not isinstance(snapshot, dict) or set(snapshot) != {'worker', 'screen', 'jobs'}:
        raise ValueError('expected aggregate worker, screen, jobs')
    worker, screen, jobs = snapshot['worker'], snapshot['screen'], snapshot['jobs']
    issues = Counter()
    if not isinstance(worker, dict) or not isinstance(screen, dict) or not isinstance(jobs, dict):
        raise ValueError('invalid aggregate')
    if set(worker) != {'status', 'mode', 'started_at', 'completed_at', 'research_task'}:
        raise ValueError('invalid worker fields')
    if set(screen) != {'status', 'evaluated', 'counts'}:
        raise ValueError('invalid screen fields')
    if set(jobs) != {'total', 'succeeded', 'failed', 'unknown', 'cu_measured_jobs', 'measured_cu'}:
        raise ValueError('invalid jobs fields')
    start, completed = _time(worker['started_at']), _time(worker['completed_at'])
    if not start or start > now or (completed and (completed > now or completed < start)):
        issues['worker_invalid_clock'] += 1
    elif worker['status'] == 'running':
        issues['worker_running_old' if (now - start).total_seconds() > stale_hours * 3600 else 'worker_running'] += 1
    elif worker['status'] == 'error':
        issues['worker_error'] += 1
    elif worker['status'] == 'ok' and completed:
        if (now - completed).total_seconds() > stale_hours * 3600:
            issues['worker_status_old'] += 1
    else:
        issues['worker_unknown'] += 1
    task = worker['research_task']
    if not isinstance(task, dict) or set(task) != {'status', 'screen_status', 'completed_at'}:
        issues['research_task_unknown'] += 1
    else:
        t = _time(task['completed_at'])
        if not t or t > now:
            issues['research_task_invalid_clock'] += 1
        elif (now - t).total_seconds() > stale_hours * 3600:
            issues['research_task_old'] += 1
        if task['status'] == 'error':
            issues['research_task_error'] += 1
        elif task['status'] != 'ok':
            issues['research_task_unknown'] += 1
        if task['screen_status'] != screen['status']:
            issues['screen_snapshot_mismatch'] += 1
    counts = screen['counts']
    if (not isinstance(counts, dict) or any(k not in SCREEN_STATES for k in counts)
            or any(type(n) is not int or n < 0 for n in counts.values())
            or type(screen['evaluated']) is not int or screen['evaluated'] < 0):
        issues['screen_invalid'] += 1
    else:
        if screen['status'] in ('missing_queue', 'empty'):
            issues['no_queue_or_drafts'] += 1
        elif screen['status'] == 'blocked_no_verified_full_dev':
            issues['screen_blocked_full_dev'] += 1
        elif screen['status'] == 'invalid_input':
            issues['screen_invalid_input'] += 1
        else:
            issues['screen_unknown'] += 1
        # Triage counts are not statistical evaluations or formal dev verdicts.
        if screen['evaluated'] == 0:
            issues['no_dev_verdicts'] += 1
        if screen['evaluated'] != 0:
            issues['unexpected_dev_verdict_count'] += 1
    fields = ('total', 'succeeded', 'failed', 'unknown', 'cu_measured_jobs')
    if (any(type(jobs[k]) is not int or jobs[k] < 0 for k in fields)
            or jobs['succeeded'] + jobs['failed'] + jobs['unknown'] != jobs['total']
            or jobs['cu_measured_jobs'] > jobs['total']
            or (jobs['measured_cu'] is not None and
                (type(jobs['measured_cu']) not in (int, float) or not math.isfinite(jobs['measured_cu']) or jobs['measured_cu'] < 0))
            or (jobs['cu_measured_jobs'] == 0) != (jobs['measured_cu'] is None)):
        issues['jobs_invalid'] += 1
    elif jobs['unknown'] or jobs['cu_measured_jobs'] < jobs['total']:
        issues['job_cost_or_outcome_incomplete'] += 1
    if worker.get('mode') == 'health':
        issues['health_mode_does_not_refresh_research'] += 1
    elif worker.get('mode') != 'all':
        issues['worker_mode_unknown'] += 1
    return {'diagnostic_only': True, 'issue_counts': dict(sorted(issues.items())),
            'triage_counts': dict(sorted(counts.items())) if isinstance(counts, dict) and set(counts) <= SCREEN_STATES
                               and all(type(v) is int and v >= 0 for v in counts.values()) else {},
            'job_totals': {k: jobs[k] for k in fields} if not issues.get('jobs_invalid') else None,
            'measured_cu': jobs['measured_cu'] if not issues.get('jobs_invalid') else None}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('aggregate_json', help='pre-sanitized aggregate JSON only')
    parser.add_argument('--stale-hours', type=float, required=True, help='diagnostic horizon; not an SLO')
    args = parser.parse_args()
    with open(args.aggregate_json, encoding='utf-8') as f:
        data = json.load(f)
    print(json.dumps(audit(data, now=datetime.now(timezone.utc), stale_hours=args.stale_hours), sort_keys=True))


if __name__ == '__main__':
    main()
