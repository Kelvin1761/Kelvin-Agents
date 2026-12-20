"""自學 v2 orchestrator（learning_v2_run.py）合成資料測試；全部用 tmp 目錄，唔掂正式資料根。"""
import hashlib
import json
import os
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
import dev_inventory  # noqa: E402
import dev_judge  # noqa: E402
import learning_v2_run as v2  # noqa: E402
import lord  # noqa: E402

COMP = {'op': 'gt', 'value': '同場賽前中位數'}
FIELD = {'au': 'form_quality_score', 'hkjc': 'jockey_score'}
START = {'au': date(2026, 8, 5), 'hkjc': date(2020, 9, 1)}
DAYS = {'au': 80, 'hkjc': 300}


def draft(hq, domain, direction='model_under', field=None, condition=None, **extra):
    field = field or FIELD.get(domain, 'minutes')
    condition = {} if condition is None else condition
    row = {'id': hq, 'domain': domain, 'state': 'pending_review', 'field': field, 'condition': condition,
           'comparator': COMP if domain in ('au', 'hkjc') else {'op': 'gt', 'value': 20},
           'direction': direction, 'mechanism': '合成測試', 'pit_safe': True,
           'source': {'kind': 'template'}, 'as_of': '2026-12-01T00:00:00+00:00',
           'hypothesis': f'{field} {direction}'}
    row['fields'] = [field, json.dumps(condition), json.dumps(row['comparator'])]
    row.update(extra)
    return row


def write_queue(ctl, rows):
    path = ctl / 'learning' / 'hypothesis_queue.jsonl'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in rows))
    return path


def races(domain, days=None, distance=None):
    days = days or DAYS[domain]
    key = 'days_since_last' if FIELD[domain] == 'days_since_last_run' else FIELD[domain]
    out = []
    for d in range(days):
        rows = [{key: i, 'pos': 1 if i == 9 else 2, 'win_probability': .1} for i in range(10)]
        day = START[domain] + timedelta(days=d) if domain == 'au' else date(2020 + d // 75, 9, 1) + timedelta(days=d % 75)
        race = {'date': day.isoformat(), 'meeting': 'm', 'race': 1, 'rows': rows}
        if distance:
            race['distance'] = distance(d)
        out.append(race)
    return out


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def attest(ctl, domain, days=None, records=None, freeze=True, census_records=None):
    """合成驗證證明：census → 凍結 dev_inventory（write-once）→ pack／dates → attestation。"""
    records = records if records is not None else races(domain, days)
    base = ctl.parent / ('packs-' + domain)
    base.mkdir(parents=True, exist_ok=True)
    pack, dates, census = base / 'pack.json', base / 'dates.json', base / 'census.json'
    pack.write_text(json.dumps({'domain': domain, 'records': records}))
    allowed = sorted({r['date'] for r in records})
    dates.write_text(json.dumps(allowed))
    census.write_text(json.dumps({'domain': domain, 'races': [[r['date'], r['meeting'], str(r['race'])]
                                                             for r in (census_records or records)]}))
    inventory = None
    if freeze:
        ids = allowed if domain == 'au' else dev_inventory.hkjc_seasons()
        inventory = dev_inventory.build(domain, [{'id': i} for i in ids], ids,
                                        as_of=datetime.now(timezone.utc).date(), source_sha256=sha(census),
                                        au_date_index=allowed if domain == 'au' else None)
        dev_inventory.freeze(ctl, inventory)
    att = {'schema': v2.PACK_SCHEMA, 'domain': domain, 'pack_path': str(pack), 'pack_sha256': sha(pack),
           'allowed_dates_path': str(dates), 'allowed_dates_sha256': sha(dates),
           'census_path': str(census), 'census_sha256': sha(census),
           'inventory_sha256': inventory['sha256'] if inventory else 'f' * 64,
           'race_completeness': 'verified', 'pit_provenance': 'verified',
           'evidence': [{'path': str(census), 'sha256': sha(census)}]}
    target = ctl / 'learning' / 'v2' / 'packs' / (domain + '.verification.json')
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(att))
    return pack


@pytest.fixture
def powerful(monkeypatch):
    original = dev_judge.score_preflight

    def wrapped(*args):
        candidates, result = original(*args)
        result['power'] = .8
        return candidates, result
    monkeypatch.setattr(dev_judge, 'score_preflight', wrapped)
    monkeypatch.setattr(dev_judge, 'walk_forward_probabilities', lambda records, **kw: records)


@pytest.fixture(autouse=True)
def isolated_exploratory(tmp_path, monkeypatch):
    """預設必查來源換成 tmp 目錄（唔讀外置碟）；放一個檔，空目錄先會被當未匯入。"""
    expl = tmp_path / 'expl'
    expl.mkdir()
    (expl / 'seed.jsonl').write_text(json.dumps({'id': 'HQ-seed', 'domain': 'au', 'field': 'f', 'condition': {}, 'direction': 'model_over'}) + '\n')
    monkeypatch.setattr(v2, 'DEFAULT_EXPLORATORY_SOURCES', (expl,))
    return expl


@pytest.fixture
def ctl(tmp_path):
    return tmp_path / 'ctl'


def run(ctl, *argv):
    args = v2.build_parser().parse_args(['--control-root', str(ctl), '--lock-timeout', '30', *argv])
    return v2.execute(args)


def db(ctl):
    return v2.connect(v2.Paths(ctl), create=False)


def ledger(ctl):
    return v2.load_ledger(db(ctl))


def test_all_blocked_without_verification_ends_normally(ctl):
    write_queue(ctl, [draft('HQ-a', 'au'), draft('HQ-b', 'hkjc'), draft('HQ-n1', 'nba', as_of='2026-11-01T00:00:00+00:00'),
                      draft('HQ-n2', 'nba'), draft('HQ-t', 'tennis')])
    record, code = run(ctl, 'run', '--init-ledger')
    assert code == 0 and record['status'] == 'blocked'
    assert 'blocked_unverified_pack' in record['reasons']
    causes = {b['domain']: b['cause'] for b in record['blocked'] if b['reason'] == 'blocked_unverified_pack'}
    assert causes == {'au': 'no_verification_evidence', 'hkjc': 'no_verification_evidence'}
    assert ledger(ctl)['tested'] == 0
    latest = json.loads((ctl / 'learning/v2/latest.json').read_text())
    assert latest['status'] == 'blocked' and latest['run_id'] == record['run_id']
    pending = record['summary']['pending_pack']
    assert pending['nba'] == {'count': 2, 'oldest_as_of': '2026-11-01T00:00:00+00:00',
                              'missing': 'full historical dev pack builder unavailable'}
    assert pending['tennis']['count'] == 1
    assert record['summary']['queue']['au'] == {'registered': 1}
    # 預登記寫去獨立唯讀檔，工廠草稿檔完全唔郁
    prereg = list((ctl / 'learning/v2/prereg').glob('*.jsonl'))
    assert len(prereg) == 1 and not os.access(prereg[0], os.W_OK)
    assert len((ctl / 'learning/hypothesis_queue.jsonl').read_text().splitlines()) == 5


def test_unapproved_rules_are_unmapped(ctl):
    write_queue(ctl, [draft('HQ-r', 'au', rule='racing_fixed_tilt_v1'),
                      draft('HQ-c', 'au', comparator={'op': 'gt', 'value': 5}),
                      draft('HQ-s', 'au', source=None)])
    record, code = run(ctl, 'prepare')
    status = {p['hq_id']: p['status'] for p in record['prepare']['plan']}
    assert status == {'HQ-r': 'unmapped', 'HQ-c': 'unmapped', 'HQ-s': 'pending_review'}


def test_rotation_tie_order_and_single_lord_advance(ctl, powerful, monkeypatch):
    calls = []
    original = lord.advance
    monkeypatch.setattr(lord, 'advance', lambda *a, **k: calls.append(1) or original(*a, **k))
    write_queue(ctl, [draft('HQ-b-under', 'au'), draft('HQ-a-over', 'au', 'model_over'),
                      draft('HQ-h', 'hkjc'), draft('HQ-n', 'nba')])
    attest(ctl, 'au')
    attest(ctl, 'hkjc')
    record, code = run(ctl, 'run', '--init-ledger', '--max-decisions', '4')
    assert code == 0 and record['status'] == 'ok'
    decisions = record['judge']['decisions']
    # 新帳由 au 開始；同分按 ID 升序；之後 au→hkjc→au 輪轉
    assert [(d['domain'], d['hq_id']) for d in decisions] == [('au', 'HQ-a-over'), ('hkjc', 'HQ-h'), ('au', 'HQ-b-under')]
    assert [d['status'] for d in decisions] == ['dev_rejected', 'dev_supported', 'dev_supported']
    assert [d['t'] for d in decisions] == [1, 2, 3]
    assert len(calls) == 3  # judge_score 內置 advance，orchestrator 冇再推進
    state = ledger(ctl)
    assert state['tested'] == 3 and state['last_domain'] == 'au' and state['rejected'] == 2
    assert 'blocked_no_eligible' in record['reasons']
    candidates = sorted((ctl / 'learning/v2/candidates').glob('*.json'))
    assert len(candidates) == 2
    cand = json.loads(candidates[0].read_text())
    assert cand['status'] == 'awaiting_opus_holdout' and cand['notification'] == 'pending_pr2'
    assert v2.verify(v2.Paths(ctl), db(ctl))['status'] == 'ok'
    # 重跑零重扣
    calls.clear()
    again, _ = run(ctl, 'run')
    assert again['judge']['decisions'] == [] and calls == [] and ledger(ctl) == state


def test_rotation_starts_after_last_domain(ctl, powerful):
    write_queue(ctl, [draft('HQ-a', 'au'), draft('HQ-h', 'hkjc')])
    attest(ctl, 'au')
    attest(ctl, 'hkjc')
    run(ctl, 'prepare')
    con = db(ctl)
    state = lord.initial_state()
    fake = lord.fingerprint({'domain': 'au', 'field': 'x', 'condition': {}, 'comparator': COMP,
                             'direction': 'model_under', 'rule': v2.RULE})
    state, _ = lord.advance(state, p_value=.9, power_at_dev=.9, proposal={
        'domain': 'au', 'field': 'x', 'condition': {}, 'comparator': COMP, 'direction': 'model_under', 'rule': v2.RULE})
    assert state['fingerprints'] == [fake]
    con.execute('INSERT INTO ledger VALUES (1, ?, ?, ?)', (v2.canonical(state), v2.canonical(state), 'now'))
    record, _ = run(ctl, 'judge', '--max-decisions', '1')
    assert record['judge']['decisions'][0]['domain'] == 'hkjc'


def test_power_and_sample_boundaries(ctl, monkeypatch):
    monkeypatch.setattr(dev_judge, 'walk_forward_probabilities', lambda records, **kw: records)
    write_queue(ctl, [draft('HQ-a', 'au', condition={'distance': 1200})])
    attest(ctl, 'au', records=races('au', distance=lambda d: 1200 if d < 19 else 1600))
    record, code = run(ctl, 'run', '--init-ledger')
    assert code == 0 and record['status'] == 'blocked' and 'blocked_no_eligible' in record['reasons']
    con = db(ctl)
    check = con.execute('SELECT * FROM checks').fetchone()
    assert check['status'] == 'underpowered' and check['reason'] == 'min_sample'
    assert json.loads(check['result_json'])['p'] is None
    assert ledger(ctl)['tested'] == 0
    again, _ = run(ctl, 'judge')
    assert next(b for b in again['judge']['blocked'] if b['reason'] == 'blocked_no_eligible')['checked_now'] == 0  # 同 α、同資料版本唔重算
    # 20 日夠樣本但自然功效不足 → underpowered(power)，唔扣 alpha
    attest(ctl, 'au', records=races('au', distance=lambda d: 1200 if d < 20 else 1600))  # 同一批場次 → 同一份凍結 inventory
    record, _ = run(ctl, 'judge')
    rows = con.execute("SELECT reason FROM checks ORDER BY created_at").fetchall()
    assert [r['reason'] for r in rows] == ['min_sample', 'power']
    assert ledger(ctl)['tested'] == 0 and record['judge']['decisions'] == []


def test_dry_run_writes_nothing(ctl, powerful):
    write_queue(ctl, [draft('HQ-a', 'au')])
    attest(ctl, 'au')
    record, code = run(ctl, 'run', '--dry-run')
    assert code == 0 and record['prepare']['plan'][0]['status'] == 'would_register'
    assert not (ctl / 'learning/v2/state.sqlite3').exists() and not (ctl / 'learning/v2/latest.json').exists()
    assert not list((ctl / 'learning/v2').glob('prereg/*'))


def test_pack_sha_tamper_blocks_and_prereg_tamper_fails(ctl, powerful):
    write_queue(ctl, [draft('HQ-a', 'au'), draft('HQ-b', 'au', 'model_over')])
    pack = attest(ctl, 'au')
    pack.write_text(pack.read_text().replace('"race": 1', '"race": 2', 1))
    record, code = run(ctl, 'run', '--init-ledger')
    assert code == 0 and record['status'] == 'blocked'
    assert {b.get('cause') for b in record['blocked']} >= {'pack_sha_mismatch'}
    attest(ctl, 'au')
    record, _ = run(ctl, 'run', '--max-decisions', '1')
    assert len(record['judge']['decisions']) == 1
    prereg = next((ctl / 'learning/v2/prereg').glob('*.jsonl'))
    os.chmod(prereg, 0o644)
    prereg.write_text(prereg.read_text().replace('learning-v2-au', 'learning-v2-xx'))
    assert v2.verify(v2.Paths(ctl), db(ctl))['status'] == 'failed'
    record, code = run(ctl, 'run')
    assert code == 2 and record['status'] == 'failed' and ledger(ctl)['tested'] == 1


def test_rename_retry_is_already_judged(ctl, powerful):
    write_queue(ctl, [draft('HQ-a', 'au')])
    attest(ctl, 'au')
    run(ctl, 'run', '--init-ledger')
    assert ledger(ctl)['tested'] == 1
    write_queue(ctl, [draft('HQ-a', 'au'), draft('HQ-renamed', 'au', as_of='2026-12-05T00:00:00+00:00'),
                      draft('HQ-twin', 'au', 'model_over'), draft('HQ-twin2', 'au', 'model_over')])
    record, _ = run(ctl, 'run')
    status = {p['hq_id']: p['status'] for p in record['prepare']['plan']}
    assert status == {'HQ-renamed': 'already_judged', 'HQ-twin': 'registered', 'HQ-twin2': 'duplicate_fingerprint'}
    assert ledger(ctl)['tested'] == 2


def test_exploratory_isolation(ctl, powerful, tmp_path, monkeypatch):
    expl = tmp_path / 'expl'
    (expl / 'learning').mkdir()
    (expl / 'learning/hypothesis_queue.jsonl').write_text(json.dumps(draft('HQ-old', 'hkjc')) + '\n')
    (expl / 'judgements-v3.json').write_text(json.dumps({'results': [
        {'id': 'HQ-old', 'p': .01, 'lord': {'status': 'dev_supported'}},
        {'id': 'HQ-id-only', 'p': None, 'lord': {'status': 'underpowered'}}]}))
    write_queue(ctl, [draft('HQ-new-name', 'au', 'model_over', field='days_since_last_run'),  # 內置 HQ-0b38 語義
                      draft('HQ-x', 'hkjc', rule=v2.RULE),  # 同 HQ-old 語義（跨 rule）
                      draft('HQ-id-only', 'au'),
                      draft('HQ-ok', 'au', 'model_over')])
    attest(ctl, 'au')
    attest(ctl, 'hkjc')
    record, _ = run(ctl, 'run', '--init-ledger')
    status = {p['hq_id']: p['status'] for p in record['prepare']['plan']}
    assert status['HQ-new-name'] == status['HQ-x'] == status['HQ-id-only'] == 'exploratory_blocked'
    assert [d['hq_id'] for d in record['judge']['decisions']] == ['HQ-ok']
    con = db(ctl)
    assert con.execute('SELECT COUNT(*) FROM candidates').fetchone()[0] == 0
    seen = {json.loads(r[0])['original_id']: json.loads(r[0])['status'] for r in con.execute('SELECT record_json FROM exploratory')}
    assert seen['HQ-0b38133c847f52e22a82'] == 'exploratory_seen' and seen['HQ-id-only'] == 'exploratory_quarantine'
    lines = (ctl / 'learning/v2/exploratory.jsonl').read_text().splitlines()
    assert len(lines) == 3


def test_unmounted_exploratory_source_blocks_formal_judging(tmp_path, powerful, monkeypatch):
    monkeypatch.setattr(v2, 'EXTERNAL_VOLUME', tmp_path / 'vol')
    ctl = tmp_path / 'ctl'
    write_queue(ctl, [draft('HQ-a', 'au')])
    attest(ctl, 'au')
    args = v2.build_parser().parse_args(['--control-root', str(ctl), '--exploratory-source',
                                         str(tmp_path / 'vol/scratch/p25c'), 'run', '--init-ledger'])
    record, code = v2.execute(args)
    assert code == 0 and record['status'] == 'blocked'
    vol = next(e for e in record['prepare']['exploratory'] if 'vol' in e['source'])
    assert vol['reason'] == 'external_volume_not_mounted'
    assert 'exploratory_import_incomplete' in record['reasons'] and ledger(ctl)['tested'] == 0


@pytest.mark.parametrize('point', ['judge_before_commit', 'prepare_before_commit'])
def test_crash_before_commit_rerun_matches_clean_run(tmp_path, powerful, monkeypatch, point):
    results = []
    for name, crash in (('clean', False), ('crash', True)):
        ctl = tmp_path / name / 'ctl'
        (tmp_path / name / 'expl').mkdir(parents=True)
        write_queue(ctl, [draft('HQ-a', 'au'), draft('HQ-h', 'hkjc')])
        attest(ctl, 'au')
        attest(ctl, 'hkjc')
        if crash:
            def boom(label):
                if label == point:
                    raise RuntimeError('crash')
            monkeypatch.setattr(v2, '_crash_point', boom)
            with pytest.raises(RuntimeError):
                run(ctl, 'run', '--init-ledger')
            monkeypatch.setattr(v2, '_crash_point', lambda label: None)
            con = db(ctl)
            assert con.execute('SELECT COUNT(*) FROM judgements').fetchone()[0] == 0
        run(ctl, 'run', '--init-ledger')
        con = db(ctl)
        results.append([(r['t'], r['hq_id'], r['p'], r['alpha']) for r in con.execute('SELECT * FROM judgements ORDER BY t')])
        assert v2.verify(v2.Paths(ctl), con)['status'] == 'ok'
    assert results[0] == results[1] and len(results[0]) == 2


@pytest.mark.parametrize('point', ['judge_after_commit', 'projection:exploratory.jsonl'])
def test_crash_after_commit_recover_without_rejudging(ctl, powerful, monkeypatch, point):
    write_queue(ctl, [draft('HQ-a', 'au')])
    attest(ctl, 'au')

    def boom(label):
        if label == point:
            raise RuntimeError('crash')
    monkeypatch.setattr(v2, '_crash_point', boom)
    with pytest.raises(RuntimeError):
        run(ctl, 'run', '--init-ledger')
    monkeypatch.setattr(v2, '_crash_point', lambda label: None)
    assert ledger(ctl)['tested'] == 1
    assert v2.verify(v2.Paths(ctl), db(ctl))['status'] == 'needs_recover'
    record, code = run(ctl, 'recover')
    assert code == 0 and record['status'] == 'ok'
    assert v2.verify(v2.Paths(ctl), db(ctl))['status'] == 'ok'
    record, _ = run(ctl, 'run')
    assert record['judge']['decisions'] == [] and ledger(ctl)['tested'] == 1


def test_orphan_outputs_are_quarantined(ctl, powerful):
    write_queue(ctl, [draft('HQ-a', 'au')])
    attest(ctl, 'au')
    run(ctl, 'run', '--init-ledger')
    stray = ctl / 'learning/v2/judgements/000099-fake.json'
    stray.write_text('{}')
    run(ctl, 'recover')
    assert not stray.exists() and list((ctl / 'learning/v2/quarantine').rglob('000099-fake.json'))


def test_missing_ledger_with_history_refuses_new_ledger(ctl, powerful):
    write_queue(ctl, [draft('HQ-a', 'au')])
    attest(ctl, 'au')
    run(ctl, 'run', '--init-ledger')
    (ctl / 'learning/v2/state.sqlite3').unlink()
    record, code = run(ctl, 'run', '--init-ledger')
    assert code == 2 and record['status'] == 'failed' and '帳本失蹤' in record['reason']


def test_two_processes_compete_without_double_judging(ctl, tmp_path, isolated_exploratory):
    isolated = isolated_exploratory
    write_queue(ctl, [draft('HQ-a', 'au'), draft('HQ-b', 'au', 'model_over'), draft('HQ-h', 'hkjc')])
    attest(ctl, 'au')
    attest(ctl, 'hkjc')
    driver = tmp_path / 'driver' / 'drive.py'
    driver.parent.mkdir()
    driver.write_text(f'''import sys
sys.path.insert(0, {str(HERE)!r})
import dev_judge
original = dev_judge.score_preflight
def wrapped(*args):
    candidates, result = original(*args)
    result['power'] = .8
    return candidates, result
dev_judge.score_preflight = wrapped
dev_judge.walk_forward_probabilities = lambda records, **kw: records
import learning_v2_run
from pathlib import Path
learning_v2_run.DEFAULT_EXPLORATORY_SOURCES = (Path({str(isolated)!r}),)
sys.exit(learning_v2_run.main(sys.argv[1:]))
''')
    argv = [sys.executable, str(driver), '--control-root', str(ctl), '--lock-timeout', '120', 'run', '--init-ledger', '--max-decisions', '4']
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1')
    procs = [subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env) for _ in range(2)]
    outputs = [p.communicate(timeout=300) for p in procs]
    assert [p.returncode for p in procs] == [0, 0], outputs
    con = db(ctl)
    rows = con.execute('SELECT t, fingerprint FROM judgements ORDER BY t').fetchall()
    assert [r['t'] for r in rows] == [1, 2, 3] and len({r['fingerprint'] for r in rows}) == 3
    assert ledger(ctl)['tested'] == 3
    assert con.execute('SELECT COUNT(*) FROM prereg_batches').fetchone()[0] == 1
    assert v2.verify(v2.Paths(ctl), con)['status'] == 'ok'


def test_preregister_default_path_unchanged(tmp_path):
    import hypothesis_factory as factory
    from datetime import datetime, timezone
    from learning_chain import canonical
    now = datetime.now(timezone.utc)
    data = {'x': 1}
    source = {'kind': 'knowledge', 'domain': 'au', 'as_of': now.isoformat(), 'data': data,
              'sha256': hashlib.sha256(canonical(data).encode()).hexdigest()}
    proposal = {**v2.prereg_proposal(draft('HQ-a', 'au')), 'seed': 1}
    custom = tmp_path / 'custom.jsonl'
    row, created = factory.preregister(tmp_path, 'au', proposal, [source], as_of=now, ledger_path=custom)
    assert created and custom.exists() and not (tmp_path / 'learning/hypothesis_queue.jsonl').exists()
    row2, created2 = factory.preregister(tmp_path, 'au', proposal, [source], as_of=now)
    assert created2 and (tmp_path / 'learning/hypothesis_queue.jsonl').exists() and row2['id'] == row['id']
    with pytest.raises(ValueError):  # factory_queue 來源只限 preregister，唔會擴闊 read_json_source
        factory.collect_sources('au', [dict(source, kind=factory.FACTORY_SOURCE_KIND)], as_of=now)


# ---------------------------------------------------------------- Astra PR1 覆核修正

def test_hand_written_or_tiny_attestation_cannot_pass(ctl):
    paths = v2.Paths(ctl)
    attest(ctl, 'au', freeze=False)  # 人手寫嘅證明，冇凍結 inventory
    assert v2.verify_pack(paths, 'au')['reason'] == 'no_frozen_inventory'
    attest(ctl, 'au', records=races('au', days=1), freeze=False)  # 單日假證明
    assert v2.verify_pack(paths, 'au')['reason'] == 'too_few_dev_days'
    full = races('au')
    extra = dict(full[0], race=2)
    attest(ctl, 'au', records=full, census_records=full + [extra])  # 凍結 census 有 81 場，pack 少咗一場
    assert v2.verify_pack(paths, 'au')['reason'] == 'pack_races_mismatch_census'
    target = ctl / 'learning/v2/packs/au.verification.json'
    att = json.loads(target.read_text())
    att['inventory_sha256'] = 'e' * 64
    target.write_text(json.dumps(att))
    assert v2.verify_pack(paths, 'au')['reason'] == 'inventory_sha_mismatch'


def test_empty_or_short_required_exploratory_source_blocks(ctl, tmp_path, monkeypatch, powerful):
    empty = tmp_path / 'learning-v2-p25c'
    empty.mkdir()
    (empty / 'judgements-v3.json').write_text(json.dumps({'results': [{'id': 'HQ-0b38133c847f52e22a82'}]}))
    monkeypatch.setattr(v2, 'DEFAULT_EXPLORATORY_SOURCES', (empty, tmp_path / 'blank'))
    (tmp_path / 'blank').mkdir()
    write_queue(ctl, [draft('HQ-a', 'au')])
    attest(ctl, 'au')
    record, code = run(ctl, 'run', '--init-ledger')
    reports = {Path(e['source']).name: e for e in record['prepare']['exploratory']}
    assert reports['learning-v2-p25c']['status'] == 'incomplete' and '要 ≥3' in reports['learning-v2-p25c']['reason']
    assert reports['blank']['status'] == 'incomplete'
    assert code == 0 and 'exploratory_import_incomplete' in record['reasons'] and ledger(ctl)['tested'] == 0


def test_semantic_key_normalises_types():
    keys = {v2.semantic_key('au', 'f', {'flag': value}, 'model_under') for value in (1, True, '1', 1.0, 'true', ' 1 ')}
    assert len(keys) == 1
    assert v2.semantic_key('au', 'f', {'d': 1200}, 'model_under') != v2.semantic_key('au', 'f', {'d': 1600}, 'model_under')


def test_type_changed_retry_is_already_judged(ctl, powerful):
    write_queue(ctl, [draft('HQ-a', 'au', condition={'distance': 1200})])
    attest(ctl, 'au', records=races('au', distance=lambda d: 1200))
    run(ctl, 'run', '--init-ledger')
    assert ledger(ctl)['tested'] == 1
    write_queue(ctl, [draft('HQ-a', 'au', condition={'distance': 1200}),
                      draft('HQ-str', 'au', condition={'distance': '1200'}),
                      draft('HQ-float', 'au', condition={'distance': 1200.0})])
    record, _ = run(ctl, 'run')
    status = {p['hq_id']: p['status'] for p in record['prepare']['plan']}
    assert status == {'HQ-str': 'already_judged', 'HQ-float': 'already_judged'}
    assert ledger(ctl)['tested'] == 1


def test_same_name_different_content_is_quarantined_before_rewrite(ctl, powerful):
    write_queue(ctl, [draft('HQ-a', 'au')])
    attest(ctl, 'au')
    run(ctl, 'run', '--init-ledger')
    root = ctl / 'learning/v2'
    judgement = next((root / 'judgements').glob('*.json'))
    original = judgement.read_bytes()
    judgement.write_text('{"tampered": true}')
    (root / 'lord_ledger.json').write_text('{"tampered": true}')
    record, code = run(ctl, 'recover')
    assert code == 0 and judgement.read_bytes() == original
    log = [json.loads(x) for x in (root / 'quarantine/log.jsonl').read_text().splitlines()]
    assert {e['name'] for e in log} == {judgement.relative_to(root).as_posix(), 'lord_ledger.json'}
    assert all(Path(e['moved_to']).read_text() == '{"tampered": true}' for e in log)


def test_same_batch_type_variants_register_once(ctl, powerful):
    write_queue(ctl, [draft('HQ-1', 'au', condition={'distance': 1}), draft('HQ-2', 'au', condition={'distance': True}),
                      draft('HQ-3', 'au', condition={'distance': '1'})])
    record, _ = run(ctl, 'prepare')
    status = sorted(p['status'] for p in record['prepare']['plan'])
    assert status == ['duplicate_fingerprint', 'duplicate_fingerprint', 'registered']
    con = db(ctl)
    assert con.execute('SELECT COUNT(*) FROM queue WHERE hv2_id IS NOT NULL').fetchone()[0] == 1


def test_exploratory_validity_rules(tmp_path):
    p25b = tmp_path / 'learning-v2-p25b'
    p25b.mkdir()
    (p25b / 'hypothesis_queue.jsonl').write_text('')
    e, f, n = v2.scan_exploratory_source(p25b)
    assert '有效記錄' in v2.requirement_problem(p25b, e, f, n)
    p25c = tmp_path / 'learning-v2-p25c'
    p25c.mkdir()
    ids = v2.EXPLORATORY_REQUIREMENTS['learning-v2-p25c']['ids']
    for i in range(3):
        (p25c / f'judgements-{i}.json').write_text(json.dumps({'results': [{'id': x} for x in ids]}))
    e, f, n = v2.scan_exploratory_source(p25c)
    assert all(x['id_only'] for x in e)
    assert '缺語義' in v2.requirement_problem(p25c, e, f, n)
    sem = {'domain': 'au', 'field': 'days_since_last_run', 'condition': {}, 'direction': 'model_over'}
    (p25c / 'judgements-0.json').write_text(json.dumps({'results': [dict(sem, id=x) for x in ids]}))
    for i in (1, 2):
        (p25c / f'judgements-{i}.json').write_text(json.dumps({'results': []}))
    e, f, n = v2.scan_exploratory_source(p25c)
    assert v2.requirement_problem(p25c, e, f, n) is None


def test_exploratory_round3_rules(tmp_path):
    # 空 id／冇語義嘅 jsonl 唔算有效記錄
    p25b = tmp_path / 'learning-v2-p25b'
    p25b.mkdir()
    (p25b / 'q.jsonl').write_text(json.dumps({'id': ''}) + '\n' + json.dumps({'id': 'HQ-x'}) + '\n')
    e, f, n = v2.scan_exploratory_source(p25b)
    assert n == 0 and '有效記錄' in v2.requirement_problem(p25b, e, f, n)
    # p2-dryrun：只准指定六個、未睇過結果嘅 ID 冇語義
    d = tmp_path / 'learning-v2-p2-dryrun'
    d.mkdir()
    ids = v2.EXPLORATORY_REQUIREMENTS['learning-v2-p2-dryrun']['ids']
    rows = [{'id': x, 'lord_decision': 'blocked'} for x in ids]
    for i in range(3):
        (d / f'judgements-{i}.json').write_text(json.dumps({'results': rows if i == 0 else []}))
    e, f, n = v2.scan_exploratory_source(d)
    assert v2.requirement_problem(d, e, f, n) is None
    (d / 'judgements-1.json').write_text(json.dumps({'results': [{'id': ids[0], 'p': 0.2}]}))
    e, f, n = v2.scan_exploratory_source(d)
    assert '豁免' in v2.requirement_problem(d, e, f, n)
    (d / 'judgements-1.json').write_text(json.dumps({'results': [{'id': 'HQ-other'}]}))
    e, f, n = v2.scan_exploratory_source(d)
    assert '豁免' in v2.requirement_problem(d, e, f, n)


def test_hkjc_single_season_census_is_rejected(ctl):
    one_season = [dict(r, date=(date(2020, 9, 1) + timedelta(days=i)).isoformat()) for i, r in enumerate(races('hkjc'))]
    attest(ctl, 'hkjc', records=one_season)
    assert v2.verify_pack(v2.Paths(ctl), 'hkjc')['reason'] == 'hkjc_seasons_incomplete'
