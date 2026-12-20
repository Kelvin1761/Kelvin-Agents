"""In-memory timing for explicitly injected, isolated callables only.

No production import, filesystem, scheduling, clock changes or automatic fit.
Durations are inclusive; nested calls must not be summed as independent time.
"""
from collections import defaultdict
import time

LABELS = frozenset({'worker', 'context', 'history', 'fit_cache', 'fit_compute',
                    'preview_prior', 'dashboard_load'})


class Probe:
    def __init__(self, *, clock=time.monotonic):
        self._clock = clock
        self._stats = defaultdict(lambda: {'calls': 0, 'errors': 0, 'seconds': 0.0})

    def call(self, label, func, *args, **kwargs):
        if label not in LABELS:
            raise ValueError('unknown stage')
        row = self._stats[label]
        start = self._clock()
        row['calls'] += 1
        try:
            return func(*args, **kwargs)
        except BaseException:
            row['errors'] += 1
            raise
        finally:
            row['seconds'] += max(0.0, self._clock() - start)

    def summary(self):
        return {'timings_are_inclusive': True,
                'stages': {name: dict(values) for name, values in sorted(self._stats.items())}}
