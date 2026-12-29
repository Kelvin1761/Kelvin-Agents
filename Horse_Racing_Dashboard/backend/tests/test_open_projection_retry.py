"""Legacy snapshot upgrades must not couple the rank gap to daily fit readiness."""
from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

for directory in (Path(__file__).resolve().parents[2], Path(__file__).resolve().parents[1]):
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))

import generate_static as generator
from services import ticket_display, model_prob_display

REAL_AU_FIT = ticket_display.au_fit      # `board` 會換走佢


def test_fresh_ticket_ignores_old_withdrawal(board):
    from services.featured_picks import _attach_race
    data, old, start = board
    old['ticket_preview'] = {'unavailable': True, 'notice': 'scratch_unknown'}
    fresh = deepcopy(data['races']['2026-12-20|Bunbury'])
    race = fresh['races_by_analyst']['Kelvin'][0]
    ticket = {'pools': {'Q': {'rows': [{'numbers': [1, 2]}]}}}
    race['ticket_preview'] = ticket
    generator._carry_prestart_featured(data, '2026-12-20|Bunbury', fresh)
    _attach_race(race, None, 'au', set(), start - 1)
    assert race['ticket_preview'] == ticket


def test_snapshot_keeps_original_ticket_and_verified_list(board):
    from services.featured_picks import _attach_race
    data, race, start = board
    ticket = {'pools': {'Q': {'rows': [{'numbers': [1, 2]}]}}}
    race['ticket_preview'] = ticket
    shown = deepcopy(data)
    rendered = shown['races']['2026-12-20|Bunbury']['races_by_analyst']['Kelvin'][0]
    _attach_race(rendered, None, 'au', {1}, start - 1)
    generator._carry_featured_back(data, shown)
    saved = json.loads(json.dumps(data))['races']['2026-12-20|Bunbury']['races_by_analyst']['Kelvin'][0]
    assert saved['ticket_preview'] == ticket
    assert saved['verified_scratchings'] == ['1']
    _attach_race(saved, None, 'au', set(), start)
    assert saved['ticket_preview']['notice'] == 'scratched'


@pytest.fixture
def board(monkeypatch, tmp_path):
    day = "2026-12-20"
    t = datetime(2026, 12, 20, 6, tzinfo=timezone.utc).timestamp()
    meta = {"date": day, "venue": "Bunbury", "region": "au"}
    meeting = SimpleNamespace(folder_paths={"Kelvin": str(tmp_path)}, venue="Bunbury",
                              date=day, region=SimpleNamespace(value="au"))
    horses = [{"horse_number": i, "horse_name": f"Horse {i}", "rank": i, "ability_score": 100 - 7*i}
              for i in range(1, 5)]
    race = {"race_number": 1, "start_time": t, "horses": horses, "au_exotic_shadow": {"Q": [{"price": 99}]}}
    data = {"meetings": [meta], "races": {f"{day}|Bunbury": {
        "meeting": meta, "races_by_analyst": {"Kelvin": [race]}}}}
    monkeypatch.setattr(generator, "discover_meetings", lambda: [meeting])
    monkeypatch.setattr(generator, "_read_race_start_times", lambda m: ({"1": t}, set()))
    monkeypatch.setattr(generator, "_read_race_watch", lambda m: {})
    monkeypatch.setattr(ticket_display, "_mp", lambda: SimpleNamespace(model_id=lambda _: "m"))
    monkeypatch.setattr(model_prob_display, "race_probabilities", lambda *a, **k: {
        i: {"win": .25, "top3": .75, "place": .5, "field_n": 4, "model_id": "m",
            "fit_until": "2026-12-19"} for i in range(1, 5)})
    def absent(*args):
        raise FileNotFoundError("not ready")
    monkeypatch.setattr(ticket_display, "au_fit", absent)
    return data, race, t


def test_rank_gap_survives_pending_fit_then_only_open_ticket_is_retried(board, monkeypatch):
    data, race, start = board
    generator._upgrade_open_projections(data, now=start - 90)
    assert race["ticket_preview"] == {"unavailable": True, "notice": "awaiting_fit"}
    assert race["leader_gap"]["gap"] == 7
    assert race["horses"][0]["model_probability"]["place"] == .5
    assert "au_exotic_shadow" not in race
    snapshot = deepcopy(data)
    fit = {"lambda2": .8, "lambda3": .7, "fit_until":"2026-12-19"}
    monkeypatch.setattr(ticket_display, "au_fit", lambda *a: fit)
    generator._upgrade_open_projections(data, now=start)
    assert data == snapshot
    generator._upgrade_open_projections(data, now=start - 45)
    assert set(race["ticket_preview"]["pools"]) == {"Q", "QP", "Trifecta"}
    assert race["leader_gap"]["gap"] == 7
    assert "au_exotic_shadow" not in race
    frozen = deepcopy(data)
    monkeypatch.setattr(generator, "discover_meetings", lambda: pytest.fail("must not refresh complete projections"))
    generator._upgrade_open_projections(data, now=start - 22)
    assert data == frozen


def test_start_drift_does_not_copy_the_gap(board, monkeypatch):
    data, race, start = board
    monkeypatch.setattr(generator, "_read_race_start_times", lambda m: ({"1": start + 60}, set()))
    generator._upgrade_open_projections(data, now=start - 1)
    assert "ticket_preview" not in race and "leader_gap" not in race
    assert "au_exotic_shadow" not in race


def test_read_only_daily_cache_checks_code_identity(tmp_path, monkeypatch):
    ticket_display._au_scripts()
    import au_exotic_probability as engine
    day = "2026-12-20"
    folder = tmp_path / "meeting"
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path))
    cache = tmp_path / "au_exotic_lambda" / f"{day}.json"
    cache.parent.mkdir()
    monkeypatch.setattr(engine, "_cache_key", lambda d, root: (d, str(root), "active"))
    record = {"key":[day,str(tmp_path),"obsolete"], "status":"ok", "fit_until":"2026-12-19",
              "lambda2": .8, "lambda3": .7, "lambda4": .6}
    cache.write_text(json.dumps(record))
    with pytest.raises(ValueError, match="incompatible fit"):
        ticket_display.au_fit(folder, day)
    assert json.loads(cache.read_text()) == record
    record["key"][-1] = "active"
    cache.write_text(json.dumps(record))
    assert ticket_display.au_fit(folder, day) == record


def test_dashboard_fit_reuses_validated_reader(tmp_path, monkeypatch):
    ticket_display._au_scripts()
    import au_exotic_probability as engine
    day = '2026-12-20'; folder = tmp_path / 'meeting'
    monkeypatch.setenv('WONGCHOI_CONTROL_STATE_ROOT', str(tmp_path))
    monkeypatch.setattr(engine, '_cache_key', lambda d, root: (d, str(root), 'code'))
    cache = tmp_path / 'au_exotic_lambda' / f'{day}.json'; cache.parent.mkdir()
    record = {'key': [day, str(tmp_path), 'code'], 'status': 'ok', 'fit_until': '2026-12-19',
              'lambda2': .8, 'lambda3': .7, 'lambda4': .6}
    cache.write_text(json.dumps(record))
    assert ticket_display.au_fit(folder, day) == record
    for raw in (json.dumps({**record, 'lambda4': None}), json.dumps({**record, 'lambda2': float('nan')}),
                '{"status":"ok","status":"ok"}'):
        cache.write_text(raw)
        with pytest.raises(ValueError, match='incompatible fit'):
            ticket_display.au_fit(folder, day)
        assert cache.read_text() == raw


def hk_preview(race):
    """A complete preview isolates legacy method and race-binding failures."""
    return {"fixed": False,
            "start_at": datetime.fromtimestamp(race["start_time"], timezone.utc).isoformat(),
            "hk_field": [[h["horse_number"], h["horse_name"]] for h in race["horses"]],
            "hk_race": str(race["race_number"]),
            "pools": {"Q": {"rows": [{"numbers": [1, 2]}]},
                      "QP": {"rows": [{"numbers": [1, 3]}]},
                      "Trifecta": {"method": "roving_two"}}}


def test_only_legacy_hk_three_order_open_card_rebuilt(board, monkeypatch):
    data, race, t = board
    meta = data['meetings'][0]
    meta['venue'], meta['region'] = 'ShaTin', 'hkjc'
    entry = data["races"].pop("2026-12-20|Bunbury")
    data["races"]["2026-12-20|ShaTin"] = entry
    meeting = SimpleNamespace(date=meta['date'], venue='ShaTin', region=SimpleNamespace(value='hkjc'))
    monkeypatch.setattr(generator, 'discover_meetings', lambda: [meeting])
    hits = []
    def simulate(m, info, payload, **kwargs):
        r = payload["races_by_analyst"]["Kelvin"][0]
        hits.append(r["race_number"])
        assert "ticket_preview" not in r
        r["ticket_preview"] = hk_preview(r)
    monkeypatch.setattr(generator, '_attach_meeting_context', simulate)
    race["ticket_preview"] = hk_preview(race)
    race["ticket_preview"]["pools"]["Trifecta"] = {"banker": 1}
    original = deepcopy(race)
    generator._upgrade_open_projections(data, now=t)
    assert not hits and race == original
    generator._upgrade_open_projections(data, now=t-1)
    assert hits == [1] and race["horses"] == original["horses"]
    assert race["ticket_preview"]["pools"]["Trifecta"]["method"] == "roving_two"
    generator._upgrade_open_projections(data, now=t-.5)
    assert hits == [1]


@pytest.mark.parametrize('old_binding', [None, '2'])
def test_open_hk_swap_without_race_binding_retries(board, monkeypatch, old_binding):
    data, race, t = board
    meta = data['meetings'][0]
    meta['venue'], meta['region'] = 'ShaTin', 'hkjc'
    entry = data['races'].pop('2026-12-20|Bunbury')
    data['races']['2026-12-20|ShaTin'] = entry
    meeting = SimpleNamespace(date=meta['date'], venue='ShaTin', region=SimpleNamespace(value='hkjc'))
    monkeypatch.setattr(generator, 'discover_meetings', lambda: [meeting])
    calls = []
    def refresh(_meeting, _meta, payload, **kwargs):
        r = payload['races_by_analyst']['Kelvin'][0]
        calls.append(True)
        assert 'ticket_preview' not in r
        r['ticket_preview'] = hk_preview(r)
    monkeypatch.setattr(generator, '_attach_meeting_context', refresh)
    race['ticket_preview'] = hk_preview(race)
    del race['ticket_preview']['hk_race']
    if old_binding is not None:
        race['ticket_preview']['hk_race'] = old_binding
    generator._upgrade_open_projections(data, now=t-1)
    assert calls == [True] and race['ticket_preview']['hk_race'] == '1'
    generator._upgrade_open_projections(data, now=t-.5)
    assert calls == [True]


def test_australia_alias_gets_same_legacy_retry(board, monkeypatch):
    data, race, start = board
    data['meetings'][0]['region'] = 'australia'
    calls = []
    def refresh(_meeting, _meta, payload, **kwargs):
        calls.append(True)
        payload['races_by_analyst']['Kelvin'][0]['ticket_preview'] = {'pools': {'Q': {}}}
    monkeypatch.setattr(generator, '_attach_meeting_context', refresh)
    generator._upgrade_open_projections(data, now=start-1)
    assert calls == [True] and 'pools' in race['ticket_preview']


@pytest.mark.parametrize("change", ["name", "number", "rank", "score", "withdrawn", "removed", "reordered"])
def test_changed_field_cannot_carry_any_open_card_data(board, monkeypatch, change):
    data, race, start = board
    before = deepcopy(race["horses"])

    def refresh(_meeting, _meta, payload, **kwargs):
        r = payload["races_by_analyst"]["Kelvin"][0]
        horses = r["horses"]
        if change == "removed":
            horses.pop()
        elif change == "reordered":
            horses.reverse()
        else:
            key, value = {"name": ("horse_name","Replacement"), "number": ("horse_number",9),
                          "rank": ("rank",7), "score": ("ability_score", 70),
                          "withdrawn": ("withdrawn",True)}[change]
            horses[-1][key] = value
        r["ticket_preview"] = {"pools":{"Q":{"rows":[{}]}}}
        r["leader_gap"] = {"leader":1}
        r["au_exotic_shadow"] = {"Q":[{"price":9}]}

    monkeypatch.setattr(generator, "_attach_meeting_context", refresh)
    generator._upgrade_open_projections(data, now=start-1)
    assert race["horses"] == before
    assert not {"ticket_preview","leader_gap","au_exotic_shadow"} & race.keys()


def _saved(tmp_path, monkeypatch, day, code="active", **change):
    ticket_display._au_scripts()
    import au_exotic_probability as engine
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path))
    monkeypatch.setattr(engine, "_cache_key", lambda d, root: (d, str(root), "active"))
    cache = tmp_path / "au_exotic_lambda" / f"{day}.json"
    cache.parent.mkdir(exist_ok=True)
    record = {"key": [day, str(tmp_path), code], "status": "ok", "fit_until": "2026-12-15",
              "lambda2": .8, "lambda3": .7, "lambda4": .6, **change}
    cache.write_text(json.dumps(record))
    return record


def test_morning_borrows_the_latest_valid_calibration(tmp_path, monkeypatch):
    older = _saved(tmp_path, monkeypatch, "2026-12-17")
    _saved(tmp_path, monkeypatch, "2026-12-18", lambda2=None)                       # 壞咗
    _saved(tmp_path, monkeypatch, "2026-12-19", key=["2026-12-19", "/other", "active"])  # 另一個資料根
    before = sorted((tmp_path / "au_exotic_lambda").iterdir())
    assert ticket_display.au_fit(tmp_path / "meeting", "2026-12-20") == {**older, "borrowed_day": "2026-12-17"}
    assert sorted((tmp_path / "au_exotic_lambda").iterdir()) == before              # 只讀，唔寫檔
    with pytest.raises(ValueError, match="incompatible fit"):
        ticket_display.au_fit(tmp_path / "meeting", "2026-12-22")                   # 超過四日


def test_calibration_from_other_code_is_never_borrowed(tmp_path, monkeypatch):
    older = _saved(tmp_path, monkeypatch, "2026-12-17")
    _saved(tmp_path, monkeypatch, "2026-12-19", code="old-code")
    assert ticket_display.au_fit(tmp_path / "meeting", "2026-12-20")["borrowed_day"] == "2026-12-17" and older
    _saved(tmp_path, monkeypatch, "2026-12-17", code="old-code")
    with pytest.raises(ValueError, match="incompatible fit"):
        ticket_display.au_fit(tmp_path / "meeting", "2026-12-20")


def test_failed_calibration_is_said_out_loud_not_hidden_by_an_old_one(tmp_path, monkeypatch, board):
    au_fit = REAL_AU_FIT
    _saved(tmp_path, monkeypatch, "2026-12-19")
    _saved(tmp_path, monkeypatch, "2026-12-20", status="not_converged")
    with pytest.raises(ValueError, match="did not converge"):
        au_fit(tmp_path / "meeting", "2026-12-20")
    _saved(tmp_path, monkeypatch, "2026-12-20", status="not_converged", code="old-code")   # 舊 code 嘅失敗唔關今日事
    assert au_fit(tmp_path / "meeting", "2026-12-20")["borrowed_day"] == "2026-12-19"
    data, race, start = board
    _saved(tmp_path, monkeypatch, "2026-12-20", status="not_converged")
    monkeypatch.setattr(ticket_display, "au_fit", lambda *a: au_fit(tmp_path / "meeting", "2026-12-20"))
    generator._upgrade_open_projections(data, now=start - 90)
    assert race["ticket_preview"] == {"unavailable": True, "notice": "not_converged"}


def test_todays_calibration_always_wins(tmp_path, monkeypatch):
    _saved(tmp_path, monkeypatch, "2026-12-19")
    today = _saved(tmp_path, monkeypatch, "2026-12-20", key=["2026-12-20", str(tmp_path), "active"])
    assert ticket_display.au_fit(tmp_path / "meeting", "2026-12-20") == today


def test_borrowed_ticket_is_labelled_then_replaced(board, monkeypatch):
    data, race, start = board
    fit = {"lambda2": .8, "lambda3": .7, "fit_until": "2026-12-18"}
    monkeypatch.setattr(ticket_display, "au_fit", lambda *a: {**fit, "borrowed_day": "2026-12-19"})
    generator._upgrade_open_projections(data, now=start - 90)
    assert race["ticket_preview"]["borrowed_fit_day"] == "2026-12-19"
    assert set(race["ticket_preview"]["pools"]) == {"Q", "QP", "Trifecta"}
    monkeypatch.setattr(ticket_display, "au_fit", lambda *a: fit)
    generator._upgrade_open_projections(data, now=start - 45)
    assert race["ticket_preview"]["pools"] and "borrowed_fit_day" not in race["ticket_preview"]


def test_old_withdrawal_does_not_replace_new_ticket(board):
    data, race, _ = board
    race['ticket_preview'] = {'unavailable': True, 'notice': 'scratched'}
    fresh = deepcopy(data['races']['2026-12-20|Bunbury'])
    candidate = {'pools': {'Q': {'rows': [{'numbers': [1, 2]}]}}}
    fresh_race = fresh['races_by_analyst']['Kelvin'][0]
    fresh_race['ticket_preview'] = candidate
    generator._carry_prestart_featured(data, '2026-12-20|Bunbury', fresh)
    assert fresh_race['ticket_preview'] == candidate


@pytest.mark.parametrize('failed', [False, True])
def test_snapshot_retry_rechecks_calibration_after_unknown_scratch(board, monkeypatch, failed):
    from services.featured_picks import _attach_race
    data, race, start = board
    fit = {'lambda2': .8, 'lambda3': .7, 'fit_until': '2026-12-18'}
    monkeypatch.setattr(ticket_display, 'au_fit', lambda *a: {**fit, 'borrowed_day': '2026-12-19'})
    generator._upgrade_open_projections(data, now=start - 90)
    shown = deepcopy(data)
    rendered = shown['races']['2026-12-20|Bunbury']['races_by_analyst']['Kelvin'][0]
    _attach_race(rendered, None, 'au', None, start - 80)
    assert rendered['ticket_preview']['notice'] == 'scratch_unknown'
    generator._carry_featured_back(data, shown)
    data = json.loads(json.dumps(data))
    race = data['races']['2026-12-20|Bunbury']['races_by_analyst']['Kelvin'][0]
    def latest(*args):
        if failed:
            raise ValueError('did not converge')
        return fit
    monkeypatch.setattr(ticket_display, 'au_fit', latest)
    generator._upgrade_open_projections(data, now=start - 60)
    _attach_race(race, None, 'au', set(), start - 50)
    if failed:
        assert race['ticket_preview'] == {'unavailable': True, 'notice': 'not_converged'}
    else:
        assert race['ticket_preview']['pools']
        assert 'borrowed_fit_day' not in race['ticket_preview']


def test_reparsed_card_carries_only_matching_prestart_scratch_list(board):
    data, old, start = board
    old['verified_scratchings'] = ['2']
    fresh = deepcopy(data['races']['2026-12-20|Bunbury'])
    race = fresh['races_by_analyst']['Kelvin'][0]
    race.pop('verified_scratchings')
    race['horses'][0]['ability_score'] += 1
    generator._carry_prestart_featured(data, '2026-12-20|Bunbury', fresh)
    assert race['verified_scratchings'] == ['2']
    race.pop('verified_scratchings')
    race['horses'][0]['horse_name'] = 'Replacement'
    generator._carry_prestart_featured(data, '2026-12-20|Bunbury', fresh)
    assert 'verified_scratchings' not in race


def test_unreadable_todays_calibration_does_not_borrow(tmp_path, monkeypatch):
    _saved(tmp_path, monkeypatch, '2026-12-19')
    _saved(tmp_path, monkeypatch, '2026-12-20')
    original = Path.read_text
    def read(path, *args, **kwargs):
        if path.name == '2026-12-20.json':
            raise PermissionError('denied')
        return original(path, *args, **kwargs)
    monkeypatch.setattr(Path, 'read_text', read)
    with pytest.raises(OSError):
        ticket_display.au_fit(tmp_path / 'meeting', '2026-12-20')


def test_corrupt_today_calibration_does_not_borrow(tmp_path, monkeypatch):
    _saved(tmp_path, monkeypatch, '2026-12-19')
    _saved(tmp_path, monkeypatch, '2026-12-20')
    (tmp_path / 'au_exotic_lambda' / '2026-12-20.json').write_text('{')
    with pytest.raises(ValueError):
        REAL_AU_FIT(tmp_path / 'meeting', '2026-12-20')


def test_full_rebuild_preserves_verified_ticket_through_missing_start(board):
    data, old, start = board
    from datetime import datetime, timezone
    ticket = {'start_at': datetime.fromtimestamp(start, timezone.utc).isoformat(), 'pools': {'Q': {'rows': [{'numbers': [1, 2]}]}}}
    old['ticket_preview'] = ticket
    old['verified_scratchings'] = ['3']
    fresh = deepcopy(data['races']['2026-12-20|Bunbury'])
    race = fresh['races_by_analyst']['Kelvin'][0]
    race.pop('start_time', None)
    race.pop('ticket_preview', None)
    race.pop('verified_scratchings', None)
    generator._carry_prestart_featured(data, '2026-12-20|Bunbury', fresh)
    generator._retain_published_au_races(data, '2026-12-20|Bunbury', fresh, {}, start - 60)
    race = fresh['races_by_analyst']['Kelvin'][0]
    assert race['ticket_preview'] == ticket
    assert race['verified_scratchings'] == ['3']


@pytest.mark.parametrize('damage', [{'lambda2': None}, {'fit_until': '2026-12-20'}, {'status': 'unknown'},
                                    {'key': None}, {'code': 'old-code', 'lambda2': None}])
def test_invalid_today_never_displays_an_older_fit(tmp_path, monkeypatch, board, damage):
    _saved(tmp_path, monkeypatch, '2026-12-19')
    _saved(tmp_path, monkeypatch, '2026-12-20', **damage)
    data, race, start = board
    monkeypatch.setattr(ticket_display, 'au_fit', lambda folder, day: REAL_AU_FIT(tmp_path / 'meeting', day))
    for _ in range(2):
        generator._upgrade_open_projections(data, now=start - 60)
        assert race['ticket_preview'] == {'unavailable': True, 'notice': 'fit_unreadable'}
    _saved(tmp_path, monkeypatch, '2026-12-20')
    generator._upgrade_open_projections(data, now=start - 1)
    assert race['ticket_preview']['pools'] and 'borrowed_fit_day' not in race['ticket_preview']


def test_snapshot_retry_uses_published_start_when_timetable_disappears(board, monkeypatch):
    data, race, start = board
    fit = {'lambda2': .8, 'lambda3': .7, 'fit_until': '2026-12-18'}
    monkeypatch.setattr(ticket_display, 'au_fit', lambda *args: {**fit, 'borrowed_day': '2026-12-19'})
    generator._upgrade_open_projections(data, now=start - 60)
    monkeypatch.setattr(generator, '_read_race_start_times', lambda _: ({}, set()))
    monkeypatch.setattr(ticket_display, 'au_fit', lambda *args: fit)
    for now in (start - 1, start):
        generator._upgrade_open_projections(data, now=now)
        assert race['ticket_preview']['pools'] and 'borrowed_fit_day' not in race['ticket_preview']
        assert race['start_time'] == start


@pytest.mark.parametrize('preview', [None, {'unavailable': True}, 'missing'])
def test_missing_start_without_a_published_time_explains_unavailability(board, monkeypatch, preview):
    data, race, _ = board
    race.pop('start_time')
    race['ticket_preview'] = preview
    monkeypatch.setattr(generator, '_read_race_start_times', lambda _: ({}, set()))
    generator._upgrade_open_projections(data)
    assert race['ticket_preview'] == {'unavailable': True, 'notice': 'missing_start'}


def test_hk_retry_distinguishes_missing_seal_from_corrupt_same_day_seal(tmp_path, monkeypatch):
    day = '2026-12-20'
    folder = tmp_path / (day + '_ShaTin')
    folder.mkdir()
    meeting = SimpleNamespace(folder_paths={'K': folder})
    race = {'race_number': 1, 'horses': [{'horse_number': 1, 'horse_name': 'A'}],
            'start_time': datetime(2026, 12, 20, 6, tzinfo=timezone.utc).timestamp()}
    races = {'races_by_analyst': {'K': [race]}}
    meta = {'region': 'hkjc', 'venue': 'ShaTin', 'date': day}
    monkeypatch.setattr(generator, '_read_race_start_times', lambda _: ({}, set()))
    monkeypatch.setattr(generator, '_read_race_watch', lambda _: {})
    monkeypatch.setattr(ticket_display, '_mp', lambda: SimpleNamespace(model_id=lambda _: 'm', WARMUP_DAYS=20))
    reads = []
    monkeypatch.setattr(ticket_display, 'load_params', lambda region: reads.append(region) or {})
    original = race['start_time']
    generator._attach_meeting_context(meeting, meta, races, snapshot_retry=True)
    assert reads == ['hkjc'] and race['start_time'] == original
    seal = folder / 'HKJC_Exotic_Shadow.json'
    for raw in ('{', json.dumps({'schema_version': 1, 'meeting': folder.name,
                                 'prediction': {'races': {}}, 'prediction_sha256': 'broken'})):
        seal.write_text(raw)
        generator._attach_meeting_context(meeting, meta, races, snapshot_retry=True)
        assert reads == ['hkjc'] and race['start_time'] == original
        assert race['ticket_preview'] == {'unavailable': True, 'notice': 'seal_unreadable'}
    seal.unlink()
    seal.mkdir()
    generator._attach_meeting_context(meeting, meta, races, snapshot_retry=True)
    assert reads == ['hkjc']
    assert race['ticket_preview']['notice'] == 'seal_unreadable'


def test_hk_ticket_without_a_sealed_start_cannot_keep_old_pools(board):
    data, race, _ = board
    data['meetings'][0]['region'] = 'hkjc'
    race.pop('start_time')
    race['ticket_preview'] = {'pools': {'Q': {'rows': [{}]}}}
    for _ in range(2):
        generator._upgrade_open_projections(data)
        assert race['ticket_preview'] == {'unavailable': True, 'notice': 'missing_start'}


def test_hk_retry_uses_only_snapshot_named_and_bound_by_meeting_seal(tmp_path, monkeypatch):
    import hashlib
    from services import hkjc_exotic_display
    day = '2026-12-20'
    folder = tmp_path / (day + '_ShaTin')
    snapshot = folder / 'Prediction_Snapshots' / 'first'
    snapshot.mkdir(parents=True)
    created = day + 'T02:00:00Z'
    start = day + 'T06:00:00Z'
    stamp = datetime.fromisoformat(start.replace('Z', '+00:00')).timestamp()
    meta = {'region': 'hkjc', 'date': day, 'venue': 'ShaTin'}
    meeting = SimpleNamespace(folder_paths={'K': folder}, region=generator.Region.HKJC)
    race = {'race_number': 1, 'start_time': stamp, 'horses': [{'horse_number': 1, 'horse_name': 'A'}]}
    data = {'races_by_analyst': {'K': [race]}}
    entries = []
    for name, doc in [('Race_1_Logic.json', {'horses': {}}),
                      ('Race_Start_Times.sealed.json', {'decision_at': created, 'missing': [], 'races': {'1': start}})]:
        raw = json.dumps(doc).encode()
        (snapshot / name).write_bytes(raw)
        entries.append({'name': name, 'sha256': hashlib.sha256(raw).hexdigest()})
    raw = json.dumps({'immutable_prediction_snapshot': True, 'created_at': created, 'files': entries}).encode()
    (snapshot / 'manifest.json').write_bytes(raw)
    params = {'model_id': 'm', 'status': 'ok', 'fit_until': '2026-12-19',
              'beta_win': .5, 'alpha': 1., 'a': 0., 'gamma': 1., 'n_days': 21}
    seal = {'meeting': folder.name, 'prediction_snapshot': str(snapshot),
            'prediction_manifest_sha256': hashlib.sha256(raw).hexdigest(),
            'params': params, 'fit': {'model_id': 'm', 'fit_until': '2026-12-19', 'lambda2': .8, 'lambda3': .7}}
    monkeypatch.setattr(hkjc_exotic_display, 'attach_exotic', lambda *_: seal)
    monkeypatch.setattr(ticket_display, '_mp', lambda: SimpleNamespace(model_id=lambda _: 'm', WARMUP_DAYS=20))
    monkeypatch.setattr(ticket_display, 'load_params', lambda _: params)
    def project(race, field, snap, day, at, params, fit):
        assert snap[0] == snapshot and at.timestamp() == stamp
        return {}, []
    monkeypatch.setattr(ticket_display, '_hk_dist', project)
    monkeypatch.setattr(ticket_display, '_attach_prices', lambda *a, **kw: {'pools': {'Q': {}}})
    for _ in range(2):
        generator._attach_meeting_context(meeting, meta, data, snapshot_retry=True)
        assert race['ticket_preview'].get('pools')
    # A snapshot from the failed retry can itself have lost the clock.
    # Recover it only before post, using the bound timetable for this race.
    meeting.date, meeting.venue = day, 'ShaTin'
    monkeypatch.setattr(generator, 'discover_meetings', lambda: [meeting])
    board = {'meetings': [meta], 'races': {day + '|ShaTin': {'meeting': meta, **data}}}
    race.pop('start_time')
    generator._upgrade_open_projections(board, now=stamp)
    assert race['ticket_preview'] == {'unavailable': True, 'notice': 'missing_start'}
    for _ in range(2):
        generator._upgrade_open_projections(board, now=stamp - 1)
        assert race.get('start_time') == stamp and race['ticket_preview'].get('pools')
    (snapshot / 'Race_Start_Times.sealed.json').write_text('{}')
    generator._attach_meeting_context(meeting, meta, data, snapshot_retry=True)
    assert race['ticket_preview']['unavailable']
