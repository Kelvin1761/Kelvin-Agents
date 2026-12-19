import importlib.util
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

MODULE = Path(__file__).resolve().parents[1] / 'scripts' / 'observe_leader_paper.py'
spec = importlib.util.spec_from_file_location('observe_leader_paper', MODULE)
observer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(observer)


def card(start):
    horses = [{'horse_number': 1, 'horse_name': 'Alpha', 'rank': 1, 'ability_score': 90.0},
              {'horse_number': 2, 'horse_name': 'Beta', 'rank': 2, 'ability_score': 70.0}]
    return {'race_number': 1, 'start_time': start, 'horses': horses,
            'leader_gap': {'gap': 20.0, 'category': 'clear', 'leader': 1, 'second': 2},
            'top_picks': [{'rank': 1, 'horse_number': 1, 'horse_name': 'Alpha'},
                          {'rank': 2, 'horse_number': 2, 'horse_name': 'Beta'}]}


def test_public_field_checks_all_identities_and_start():
    now = datetime.now(timezone.utc)
    r = card((now + timedelta(hours=1)).timestamp())
    field, ranks, _ = observer._field(r, 'hkjc', now)
    assert observer._same(field, {'1': ('Alpha', 1, 90.), '2': ('Beta', 2, 70.)})
    assert not observer._same(field, {'1': ('Alpha', 1, 90.), '2': ('Wrong', 2, 70.)})
    r['start_time'] = now.timestamp()
    with pytest.raises(ValueError): observer._field(r, 'hkjc', now)
    r['start_time'] += 3600
    r['leader_gap']['second'] = 1
    with pytest.raises(ValueError): observer._field(r, 'hkjc', now)


def test_observe_seals_only_kelvin_verified_and_isolates_bad_races(tmp_path, monkeypatch):
    now = datetime.now(timezone.utc)
    day = now.date().isoformat()
    meeting = tmp_path / (day + '_ShaTin')
    meeting.mkdir()
    monkeypatch.setattr(observer.paths, 'HK_RACING', tmp_path)
    seen = []
    monkeypatch.setattr(observer, '_hk_manifest', lambda *a: 'a' * 64)
    monkeypatch.setattr(observer.paper, 'seal_hkjc', lambda *a: seen.append(a) or True)
    monkeypatch.setattr(observer.paper, 'mark_public_observation', lambda *a: True)
    good = card((now + timedelta(hours=1)).timestamp())
    bad = card((now - timedelta(seconds=1)).timestamp())
    bad['race_number'] = 2
    meta = {'date': day, 'venue': 'ShaTin', 'region': 'hkjc'}
    payload = {'meetings': [meta], 'races': {day + '|ShaTin': {'meeting': meta,
        'races_by_analyst': {'Kelvin': [good, bad], 'Other': [good]}}}}
    result = observer.observe(payload, ledger_root=tmp_path / 'paper')
    assert result['hkjc'] == {'sealed': 1, 'settled': 0, 'skipped': 1}
    assert len(seen) == 1 and seen[0][1] == meeting and seen[0][4] == '1'


def test_reject_duplicate_public_race(tmp_path, monkeypatch):
    now = datetime.now(timezone.utc)
    day = now.date().isoformat()
    (tmp_path / (day + '_ShaTin')).mkdir()
    monkeypatch.setattr(observer.paths, 'HK_RACING', tmp_path)
    r = card((now + timedelta(hours=1)).timestamp())
    meta = {'date': day, 'venue': 'ShaTin', 'region': 'hkjc'}
    payload = {'meetings': [meta], 'races': {day + '|ShaTin': {'meeting': meta,
        'races_by_analyst': {'Kelvin': [r, r]}}}}
    assert observer.observe(payload, ledger_root=tmp_path / 'paper')['hkjc']['sealed'] == 0


def test_success_rechecks_actual_public_payload_only_if_changed():
    now = datetime.now(timezone.utc)
    r = card((now + timedelta(hours=1)).timestamp())
    candidate = {'races': {'fixture': {'races_by_analyst': {'Kelvin': [r]}}}}
    seen = []
    live = {'meetings': [], 'races': {}}
    def capture(url, dest, timeout):
        assert url == 'https://wongchoi-dashboard.pages.dev/dashboard-data.json'
        assert timeout <= 10
        return live
    observer.after_publication(candidate, candidate, fetch=capture, observer=seen.append)
    assert not seen
    observer.after_publication(live, candidate, fetch=capture, observer=seen.append)
    assert seen == [live]
    r['start_time'] = now.timestamp()
    observer.after_publication(live, candidate, fetch=capture, observer=seen.append)
    assert seen == [live]


def test_only_production_observes_after_guard_and_success():
    deploy = (MODULE.parents[1] / 'deploy.sh').read_text()
    guarded = deploy.index('scripts/guard_live_meetings.py')
    pre = deploy.index('scripts/observe_leader_paper.py "$GUARD_LIVE"')
    post = deploy.index('scripts/observe_leader_paper.py --after-publication')
    assert guarded < pre < deploy.index('pages deploy "$DIST_DIR"') < post
    assert 'if [ "$PAGES_PROJECT" = "wongchoi-dashboard" ]' in deploy[guarded:pre]
    assert 'if [ "$rc" -ne 0 ]; then exit "$rc"; fi' in deploy[pre:post]
    assert 'mktemp "${TMPDIR:-/tmp}/wc-paper-prior.XXXXXX"' in deploy
    assert 'scripts/observe_leader_paper.py "$JSON_OUT"' not in deploy
