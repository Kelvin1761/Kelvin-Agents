"""Same-run profile observations for the two scratch-count comparisons."""
from copy import deepcopy
from datetime import date
from pathlib import Path
import json
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import hkjc_auto_orchestrator as orch  # noqa: E402
import hkjc_frozen_enrichment as frozen  # noqa: E402

DAY = date(2026, 11, 12)
A, B = "HK_2020_A001", "HK_2020_A002"


def inputs(tmp_path):
    path = tmp_path / "2026-11-12_ShaTin" / "Race_2_Logic.json"
    field = {"1": {"horse_name": "甲", "hkjc_horse_id": A, "trackwork": {"horseid": A}},
             "2": {"horse_name": "乙", "hkjc_horse_id": B, "trackwork": {"horseid": B}}}
    profiles = {A: {"horse_id": A, "name": "甲", "age": 5, "entries": [
        {"date": "05/11/26", "race_date_full": "2026/11/05", "venue_track": "沙田草地",
         "distance": 1400, "placing": 2, "rating": 55}]}, B: None}
    return path, field, profiles


def test_replay_uses_exact_second_lookup_even_if_cache_changes(tmp_path, monkeypatch):
    path, field, profiles = inputs(tmp_path)
    calls = []

    def scrape(hid):
        calls.append(hid)
        if hid == B:
            raise TimeoutError
        return profiles[hid]

    monkeypatch.delenv("WC_HKJC_SHADOW", raising=False)
    monkeypatch.delenv("WC_HKJC_FREEZE_STATS_TO", raising=False)
    monkeypatch.setattr(orch, "_get_profile_scraper", lambda: scrape)
    plain, observed = deepcopy(field), deepcopy(field)
    orch._card_profile_history(path, plain, DAY)
    assert not list(tmp_path.iterdir())
    monkeypatch.setenv("WC_HKJC_FREEZE_STATS_TO", str(tmp_path))
    orch._card_profile_history(path, observed, DAY)
    assert observed == plain and calls == [A, B, A, B]
    assert plain["1"]["_data"]["hk_history"] and "_data" not in plain["2"]
    profiles[A]["age"] = 9
    monkeypatch.setenv("WC_HKJC_STATS_ROOT", str(tmp_path))
    monkeypatch.setenv("WC_HKJC_SHADOW", "1")
    monkeypatch.setattr(orch, "_get_profile_scraper", lambda: pytest.fail("live reader in replay"))
    with pytest.raises(ValueError):
        orch._card_profile_history(path, deepcopy(field), DAY)
    (tmp_path / ".complete").touch()
    for _ in range(2):
        rebuilt = deepcopy(field)
        orch._card_profile_history(path, rebuilt, DAY)
        assert rebuilt == plain


@pytest.mark.parametrize("fault", ["runner", "track", "date", "name", "unknown_id", "duplicate",
                                   "digest", "profile_id", "bad_entry", "missing", "conflict", "retry"])
def test_ambiguous_or_changed_auto_inputs_fail_closed(tmp_path, fault):
    path, field, profiles = inputs(tmp_path)
    args = tmp_path, path, field, DAY
    (tmp_path / ".complete").touch()
    frozen.capture_auto(*args, profiles)
    frozen.capture_auto(*args, profiles)
    if fault == "runner":
        field["1"]["horse_name"] = "換馬"
    elif fault == "track":
        field["1"]["trackwork"]["horseid"] = B
    elif fault == "unknown_id":
        field["1"]["hkjc_horse_id"] = field["1"]["trackwork"]["horseid"] = "?"
    elif fault == "duplicate":
        field["2"] = field["1"]
    elif fault == "digest":
        output = tmp_path / "auto-profiles-2.json"
        data = json.loads(output.read_bytes())
        data["payload"]["profiles"][A]["age"] = 7
        output.write_text(json.dumps(data))
    else:
        if fault == "profile_id":
            profiles[A]["horse_id"] = B
        if fault == "date":
            profiles[A]["entries"][0].update(date="12/11/26", race_date_full="2026/11/12")
        if fault == "name":
            profiles[A]["name"] = "另一匹"
        if fault == "bad_entry":
            profiles[A]["entries"][0]["race_date_full"] = "2026/11/09"
        if fault == "missing":
            profiles.pop(B)
        if fault == "conflict":
            profiles[A]["age"] = 6
        if fault == "retry":
            profiles[A] = None
        with pytest.raises(ValueError):
            frozen.capture_auto(*args, profiles)
    with pytest.raises(ValueError):
        frozen.replay_auto(*args)


def test_recording_failure_does_not_affect_normal_card(monkeypatch, tmp_path):
    path, field, profiles = inputs(tmp_path)
    monkeypatch.delenv("WC_HKJC_SHADOW", raising=False)
    monkeypatch.setenv("WC_HKJC_FREEZE_STATS_TO", str(tmp_path / "unavailable"))
    monkeypatch.setattr(orch, "_get_profile_scraper", lambda: profiles.get)
    orch._card_profile_history(path, field, DAY)
    assert field["1"]["_data"]["age"] == 5
