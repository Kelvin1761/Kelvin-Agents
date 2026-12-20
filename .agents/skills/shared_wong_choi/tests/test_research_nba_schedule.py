"""EXP-20261220-01. Synthetic; no network, seals or live data needed."""
from collections import Counter
from datetime import date, datetime
import hashlib
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import research_nba_schedule as mod

DAY = date(2026, 11, 20)
TAG = "NYK_GSW"
TIP = "2026-11-20T01:00:00Z"
SEALED = "2026-11-19T21:03:00+11:00"


def write(p, obj):
    p.parent.mkdir(exist_ok=True, parents=True)
    data = obj if isinstance(obj, bytes) else json.dumps(obj).encode()
    p.write_bytes(data)
    return {"name": p.name, "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}


def fake_cache(tmp_path, *, repeated=False, eid="100"):
    row = {"id": "100", "season_type": 2, "final": True}
    write(tmp_path / "espn_box/scoreboard/2026-11-19.json", [row] * (1 + repeated))
    url = mod.SUMMARY + "100"
    teams = [{"team": {"abbreviation": team}, "homeAway": side} for team, side in [("NY", "away"), ("GS", "home")]]
    comp = {"id": "100", "date": TIP, "competitors": teams, "status": {"type": {"completed": True}}}
    header = {"id": eid, "season": {"type": 2}, "league": {"abbreviation": "NBA"}, "competitions": [comp]}
    write(tmp_path / "espn_http/responses" / (mod._hash(url.encode()) + ".json"),
          {"url": url, "payload": {"header": header}})


def seal(tmp_path, *, name="seal", at=SEALED, modifier=None):
    folder = mod.prediction_snapshot_dir(tmp_path / (DAY.isoformat() + " NBA Analysis")) / name
    report = f"Game_{TAG}_Full_Analysis.md"
    item = write(folder / report, b"example")
    obj = {"away": "NYK", "home": "GSW", "event_start_time": TIP, "game_date": TIP,
           "legs": [{"price": 2}], "report_sha256": item["sha256"], "captured_at_utc": "2026-11-19T10:00:00Z"}
    obj.update(modifier or {})
    side = write(folder / (report + ".market_legs.json"), obj)
    write(folder / "manifest.json", {"snapshot_role": "production", "target_date": DAY.isoformat(),
                                    "created_at": at, "domain": "nba", "game_tags": [TAG], "files": [item, side]})
    return folder


def featured(monkeypatch, keys):
    monkeypatch.setattr(mod.learning_split, "read_split",
                        lambda *a: {"keys": keys, "manifest_sha256": "a" * 64})


def run(tmp_path):
    return mod.audit(tmp_path, tmp_path, tmp_path)["windows"]["2026"]


def test_schedule_time_alias_offsets_and_nonselected_games(tmp_path, monkeypatch):
    featured(monkeypatch, ["nba:2026-11-20:LAL_SAS:featured"])
    fake_cache(tmp_path)
    seal(tmp_path)
    report = run(tmp_path)
    assert report["counts"]["featured_unmatched"] == 1
    assert report["counts"]["missing_or_invalid_scoreboard"] > 0
    assert report["by_kind"]["regular"] == dict(schedule=1, sealed_zoned=1, bound_analysis=1,
                                               bound_without_featured=1, zoned_without_featured=1)
    assert run(tmp_path) == report
    featured(monkeypatch, ["nba:2026-11-20:NY_GS:featured"])
    data = mod.audit(tmp_path, tmp_path, tmp_path)
    assert data["windows"]["2026"]["counts"]["matched_featured"] == 1
    assert data["windows"]["2026"]["by_kind"]["regular"]["bound_without_featured"] == 0
    assert not data["full_dev_verified"] and not data["roi_evaluable"] and data["verdict"] is None
    assert "GSW" not in json.dumps(data)


def test_no_read_outside_dev_or_across_holdout(tmp_path, monkeypatch):
    days = list(mod._dates(mod.WINDOWS[-1]))
    for day in days:
        assert day.isoformat() not in mod.dev_inventory.NBA_HOLDOUT_DAYS
        assert (day + mod.ONE_DAY).isoformat() not in mod.dev_inventory.NBA_HOLDOUT_DAYS
    assert max(days) < mod.dev_inventory.CUTOFF - mod.ONE_DAY
    for d in ("2026-10-29", "2026-12-01", "2026-02-03"):
        featured(monkeypatch, [f"nba:{d}:LAL_SAS:featured"])
        with pytest.raises(ValueError):
            run(tmp_path)
        with pytest.raises(ValueError):
            list(mod._snapshots(tmp_path, date.fromisoformat(d), Counter(), []))
    with pytest.raises(ValueError):
        list(mod._dates((DAY, DAY)))


@pytest.mark.parametrize("args,issue", [({"repeated": True}, "conflicting_id"), ({"eid": "999"}, "unverified_summary")])
def test_bad_or_reused_event_kept_out(tmp_path, monkeypatch, args, issue):
    featured(monkeypatch, [])
    fake_cache(tmp_path, **args)
    data = run(tmp_path)
    assert not data["by_kind"] and data["counts"][issue] == 1


@pytest.mark.parametrize("changes,status", [
    (dict(captured_at_utc=None, odds_extraction_time="2026-11-19 21:00:00"), "sealed_local_time"),
    (dict(captured_at_utc=TIP), "sealed_late_quote"),
    (dict(captured_at_utc=None), "sealed_unknown_quote"),
    (dict(away="SAS"), "wrong_fixture"),
    (dict(game_date="2026-11-20T01:30Z"), "unconfirmed_tip"),
    (dict(event_start_time=SEALED), "unconfirmed_tip"),
    (dict(report_sha256="b" * 64), "unbound_report"),
    (dict(legs=[]), "no_legs"),
])
def test_earliest_only_never_use_ideal_later_version(tmp_path, monkeypatch, changes, status):
    featured(monkeypatch, [])
    fake_cache(tmp_path)
    seal(tmp_path, modifier=changes)
    seal(tmp_path, name="replacement", at="2026-11-19T21:07:00+11:00")
    group = run(tmp_path)["by_kind"]["regular"]
    assert group[status] == 1 and "sealed_zoned" not in group


def test_first_tie_and_tampering(tmp_path, monkeypatch):
    featured(monkeypatch, [])
    fake_cache(tmp_path)
    folder = seal(tmp_path)
    next(folder.glob("*.md")).write_bytes(b"other")
    assert run(tmp_path)["by_kind"]["regular"]["invalid_files"] == 1
    seal(tmp_path, name="another")
    assert run(tmp_path)["counts"]["ambiguous_first_seal"] == 1
    at = datetime.fromisoformat(TIP.replace("Z", "+00:00"))
    assert mod._inspect((at, folder), TAG, at, []) == "late_seal"


def add_odds(folder, *, changes=None):
    obj = {'source': 'Sportsbet_Extractor', 'sportsbet_event_id': 123,
           'away_team': 'NYK', 'home_team': 'GSW', 'event_start_time': TIP,
           'captured_at_utc': '2026-11-19T10:00:00Z'}
    obj.update(changes or {})
    item = write(folder / f'Sportsbet_Odds_{TAG}.json', obj)
    manifest = json.loads((folder / 'manifest.json').read_text())
    manifest['files'].append(item)
    write(folder / 'manifest.json', manifest)


def test_sealed_odds_evidence_is_not_independent_quote_proof(tmp_path):
    folder = seal(tmp_path, modifier={'sportsbet_event_id': 123})
    add_odds(folder)
    at = mod.evidence._time(SEALED)
    counts = mod._quote_checks((at, folder), TAG, mod.evidence._time(TIP), [])
    assert counts['source_identity_matches'] == 1
    assert counts['capture_times_match'] == 1
    assert counts['sidecar_capture_zoned_before_cutoff'] == 1
    assert counts['odds_source_capture_zoned_before_cutoff'] == 1
    assert counts['independent_capture_provenance_missing'] == 1
    assert counts['exact_quote_source_binding_unverified'] == 1


@pytest.mark.parametrize('source,side,expected', [
    ({'captured_at_utc': None, 'extraction_time': '2026-11-19 21:00:00'}, {'captured_at_utc': None}, 'odds_source_capture_missing'),
    ({'captured_at_utc': '2026-11-19 21:00:00'}, {}, 'odds_source_capture_invalid_or_naive'),
    ({'captured_at_utc': TIP}, {}, 'odds_source_capture_after_cutoff'),
    ({'sportsbet_event_id': 999}, {}, 'source_identity_mismatch_or_missing'),
    ({'captured_at_utc': '2026-11-19T09:59:00Z'}, {}, 'capture_times_mismatch'),
])
def test_capture_or_identity_never_silently_repaired(tmp_path, source, side, expected):
    folder = seal(tmp_path, modifier={'sportsbet_event_id': 123, **side})
    add_odds(folder, changes=source)
    counts = mod._quote_checks((mod.evidence._time(SEALED), folder), TAG, mod.evidence._time(TIP), [])
    assert counts[expected] == 1
    assert counts['exact_quote_source_binding_unverified'] == 1


def test_missing_or_tampered_odds_remains_separate(tmp_path):
    folder = seal(tmp_path)
    at, tip = mod.evidence._time(SEALED), mod.evidence._time(TIP)
    assert mod._quote_checks((at, folder), TAG, tip, [])['odds_source_missing_or_unsealed'] == 1
    add_odds(folder)
    (folder / f'Sportsbet_Odds_{TAG}.json').write_text('{}')
    assert mod._quote_checks((at, folder), TAG, tip, [])['odds_source_missing_or_unsealed'] == 1
