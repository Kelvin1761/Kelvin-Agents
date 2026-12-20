"""Optional aggregate I/O phase timing; caller supplies and isolates modules.

Temporarily wraps global pathlib/hashlib functions: use only in a single-threaded,
isolated diagnostic process. It never opens files or calls the feed by itself.
"""
from collections import defaultdict
from functools import wraps
import hashlib
from pathlib import Path
from threading import local
from time import perf_counter

OPS = ('read_bytes', 'read_text', 'stat', 'is_file', 'resolve')


def category(path):
    name = path.name
    if name == 'manifest.json': return 'manifest'
    if name.startswith('Game_') and name.endswith('_Full_Analysis.md.market_legs.json'): return 'sidecar'
    if name.startswith('Game_') and name.endswith('_Full_Analysis.md'): return 'report'
    if name.startswith('Sportsbet_Odds_') and name.endswith('.json'): return 'odds'
    if name.startswith('nba_game_data_') and name.endswith('.json'): return 'game_data'
    return 'other'


class PublicationIOProbe:
    def __init__(self, tracking, feed=None, *, clock=perf_counter):
        self.tracking, self.feed, self.clock = tracking, feed, clock
        self.local = local()
        self.stats = defaultdict(lambda: {'calls':0, 'errors':0, 'seconds':0.})
        self.saved = []
        self.conflicts = 0
        self.active = False

    def _phase(self):
        stack = getattr(self.local, 'stack', [])
        return stack[-1] if stack else None

    def _record(self, key, start, failed):
        value = self.stats[key]
        value['calls'] += 1
        value['errors'] += bool(failed)
        value['seconds'] += max(0., self.clock()-start)

    def _scope(self, phase, fn, *args, **kwargs):
        stack = getattr(self.local, 'stack', None)
        if stack is None:
            stack = self.local.stack = []
        stack.append(phase)
        start = self.clock(); failed = False
        try:
            return fn(*args, **kwargs)
        except BaseException:
            failed = True
            raise
        finally:
            self._record(phase + '.total', start, failed)
            stack.pop()

    def _replace(self, obj, name, wrapper):
        previous = getattr(obj, name)
        setattr(obj, name, wrapper)
        self.saved.append((obj,name,previous,wrapper))

    def __enter__(self):
        if self.active: raise RuntimeError('already active')
        self.active = True
        try:
            for name in OPS:
                original = getattr(Path,name)
                def factory(op, fn):
                    @wraps(fn)
                    def wrapped(path, *args, **kwargs):
                        phase = self._phase()
                        if phase is None:
                            return fn(path,*args,**kwargs)
                        key = phase + '.' + op + '.' + category(path)
                        start=self.clock();failed=False
                        try:
                            return fn(path,*args,**kwargs)
                        except BaseException:
                            failed=True
                            raise
                        finally:
                            self._record(key,start,failed)
                    return wrapped
                self._replace(Path,name,factory(name,original))
            original_hash = hashlib.sha256
            @wraps(original_hash)
            def hashed(*args,**kwargs):
                phase=self._phase()
                if phase is None: return original_hash(*args,**kwargs)
                start=self.clock();failed=False
                try: return original_hash(*args,**kwargs)
                except BaseException:
                    failed=True
                    raise
                finally: self._record(phase+'.sha256_init',start,failed)
            self._replace(hashlib,'sha256',hashed)
            verified = self.tracking.verified_published_reports
            @wraps(verified)
            def publication(folder, target_date, firewall, **kwargs):
                @wraps(firewall)
                def firewall_timed(*a,**kw):
                    return self._scope('firewall',firewall,*a,**kw)
                return self._scope('publication',verified,folder,target_date,firewall_timed,**kwargs)
            self._replace(self.tracking,'verified_published_reports',publication)
            build = self.tracking.build_tracking
            @wraps(build)
            def tracking(*args,**kwargs):
                return self._scope('tracking',build,*args,**kwargs)
            self._replace(self.tracking,'build_tracking',tracking)
            if self.feed is not None:
                sidecar = self.feed.nba_report_sidecar
                @wraps(sidecar)
                def sidecar_timed(*args,**kwargs):
                    return self._scope('sidecar_check',sidecar,*args,**kwargs)
                self._replace(self.feed,'nba_report_sidecar',sidecar_timed)
        except BaseException:
            self.__exit__(None,None,None)
            raise
        return self

    def __exit__(self, exc_type, exc, tb):
        for obj,name,original,wrapper in reversed(self.saved):
            if getattr(obj,name,None) is wrapper:
                setattr(obj,name,original)
            else:
                self.conflicts += 1
        self.saved.clear()
        self.active = False
        return False

    def snapshot(self):
        return {'timings': {k:dict(v) for k,v in sorted(self.stats.items())},
                'restore_conflicts': self.conflicts}
