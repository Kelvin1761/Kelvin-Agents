"""Isolated synthetic NBA tracking profiler; no real roots, data, network or cache.

Calls the staging export_tracking with temporary synthetic inputs and stubbed
external readers. Emits counters and function-level timings only. Timing is
illustrative and cannot estimate production workload or correctness.
"""
from __future__ import annotations

import cProfile
from datetime import date, timedelta
import json
import os
from pathlib import Path
import pstats
import socket
import sys
import tempfile
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[4]
DASH = ROOT / 'Horse_Racing_Dashboard'
sys.path.insert(0, str(DASH))
sys.path.insert(0, str(ROOT / '.agents/skills/nba'))
sys.path.insert(0, str(ROOT / '.agents/scripts'))
sys.dont_write_bytecode = True


def _blocked(*args, **kwargs):
    raise RuntimeError('network forbidden')


def run(days=24, ledger_rows_per_day=120):
    if type(days) is not int or not 1 <= days <= 90 or type(ledger_rows_per_day) is not int or not 0 <= ledger_rows_per_day <= 500:
        raise ValueError('synthetic fixture size out of bounds')
    with tempfile.TemporaryDirectory(prefix='synthetic-tracking-') as tmp:
        base = Path(tmp)
        analysis, ledger, cache, clv = (base / x for x in ('analysis', 'market', 'cache', 'clv'))
        for directory in (analysis, ledger / 'ledger', cache, clv):
            directory.mkdir(parents=True)
        start = date(2026, 11, 20)
        for offset in range(days):
            day = (start + timedelta(days=offset)).isoformat()
            folder = analysis / (day + ' NBA Analysis')
            folder.mkdir()
            snapshot = folder / 'synthetic-snapshot'
            snapshot.mkdir()
            (snapshot / 'report.md').write_text('synthetic public report')
            (snapshot / 'report.md.market_legs.json').write_text(json.dumps({'featured': [], 'legs': []}))
            (snapshot / 'odds.json').write_text('{}')
            (snapshot / 'manifest.json').write_text(json.dumps({'snapshot_role': 'production'}))
            if day >= '2026-12-04':
                payload = {'tag': 'SYN_FAKE', 'target_date': day, 'decision': 'NO_BET',
                           'captured_at': day + 'T00:00:00+00:00',
                           'event_start_time': day + 'T01:00:00+00:00'}
                (folder / 'Ladbrokes_SGM_SYN_FAKE.json').write_text(json.dumps(payload))
            row = json.dumps({'target_date': day, 'row_type': 'price_obs', 'game_tag': 'SYN_FAKE'}) + '\n'
            (ledger / 'ledger' / (day + '.jsonl')).write_text(row * ledger_rows_per_day)
        counters = {'path_open': 0, 'ledger_open': 0, 'sidecar_read': 0, 'manifest_read': 0, 'odds_read': 0, 'path_read_text': 0, 'path_glob': 0, 'sorted_calls': 0}
        from builtins import sorted as builtin_sorted
        path_open, path_read_text, path_glob = Path.open, Path.read_text, Path.glob
        def tracked_open(path, *args, **kwargs):
            if base not in path.parents:
                raise PermissionError('outside synthetic root')
            counters['path_open'] += 1
            if ledger / 'ledger' in path.parents: counters['ledger_open'] += 1
            return path_open(path, *args, **kwargs)
        def tracked_read_text(path, *args, **kwargs):
            if base not in path.parents:
                raise PermissionError('outside synthetic root')
            counters['path_read_text'] += 1
            if path.name.endswith('.market_legs.json'): counters['sidecar_read'] += 1
            if path.name == 'manifest.json': counters['manifest_read'] += 1
            if path.name == 'odds.json': counters['odds_read'] += 1
            return path_read_text(path, *args, **kwargs)
        def tracked_glob(path, *args, **kwargs):
            if path != base and base not in path.parents:
                raise PermissionError('outside synthetic root')
            counters['path_glob'] += 1
            return path_glob(path, *args, **kwargs)
        def tracked_sorted(*args, **kwargs):
            counters['sorted_calls'] += 1
            return builtin_sorted(*args, **kwargs)
        with patch.object(socket.socket, 'connect', _blocked), patch.object(socket.socket, 'connect_ex', _blocked):
            from backend.services import nba_tracking as n
            # These normally consult control/forward boards, frozen private-card
            # sources or production research caches. All replaced before export.
            placeholders = {
                '_tracking_roots': lambda *_: [analysis], '_firewall': lambda: None,
                '_bet_return_days': lambda *a, **kw: [], '_featured_forward_counts': lambda: None,
                'verified_published_reports': lambda folder, day, *a, **kw: [
                    ('SYN_FAKE', folder / 'synthetic-snapshot' / 'report.md',
                     folder / 'synthetic-snapshot' / 'odds.json', day + 'T00:00:00+00:00')],
            }
            with patch.dict(os.environ, {'WONGCHOI_NBA_MARKET_LEDGER_ROOT': str(ledger)}, clear=False), \
                 patch.multiple(n, **placeholders), \
                 patch.object(Path, 'open', tracked_open), patch.object(Path, 'read_text', tracked_read_text), \
                 patch.object(Path, 'glob', tracked_glob), patch('builtins.sorted', tracked_sorted):
                runs = []
                for label in ('cold', 'warm'):
                    for key in counters:
                        counters[key] = 0
                    profiler = cProfile.Profile()
                    started = time.perf_counter()
                    profiler.enable()
                    result = n.export_tracking(analysis, clv_cache_dir=clv, cache_dir=cache)
                    profiler.disable()
                    runs.append((label, profiler, time.perf_counter() - started, dict(counters), result))
        wanted = {'export_tracking', 'build_tracking', '_featured_records', 'ladbrokes_summary',
                  'tracked_open', 'tracked_read_text', 'tracked_glob', 'tracked_sorted', 'loads',
                  'records', 'dashboard', 'day_legs', 'quotes', '_read', 'annotate'}
        summaries = {}
        for label, profiler, elapsed, counts, result in runs:
            functions = []
            for (_, _, name), (primitive, calls, own, cumulative, _) in pstats.Stats(profiler).stats.items():
                if name in wanted:
                    functions.append({'function': name, 'calls': calls, 'self_seconds': round(own, 6),
                                      'cumulative_seconds': round(cumulative, 6)})
            summaries[label] = {'elapsed_seconds': round(elapsed, 6), 'counters': counts,
                                'covered_days': len(result['covered_dates']), 'result_status': result['status'],
                                'v2_status': result['featured_v2']['status'], 'recal_status': result['recal_forward']['status'],
                                'functions': sorted(functions, key=lambda item: (-item['cumulative_seconds'], item['function']))}
        return {'synthetic_only': True, 'fixture_days': days, 'ledger_rows_per_day': ledger_rows_per_day,
                'runs': summaries,
                'cold_warm_equal_excluding_timestamp': ({k: v for k, v in runs[0][4].items() if k != 'generated_at'} ==
                                                        {k: v for k, v in runs[1][4].items() if k != 'generated_at'}),
                'isolation': 'temporary synthetic roots; private-card and forward-board readers stubbed; research/CLV caches isolated; network disabled',
                'limitations': 'synthetic only; one mock publication per day, no real picks, CLV records or meaningful research samples'}



if __name__ == '__main__':
    print(json.dumps(run(), indent=2, allow_nan=False))
