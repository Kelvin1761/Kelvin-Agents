import importlib.util
import sys
from pathlib import Path

import pytest

scripts = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(scripts))
spec = importlib.util.spec_from_file_location("leader_paper", scripts / "leader_paper.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


def example(platform="au"):
    return {
        "key": platform + ":2026-12-19:venue:1",
        "platform": platform,
        "start": "2026-12-19T10:00:00+11:00",
        "score_at": "2026-12-19T09:00:00+11:00",
        "published_at": "2026-12-19T09:05:00+11:00",
        "quote_at": "2026-12-19T09:10:00+11:00",
        "price": 3.0,
        "leader": "1",
        "second": "2",
        "leader_score": 80,
        "second_score": 75,
        "runners": [{"no": "1", "name": "A"}, {"no": "2", "name": "B"}],
        "source_sha256": "a" * 64,
    }


def test_idempotence_settlement_and_immutable_conflict(tmp_path):
    path = tmp_path / "ledger.jsonl"
    c = example()
    assert m._prototype_seal(path, c, "2026-12-19T09:30:00+11:00")
    assert not m._prototype_seal(path, c, "2026-12-19T09:31:00+11:00")
    r = {
        "result_at": "2026-12-19T10:10:00+11:00",
        "source_sha256": "b" * 64,
        "runners": c["runners"],
        "winner": "1",
        "status": "final",
    }
    assert m._prototype_settle(path, c["key"], r)
    assert not m._prototype_settle(path, c["key"], r)
    assert m.report(path)["roi"] == 2
    with pytest.raises(ValueError):
        m._prototype_settle(path, c["key"], {**r, "winner": "2"})


def test_no_backfill_no_future_price_or_replacement(tmp_path):
    path = tmp_path / "ledger.jsonl"
    c = example()
    with pytest.raises(ValueError):
        m._prototype_seal(path, c, "2026-12-19T10:00:00+11:00")
    with pytest.raises(ValueError):
        m._prototype_seal(path, {**c, "quote_at": "2026-12-19T09:50:00+11:00"}, "2026-12-19T09:30:00+11:00")
    m._prototype_seal(path, c, "2026-12-19T09:30:00+11:00")
    r = {
        "result_at": "2026-12-19T10:10:00+11:00",
        "source_sha256": "b" * 64,
        "runners": [{"no": "1", "name": "Imposter"}, {"no": "2", "name": "B"}],
        "winner": "1",
        "status": "final",
    }
    with pytest.raises(ValueError):
        m._prototype_settle(path, c["key"], r)
    assert m.report(path)["pending"] == 1


def test_checksum_detects_modification(tmp_path):
    path = tmp_path / "ledger.jsonl"
    m._prototype_seal(path, example(), "2026-12-19T09:30:00+11:00")
    path.write_text(path.read_text().replace('"leader_score": 80', '"leader_score": 81'))
    with pytest.raises(ValueError):
        m.report(path)


def test_generic_unverified_entry_points_are_absent():
    assert not hasattr(m, 'seal')
    assert not hasattr(m, 'settle')


def test_hkjc_live_manifest_and_verified_dividend(tmp_path):
    import hashlib
    import json
    from datetime import datetime, timedelta, timezone
    from zoneinfo import ZoneInfo

    now = datetime.now(timezone.utc)
    start = (now + timedelta(hours=1)).astimezone(ZoneInfo("Asia/Hong_Kong"))
    created = (now - timedelta(minutes=20)).isoformat()
    meeting = tmp_path / f"{start.date()}_ShaTin"
    snap = meeting / "Prediction_Snapshots" / "one"
    snap.mkdir(parents=True)
    horses = {
        str(i): {"horse_name": f"Horse{i}", "python_auto": {"rank": i, "ability_score": 100 if i == 1 else 85 - i}} for i in range(1, 5)
    }
    files = {
        "Race_Start_Times.sealed.json": {"decision_at": created, "missing": [], "races": {"1": start.isoformat()}},
        "Race_1_Logic.json": {"horses": horses},
    }
    entries = []
    for name, value in files.items():
        raw = json.dumps(value).encode()
        (snap / name).write_bytes(raw)
        entries.append({"name": name, "sha256": hashlib.sha256(raw).hexdigest()})
    manifest = json.dumps({"immutable_prediction_snapshot": True, "created_at": created, "files": entries}).encode()
    (snap / "manifest.json").write_bytes(manifest)
    digest = hashlib.sha256(manifest).hexdigest()
    ledger = tmp_path / "paper.jsonl"
    assert m.seal_hkjc(ledger, meeting, 1, digest, "1")
    assert m.report(ledger)["pending"] == 1
    result_path = meeting / "official.json"
    race = {
        "racedate": str(start.date()),
        "venue": "ShaTin",
        "race_no": 1,
        "dividends_verified": True,
        "results": [{"horse_no": str(i), "horse_name": f"Horse{i}", "pos": str(i)} for i in range(1, 5)],
        "dividends": {"WIN": [{"combination": "1", "dividend_hkd_per_10": 49.0, "raw_dividend": "49.00"}]},
    }
    result_path.write_text(json.dumps({"1": race}))
    # Future race cannot yet be settled; deliberately exercise settlement core
    # using a sealed past start below in a separate test, never live sources.
    with pytest.raises(ValueError):
        m.settle_hkjc(ledger, f"hkjc:{meeting.name}:1", result_path)



def _write_official_page(result_path, race):
    import gzip
    import hashlib
    import json
    rows = ''.join('<tr><td>{pos}</td><td>{horse_no}</td><td>{horse_name}</td></tr>'.format(**row)
                   for row in race['results'])
    html = ('<div class="raceMeeting_select">賽事日期: 19/12/2026 沙田</div>'
            '<div class="race_tab">第 1 場</div>'
            '<table class="f_tac"><tr><th>名次</th></tr>' + rows + '</table>'
            '<div class="dividend_tab"><table><thead><tr><th>勝出組合</th></tr></thead>'
            '<tbody><tr><td>獨贏</td><td>' + str(race['dividends']['WIN'][0]['combination']) + '</td><td>49.00</td></tr></tbody></table></div>')
    raw = html.encode('utf-8')
    digest = hashlib.sha256(raw).hexdigest()
    directory = result_path.parent / '_official_results'
    directory.mkdir(exist_ok=True)
    (directory / (digest + '.html.gz')).write_bytes(gzip.compress(raw))
    race['result_page_sha256'] = digest
    race['dividends']['WIN'][0]['raw_dividend'] = '49.00'


def test_hkjc_settle_structured_official_result(tmp_path):
    import json

    ledger = tmp_path / "paper.jsonl"
    c = {**example("hkjc"), "key": "hkjc:2026-12-19_ShaTin:1", "meeting": "2026-12-19_ShaTin", "race": 1}
    m._prototype_seal(ledger, c, "2026-12-19T09:30:00+11:00")
    result_path = tmp_path / "official.json"
    race = {
        "racedate": "2026-12-19",
        "venue": "ShaTin",
        "race_no": 1,
        "dividends_verified": True,
        "results": [{"horse_no": "1", "horse_name": "A", "pos": "1"}, {"horse_no": "2", "horse_name": "B", "pos": "2"}],
        "dividends": {"WIN": [{"combination": "1", "dividend_hkd_per_10": 49.0}]},
    }
    _write_official_page(result_path, race)
    result_path.write_text(json.dumps({"1": race}))
    assert m.settle_hkjc(ledger, c["key"], result_path)
    result_path.write_text(json.dumps({"1": race, "2": {"unrelated": "new results"}}))
    assert not m.settle_hkjc(ledger, c["key"], result_path)
    assert m.report(ledger)["pnl"] == pytest.approx(3.9)


def test_hkjc_close_gap_never_seals(tmp_path):
    candidate = {**example(), 'platform': 'hkjc', 'leader_score': 80, 'second_score': 79}
    with pytest.raises(ValueError, match='gap below'):
        m._prototype_seal(tmp_path / 'ledger.jsonl', candidate, '2026-12-19T09:30:00+11:00')
    assert not (tmp_path / 'ledger.jsonl').exists()


def test_report_exposes_hits_and_empty_roi(tmp_path):
    path = tmp_path / 'ledger.jsonl'
    assert m.report(path)['roi'] is None and m.report(path)['hits'] == 0
    c = example()
    m._prototype_seal(path, c, '2026-12-19T09:30:00+11:00')
    result = {'result_at': '2026-12-19T11:00:00+11:00', 'source_sha256': 'f' * 64,
              'runners': c['runners'], 'status': 'final', 'winner': c['leader']}
    m._prototype_settle(path, c['key'], result)
    assert m.report(path)['hits'] == 1


def test_live_seal_rechecks_real_clock_under_ledger_lock(tmp_path, monkeypatch):
    from datetime import datetime, timezone
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 19, 0, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(m, 'datetime', Clock)
    candidate = example()
    with pytest.raises(ValueError, match='started while waiting'):
        m._prototype_seal(tmp_path / 'paper.jsonl', candidate, '2026-12-19T09:30:00+11:00', enforce_clock=True)


@pytest.mark.parametrize('attack', ['missing_page', 'fake_dividend', 'fake_runner', 'wrong_hash', 'dead_heat'])
def test_official_result_cannot_trust_json_flags_only(tmp_path, attack):
    import json
    ledger = tmp_path / 'ledger'
    c = {**example('hkjc'), 'key': 'hkjc:2026-12-19_ShaTin:1', 'meeting': '2026-12-19_ShaTin', 'race': 1}
    m._prototype_seal(ledger, c, '2026-12-19T09:30:00+11:00')
    result_path = tmp_path / 'official.json'
    race = {'racedate': '2026-12-19', 'venue': 'ShaTin', 'race_no': 1, 'dividends_verified': True,
            'results': [{'horse_no': '1', 'horse_name': 'A', 'pos': '1'},
                        {'horse_no': '2', 'horse_name': 'B', 'pos': '2'}],
            'dividends': {'WIN': [{'combination': '1', 'dividend_hkd_per_10': 49.0}]}}
    _write_official_page(result_path, race)
    if attack == 'missing_page':
        (tmp_path / '_official_results' / (race['result_page_sha256'] + '.html.gz')).unlink()
    elif attack == 'fake_dividend': race['dividends']['WIN'][0]['dividend_hkd_per_10'] = 9999
    elif attack == 'fake_runner': race['results'][1]['horse_name'] = 'Fake'
    elif attack == 'wrong_hash': race['result_page_sha256'] = '0' * 64
    else: race['results'][1]['pos'] = '1 平頭馬'
    result_path.write_text(json.dumps({'1': race}))
    with pytest.raises((ValueError, OSError)): m.settle_hkjc(ledger, c['key'], result_path)
    assert m.report(ledger)['pending'] == 1


def test_corrupt_compressed_official_page_stays_pending(tmp_path):
    import json
    import gzip
    ledger = tmp_path / 'ledger'
    c = {**example('hkjc'), 'key': 'hkjc:2026-12-19_ShaTin:1', 'meeting': '2026-12-19_ShaTin', 'race': 1}
    m._prototype_seal(ledger, c, '2026-12-19T09:30:00+11:00')
    result_path = tmp_path / 'official.json'
    race = {'racedate': '2026-12-19', 'venue': 'ShaTin', 'race_no': 1, 'dividends_verified': True,
            'results': [{'horse_no': '1', 'horse_name': 'A', 'pos': '1'},
                        {'horse_no': '2', 'horse_name': 'B', 'pos': '2'}],
            'dividends': {'WIN': [{'combination': '1', 'dividend_hkd_per_10': 49.0}]}}
    _write_official_page(result_path, race)
    rawpath = tmp_path / '_official_results' / (race['result_page_sha256'] + '.html.gz')
    damaged = bytearray(gzip.compress(b'long enough data' * 40))
    damaged[11] ^= 0xff
    rawpath.write_bytes(damaged)
    result_path.write_text(json.dumps({'1': race}))
    with pytest.raises(ValueError, match='unreadable'):
        m.settle_hkjc(ledger, c['key'], result_path)
    assert m.report(ledger)['pending'] == 1


@pytest.mark.parametrize('status, expected', [('PU', 'final'), ('DISQ', 'final'),
                                               ('DQ', 'final'), ('WV', 'void'),
                                               ('TNP', None), ('mystery', None), ('', None)])
def test_verified_official_nonfinish_and_unknown_are_distinct(tmp_path, status, expected):
    import json
    ledger = tmp_path / 'ledger'
    c = {**example('hkjc'), 'key': 'hkjc:2026-12-19_ShaTin:1',
         'meeting': '2026-12-19_ShaTin', 'race': 1}
    m._prototype_seal(ledger, c, '2026-12-19T09:30:00+11:00')
    result_path = tmp_path / 'official.json'
    race = {'racedate': '2026-12-19', 'venue': 'Sha Tin', 'race_no': '1',
            'dividends_verified': True,
            'results': [{'horse_no': '1', 'horse_name': 'A', 'pos': status},
                        {'horse_no': '2', 'horse_name': 'B', 'pos': '1'}],
            'dividends': {'WIN': [{'combination': '2', 'dividend_hkd_per_10': 49.0}]}}
    _write_official_page(result_path, race)
    result_path.write_text(json.dumps({'1': race}))
    if expected is None:
        with pytest.raises(ValueError):
            m.settle_hkjc(ledger, c['key'], result_path)
        assert m.report(ledger)['pending'] == 1
    else:
        assert m.settle_hkjc(ledger, c['key'], result_path)
        out = m.report(ledger)
        assert out['pending'] == 0
        assert out['void'] == (expected == 'void')
        assert out['pnl'] == (0 if expected == 'void' else -1)


@pytest.mark.parametrize('bad_score', [True, float('nan'), float('inf'), 90])
def test_live_seal_checks_every_rank_score(tmp_path, monkeypatch, bad_score):
    import hashlib
    import json
    from datetime import datetime, timedelta, timezone
    from zoneinfo import ZoneInfo
    import hkjc_benter_stage2 as stage
    import wongchoi_paths

    now = datetime.now(timezone.utc)
    start = (now + timedelta(hours=1)).astimezone(ZoneInfo('Asia/Hong_Kong'))
    meeting = tmp_path / f'{start.date()}_ShaTin'
    meeting.mkdir()
    manifest = meeting / 'manifest.json'
    manifest.write_bytes(b'synthetic')
    digest = hashlib.sha256(manifest.read_bytes()).hexdigest()
    horses = {str(i): {'horse_name': f'Horse{i}', 'python_auto': {'rank': i, 'ability_score': score}}
              for i, score in enumerate((100, 80, bad_score), 1)}
    logic = json.dumps({'horses': horses}).encode()
    monkeypatch.setattr(wongchoi_paths, 'hkjc_prediction_snapshot_dir', lambda *_: meeting)
    monkeypatch.setattr(stage, 'scoring_candidates', lambda *_, **__: {1: [(now-timedelta(minutes=1), start, None, manifest, logic)]})
    with pytest.raises(ValueError):
        m.seal_hkjc(tmp_path / 'ledger', meeting, 1, digest, '1')
    assert not (tmp_path / 'ledger').exists()


@pytest.mark.parametrize('other_status, allowed', [('PU', True), ('DQ', True), ('TNP', False)])
def test_other_runner_nonfinish_does_not_obscure_verified_winner(tmp_path, other_status, allowed):
    import json
    ledger = tmp_path / 'ledger'
    runners = [{'no': '1', 'name': 'A'}, {'no': '2', 'name': 'B'}, {'no': '3', 'name': 'C'}]
    c = {**example('hkjc'), 'key': 'hkjc:2026-12-19 沙田 (Kelvin):1',
         'meeting': '2026-12-19 沙田 (Kelvin)', 'race': 1, 'runners': runners}
    m._prototype_seal(ledger, c, '2026-12-19T09:30:00+11:00')
    result_path = tmp_path / 'official.json'
    race = {'racedate': '2026-12-19', 'venue': '沙田', 'race_no': 1,
            'dividends_verified': True,
            'results': [{'horse_no': '1', 'horse_name': 'A', 'pos': '1'},
                        {'horse_no': '2', 'horse_name': 'B', 'pos': '2'},
                        {'horse_no': '3', 'horse_name': 'C', 'pos': other_status}],
            'dividends': {'WIN': [{'combination': '1', 'dividend_hkd_per_10': 49.0}]}}
    _write_official_page(result_path, race)
    result_path.write_text(json.dumps({'1': race}))
    if allowed:
        assert m.settle_hkjc(ledger, c['key'], result_path)
        assert m.report(ledger)['hits'] == 1
    else:
        with pytest.raises(ValueError):
            m.settle_hkjc(ledger, c['key'], result_path)
        assert m.report(ledger)['pending'] == 1
