import ast
from datetime import datetime, timedelta
from pathlib import Path

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest
import hkjc_benter_stage2 as win
import hkjc_benter_place as place


@pytest.fixture(autouse=True)
def isolate_preview_processes(monkeypatch):
    # Git is used only to read the historical fixture; all preview spawns are mocked.
    import subprocess
    original = subprocess.Popen
    monkeypatch.delenv('WC_BENTER_KV_PUSH', raising=False)
    def safe_popen(args, *a, **kw):
        if args[:2] == ['git', 'show']:
            return original(args, *a, **kw)
        raise AssertionError('unexpected preview subprocess')
    monkeypatch.setattr(subprocess, 'Popen', safe_popen)


def test_cutoff_and_both_pools_and_placeholder():
    post = datetime.fromisoformat('2026-12-16T14:00:00+08:00')
    def snap(minutes, place_status='START_SELL', price=2):
        return {'captured_at': (post - timedelta(minutes=minutes)).isoformat(), 'races': {'1': {
            'pre_race': True, 'win_status': 'START_SELL', 'place_status': place_status,
            'runners': {str(n): {'win': 4, 'place': price} for n in range(1, 5)}}}}
    history = {'snapshots': [snap(30), snap(20, 'CLOSED'), snap(10)]}
    assert win.select_quote(history, 1, post, cutoff=post - timedelta(minutes=25))['captured_at'] == history['snapshots'][0]['captured_at']
    assert place.select_quote(history, 1, post, cutoff=post - timedelta(minutes=15)) is None
    assert place.select_quote(history, 1, post)['captured_at'] == history['snapshots'][2]['captured_at']
    with pytest.raises(ValueError):
        place.market_probs(snap(10, price=999)['races']['1'], ['1', '2', '3', '4'])
    with pytest.raises(ValueError):
        place.market_probs(snap(10)['races']['1'], ['1', '2', '3'])


def test_preview_not_consumed_by_forward_or_fit():
    directory = Path(win.__file__).parent
    for path in directory.glob('hkjc_benter*.py'):
        if path.name == 'hkjc_benter_preview.py':
            continue
        tree = ast.parse(path.read_text())
        assert not any(isinstance(node, ast.Constant) and isinstance(node.value, str)
                       and 'HKJC_Benter_Preview' in node.value for node in ast.walk(tree)), path


def test_forward_reads_ledger_not_preview(tmp_path, monkeypatch):
    import hkjc_benter_forward as forward
    import hkjc_benter_place_forward as place_forward
    (tmp_path / 'HKJC_Benter_Stage2.jsonl').write_text('', encoding='utf-8')
    (tmp_path / 'HKJC_Benter_Preview.json').write_text('invalid preview', encoding='utf-8')
    opened = []
    original = Path.open

    def record_open(path, *args, **kwargs):
        opened.append(path)
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, 'open', record_open)
    forward.evaluate(tmp_path)
    place_forward.evaluate(tmp_path)
    assert any(p.name == 'HKJC_Benter_Stage2.jsonl' for p in opened)
    assert all('preview' not in p.name.lower() for p in opened)


@pytest.mark.parametrize('scenario', ['normal', 'scratch', 'placeholder', 'place_closed'])
def test_seals_match_pre_refactor_bytes(tmp_path, monkeypatch, scenario):
    import hashlib
    import json
    import subprocess
    import types

    from test_hkjc_benter_stage2 import _integration_meeting
    meeting = _integration_meeting(tmp_path, monkeypatch, '甲')
    names = {'1': '甲', '2': '乙', '3': '丙', '4': '丁'}
    snap = meeting / 'Prediction_Snapshots/one'
    logic = snap / 'Race_1_Logic.json'
    logic.write_text(json.dumps({'horses': {n: {'horse_name': name, 'python_auto': {
        'ability_score_raw': int(n), 'scoring_contract_id': 'v1'}} for n, name in names.items()}}, ensure_ascii=False))
    manifest_path = snap / 'manifest.json'
    manifest = json.loads(manifest_path.read_text())
    for entry in manifest['files']:
        entry['sha256'] = hashlib.sha256((snap / entry['name']).read_bytes()).hexdigest()
    manifest_path.write_text(json.dumps(manifest))
    path = meeting / 'HKJC_Odds_History.json'
    history = json.loads(path.read_text())
    pool = history['snapshots'][0]['races']['1']
    pool['place_status'] = 'CLOSED' if scenario == 'place_closed' else 'START_SELL'
    pool['runners'] = {n: {'win': 4, 'place': 999 if scenario == 'placeholder' and n == '4' else 2} for n in names}
    path.write_text(json.dumps(history))
    result = meeting / '全日賽果.json'
    result.write_text(json.dumps({'1': {'results': [{'horse_no': n, 'horse_name': name,
        'pos': 'SCR' if scenario == 'scratch' and n == '4' else n} for n, name in names.items()]}}))
    monkeypatch.setattr(win, 'model_probabilities', lambda *a: {n: .25 for n in names})
    monkeypatch.setattr(place, 'model_probabilities', lambda *a: {n: .5 for n in names})
    def baseline(module):
        repo = Path(win.__file__).resolve().parents[4]
        relative = Path(module.__file__).resolve().relative_to(repo)
        source = subprocess.check_output(['git', 'show', f'ed5671b3:{relative}'], cwd=repo)
        result = types.ModuleType('baseline_' + module.__name__)
        result.__file__ = module.__file__
        exec(compile(source, str(relative), 'exec'), result.__dict__)
        return result
    old_win = baseline(win)
    monkeypatch.setitem(sys.modules, 'hkjc_benter_stage2', old_win)
    old_place = baseline(place)
    monkeypatch.setattr(old_win, 'model_probabilities', lambda *a: {n: .25 for n in names})
    monkeypatch.setattr(old_place, 'model_probabilities', lambda *a: {n: .5 for n in names})
    monkeypatch.setitem(sys.modules, 'hkjc_benter_place', old_place)
    old_win.run_for_meeting(meeting, data_root=tmp_path)
    ledger = tmp_path / 'HKJC_Benter_Stage2.jsonl'
    expected = ledger.read_bytes()
    ledger.unlink()
    monkeypatch.setitem(sys.modules, 'hkjc_benter_stage2', win)
    monkeypatch.setitem(sys.modules, 'hkjc_benter_place', place)
    win.run_for_meeting(meeting, data_root=tmp_path)
    # WIN adds its code version; all prior evidence and PLA bytes are unchanged.
    old_lines = expected.splitlines(keepends=True)
    new_lines = ledger.read_bytes().splitlines(keepends=True)
    assert [line for line in new_lines if json.loads(line).get('arm') == 'hkjc_pla_t10'] == [
        line for line in old_lines if json.loads(line).get('arm') == 'hkjc_pla_t10']
    assert any(json.loads(line).get('arm') == 'hkjc_pla_t10' for line in old_lines) == (scenario not in ('placeholder', 'place_closed'))
    old_rows = [json.loads(line) for line in old_lines]
    new_rows = [json.loads(line) for line in ledger.read_bytes().splitlines()]
    for row in new_rows:
        if row['kind'] == 'seal':
            assert row.pop('code_version') == win.WIN_CODE_VERSION
    assert new_rows == old_rows


def _live_meeting(tmp_path, monkeypatch):
    from test_hkjc_benter_stage2 import _integration_meeting, _preview_card

    meeting = _integration_meeting(tmp_path, monkeypatch)
    _preview_card(meeting, {"1": "甲", "2": "乙"})
    return meeting


def test_preview_uses_only_quotes_available_now_and_does_not_write(tmp_path, monkeypatch):
    import json
    import hkjc_benter_preview as preview
    meeting = _live_meeting(tmp_path, monkeypatch)
    path = meeting / 'HKJC_Odds_History.json'
    history = json.loads(path.read_text())
    earlier = json.loads(json.dumps(history['snapshots'][0]))
    earlier['captured_at'] = '2026-12-16T10:40:00+08:00'
    history['snapshots'].insert(0, earlier)
    path.write_text(json.dumps(history))
    now = datetime.fromisoformat('2026-12-16T10:45:00+08:00')
    before = {p.relative_to(tmp_path): p.read_bytes() for p in tmp_path.rglob('*') if p.is_file()}
    payload = preview.build_preview(meeting, now, data_root=tmp_path)
    assert len(payload['races']) == 1
    assert payload['races'][0]['quote_at'] == earlier['captured_at']
    assert {p.relative_to(tmp_path): p.read_bytes() for p in tmp_path.rglob('*') if p.is_file()} == before
    # Model calibration can be absent; warmup combined remains the market.
    def insufficient(*args):
        raise ValueError('insufficient same-model training days')
    monkeypatch.setattr(win, 'model_probabilities', insufficient)
    row = preview.build_preview(meeting, now, data_root=tmp_path)['races'][0]
    assert row['runners'][0]['f'] is None
    assert row['runners'][0]['p'] == row['runners'][0]['pi']


def test_worker_throttle_and_timeout_warn(tmp_path, monkeypatch, capsys):
    import subprocess
    import hkjc_benter_preview as preview
    calls = []
    def timeout(*args, **kwargs):
        calls.append(kwargs['timeout'])
        raise subprocess.TimeoutExpired(args[0], kwargs['timeout'])
    monkeypatch.setattr(subprocess, 'run', timeout)
    assert preview.throttled_worker(tmp_path) == 'failed'
    assert preview.throttled_worker(tmp_path) == 'throttled'
    assert calls == [45]  # hard cap on cold historical I/O and pre-publish recheck
    assert 'warning' in capsys.readouterr().err


def test_preview_parses_verified_bytes_after_file_changes(tmp_path, monkeypatch):
    import hashlib
    import json
    import hkjc_benter_preview as preview
    import model_probability as model

    meeting = _live_meeting(tmp_path, monkeypatch)
    logic = meeting / 'Prediction_Snapshots/one/Race_1_Logic.json'
    original = logic.read_bytes()
    real_sha256 = hashlib.sha256
    def replace_after_read(raw=b''):
        digest = real_sha256(raw)
        if raw == original:
            logic.write_text(json.dumps({'horses': {'1': {'horse_name': 'changed',
                'python_auto': {'ability_score_raw': 999, 'scoring_contract_id': 'v1'}}}}))
        return digest
    monkeypatch.setattr(preview.hashlib, 'sha256', replace_after_read)
    seen = []
    parse = model._hkjc_logic_rows
    def capture(*args, **kwargs):
        rows = parse(*args, **kwargs)
        seen.append(rows)
        return rows
    monkeypatch.setattr(model, '_hkjc_logic_rows', capture)
    result = preview.build_preview(meeting, datetime.fromisoformat('2026-12-16T10:55:00+08:00'), data_root=tmp_path)
    assert logic.read_bytes() != original
    assert seen[0][1]['name'] == '甲' and seen[0][1]['ability'] == 1
    assert result['races'][0]['runners'][0]['name'] == '甲'


def test_late_live_quotes_do_not_change_sealed_or_preview_selection(tmp_path):
    import json
    post = datetime.fromisoformat('2026-12-16T14:00:00+08:00')
    pool = {'pre_race': True, 'win_status': 'START_SELL', 'place_status': 'START_SELL',
            'runners': {'1': {'win': 4, 'place': 2}}}
    def snapshot(label, seconds):
        return {'label': label, 'captured_at': (post - timedelta(seconds=seconds)).isoformat(),
                'races': {'1': pool}}
    baseline = {'snapshots': [snapshot('live_t30_R1', 1800), snapshot('live_t10_R1', 600)]}
    extended = {'snapshots': baseline['snapshots'] + [snapshot('live_t5_R1', 300),
                snapshot('live_t2_R1', 120), snapshot('live_t1_R1', 50)]}
    for selector in (win.select_quote, place.select_quote):
        assert selector(extended, 1, post) == selector(baseline, 1, post)
        assert selector(extended, 1, post, cutoff=post - timedelta(minutes=15)) == selector(baseline, 1, post, cutoff=post - timedelta(minutes=15))
    path = tmp_path / 'HKJC_Odds_History.json'
    path.write_text(json.dumps(extended))
    for module in (win, place):
        quote = module.select_quote(baseline, 1, post)
        assert win.verify_quote(path, 1, post, quote['captured_at'], quote['sha256']) == quote


def test_write_preview_triggers_detached_kv(tmp_path, monkeypatch):
    monkeypatch.setenv('WC_BENTER_KV_PUSH', '1')
    import subprocess
    import hkjc_benter_preview as preview
    from hkjc_racing_engine.live_priors import hk_today
    monkeypatch.delenv('WC_TELEGRAM_DISABLE', raising=False)
    monkeypatch.delenv('WC_BENTER_KV_DISABLE', raising=False)
    meeting = tmp_path / (hk_today().isoformat() + '_ShaTin')
    meeting.mkdir()
    monkeypatch.setattr(preview, 'build_preview', lambda *a, **kw: {'races': []})
    calls = []
    monkeypatch.setattr(subprocess, 'Popen', lambda *a, **kw: calls.append((a, kw)))
    preview.write_preview(tmp_path)
    assert (meeting / 'HKJC_Benter_Preview.json').exists()
    assert calls[0][0][0][-1] == '--flush' and calls[0][1]['start_new_session']
    monkeypatch.setattr(subprocess, 'Popen', lambda *a, **kw: (_ for _ in ()).throw(OSError()))
    preview.write_preview(tmp_path)


def _publication(tmp_path, monkeypatch):
    import hkjc_benter_preview as preview
    from hkjc_racing_engine import live_priors
    meeting = _live_meeting(tmp_path, monkeypatch)
    start = datetime.fromisoformat("2026-12-16T11:00:00+08:00")
    target = meeting / "HKJC_Benter_Preview.json"
    target.write_bytes(b"prior")
    monkeypatch.setattr(live_priors, "hk_today", lambda: start.date())
    calls = []
    monkeypatch.setattr(preview, "trigger_kv_flush", lambda: calls.append(1))
    return preview, meeting, target, calls, start


@pytest.mark.parametrize("mode", ["cutoff", "jump", "price", "snapshot", "ledger", "rollover", "backward"])
def test_publisher_rechecks_cutoffs_and_reads(tmp_path, monkeypatch, mode):
    import json
    preview, meeting, target, calls, start = _publication(tmp_path, monkeypatch)
    path = meeting / "HKJC_Odds_History.json"
    doc = json.loads(path.read_bytes())
    doc["snapshots"][0]["captured_at"] = (start - timedelta(minutes=14)).isoformat()
    path.write_text(json.dumps(doc))
    early = start - timedelta(minutes=11 if mode == "cutoff" else 8)
    ticks = []
    def clock():
        ticks.append(1)
        if len(ticks) < 3:
            return early
        if mode == "price":
            path.write_bytes(path.read_bytes() + b" ")
        elif mode == "snapshot":
            (meeting / "Prediction_Snapshots/one/Race_1_Logic.json").write_bytes(b"{}")
        elif mode == "ledger":
            (tmp_path / "HKJC_Benter_Stage2.jsonl").write_bytes(b"{}")
        elif mode == "rollover":
            return early + timedelta(days=1)
        elif mode == "backward":
            return early - timedelta(minutes=1)
        elif mode == "jump":
            return start
        elif mode == "cutoff":
            return start - timedelta(minutes=10)
        return early
    assert not preview.write_preview(tmp_path, clock=clock)
    assert target.read_bytes() == b"prior" and calls == []
    assert not list(meeting.glob(".benter-preview-*"))


def test_slow_collect_uses_current_day_and_current_clock_before_live_quote(tmp_path, monkeypatch):
    import json
    import model_probability as model
    preview, meeting, target, calls, start = _publication(tmp_path, monkeypatch)
    clock = [start - timedelta(minutes=11)]
    def slow(*args, **kwargs):
        assert kwargs == {"until": "2026-12-16", "fail_offline": True}
        clock[0] += timedelta(minutes=2)
        return [], {}
    monkeypatch.setattr(model, "collect", slow)
    assert preview.write_preview(tmp_path, clock=lambda: clock[0])
    doc = json.loads(target.read_bytes())
    assert datetime.fromisoformat(doc["generated_at"]) == clock[0]
    assert doc["races"][0]["locked"] is True and calls == [1]
    assert not (tmp_path / "HKJC_Benter_Stage2.jsonl").exists()


def test_failed_child_has_shorter_bounded_retry_and_success_throttles(tmp_path, monkeypatch):
    import subprocess
    import time
    from types import SimpleNamespace
    import hkjc_benter_preview as preview
    clock = [3_000_000.]
    calls = []
    def run(*a, **kw):
        calls.append(kw["timeout"])
        if len(calls) == 1:
            raise subprocess.CalledProcessError(1, "synthetic")
        return SimpleNamespace(stderr=b"")
    monkeypatch.setattr(time, "time", lambda: clock[0])
    monkeypatch.setattr(subprocess, "run", run)
    assert preview.throttled_worker(tmp_path, timeout=7) == "failed"
    clock[0] += 29
    assert preview.throttled_worker(tmp_path) == "throttled"
    clock[0] += 1
    assert preview.throttled_worker(tmp_path) == "ok"
    clock[0] += 119
    assert preview.throttled_worker(tmp_path) == "throttled"
    assert calls == [7, 45]


@pytest.mark.parametrize("mode", ["name", "reserve", "missing", "time", "scratch", "closed", "pre", "field"])
def test_live_veto_suppresses_only_unsafe_preview(tmp_path, monkeypatch, mode):
    import copy
    import json
    preview, meeting, target, calls, start = _publication(tmp_path, monkeypatch)
    check = start - timedelta(minutes=4)
    assert preview.build_preview(meeting, check, data_root=tmp_path)["races"]
    path = meeting / "HKJC_Odds_History.json"
    card = meeting / "12-16 Race 1 排位表.md"
    if mode == "name":
        card.write_text(card.read_text().replace("甲", "丙"))
    elif mode == "reserve":
        logic = meeting / "Race_1_Logic.json"
        doc = json.loads(logic.read_bytes())
        doc["horses"]["1"]["horse_name"] = "丙"
        logic.write_text(json.dumps(doc))
    elif mode == "missing":
        card.unlink()
    elif mode == "time":
        card.write_text(card.read_text().replace("11:00", "11:05"))
    else:
        doc = json.loads(path.read_bytes())
        snap = copy.deepcopy(doc["snapshots"][0])
        snap["captured_at"] = (check - timedelta(seconds=30)).isoformat()
        pool = snap["races"]["1"]
        if mode == "field":
            del pool["runners"]["1"]
        else:
            pool.update({"pre": {"pre_race": False}, "closed": {"win_status": "CLOSED"},
                         "scratch": {"scratched": ["1"]}}[mode])
        doc["snapshots"].append(snap)
        path.write_text(json.dumps(doc))
    before = path.read_bytes()
    assert preview.write_preview(tmp_path, now=check)
    assert json.loads(target.read_bytes())["races"] == [] and calls == [1]
    assert path.read_bytes() == before


def test_live_card_rechecked_before_publication(tmp_path, monkeypatch):
    preview, meeting, target, calls, start = _publication(tmp_path, monkeypatch)
    clock_ticks = []
    def clock():
        clock_ticks.append(1)
        if len(clock_ticks) == 3:
            card = meeting / "12-16 Race 1 排位表.md"
            card.write_text(card.read_text().replace("乙", "丙"))
        return start - timedelta(minutes=5)

    assert not preview.write_preview(tmp_path, clock=clock)
    assert target.read_bytes() == b"prior" and calls == []
    assert not list(meeting.glob(".benter-preview-*"))


def test_multiple_preview_failures_back_off_and_keep_only_safe_child_summary(tmp_path, monkeypatch, capsys):
    import subprocess
    import time
    import hkjc_benter_preview as preview
    at = [4_000_000.]
    def fail(*args, **kwargs):
        raise subprocess.CalledProcessError(
            1, "synthetic", stderr=b"private debug\nBenter preview warning: 2026-12-16: ValueError\n")
    monkeypatch.setattr(time, "time", lambda: at[0])
    monkeypatch.setattr(subprocess, "run", fail)
    assert preview.throttled_worker(tmp_path) == "failed"
    at[0] += 30
    assert preview.throttled_worker(tmp_path) == "failed"
    for _ in range(2):
        at[0] += 119
        assert preview.throttled_worker(tmp_path) == "throttled"
        at[0] += 1
        assert preview.throttled_worker(tmp_path) == "failed"
    text = capsys.readouterr().err
    assert "private debug" not in text and text.count("2026-12-16: ValueError") == 4


@pytest.mark.parametrize("mode", ["order", "difference", "duplicate", "bad", "place_closed"])
def test_conflict_or_closure_does_not_hide_unrelated_race(tmp_path, monkeypatch, mode):
    import hkjc_benter_preview as preview
    import hkjc_exotic_shadow as shadow
    at = datetime.fromisoformat("2026-12-16T14:00:00+08:00")
    def row(race, arm):
        return {"race": race, "arm": arm,
                "runners": [{"no": i, "name": f"H{i}"} for i in (1, 2, 3)]}
    win_arm, place_arm = "hkjc_win_t10", "hkjc_place_t10"
    rows = [row(r, a) for r in (1, 2) for a in (win_arm, place_arm)]
    pending = rows[1]["runners"]
    pending.reverse()
    pending[0]["no"] = "03"
    if mode == "difference":
        pending[0]["name"] = "new"
    if mode == "duplicate":
        pending[0]["no"] = 1
    if mode == "bad":
        pending[0]["no"] = None
    def vetoes(meeting, fields, **kw):
        for field in fields.values():
            assert field["horse_numbers"] == [1, 2, 3]
            assert field["horse_names"] == {"1": "H1", "2": "H2", "3": "H3"}
        return {}
    monkeypatch.setattr(shadow, "quote_vetoes", vetoes)
    monkeypatch.setattr(shadow, "_live_field", lambda hist,fields,num,now,need_place:
                        not (mode == "place_closed" and num == "1" and need_place))
    candidates = {n: [(None, at + timedelta(minutes=25))] for n in (1, 2)}
    hidden = preview._unavailable(tmp_path, {}, candidates, rows, at)
    assert hidden == (set() if mode == "order" else {(1, place_arm)} if mode == "place_closed"
                      else {(1, place_arm), (1, win_arm)})


@pytest.mark.parametrize("invalid", ["", "  ", None, 1, [], {}])
def test_preview_bad_name_is_local_to_that_race(tmp_path, monkeypatch, invalid):
    import hkjc_benter_preview as preview
    import hkjc_exotic_shadow as shadow
    at = datetime.fromisoformat("2026-12-16T11:00:00+08:00")
    seen = []
    def checked(meeting, fields, as_of):
        seen.append(sorted(fields))
        return {}
    monkeypatch.setattr(shadow, "quote_vetoes", checked)
    monkeypatch.setattr(shadow, "_live_field", lambda *a, **kw: True)
    rows = [{"race": n, "arm": "hkjc_win_t10", "runners": [
        {"no": 1, "name": invalid if n == 1 else "甲"}, {"no": 2, "name": "乙"}]} for n in (1, 2)]
    hidden = preview._unavailable(tmp_path, {}, {n: [(None, at)] for n in (1, 2)}, rows, at)
    assert hidden == {(1, "hkjc_win_t10")} and seen == [["2"]]


@pytest.mark.parametrize("mode", ["card", "history", "cutoff", "backwards", "new_price", "normal"])
def test_change_at_last_read_cannot_revive_stale_preview(tmp_path, monkeypatch, mode):
    import json
    from copy import deepcopy
    preview, meeting, target, calls, start = _publication(tmp_path, monkeypatch)
    path = meeting / "HKJC_Odds_History.json"
    doc = json.loads(path.read_bytes())
    snap = doc["snapshots"][0]
    early = start - timedelta(minutes=12)
    snap["captured_at"] = (early - timedelta(minutes=2)).isoformat()
    if mode == "new_price":
        doc["snapshots"].append({**deepcopy(snap), "captured_at": (early + timedelta(seconds=1)).isoformat()})
    path.write_text(json.dumps(doc))
    seen = []
    def clock():
        seen.append(1)
        if len(seen) < 4:
            return early
        if len(seen) == 4:
            if mode == "card":
                card = meeting / "12-16 Race 1 排位表.md"
                card.write_text(card.read_text().replace("乙", "丙"))
            if mode == "history":
                path.write_bytes(path.read_bytes() + b" ")
            return early + timedelta(microseconds=1)
        if mode == "cutoff":
            return start - timedelta(minutes=10)
        if mode == "backwards":
            return early
        return early + timedelta(seconds=1)
    assert preview.write_preview(tmp_path, clock=clock) is (mode == "normal")
    if mode == "normal":
        assert json.loads(target.read_bytes())["races"] and len(calls) == 1
    else:
        assert target.read_bytes() == b"prior" and not calls
    assert not list(meeting.glob(".benter-preview-*"))
