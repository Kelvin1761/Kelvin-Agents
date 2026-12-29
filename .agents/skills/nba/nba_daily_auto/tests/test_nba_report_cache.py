"""Synthetic cache fixtures, never live prediction evidence."""
import json
import sys
from pathlib import Path
from unittest import mock
import pytest
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import nba_orchestrator as o

def write_report(report, text):
    """A NO BET report with its bound sidecar (the firewall's only requirement then)."""
    import hashlib
    report.write_text(text)
    Path(str(report) + ".market_legs.json").write_text(json.dumps(
        {"report_sha256": hashlib.sha256(text.encode()).hexdigest(), "combos": []}))


@pytest.fixture
def inputs(tmp_path, monkeypatch):
    # Cache hashing tests isolate the independently tested availability gate.
    monkeypatch.setattr(o, "availability_current", lambda payload: True)
    engine = tmp_path / "engine"
    engine.mkdir()
    (engine / "model.py").write_text("# fixture engine")
    monkeypatch.setattr(o, "ENGINE_DIR", str(engine))
    odds = tmp_path / "Sportsbet_Odds_MEM_CHI.json"
    odds.write_text(json.dumps({"player_props":{"points":{"Fixture Player":{"lines":{"15":"1.74"}}}}}))
    extractor = tmp_path / "nba_game_data_MEM_CHI.json"
    extractor.write_text(json.dumps({"meta":{"season_phase":"PRESEASON","preseason_rookie_history_contract":1,"statistics_contract":2,"defender_source":{"per_mode":"Totals","sample_unit":"total_attempts","observed_players":20}},"players":{}}))
    report = tmp_path / "Game_MEM_CHI_Full_Analysis.md"
    write_report(report, "verified synthetic report\n" + "x" * 6000)
    cache = Path(str(report) + ".inputs.json")
    cache.write_text(json.dumps({"inputs":o.report_inputs(str(odds), str(extractor)), "report":o._file_digest(str(report))}))
    return odds, extractor, report, cache

@pytest.mark.parametrize("change", ["odds", "extractor", "report", "engine", "new_engine_file", "malformed", "absent"])
def test_changed_inputs_or_report_cannot_reuse(inputs, change):
    odds, extractor, report, cache = inputs
    assert o.report_cache_current(str(report), str(odds), str(extractor))
    engine = Path(o.ENGINE_DIR)
    if change in ("odds", "extractor", "report"):
        path = {"odds":odds, "extractor":extractor, "report":report}[change]
        path.write_text(path.read_text() + " ")
    elif change == "engine":
        (engine / "model.py").write_text("# changed engine")
    elif change == "new_engine_file":
        (engine / "config.json").write_text("{}")
    elif change == "malformed":
        cache.write_text("[]")
    elif change == "absent":
        cache.unlink()
    assert not o.report_cache_current(str(report), str(odds), str(extractor))


def test_unchanged_report_reuses_with_firewall(inputs):
    odds, extractor, report, cache = inputs
    with mock.patch.object(o, "run_script", return_value=True) as run:
        assert o.process_single_game("MEM_CHI", str(odds), str(odds.parent), "2026-10-11")
    assert any(c.args[0] == o.VALIDATE_OUTPUT for c in run.call_args_list)
    assert not any(c.args[0] == o.GENERATE_REPORTS for c in run.call_args_list)


@pytest.mark.parametrize("mutate_during_generation", [False, True])
def test_changed_odds_regenerates_and_binds_verified_inputs(inputs, mutate_during_generation):
    odds, extractor, report, cache = inputs
    odds.write_text(odds.read_text().replace("1.74", "1.85"))
    def run(script, args, **kwargs):
        if script == o.GENERATE_REPORTS:
            write_report(report, "refreshed synthetic report\n" + "y" * 6000)
            if mutate_during_generation:
                odds.write_text(odds.read_text().replace("1.85", "1.95"))
        return True
    with mock.patch.object(o, "run_script", side_effect=run) as calls:
        result = o.process_single_game("MEM_CHI", str(odds), str(odds.parent), "2026-10-11")
    assert any(c.args[0] == o.GENERATE_REPORTS for c in calls.call_args_list)
    assert result is (not mutate_during_generation)
    assert o.report_cache_current(str(report), str(odds), str(extractor)) is result


def _availability_payload(extractor, captured):
    payload = json.loads(extractor.read_text())
    payload["meta"]["availability"] = {"contract": 1, "status": "verified", "captured_at": captured.isoformat(),
                                        "rosters": {team: [f"player{i}" for i in range(5)] for team in ("MEM", "CHI")}}
    payload["injuries"] = {"MEM": {}, "CHI": {}}
    return payload


def test_stale_availability_is_refreshed_before_cache_reuse(inputs, monkeypatch):
    from nba_availability import availability_current
    monkeypatch.setattr(o, "availability_current", availability_current)
    odds, extractor, report, cache = inputs
    payload = _availability_payload(extractor, datetime.now(timezone.utc) - timedelta(hours=2))
    extractor.write_text(json.dumps(payload))
    cache.write_text(json.dumps({"inputs": o.report_inputs(str(odds), str(extractor)),
                                 "report": o._file_digest(str(report))}))
    def run(script, args, **kwargs):
        if "--refresh-availability" in args:
            updated = _availability_payload(extractor, datetime.now(timezone.utc))
            updated["injuries"]["MEM"] = {"Fixture Player": "Out"}
            extractor.write_text(json.dumps(updated))
        if script == o.GENERATE_REPORTS:
            write_report(report, "refreshed availability report\n" + "x" * 6000)
        return True
    with mock.patch.object(o, "run_script", side_effect=run) as calls:
        assert o.process_single_game("MEM_CHI", str(odds), str(odds.parent), "2026-10-11")
    assert any("--refresh-availability" in c.args[1] for c in calls.call_args_list)
    assert any(c.args[0] == o.GENERATE_REPORTS for c in calls.call_args_list)
    assert not any(c.args[0] == o.NBA_EXTRACTOR and "--date" in c.args[1] for c in calls.call_args_list)


def test_source_failure_blocks_old_report_without_reextracting_history(inputs, monkeypatch):
    from nba_availability import availability_current
    monkeypatch.setattr(o, "availability_current", availability_current)
    odds, extractor, report, _cache = inputs
    before = extractor.read_bytes(), report.read_bytes()
    def run(script, args, **kwargs):
        assert "--refresh-availability" in args
        kwargs["failure_codes"].append(75)
        return False
    with mock.patch.object(o, "run_script", side_effect=run) as calls:
        assert not o.process_single_game("MEM_CHI", str(odds), str(odds.parent), "2026-10-11")
    assert calls.call_count == 1
    assert (extractor.read_bytes(), report.read_bytes()) == before


def test_roster_change_reextracts_history_before_generating_a_report(inputs, monkeypatch):
    from nba_availability import availability_current
    monkeypatch.setattr(o, "availability_current", availability_current)
    odds, extractor, report, _cache = inputs
    def run(script, args, **kwargs):
        if "--refresh-availability" in args:
            kwargs["failure_codes"].append(2)
            return False
        if script == o.NBA_EXTRACTOR:
            payload = _availability_payload(extractor, datetime.now(timezone.utc))
            payload["meta"]["availability"]["rosters"]["MEM"].append("new signing")
            extractor.write_text(json.dumps(payload))
        if script == o.GENERATE_REPORTS:
            assert "new signing" in json.loads(extractor.read_text())["meta"]["availability"]["rosters"]["MEM"]
            write_report(report, "new roster report\n" + "x" * 6000)
        return True
    with mock.patch.object(o, "run_script", side_effect=run) as calls:
        assert o.process_single_game("MEM_CHI", str(odds), str(odds.parent), "2026-10-11")
    stages = [(c.args[0], c.args[1]) for c in calls.call_args_list]
    assert any(script == o.NBA_EXTRACTOR and "--date" in args for script, args in stages)


@pytest.mark.parametrize("mode", ["m2", "v2"])
def test_minutes_model_switch_cannot_reuse_m3_report(inputs, monkeypatch, mode):
    odds, extractor, report, cache = inputs
    monkeypatch.delenv("WC_NBA_MINUTES_MODEL", raising=False)
    cache.write_text(json.dumps({"inputs": o.report_inputs(str(odds), str(extractor)), "report": o._file_digest(str(report))}))
    assert o.report_cache_current(str(report), str(odds), str(extractor))
    monkeypatch.setenv("WC_NBA_MINUTES_MODEL", mode)
    assert not o.report_cache_current(str(report), str(odds), str(extractor))
    monkeypatch.delenv("WC_NBA_MINUTES_MODEL")
    assert o.report_cache_current(str(report), str(odds), str(extractor))


def test_m3_coefficient_change_cannot_reuse_report(inputs, monkeypatch, tmp_path):
    import nba_minutes
    odds, extractor, report, cache = inputs
    monkeypatch.delenv("WC_NBA_MINUTES_MODEL", raising=False)
    coef = tmp_path / "coef.json"
    coef.write_text('{"features": ["first_game_out_pool"], "coef": [0]}')
    monkeypatch.setattr(nba_minutes, "M3_COEF_PATH", coef)
    cache.write_text(json.dumps({"inputs": o.report_inputs(str(odds), str(extractor)), "report": o._file_digest(str(report))}))
    assert o.report_cache_current(str(report), str(odds), str(extractor))
    coef.write_text('{"features": ["first_game_out_pool"], "coef": [0.01]}')
    assert not o.report_cache_current(str(report), str(odds), str(extractor))
    coef.write_text('{"features": [], "coef": [], "note": NaN}')      # 壞檔：唔拋錯，只係唔同 inputs
    assert not o.report_cache_current(str(report), str(odds), str(extractor))


def test_new_base_switch_invalidates_report_cache(inputs, monkeypatch):
    odds, extractor, report, cache = inputs
    monkeypatch.setenv('WC_NBA_NEW_BASE', '0')
    cache.write_text(json.dumps({'inputs': o.report_inputs(str(odds), str(extractor)), 'report': o._file_digest(str(report))}))
    assert o.report_cache_current(str(report), str(odds), str(extractor))
    monkeypatch.setenv('WC_NBA_NEW_BASE', '1')
    assert not o.report_cache_current(str(report), str(odds), str(extractor))
    monkeypatch.setenv('WC_NBA_NEW_BASE', '0')
    assert o.report_cache_current(str(report), str(odds), str(extractor))


def test_new_base_model_failure_and_recovery_invalidate_report(inputs, monkeypatch):
    from nba_engine import new_base
    odds, extractor, report, cache = inputs
    extractor.write_text(json.dumps({**json.loads(extractor.read_bytes()), "new_base": {"status": "available", "features": {}}}))
    monkeypatch.setenv('WC_NBA_NEW_BASE', '1')
    monkeypatch.setattr(new_base, 'load_model', lambda: type('Model', (), {'model_id': 'available'})())
    cache.write_text(json.dumps({'inputs': o.report_inputs(str(odds), str(extractor)), 'report': o._file_digest(str(report))}))
    def unavailable():
        raise OSError('unavailable')
    monkeypatch.setattr(new_base, 'load_model', unavailable)
    assert not o.report_cache_current(str(report), str(odds), str(extractor))
    cache.write_text(json.dumps({'inputs': o.report_inputs(str(odds), str(extractor)), 'report': o._file_digest(str(report))}))
    assert o.report_cache_current(str(report), str(odds), str(extractor))
    monkeypatch.setattr(new_base, 'load_model', lambda: type('Model', (), {'model_id': 'available'})())
    assert not o.report_cache_current(str(report), str(odds), str(extractor))


@pytest.mark.parametrize("mode", ["0", "1"])
def test_optional_features_bind_only_enabled_reports(inputs, monkeypatch, mode):
    odds, extractor, report, cache = inputs
    monkeypatch.setenv("WC_NBA_NEW_BASE", mode)
    payload = json.loads(extractor.read_text())
    payload["new_base"] = {"status": "available"}
    extractor.write_text(json.dumps(payload))
    args = str(odds), str(extractor)
    cache.write_text(json.dumps({"inputs": o.report_inputs(*args), "report": o._file_digest(str(report))}))
    assert o.report_cache_current(str(report), *args)
    payload["new_base"] = {"status": "history_incomplete"}
    extractor.write_text(json.dumps(payload))
    assert o.report_cache_current(str(report), *args) is (mode == "0")
    payload["players"] = {"NEW": [{"name": "New input"}]}
    extractor.write_text(json.dumps(payload))
    assert not o.report_cache_current(str(report), *args)


@pytest.mark.parametrize("mode", ["0", "1"])
def test_unreadable_optional_manifest_and_absent_feature_block(inputs, monkeypatch, mode):
    monkeypatch.setenv("WC_NBA_NEW_BASE", mode)
    odds, extractor, _, _ = inputs
    args = str(odds), str(extractor)
    old = o.report_inputs(*args)
    (Path(o.ENGINE_DIR) / 'new_base_model.json').mkdir()  # 唔可以當檔讀
    assert o.report_inputs(*args) == old
    payload = json.loads(extractor.read_text())
    payload["new_base"] = {"status": "history_incomplete"}
    extractor.write_text(json.dumps(payload))
    assert (o.report_inputs(*args) == old) is (mode == "0")


@pytest.mark.parametrize("indent", [None, 2])
def test_optional_extractor_field_preserves_exact_original_bytes(tmp_path, indent):
    path = tmp_path / "package.json"
    legacy = {"meta": {"new_base": "nested field matters"}, "players": ["球員"]}
    def digest(value):
        path.write_text(json.dumps(value, indent=indent, ensure_ascii=False) + "\n")
        return o._legacy_extractor_digest(path)
    expected = digest(legacy)
    block = {"new_base": {"status": "error", "message": "x, }"}}
    assert digest({**block, **legacy}) == digest({**legacy, **block}) == expected
    assert digest({"meta": legacy["meta"], **block, "players": legacy["players"]}) == expected
    assert digest({"meta": {"new_base": "changed"}, "players": legacy["players"], **block}) != expected


def cache_fallback(inputs, block):
    odds, extractor, report, cache = inputs
    data = json.loads(extractor.read_text())
    data['meta'].update(season_phase='REGULAR', date=(datetime.now(timezone.utc) + timedelta(hours=1)).isoformat())
    data['new_base'] = block
    extractor.write_text(json.dumps(data))
    cache.write_text(json.dumps({'inputs': o.report_inputs(str(odds), str(extractor)),
                                 'report': o._file_digest(report)}))
    from nba_engine import new_base
    _, missing, reason, _ = new_base.game_probabilities(data)
    side = Path(str(report) + '.market_legs.json')
    payload = json.loads(side.read_text())
    payload.update(featured_official={'featured': []}, legs=[{'official_source': 'legacy',
                   'official_reason': next(iter(missing.values()), reason)}])
    side.write_text(json.dumps(payload))
    return side


@pytest.fixture
def local_model(monkeypatch):
    from nba_engine import new_base
    model = mock.Mock(model_id='test-model')
    monkeypatch.setattr(new_base, 'load_model', lambda: model)


def retry_game(inputs):
    odds = inputs[0]
    return o.process_single_game('MEM_CHI', str(odds), str(odds.parent), '2026-12-29')



@pytest.mark.parametrize("status", ["history_incomplete", "prior_unavailable:prior_file_missing"])
def test_retry_regenerates_fallback_report_then_reuses_recovered_game(inputs, local_model, monkeypatch, status):
    _, extractor, _, _ = inputs
    side = cache_fallback(inputs, {'status': status})
    if status.startswith('prior_unavailable:'):
        def missing():
            raise FileNotFoundError
        monkeypatch.setattr('nba_new_base_features.load_prior', missing)
        with mock.patch.object(o, 'run_script', return_value=True) as calls:
            assert retry_game(inputs)
            assert [c.args[0] for c in calls.call_args_list] == [o.VALIDATE_OUTPUT]
        monkeypatch.setattr('nba_new_base_features.load_prior', lambda: object())
    def run(script, *args, **kwargs):
        if script == o.NBA_EXTRACTOR:
            data = json.loads(extractor.read_text())
            data['new_base'] = {'status': 'available', 'features': {}}
            extractor.write_text(json.dumps(data))
        if script == o.GENERATE_REPORTS:
            assert json.loads(extractor.read_text())['new_base']['status'] == 'available'
            payload = json.loads(side.read_text())
            payload['legs'] = [{'official_source': 'new_base'}]
            side.write_text(json.dumps(payload))
        return True
    with mock.patch.object(o, 'run_script', side_effect=run) as calls:
        for _ in range(2):
            assert retry_game(inputs)
        scripts = [call.args[0] for call in calls.call_args_list]
        assert scripts.count(o.NBA_EXTRACTOR) == scripts.count(o.GENERATE_REPORTS) == 1


def test_intentional_non_m3_legacy_leg_is_cacheable(inputs, monkeypatch):
    odds, extractor, report, _ = inputs
    monkeypatch.setenv('WC_NBA_NEW_BASE', '1')
    side = Path(str(report) + '.market_legs.json')
    payload = json.loads(side.read_text())
    payload.update(featured_official={'featured': []}, legs=[
        {'official_source': 'new_base'}, {'official_source': 'legacy', 'official_reason': 'not_m3:m2'}])
    side.write_text(json.dumps(payload))
    assert o.report_cache_current(str(report), str(odds), str(extractor))


@pytest.mark.parametrize('trees_restored', [False, True])
def test_empty_model_directory_uses_verified_fallback_without_espn(inputs, tmp_path, monkeypatch, trees_restored):
    from nba_new_base_features import game_context
    monkeypatch.setenv('WC_NBA_NEW_BASE_DIR', str(tmp_path / 'absent'))
    block = game_context('2026-27', '12/28/2026', date(2026, 12, 29),
                         {'season': {'type': 2}, 'away': {'abbreviation': 'MEM', 'id': '29'},
                          'home': {'abbreviation': 'CHI', 'id': '4'}}, {})
    assert block['status'] == 'prior_unavailable:prior_file_missing'
    side = cache_fallback(inputs, block)
    assert json.loads(side.read_bytes())['legs'][0]['official_reason'] == 'package:' + block['status']
    if trees_restored:
        from nba_engine import new_base
        monkeypatch.setattr(new_base, 'load_model', lambda: SimpleNamespace(model_id='restored'))
    with mock.patch.object(o, 'run_script', side_effect=lambda script, *a, **kw: script == o.VALIDATE_OUTPUT) as run:
        for _ in range(2):
            assert retry_game(inputs)
        assert [call.args[0] for call in run.call_args_list] == [o.VALIDATE_OUTPUT] * 2


@pytest.mark.parametrize('status', ['history_incomplete', 'team_id_unknown', 'prior_season_mismatch', 'error'])
def test_failed_optional_refresh_keeps_verified_fallback(inputs, local_model, status):
    cache_fallback(inputs, {'status': status})
    with mock.patch.object(o, 'run_script', side_effect=lambda script, *a, **kw: script == o.VALIDATE_OUTPUT) as run:
        assert retry_game(inputs)
        assert [c.args[0] for c in run.call_args_list] == [o.NBA_EXTRACTOR, o.VALIDATE_OUTPUT]


@pytest.mark.parametrize('change', ['odds', 'report', 'quote', 'availability', 'tip', 'validator', 'partial_write'])
def test_failed_optional_refresh_still_enforces_publication_checks(inputs, local_model, monkeypatch, change):
    odds, extractor, report, _ = inputs
    cache_fallback(inputs, {'status': 'history_incomplete'})
    def run(script, *args, **kw):
        if script == o.NBA_EXTRACTOR:
            if change == 'odds':
                odds.write_text(odds.read_text() + ' ')
            if change == 'report':
                report.write_text(report.read_text() + ' ')
            if change == 'partial_write':
                extractor.write_text('{')
            if change == 'quote':
                monkeypatch.setattr(o, 'report_quotes_current', lambda *_: False)
            if change == 'availability':
                monkeypatch.setattr(o, 'availability_current', lambda *_: False)
            if change == 'tip':
                data = json.loads(extractor.read_text())
                tip = datetime.fromisoformat(data['meta']['date'])
                monkeypatch.setattr(o, 'datetime', SimpleNamespace(
                    datetime=mock.Mock(now=lambda tz: tip), timezone=timezone))
        return script == o.VALIDATE_OUTPUT and change != 'validator'
    with mock.patch.object(o, 'run_script', side_effect=run):
        assert not retry_game(inputs)


def test_persistent_player_gap_regenerates_once_and_recovers_from_changed_features(inputs, local_model):
    block = {'status': 'available', 'features': {}, 'missing': {'CHI': {'1': 'history_lt5'}}}
    side = cache_fallback(inputs, block)
    _, extractor, _, _ = inputs
    def run(script, *args, **kw):
        assert script != o.NBA_EXTRACTOR
        if script == o.GENERATE_REPORTS and not json.loads(extractor.read_bytes())['new_base']['missing']:
            payload = json.loads(side.read_bytes())
            payload['legs'] = [{'official_source': 'new_base'}]
            side.write_text(json.dumps(payload))
        return True
    with mock.patch.object(o, 'run_script', side_effect=run) as calls:
        assert retry_game(inputs) and retry_game(inputs)
        assert [c.args[0] for c in calls.call_args_list].count(o.GENERATE_REPORTS) == 1
        data = json.loads(extractor.read_text())
        data['new_base'].update(missing={}, features={'CHI': {'1': {'minutes': 32}}})
        extractor.write_text(json.dumps(data))
        assert retry_game(inputs) and retry_game(inputs)
        assert [c.args[0] for c in calls.call_args_list].count(o.GENERATE_REPORTS) == 2


def test_cached_model_failure_recovers_locally_when_trees_return(inputs, monkeypatch, tmp_path):
    from nba_engine import new_base
    monkeypatch.setenv('WC_NBA_NEW_BASE_DIR', str(tmp_path / 'absent'))
    side = cache_fallback(inputs, {'status': 'available', 'features': {}})
    payload = json.loads(side.read_text())
    assert payload['legs'][0]['official_reason'] == 'model_unavailable:file_missing'
    def run(script, *args, **kwargs):
        assert script != o.NBA_EXTRACTOR
        if script == o.GENERATE_REPORTS:
            payload['legs'] = [{'official_source': 'new_base'}]
            side.write_text(json.dumps(payload))
        return True
    with mock.patch.object(o, 'run_script', side_effect=run) as calls:
        assert retry_game(inputs)
        assert [c.args[0] for c in calls.call_args_list] == [o.VALIDATE_OUTPUT]
        monkeypatch.setattr(new_base, 'load_model', lambda: SimpleNamespace(model_id='restored'))
        assert retry_game(inputs) and retry_game(inputs)
        assert [c.args[0] for c in calls.call_args_list].count(o.GENERATE_REPORTS) == 1


@pytest.mark.parametrize("block,current", [
    (None, False), ({"status": "error"}, False), ({"status": "history_incomplete"}, False),
    ({"status": "prior_unavailable:prior_file_missing"}, False),
    ({"status": "unsupported_season_type:5"}, True),
    ({"status": "unsupported_season_type:2"}, False),
    ({"status": "unsupported_season_type:0"}, False),
    ({"status": "available", "features": {"MEM": []}}, False),
    ({"status": "available", "features": {"MEM": {}}, "missing": {"MEM": {}}}, True),
])
def test_regular_cache_recovers_only_while_new_base_enabled(inputs, monkeypatch, block, current):
    _, extractor, *_ = inputs
    package = json.loads(extractor.read_text())
    package["meta"]["season_phase"] = "REGULAR_SEASON"
    if block is not None:
        package["new_base"] = block
    extractor.write_text(json.dumps(package))
    monkeypatch.setenv("WC_NBA_NEW_BASE", "0")
    assert o.extractor_cache_current(str(extractor))
    monkeypatch.setenv("WC_NBA_NEW_BASE", "1")
    assert o.extractor_cache_current(str(extractor)) is current


def test_same_timestamp_tree_replacement_and_repair(inputs, tmp_path, monkeypatch):
    import hashlib
    import os
    from types import SimpleNamespace
    from nba_engine import new_base

    odds, extractor, report, cache = inputs
    extractor.write_text(json.dumps({**json.loads(extractor.read_bytes()), "new_base": {"status": "available", "features": {}}}))
    tree = tmp_path / "trees"
    tree.write_bytes(b"good")
    clock = tree.stat().st_mtime_ns
    manifest = tmp_path / "model.json"
    manifest.write_text(json.dumps({"trees": {"file": tree.name, "sha256": hashlib.sha256(b"good").hexdigest()}}))
    monkeypatch.setenv(new_base.DIR_ENV, str(tmp_path))
    monkeypatch.setenv(new_base.ENV, "1")
    monkeypatch.setattr(new_base, "MANIFEST", manifest)
    monkeypatch.setattr(new_base, "Model", lambda path, sha: SimpleNamespace(model_id=sha))
    def bind():
        cache.write_text(json.dumps({"inputs": o.report_inputs(str(odds), str(extractor)), "report": o._file_digest(report)}))
    def valid():
        return o.report_cache_current(str(report), str(odds), str(extractor))
    def replace(data):
        other = tmp_path / "replacement"
        other.write_bytes(data)
        os.utime(other, ns=(clock, clock))
        other.replace(tree)
    bind()
    replace(b"oops")
    assert not valid()
    bind()
    assert valid()
    replace(b"good")
    assert not valid()
    bind()
    assert valid()


def test_supplemental_retry_is_bounded_across_warmup_production_catchup_and_tip(tmp_path, monkeypatch):
    from nba_schedule import SYDNEY
    path = str(tmp_path / "game.json")
    tip = datetime(2026, 12, 29, 11, tzinfo=SYDNEY)
    run = mock.Mock(return_value=False)
    monkeypatch.setattr(o, "run_script", run)
    for hour, minute in [(19, 0), (20, 59), (21, 0), (21, 44), (21, 45), (21, 46)]:
        o._retry_new_base(path, "MEM_CHI", "2026-12-29", tip, now=tip.replace(day=28,hour=hour,minute=minute))
    assert run.call_count == 3
    assert all(c.kwargs["timeout"] == o.NEW_BASE_TIMEOUT for c in run.call_args_list)
    for hour, minute in [(6, 29), (6, 30), (6, 31), (8, 29), (8, 30), (10, 0)]:
        o._retry_new_base(path, "MEM_CHI", "2026-12-29", tip, now=tip.replace(hour=hour, minute=minute))
    assert run.call_count == 6
    for at in [tip, tip + timedelta(seconds=1)]:
        o._retry_new_base(path + ".untouched", "MEM_CHI", "2026-12-29", tip, now=at)
    assert run.call_count == 6


@pytest.mark.parametrize("recovers", [False, True])
def test_recoverable_cache_at_entry_point_still_publishes_and_reuses(inputs, local_model, monkeypatch, recovers):
    odds, extractor, report, _ = inputs
    tip = datetime.now(timezone.utc) + timedelta(hours=8)
    payload = json.loads(extractor.read_text())
    payload["meta"].update(season_phase="REGULAR_SEASON", date=tip.isoformat())
    payload["new_base"] = {"status":"history_incomplete"}
    extractor.write_text(json.dumps(payload))
    calls = []
    def run(script, args, **kw):
        calls.append((script,args))
        if script == o.NBA_EXTRACTOR:
            assert "--refresh-new-base" in args
            if recovers:
                payload["new_base"] = {"status":"available", "features":{}, "missing":{}}
                extractor.write_text(json.dumps(payload))
            return recovers
        if script == o.GENERATE_REPORTS:
            write_report(report, payload["new_base"]["status"] + "x" * 6000)
        return True
    monkeypatch.setattr(o, "run_script", run)
    for _ in range(2):
        assert o.process_single_game("MEM_CHI", str(odds), str(odds.parent), tip.date().isoformat())
    assert [s for s, _ in calls].count(o.NBA_EXTRACTOR) == 1
    assert [s for s, _ in calls].count(o.GENERATE_REPORTS) == 1
    assert report.read_text().startswith("available" if recovers else "history_incomplete")


@pytest.mark.parametrize("bad", [None, "game_id", "away", "history_date_to", "started", "changed"])
def test_feature_only_refresh_checks_game_identity_cutoff_and_concurrent_edits(inputs, monkeypatch, bad):
    from nba_data_extractor.scripts import nba_extractor as x
    odds, extractor, *_ = inputs
    tip = datetime.now(timezone.utc) + timedelta(days=-1 if bad == "started" else 1)
    stamp = tip.isoformat()
    meta = {"date": stamp, "game_id": "7", "history_date_to": x.history_date_to(stamp),
            "roster_season": x.nba_season_for_date(stamp), "away": {"abbr": "MEM"}, "home": {"abbr": "CHI"}}
    game = {"game_id": "7", "date": stamp, "away": {"abbreviation":"MEM"}, "home": {"abbreviation":"CHI"}}
    if bad == "away":
        game["away"]["abbreviation"] = "BOS"
    elif bad in ("game_id", "history_date_to"):
        meta[bad] = "wrong"
    package = {"meta": meta, "players": {}, "injuries": {}, "new_base": {"status":"error"}}
    extractor.write_text(json.dumps(package))
    block = {"status":"available", "features":{}, "missing":{}}
    def calculate(*args):
        if bad == "changed":
            extractor.write_text(json.dumps({**package, "injuries":{"MEM":{"P":"Out"}}}))
        return block
    monkeypatch.setattr('nba_new_base_features.game_context', calculate)
    monkeypatch.setattr(x, 'availability_current', lambda *args, **kw: True)
    if bad:
        with pytest.raises(ValueError):
            x._refresh_new_base(str(extractor), game)
        actual = json.loads(extractor.read_text())
        assert actual['new_base'] == {"status":"error"}
        if bad == "changed":
            assert actual['injuries'] == {"MEM":{"P":"Out"}}
    else:
        x._refresh_new_base(str(extractor), game)
        assert json.loads(extractor.read_text()) == dict(package, new_base=block)


def test_availability_refresh_cannot_overwrite_a_concurrent_feature_repair(tmp_path, monkeypatch):
    from nba_data_extractor.scripts import nba_extractor as x
    path = tmp_path / "game.json"
    package = {"meta": {"date": (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()}}
    path.write_text(json.dumps(package))
    repaired = dict(package, new_base={"status":"available", "features":{}})
    def refresh(payload, **kw):
        path.write_text(json.dumps(repaired))
        return dict(payload, injuries={})
    monkeypatch.setattr(x, 'refresh_availability', refresh)
    monkeypatch.setattr(x, 'availability_current', lambda *a, **kw: True)
    monkeypatch.setattr(sys, 'argv', ['extractor','--refresh-availability',str(path)])
    with pytest.raises((ValueError, SystemExit, x.AvailabilityUnavailable)):
        x.main()
    assert json.loads(path.read_bytes()) == repaired


def test_cold_cache_slow_optional_source_still_completes_and_retry_is_bounded(inputs, local_model, monkeypatch):
    odds, extractor, report, _ = inputs
    package = json.loads(extractor.read_text())
    tip = datetime.now(timezone.utc) + timedelta(hours=8)
    package['meta'].update(season_phase='REGULAR_SEASON', date=tip.isoformat())
    extractor.unlink()
    calls = []
    def run(script, args, **kw):
        if script == o.NBA_EXTRACTOR:
            calls.append(args)
            if '--refresh-new-base' in args:
                assert kw['timeout'] == o.NEW_BASE_TIMEOUT
                return False  # 模擬補算超時
            if '--defer-new-base' not in args:
                return False  # 慢來源連累整個抽取程序
            extractor.write_text(json.dumps(package))
        if script == o.GENERATE_REPORTS:
            write_report(report, 'verified legacy report\n' + 'x' * 6000)
        return True
    monkeypatch.setenv('WC_NBA_NEW_BASE', '1')
    monkeypatch.setattr(o, 'run_script', run)
    for _ in range(2):
        assert o.process_single_game('MEM_CHI', str(odds), str(odds.parent), tip.date().isoformat())
    assert len(calls) == 2


@pytest.mark.parametrize("requested,matched", [("GS@NY", True), ("CLE_NYK", False)])
def test_supplemental_cli_only_uses_requested_official_game(tmp_path, monkeypatch, requested, matched):
    from nba_data_extractor.scripts import nba_extractor as x
    game = {"tag": "GSW_NYK", "date": "2026-12-29T01:00:00Z", "name": "GSW @ NYK"}
    monkeypatch.setattr(x, "fetch_espn_scoreboard", lambda _: [game])
    monkeypatch.setattr(x, "parse_espn_events", lambda rows: rows)
    observed = []
    monkeypatch.setattr(x, "_refresh_new_base", lambda path, found: observed.append(found))
    monkeypatch.setattr(sys, "argv", ["extractor", "--date", "20261229", "--game", requested,
                                       "--refresh-new-base", str(tmp_path / "game.json")])
    if matched:
        x.main()
        assert observed == [game]
    else:
        with pytest.raises((SystemExit, ValueError)):
            x.main()
        assert observed == []

@pytest.mark.parametrize("cached", [True, False])
def test_tip_crossed_during_report_validation_stops_pregame(inputs, monkeypatch, cached):
    odds, extractor, report, receipt = inputs
    tip = datetime.now(timezone.utc) + timedelta(minutes=1)
    package = json.loads(extractor.read_bytes())
    package['meta']['date'] = tip.isoformat()
    extractor.write_text(json.dumps(package))
    if cached:
        receipt.write_text(json.dumps({'inputs': o.report_inputs(str(odds), str(extractor)), 'report': o._file_digest(report)}))
    def run(script, *args, **kwargs):
        if script == o.VALIDATE_OUTPUT:
            monkeypatch.setattr(o, 'datetime', SimpleNamespace(datetime=mock.Mock(now=lambda tz: tip), timezone=timezone))
        return True
    monkeypatch.setattr(o, 'run_script', run)
    assert not retry_game(inputs)


@pytest.mark.parametrize("bad_tip", [None, "2026-12-29T11:00", "invalid"])
def test_recoverable_package_requires_a_verified_tip(inputs, local_model, monkeypatch, bad_tip):
    cache_fallback(inputs, {'status': 'history_incomplete'})
    package = json.loads(inputs[1].read_bytes())
    package['meta']['date'] = bad_tip
    inputs[1].write_text(json.dumps(package))
    run = mock.Mock(return_value=True)
    monkeypatch.setattr(o, 'run_script', run)
    assert not retry_game(inputs)
    run.assert_not_called()
