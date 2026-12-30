"""晚更重試必須重新核對來源。"""
from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path
from unittest import mock

import pytest

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[1]))
sys.path.insert(0, str(HERE.parents[2]))
import au_daily_schedule as S  # noqa: E402

NAME = "2026-12-22 Randwick Race 1-2"
PLAN = {"venue": "Randwick", "meetingId": "m-1", "races": ["r1", "r2"], "going": "Good 4"}
FIRST = "run-evening-20261221T223000.json"


def _meeting(root: Path, *, starters: int = 0) -> Path:
    folder = root / NAME
    folder.mkdir()
    for race in (1, 2):
        card = "".join(f"{n}. Horse {n}\n" for n in range(1, starters + 1)) or "# card\n"
        (folder / f"12-22 Race {race} Racecard.md").write_text(card, encoding="utf-8")
        (folder / f"Race_{race}_Logic.json").write_text("{}", encoding="utf-8")
        (folder / f"Race_{race}_Auto_Analysis.md").write_text("# analysis\n", encoding="utf-8")
    return folder


def _odds(folder: Path, races: dict) -> None:
    (folder / S.ODDS_HISTORY).write_text(json.dumps(
        {race: {"2026-12-21T22:41:00|analysis": prices} for race, prices in races.items()}), encoding="utf-8")


def _first_run(root: Path, *, summary: str | None = "ok", review_day="2026-12-21", mode="evening",
               started="2026-12-21T22:30:00+11:00", name=FIRST) -> None:
    steps = [{"step": "run-summary", "status": summary}] if summary else []
    (root / name).write_text(json.dumps({
        "mode": mode, "review_day": review_day, "started_at": started, "steps": steps,
        "races_added": [{"meeting": NAME, "races": [1, 2], "expected_races": 2, "complete": True, "going": "Good 4"}],
    }), encoding="utf-8")


@pytest.fixture
def setup(tmp_path, monkeypatch):
    logs = tmp_path / "logs"
    logs.mkdir()
    folder = _meeting(tmp_path)
    monkeypatch.setattr(S, "AU_RACING", tmp_path)
    monkeypatch.setattr(S, "ARCHIVE_ROOT", tmp_path / "Archive")
    monkeypatch.setattr(S, "find_meeting_dir", lambda *_: folder)
    redo = mock.Mock(side_effect=S.TemporaryFailure("完整重做"))
    monkeypatch.setattr(S, "warm_race_pages", redo)
    runlog = S.RunLog("evening", date(2026, 12, 21), logs / "run-evening-20261222T003000.json", notify=False)
    return folder, logs, runlog, redo


PRICED = {"1": {"1": ["3.0", "1.5"]}, "2": {"1": ["4.0", "1.8"]}}


@pytest.mark.parametrize("prices,summary,betting", [
    (PRICED, "ok", "ok"),
    (PRICED, "ok", "failed"),
    (PRICED, "failed", "failed"),
    ({"1": {"1": ["3.0", "1.5"]}, "2": {}}, "ok", "ok"),
])
def test_retry_always_checks_source_before_publication(setup, prices, summary, betting):
    folder, logs, runlog, redo = setup
    _odds(folder, prices)
    _first_run(logs, summary=summary)
    path = logs / FIRST
    previous = json.loads(path.read_text())
    previous["steps"].append({"step": "betting-push", "status": betting})
    path.write_text(json.dumps(previous))
    with pytest.raises(S.TemporaryFailure, match="完整重做"):
        S.analyse_one_meeting(runlog, "2026-12-22", PLAN, force_reanalyse=True)
    redo.assert_called_once()
