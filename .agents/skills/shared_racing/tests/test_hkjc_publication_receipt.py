"""I278：正式覆盤只認「真係部署成功過」嗰份賽前快照。"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]
for path in (".agents/skills", ".agents/skills/shared_racing/scripts", ".agents/skills/shared_racing/race_reflector/scripts",
             ".agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts", ".agents/skills/hkjc_racing/hkjc_daily_auto/tests"):
    sys.path.insert(0, str(ROOT / path))

import hkjc_publication_receipt as receipts  # noqa: E402
import hkjc_shadow_monitor as shadow  # noqa: E402
import miss_autopsy  # noqa: E402
import model_probability as probability  # noqa: E402
import unified_reflector_core as core  # noqa: E402
from shared_wong_choi.dashboard_payload_digest import payload_digest  # noqa: E402
from verified_fixture import official_meeting  # noqa: E402

DAY = "2027-01-03"
HKT = timezone(timedelta(hours=8))


def at(clock, day=DAY):
    return datetime.fromisoformat(f"{day}T{clock}:00+08:00")


def meeting_dir(root, day=DAY, races=(1, 2)):
    meeting = root / f"{day}_ShaTin"
    meeting.mkdir()
    for race in races:
        (meeting / f"{day[5:]} Race {race} 排位表.md").write_text(f"時間: {12 + race}:00\n", encoding="utf-8")
    return meeting


def seal(meeting, clock, score=60.0, races=(1, 2), day=DAY):
    """寫場次目錄嘅評分檔，再封存一份（同正式流程一樣：封存早過部署）。"""
    created = at(clock, day)
    snap = meeting / "Prediction_Snapshots" / created.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    snap.mkdir(parents=True)
    files = []
    for race in races:
        logic = {"horses": {str(n): {"horse_name": f"馬{n}", "python_auto": {
            "ability_score": score - n, "ability_score_raw": score - n, "rank": n, "scoring_contract_id": "v1"}} for n in (1, 2, 3)}}
        for name, raw in ((f"Race_{race}_Logic.json", json.dumps(logic).encode()),
                          (f"Race_{race}_Auto_Scoring.csv", f"race_number\n{race}\n{score}\n".encode())):
            for folder in (meeting, snap):
                (folder / name).write_bytes(raw)
            files.append({"name": name, "sha256": hashlib.sha256(raw).hexdigest()})
    raw = ("race_number,horse_number,horse_name,ability_score,rank\n" + "".join(
        f"{race},{n},馬{n},{score-n},{n}\n" for race in races for n in (1, 2, 3))).encode()
    for folder in (meeting, snap):
        (folder / "HKJC_Auto_Scoring.csv").write_bytes(raw)
    files.append({"name": "HKJC_Auto_Scoring.csv", "sha256": hashlib.sha256(raw).hexdigest()})
    (snap / "manifest.json").write_text(json.dumps(
        {"immutable_prediction_snapshot": True, "created_at": created.isoformat(), "files": files}))
    return snap


def deployed(meeting, races=(1, 2), edit=None):
    """真部署一樣：由場次目錄現行評分砌出嚟。"""
    def horses(race):
        rows = json.loads((meeting / f"Race_{race}_Logic.json").read_text())["horses"]
        return [{"horse_number": int(n), "horse_name": h["horse_name"], "ability_score": h["python_auto"]["ability_score"],
                 "rank": h["python_auto"]["rank"]} for n, h in rows.items()]
    cards = {r: horses(r) for r in races}
    if edit:
        edit(cards)
    payload = {"meta": {"generated_at": "x"}, "races": {meeting.name.replace("_", "|"): {"races_by_analyst": {
        "Kelvin": [{"race_number": r, "horses": cards[r]} for r in races]}}}}
    path = meeting / "deployed.json"
    path.write_text(json.dumps(payload))
    return path, f"noise\nWC_DASHBOARD_JSON_SHA256_V1: {payload_digest(payload)}\nok"


def publish(meeting, snap, clock, **kwargs):
    if "payload_path" not in kwargs:
        kwargs["payload_path"], kwargs["deploy_output"] = deployed(meeting)
    return receipts.write_receipt(meeting, snap, **{
        "published_at": at(clock), "run_id": "run", "attempt": begin(meeting, snap, clock), **kwargs})


def begin(meeting, snap, clock):
    return receipts.begin_publication(meeting, snap, started_at=at(clock) - timedelta(seconds=30))


def result_file(meeting):
    """官方格式全日賽果：排位表有嘅場次全部有賽果（自帶日期／場地／場號），排位表補馬名、原有開跑時間保留。"""
    rows = [{"horse_no": n, "horse_name": f"馬{n}", "placing": n, "pos": str(n), "odds": "3"} for n in (1, 2, 3)]
    cards = {p: p.read_text(encoding="utf-8") for p in meeting.glob("* Race * 排位表.md")}
    races = sorted(int(re.search(r" Race (\d+) ", p.name).group(1)) for p in cards)
    path = official_meeting(meeting, {r: rows for r in races}, name=f"{meeting.name}_全日賽果.json")
    for card, text in cards.items():
        card.write_text(text + card.read_text(encoding="utf-8"), encoding="utf-8")
    return path


def test_failed_noon_run_never_beats_the_version_that_was_published(tmp_path):
    meeting = meeting_dir(tmp_path)
    eleven = seal(meeting, "11:00")
    publish(meeting, eleven, "11:05")
    seal(meeting, "12:00", score=70)  # 封存咗，但合約／證據／部署失敗，所以冇收據
    assert core.select_prerace_snapshot(meeting) == (eleven, at("11:00"), at("13:00"))
    assert shadow._prerace_snapshot(meeting)[0] == eleven


def test_last_successful_deploy_wins_and_after_first_post_does_not_count(tmp_path):
    meeting = meeting_dir(tmp_path)
    eleven = seal(meeting, "11:00")
    first = publish(meeting, eleven, "11:05")
    before = first.read_bytes()
    noon = seal(meeting, "12:00", score=70)
    publish(meeting, noon, "13:00")  # 開跑前封存，開跑嗰刻先部署成功
    assert core.select_prerace_snapshot(meeting)[0] == eleven
    # 開跑前重發返 11 點嗰份：多一張收據，舊收據同 manifest 原封不動
    manifest = (eleven / "manifest.json").read_bytes()
    for name in ("Race_1", "Race_2"):
        for suffix in ("_Logic.json", "_Auto_Scoring.csv"):
            (meeting / (name + suffix)).write_bytes((eleven / (name + suffix)).read_bytes())
    (meeting / "HKJC_Auto_Scoring.csv").write_bytes((eleven / "HKJC_Auto_Scoring.csv").read_bytes())
    publish(meeting, eleven, "12:40")
    assert len(list((meeting / receipts.FOLDER).glob("*.json"))) == 3
    assert first.read_bytes() == before and (eleven / "manifest.json").read_bytes() == manifest
    assert receipts.last_published(meeting, eleven.parent, at("13:00")) == (eleven, at("11:00"), at("12:40"))


def test_no_receipt_means_no_score_even_with_meeting_files_present(tmp_path, monkeypatch, capsys):
    meeting = meeting_dir(tmp_path)
    seal(meeting, "11:00")
    result_file(meeting)
    assert core.select_prerace_snapshot(meeting) == (None, None, at("13:00"))
    assert "冇成功發佈收據" in capsys.readouterr().err
    monkeypatch.setattr(core, "_import_reflector_auto_stats", lambda: pytest.fail("唔准計分"))
    with pytest.raises(SystemExit, match=receipts.UNVERIFIED):
        core.run_unified_reflector("hkjc", meeting_dir=meeting, results_file=next(meeting.glob("*全日賽果.json")))
    assert probability.collect_meeting("hkjc", meeting) == ([], "no_prerace_snapshot")
    assert miss_autopsy.autopsy_meeting("hkjc", meeting)["status"] == "unverifiable"
    with pytest.raises(RuntimeError, match="no prediction snapshot"):
        shadow._prerace_snapshot(meeting)


@pytest.mark.parametrize("damage", ["manifest", "logic", "time", "garbage", "tie", "venue", "incomplete", "gone"])
def test_unprovable_latest_receipt_rejects_the_day_instead_of_using_an_older_one(tmp_path, damage):
    meeting = meeting_dir(tmp_path)
    publish(meeting, seal(meeting, "11:00"), "11:05")
    noon = seal(meeting, "12:00", score=70)
    path = publish(meeting, noon, "12:05")
    row = json.loads(path.read_text())
    if damage == "manifest":
        row["manifest_sha256"] = "0" * 64
    elif damage == "logic":
        (noon / "Race_1_Logic.json").write_text("{}")
    elif damage == "time":
        row["published_at"] = at("11:59").isoformat()  # 早過封存時間
    elif damage == "venue":
        row["venue"] = "HappyValley"
    elif damage == "tie":
        first = sorted((meeting / receipts.FOLDER).glob("*.json"))[0]
        first.write_text(json.dumps({**json.loads(first.read_text()), "published_at": row["published_at"]}))
    elif damage == "incomplete":
        (meeting / "01-03 Race 3 排位表.md").write_text("時間: 15:00\n", encoding="utf-8")
    elif damage == "gone":
        (noon / "manifest.json").unlink()
    path.write_text("{" if damage == "garbage" else json.dumps(row))
    assert core.select_prerace_snapshot(meeting) == (None, None, at("13:00"))


@pytest.mark.parametrize("problem", ["no_digest", "two_digests", "wrong_payload", "missing_race", "missing_meeting",
                                     "changed_input", "extra_input", "naive_time", "early_time"])
def test_receipt_is_refused_when_the_deploy_cannot_be_tied_to_the_seal(tmp_path, problem):
    meeting = meeting_dir(tmp_path)
    snap = seal(meeting, "11:00")
    path, output = deployed(meeting, races=(1,) if problem == "missing_race" else (1, 2))
    kwargs = {"deploy_output": output, "payload_path": path}
    if problem == "no_digest":
        kwargs["deploy_output"] = "ok"
    elif problem == "two_digests":
        kwargs["deploy_output"] = output + "\n" + output
    elif problem == "wrong_payload":
        path.write_text('{"meta": {"generated_at": "y"}}')
    elif problem == "missing_meeting":
        payload = {"meta": {"generated_at": "x"}, "races": {}}
        path.write_text(json.dumps(payload))
        kwargs["deploy_output"] = f"WC_DASHBOARD_JSON_SHA256_V1: {payload_digest(payload)}"
    elif problem == "changed_input":
        (meeting / "Race_1_Auto_Scoring.csv").write_text("changed")
    elif problem == "extra_input":
        (meeting / "Race_3_Logic.json").write_text("{}")
    elif problem == "naive_time":
        kwargs["published_at"] = datetime(2027, 1, 3, 11, 5)
    elif problem == "early_time":
        kwargs["published_at"] = at("10:59")
    with pytest.raises(receipts.ReceiptError):
        publish(meeting, snap, "11:05", **kwargs)
    assert not list((meeting / receipts.FOLDER).glob("*.json"))


@pytest.mark.parametrize("field,value", [("ability_score", -99), ("rank", 2), ("horse_name", "另一匹"),
                                         ("horse_number", 9)])
def test_receipt_binds_every_horse_not_just_the_race_numbers(tmp_path, field, value):
    meeting = meeting_dir(tmp_path)
    snap = seal(meeting, "11:00")
    path, output = deployed(meeting, edit=lambda cards: cards[2][0].update({field: value}))
    with pytest.raises(receipts.ReceiptError, match="分數或者排名"):
        publish(meeting, snap, "11:05", payload_path=path, deploy_output=output)


def test_later_deploy_without_a_receipt_blocks_the_day_until_it_is_settled(tmp_path):
    """11 點 A 有收據；12 點 B 上咗板但收據寫唔到。板上係 B，唔可以當 A 係最後版本。"""
    meeting = meeting_dir(tmp_path)
    eleven = seal(meeting, "11:00")
    publish(meeting, eleven, "11:05")
    noon = seal(meeting, "12:00", score=70)
    attempt = begin(meeting, noon, "12:05")
    assert core.select_prerace_snapshot(meeting) == (None, None, at("13:00"))
    receipts.mark_not_published(meeting, attempt)  # 證實冇上到板先可以用返 A
    assert core.select_prerace_snapshot(meeting)[0] == eleven
    begin(meeting, noon, "12:10")
    publish(meeting, noon, "12:20")                # 重試成功，之前嗰次未核實就唔再重要
    assert core.select_prerace_snapshot(meeting)[0] == noon
    begin(meeting, noon, "13:30")                  # 開跑後先部署，同賽前版本無關
    assert core.select_prerace_snapshot(meeting)[0] == noon


def test_board_being_built_reads_the_snapshot_it_is_about_to_publish(tmp_path):
    meeting = meeting_dir(tmp_path)
    eleven = seal(meeting, "11:00")
    first = begin(meeting, eleven, "11:05")
    assert shadow._prerace_snapshot(meeting, for_board=True)[0] == eleven   # 首次部署都攞到
    with pytest.raises(RuntimeError):
        shadow._prerace_snapshot(meeting)                                   # 正式覆盤照要收據
    receipts.mark_not_published(meeting, first)
    publish(meeting, eleven, "11:10")
    noon = seal(meeting, "12:00", score=70)
    attempt = begin(meeting, noon, "12:05")
    assert shadow._prerace_snapshot(meeting, for_board=True)[0] == noon     # 重評讀新嗰份，唔係上一版
    receipts.mark_not_published(meeting, attempt)
    assert shadow._prerace_snapshot(meeting, for_board=True)[0] == eleven


def test_probability_takes_scores_and_time_from_one_selection(tmp_path, monkeypatch):
    meeting = meeting_dir(tmp_path)
    publish(meeting, seal(meeting, "11:00"), "11:05")
    result_file(meeting)
    noon = seal(meeting, "12:00", score=70)
    real, calls = receipts.last_published, []

    def racing(*args):
        found = real(*args)
        calls.append(1)
        if len(calls) == 1:
            publish(meeting, noon, "12:05")  # 揀完先嚟多張新收據
        return found

    monkeypatch.setattr(receipts, "last_published", racing)
    race = probability.collect_meeting("hkjc", meeting)[0][0]
    pair = (race["rows"][0]["ability"], datetime.fromisoformat(race["published_at"]))
    assert pair in {(59.0, at("11:05")), (69.0, at("12:05"))}


def test_per_race_snapshot_is_not_a_full_day(tmp_path):
    meeting = meeting_dir(tmp_path)
    snap = seal(meeting, "11:00")
    (snap / "Race_Snapshot_Scope.json").write_text('{"scope": "per_race"}')
    with pytest.raises(receipts.ReceiptError, match="逐場"):
        publish(meeting, snap, "11:05")


def test_probability_keeps_seal_time_and_real_publication_time_apart(tmp_path):
    meeting = meeting_dir(tmp_path, races=(1,))   # 一場嘅賽日：全日賽果就係一場（原本只寫 R1 賽果）
    snap = seal(meeting, "11:00", races=(1,))
    payload_path, deploy_output = deployed(meeting, races=(1,))
    publish(meeting, snap, "11:05", payload_path=payload_path, deploy_output=deploy_output)
    result_file(meeting)
    races, source = probability.collect_meeting("hkjc", meeting)
    assert source == "snapshot" and len(races) == 1
    assert datetime.fromisoformat(races[0]["created_at"]) == at("11:00")
    assert datetime.fromisoformat(races[0]["published_at"]) == at("11:05")
    assert races[0]["publication_evidence"] == "receipt"


def test_days_before_the_cutover_keep_the_old_rule(tmp_path):
    day = "2026-12-30"
    meeting = meeting_dir(tmp_path, day)
    seal(meeting, "11:00", day=day)
    noon = seal(meeting, "12:00", score=70, day=day)
    result_file(meeting)
    assert core.select_prerace_snapshot(meeting) == (noon, at("12:00", day), at("13:00", day))
    race = probability.collect_meeting("hkjc", meeting)[0][0]
    assert race["published_at"] == race["created_at"] and race["publication_evidence"] == "created_at"
    assert not receipts.requires_receipt("2026-12-31_ShaTin") and receipts.requires_receipt("2027-01-01_ShaTin")


def test_au_ignores_receipts(tmp_path):
    meeting = tmp_path / "2027-01-03 Randwick Race 1-8"
    snap = meeting / "_prediction_snapshots" / "a"
    snap.mkdir(parents=True)
    (snap / "manifest.json").write_text(json.dumps({"created_at": "2027-01-03T00:00:00+00:00"}))
    (snap / "Race_1_Auto_Scoring.csv").write_text("x")
    assert core.select_prerace_snapshot(meeting, "au")[0] == snap


def test_offline_archive_is_still_an_error_not_a_missing_receipt(tmp_path, monkeypatch):
    from wongchoi_paths import SnapshotArchiveOffline
    meeting = meeting_dir(tmp_path)
    publish(meeting, seal(meeting, "11:00"), "11:05")
    def offline(*_args):
        raise SnapshotArchiveOffline("碟冇插")
    monkeypatch.setattr(core, "prediction_snapshot_dir", offline)
    with pytest.raises(SnapshotArchiveOffline):
        core.select_prerace_snapshot(meeting)


@pytest.mark.parametrize('damage', ['duplicate', 'other_analyst'])
def test_deployment_rejects_wrong_kelvin_card_even_if_another_card_matches(tmp_path, damage):
    meeting = meeting_dir(tmp_path)
    snap = seal(meeting, '11:00')
    path, _ = deployed(meeting)
    payload = json.loads(path.read_text())
    cards = payload['races'][meeting.name.replace('_', '|')]['races_by_analyst']
    import copy
    good = copy.deepcopy(cards['Kelvin'])
    cards['Kelvin'][0]['horses'][0]['ability_score'] = -99
    if damage == 'duplicate':
        cards['Kelvin'].append(good[0])
    else:
        cards['Other'] = good
    path.write_text(json.dumps(payload))
    output = f'WC_DASHBOARD_JSON_SHA256_V1: {payload_digest(payload)}'
    with pytest.raises(receipts.ReceiptError):
        receipts._deployed_digest(output, path, meeting, snap, {1, 2})


def test_frozen_benter_history_keeps_original_latest_snapshot_rule(tmp_path):
    meeting = meeting_dir(tmp_path)
    result_file(meeting)
    first = seal(meeting, '11:00')
    publish(meeting, first, '11:05')
    later = seal(meeting, '12:00', score=70)
    assert probability.collect_meeting('hkjc', meeting)[0][0]['snapshot_path'] == str(first.resolve())
    rows, source = probability.collect_meeting('hkjc', meeting, legacy_snapshot=True)
    assert source == 'snapshot'
    assert rows[0]['snapshot_path'] == str(later.resolve())


def test_meeting_scoring_csv_must_match_manifest_and_logic(tmp_path):
    meeting = meeting_dir(tmp_path)
    snap = seal(meeting, '11:00')
    header = 'race_number,horse_number,horse_name,ability_score,rank\n'
    rows = ''.join(f'{race},{n},馬{n},{60-n},{n}\n' for race in (1, 2) for n in (1, 2, 3))
    name = 'HKJC_Auto_Scoring.csv'
    raw = (header + rows).encode()
    (snap / name).write_bytes(raw)
    (meeting / name).write_bytes(raw)
    manifest_path = snap / 'manifest.json'
    manifest = json.loads(manifest_path.read_text())
    manifest['files'] = [entry for entry in manifest['files'] if entry['name'] != name]
    manifest['files'].append({'name': name, 'sha256': hashlib.sha256(raw).hexdigest()})
    manifest_path.write_text(json.dumps(manifest))
    receipts.verify_snapshot(meeting, snap)
    (snap / name).write_bytes(raw.replace(b'59', b'99', 1))
    with pytest.raises(receipts.ReceiptError):
        receipts.verify_snapshot(meeting, snap)
    changed = (snap / name).read_bytes()
    manifest['files'][-1]['sha256'] = hashlib.sha256(changed).hexdigest()
    manifest_path.write_text(json.dumps(manifest))
    with pytest.raises(receipts.ReceiptError, match='Logic'):
        receipts.verify_snapshot(meeting, snap)
    (snap / name).write_bytes(raw)
    manifest['files'][-1]['sha256'] = hashlib.sha256(raw).hexdigest()
    manifest_path.write_text(json.dumps(manifest))
    receipts.verify_inputs(meeting, snap)


def test_empty_failed_marker_does_not_settle_unknown_attempt(tmp_path):
    meeting = meeting_dir(tmp_path)
    first = seal(meeting, '11:00')
    publish(meeting, first, '11:05')
    later = seal(meeting, '12:00', score=70)
    attempt = begin(meeting, later, '12:05')
    (meeting / receipts.FOLDER / receipts.ATTEMPTS / f'{attempt}.failed').write_text('')
    with pytest.raises(receipts.ReceiptError):
        receipts.last_published(meeting, first.parent, at('13:00'))


def test_receipt_requires_matching_existing_attempt(tmp_path):
    meeting = meeting_dir(tmp_path)
    first = seal(meeting, '11:00')
    attempt = begin(meeting, first, '11:05')
    later = seal(meeting, '12:00', score=70)
    path, output = deployed(meeting)
    for invalid in ('missing', attempt):
        with pytest.raises(receipts.ReceiptError):
            receipts.write_receipt(meeting, later, deploy_output=output, payload_path=path,
                                   published_at=at('12:05'), attempt=invalid, run_id='run')


def test_receipt_rejects_attempt_before_snapshot_creation(tmp_path):
    meeting = meeting_dir(tmp_path)
    snap = seal(meeting, '11:00')
    path = publish(meeting, snap, '11:05')
    row = json.loads(path.read_text())
    attempt = meeting / receipts.FOLDER / receipts.ATTEMPTS / (row['attempt'] + '.json')
    prepared = json.loads(attempt.read_text())
    prepared['started_at'] = at('10:59').isoformat()
    attempt.write_text(json.dumps(prepared))
    with pytest.raises(receipts.ReceiptError):
        receipts.last_published(meeting, snap.parent, at('13:00'))


def test_transient_snapshot_io_error_can_be_retried(tmp_path, monkeypatch):
    meeting = meeting_dir(tmp_path)
    snap = seal(meeting, '11:00')
    publish(meeting, snap, '11:05')
    original = Path.open
    def transient(path, *args, **kwargs):
        if path == snap / 'HKJC_Auto_Scoring.csv':
            raise OSError(5, 'temporary I/O error')
        return original(path, *args, **kwargs)
    with monkeypatch.context() as patch:
        patch.setattr(Path, 'open', transient)
        with pytest.raises(OSError):
            core.select_prerace_snapshot(meeting)
    assert core.select_prerace_snapshot(meeting)[0] == snap


def test_receipt_rejects_scores_that_reverse_the_published_rank(tmp_path):
    meeting = meeting_dir(tmp_path)
    snap = seal(meeting, '11:00')
    name = 'HKJC_Auto_Scoring.csv'
    path = snap / name
    data = path.read_text().replace('1,1,馬1,59.0,1', '1,1,馬1,55.0,1')
    path.write_text(data)
    logic_path = snap / 'Race_1_Logic.json'
    logic = json.loads(logic_path.read_text())
    logic['horses']['1']['python_auto']['ability_score'] = 55.0
    logic_path.write_text(json.dumps(logic))
    manifest_path = snap / 'manifest.json'
    manifest = json.loads(manifest_path.read_text())
    for item in manifest['files']:
        if item['name'] in (name, logic_path.name):
            item['sha256'] = hashlib.sha256((snap / item['name']).read_bytes()).hexdigest()
    manifest_path.write_text(json.dumps(manifest))
    with pytest.raises(receipts.ReceiptError):
        receipts.verify_snapshot(meeting, snap)


def test_receipt_directory_scan_error_is_retryable(tmp_path, monkeypatch):
    meeting = meeting_dir(tmp_path)
    folder = meeting / receipts.FOLDER
    folder.mkdir()
    original = Path.iterdir
    def broken(path):
        if path == folder:
            raise OSError('temporary scan failure')
        return original(path)
    monkeypatch.setattr(Path, 'iterdir', broken)
    with pytest.raises(OSError):
        receipts.last_published(meeting, meeting / 'Prediction_Snapshots', at('13:00'))


def test_unverified_reflection_still_records_rail_bias(tmp_path, monkeypatch):
    meeting = meeting_dir(tmp_path)
    result_file(meeting)
    calls = []
    monkeypatch.setattr(core, '_hkjc_record_rail_bias', lambda path, results_file: calls.append(path))
    with pytest.raises(SystemExit, match=receipts.UNVERIFIED):
        core.run_unified_reflector('hkjc', meeting_dir=meeting, results_file=next(meeting.glob('*全日賽果.json')))
    assert calls == [meeting]


@pytest.mark.parametrize('where', ['attempts', 'snapshot'])
def test_verified_selection_scan_errors_are_retryable(tmp_path, monkeypatch, where):
    meeting = meeting_dir(tmp_path)
    snap = seal(meeting, '11:00')
    publish(meeting, snap, '11:05')
    assert core.select_prerace_snapshot(meeting)[0] == snap
    target = meeting / receipts.FOLDER / receipts.ATTEMPTS if where == 'attempts' else snap
    original = Path.iterdir
    def broken(path):
        if path == target:
            raise OSError('temporary scan failure')
        return original(path)
    with monkeypatch.context() as scoped:
        scoped.setattr(Path, 'iterdir', broken)
        with pytest.raises(OSError):
            core.select_prerace_snapshot(meeting)
    assert core.select_prerace_snapshot(meeting)[0] == snap
