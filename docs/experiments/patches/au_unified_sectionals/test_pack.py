from test_sectionals import run
import pack


def test_horse_and_heat_join_ambiguous_and_going():
    r = run()
    witness = ("scone", 2, 1400, 2, 8, "Good/Firm", None, "35.4")
    fg = {"pos800": 4, "starters": 8, "race_l600": 35.4}
    assert pack.bind(r, [witness], fg) == (2, fg)
    assert pack.bind(r, [witness, witness], fg) == (None, None)
    assert pack.bind(dict(r, condition="Soft 6"), [witness], fg) == (None, None)
    assert pack.bind(dict(r, starters=7), [witness], fg) == (None, None)


def test_audit_counting_blank_invalid_and_unit():
    r = run()
    r["kmh"]["800m"] = 81
    r["split"]["1000m"] = None
    result = pack.quality([r, r])
    assert result["unique_horse_dates"] == 1
    assert result["cell_counts"]["time_speed_mismatch_800m"] == 1
    assert result["by_state"]["NSW"]["rows"] == 1
    assert result["by_distance"]["1400"]["Fnsh"] == 1
    assert result["ranges"]["Fnsh"] == {"min_seconds": 12, "max_seconds": 12, "min_kmh": 60, "max_kmh": 60}


def test_shared_quality_handles_malformed_map():
    assert pack.examine(dict(run(), kmh=[60]))["invalid_cell_map"] == 1


def test_conflict_fields_and_partial_l600_denominator():
    r = run()
    bad = dict(r, track="Ascot", time=92)
    other = run(horse="Beta")
    other["split"]["400m"] = None
    q = pack.quality([r, bad, r, other])
    assert q["conflict_fields"] == {"track": 1, "time": 1}
    assert q["by_track"]["Scone"]["last600"] == 0
    assert q["by_track"]["Scone"]["Fnsh"] == 1


def test_earlier_page_receipt_projection_conflict_and_repeat(tmp_path):
    import gzip, json

    p = tmp_path / "2026-11-17"
    p.mkdir()
    r = run()
    page = dict(
        day=p.name, event_id=4, fetched_at="2026-11-17T10:11:12", runners=[dict(name="Alpha", number=1, runs=[r])]
    )

    def save(folder, x):
        with gzip.open(folder / "4.json.gz", "wt") as f:
            json.dump(x, f)

    save(p, page)
    q = tmp_path / "_prerace" / p.name
    q.mkdir(parents=True)
    save(q, dict(page, fetched_at="2026-11-17T08:00:00+10:00"))
    rows, first, manifest, clocks = pack.archive_history(tmp_path)
    assert len(pack.s.unique(rows, "2026-11-24")[0]) == 1 and first["alpha", r["date"]] == p.name
    assert clocks == {"naive": 1, "aware": 1}
    assert (rows, first, manifest, clocks) == pack.archive_history(tmp_path)
    page["runners"][0]["runs"] = [dict(r, time=89)]
    save(q, page)
    rows, *rest = pack.archive_history(tmp_path)
    assert len(pack.s.unique(rows, "2026-11-24")[1]) == 1
    page["day"] = "2026-11-18"
    dest = tmp_path / page["day"]
    dest.mkdir()
    save(dest, page)
    import pytest

    with pytest.raises(ValueError, match="reused"):
        pack.archive_history(tmp_path)


def test_default_card_source_uses_frozen_replay_even_when_archive_has_no_guide(tmp_path, monkeypatch):
    import json, sys
    from pathlib import Path

    data = tmp_path / "live"
    archive = data / "Archive"
    mobile = data / "AU_Mobile_Sectionals"
    frozen = tmp_path / "frozen"
    for folder in (archive, mobile, frozen):
        folder.mkdir(parents=True)
    (tmp_path / ".wongchoi_au_data_root").write_text(str(data))
    (frozen / "10-24 Race 2 Formguide.md").write_text(
        "[2] Alpha (1)\nScone R1 2026-09-03 1400m cond:Good finish:2/8 starters:8\n"
    )
    (frozen / "Race_2_Logic.json").write_text(json.dumps({"race_analysis": {"going": "Good 4"}}))
    monkeypatch.setattr(pack.s, "REPO", tmp_path)
    monkeypatch.setattr(pack, "DEV_CARDS", frozen)
    monkeypatch.setattr(pack, "OUT", tmp_path / "out")
    # Keep the real volume check and point it at the filesystem root.
    monkeypatch.setattr(pack, "SCRATCH", Path("/study/scratch"))
    monkeypatch.setattr(sys, "argv", ["pack.py"])

    def build(source, cards):
        assert source == mobile.resolve() and cards == frozen.resolve()
        assert pack.card(archive, 2, {}) == ({}, {}, None)
        guides, _, going = pack.card(cards, 2, {})
        assert ("alpha", 2) in guides and going == "good"
        return {"counts": {"races": 1}}

    monkeypatch.setattr(pack, "build", build)
    pack.main()
    assert (pack.OUT / "dev-replay.json.gz").is_file()
