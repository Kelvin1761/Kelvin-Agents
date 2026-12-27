import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import quarterly_screen as q
import learning_arm_dsl as dsl
import learning_sealed_extract  # Load before tests monkeypatch the DSL catalogue.


def test_holm_known_vector_and_missing():
    assert q.holm([.01, .04, .03, 1.]) == pytest.approx([.04, .09, .09, 1.])
    member = ['au', ['days:x'], 'model_under']
    assert q.evaluate(member, [], 4)['p'] == 1


def test_family_aliases_and_readable(monkeypatch, tmp_path):
    monkeypatch.setattr(dsl, 'atoms', lambda: {'au': ['days: Foo', 'days:foo', 'days:Ｂar']})
    members = q.build_members('au')
    assert len(members) == 4
    assert q.mechanism_key('au', ['B', 'a'], 'model_under') == q.mechanism_key('au', ['Ａ', 'b'], 'model_under')
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    family = q.seal('au', '2026Q4', tmp_path, now)
    monkeypatch.setattr(dsl, 'control_root', lambda: tmp_path)
    assert dsl.read_family(family['family_id'], 'au') == family
    # The actual PR2a DSL explicitly rejects all two-atom cohorts.
    assert all(len(m[1]) == 1 for m in members)


def test_disjoint():
    q.assert_disjoint(['a'], ['b'], ['c'])
    with pytest.raises(ValueError):
        q.assert_disjoint(['a'], ['b'], ['a'])


def test_nomination_threshold_and_market():
    r = {'holm_p': .01, 'info_lower_bonferroni': .02, 'market_check': {'status': 'unavailable'}}
    assert q.nominate(r, True)[0] == 'needs_market_check'
    assert q.nominate(r, False)[0] is None
    r['market_check']['status'] = 'fail'
    assert q.nominate(r, True)[0] is None
    r['market_check']['status'] = 'pass'
    assert q.nominate(r, True)[0] == 'candidate'


def test_screen_idempotent_force_and_late_seal(tmp_path):
    q.seal('au', '2026Q3', tmp_path, datetime(2026, 10, 8, tzinfo=timezone.utc))
    now = datetime(2026, 10, 8, tzinfo=timezone.utc)
    calls = []
    def rows(domain, since, until):
        calls.append((domain, since, until))
        return [{'date': '2026-07-01', 'y': 1, 'p': .4, 'cohorts': {'days:隔 ≤14 日'}}]
    assert q.screen('au', '2026Q3', tmp_path, rows, now) == 'written'
    path = tmp_path / 'learning/screens/2026Q3/au.json'
    original = path.read_bytes()
    result = json.loads(original)
    assert result['presealed'] is False and not result['nominations']
    assert result['sample']['ids_unavailable'] is True
    assert result['pairs'] == 'not_supported_by_dsl'
    assert json.loads((path.parent / result['sample']['ids_file']).read_text()) == []
    assert calls == [('au', '2026-06-30', '2026-09-30')]
    assert q.screen('au', '2026Q3', tmp_path, rows, now) == 'skipped'
    assert path.read_bytes() == original and len(calls) == 1
    q.seal('au', '2026Q3', tmp_path, now)
    assert q.screen('au', '2026Q3', tmp_path, rows, now, force=True) == 'written'
    assert path.read_bytes() == original
    exploratory = list((path.parent / 'exploratory').glob('au.explore-*.json'))
    assert len(exploratory) == 1 and json.loads(exploratory[0].read_text())['exploratory']


def test_market_same_sample_and_cluster(monkeypatch):
    monkeypatch.setitem(q.judge.MIN_N, 'au', 30)
    monkeypatch.setitem(q.SCREEN_MIN_DAYS, 'au', 30)
    rows = [{'date': f'2026-01-{i:02d}', 'p': .1 + .002 * (i % 3), 'y': 1,
             'cohorts': {'days:x'}} for i in range(1, 31)]
    r = q.evaluate(['au', ['days:x'], 'model_under'], rows, 2)
    assert r['p'] < .05 and r['info_lower_bonferroni'] > .03
    assert r['market_check']['status'] == 'unavailable'
    for row in rows:
        row['p_mkt'] = .9
    assert q.market_check(rows)['status'] == 'pass'
    for row in rows:
        row['p_mkt'] = row['p']
    assert q.market_check(rows)['status'] == 'fail'  # equality is not lower
    rows[-1].pop('p_mkt')
    assert q.market_check(rows)['status'] == 'unavailable'


def test_featured_snapshots_do_not_duplicate_ordinary_cohorts(monkeypatch):
    monkeypatch.setitem(q.judge.MIN_N, 'tennis', 1)
    monkeypatch.setitem(q.SCREEN_MIN_DAYS, 'tennis', 2)
    rows = [
        {'date': '2026-01-01', 'p': .4, 'y': 1, 'p_mkt': .9, 'cohorts': {'market:x'}},
        {'date': '2026-01-02', 'p': .5, 'y': 1, 'p_mkt': .9, 'cohorts': {'market:x'}},
        {'date': '2026-01-01', 'p': .9, 'y': 1, 'featured_snapshot': True,
         'cohorts': {'market:x', 'featured:精選'}},
    ]
    ordinary = q.evaluate(['tennis', ['market:x'], 'model_under'], rows, 1)
    assert ordinary['n'] == 2
    assert ordinary['effect'] == pytest.approx(.55)
    assert ordinary['market_check']['status'] == 'pass'
    featured = q.evaluate(['tennis', ['featured:精選'], 'model_under'], rows, 1)
    assert featured['n'] == 1


def test_screen_records_sorted_ids_and_missing_rows(tmp_path):
    q.seal('au', '2026Q3', tmp_path, datetime(2026, 10, 8, tzinfo=timezone.utc))
    now = datetime(2026, 10, 8, tzinfo=timezone.utc)
    rows = [{'date': '2026-07-01', 'y': 1, 'p': .4, 'cohorts': set(), **extra}
            for extra in ({'event_id': 'z'}, {}, {'event_id': 'a'})]
    q.screen('au', '2026Q3', tmp_path, lambda *args: rows, now)
    folder = tmp_path / 'learning/screens/2026Q3'
    sample = json.loads((folder / 'au.json').read_text())['sample']
    ids = json.loads((folder / sample['ids_file']).read_text())
    assert ids == ['a', 'z']
    assert sample['ids_sha256'] == q.digest(ids)
    assert (sample['row_count'], sample['id_count'], sample['ids_unavailable']) == (3, 2, True)


def test_due_selects_previous_quarter_and_skips(monkeypatch, tmp_path):
    q.seal('au', '2026Q3', tmp_path, datetime(2026, 10, 8, tzinfo=timezone.utc))
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 10, 8, 1, tzinfo=timezone.utc)
    monkeypatch.setattr(q, 'datetime', Clock)
    monkeypatch.setattr(q.judge, 'control_root', lambda: tmp_path)
    calls = []
    monkeypatch.setattr(q.judge, 'racing_rows', lambda *args, **kwargs: calls.append(args) or [])
    assert q.main(['run', '--due', '--domain', 'au']) == 0
    assert q.main(['run', '--due', '--domain', 'au']) == 0
    assert calls == [('au', '2026-06-30', '2026-09-30')]
    manifest = json.loads((tmp_path / 'learning/screens/2026Q3/manifest.json').read_text())
    assert manifest['domains']['au']['status'] == 'insufficient'
    assert not (tmp_path / 'learning/families/au-L4-2027Q1.json').exists()


def test_overlapping_cohorts_are_evaluated_separately(monkeypatch):
    monkeypatch.setitem(q.judge.MIN_N, 'au', 1)
    monkeypatch.setitem(q.SCREEN_MIN_DAYS, 'au', 2)
    rows = [{'date': '2026-01-01', 'p': .4, 'y': 1, 'cohorts': {'a:x', 'b:y'}},
            {'date': '2026-01-02', 'p': .5, 'y': 1, 'cohorts': {'a:x'}}]
    single = q.evaluate(['au', ['a:x'], 'model_under'], rows, 2)
    pair = q.evaluate(['au', ['a:x', 'b:y'], 'model_under'], rows, 2)
    assert (single['n'], pair['n'], pair['p']) == (2, 1, 1.)


def test_holm_both_candidates_and_market_pending():
    results = [{'holm_p': p, 'market_check': {'status': 'pass'}} for p in q.holm([.02, .04])]
    assert [q.nominate(r, True)[0] for r in results] == ['candidate', 'candidate']
    results[0]['market_check']['status'] = 'unavailable'
    assert q.nominate(results[0], True)[0] == 'needs_market_check'


def test_nan_and_pending_screen(monkeypatch, tmp_path):
    monkeypatch.setattr(q, 'build_members', lambda domain, quarter=None: [[domain, ['x'], 'model_under']])
    monkeypatch.setitem(q.judge.MIN_N, 'au', 2)
    monkeypatch.setitem(q.SCREEN_MIN_DAYS, 'au', 2)
    q.seal('au', '2026Q3', tmp_path, datetime(2026, 6, 1, tzinfo=timezone.utc))
    rows = [{'date': '2026-07-01', 'p': .1, 'y': 1, 'p_mkt': float('nan'), 'cohorts': ['x']},
            {'date': '2026-07-02', 'p': .2, 'y': 1, 'p_mkt': None, 'cohorts': ['x']},
            {'date': '2026-07-03', 'p': float('nan'), 'y': 1, 'cohorts': ['x']}]
    q.screen('au', '2026Q3', tmp_path, lambda *args: rows, datetime(2026, 10, 8, tzinfo=timezone.utc))
    data = json.loads((tmp_path / 'learning/screens/2026Q3/au.json').read_text())
    assert data['sample']['invalid_rows_removed'] == 1 and data['sample']['invalid_market_rows'] == 2
    assert not data['nominations'] and len(data['pending_market_check']) == 1


def test_hkjc_20_days(monkeypatch):
    monkeypatch.setitem(q.judge.MIN_N, 'hkjc', 20)
    rows = [{'date': str(i), 'p': .1 + (i % 2) * .01, 'y': 1, 'cohorts': ['x']} for i in range(20)]
    assert q.evaluate(['hkjc', ['x'], 'model_under'], rows, 1)['reason'] == 'tested'
    assert q.evaluate(['hkjc', ['x'], 'model_under'], rows[:-1], 1)['p'] == 1


def test_seal_failure_isolated(monkeypatch, tmp_path):
    monkeypatch.setattr(q.judge, 'control_root', lambda: tmp_path)
    original = q.seal
    def broken(domain, *args):
        if domain == 'au':
            raise ValueError('synthetic')
        return original(domain, *args)
    monkeypatch.setattr(q, 'seal', broken)
    assert q.main(['seal', '--quarter', '2099Q1']) == 1
    data = json.loads((tmp_path / 'learning/seal_runs/2099Q1/manifest.json').read_text())
    assert data['domains']['au']['status'] == 'failed'
    assert all(data['domains'][d]['status'] == 'ok' for d in ('hkjc', 'nba', 'tennis'))


def test_atomic_failure_keeps_old(monkeypatch, tmp_path):
    path = tmp_path / 'result.json'
    q.atomic_write(path, {'old': True})
    def fail(*args):
        raise OSError('synthetic')
    monkeypatch.setattr(q.os, 'replace', fail)
    with pytest.raises(OSError):
        q.atomic_write(path, {'new': True}, force=True)
    assert json.loads(path.read_text()) == {'old': True}


def test_late_seal_marked(tmp_path):
    family = q.seal('au', '2026Q3', tmp_path, datetime(2026, 7, 2, tzinfo=timezone.utc))
    assert family['sealed_late'] is True


def test_formal_date_gate_force_isolates_ids_and_invalid_family(tmp_path, monkeypatch):
    early = datetime(2026, 10, 1, tzinfo=timezone.utc)
    rows = lambda *args: [{'date': '2026-07-01', 'p': .4, 'y': 1, 'event_id': 'x'}]
    with pytest.raises(ValueError, match='eighth day'):
        q.screen('au', '2026Q3', tmp_path, rows, early)
    class EarlyClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 10, 1, tzinfo=timezone.utc)
    with monkeypatch.context() as ctx:
        ctx.setattr(q, 'datetime', EarlyClock)
        ctx.setattr(q.judge, 'control_root', lambda: tmp_path)
        with pytest.raises(SystemExit):
            q.main(['run', '--quarter', '2026Q3'])
    assert not (tmp_path / 'learning/screens/2026Q3/manifest.json').exists()
    q.seal('au', '2026Q3', tmp_path, early)
    q.screen('au', '2026Q3', tmp_path, rows, early, force=True)
    folder = tmp_path / 'learning/screens/2026Q3'
    assert not list(folder.glob('*.json'))
    report = next((folder / 'exploratory').glob('au.explore-*.json'))
    assert (report.parent / json.loads(report.read_text())['sample']['ids_file']).exists()
    family = tmp_path / 'learning/families/au-L4-2026Q3.json'
    family.parent.mkdir(parents=True, exist_ok=True)
    family.write_text('{broken')
    with pytest.raises(ValueError, match='invalid sealed family'):
        q.screen('au', '2026Q3', tmp_path, rows, datetime(2026, 10, 8, tzinfo=timezone.utc))
    assert not (folder / 'au.json').exists()


def test_invalid_dates_removed_before_ids_and_grouping(tmp_path):
    q.seal('au', '2026Q3', tmp_path, datetime(2026, 10, 8, tzinfo=timezone.utc))
    rows = [dict(date=d, p=.4, y=1, event_id=str(i), cohorts=[]) for i, d in enumerate(
        ['2026-07-01', None, '2026-02-30', '2026-06-30', '2026-10-01', '2026-7-01'])]
    q.screen('au', '2026Q3', tmp_path, lambda *a: rows, datetime(2026, 10, 8, tzinfo=timezone.utc))
    folder = tmp_path / 'learning/screens/2026Q3'
    data = json.loads((folder / 'au.json').read_text())
    assert data['sample']['row_count'] == 1 and data['sample']['invalid_rows_removed'] == 5
    assert json.loads((folder / data['sample']['ids_file']).read_text()) == ['0']


def test_late_family_reader_flag_and_quarterly_paths(monkeypatch, tmp_path):
    now = datetime(2026, 6, 30, 14, tzinfo=timezone.utc)  # Sydney midnight July 1
    family = q.seal('au', '2026Q3', tmp_path, now)
    monkeypatch.setattr(dsl, 'control_root', lambda: tmp_path)
    assert dsl.read_family(family['family_id'], 'au') is None
    assert dsl.read_family(family['family_id'], 'au', allow_exploratory=True) == family
    path = tmp_path / 'learning/families/au-L4-2026Q3.json'
    del family['sealed_late']
    family['sha256'] = dsl.family_digest(family)
    path.write_text(json.dumps(family))
    assert dsl.read_family(family['family_id'], 'au') is None
    q.screen('au', '2026Q3', tmp_path, lambda *a: [], datetime(2026, 10, 8, tzinfo=timezone.utc))
    assert json.loads((tmp_path / 'learning/screens/2026Q3/au.json').read_text())['exploratory']
    for flag in (False, 'true', 1):
        family['sealed_late'] = flag
        family['sha256'] = dsl.family_digest(family)
        path.write_text(json.dumps(family))
        assert dsl.read_family(family['family_id'], 'au', allow_exploratory=True) is None


@pytest.mark.parametrize('failure', ['chmod', 'ln', 'bootstrap', 'print'])
def test_installer_rolls_back_all_on_second_job_failure(tmp_path, failure):
    import os
    import subprocess
    source = Path(__file__).resolve().parents[2] / 'central_wong_choi/install_quarterly_screen.sh'
    script = tmp_path / 'repo/.agents/skills/central_wong_choi/install.sh'
    script.parent.mkdir(parents=True)
    body = source.read_text().replace('[ "$TZ_NAME" = "Australia/Sydney" ]', '[ 1 = 1 ]')
    # Simulate launchctl and failure points entirely in a temporary directory.
    overrides = '''
chmod() { if [[ "$FAIL_POINT" = chmod && "$2" = */screen.plist ]]; then return 1; fi; command chmod "$@"; }
ln() { if [[ "$FAIL_POINT" = ln && "$1" = */screen.plist ]]; then return 1; fi; command ln "$@"; }
plutil() { return 0; }
mock_launchctl() {
  print -r -- "$*" >> "$CALL_LOG"
  if [[ "$1" = "$FAIL_POINT" && "$*" = *quarterly-screen* ]]; then return 1; fi
  return 0
}
'''
    body = body.replace('set -eu', 'set -eu\n' + overrides).replace('"${WC_LAUNCHCTL_BIN:-launchctl}"', '"mock_launchctl"')
    script.write_text(body)
    agents = tmp_path / 'launch_agents'
    log = tmp_path / 'calls'
    env = dict(os.environ, WC_LAUNCH_AGENTS_DIR=str(agents), FAIL_POINT=failure, CALL_LOG=str(log))
    result = subprocess.run(['/bin/zsh', str(script)], env=env, capture_output=True, text=True)
    assert result.returncode != 0, result.stderr
    assert not list(agents.glob('*.plist')), result.stderr
    calls = log.read_text()
    assert 'bootout' in calls and 'quarterly-seal' in calls


def test_empty_sealed_family_rejected_by_reader_and_screen(monkeypatch, tmp_path):
    family = q.seal('au', '2026Q3', tmp_path, datetime(2026, 6, 20, tzinfo=timezone.utc))
    family['members'] = []
    family['sha256'] = dsl.family_digest(family)
    path = tmp_path / 'learning/families/au-L4-2026Q3.json'
    path.write_text(json.dumps(family))
    monkeypatch.setattr(dsl, 'control_root', lambda: tmp_path)
    assert dsl.read_family(family['family_id'], 'au') is None
    with pytest.raises(ValueError, match='invalid sealed family'):
        q.screen('au', '2026Q3', tmp_path, lambda *a: [], datetime(2026, 10, 8, tzinfo=timezone.utc))
    assert not (tmp_path / 'learning/screens/2026Q3/au.json').exists()


def test_installer_preserves_competing_resources_and_respects_lock(tmp_path):
    import os
    import subprocess
    source = Path(__file__).resolve().parents[2] / 'central_wong_choi/install_quarterly_screen.sh'
    script = tmp_path / 'repo/.agents/skills/central_wong_choi/install.sh'
    script.parent.mkdir(parents=True)
    overrides = """
plutil() { return 0; }
ln() { if [[ "$1" = */screen.plist ]]; then print -r -- other > "$2"; return 1; fi; command ln "$@"; }
mock_launchctl() { print -r -- "$*" >> "$CALL_LOG"; return 0; }
"""
    body = source.read_text().replace('[ "$TZ_NAME" = "Australia/Sydney" ]', '[ 1 = 1 ]')
    body = body.replace('set -eu', 'set -eu\n' + overrides).replace('"${WC_LAUNCHCTL_BIN:-launchctl}"', '"mock_launchctl"')
    script.write_text(body)
    agents = tmp_path / 'agents'
    agents.mkdir()
    log = tmp_path / 'calls'
    env = dict(os.environ, WC_LAUNCH_AGENTS_DIR=str(agents), CALL_LOG=str(log))
    lock = agents / '.quarterly-install.lock'
    lock.mkdir()
    assert subprocess.run(['/bin/zsh', str(script)], env=env, capture_output=True).returncode != 0
    assert lock.is_dir() and not log.exists()
    lock.rmdir()
    result = subprocess.run(['/bin/zsh', str(script)], env=env, capture_output=True, text=True)
    assert result.returncode != 0
    other = agents / 'com.antigravity.central-wong-choi.quarterly-screen.plist'
    assert other.read_text().strip() == 'other'
    assert 'bootout gui/' in log.read_text()
    assert not any('bootout' in line and 'quarterly-screen' in line for line in log.read_text().splitlines())
    assert not lock.exists()


def test_installer_rollback_keeps_plist_replaced_after_link(tmp_path):
    # Sol r4：ln 成功之後有人換咗同名 plist，回滾唔可以刪人哋個檔（只刪仍係今次 inode 嘅檔）。
    import os
    import subprocess
    source = Path(__file__).resolve().parents[2] / 'central_wong_choi/install_quarterly_screen.sh'
    script = tmp_path / 'repo/.agents/skills/central_wong_choi/install.sh'
    script.parent.mkdir(parents=True)
    overrides = """
plutil() { return 0; }
mock_launchctl() {
  print -r -- "$*" >> "$CALL_LOG"
  if [[ "$1" = bootstrap && "$*" = *quarterly-seal* ]]; then
    rm -f "$3"; print -r -- other > "$3"; return 1
  fi
  return 0
}
"""
    body = source.read_text().replace('[ "$TZ_NAME" = "Australia/Sydney" ]', '[ 1 = 1 ]')
    body = body.replace('set -eu', 'set -eu\n' + overrides).replace('"${WC_LAUNCHCTL_BIN:-launchctl}"', '"mock_launchctl"')
    script.write_text(body)
    agents = tmp_path / 'agents'
    env = dict(os.environ, WC_LAUNCH_AGENTS_DIR=str(agents), CALL_LOG=str(tmp_path / 'calls'))
    result = subprocess.run(['/bin/zsh', str(script)], env=env, capture_output=True, text=True)
    assert result.returncode != 0
    other = agents / 'com.antigravity.central-wong-choi.quarterly-seal.plist'
    assert other.read_text().strip() == 'other', result.stderr
    assert not (agents / 'com.antigravity.central-wong-choi.quarterly-screen.plist').exists()


def test_au_quarterly_sealed_atom_rejects_unproven_history(tmp_path, monkeypatch):
    import hashlib
    import learning_snapshot_observer as observer
    from test_learning_time_join import _fixture, _raw

    _, key, manifest, sources = _fixture('au')
    logic = json.loads(sources['Race_1_Logic.json'])
    logic['race_analysis']['distance'] = '1200m'
    horse = logic['horses']['1']
    horse['_data'] = {'track_stats_line': '2:0-0-0', 'form_quality_runs': [
        {'date': '2026-12-08', 'distance': 1600}]}
    horse['python_auto'] = {'preparation_cycle': {'as_of': '2026-12-08', 'evidence_dates': []}}
    sources['Race_1_Logic.json'] = _raw(logic)
    manifest['files'] = [{'name': n, 'sha256': hashlib.sha256(b).hexdigest()} for n, b in sources.items()]
    (tmp_path / 'manifest.json').write_bytes(_raw(manifest))
    for name, data in sources.items():
        (tmp_path / name).write_bytes(data)
    monkeypatch.setattr(observer, 'first_observation', lambda *a, **kw: None)
    for atom in ('venue:同場未上過名', 'trip:大幅縮程'):
        cohorts = q.judge.verified_quarterly_au_cohorts({atom, 'days:other'}, tmp_path, key)
        assert cohorts == {'days:other'}
        result = q.evaluate(['au', [atom], 'model_under'],
                            [{'date': '2026-12-08', 'p': .4, 'y': 1, 'cohorts': cohorts}], 1)
        assert result['n'] == 0


def test_new_au_atoms_do_not_expand_missing_old_family():
    from learning_sealed_extract import AU_NEW_ATOMS
    old = q.build_members('au', '2026Q4')
    new = q.build_members('au', '2027Q1')
    assert not any(atom in AU_NEW_ATOMS for _, cohort, _ in old for atom in cohort)
    assert all(list(q.mechanism_key('au', [atom], 'model_over')[1]) in [cohort for _, cohort, _ in new]
               for atom in AU_NEW_ATOMS)


def test_new_atoms_require_seal_and_witness_in_quarterly(tmp_path, monkeypatch):
    from learning_sealed_extract import AU_NEW_ATOMS
    import learning_snapshot_observer as observer
    from test_learning_time_join import _fixture, _raw
    import hashlib
    _, key, manifest, sources = _fixture('au')
    logic = json.loads(sources['Race_1_Logic.json'])
    logic['horses']['1'].update(career_race_starts=0, _data={'career_record_line': '0:0-0-0'})
    sources['Race_1_Logic.json'] = _raw(logic)
    manifest['files'] = [{'name': n, 'sha256': hashlib.sha256(b).hexdigest()} for n, b in sources.items()]
    (tmp_path / 'manifest.json').write_bytes(_raw(manifest))
    for name, data in sources.items():
        (tmp_path / name).write_bytes(data)
    labels = set(AU_NEW_ATOMS) | {'days:other'}
    assert q.judge.verified_quarterly_au_cohorts(labels, None, key) == {'days:other'}
    monkeypatch.setattr(observer, 'first_observation', lambda *args, **kwargs: None)
    assert q.judge.verified_quarterly_au_cohorts(labels, tmp_path, key) == {'days:other'}


def test_old_quarter_hash_ignores_new_atoms(tmp_path):
    from learning_sealed_extract import AU_NEW_ATOMS
    now = datetime(2027, 1, 10, tzinfo=timezone.utc)
    base = {'date': '2026-12-08', 'y': 1, 'p': .4, 'event_id': 'x', 'cohorts': {'days:other'}}
    for root in ('a', 'b'):
        q.seal('au', '2026Q4', tmp_path / root, datetime(2026, 9, 1, tzinfo=timezone.utc))
    q.screen('au', '2026Q4', tmp_path / 'a', lambda *args: [base], now)
    q.screen('au', '2026Q4', tmp_path / 'b', lambda *args: [dict(base, cohorts=base['cohorts'] | set(AU_NEW_ATOMS))], now)
    def read(root):
        return json.loads((tmp_path / root / 'learning/screens/2026Q4/au.json').read_text())
    assert read('a')['input_sha256'] == read('b')['input_sha256']
    assert read('a')['results'] == read('b')['results']


def test_presealed_family_hash_ignores_later_atom(tmp_path):
    from learning_sealed_extract import AU_NEW_ATOMS
    for name in ('a', 'b'):
        root = tmp_path / name
        family = q.seal('au', '2027Q1', root, datetime(2026, 12, 1, tzinfo=timezone.utc))
        new_members = {q.mechanism_key('au', [a], 'model_over')[1][0] for a in AU_NEW_ATOMS}
        family['members'] = [m for m in family['members'] if not set(m[1]) & new_members]
        family['sha256'] = dsl.family_digest(family)
        (root / 'learning/families/au-L4-2027Q1.json').write_text(json.dumps(family))
        row = {'date': '2027-01-08', 'y': 1, 'p': .4, 'event_id': 'x', 'cohorts': {'days:other'}}
        if name == 'b': row['cohorts'].update(AU_NEW_ATOMS)
        q.screen('au', '2027Q1', root, lambda *args: [row], datetime(2027, 4, 10, tzinfo=timezone.utc))
    def read(name): return json.loads((tmp_path / name / 'learning/screens/2027Q1/au.json').read_text())
    assert read('a')['input_sha256'] == read('b')['input_sha256']
    assert read('a')['results'] == read('b')['results']


def test_batch_witness_rows_do_not_reread(monkeypatch):
    import learning_snapshot_observer as observer
    calls = []
    def observations(**kwargs):
        calls.append(1)
        return [] if len(calls) == 1 else [{'event': 'observe', 'domain': 'au', 'manifest_sha256': 'x', 'path': 'p', 'observed_at': '2026-12-08T02:01:00+00:00'}]
    monkeypatch.setattr(observer, 'verified_observations', observations)
    with observer.observation_batch():
        for _ in range(2):
            assert observer.first_observation('au', 'x', '2026-12-08T04:00:00+00:00', decision_at='2026-12-08T02:00:00+00:00') is None
    assert len(calls) == 2


def test_batch_fixes_observations_and_offline_aborts_screen(tmp_path, monkeypatch):
    q.seal('au', '2026Q4', tmp_path, datetime(2026, 9, 1, tzinfo=timezone.utc))
    import learning_snapshot_observer as observer
    calls = []
    def observations(**kwargs):
        calls.append(1)
        return [] if len(calls) == 1 else [{'event': 'observe', 'domain': 'au', 'manifest_sha256': 'x', 'path': 'p', 'observed_at': '2026-12-08T02:01:00+00:00'}]
    monkeypatch.setattr(observer, 'verified_observations', observations)
    with observer.observation_batch():
        for _ in range(2):
            assert observer.first_observation('au', 'x', '2026-12-08T04:00:00+00:00', decision_at='2026-12-08T02:00:00+00:00') is None
    assert len(calls) == 2
    def offline(*args): raise observer.WitnessOffline('retry')
    with pytest.raises(observer.WitnessOffline):
        q.screen('au', '2026Q4', tmp_path, offline, datetime(2027, 1, 10, tzinfo=timezone.utc))
    assert not list((tmp_path / 'learning/screens').rglob('*.json'))


def test_offline_during_batch_aborts_without_screen_output(tmp_path, monkeypatch):
    q.seal('au', '2026Q4', tmp_path, datetime(2026, 9, 1, tzinfo=timezone.utc))
    import learning_snapshot_observer as observer
    calls = []
    def observations(**kwargs):
        calls.append(1)
        if len(calls) > 1:
            raise observer.WitnessOffline('retry')
        return []
    monkeypatch.setattr(observer, 'verified_observations', observations)
    def rows(*args):
        with observer.observation_batch():
            observer.first_observation('au', 'x', '2026-12-08T04:00:00+00:00', decision_at='2026-12-08T02:00:00+00:00')
        return []
    with pytest.raises(observer.WitnessOffline):
        q.screen('au', '2026Q4', tmp_path, rows, datetime(2027, 1, 10, tzinfo=timezone.utc))
    assert not list((tmp_path / 'learning/screens').rglob('*.json'))


def test_batch_rejects_conflict_that_appears_before_close(monkeypatch):
    import learning_snapshot_observer as obs
    calls = iter([[], [{'event': 'conflict', 'domain': 'au', 'path': 'x'}]])
    monkeypatch.setattr(obs, 'verified_observations', lambda **_: next(calls))
    with pytest.raises(obs.WitnessChanged):
        with obs.observation_batch():
            obs._BATCH_ROWS.get().append(obs.verified_observations())


def test_family_without_new_atoms_skips_witness(monkeypatch):
    import learning_sealed_extract as ext
    def offline(*a, **k):
        raise AssertionError('witness must not be touched')
    monkeypatch.setattr(ext, 'verified_au_atoms', offline)
    atom = sorted(ext.AU_NEW_ATOMS)[0]
    key = {'meeting': 'm', 'race': 1, 'horse_no': 1}
    got = q.judge.verified_quarterly_au_cohorts({atom, 'days:other'}, None, key, allowed=frozenset())
    assert got == {'days:other'}


def test_hkjc_quarterly_atoms_are_witnessed_and_frozen(tmp_path, monkeypatch):
    import hashlib
    from datetime import datetime, timezone
    import learning_snapshot_observer as observer
    from test_learning_time_join import _fixture, _raw

    _, key, manifest, sources = _fixture('hkjc')
    logic = json.loads(sources['Race_1_Logic.json'])
    logic['horses']['1']['barrier'] = 1
    sources['Race_1_Logic.json'] = _raw(logic)
    manifest['files'] = [{'name': n, 'sha256': hashlib.sha256(b).hexdigest()} for n, b in sources.items()]
    (tmp_path / 'manifest.json').write_bytes(_raw(manifest))
    for name, raw in sources.items():
        (tmp_path / name).write_bytes(raw)
    monkeypatch.setattr(observer, 'first_observation', lambda *a, **k: datetime(2026, 12, 8, 2, 30, tzinfo=timezone.utc))
    read = lambda: q.judge.verified_quarterly_hkjc_cohorts({'days:隔 36–89 日'}, tmp_path, key)
    assert read() == {'draw:1檔', 'days:隔 36–89 日'}
    (tmp_path / 'future.json').write_text('{"barrier": 12}')
    assert read() == {'draw:1檔', 'days:隔 36–89 日'}
    monkeypatch.setattr(observer, 'first_observation', lambda *a, **k: None)
    assert read() == set()
    def offline(*args, **kwargs):
        raise observer.WitnessOffline('offline')
    monkeypatch.setattr(observer, 'first_observation', offline)
    with pytest.raises(observer.WitnessOffline):
        read()


def test_hkjc_family_scope_skips_unneeded_witness(tmp_path, monkeypatch):
    import learning_sealed_extract as ext
    monkeypatch.setattr(ext, 'validate_sealed_extract', lambda *a, **k: pytest.fail('unneeded witness'))
    key = {'meeting': 'm', 'race': 1, 'horse_no': 1}
    assert q.judge.verified_quarterly_hkjc_cohorts(
        {'draw:1檔', 'other'}, tmp_path, key, allowed=frozenset()) == {'other'}


def test_hkjc_quarter_boundary_uses_hong_kong_time():
    instant = datetime(2026, 12, 31, 14, 0, tzinfo=timezone.utc)
    assert q.make_family('hkjc', '2027Q1', instant)['sealed_late'] is False
    assert q.make_family('au', '2027Q1', instant)['sealed_late'] is True
    with pytest.raises(ValueError, match='not ended'):
        q.screen('hkjc', '2026Q4', now=instant, force=True)


def test_rows_for_hkjc_scopes_sealed_atoms(monkeypatch):
    seen = {}
    monkeypatch.setattr(q.judge, 'racing_rows', lambda d, s, u, **kw: seen.setdefault('kw', kw) and [])
    q.judge.rows_for('hkjc', '2026-12-01', '2026-12-08', needed=frozenset())
    assert seen['kw'] == {'sealed_hkjc_atoms': frozenset()}


def test_register_hkjc_born_uses_hong_kong_date(monkeypatch, tmp_path):
    import review_ai
    captured = {}
    monkeypatch.setattr(review_ai, 'ledger_path', lambda: tmp_path / 'h.jsonl')
    monkeypatch.setattr(review_ai, '_register_locked', lambda path, domain, day, born, *a: captured.setdefault('born', born) and 0)
    from datetime import datetime
    from zoneinfo import ZoneInfo
    review_ai.register('hkjc', '2026-12-01', [])
    assert captured['born'] == datetime.now(ZoneInfo('Asia/Hong_Kong')).date().isoformat()


def test_one_domain_not_due_does_not_block_others(monkeypatch, tmp_path):
    from datetime import datetime, timezone
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            # 悉尼已過到期日，香港仲未（2026-10-07 14:30Z：悉尼 10-08 01:30，香港 10-07 22:30）
            return cls(2026, 10, 7, 14, 30, tzinfo=timezone.utc)
    ran = []
    monkeypatch.setattr(q, 'datetime', Clock)
    monkeypatch.setattr(q.judge, 'control_root', lambda: tmp_path)
    monkeypatch.setattr(q, 'screen', lambda d, *a, **k: ran.append(d) or 'skipped')
    q.main(['run', '--quarter', '2026Q3'])
    assert 'hkjc' not in ran and 'au' in ran


@pytest.mark.parametrize('force', [False, True])
def test_exploration_missing_family_does_not_construct_members(tmp_path, monkeypatch, force):
    def forbidden(*args):
        pytest.fail('missing historical family must not be reconstructed')
    monkeypatch.setattr(q, 'make_family', forbidden)
    result = q.screen('au', '2026Q3', tmp_path, lambda *args: pytest.fail('must skip rows'),
                      datetime(2026, 10, 8, tzinfo=timezone.utc), force=force)
    assert result == 'missing_family'
    assert not list(tmp_path.rglob('*.json'))


def test_au_judge_requests_verified_atoms(monkeypatch):
    calls = []
    monkeypatch.setattr(q.judge, 'racing_rows', lambda *a, **kw: calls.append(kw) or [])
    q.judge.rows_for('au', '2026-01-01', '2026-01-02', needed={'trip:大幅縮程'})
    assert calls == [{'sealed_au_atoms': frozenset({'trip:大幅縮程'})}]


@pytest.mark.parametrize('force', [False, True])
def test_cli_reports_missing_family(tmp_path, monkeypatch, capsys, force):
    monkeypatch.setattr(q.judge, 'control_root', lambda: tmp_path)
    args = ['run', '--quarter', '2026Q3', '--domain', 'au']
    if force: args.append('--force')
    assert q.main(args) == 0
    assert "'status': 'missing_family'" in capsys.readouterr().out
    if not force:
        manifest = json.loads((tmp_path / 'learning/screens/2026Q3/manifest.json').read_text())
        assert manifest['domains']['au']['status'] == 'missing_family'
