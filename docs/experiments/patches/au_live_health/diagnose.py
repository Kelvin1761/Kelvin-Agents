"""Read-only AU night-health diagnosis for explicitly selected two manifest days."""
import argparse
from datetime import datetime
import importlib.util
import json
from pathlib import Path
import shutil
import sys
import tempfile
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO / '.agents/scripts'))
spec = importlib.util.spec_from_file_location('data_health_daily', REPO / '.agents/scripts/data_health_daily.py')
D = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = D
spec.loader.exec_module(D)


def scoped_snapshot(runs, temp, days):
    n = 0
    for day in days:
        for p in sorted((Path(runs) / 'au' / day).glob('*/*/attempt-*.json')):
            dest = Path(temp) / 'au' / day / p.relative_to(Path(runs) / 'au' / day)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, dest)
            n += 1
    return n


def status_at(now, runs):
    with tempfile.TemporaryDirectory(prefix='au-health-manifests-') as tmp:
        n = scoped_snapshot(runs, tmp, ('2026-12-19','2026-12-20'))
        expected = D.au_expected(now, Path(tmp))
        active = D.manifest_activity('au', now, Path(tmp))
        with patch.object(D, 'au_expected', lambda ts, ignored=None: D_expected(ts, Path(tmp))):
            sources = [s for s in D.build_sources(now, Path(tmp)) if s.domain == 'au' and s.name in (
                'Racecard（每個今日場次都要有）', 'Formguide（每個今日場次都要有）',
                'Sportsbet 賠率快照（逐場；未開盤場次豁免）', 'Betfair 賠率（逐場）')]
            results = D.check_sources(sources, now, {'au': active})
        return {'scoped_manifests': n, 'expected': {**expected, 'odds_not_open': sorted(expected['odds_not_open'])},
                'activity': active, 'source_status': [{'source':r['source'], 'status':r['status'], 'error':r['error']} for r in results]}


D_expected = D.au_expected


def sidecar(path, cutoff):
    data = json.loads(Path(path).read_text())
    discoveries = []
    for step in data.get('steps') or []:
        try:
            at = datetime.fromisoformat(step['at'])
        except (KeyError, ValueError, TypeError):
            continue
        if at.utcoffset() is not None and at <= cutoff and step.get('step') == 'discover' and step.get('status') == 'ok' and step.get('race_day') == '2026-12-20':
            discoveries.append({'at':at.isoformat(), 'venues': step.get('api_venues')})
    processed = []
    for x in data.get('meetings_processed') or []:
        try:
            at = datetime.fromisoformat(x['at'])
            if at.utcoffset() is None or at > cutoff:
                continue
        except (KeyError, TypeError, ValueError):
            continue
        if x.get('status') == 'analysed' and str(x.get('meeting', '')).startswith('2026-12-20 '):
            processed.append({k: x.get(k) for k in ('at','meeting','status','expected')})
    return {'current_sidecar_status': data.get('status'), 'current_sidecar_started': data.get('started_at'),
            'discoveries_by_cutoff': discoveries, 'analysed_by_cutoff': processed,
            'caveat': 'Current mutable sidecar is not a sealed as-of snapshot.'}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--at', required=True, help='timezone-aware timestamp')
    p.add_argument('--runs', required=True)
    p.add_argument('--evening-sidecar', required=True)
    a = p.parse_args()
    at = datetime.fromisoformat(a.at)
    if at.utcoffset() is None:
        p.error('timezone required')
    print(json.dumps({'at': at.isoformat(), 'manifest_replay': status_at(at.timestamp(), a.runs),
                      'current_sidecar': sidecar(a.evening_sidecar, at)}, ensure_ascii=False, indent=2))

if __name__ == '__main__':
    main()
