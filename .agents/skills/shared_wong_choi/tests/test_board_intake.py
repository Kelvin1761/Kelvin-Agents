import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from shared_wong_choi import board_intake, notice_intake, self_repair_worker

NOW = datetime.fromisoformat('2026-12-23T02:00:00+00:00')


def put(root, path, value):
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(value), encoding='utf-8')


def empty(root):
    put(root, 'data_health/latest.json', {'date': '2026-12-23', 'sources': []})
    put(root, 'data_health/alert_state.json', {'open': {}})
    put(root, 'bugs/registry.json', {'bugs': []})
    for day in ('21', '22', '23'):
        put(root, f'bugs/daily/2026-12-{day}.json', {'candidates': []})
    put(root, 'learning/gap_report.json', {'date': '2026-12-21', 'domains': {}})
    for domain in board_intake.DOMAINS:
        put(root, f'forward_tests/{domain}.json', {'domain': domain, 'tests': []})


def test_age_and_job_exclusion(tmp_path):
    empty(tmp_path)
    put(tmp_path, 'data_health/latest.json', {'date': '2026-12-23', 'sources': [
        {'domain': 'au', 'source': 'old', 'status': 'dead', 'error': 'broken'},
        {'domain': 'au', 'source': 'old 有效行', 'status': 'dead'},
        {'domain': 'au', 'source': 'new', 'status': 'error'},
    ]})
    put(tmp_path, 'data_health/alert_state.json', {'open': {
        'src:au:old': '2026-12-21', 'src:au:old 有效行': '2026-12-20', 'src:au:new': '2026-12-22', 'job:au:job': '2026-12-01'}})
    out = board_intake.collect(tmp_path, NOW)
    # 門檻照舊：dead／error 開咗 ≥2 日先入維修隊；new 只開咗一日 → 板上觀察（覆核甲2）
    assert [(i['title'], i['route']) for i in out['items']] == [('old、old 有效行', 'repair'), ('new', 'watch')]
    assert out['items'][0]['first_seen'] == '2026-12-20'
    assert 'broken' in out['items'][0]['evidence']


def test_registry_gap_and_forward_are_conservative(tmp_path):
    empty(tmp_path)
    put(tmp_path, 'bugs/registry.json', {'bugs': [
        {'id': 'AU-1', 'domain': 'au', 'title': 'repeat', 'status': 'open',
         'daily_counts': {'2026-12-20': 1, '2026-12-23': 2}},
        {'id': 'AU-2', 'domain': 'au', 'title': 'fixed', 'status': 'fixed',
         'daily_counts': {'2026-12-20': 1, '2026-12-23': 2}},
    ]})
    put(tmp_path, 'learning/gap_report.json', {'date': '2026-12-21', 'domains': {'au': {'gaps': [
        {'field': 'drop', 'source': 'x', 'why': '由 2026-W40 90% 跌到 20%'},
        {'field': 'zero', 'source': 'x', 'why': '填充率 0%'},
        {'field': 'gone', 'source': 'x', 'why': '2026-W51 冇咗呢欄（2026-W50 仲有）'},
    ]}}})
    put(tmp_path, 'forward_tests/au.json', {'domain': 'au', 'tests': [
        {'key': 'a', 'label': 'ready', 'status': 'ready'},
        {'key': 'b', 'label': 'stalled', 'status': 'stalled'},
        {'key': 'c', 'label': 'blind', 'status': 'collecting', 'verdict': 'DO NOT READ'},
    ]})
    out = board_intake.collect(tmp_path, NOW)
    assert {i['title']: i['route'] for i in out['items']} == {
        'repeat': 'repair', 'gone': 'repair', 'drop': 'repair', 'ready': 'kelvin', 'stalled': 'repair'}
    assert out['watch_only']['gaps'] == 1
    assert all('2026-12' not in item['key'] for item in out['items'])


def test_missing_and_corrupt_are_errors(tmp_path):
    empty(tmp_path)
    (tmp_path / 'forward_tests/au.json').write_text('{', encoding='utf-8')
    (tmp_path / 'bugs/registry.json').unlink()
    out = board_intake.collect(tmp_path, NOW)
    assert out['errors']['forward'] and out['errors']['problem_board']


def test_candidate_type_absence_is_reported(tmp_path):
    empty(tmp_path)
    put(tmp_path, 'bugs/daily/2026-12-23.json', {'candidates': [{'example': 'unknown'}]})
    out = board_intake.collect(tmp_path, NOW)
    assert not out['errors']['problem_board']
    assert out['watch_only']['problem_board'] == 1
    assert not out['items']


def test_typed_candidates_and_missing_daily(tmp_path):
    empty(tmp_path)
    (tmp_path / 'bugs/daily/2026-12-23.json').unlink()
    for day in ('21', '22'):
        put(tmp_path, f'bugs/daily/2026-12-{day}.json', {'candidates': [
            {'domain': 'au', 'example': 'broken field', 'normalized': 'brokenfield', 'count': 2}]})
        put(tmp_path, f'reviews/au/2026-12-{day}.investigate.json', {'cases': [
            {'findings_kept': [{'claim': 'broken field', 'type': 'data_gap'}]}]})
    out = board_intake.collect(tmp_path, NOW)
    assert not out['errors']['problem_board']
    assert [x['title'] for x in out['items']] == ['broken field']
    put(tmp_path, 'reviews/au/2026-12-22.investigate.json', {'cases': [
        {'findings_kept': [{'claim': 'broken field', 'type': 'model_misuse'}]}]})
    out = board_intake.collect(tmp_path, NOW)
    assert [(r['title'], r['route']) for r in out['items']] == [('broken field', 'opus')]
    board_intake.intake(tmp_path, NOW)
    assert 'broken field' in (tmp_path / 'self_repair/opus_inbox.jsonl').read_text()
    (tmp_path / 'bugs/daily/2026-12-22.json').unlink()
    assert board_intake.collect(tmp_path, NOW)['errors']['problem_board']


def test_queue_limit_and_rollover(tmp_path):
    empty(tmp_path)
    put(tmp_path, 'forward_tests/au.json', {'domain': 'au', 'tests': [
        {'key': str(i), 'status': 'stalled'} for i in range(3)] + [{'key': 'ready', 'status': 'ready'}]})
    first = board_intake.intake(tmp_path, NOW)
    assert len(first) == 2
    assert not board_intake.intake(tmp_path, NOW)
    state = json.loads((tmp_path / 'self_repair/boards-state.json').read_text())
    assert len(state['pending']) == 1
    later = board_intake.intake(tmp_path, NOW + timedelta(days=1))
    assert len(later) == 1
    assert len(notice_intake.unfinished(tmp_path / 'self_repair')) == 3        # 維修隊用同一個函數攞單
    row = json.loads((tmp_path / 'self_repair/boards.json').read_text())['boards']['forward']
    assert (row['open'], row['queued'], row['needs_kelvin']) == (4, 3, 1)
    assert all(json.loads(Path(p).read_text())['label'].startswith('notice.board.forward.') for p in first + later)


def test_pending_item_that_healed_itself_is_dropped_but_not_when_unreadable(tmp_path):
    empty(tmp_path)
    put(tmp_path, 'forward_tests/au.json', {'domain': 'au', 'tests': [{'key': str(i), 'status': 'stalled'} for i in range(4)]})
    board_intake.intake(tmp_path, NOW)
    pending = lambda: json.loads((tmp_path / 'self_repair/boards-state.json').read_text())['pending']  # noqa: E731
    (tmp_path / 'forward_tests/au.json').write_text('{', encoding='utf-8')
    board_intake.intake(tmp_path, NOW)
    assert len(pending()) == 2
    put(tmp_path, 'forward_tests/au.json', {'domain': 'au', 'tests': []})
    board_intake.intake(tmp_path, NOW)
    assert not pending()


def incident(tmp_path, status, **extra):
    put(tmp_path, 'bugs/registry.json', {'version': 1, 'bugs': [
        {'id': 'AU-1', 'domain': 'au', 'title': 'repeat', 'status': 'open', 'types': ['data_gap'], 'daily_counts': {'2026-12-20': 1, '2026-12-23': 2}}]})
    bundle = board_intake.intake(tmp_path, NOW)[0]
    data = json.loads(Path(bundle).read_text())
    name = '2026-12-23-' + 'a' * 20
    put(tmp_path, f'self_repair/ready/{name}.json', {
        'incident_id': name, 'fingerprint': self_repair_worker.fingerprint(data), 'label': data['label'], 'bundle': bundle,
        'status': status, **extra})
    return data


def bug(tmp_path):
    return next(b for b in json.loads((tmp_path / 'bugs/registry.json').read_text())['bugs'] if b['id'] == 'AU-1')


def test_released_fix_closes_the_bug_once_and_only_with_a_commit(tmp_path):
    empty(tmp_path)
    incident(tmp_path, 'ready')
    board_intake.intake(tmp_path, NOW)
    assert bug(tmp_path)['status'] == 'open'
    name = next((tmp_path / 'self_repair/ready').glob('*.json'))
    name.write_text(json.dumps({**json.loads(name.read_text()), 'status': 'saved', 'commit_sha': 'b' * 40,
                                'verify_after': {'saved_at': NOW.isoformat()}}))
    board_intake.intake(tmp_path, NOW)
    assert (bug(tmp_path)['status'], bug(tmp_path)['commit']) == ('fixed', 'b' * 40)
    data = json.loads((tmp_path / 'bugs/registry.json').read_text())
    next(b for b in data['bugs'] if b['id'] == 'AU-1')['status'] = 'open'          # Kelvin 改返開
    put(tmp_path, 'bugs/registry.json', data)
    board_intake.intake(tmp_path, NOW)
    assert bug(tmp_path)['status'] == 'open'


def saved_incident(tmp_path, saved):
    data = incident(tmp_path, 'saved', commit_sha='b' * 40, verify_after={
        'job': 'x', 'saved_at': saved.isoformat(), 'deadline': (saved + timedelta(hours=24)).isoformat()})
    path = next((tmp_path / 'self_repair/ready').glob('*.json'))
    record = json.loads(path.read_text())
    record['verify_after'].update(fingerprint=self_repair_worker.fingerprint(data), job=data['label'])
    path.write_text(json.dumps(record))


def verify(tmp_path, now):
    return self_repair_worker.verify_saved(
        tmp_path, board_intake.observations(tmp_path, now), lambda job: board_intake.freshness(tmp_path, job, now),
        lambda text: {'ok': True, 'status': 'sent'}, now)[0]['status']


def review_day(tmp_path, day, hit=False, status='ok', run='succeeded'):
    put(tmp_path, f'reviews/au/{day}.investigate.json', {'status': status, 'cases': []})
    put(tmp_path, f'bugs/daily/{day}.json', {'candidates': [], 'missing_domains': []})
    put(tmp_path, 'bugs/last_run.json', {'completed_at': day + 'T23:00:00+11:00', 'status': run})
    if hit:
        data = json.loads((tmp_path / 'bugs/registry.json').read_text())
        next(b for b in data['bugs'] if b['id'] == 'AU-1')['daily_counts'][day] = 1
        put(tmp_path, 'bugs/registry.json', data)


def test_fix_is_verified_only_by_a_later_completed_review(tmp_path):
    empty(tmp_path)
    saved_incident(tmp_path, NOW)
    board_intake.intake(tmp_path, NOW)                                  # 登記冊已標 fixed，唔可以當證據
    later = NOW + timedelta(days=2.2)
    assert verify(tmp_path, later) == 'saved'
    review_day(tmp_path, '2026-12-24')                                  # 分析可能上線前已做好
    assert verify(tmp_path, later) == 'saved'
    review_day(tmp_path, '2026-12-25', status='partial')
    assert verify(tmp_path, later) == 'saved'
    review_day(tmp_path, '2026-12-25')
    put(tmp_path, 'reviews/au/2026-12-25.investigate.json', {'status': 'ok', 'cases': [{'error': 'no meeting'}]})
    review = tmp_path / 'bugs/daily/2026-12-25.json'
    review.write_text(review.read_text())
    assert verify(tmp_path, later) == 'saved'
    review_day(tmp_path, '2026-12-25', run='failed')
    assert verify(tmp_path, later) == 'saved'
    review_day(tmp_path, '2026-12-25')
    assert verify(tmp_path, later) == 'verified'


def test_recurrence_after_the_bug_was_closed_is_caught(tmp_path):
    empty(tmp_path)
    saved_incident(tmp_path, NOW)
    board_intake.intake(tmp_path, NOW)
    assert bug(tmp_path)['status'] == 'fixed'
    review_day(tmp_path, '2026-12-24', hit=True)
    assert verify(tmp_path, NOW + timedelta(days=2.2)) == 'saved'
    review_day(tmp_path, '2026-12-25', hit=True)
    assert verify(tmp_path, NOW + timedelta(days=2.2)) == 'regressed'


def test_candidate_recurrence_needs_only_one_sighting(tmp_path):
    empty(tmp_path)
    item = {'board': 'problem_board', 'domain': 'au', 'identity': 'candidate:x', 'key': 'k'}
    put(tmp_path, 'bugs/daily/2026-12-23.json', {'candidates': [{'domain': 'au', 'normalized': 'x', 'example': 'x', 'count': 1}]})
    assert board_intake._last_seen(tmp_path, item, NOW) == board_intake._race_day(NOW.date())


def test_field_recovery_needs_positive_evidence(tmp_path):
    empty(tmp_path)
    item = {'board': 'gaps', 'domain': 'au', 'identity': 'x:f', 'key': 'k'}
    for row, expected in (({'week': None, 'gaps': []}, False), ({'week': '2026-W52', 'gaps': [], 'healthy': ['x:f'], 'measured_weeks': {'x:f': '2026-W49'}}, True)):
        put(tmp_path, 'learning/gap_report.json', {'generated_at': NOW.isoformat(), 'domains': {'au': row}})
        at = board_intake._clean_since(tmp_path, item, NOW)
        assert (at is not None) is expected
    assert at.date().isoformat() == '2026-11-30'        # 用嗰欄量度嘅星期，唔係報告日期


def test_data_source_must_be_seen_healthy(tmp_path):
    empty(tmp_path)
    item = {'board': 'data_health', 'domain': 'au', 'identity': 'src', 'key': 'k'}
    for status, expected in (('dormant', False), ('warn', False), ('ok', True)):
        put(tmp_path, 'data_health/latest.json', {'date': '2026-12-24', 'generated_at': NOW.isoformat(), 'sources': [
            {'domain': 'au', 'source': 'src 有效行', 'status': status}]})
        assert (board_intake._clean_since(tmp_path, item, NOW) is not None) is expected


def test_model_hypotheses_stay_with_research(tmp_path):
    empty(tmp_path)
    put(tmp_path, 'bugs/registry.json', {'bugs': [
        {'id': 'H', 'domain': 'au', 'title': 'h', 'status': 'hypothesis', 'types': ['data_gap'],
         'daily_counts': {'2026-12-22': 1, '2026-12-23': 1}}]})
    out = board_intake.collect(tmp_path, NOW)
    assert not out['items'] and out['watch_only']['problem_board'] == 1


def test_ready_forward_test_cancels_its_repair_even_if_another_domain_is_broken(tmp_path):
    empty(tmp_path)
    put(tmp_path, 'forward_tests/au.json', {'domain': 'au', 'tests': [{'key': str(i), 'status': 'stalled'} for i in range(3)]})
    board_intake.intake(tmp_path, NOW)
    (tmp_path / 'forward_tests/nba.json').write_text('{', encoding='utf-8')
    put(tmp_path, 'forward_tests/au.json', {'domain': 'au', 'tests': [{'key': str(i), 'status': 'ready'} for i in range(3)]})
    assert not board_intake.intake(tmp_path, NOW + timedelta(days=1))
    assert not notice_intake.unfinished(tmp_path / 'self_repair')
    assert not json.loads((tmp_path / 'self_repair/boards-state.json').read_text())['pending']


def test_fix_waiting_for_release_is_never_ticketed_again(tmp_path):
    empty(tmp_path)
    incident(tmp_path, 'ready')
    for path in notice_intake.unfinished(tmp_path / 'self_repair'):
        put(tmp_path, notice_intake.done_marker(path).relative_to(tmp_path), {'status': 'ready'})
    later = NOW + timedelta(days=20)
    review_day(tmp_path, '2027-01-11', hit=True)
    review_day(tmp_path, '2027-01-12', hit=True)
    for day in ('10',):
        review_day(tmp_path, f'2027-01-{day}')
    assert not board_intake.intake(tmp_path, later)
    assert json.loads((tmp_path / 'self_repair/boards.json').read_text())['boards']['problem_board']['working'] == 1


def test_digest_uses_the_problem_title(tmp_path, monkeypatch):
    import types
    empty(tmp_path)
    incident(tmp_path, 'saved', commit_sha='b' * 40, expected_result='唔會再重複',
             verify_after={'saved_at': NOW.isoformat()})
    board_intake.intake(tmp_path, NOW)
    sent = []
    monkeypatch.setitem(sys.modules, 'racing_telegram', types.SimpleNamespace(
        send_message=lambda text, audience: sent.append(text) or {'ok': True, 'status': 'sent'}))
    assert not notice_intake.daily_digest(tmp_path, NOW + timedelta(hours=6)) and not sent
    path, = (tmp_path / 'self_repair/ready').glob('*.json')
    record = json.loads(path.read_text())
    put(tmp_path, 'self_repair/needs_kelvin/' + path.name, {**record, 'status': 'needs_kelvin'})
    assert notice_intake.daily_digest(tmp_path, NOW + timedelta(hours=6))
    assert len(sent) == 1 and 'au・repeat' in sent[0] and len(sent[0].splitlines()) == 1
    assert not notice_intake.daily_digest(tmp_path, NOW + timedelta(days=1, hours=6))


def test_candidate_last_seen_uses_collect_identity_fallback(tmp_path):
    from shared_wong_choi.problem_board_triage import normalize
    item = {'board': 'problem_board', 'domain': 'au', 'identity': 'candidate:' + normalize('Broken field')}
    put(tmp_path, 'bugs/daily/2026-12-23.json', {'candidates': [{'domain': 'au', 'example': 'Broken field'}]})
    assert board_intake._last_seen(tmp_path, item, NOW) == board_intake._race_day(NOW.date())


def test_triage_verification_never_calls_freshness_when_completion_disabled(tmp_path):
    empty(tmp_path)
    saved_incident(tmp_path, NOW)
    calls = []
    result = self_repair_worker.verify_saved(tmp_path, [], lambda label: calls.append(label),
                                             lambda text: None, NOW + timedelta(days=10), allow_completion=False)
    assert calls == []
    assert result[0]['status'] == 'saved'


def test_gap_absence_does_not_clear_until_measured_healthy(tmp_path):
    empty(tmp_path)
    report = {'date': '2026-12-21', 'domains': {'au': {'week': '2026-W51', 'gaps': [
        {'field': 'gone', 'source': 'x', 'why': '2026-W51 冇咗呢欄（2026-W50 仲有）'}]}}}
    put(tmp_path, 'learning/gap_report.json', report)
    paths = board_intake.intake(tmp_path, NOW)
    assert len(paths) == 1
    report['domains']['au']['gaps'] = []
    put(tmp_path, 'learning/gap_report.json', report)
    board_intake.intake(tmp_path, NOW + timedelta(days=1))
    assert not notice_intake.done_marker(Path(paths[0]).with_suffix('.triage.json')).exists()
    report['domains']['au'].update(healthy=['x:gone'], measured_weeks={'x:gone': '2026-W51'})
    put(tmp_path, 'learning/gap_report.json', report)
    board_intake.intake(tmp_path, NOW + timedelta(days=1))
    assert notice_intake.done_marker(Path(paths[0]).with_suffix('.triage.json')).exists()


def test_confirmed_retired_gap_closes_queued_item_without_counting_as_healed(tmp_path):
    empty(tmp_path)
    report = {'date': '2026-12-21', 'domains': {'au': {'week': '2026-W51', 'gaps': [
        {'field': 'gone', 'source': 'x', 'why': '2026-W51 冇咗呢欄（2026-W50 仲有）'}]}}}
    put(tmp_path, 'learning/gap_report.json', report)
    paths = board_intake.intake(tmp_path, NOW)
    marker = notice_intake.done_marker(Path(paths[0]).with_suffix('.triage.json'))
    report['domains']['au'].update(gaps=[], healthy=[], known_retired_hidden=['gone'])
    put(tmp_path, 'learning/gap_report.json', report)
    board_intake.intake(tmp_path, NOW + timedelta(days=1))
    assert json.loads(marker.read_text(encoding='utf-8'))['status'] == 'retired_confirmed'


def test_manual_rebuild_hands_off_old_single_candidate_and_fixed_reappearance_once(tmp_path):
    empty(tmp_path)
    day = '2026-12-12'
    put(tmp_path, 'bugs/registry.json', {'bugs': []})
    put(tmp_path, f'bugs/intake/{day}.json', 100)
    put(tmp_path, f'bugs/daily/{day}.json', {'matched': [
        {'id': 'old', 'domain': 'au', 'title': '漏欄', 'status': 'fixed', 'fixed_on': '2026-12-10',
         'fixed_reappeared': True}], 'candidates': [{'domain': 'au', 'example': '新問題', 'count': 1}]})
    put(tmp_path, f'reviews/au/{day}.investigate.json',
        {'cases': [{'findings_kept': [{'type': 'data_gap', 'claim': '新問題'}]}]})
    created = board_intake.intake(tmp_path, NOW)
    # 維修門檻照舊（覆核甲2）：「修咗但仲出現」一定入維修隊；單次新候選只喺板上觀察，唔開單。
    assert sorted(json.loads(Path(p).read_text())['board_item']['title'] for p in created) == ['漏欄']
    assert not (tmp_path / f'bugs/intake/{day}.json').exists()
    assert not board_intake.intake(tmp_path, NOW)
    assert len(notice_intake.unfinished(tmp_path / 'self_repair')) == 1


def test_uncorroborated_candidate_has_persistent_review(tmp_path):
    empty(tmp_path)
    day = '2026-12-23'
    put(tmp_path, f'bugs/daily/{day}.json', {'candidates': [{'domain': 'au', 'count': 1, 'example': '冇證據'}]})
    for _ in range(2):
        assert not board_intake.intake(tmp_path, NOW)
    row, = (tmp_path / 'self_repair/opus_inbox.jsonl').read_text().splitlines()
    item = json.loads(row)
    assert item['status'] == 'open' and '冇證據' in item['label'] and Path(item['diagnosis_path']).is_file()


def test_problem_review_remains_for_opus_without_24_hour_kelvin_reminder(tmp_path):
    from shared_wong_choi import opus_inbox
    empty(tmp_path)
    put(tmp_path, 'bugs/daily/2026-12-23.json', {'candidates': [
        {'domain': 'nba', 'example': '需要分析', 'count': 1}]})
    board_intake.intake(tmp_path, NOW)
    sent = []
    opus_inbox.follow_up(tmp_path, NOW + timedelta(hours=24), lambda m: sent.append(m) or True)
    assert not sent
    assert json.loads((tmp_path / 'self_repair/opus_inbox.jsonl').read_text())['status'] == 'open'


def test_missing_domain_during_lookback_does_not_drop_pending_handoff(tmp_path):
    from shared_wong_choi import problem_board_triage as triage
    empty(tmp_path)
    day = '2026-12-12'
    review = f'reviews/nba/{day}.investigate.json'
    put(tmp_path, review, {'cases': [{'findings_kept': [{'type': 'data_gap', 'claim': '少咗欄位'}]}]})
    triage.run(day, tmp_path)
    (tmp_path / review).unlink()
    triage.run(day, tmp_path)
    board_intake.intake(tmp_path, NOW)
    rows = (tmp_path / 'self_repair/opus_inbox.jsonl').read_text().splitlines()
    assert len(rows) == 1 and '少咗欄位' in json.loads(rows[0])['label']


def test_candidate_needs_three_hits_in_three_days_and_watch_is_visible(tmp_path):
    # 覆核甲2：資料類候選近三日合共 <3 次 → 板上觀察（唔開單）；≥3 次先入維修隊。第四日嘅次數唔計。
    empty(tmp_path)
    for day, count in (('2026-12-20', 5), ('2026-12-22', 1), ('2026-12-23', 1)):
        put(tmp_path, f'bugs/daily/{day}.json', {'candidates': [
            {'domain': 'au', 'example': 'broken field', 'normalized': 'brokenfield', 'count': count}]})
        put(tmp_path, f'reviews/au/{day}.investigate.json', {'cases': [
            {'findings_kept': [{'claim': 'broken field', 'type': 'data_gap'}]}]})
    assert not board_intake.intake(tmp_path, NOW)
    row = json.loads((tmp_path / 'self_repair/boards.json').read_text())['boards']['problem_board']
    assert row['open'] == 1 and row['watch_only'] == 1 and '觀察' in row['items'][0]['status_text']
    put(tmp_path, 'bugs/daily/2026-12-21.json', {'candidates': [
        {'domain': 'au', 'example': 'broken field', 'normalized': 'brokenfield', 'count': 1}]})
    put(tmp_path, 'reviews/au/2026-12-21.investigate.json', {'cases': [
        {'findings_kept': [{'claim': 'broken field', 'type': 'data_gap'}]}]})
    assert len(board_intake.intake(tmp_path, NOW)) == 1


def test_board_review_closes_when_gone_and_reopens_on_return(tmp_path):
    # 覆核丙：板上冇咗嘅 Opus 覆核項目收件；再出現就重開；板讀唔到就唔郁。
    empty(tmp_path)
    inbox = tmp_path / 'self_repair/opus_inbox.jsonl'
    day = 'bugs/daily/2026-12-23.json'
    put(tmp_path, day, {'candidates': [{'domain': 'au', 'count': 1, 'example': '冇證據'}]})
    board_intake.intake(tmp_path, NOW)
    (tmp_path / 'bugs/registry.json').write_text('{')                   # 板讀唔到 → 唔收件
    put(tmp_path, day, {'candidates': []})
    board_intake.intake(tmp_path, NOW)
    assert json.loads(inbox.read_text())['status'] == 'open'
    put(tmp_path, 'bugs/registry.json', {'bugs': []})
    board_intake.intake(tmp_path, NOW)
    assert json.loads(inbox.read_text())['status'] == 'resolved'
    put(tmp_path, day, {'candidates': [{'domain': 'au', 'count': 1, 'example': '冇證據'}]})
    board_intake.intake(tmp_path, NOW + timedelta(days=1))
    row, = inbox.read_text().splitlines()
    assert json.loads(row)['status'] == 'open'


def test_handoff_with_missing_daily_and_another_corrupt_marker(tmp_path):
    empty(tmp_path)
    day = '2026-12-12'
    put(tmp_path, f'bugs/intake/{day}.json', {'matched': [{'id': 'old', 'domain': 'au',
        'title': '漏欄', 'status': 'fixed', 'fixed_reappeared': True, 'fixed_on': '2026-12-10'}], 'candidates': []})
    bad = tmp_path / 'bugs/intake/2026-12-23.json'
    bad.write_text('{')
    created = board_intake.intake(tmp_path, NOW)
    assert len(created) == 1 and json.loads(Path(created[0]).read_text())['board_item']['identity'] == 'old'
    assert bad.exists() and not board_intake.intake(tmp_path, NOW)
