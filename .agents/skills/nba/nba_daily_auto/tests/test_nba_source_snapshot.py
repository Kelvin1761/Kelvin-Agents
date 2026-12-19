"""Synthetic end-to-end snapshot evidence. No production data or network."""
import hashlib
import json
from datetime import datetime, timedelta
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import nba_daily_schedule as schedule
import nba_source_receipt
from test_nba_daily_schedule import _complete_analysis
from test_nba_source_receipt import payload, TIP, OBS, CUT

TAG, DAY = "BOS_LAL", "2026-12-19"
NAME = f"Sportsbet_Odds_{TAG}.json"


def stage(folder):
    _complete_analysis(folder, DAY)
    meta = {"game_id": "s1", "away": {"abbr": "BOS"}, "home": {"abbr": "LAL"},
            "date": TIP.isoformat()}
    (folder / f"nba_game_data_{TAG}.json").write_text(json.dumps({"meta": meta}))
    odds = payload()
    odds["matchup"] = "BOS @ LAL"
    (folder / NAME).write_text(json.dumps(odds))
    side = {"away": "BOS", "home": "LAL", "sportsbet_event_id": "123",
            "game_date": TIP.isoformat()}
    (folder / f"Game_{TAG}_Full_Analysis.md.market_legs.json").write_text(json.dumps(side))
    return hashlib.sha256((folder / NAME).read_bytes()).hexdigest()


def test_snapshot_binds_exact_payload_to_local_observation(tmp_path, monkeypatch):
    digest = stage(tmp_path)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            # Copy read occurs in UTC, the decision clock in Sydney.
            stamp = OBS if tz == schedule.timezone.utc else CUT
            return stamp.astimezone(tz)
    monkeypatch.setattr(schedule, "datetime", Clock)
    snap = schedule.create_prediction_snapshot(tmp_path, DAY, [TAG], event_starts={TAG: TIP})
    raw = (snap / "Tip_Off_Times.sealed.json").read_bytes()
    manifest = json.loads((snap / "manifest.json").read_bytes())
    hashes = {f["name"]: f["sha256"] for f in manifest["files"]}
    assert hashes["Tip_Off_Times.sealed.json"] == hashlib.sha256(raw).hexdigest()
    seal = json.loads(raw)
    result = seal["candidates"][TAG]["source_receipt"]
    assert result["status"] == "local_partial"
    assert result["odds_sha256"] == hashes[NAME] == digest
    assert result["observed_at_utc"] == OBS.isoformat()
    assert result["matched_prop_sides"] == 2
    assert result["independent_time_proven"] is False
    assert "Synthetic Player" not in raw.decode()


@pytest.mark.parametrize("reason", ["missing_observation", "changed_after_read",
                                    "schedule_not_confirmed", "receipt_error", "late_observation"])
def test_bad_receipt_never_changes_verified_game_or_records_success(tmp_path, monkeypatch, reason):
    digest = stage(tmp_path)
    observed = {NAME: OBS}
    starts = {TAG: TIP}
    if reason == "missing_observation":
        observed = {}
    elif reason == "changed_after_read":
        digest = "0" * 64
    elif reason == "schedule_not_confirmed":
        starts = {TAG: TIP - timedelta(minutes=2)}
    elif reason == "receipt_error":
        def broken(*args, **kwargs):
            raise RuntimeError("sensitive payload")
        monkeypatch.setattr(nba_source_receipt, "inspect", broken)
    else:
        observed[NAME] = CUT
    schedule._seal_tip_offs(tmp_path, tmp_path, DAY, [TAG], starts, CUT, {NAME: {"sha256": digest}},
                            odds_observed=observed)
    seal = json.loads((tmp_path / "Tip_Off_Times.sealed.json").read_bytes())
    assert seal["games"][TAG]["start_utc"] == starts[TAG].isoformat()
    result = seal["candidates"][TAG]["source_receipt"]
    assert result["status"] == "unverified" and result["reason"] == reason
    assert not result["independent_time_proven"]
    assert "sensitive" not in str(result)
