from datetime import datetime, timedelta, timezone
from pathlib import Path
import hashlib
import json
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import au_benter_stage2 as b
import au_recorder_book as books


def _fixture(tmp_path):
    day = "2026-12-16"
    folder = tmp_path / day
    folder.mkdir()
    start = datetime(2026, 12, 16, 3, tzinfo=timezone.utc)
    runners = [{"id": i, "name": str(i)} for i in range(1, 5)]
    cat = {"type": "WIN", "event_id": "e", "start": start.isoformat(), "market": "w",
           "name": "R1 1200m", "venue": "Track", "runners": runners}
    cats = [cat, dict(cat, type="PLACE", market="p"), dict(cat, type="PLACE", market="other", event_id="z")]
    snap = {"market": "p", "start": start.isoformat(), "ts": (start - timedelta(minutes=11)).timestamp()*1000,
            "status": "OPEN", "inplay": False, "winners": 2,
            "runners": [{"id": i, "status": "ACTIVE", "back": 3, "lay": 3} for i in range(1, 5)]}
    snaps = [dict(snap, market="w"), snap, dict(snap, market="other"), dict(snap, ts=start.timestamp()*1000)]
    for file, rows in (("catalogue", cats), ("snapshots", snaps)):
        (folder / (file+".jsonl")).write_bytes(("".join(json.dumps(r)+"\n" for r in rows)).encode())
    return folder, cats, snaps, (tmp_path, day, "Track", 1, ["1", "2", "3", "4"])


def test_verified_recorder_proof_and_identical_cutoff_on_reuse(tmp_path, monkeypatch):
    folder, cats, snaps, args = _fixture(tmp_path)
    cache = books.RecorderBook()
    scans = []
    previous = books.hashlib.sha256
    def hash_count(*args):
        if not args:
            scans.append(True)
        return previous(*args)
    monkeypatch.setattr(books.hashlib, "sha256", hash_count)
    expected = [b.betfair_quote(cats[0], snaps, args[-1]),
                b.betfair_place_quote(cats[0], cats, snaps, args[-1])]
    for _ in range(2):
        for read, reference in zip((b.betfair_files, b.betfair_place_files), expected):
            got = read(*args, recorder=cache)
            assert got["status"] == reference["status"] == "ok"
            assert all(got[k] == v for k, v in reference.items())
            for key in ("catalogue", "snapshots"):
                raw = (folder / (key+".jsonl")).read_bytes()
                assert got[key+"_sha256"] == previous(raw).hexdigest()
                assert got[key+"_bytes"] == len(raw)
    # Two WIN catalogue scans plus a single snapshot scan.
    assert len(scans) == 3
    raw = (folder / "snapshots.jsonl").read_bytes()
    with (folder / "snapshots.jsonl").open("ab") as handle:
        handle.write((json.dumps(snaps[0])+"\n").encode())
    assert b.betfair_files(*args, recorder=cache)["status"] == "no_quote"
    assert b.betfair_place_files(*args, recorder=cache)["snapshots_sha256"] != previous(raw).hexdigest()


def test_no_stale_cache_after_replace_delete_malformed_or_disconnected(tmp_path):
    folder, _, _, args = _fixture(tmp_path)
    cache = books.RecorderBook()
    path = folder / "snapshots.jsonl"
    assert b.betfair_files(*args, recorder=cache)["status"] == "ok"
    other = folder / "replacement"
    other.write_bytes(path.read_bytes().replace(b'"w"', b'"x"'))
    other.replace(path)
    assert b.betfair_files(*args, recorder=cache)["status"] == "no_quote"
    with path.open("ab") as fh:
        fh.write(b'{"market":')
    assert b.betfair_place_files(*args, recorder=cache)["status"] == "no_match"
    path.unlink()
    assert b.betfair_files(*args, recorder=cache)["status"] == "no_quote"
    assert b.betfair_place_files(*args, recorder=cache)["status"] == "no_match"
    assert b.betfair_files(tmp_path/"missing", *args[1:], recorder=cache)["status"] == "offline"


@pytest.mark.parametrize("limit", ["MAX_LINES", "MAX_BYTES"])
def test_large_files_still_stream_original_lines_and_keep_no_index(tmp_path, monkeypatch, limit):
    _, _, _, args = _fixture(tmp_path)
    expected = b.betfair_place_files(*args)
    cache = books.RecorderBook()
    monkeypatch.setattr(cache, limit, 1)
    assert b.betfair_place_files(*args, recorder=cache) == expected
    assert cache._entry is None


def test_read_rejects_mutated_source_even_on_cache_hit(tmp_path, monkeypatch):
    folder, _, _, args = _fixture(tmp_path)
    path = folder / "snapshots.jsonl"
    cache = books.RecorderBook()
    cache.read(path, ["p"])
    loads = books.json.loads
    def replace(data):
        monkeypatch.setattr(books.json, "loads", loads)
        swap = folder / "other"
        swap.write_bytes(path.read_bytes())
        swap.replace(path)
        return loads(data)
    monkeypatch.setattr(books.json, "loads", replace)
    with pytest.raises(OSError, match="changed"):
        cache.read(path, ["p"])
    assert cache._entry is None
    assert b.betfair_place_files(*args, recorder=cache)["status"] == "ok"


def test_blank_line_rules_and_returned_rows_are_not_shared(tmp_path):
    folder, _, _, args = _fixture(tmp_path)
    path = folder / "snapshots.jsonl"
    path.write_bytes(b"\n"+path.read_bytes())
    cache = books.RecorderBook()
    rows, _, _ = cache.read(path, ["w"], skip_blank=True)
    rows[0]["market"] = "changed"
    assert cache.read(path, ["w"], skip_blank=True)[0][0]["market"] == "w"
    assert b.betfair_files(*args, recorder=cache)["status"] == "no_match"
    assert b.betfair_place_files(*args, recorder=cache)["status"] == "ok"
