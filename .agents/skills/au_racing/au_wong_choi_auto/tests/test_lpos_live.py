import copy
import gzip
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1] / 'scripts'))
import au_auto_orchestrator as auto
import au_lpos_common as common
import au_mobile_sectionals as mobile
from au_racing_engine.renderer import render_race_csv, render_meeting_csv, overlay_metadata, render_race_markdown, _data_readout_lines, _display_tags


def fixture(tmp_path, monkeypatch, *, stub_feature=True):
    folder = tmp_path / '2026-12-16 Randwick Race 1-8'
    folder.mkdir()
    (folder / 'Race_Start_Times.json').write_text(json.dumps({'venue': 'Randwick', 'races': {'1': '2026-12-16T04:00:00+00:00'}}))
    (folder / '12-16 Race 1 Formguide.md').write_text('[1] Alpha (1)\n[2] Beta (2)\n')
    data = {'race_analysis': {'race_number': 1, 'meeting_intelligence': {'date': '2026-12-16', 'venue': 'Randwick'}}, 'horses': {str(i): {
        'horse_number': str(i), 'horse_name': name,
        'python_auto': {'ability_score': score, 'final_rank_score': score, 'rank_score': score, 'grade': 'C'}
    } for i, name, score in [(1, 'Alpha', 60.0), (2, 'Beta', 70.0), (3, 'Gamma', 80.0)]}}
    page = {'day': '2026-12-16', 'event_id': 10, 'venue': 'Randwick', 'race': 1,
            'fetched_at': '2026-12-16T00:00:00+00:00', 'runners': [
                {'number': 1, 'name': 'Alpha', 'runs': [{'value': 1.0}]},
                {'number': 2, 'name': 'Beta', 'runs': [{'value': -1.0}]}]}
    if stub_feature:
        monkeypatch.setattr(common, 'lpos_avg4', lambda runs, fg, day, **kwargs: runs[0]['value'])
    monkeypatch.setenv('WONGCHOI_AU_DATA_ROOT', str(tmp_path))
    cache = mobile.store_dir() / '_prerace' / '2026-12-16'
    cache.mkdir(parents=True)
    (cache / '10.json.gz').write_bytes(gzip.compress(json.dumps(page).encode()))
    return folder / 'Race_1_Logic.json', data, cache, page


def test_live_formula_and_csv(tmp_path, monkeypatch):
    path, data, _, _ = fixture(tmp_path, monkeypatch)
    cutoff = datetime(2026, 12, 16, 1, tzinfo=timezone.utc)
    auto._apply_lpos(data, path, cutoff)
    expected = common.candidate_scores([60, 70, 80], [1, -1, None])
    for i, value in enumerate(expected, 1):
        horse = data['horses'][str(i)]['python_auto']
        assert horse['ability_score'] == horse['final_rank_score'] == horse['rank_score'] == round(value, 4)
        assert horse['score_pre_lpos'] == [60, 70, 80][i-1]
        assert horse['lpos_adj'] == round(round(value, 4) - horse['score_pre_lpos'], 4)
    assert data['horses']['3']['python_auto']['lpos_avg4'] is None
    assert 'score_pre_lpos,lpos_avg4,lpos_adj' in render_race_csv(data)
    assert 'score_pre_lpos' in render_meeting_csv([{'race_analysis': {}, 'horses': {}}, data])
    overlays = overlay_metadata(data['horses'])['horses']['1']['overlays']
    assert next(o['value'] for o in overlays if o['key'] == 'lpos') == data['horses']['1']['python_auto']['lpos_adj']


def test_disabled_and_missing_or_late_snapshots(tmp_path, monkeypatch):
    path, data, cache, page = fixture(tmp_path, monkeypatch)
    cutoff = datetime(2026, 12, 16, 1, tzinfo=timezone.utc)
    data['horses']['1']['python_auto']['tags'] = {'good': [{'label': 'Existing', 'scored': True}], 'bad': [], 'note': []}
    data['horses']['2']['python_auto']['tags'] = {}
    original = copy.deepcopy(data)
    old_csv = render_race_csv(copy.deepcopy(original))
    old_md = render_race_markdown(copy.deepcopy(original))
    old_metadata = json.dumps(overlay_metadata(original['horses']), sort_keys=True)
    monkeypatch.setattr(auto, 'LPOS_LIVE', False)
    auto._apply_lpos(data, path, cutoff)
    assert json.dumps(data) == json.dumps(original)
    assert render_race_csv(copy.deepcopy(data)) == old_csv
    assert render_race_markdown(copy.deepcopy(data)) == old_md
    assert json.dumps(overlay_metadata(data['horses']), sort_keys=True) == old_metadata
    monkeypatch.setattr(auto, 'LPOS_LIVE', True)
    page['fetched_at'] = cutoff.isoformat()
    (cache / '10.json.gz').write_bytes(gzip.compress(json.dumps(page).encode()))
    auto._apply_lpos(data, path, cutoff)
    for h in data['horses'].values():
        a = h['python_auto']
        assert a['lpos_status'] == 'no_prerace_page'
        assert a['score_pre_lpos'] == a['ability_score'] and a['lpos_adj'] == 0
    (cache / '10.json.gz').unlink()
    auto._apply_lpos(data, path, cutoff)
    assert all(h['python_auto']['lpos_status'] == 'no_prerace_page' for h in data['horses'].values())
    assert render_race_csv(copy.deepcopy(data)) == old_csv
    assert render_race_markdown(copy.deepcopy(data)) == old_md
    assert json.dumps(overlay_metadata(data['horses']), sort_keys=True) == old_metadata


def test_bad_run_does_not_disable_the_field(tmp_path, monkeypatch, caplog):
    path, initial, cache, page = fixture(tmp_path, monkeypatch, stub_feature=False)
    cutoff = datetime(2026, 12, 16, 1, tzinfo=timezone.utc)
    run = {"kmh": dict.fromkeys(("400m", "200m", "Fnsh"), 60)}
    for runner in page["runners"]:
        runner["runs"] = [dict(run, date=day) for day in ("2026-12-16", "2026-12-15", "2026-12-14")]
    (cache / "10.json.gz").write_bytes(gzip.compress(json.dumps(page).encode()))
    guide, = path.parent.glob("* Formguide.md")
    line = "Moe R2 {} 1200m cond:Good 3rd@800m starters:9 RaceL600:{}\n"
    text = ("[1] Alpha (1)\n" + line.format("2026-12-15", "34..5") + line.format("2026-12-14", "35.5")
            + line.format("2026-12-16", "45.0") + "[2] Beta (2)\n" + line.format("2026-12-15", "34.2"))
    def score(source):
        guide.write_text(source)
        data = copy.deepcopy(initial)
        auto._apply_lpos(data, path, cutoff)
        return [h["python_auto"] for h in data["horses"].values()]
    clean = score(text.replace(" RaceL600:34..5", ""))
    assert [a["lpos_status"] for a in clean] == ["ok", "ok", "identity_mismatch"]
    assert clean[0]["lpos_adj"] > 0 and clean[1]["lpos_adj"] < 0
    assert score(text) == clean == score(text)
    assert "34..5" in caplog.text


def test_unreadable_input_is_reported_and_retry_recovers(tmp_path, monkeypatch, caplog):
    path, data, _, _ = fixture(tmp_path, monkeypatch)
    cutoff = datetime(2026, 12, 16, 1, tzinfo=timezone.utc)
    guide, = path.parent.glob("* Formguide.md")
    good = guide.read_bytes()
    guide.write_bytes(b"\xff")
    for _ in range(2):
        auto._apply_lpos(data, path, cutoff)
        for number, base in enumerate((60, 70, 80), 1):
            a = data['horses'][str(number)]['python_auto']
            assert a['lpos_status'] == 'input_error'
            assert a['lpos_avg4'] is None and a['lpos_adj'] == 0
            assert a['score_pre_lpos'] == a['ability_score'] == base
    assert path.name in caplog.text
    assert '分段輸入讀取失敗' in render_race_markdown(copy.deepcopy(data))
    guide.write_bytes(good)
    auto._apply_lpos(data, path, cutoff)
    assert data['horses']['1']['python_auto']['lpos_status'] == 'ok'


def test_unusable_start_time_is_an_input_error_even_with_a_page(tmp_path, monkeypatch):
    path, data, _, _ = fixture(tmp_path, monkeypatch)
    table = path.parent / "Race_Start_Times.json"
    for invalid in (False, "2026-12-16T04:00:00"):
        table.write_text(json.dumps({"venue": "Randwick", "races": {"1": invalid}}))
        auto._apply_lpos(data, path, datetime(2026, 12, 16, 1, tzinfo=timezone.utc))
        assert all(h["python_auto"]["lpos_status"] == "input_error" for h in data["horses"].values())


def test_missing_timetable_only_warns_when_the_race_has_a_page(tmp_path, monkeypatch, caplog):
    path, data, cache, page = fixture(tmp_path, monkeypatch)
    cutoff = datetime(2026, 12, 16, 1, tzinfo=timezone.utc)
    table = path.parent / "Race_Start_Times.json"
    timetable = table.read_bytes()
    table.unlink()
    snapshot = cache / "10.json.gz"
    snapshot.unlink()

    def statuses():
        auto._apply_lpos(data, path, cutoff)
        return [h["python_auto"]["lpos_status"] for h in data["horses"].values()]

    assert statuses() == ["no_prerace_page"] * 3
    for unrelated in (dict(page, race=2), dict(page, fetched_at=cutoff.isoformat())):
        snapshot.write_bytes(gzip.compress(json.dumps(unrelated).encode()))
        assert statuses() == ["no_prerace_page"] * 3
    assert "Lpos input error" not in caplog.text
    assert "分段輸入讀取失敗" not in render_race_markdown(copy.deepcopy(data))
    snapshot.write_bytes(gzip.compress(json.dumps(page).encode()))
    assert statuses() == ["input_error"] * 3
    assert "Race_Start_Times.json" in caplog.text
    assert [h["python_auto"]["ability_score"] for h in data["horses"].values()] == [60, 70, 80]
    table.write_bytes(timetable)
    assert statuses() == ["ok", "ok", "identity_mismatch"]


def test_missing_data_root_keeps_scores_and_recovers(tmp_path, monkeypatch, caplog):
    path, data, _, _ = fixture(tmp_path, monkeypatch)
    table = path.parent / "Race_Start_Times.json"
    timetable = table.read_bytes()
    table.unlink()
    monkeypatch.delenv("WONGCHOI_AU_DATA_ROOT")
    monkeypatch.setattr(mobile, "__file__", str(tmp_path / "au_mobile_sectionals.py"))
    cutoff = datetime(2026, 12, 16, 1, tzinfo=timezone.utc)

    auto._apply_lpos(data, path, cutoff)
    for horse, base in zip(data["horses"].values(), (60, 70, 80)):
        a = horse["python_auto"]
        assert a["lpos_status"] == "input_error" and a["lpos_adj"] == 0
        assert a["ability_score"] == a["final_rank_score"] == a["rank_score"] == base
    assert "WONGCHOI_AU_DATA_ROOT" in caplog.text

    (tmp_path / ".wongchoi_au_data_root").write_text(str(tmp_path))
    table.write_bytes(timetable)
    auto._apply_lpos(data, path, cutoff)
    assert [h["python_auto"]["lpos_status"] for h in data["horses"].values()] == [
        "ok", "ok", "identity_mismatch"]


def test_wrong_logic_meeting_never_changes_scores(tmp_path, monkeypatch):
    path, data, _, _ = fixture(tmp_path, monkeypatch)
    data['race_analysis']['meeting_intelligence']['venue'] = 'Flemington'
    auto._apply_lpos(data, path, datetime(2026, 12, 16, 1, tzinfo=timezone.utc))
    for i, score in enumerate((60, 70, 80), 1):
        horse = data['horses'][str(i)]['python_auto']
        assert horse['ability_score'] == score
        assert horse['lpos_status'] == 'identity_mismatch' and horse['lpos_adj'] == 0


def test_wrong_page_runners_never_change_scores(tmp_path, monkeypatch):
    path, data, cache, page = fixture(tmp_path, monkeypatch)
    page['runners'][0]['name'] = 'Wrong One'
    page['runners'][1]['name'] = 'Wrong Two'
    (cache / '10.json.gz').write_bytes(gzip.compress(json.dumps(page).encode()))
    auto._apply_lpos(data, path, datetime(2026, 12, 16, 1, tzinfo=timezone.utc))
    for i, score in enumerate((60, 70, 80), 1):
        horse = data['horses'][str(i)]['python_auto']
        assert horse['ability_score'] == score
        assert horse['lpos_status'] == 'identity_mismatch' and horse['lpos_adj'] == 0


def test_legacy_tags_without_matrix_are_unchanged():
    tags = {'good': [{'label': 'Existing', 'scored': True}], 'bad': [], 'note': [], 'extra': 'kept'}
    for auto_data in ({'tags': tags}, {'tags': tags, 'lpos_status': 'no_prerace_page',
                                     'lpos_avg4': None, 'lpos_adj': 0}):
        assert _data_readout_lines(auto_data) == []
        assert _display_tags(auto_data) == tags


def test_sentinel_note_in_existing_tag_metadata():
    tags = _display_tags({'lpos_sentinel_excluded': True, 'lpos_avg4': None, 'lpos_adj': 0})
    assert tags['note'][0]['label'] == '分段異常已剔・冇有效往績（中性）'
    assert tags['note'][0]['scored'] is False
    valid = _display_tags({'lpos_sentinel_excluded': True, 'lpos_avg4': 0.0, 'lpos_adj': 0})
    assert valid['note'][0]['scored'] is True
    assert not _display_tags({'lpos_sentinel_excluded': False}).get('note')
