import csv
import gzip

import pytest

from history import Census, form_rows, load_sources, report, Key


LINE = (
    "Belmont R4 2025-07-31 1000m cond:Good $20,000 J Smith (3) 55kg "
    "Flucs:$- $4.00 2nd@400m. margin:2L starters:8 finish:3/8 RaceClass:[BM64]"
)


def card(line=LINE):
    return "[3] Sample C (1)\n" + line + "\n1-Sample A (55kg), 2-Sample B (55kg) 1L, 3-Sample C (55kg) 2L\n"


def test_explicit_old_format_and_conflict():
    from collections import Counter

    stats = Counter()
    key, row = next(form_rows(card(), "2025-08-01", stats))
    assert (key.venue, row["finish"], row["weight"], row["sp"], row["prize"]) == ("belmont", 3, 55, 4, 20000)
    _, old = next(form_rows(card(LINE.replace(" finish:3/8", "")), "2025-08-01", stats))
    assert old["finish"] == 3
    _, bad = next(form_rows(card(LINE.replace("finish:3/8", "finish:3/9")), "2025-08-01", stats))
    assert bad["invalid"]
    assert list(form_rows(card(), "2025-07-31", stats)) == []


def test_field_availability_conflict_and_retry():
    key = Key("2025-07-31", "belmont", 4, False, "samplec")
    c = Census()
    c.add(key, key.day, {"finish": 3})
    c.add(key, "2025-08-02", {"finish": 3, "starters": 8})
    assert c.prior(key, key.day) == {}
    assert c.prior(key, "2025-08-02") == {"finish": 3}
    assert c.prior(key, "2025-08-03")["starters"] == 8
    c.add(key, "2025-08-03", {"finish": 2})
    c.add(key, "2025-08-04", {"finish": 3})
    assert c.prior(key, "2025-08-03")["finish"] == 3
    assert c.prior(key, "2025-08-05") == {}


def test_raw_archive_date_boundary_and_rerun(tmp_path):
    r = tmp_path / "root"
    d = r / "Archive/2025-08-01 Belmont Race 1-8"
    d.mkdir(parents=True)
    f = d / "08-01 Race 1 Formguide.md"
    f.write_text(card())
    import os
    from datetime import datetime

    t = datetime(2025, 8, 1, 12).timestamp()
    os.utime(f, (t, t))
    h = r / "Archive/2026-11-24 Sealed Race 1-9"
    h.mkdir()
    (h / "11-24 Race 1 Formguide.md").write_bytes(b"\xff")
    with (r / "AU_Historical_Raw_Race_Results.csv").open("w") as s:
        s.write("Date,Track,Race,Horse,Pos,Barrier,Weight,Condition,Distance,Jockey,Trainer,SP,Margin\n")
        s.write("2025-07-31,Belmont,4,Sample C,3,3,55kg,Good 4,1000,J Smith,P Smith,$4,2L\n")
        s.write("2026-11-24,INVALID,?,?,bad,,,,,,,,\n")
    for name in ("a", "b"):
        c = load_sources(r)
        report(c, tmp_path / name)

    def read(name):
        with gzip.open(tmp_path / name / "history.csv.gz", "rt") as s:
            return list(csv.DictReader(s))

    assert read("a") == read("b")
    assert len(read("a")) == 1 and read("a")[0]["finish"] == "3"


def test_contradictions_across_horses_and_complementary_fields():
    c = Census()
    a = Key("2025-01-01", "ascot", 1, False, "alpha")
    b = a._replace(horse="beta")
    c.add(a, a.day, {"finish": 9})
    c.add(a, "2025-01-02", {"starters": 8})
    assert not c.prior(a, "2025-01-03")
    c.add(b, "2025-01-03", {"finish": 2, "starters": 10})
    assert not c.prior(b, "2025-01-04")


def test_overfull_field_and_unknown_size():
    c = Census()
    k = Key("2025-01-01", "ascot", 1, False, "a")
    for name in ["a", "b", "c"]:
        c.add(k._replace(horse=name), k.day, {"finish": 1})
    c.add(k, "2025-01-03", {"starters": 2})
    c.check_fields()
    assert c.prior(k, "2025-01-03") == {"finish": 1}
    assert not c.prior(k, "2025-01-04")


def test_disputed_trial_identity_is_dated_and_order_independent():
    k = Key("2026-07-01", "belmont", 4, False, "sample")
    records = [(k, k.day), (k._replace(trial=True), "2026-07-03")]
    for order in (records, list(reversed(records))):
        c = Census()
        for key, seen in order:
            c.add(key, seen, {"distance": 1000})
        assert c.prior(k, "2026-07-03") == {"distance": 1000}
        for key, _ in records:
            assert not c.prior(key, "2026-07-04")


def test_label_ingest_rejects_unregistered_surplus(tmp_path):
    from panel import attach_dev_labels

    k = Key("2026-08-05", "ascot", 1, False, "a")
    rid = "2026-08-05|2026-08-05 Ascot Race 1-8|1"
    p = tmp_path / "labels.csv.gz"
    with gzip.open(p, "wt") as f:
        f.write(f"race_id,horse_no,finish_pos,sp\n{rid},1,1,4\n{rid},99,2,6\n")
    with pytest.raises(ValueError):
        attach_dev_labels(Census(), {k: {"race_id": rid, "horse_no": 1}}, p)


def test_measured_race_clock_and_conflicting_shared_time():
    from collections import Counter

    day = "2025-08-01"
    key, row = next(form_rows(card(LINE + " WinningTime:1:02.50"), day, Counter()))
    assert row["winning_time"] == 62.5 and row.get("runner_l600") is None
    c = Census()
    c.add(key, day, row)
    c.add(key._replace(horse="other"), "2025-08-02", {"winning_time": 62.9})
    assert c.prior(key, "2025-08-02")["winning_time"] == 62.5
    assert not c.prior(key, "2025-08-03")


def test_mobile_exact_identity_timestamp_and_sentinel(tmp_path, monkeypatch):
    import history

    store = tmp_path / "mobile"
    (store / "2026-11-20").mkdir(parents=True)
    monkeypatch.setattr(history.mobile, "store_dir", lambda root: store)
    k = Key("2026-07-01", "belmont", 2, False, "alpha")
    c = Census()
    c.add(k, k.day, {"finish": 3, "starters": 10, "distance": 1200})
    split = {label: 12.0 for label in history.TAIL}
    run = dict(
        date=k.day,
        track="Belmont",
        distance=1200,
        starters=10,
        pos=3,
        split=split,
        kmh={label: 60.0 for label in split},
    )
    bad = dict(run, split={**split, "Fnsh": 999}, kmh={**run["kmh"], "Fnsh": 0.7})
    page = dict(
        day="2026-11-20",
        fetched_at="2026-11-20T14:00:00+00:00",
        runners=[dict(name="Alpha", runs=[bad, dict(run, starters=8), run])],
    )
    monkeypatch.setattr(history.mobile, "load_day", lambda day, root: [page])
    for _ in range(2):
        history.add_mobile(c, tmp_path)
    assert "runner_l600" not in c.prior(k, "2026-11-21")
    assert c.prior(k, "2026-11-22")["runner_l600"] == 36
    assert c.counts["mobile_unmatched"] == c.counts["mobile_missing_tail"] == 2


def test_distinct_cross_file_conflicts_include_shared_race_and_exclude_retries(tmp_path):
    c = Census()
    k = Key("2025-01-01", "ascot", 1, False, "a")
    other = k._replace(horse="b")
    c.add(k, k.day, {"finish": 1, "distance": 1000}, origin="a.md")
    c.add(k, k.day, {"finish": 1, "distance": 1000}, origin="a.md")
    c.add(other, k.day, {"finish": 2, "distance": 1000}, origin="b.md")
    c.add(other, "2025-01-03", {"distance": 1200}, origin="b.md")
    a = report(c, tmp_path)
    assert a["cross_file_rejected_keys"] == 2 and a["cross_file_affected_events"] == 1
    assert a["rejected_keys"] == 2
