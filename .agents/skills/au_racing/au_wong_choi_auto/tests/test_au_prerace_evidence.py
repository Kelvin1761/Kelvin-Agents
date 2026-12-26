"""注單封存：只鎖三樣——封一次、唔准改、讀唔到要出聲。"""
from __future__ import annotations

import json
import os
import stat
import sys
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import au_prerace_evidence as pe  # noqa: E402

SLIP = {"meeting": "2026-12-26 Gawler Race 1-8", "race": 3, "runner": 5, "bet": "win",
        "price": 4.2, "stake": 10, "placed_at": "2026-12-26T02:59:59.500000Z"}


def test_seal_then_load_round_trip(tmp_path):
    path = tmp_path / "R3.slip.json"
    digest = pe.seal(path, SLIP)
    assert pe.load(path) == SLIP
    assert json.loads(path.read_text(encoding="utf-8"))["sha256"] == digest
    assert not stat.S_IMODE(path.stat().st_mode) & 0o222          # 唯讀
    assert sorted(p.name for p in tmp_path.iterdir()) == ["R3.slip.json"]   # 冇殘留暫存檔


# ── 保證一：只封存一次 ───────────────────────────────────────────────────
def test_second_seal_refused_and_original_kept(tmp_path):
    path = tmp_path / "R3.slip.json"
    pe.seal(path, SLIP)
    before = path.read_bytes()
    with pytest.raises(pe.AlreadySealed):
        pe.seal(path, {**SLIP, "price": 9.9})
    assert path.read_bytes() == before
    assert sorted(p.name for p in tmp_path.iterdir()) == ["R3.slip.json"]


def test_concurrent_seal_only_one_wins(tmp_path):
    path = tmp_path / "R3.slip.json"
    gate, results = threading.Barrier(8), []

    def worker(n):
        gate.wait()
        try:
            pe.seal(path, {**SLIP, "stake": n})
            results.append("ok")
        except pe.AlreadySealed:
            results.append("dup")

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(1, 9)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results.count("ok") == 1 and results.count("dup") == 7
    assert pe.load(path)["stake"] in range(1, 9)


def test_bad_slip_writes_nothing(tmp_path):
    path = tmp_path / "R3.slip.json"
    for bad in ({}, [], None, {**SLIP, "price": float("nan")}, {**SLIP, "price": float("inf")}):
        with pytest.raises(ValueError):
            pe.seal(path, bad)
    assert list(tmp_path.iterdir()) == []


def test_write_failure_leaves_no_file(tmp_path, monkeypatch):
    path = tmp_path / "R3.slip.json"

    def boom(*_a, **_k):
        raise OSError("模擬寫入中斷")
    monkeypatch.setattr(pe.os, "fsync", boom)
    with pytest.raises(OSError):
        pe.seal(path, SLIP)
    assert list(tmp_path.iterdir()) == []
    monkeypatch.undo()
    pe.seal(path, SLIP)                     # 之前冇封成功，可以正常封
    assert pe.load(path) == SLIP


# ── 保證二：封存後唔准改 ─────────────────────────────────────────────────
def test_tampered_content_detected(tmp_path):
    path = tmp_path / "R3.slip.json"
    pe.seal(path, SLIP)
    os.chmod(path, 0o644)
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["slip"]["price"] = 5.0
    path.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(pe.SealBroken):
        pe.load(path)


def test_tampered_hash_or_extra_field_detected(tmp_path):
    path = tmp_path / "R3.slip.json"
    pe.seal(path, SLIP)
    os.chmod(path, 0o644)
    doc = json.loads(path.read_text(encoding="utf-8"))
    for bad in ({**doc, "sha256": "0" * 64}, {**doc, "note": "改"}, {"slip": doc["slip"]}):
        path.write_text(json.dumps(bad), encoding="utf-8")
        with pytest.raises(pe.SealBroken):
            pe.load(path)


# ── 保證三：讀唔到要出聲 ─────────────────────────────────────────────────
def test_missing_file_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        pe.load(tmp_path / "absent.json")


def test_directory_raises(tmp_path):
    with pytest.raises(OSError):
        pe.load(tmp_path)


@pytest.mark.parametrize("raw", [b"", b'{"sha256":', b"\xff\xfe", b"null", b"[]",
                                 b'{"sha256":"x","slip":[]}',
                                 b'{"sha256":"x","slip":{"price":NaN}}'])
def test_broken_file_raises(tmp_path, raw):
    path = tmp_path / "R3.slip.json"
    path.write_bytes(raw)
    with pytest.raises(pe.SealBroken):
        pe.load(path)


def test_unreadable_permission_raises(tmp_path):
    if os.geteuid() == 0:
        pytest.skip("root 冇權限限制")
    path = tmp_path / "R3.slip.json"
    pe.seal(path, SLIP)
    os.chmod(path, 0)
    try:
        with pytest.raises(PermissionError):
            pe.load(path)
    finally:
        os.chmod(path, 0o444)


@pytest.mark.parametrize("count", [9, 10])
def test_prices_keep_integer_keys_and_deduction(tmp_path, count):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "au_daily_auto"))
    import au_betting

    prices = {n: [4.0, 2.0] for n in range(1, count + 1)}
    slip = {**SLIP, "prices": prices, "labels": {"1": "文字", 1: "整數", "\0i1": "轉義"}}
    path = tmp_path / "slip.json"
    pe.seal(path, slip)
    restored = pe.load(path)
    assert restored == slip
    finished = {n: 1 for n in prices}
    assert au_betting.scratch_deduction(restored["prices"], finished, 3) == 0
    assert au_betting.scratch_deduction(restored["prices"], finished, 3) == au_betting.scratch_deduction(prices, finished, 3)
    with pytest.raises(pe.AlreadySealed):
        pe.seal(path, slip)
    assert pe.load(path) == slip


def test_unsupported_keys_rejected_without_writing(tmp_path):
    path = tmp_path / "slip.json"
    with pytest.raises(ValueError):
        pe.seal(path, {"prices": {None: 2.0}})
    assert not path.exists()
