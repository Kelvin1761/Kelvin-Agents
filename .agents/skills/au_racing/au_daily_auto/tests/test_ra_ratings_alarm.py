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

    assert run("Core Protective Group Maiden Plate")  # 標題唔係正式條件
    assert run("BM58 Handicap")                        # 有評分嘅班次一個都冇 = 真係壞
    assert run("Core Protective Group Maiden Plate", {1, 2})  # 有一場認唔到就照嗌


def test_ra_conditions_allow_unrated_maiden(monkeypatch, tmp_path):
    result = {"ok": True, "ra_venue": "Stony Creek", "filled": 0, "no_official_rating": 10, "already_had": 0,
              "race_conditions": {1: {"is_maiden_set_weights": True, "is_maiden_handicap": False, "all_runners_unrated": True}}}
    monkeypatch.setitem(sys.modules, "ra_fields", types.SimpleNamespace(apply_to_meeting=lambda *a, **k: result, Fetcher=lambda **k: None))
    (tmp_path / "12-28 Race 1 Racecard.md").write_text("RACE 1 — Sponsor Name\nRating: -\n")
    log = Log()
    S.apply_ra_ratings(log, tmp_path, "2026-12-28", "Stony Creek", allowed_races={1})
    assert not log.warnings


def test_ra_conditions_unknown_conflict_and_multiple_races(tmp_path):
    good = {"is_maiden_set_weights": True, "is_maiden_handicap": False, "all_runners_unrated": True}
    assert S._only_maiden_races(tmp_path, {1, 2}, {1: good, 2: good})
    assert not S._only_maiden_races(tmp_path, set(), {})
    assert not S._only_maiden_races(tmp_path, {1, 2}, {1: good})
    assert not S._only_maiden_races(tmp_path, {1}, {1: {"is_maiden_set_weights": True, "is_maiden_handicap": True}})
    assert not S._only_maiden_races(tmp_path, {1}, {1: {"is_maiden_set_weights": False, "is_maiden_handicap": False}})


def test_stony_creek_official_conditions_flow(monkeypatch, tmp_path):
    # 2026-12-28 Stony Creek R1: minimal race-title/race-info excerpt from RA cache.
    html = '''<table><tr><th>Race 1 - 1:05PM Vale Ian Hutchins Plate (1600 METRES)</th></tr>
    <tr class="race-info"><td><b>Of $32,000.1st $17,600</b><br />Prize money contribution totalling 3.5% will be directed to jockey, equine and participant welfare prior to distribution <br>Maiden, Set Weights, Three-Years-Old and Upwards, Apprentices can claim.</td></tr></table><table><tr><th>No</th><th>Horse</th><th>Hcp Rating</th></tr><tr><td>1</td><td>HORSE</td><td>-</td></tr></table>'''
    sys.path.insert(0, str(DAILY.parent))
    import ra_fields as ra
    class Fetcher:
        def get(self, *args, **kwargs):
            return html
    monkeypatch.setattr(ra, 'meetings_for', lambda *args: [{'venue': 'Stony Creek', 'key': 'k'}])
    (tmp_path / '12-28 Race 1 Racecard.md').write_text('RACE 1 — Vale Ian Hutchins Plate\n1. HORSE (1)\n| Rating: -\n')
    result = ra.apply_to_meeting(tmp_path, '2026-12-28', 'Stony Creek', Fetcher(), dry_run=True, allowed_races={1})
    assert result['race_conditions'][1]['is_maiden_set_weights'] is True
    assert S._only_maiden_races(tmp_path, {1}, result['race_conditions'])


def test_official_unrated_maiden_handicap_is_quiet(tmp_path):
    handicap = {'is_maiden_set_weights': False, 'is_maiden_handicap': True, 'all_runners_unrated': True}
    for race in (1, 4):
        assert S._only_maiden_races(tmp_path, {race}, {race: handicap})
    assert not S._only_maiden_races(tmp_path, {1}, {1: handicap | {'is_maiden_set_weights': True}})
    assert not S._only_maiden_races(tmp_path, {1}, {1: handicap | {'all_runners_unrated': False}})


def test_seed_staging_copies_both_ra_meeting_names(tmp_path):
    folder = tmp_path / 'meeting'
    stage = tmp_path / 'stage'
    folder.mkdir(); stage.mkdir()
    for name in ('.ra_meeting.json', 'ra_meeting.json'):
        (folder / name).write_text(name)
    S._seed_staging_dir(folder, stage, 1, include_logic=False)
    for name in ('.ra_meeting.json', 'ra_meeting.json'):
        assert (stage / name).read_text() == name
    (folder / '.ra_meeting.json').unlink()
    S._seed_staging_dir(folder, stage, 1, include_logic=False)
    assert (stage / 'ra_meeting.json').read_text() == 'ra_meeting.json'
