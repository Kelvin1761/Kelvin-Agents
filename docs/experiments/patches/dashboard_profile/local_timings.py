"""Opt-in, in-memory timers for an already-isolated dashboard render.

No imports of dashboard modules, I/O, network, or execution of the feed occur
here. Caller passes already-imported modules and performs its own isolation.
"""
from collections import defaultdict
from functools import wraps
from threading import Lock, local
from time import perf_counter

# Names are fixed so reports contain no arguments, paths, record identifiers or values.
TARGETS = {
    'render': ('build_multisport_feed',),
    'feed': ('build_multisport_feed', 'export_nba_snapshot', 'export_tennis_snapshot',
             'validate_multisport_feed', '_tennis_strategy_state', '_tennis_coverage',
             '_tennis_input_completeness', '_tennis_verified_record',
             '_export_tennis_recommendations_snapshot', '_export_tennis_singles',
             '_export_tennis_reference_singles', '_export_tennis_combos',
             'nba_report_sidecar', 'nba_combos'),
    'tracking': ('export_tracking', 'build_tracking', 'verified_published_reports',
                 '_featured_records', '_featured_v2', '_recal_forward', '_bet_return_days',
                 '_featured_forward_counts', 'ladbrokes_summary'),
    'clv': ('annotate', 'quotes', 'day_quotes', '_day_index'),
    'ledger': ('read_rows',),
}
DETAIL = {'clv': ('clv_for',), 'tracking': ('_verified_settlement', '_why')}


class Probe:
    """Temporarily wrap specified module attributes; snapshot aggregates only.

    Inclusive times overlap. Exclusive time excludes only instrumented nested
    calls on the same thread; it includes all other work and waiting. The caller
    must finish worker threads before leaving the context.
    """
    def __init__(self, modules, *, detail=False, clock=perf_counter):
        unknown = set(modules) - set(TARGETS)
        if unknown:
            raise ValueError('unknown module role')
        self.modules = dict(modules)
        self.detail = detail
        self.clock = clock
        self._lock = Lock()
        self._local = local()
        self._stats = defaultdict(lambda: {'calls':0,'errors':0,'inclusive_s':0.,'exclusive_s':0.,'max_s':0.})
        self._installed = []
        self._missing = []
        self._restore_conflicts = 0
        self._active = False

    def _wrap(self, name, fn):
        @wraps(fn)
        def timed(*args, **kwargs):
            stack = getattr(self._local, 'stack', None)
            if stack is None:
                stack = self._local.stack = []
            frame = {'child':0.}
            start = self.clock()
            stack.append(frame)
            failed = False
            try:
                return fn(*args, **kwargs)
            except BaseException:
                failed = True
                raise
            finally:
                elapsed = max(0., self.clock()-start)
                stack.pop()
                if stack:
                    stack[-1]['child'] += elapsed
                with self._lock:
                    stat = self._stats[name]
                    stat['calls'] += 1
                    stat['errors'] += failed
                    stat['inclusive_s'] += elapsed
                    stat['exclusive_s'] += max(0., elapsed-frame['child'])
                    stat['max_s'] = max(stat['max_s'], elapsed)
        return timed

    def __enter__(self):
        if self._active:
            raise RuntimeError('probe already active')
        self._active = True
        try:
            for role, module in self.modules.items():
                names = TARGETS[role] + (DETAIL.get(role, ()) if self.detail else ())
                for name in names:
                    fn = getattr(module, name, None)
                    label = role + '.' + name
                    if not callable(fn):
                        self._missing.append(label)
                        continue
                    wrapper = self._wrap(label, fn)
                    setattr(module, name, wrapper)
                    self._installed.append((module,name,fn,wrapper))
        except BaseException:
            self.__exit__(None,None,None)
            raise
        return self

    def __exit__(self, exc_type, exc, tb):
        for module,name,original,wrapper in reversed(self._installed):
            if getattr(module,name,None) is wrapper:
                setattr(module,name,original)
            else:
                self._restore_conflicts += 1
        self._installed.clear()
        self._active = False
        return False

    def snapshot(self):
        with self._lock:
            return {'timings':{k:dict(v) for k,v in sorted(self._stats.items())},
                    'missing_hooks':sorted(self._missing),
                    'restore_conflicts':self._restore_conflicts}
