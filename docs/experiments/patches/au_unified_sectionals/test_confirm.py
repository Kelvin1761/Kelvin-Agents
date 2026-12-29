from datetime import datetime
import gzip
import hashlib
import json

import pytest

import confirm
from test_sectionals import run


def blob(root, data):
    sha = hashlib.sha256(data).hexdigest()
    (root / sha).write_bytes(data)
    return sha


def test_confirmation_rebuilds_only_previously_archived_versions(tmp_path):
    # Entirely fabricated page, times, guide, scores and labels.
    day = "2026-11-27"
    hist = "2026-11-24"
    event = 376
    page = dict(
        day="2026-11-25",
        event_id=event,
        fetched_at="2026-11-25T09:00:00+11:00",
        runners=[dict(name="Alpha", number=2, runs=[run(hist), run("2026-11-25")])],
    )
    source = blob(tmp_path, gzip.compress(json.dumps(page).encode()))
    receipt = dict(day=page["day"], event_id=event, archived_at="2026-11-25T09:01:00+11:00", sha256=source)
    score = day + "T09:00:00+11:00"
    after = dict(receipt, archived_at=score, sha256="unreadable")
    rows, first = confirm.witnesses(tmp_path, [after, receipt], datetime.fromisoformat(score), day)
    assert list(rows) == [("alpha", hist)] and first["alpha", hist] == page["day"]
    with pytest.raises(ValueError, match="ambiguous"):
        confirm.witnesses(
            tmp_path, [dict(receipt, archived_at="2026-11-25T09:01:00")], datetime.fromisoformat(score), day
        )
    with pytest.raises(ValueError, match="capture after archive"):
        confirm.witnesses(
            tmp_path, [dict(receipt, archived_at="2026-11-25T08:01:00+11:00")], datetime.fromisoformat(score), day
        )
    guide = blob(tmp_path, f"[2] Alpha (1)\nScone R1 {hist} 1400m cond:Good finish:2/8 starters:8\n".encode())
    race = dict(
        race_id=f"{day}|{day} Scone Race 1-1|1",
        score_at=score,
        jump_at=day + "T12:00:00+11:00",
        guide_archived_at=day + "T08:59:00+11:00",
        scores_archived_at=score,
        guide_sha256=guide,
        distance=1400,
        going="good",
        rows=[dict(n=2, name="Alpha", engine=50.0, d11=None)],
    )
    fields = confirm.before_labels(tmp_path, [race], [after, receipt])
    assert fields[0]["rows"][0]["A"]["peak_kmh"] == 60
    assert fields[0]["rows"][0]["A_older"]["peak_kmh"] is None
    assert "pos" not in fields[0]["rows"][0]
    assert fields == confirm.before_labels(tmp_path, [race], [receipt, after])
    assert confirm.before_labels(tmp_path, [race], [after])[0]["rows"][0]["A"]["peak_kmh"] is None
    with pytest.raises(ValueError, match="pre-race"):
        confirm.before_labels(tmp_path, [dict(race, guide_archived_at=score)], [receipt])


def test_no_winner_opens_nothing_and_single_use_survives_exception(tmp_path):
    p = dict(start=confirm.START, end=confirm.END, arm="A")
    marker = tmp_path / "opened"
    with pytest.raises(ValueError, match="no eligible"):
        confirm.confirm(tmp_path, p, {"screens": {"A": "power_stop", "B": "power_stop"}}, marker)
    assert not marker.exists()
    with pytest.raises(KeyError):
        confirm.open_labels_once(marker, lambda: {}["bad"])
    with pytest.raises(FileExistsError):
        confirm.open_labels_once(marker, lambda: pytest.fail("label reader called twice"))


def test_outcome_identity_and_missing_field_preserved_in_denominator():
    r = dict(
        id="rid",
        score_at="2026-11-27T09:00:00+11:00",
        jump_at="2026-11-27T12:00:00+11:00",
        date="2026-11-27",
        meeting="x",
        race=1,
        rows=[{"n": i} for i in range(1, 6)],
    )
    labels = {
        "rid": {str(i): dict(pos=i, sp=None, bsp=None, settled_at="2026-11-27T14:00:00+11:00") for i in range(1, 6)}
    }
    assert len(confirm.labeled([r], labels)) == 1
    labels["rid"]["2"]["pos"] = None
    assert not confirm.labeled([r], labels)
    del labels["rid"]["2"]
    with pytest.raises(ValueError, match="incomplete"):
        confirm.labeled([r], labels)


def test_sealed_synthetic_family_confirmation_and_retry(tmp_path):
    from datetime import date, timedelta
    from test_judge import ready
    import judge

    fields = ready(24)
    guide = blob(tmp_path, b"")
    roster, labels = [], {}
    for i, r in enumerate(fields):
        day = (date.fromisoformat(confirm.START) + timedelta(days=i)).isoformat()
        rid = f"{day}|{day} Scone Race 1-1|1"
        roster.append(
            dict(
                race_id=rid,
                distance=1400,
                going="good",
                jump_at=day + "T12:00:00+11:00",
                score_at=day + "T09:00:00+11:00",
                scores_archived_at=day + "T09:02:00+11:00",
                guide_archived_at=day + "T08:30:00+11:00",
                guide_sha256=guide,
                rows=[{k: h[k] for k in ("n", "name", "engine", "d11")} for h in r["rows"]],
            )
        )
        labels[rid] = {
            str(h["n"]): dict(pos=h["pos"], sp=h["sp"], bsp=h["bsp"], settled_at=day + "T12:05:00+11:00")
            for h in r["rows"]
        }
    make = lambda d: blob(tmp_path, json.dumps(d).encode())
    plan = dict(
        start=confirm.START,
        end=confirm.END,
        arm="B",
        roster_sha256=make(roster),
        labels_sha256=make(labels),
        page_ledger_sha256=make([]),
    )
    dev = dict(
        screens={"B": "worth_confirmation", "A": "power_stop"},
        holm={"B": {"p_holm": 0.01}},
        program_sha256=judge.program_hashes(),
    )
    marker = tmp_path / "opened"
    result = confirm.confirm(tmp_path, plan, dev, marker)
    assert not result["supported"] and result["eligible_fields"] == 24
    assert result["coverage"]["engine"]["movable"] == 0 and result["comparisons"]["engine"]["rank"]["races"] == 4
    judge_key = str((judge.s.HERE / "judge.py").relative_to(judge.s.REPO))
    stale = dict(dev, program_sha256={**dev["program_sha256"], judge_key: "0" * 64})
    with pytest.raises(ValueError, match="implementation differs"):
        confirm.confirm(tmp_path, plan, stale, tmp_path / "stale-opened")
    assert not (tmp_path / "stale-opened").exists()
    with pytest.raises(FileExistsError):
        confirm.confirm(tmp_path, plan, dev, marker)
    first = next(iter(labels))
    labels[first]["1"]["settled_at"] = confirm.END + "T15:00:00+11:00"
    with pytest.raises(ValueError, match="prior label unavailable"):
        confirm.labeled(confirm.before_labels(tmp_path, roster, []), labels)


def test_receipt_detects_changed_source_and_invalid_plan(tmp_path):
    sha = blob(tmp_path, b"raw")
    (tmp_path / sha).write_bytes(b"new")
    with pytest.raises(ValueError, match="changed"):
        confirm.read_blob(tmp_path, sha)
    with pytest.raises(ValueError, match="dates"):
        confirm.confirm(tmp_path, {"start": confirm.START, "end": "2026-12-29"}, {}, tmp_path / "x")
