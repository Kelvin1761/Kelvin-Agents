"""RA zero-fill alarm must not fire on re-runs of an already-filled meeting (2026-12-08)."""
from __future__ import annotations

import sys
import types
from pathlib import Path

DAILY = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(DAILY))
import au_daily_schedule as S  # noqa: E402


class Log:
    def __init__(self):
        self.warnings, self.steps = [], []

    def warn(self, msg):
        self.warnings.append(msg)

    def step(self, name, status, **kw):
        self.steps.append((name, status, kw))


def _run(monkeypatch, result):
    fake = types.SimpleNamespace(apply_to_meeting=lambda *a, **k: result, Fetcher=lambda **k: None)
    monkeypatch.setitem(sys.modules, "ra_fields", fake)
    log = Log()
    S.apply_ra_ratings(log, Path("/tmp/2026-12-05 Doomben Race 1-10"), "2026-12-05", "Doomben")
    return log


def test_rerun_with_ratings_already_present_is_ok(monkeypatch):
    log = _run(monkeypatch, {"ok": True, "ra_venue": "Doomben", "ra_key": "k",
                             "filled": 0, "no_official_rating": 16, "already_had": 117})
    assert not log.warnings
    assert log.steps[-1][1] == "ok" and log.steps[-1][2]["already_had"] == 117


def test_nothing_rated_at_all_still_alarms(monkeypatch):
    log = _run(monkeypatch, {"ok": True, "ra_venue": "Doomben", "ra_key": "k",
                             "filled": 0, "no_official_rating": 22, "already_had": 0})
    assert log.warnings and log.steps[-1][1] == "zero-filled"

def test_verified_official_blank_preserves_the_zero_alarm(monkeypatch):
    result = dict(ok=True, ra_venue='Moruya', filled=0, no_official_rating=14, already_had=0,
                  rating_diagnosis={5:dict(status='official_no_rating_observed',
                                            source_blank_verified=True,active=14,reason='matched_maiden_set_weights')})
    log = _run(monkeypatch, result)
    assert log.warnings and '未勝馬定磅' in log.warnings[0]
    assert log.steps[-1][1] == 'zero-filled' and log.steps[-1][2]['source_blank_verified']
    result['rating_diagnosis'][5]['reason'] = 'matched_maiden_handicap'
    log = _run(monkeypatch, result)
    assert '未勝馬讓磅賽' in log.warnings[0] and log.steps[-1][1] == 'zero-filled'
    result['rating_diagnosis'][5]['reason'] = 'unknown'
    assert '未能核實' in _run(monkeypatch, result).warnings[0]
    result['rating_diagnosis'][5]['reason'] = 'matched_maiden_set_weights'
    result['no_official_rating'] = 15
    log = _run(monkeypatch, result)
    assert '未能核實' in log.warnings[0] and not log.steps[-1][2]['source_blank_verified']
