"""Synthetic cases for post-run coverage with cancellation and reruns."""
import json
from datetime import datetime
from pathlib import Path
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_au_postrun_health as fixtures
import au_postrun_health as health


def test_rerun_no_probability_retains_previously_sealed_prediction(tmp_path):
    _, receipt, _, _ = fixtures._setup(tmp_path)
    receipt['arms']['sb_place_early'] = {
        'candidates': 1, 'written': 0, 'skipped': 1,
        'skip_reasons': {'no_probability': 1},
    }
    fixtures._emit(tmp_path, '_Status', [receipt])
    result = fixtures._run(tmp_path)[1]
    # The receipt lacks per-key provenance. Surplus is visible, never proven good.
    assert result['status'] == 'warn'
    assert result['runtime']['surplus_unverified'] == result['runtime']['matched'] == 1


def test_cancelled_race_does_not_require_review_result(tmp_path):
    review, _, _, _ = fixtures._setup(tmp_path)
    meeting = fixtures.DAY + ' Demo Race 1-2'
    review['reconciliation']['meetings'][0]['meeting'] = meeting
    (tmp_path / 'reviews' / 'au' / f'{fixtures.DAY}.json').write_text(json.dumps(review))
    folder = tmp_path / meeting
    folder.mkdir()
    timetable = {'source': 'sportsbet-allracing', 'venue': 'Demo',
                 'fetched_at': datetime.fromisoformat('2026-12-31T13:00:00+11:00').isoformat(),
                 'races': {'1': int(datetime.fromisoformat('2026-12-31T14:00:00+11:00').timestamp())},
                 'abandoned': [2], 'events': {'1': {'id': 101}, '2': {'id': 102}}}
    (folder / 'Race_Start_Times.json').write_text(json.dumps(timetable))
    # Finish-sheet audit supplies one eligible, non-cancelled race.
    outcome = health.check(tmp_path, tmp_path, fixtures.NOW, fixtures.SCOPE)
    assert outcome[0]['status'] == 'ok'


@pytest.mark.parametrize('change', [
    {'source': 'unknown'}, {'venue': 'Other'}, {'abandoned': []},
    {'abandoned': [True]}, {'abandoned': [2, 2]}, {'abandoned': [3]},
    {'races': {'1': 1798714800, '2': 1798715000}},
    {'fetched_at': '2027-01-01T08:00:00+11:00'},
])
def test_unverified_or_contradictory_cancellation_cannot_clear_review(tmp_path, change):
    review, _, _, _ = fixtures._setup(tmp_path)
    meeting = fixtures.DAY + ' Demo Race 1-2'
    review['reconciliation']['meetings'][0]['meeting'] = meeting
    (tmp_path / 'reviews' / 'au' / f'{fixtures.DAY}.json').write_text(json.dumps(review))
    folder = tmp_path / meeting
    folder.mkdir()
    table = {'source': 'sportsbet-allracing', 'venue': 'Demo',
             'fetched_at': '2026-12-31T13:00:00+11:00', 'races': {'1': 1798714800},
             'abandoned': [2], 'events': {'1': {'id': 101}, '2': {'id': 102}}}
    table.update(change)
    (folder / 'Race_Start_Times.json').write_text(json.dumps(table))
    assert health.check(tmp_path, tmp_path, fixtures.NOW, fixtures.SCOPE)[0]['status'] == 'error'


@pytest.mark.parametrize('change', ['valid','wrong_day','duplicate_event','unknown_event',
                                    'missing_event','conflict','active_overlap','duplicate_key'])
def test_finish_and_review_denominators_share_identified_archived_card(tmp_path, monkeypatch, change):
    import data_health_daily as daily
    review, _, _, _ = fixtures._setup(tmp_path)
    name = fixtures.DAY + ' Demo Race 1-2'
    review['reconciliation']['meetings'][0]['meeting'] = name
    (tmp_path / 'reviews' / 'au' / f'{fixtures.DAY}.json').write_text(json.dumps(review))
    folder = tmp_path / 'Archive' / name
    folder.mkdir(parents=True)
    monkeypatch.setattr(daily, 'au_expected', lambda *_: {'known': True, 'meetings': [(fixtures.DAY, 'Demo')]})
    table = {'source': 'sportsbet-allracing', 'venue': 'Demo',
             'fetched_at': '2026-12-31T13:00:00+11:00',
             'races': {'1': int(datetime.fromisoformat('2026-12-31T14:00:00+11:00').timestamp())},
             'abandoned': [2], 'events': {'1': {'id': 101}, '2': {'id': 102}}}
    text = '## Race 1\n1st: #1 A\n2nd: #2 B\n3rd: #3 C\n'
    if change == 'wrong_day':
        table['races']['1'] -= 86400
    elif change == 'duplicate_event':
        table['events']['2']['id'] = 101
    elif change == 'unknown_event':
        table['events']['2']['id'] = True
    elif change == 'missing_event':
        del table['events']['2']
    elif change == 'conflict':
        text += '## Race 2\n1st: #2 B\n'
    elif change == 'active_overlap':
        table['races']['2'] = table['races']['1'] + 1200
    raw = json.dumps(table)
    if change == 'duplicate_key':
        raw = '{"abandoned":[],' + raw[1:]
    (folder / 'Race_Start_Times.json').write_text(raw)
    (folder / 'Race_Results_Reflector.md').write_text(text)
    outcome = daily.au_result_check(fixtures.NOW, root=tmp_path)
    good = change == 'valid'
    assert outcome['runtime']['samples'] == (1 if good else 2)
    assert outcome['runtime']['cancelled'] == int(good)
    assert outcome['status'] == ('warn' if good else 'error')  # no combo shadow
    assert health.check(tmp_path, tmp_path, fixtures.NOW, outcome)[0]['status'] == ('ok' if good else 'error')

    # The pre-race collector's denominator is never rewritten after the fact.
    import au_sectional_audit
    assert au_sectional_audit.collect(tmp_path, fixtures.DAY)[1]['expected'] == 2
    closed = datetime.fromisoformat('2027-01-01T07:45:00+11:00')
    assert au_sectional_audit.collect(tmp_path, fixtures.DAY, after_day=closed)[1]['expected'] == (1 if good else 2)
    with pytest.raises(ValueError):
        au_sectional_audit.collect(tmp_path, fixtures.DAY, after_day=closed.replace(year=2026))


def _closed_card(root):
    meeting = fixtures.DAY + " Demo Race 1-2"
    folder = root / meeting
    folder.mkdir()
    table = {"source": "sportsbet-allracing", "venue": "Demo",
             "fetched_at": "2026-12-31T13:00:00+11:00", "races": {"1": 1798714800},
             "abandoned": [2], "events": {"1": {"id": 101, "sky": "1"}, "2": {"id": 102}}}
    (folder / "Race_Start_Times.json").write_text(json.dumps(table))
    return folder


@pytest.mark.parametrize("fault", ["same_day", "naive", "scratched", "status", "alias",
                                   "sheet", "empty_link", "invalid_encoding", "changed"])
def test_cancellation_cannot_silence_conflicting_evidence(tmp_path, monkeypatch, fault):
    import au_timetable_evidence as times
    folder = _closed_card(tmp_path)
    at = datetime.fromisoformat("2027-01-01T07:45:00+11:00")
    assert times.confirmed_abandoned(folder, at) == {2}
    table = folder / "Race_Start_Times.json"
    page = folder / "Race_Results_Reflector.md"
    if fault == "same_day":
        at = datetime.fromisoformat("2026-12-31T18:00:00+11:00")
    if fault == "naive":
        at = at.replace(tzinfo=None)
    if fault in ("scratched", "status", "alias"):
        record = json.loads(table.read_bytes())
        record["events"]["2"].update({"scratched": {"scratched": True}, "status": {"statusCode": "R"},
                                      "alias": {"raceNumber": 1}}[fault])
        table.write_text(json.dumps(record))
    if fault == "sheet":
        page.write_text("## Race 2 (result)\n", encoding="utf-8")
    if fault == "empty_link":
        page.symlink_to(folder / "missing.md")
    if fault == "invalid_encoding":
        page.write_bytes(b"\xff\xfe")
    if fault == "changed":
        original = times._read_regular
        old = iter((("ok", b"## Race 1"), ("ok", b"## Race 2")))
        monkeypatch.setattr(times, "_read_regular", lambda path, **kw: next(old) if path == page else original(path, **kw))
    assert times.confirmed_abandoned(folder, at) == set()


@pytest.mark.parametrize("state", ["void", "matched", "settle_error", "missing"])
def test_cancelled_base_can_be_unmatched_but_place_must_be_void(tmp_path, state):
    _, _, ticket, rows = fixtures._setup(tmp_path)
    meeting = fixtures.DAY + " Demo Race 1-2"
    for item in [ticket, *rows]:
        item["meeting"] = meeting
        item["race"] = 2
    rows[0]["status"] = "unmatched"
    rows[1]["status"] = state
    rows.append(dict(day=fixtures.DAY, meeting=meeting, race=1, status="matched"))
    if state == "missing":
        rows.pop(1)
    fixtures._emit(tmp_path, "", [ticket])
    fixtures._emit(tmp_path, "_Results", rows)
    if state in ("matched", "settle_error"):
        with pytest.raises(ValueError):
            health._benter(tmp_path, fixtures.DAY, 1, {meeting: {2}})
        return
    result = health._benter(tmp_path, fixtures.DAY, 1, {meeting: {2}})
    assert result["pending"] == int(state == "missing")
    assert result["void"] == int(state == "void") and result["unpaired"] == 0


@pytest.mark.parametrize("bad", ["Foo/Bar", "Foo\\Bar", "Foo\nBar"])
def test_invalid_directories_cannot_count_as_meetings(tmp_path, bad):
    review, *_ = fixtures._setup(tmp_path)
    meeting = f"{fixtures.DAY} {bad} Race 1-1"
    review["reconciliation"]["meetings"][0]["meeting"] = meeting
    (tmp_path / "reviews" / "au" / f"{fixtures.DAY}.json").write_text(json.dumps(review))
    assert fixtures._run(tmp_path)[0]["status"] == "error"
    with pytest.raises(ValueError):
        health.benter_race_key({"meeting": meeting, "race": 1}, fixtures.DAY)


@pytest.mark.parametrize("venue", [" ", "Wait ", " Van", "Foo\x00Bar", "A\x1b", "A\tB", "A\u200bB"])
def test_untrusted_venue_cannot_reduce_inventory(venue):
    from au_timetable_evidence import meeting_id
    name = f"{fixtures.DAY} {venue} Race 1-1"
    assert meeting_id(name) is None
    with pytest.raises(ValueError):
        health.benter_race_key({"meeting": name, "race": 1}, fixtures.DAY)


@pytest.mark.parametrize("item", [None, {}, [], {"meeting": True, "race": 1}, {"meeting": {}, "race": 1}])
def test_invalid_meeting_identifier_is_an_invalid_record(item):
    with pytest.raises(ValueError):
        health.benter_race_key(item, fixtures.DAY)


@pytest.mark.parametrize("fault", ["sky_type", "sky_null", "sky_blank", "sky_control",
                                   "changed_type", "cr", "meeting_symlink", "parent_symlink", "folder_swap"])
def test_pinned_timetable_and_sheet_consistency(tmp_path, monkeypatch, fault):
    import au_timetable_evidence as times
    root = tmp_path / "archive"
    root.mkdir()
    folder = _closed_card(root)
    now = datetime.fromisoformat("2027-01-01T07:45:00+11:00")
    table = folder / "Race_Start_Times.json"
    if fault.startswith("sky_"):
        raw = json.loads(table.read_bytes())
        raw["events"]["2"]["sky"] = {"sky_type": 1, "sky_null": None,
                                      "sky_blank": " ", "sky_control": "x\x00"}[fault]
        table.write_text(json.dumps(raw))
    if fault == "cr":
        (folder / "Race_Results_Reflector.md").write_bytes(b"## Race 1\r## Race 2\r")
    swapped = []
    old = times._read_regular

    def read(path, **kwargs):
        value = old(path, **kwargs)
        if path == table and not swapped:
            swapped.append(1)
            if fault == "changed_type":
                raw = json.loads(table.read_bytes())
                raw["events"]["2"]["id"] = float(raw["events"]["2"]["id"])
                table.write_text(json.dumps(raw))
            if fault in ("meeting_symlink", "parent_symlink", "folder_swap"):
                target = root if fault == "parent_symlink" else folder
                replacement = target.rename(target.with_name("prior"))
                if fault == "folder_swap":
                    _closed_card(root)
                else:
                    target.symlink_to(replacement, target_is_directory=True)
        return value

    monkeypatch.setattr(times, "_read_regular", read)
    assert times.confirmed_abandoned(folder, now) == ({2} if fault == "sky_null" else set())
    assert swapped
