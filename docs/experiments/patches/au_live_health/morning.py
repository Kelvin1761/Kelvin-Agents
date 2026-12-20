"""Aggregate explicit AU run receipts; no runner prices or betting data."""
import argparse
from collections import Counter
from datetime import datetime
import json
from pathlib import Path
import re

DAY = '2026-12-19'
LINE = re.compile(r'^\[(2026-12-19T[^]]+)\] \[odds-snapshot\] (missing|partial|ok) (\{.*\})$')


def summarize(manifests):
    runs = []
    for m in manifests:
        outcomes, latest, seen = [], {}, set()
        for op in m.get('operations') or []:
            source = ((op.get('detail') or {}).get('source_payload') or {}) if isinstance(op,dict) else {}
            if not isinstance(source,dict):
                continue
            for step in source.get('steps') or []:
                if step.get('step') == 'odds-snapshot' and step.get('meeting'):
                    key = step['meeting']
                    latest[key] = {k: step.get(k) for k in ('at','status','races','expected','label')}
                    if step.get('status') in ('ok','partial'):
                        seen.add(key)
                if step.get('step') == 'outcome' and step.get('status') in ('partial','odds-degraded'):
                    outcomes.append({k:step.get(k) for k in ('at','status','meetings','display_issues','reasons') if k in step})
        runs.append({'state':m.get('state'), 'target_date':m.get('target_date'), 'started_at':m.get('started_at'),
                     'completed_at':m.get('completed_at'), 'latest_odds':latest,
                     'ever_partial_or_ok':sorted(seen), 'outcomes':outcomes})
    return runs


def snapshot_log(path):
    counts = Counter()
    entries = []
    with Path(path).open(encoding='utf-8',errors='replace') as f:
        for line in f:
            match = LINE.fullmatch(line.rstrip('\n'))
            if not match:
                continue
            try:
                payload = json.loads(match[3])
                stamp = datetime.fromisoformat(match[1])
            except (ValueError,TypeError):
                counts['bad_line'] += 1
                continue
            if stamp.utcoffset() is None or not str(payload.get('meeting','')).startswith(DAY + ' '):
                counts['wrong_scope'] += 1
                continue
            entries.append({'at':match[1], 'status':match[2],
                            **{k:payload.get(k) for k in ('meeting','label','races','expected','scored') if k in payload}})
            counts['entries'] += 1
    return {'counts':dict(counts), 'entries':entries}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--manifest', type=Path, action='append', required=True)
    p.add_argument('--log', type=Path, required=True)
    a = p.parse_args()
    for path in a.manifest:
        if DAY not in path.parts or not path.name.startswith('attempt-'):
            p.error('manifest must be in the 2026-12-19 run directory')
    m = [json.loads(path.read_text()) for path in a.manifest]
    print(json.dumps({'runs':summarize(m), 'operational_log':snapshot_log(a.log),
                      'caveat':'Run records and log do not prove complete runner prices or publication before off.'},ensure_ascii=False,indent=2))

if __name__ == '__main__':
    main()
