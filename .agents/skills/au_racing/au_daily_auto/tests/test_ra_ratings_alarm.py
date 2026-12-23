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


def test_partial_refetch_of_unrated_maiden_is_quiet_when_card_has_ratings(monkeypatch, tmp_path):
    result = {"ok": True, "ra_venue": "Orange", "ra_key": "k", "filled": 0, "no_official_rating": 10, "already_had": 0}
    monkeypatch.setitem(sys.modules, "ra_fields",
                        types.SimpleNamespace(apply_to_meeting=lambda *a, **k: result, Fetcher=lambda **k: None))
    (tmp_path / "12-22 Race 1 Racecard.md").write_text("Rating: -\n", encoding="utf-8")

    def run(allowed):
        log = Log()
        S.apply_ra_ratings(log, tmp_path, "2026-12-22", "Orange", allowed_races=allowed)
        return log.warnings

    assert run({1})  # 成個場次都冇評分：仍然要嗌
    (tmp_path / "12-22 Race 3 Racecard.md").write_text("Rating: 52\n", encoding="utf-8")
    assert not run({1})
    assert run(None)  # 全場次重抓照舊


def test_single_race_stage_is_quiet_only_for_maidens(monkeypatch, tmp_path):
    result = {"ok": True, "ra_venue": "Werribee", "ra_key": "k", "filled": 0, "no_official_rating": 11, "already_had": 0}
    monkeypatch.setitem(sys.modules, "ra_fields",
                        types.SimpleNamespace(apply_to_meeting=lambda *a, **k: result, Fetcher=lambda **k: None))

    def run(title, allowed={1}):
        (tmp_path / "12-24 Race 1 Racecard.md").write_text(f"RACE 1 — 2761m | {title} | $32,000\nRating: -\n", encoding="utf-8")
        log = Log()
        S.apply_ra_ratings(log, tmp_path, "2026-12-24", "Werribee", allowed_races=allowed)
        return log.warnings

    assert not run("Core Protective Group Maiden Plate")
    assert run("BM58 Handicap")                        # 有評分嘅班次一個都冇 = 真係壞
    assert run("Core Protective Group Maiden Plate", {1, 2})  # 有一場認唔到就照嗌
