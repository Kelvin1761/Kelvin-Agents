"""Synthetic timing events, no subprocesses or external files."""
import io
import json
import os
from pathlib import Path
import sys
import tempfile

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import hkjc_shadow_timing as t


def test_real_anonymous_descriptor_round_trip(monkeypatch):
    with tempfile.TemporaryFile() as file:
        monkeypatch.setenv(t.ENV, str(file.fileno()))
        assert t.pass_fds() == (file.fileno(),)
        t.begin('new', 'copy'); t.end('new', 'copy')
        t.begin('legacy', 'facts'); t.end('legacy', 'facts', ok=False)
        rows = t.collect(file)
        assert [r['name'] for r in rows] == ['scratched_new_copy', 'scratched_legacy_facts']
        assert [r['result'] for r in rows] == ['complete', 'failed']
        assert all(isinstance(r['seconds'], float) and r['seconds'] >= 0 for r in rows)
        assert all(r['started_at'].endswith('+00:00') and r['finished_at'].endswith('+00:00') for r in rows)


def test_timeout_or_interrupt_is_not_success(monkeypatch):
    with tempfile.TemporaryFile() as file:
        monkeypatch.setenv(t.ENV, str(file.fileno()))
        t.begin('new', 'logic')
        for timed_out, status in ((True, 'timeout'), (False, 'interrupted')):
            row, = t.collect(file, timed_out=timed_out)
            assert row['result'] == status and row['finished_at'].endswith('+00:00') and row['seconds'] >= 0


def test_untrusted_descriptors_and_events_are_inert(monkeypatch, tmp_path):
    named = tmp_path / 'named'
    with named.open('w+b') as file:
        for raw in (str(file.fileno()), '1', '-1', '99999999', 'bogus'):
            monkeypatch.setenv(t.ENV, raw)
            assert t.pass_fds() == ()
            t.begin('new', 'copy')
        assert file.read() == b''
    with tempfile.TemporaryFile() as file:
        monkeypatch.setenv(t.ENV, str(file.fileno()))
        t.begin('evil', 'copy'); t.begin('new', 'private'); t.end('new', 'copy', ok=1)
        file.seek(0); assert file.read() == b''


def event(action='begin', **values):
    return {'arm': 'new', 'step': 'copy', 'event': action, 'at': '2026-12-20T01:00:00+00:00',
            'monotonic_ns': 1, **({'ok': True} if action == 'end' else {}), **values}


def encoded(*rows):
    return io.BytesIO(b''.join(json.dumps(r).encode() + b'\n' for r in rows))


@pytest.mark.parametrize('rows', [
    [event('end')], [event(), event()], [event(), event('end', step='facts')],
    [event(), event('end', ok=1)], [event(arm='unknown')], [event(extra='x')],
    [event(at='2026-12-20T01:00:00')], [event(monotonic_ns=-1)],
    [event(), event('end'), event()],
])
def test_invalid_ambiguous_or_duplicate_events_fail_closed(rows):
    with pytest.raises(ValueError):
        t.collect(encoded(*rows))


def test_incomplete_duplicate_fields_and_size_fail_closed():
    for data in (b'{', b'{"arm":"new","arm":"new"}\n', b'X' * (64 * 1024 + 1)):
        with pytest.raises(ValueError):
            t.collect(io.BytesIO(data))


@pytest.mark.parametrize('value', [None, 0, True, [], {}, 12.5])
@pytest.mark.parametrize('phase', ['begin', 'end'])
def test_non_string_timing_timestamp_raises_value_error(value, phase):
    rows = [event(at=value)] if phase == 'begin' else [event(), event('end', at=value)]
    with pytest.raises(ValueError, match='invalid timing timestamp'):
        t.collect(encoded(*rows))
