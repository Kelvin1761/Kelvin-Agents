"""Tests for AU exotic shadow dashboard display attachment."""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

DASHBOARD_DIR = Path(__file__).resolve().parents[2]
BACKEND_DIR = Path(__file__).resolve().parents[1]
for path in (str(BACKEND_DIR), str(DASHBOARD_DIR)):
    if path not in sys.path:
        sys.path.insert(0, path)

import generate_static  # noqa: E402
from services.au_exotic_display import AU_EXOTIC_SHADOW_FILE, attach_au_exotic  # noqa: E402


def test_missing_file_attaches_nothing_and_clears_stale(tmp_path):
    race = {"race_number": 1, "horses": [{"horse_number": 1}], "au_exotic_shadow": {"status": "ok"}}
    attach_au_exotic(race, tmp_path, 1)
    assert "au_exotic_shadow" not in race
    assert race["horses"] == [{"horse_number": 1}]


def test_corrupt_json_attaches_error_status(tmp_path):
    (tmp_path / AU_EXOTIC_SHADOW_FILE).write_text("{not valid json", encoding="utf-8")
    race = {"race_number": 1}
    attach_au_exotic(race, tmp_path, 1)
    assert race["au_exotic_shadow"] == {"status": "error"}

    (tmp_path / AU_EXOTIC_SHADOW_FILE).write_text("[]", encoding="utf-8")
    attach_au_exotic(race, tmp_path, 1)
    assert race["au_exotic_shadow"] == {"status": "error"}

    (tmp_path / AU_EXOTIC_SHADOW_FILE).write_text(json.dumps({"races": "bad"}), encoding="utf-8")
    attach_au_exotic(race, tmp_path, 1)
    assert race["au_exotic_shadow"] == {"status": "error"}


def test_normal_shadow_attaches_race_entry_without_touching_rankings(tmp_path):
    doc = {
        "races": {
            "1": {
                "status": "ok",
                "source": "stage2",
                "lambdas": [0.85, 0.75, 0.65],
                "runners": [{"no": 3, "name": "X", "p_win": 0.2, "p_place": 0.5},
                            {"no": 11, "name": "Y", "p_win": 0.8, "p_place": 1.0}],
                "Q": [{"combo": [3, 11], "p": 0.237, "fair_odds": 4.22, "bonus80_price": 4.38, "price": None}],
                "Duet": [],
                "Exacta": [],
                "Trifecta": [],
                "First4": [],
            },
            "2": {
                "status": "no_price",
                "source": "early_market",
            },
        }
    }
    (tmp_path / AU_EXOTIC_SHADOW_FILE).write_text(json.dumps(doc), encoding="utf-8")

    horses = [{"horse_number": 3, "horse_name": "X", "rank": 2},
              {"horse_number": 11, "horse_name": "Y", "rank": 1}]
    race1 = {"race_number": 1, "horses": [h.copy() for h in horses]}
    race2 = {"race_number": 2}
    race3 = {"race_number": 3}

    attach_au_exotic(race1, tmp_path, 1)
    attach_au_exotic(race2, tmp_path, "2")
    attach_au_exotic(race3, tmp_path, 3)

    assert race1["au_exotic_shadow"]["status"] == "ok"
    assert race1["au_exotic_shadow"]["source"] == "stage2"
    assert race1["au_exotic_shadow"]["Q"][0]["combo"] == [3, 11]
    assert race1["horses"] == horses
    assert race2["au_exotic_shadow"] == {"status": "no_price", "source": "early_market"}
    assert "au_exotic_shadow" not in race3


def test_generate_static_attaches_au_exotic_in_meeting_context(tmp_path, monkeypatch):
    from datetime import datetime, timezone
    from services import ticket_display
    start = datetime(2026, 12, 17, 4, tzinfo=timezone.utc)
    seal = datetime(2026, 12, 17, 3, tzinfo=timezone.utc)
    runners = [{"no": n, "name": f"Horse {n}"} for n in range(1, 5)]
    doc = {"races": {"1": {"status": "ok", "source": "stage2", "runners": runners,
                              "race_start": start.isoformat(), "sealed_at": seal.isoformat(), "Q": []}}}
    (tmp_path / AU_EXOTIC_SHADOW_FILE).write_text(json.dumps(doc), encoding="utf-8")
    meeting = SimpleNamespace(folder_paths={"Kelvin": str(tmp_path)})
    meeting_data = {"date": "2026-12-17", "venue": "Randwick", "region": "au"}
    horses = [{"horse_number": r["no"], "horse_name": r["name"]} for r in runners]
    races_data = {"races_by_analyst": {"Kelvin": [{"race_number": 1, "horses": horses}, {"race_number": 2}]}}
    monkeypatch.setattr(generate_static, '_read_race_start_times', lambda _: ({'1': start.timestamp()}, set()))
    monkeypatch.setattr(ticket_display, '_mp', lambda: SimpleNamespace(model_id=lambda _: 'model'))
    monkeypatch.setattr(ticket_display, 'au_fit', lambda *_: {})
    monkeypatch.setattr(ticket_display, '_au_dist', lambda *_: {
        'Q': {(1, 2): .2}, 'QP': {(1, 2): .4}, 'Trifecta': {(1, 2, 3): .1}})

    generate_static._attach_meeting_context(meeting, meeting_data, races_data)

    r1, r2 = races_data["races_by_analyst"]["Kelvin"]
    assert r1["au_exotic_shadow"]["status"] == "ok"
    assert r1["au_exotic_shadow"]["source"] == "stage2"
    assert "au_exotic_shadow" not in r2
    assert r1['ticket_preview']['fixed_q_evidence']['status'] == 'unverified'


def test_generate_static_clears_shadow_for_missing_horses(tmp_path):
    doc = {"races": {"1": {"status": "ok", "runners": [], "Q": [{"price": 10}]}}}
    (tmp_path / AU_EXOTIC_SHADOW_FILE).write_text(json.dumps(doc), encoding="utf-8")
    meeting = SimpleNamespace(folder_paths={"Kelvin": str(tmp_path)})
    race = {"race_number": 1}
    generate_static._attach_meeting_context(meeting, {"date": "2026-12-17", "venue": "Randwick", "region": "au"},
                                            {"races_by_analyst": {"Kelvin": [race]}})
    assert 'au_exotic_shadow' not in race
    assert 'ticket_preview' not in race
