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
import dev_pack_census  # noqa: E402
import dev_pack_pit  # noqa: E402
import dev_pack_verifier  # noqa: E402
import learning_v2_run as v2  # noqa: E402
import lord  # noqa: E402
import wongchoi_paths  # noqa: E402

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


def _signoff_for_att(ctl, att):
    """建立可被 learning_signoff.find_provenance() 驗證嘅合成 Sol 簽署記錄。"""
    review = 'Synthetic review ok.\nVERDICT: SHIP\n'
    review_sha = hashlib.sha256(review.encode('utf-8')).hexdigest()
    prompt_sha = hashlib.sha256(dev_pack_verifier.make_signoff_prompt(att).encode('utf-8')).hexdigest()
    log = ctl / 'codex_delegations.jsonl'
    log.parent.mkdir(parents=True, exist_ok=True)
    existing = [json.loads(line) for line in log.read_text(encoding='utf-8').splitlines() if line.strip()] if log.exists() else []
    for row in existing:
        if row.get('prompt_sha256') == prompt_sha and row.get('output_sha256') == review_sha:
            signed_dt = datetime.fromtimestamp(row['ts'] + 1.0, tz=timezone.utc)
            return {'provenance': {'ts': row['ts'], 'thread_id': row['thread_id'], 'output_sha256': review_sha},
                    'reviewer_model': row['model'], 'review_sha256': review_sha, 'review': review,
                    'verdict': 'SHIP', 'signed_at': signed_dt.isoformat()}
    signed_dt = datetime.now(timezone.utc)
    ts = signed_dt.timestamp() - 5.0
    used_ts = {r.get('ts') for r in existing}
    while ts in used_ts:
        ts -= 0.01
    row = {'ts': ts, 'role': 'review', 'ok': True, 'model': 'gpt-6.2-sol',
           'thread_id': f'thread-sol-{len(existing) + 1}',
           'output_sha256': review_sha, 'prompt_sha256': prompt_sha}
    with log.open('a', encoding='utf-8') as fh:
        fh.write(json.dumps(row) + '\n')
    return {'provenance': {'ts': ts, 'thread_id': row['thread_id'], 'output_sha256': review_sha},
            'reviewer_model': row['model'], 'review_sha256': review_sha, 'review': review,
            'verdict': 'SHIP', 'signed_at': signed_dt.isoformat()}


def attest(ctl, domain, days=None, records=None, freeze=True, census_records=None, *, legacy=False,
           evidence_override=None, producer=None, verifier=None,
           census_result_doc=None, pit_result_doc=None):
    """合成驗證證明：census → 凍結 dev_inventory（write-once）→ pack／dates → PR2a attestation。"""
    records = records if records is not None else races(domain, days)
    base = ctl.parent / ('packs-' + domain)
    base.mkdir(parents=True, exist_ok=True)
    pack, dates, census = base / 'pack.json', base / 'dates.json', base / 'census.json'
    census_result_file, pit_result_file = base / 'census_result.json', base / 'pit_result.json'
    pack.write_text(json.dumps({'domain': domain, 'records': records}))
    allowed = sorted({r['date'] for r in records})
    dates.write_text(json.dumps(allowed))
    census.write_text(json.dumps({'domain': domain, 'races': [[r['date'], r['meeting'], str(r['race'])]
                                                             for r in (census_records or records)]}))
    pack_sha = sha(pack)
    c_doc = census_result_doc if census_result_doc is not None else {
        'domain': domain, 'result_type': 'census_result', 'status': 'verified', 'verified': True, 'pack_sha256': pack_sha}
    p_doc = pit_result_doc if pit_result_doc is not None else {
        'domain': domain, 'result_type': 'pit_result', 'status': 'verified', 'verified': True, 'pack_sha256': pack_sha}
    census_result_file.write_text(json.dumps(c_doc))
    pit_result_file.write_text(json.dumps(p_doc))
    inventory = None
    if freeze:
        ids = allowed if domain == 'au' else dev_inventory.hkjc_seasons()
        inventory = dev_inventory.build(domain, [{'id': i} for i in ids], ids,
                                        as_of=datetime.now(timezone.utc).date(), source_sha256=sha(census),
                                        au_date_index=allowed if domain == 'au' else None)
        dev_inventory.freeze(ctl, inventory)
    if legacy:
        att = {'schema': v2.PACK_SCHEMA, 'domain': domain, 'pack_path': str(pack), 'pack_sha256': sha(pack),
               'allowed_dates_path': str(dates), 'allowed_dates_sha256': sha(dates),
               'census_path': str(census), 'census_sha256': sha(census),
               'inventory_sha256': inventory['sha256'] if inventory else 'f' * 64,
               'race_completeness': 'verified', 'pit_provenance': 'verified',
               'evidence': [{'path': str(census), 'sha256': sha(census)}]}
    else:
        ev = evidence_override if evidence_override is not None else [
            {'type': 'census', 'path': str(census), 'sha256': sha(census)},
            {'type': 'census', 'path': str(census_result_file), 'sha256': sha(census_result_file)},
            {'type': 'pit_lineage', 'path': str(pit_result_file), 'sha256': sha(pit_result_file)},
        ]
        att = {'schema': v2.PACK_SCHEMA, 'attestation_version': dev_pack_verifier.ATTESTATION_VERSION,
               'verifier_version': dev_pack_verifier.VERIFIER_VERSION,
               'policy_sha256': dev_pack_verifier.policy_sha256(),
               'domain': domain, 'status': 'verified', 'blockers': [], 'diffs': {},
               'pack_path': str(pack), 'pack_sha256': sha(pack),
               'allowed_dates_path': str(dates), 'allowed_dates_sha256': sha(dates),
               'census_path': str(census), 'census_sha256': sha(census),
               'inventory_sha256': inventory['sha256'] if inventory else 'f' * 64,
               'race_completeness': 'verified', 'pit_provenance': 'verified',
               'census_result': {'domain': domain, 'result_type': 'census_result', 'status': 'verified', 'verified': True,
                                 'pack_sha256': pack_sha,
                                 'path': str(census_result_file), 'sha256': sha(census_result_file)},
               'pit_result': {'domain': domain, 'result_type': 'pit_result', 'status': 'verified', 'verified': True,
                              'pack_sha256': pack_sha,
                              'path': str(pit_result_file), 'sha256': sha(pit_result_file)},
               'sources': [{'kind': 'synthetic_test', 'sha256': sha(census)}],
               'producer': producer or {'id': 'prod-1', 'model': 'terra', 'thread_id': 't-prod'},
               'verifier': verifier or {'id': 'ver-1', 'model': 'astra', 'thread_id': 't-ver'},
               'evidence': ev}
        att['audit_result'] = dev_pack_verifier.audit_result_body(att)
        att['audit_result_sha256'] = dev_pack_verifier.audit_result_sha256(att['audit_result'])
        att['signoff'] = _signoff_for_att(ctl, att)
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
    monkeypatch.setattr(dev_pack_census, 'SUPPORTED_DOMAINS', ('au', 'hkjc'))
    monkeypatch.setattr(dev_pack_pit, 'SUPPORTED_PIT_DOMAINS', ('au', 'hkjc'))


@pytest.fixture(autouse=True)
def isolated_exploratory(tmp_path, monkeypatch):
    """預設必查來源換成 tmp 目錄（唔讀外置碟）；放一個檔，空目錄先會被當未匯入。"""
    expl = tmp_path / 'expl'
    expl.mkdir()
    (expl / 'seed.jsonl').write_text(json.dumps({'id': 'HQ-seed', 'domain': 'au', 'field': 'f', 'condition': {}, 'direction': 'model_over'}) + '\n')
    monkeypatch.setattr(v2, 'DEFAULT_EXPLORATORY_SOURCES', (expl,))
    monkeypatch.setattr(wongchoi_paths, 'DATA_ROOT', tmp_path)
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
    monkeypatch.setattr(dev_pack_census, 'SUPPORTED_DOMAINS', ('au', 'hkjc'))
    monkeypatch.setattr(dev_pack_pit, 'SUPPORTED_PIT_DOMAINS', ('au', 'hkjc'))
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
import dev_pack_census
import dev_pack_pit
dev_pack_census.SUPPORTED_DOMAINS = ('au', 'hkjc')
dev_pack_pit.SUPPORTED_PIT_DOMAINS = ('au', 'hkjc')
import learning_v2_run
from pathlib import Path
learning_v2_run.DEFAULT_EXPLORATORY_SOURCES = (Path({str(isolated)!r}),)
sys.exit(learning_v2_run.main(sys.argv[1:]))
''')
    argv = [sys.executable, str(driver), '--control-root', str(ctl), '--lock-timeout', '120', 'run', '--init-ledger', '--max-decisions', '4']
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1', WONGCHOI_DATA_ROOT=str(ctl.parent))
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


def test_sealed_v1_registration_judged_by_v1_and_not_reregistered_as_v2(ctl, powerful, monkeypatch):
    """舊 v1 封印登記照用 v1 判；同語義假設唔可以換 v2 再登記；新假設用 v2。"""
    write_queue(ctl, [draft('HQ-old', 'au')])
    attest(ctl, 'au')
    monkeypatch.setattr(v2, 'RULE', dev_judge.SCORE_RULE)  # 模擬改版前已封印嘅 v1 批次
    run(ctl, 'prepare')
    monkeypatch.setattr(v2, 'RULE', dev_judge.SCORE_RULE_V2)
    con = db(ctl)
    assert json.loads(con.execute("SELECT frozen_json FROM queue WHERE hq_id='HQ-old'").fetchone()[0])['rule'] \
        == dev_judge.SCORE_RULE
    write_queue(ctl, [draft('HQ-old', 'au'), draft('HQ-same-v2', 'au', as_of='2026-12-05T00:00:00+00:00'),
                      draft('HQ-new', 'au', 'model_over')])
    record, code = run(ctl, 'run', '--init-ledger', '--max-decisions', '1')
    assert code == 0
    assert record['judge']['skipped_unvalidated_rule'] == ['HQ-new']
    status = {p['hq_id']: p['status'] for p in record['prepare']['plan']}
    assert status == {'HQ-same-v2': 'duplicate_fingerprint', 'HQ-new': 'registered'}
    rules = {r['hq_id']: json.loads(r['result_json'])['rule'] for r in db(ctl).execute('SELECT hq_id, result_json FROM judgements')}
    assert rules == {'HQ-old': dev_judge.SCORE_RULE}
    assert ledger(ctl)['tested'] == 1
    assert v2.verify(v2.Paths(ctl), db(ctl))['status'] == 'ok'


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


# ---------------------------------------------------------------- PR2a 消費端加固測試

def test_legacy_attestation_rejected_and_lord_unchanged(ctl, powerful):
    write_queue(ctl, [draft('HQ-a', 'au')])
    run(ctl, 'run', '--init-ledger')
    before = ledger(ctl)
    attest(ctl, 'au', legacy=True)
    record, code = run(ctl, 'run')
    assert code == 0 and record['status'] == 'blocked'
    assert {b.get('cause') for b in record['blocked']} >= {'legacy_attestation_unverified'}
    assert ledger(ctl) == before
    assert db(ctl).execute('SELECT COUNT(*) FROM judgements').fetchone()[0] == 0


def test_evidence_whitelist_bad_type_and_self_cert_keep_lord_unchanged(ctl, tmp_path_factory, powerful):
    write_queue(ctl, [draft('HQ-a', 'au')])
    run(ctl, 'run', '--init-ledger')
    before = ledger(ctl)
    outside = tmp_path_factory.mktemp('outside') / 'evil.json'
    outside.write_text('{}')
    attest(ctl, 'au', evidence_override=[{'type': 'census', 'path': str(outside), 'sha256': sha(outside)}])
    assert v2.verify_pack(v2.Paths(ctl), 'au')['reason'] == 'evidence_path_not_allowed'
    census = ctl.parent / 'packs-au' / 'census.json'
    attest(ctl, 'au', evidence_override=[{'type': 'arbitrary', 'path': str(census), 'sha256': sha(census)}])
    assert v2.verify_pack(v2.Paths(ctl), 'au')['reason'] == 'evidence_type_invalid'
    same = {'id': 'same-agent', 'model': 'terra', 'thread_id': 't-1'}
    attest(ctl, 'au', producer=same, verifier=same)
    assert v2.verify_pack(v2.Paths(ctl), 'au')['reason'] == 'non_independent_verifier'
    record, code = run(ctl, 'run')
    assert code == 0 and record['status'] == 'blocked'
    assert ledger(ctl) == before
    assert db(ctl).execute('SELECT COUNT(*) FROM judgements').fetchone()[0] == 0


def test_verify_pack_sports_returns_pending_pack(ctl):
    paths = v2.Paths(ctl)
    for sport in ('nba', 'tennis'):
        res = v2.verify_pack(paths, sport)
        assert not res['verified'] and res['reason'] == 'pending_pack'


def test_verify_pack_rejects_stale_policy(ctl):
    attest(ctl, 'au')
    path = ctl / 'learning/v2/packs/au.verification.json'
    att = json.loads(path.read_text())
    att['policy_sha256'] = '0' * 64
    path.write_text(json.dumps(att))
    result = v2.verify_pack(v2.Paths(ctl), 'au')
    assert not result['verified'] and result['reason'] == 'policy_sha256_mismatch'


def test_attack_verify_pack_blocks_unimplemented_and_tampered_results(ctl, monkeypatch):
    """Attack 2: verify_pack blocks unimplemented domains, tampered results, and cross-pack reuse."""
    write_queue(ctl, [draft('HQ-a', 'hkjc')])
    attest(ctl, 'hkjc')
    # 1. With real unpatched PR2b SUPPORTED_* == (), BOTH AU and HKJC remain blocked as unsupported
    assert dev_pack_census.SUPPORTED_DOMAINS == ()
    assert dev_pack_pit.SUPPORTED_PIT_DOMAINS == ()
    assert dev_pack_census.DIAGNOSTIC_DOMAINS == frozenset({'au', 'hkjc'})
    assert dev_pack_pit.DIAGNOSTIC_PIT_DOMAINS == frozenset({'au'})
    attest(ctl, 'au')
    res_au = v2.verify_pack(v2.Paths(ctl), 'au')
    assert not res_au['verified'] and res_au['reason'] == 'au_census_builder_unsupported'
    res = v2.verify_pack(v2.Paths(ctl), 'hkjc')
    assert not res['verified'] and res['reason'] == 'hkjc_census_builder_unsupported'
    record, code = run(ctl, 'run', '--init-ledger')
    assert code == 0 and record['status'] == 'blocked'
    assert ledger(ctl)['tested'] == 0
    assert db(ctl).execute('SELECT COUNT(*) FROM judgements').fetchone()[0] == 0

    # 2. Even if formal builders were declared supported, unverified/tampered/cross-pack result files must block
    monkeypatch.setattr(dev_pack_census, 'SUPPORTED_DOMAINS', ('au', 'hkjc'))
    monkeypatch.setattr(dev_pack_pit, 'SUPPORTED_PIT_DOMAINS', ('au', 'hkjc'))

    # 2a. Census result file says unsupported (even with valid SHA & signoff)
    attest(ctl, 'au', census_result_doc={'domain': 'au', 'result_type': 'census_result', 'status': 'unsupported', 'verified': False})
    res = v2.verify_pack(v2.Paths(ctl), 'au')
    assert not res['verified'] and res['reason'] == 'census_result_not_verified'

    # 2b. PIT result file tampered on disk after attestation
    attest(ctl, 'au')
    pit_file = ctl.parent / 'packs-au' / 'pit_result.json'
    pit_file.write_text(json.dumps({'domain': 'au', 'result_type': 'pit_result', 'status': 'unsupported', 'verified': False}))
    res = v2.verify_pack(v2.Paths(ctl), 'au')
    assert not res['verified'] and res['reason'] == 'evidence_sha_mismatch'

    # 2c. PIT result missing from evidence list
    attest(ctl, 'au')
    att_path = ctl / 'learning/v2/packs/au.verification.json'
    att = json.loads(att_path.read_text())
    att['evidence'] = [e for e in att['evidence'] if e['type'] != 'pit_lineage']
    att['audit_result'] = dev_pack_verifier.audit_result_body(att)
    att['audit_result_sha256'] = dev_pack_verifier.audit_result_sha256(att['audit_result'])
    att['signoff'] = _signoff_for_att(ctl, att)
    att_path.write_text(json.dumps(att))
    res = v2.verify_pack(v2.Paths(ctl), 'au')
    assert not res['verified'] and res['reason'] == 'pit_result_not_in_evidence'

    # 2d. Mismatched audit_result_sha256 blocked
    attest(ctl, 'au')
    att = json.loads(att_path.read_text())
    att['audit_result_sha256'] = '0' * 64
    att_path.write_text(json.dumps(att))
    res = v2.verify_pack(v2.Paths(ctl), 'au')
    assert not res['verified'] and res['reason'] == 'audit_result_sha256_mismatch'

    # 2e. Cross-pack reuse: census_result.json bound to a different pack_sha256 blocked
    attest(ctl, 'au', census_result_doc={
        'domain': 'au', 'result_type': 'census_result', 'status': 'verified', 'verified': True, 'pack_sha256': '9' * 64,
    })
    res = v2.verify_pack(v2.Paths(ctl), 'au')
    assert not res['verified'] and res['reason'] == 'census_result_pack_sha_mismatch'

    # LORD ledger untouched throughout all attacks
    assert ledger(ctl)['tested'] == 0
    assert db(ctl).execute('SELECT COUNT(*) FROM judgements').fetchone()[0] == 0


def test_pr2c_verify_pack_rejects_symlink_parent_on_pack_and_attestation(ctl, tmp_path_factory):
    """PR2c TOCTOU: symlinked parent dir on pack/census or attestation must be rejected."""
    real_dir = tmp_path_factory.mktemp('real_pack')
    real_pack = real_dir / 'pack.json'
    real_pack.write_text('{}')
    sym_parent = ctl.parent / 'sym_pack_parent'
    sym_parent.symlink_to(real_dir)

    attest(ctl, 'au')
    att_path = ctl / 'learning/v2/packs/au.verification.json'
    att = json.loads(att_path.read_text())
    att['pack_path'] = str(sym_parent / 'pack.json')
    att_path.write_text(json.dumps(att))
    res = v2.verify_pack(v2.Paths(ctl), 'au')
    assert not res['verified'] and res['reason'] == 'evidence_symlink_rejected'

    # Symlinked parent directory on attestation file itself
    real_packs_dir = tmp_path_factory.mktemp('real_packs_dir')
    real_att = real_packs_dir / 'au.verification.json'
    real_att.write_text('{}')
    sym_packs_ctl = tmp_path_factory.mktemp('sym_ctl')
    (sym_packs_ctl / 'learning' / 'v2').mkdir(parents=True)
    (sym_packs_ctl / 'learning' / 'v2' / 'packs').symlink_to(real_packs_dir)
    res_att = v2.verify_pack(v2.Paths(sym_packs_ctl), 'au')
    assert not res_att['verified'] and res_att['reason'] == 'invalid_verification_evidence'


def test_unverified_v2_cannot_commit_formal_decision():
    row = {'frozen_json': json.dumps({'rule': 'racing_dev_score_v2'}), 'hq_id': 'test'}
    with pytest.raises(v2.IntegrityError, match='v2'):
        v2.commit_decision(None, outcome={'result': {}}, before={}, after={}, row=row,
                           pack={}, ineligible=[], run_id='test')
