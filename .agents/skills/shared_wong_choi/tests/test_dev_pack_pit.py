"""Synthetic tests for dev_pack_pit.py (PR2a/PR2b), including AU adapter & 7 future-append regressions."""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parents[1]
REPO = HERE.parents[2]
for _p in (str(HERE), str(REPO)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import dev_pack_pit as pit  # noqa: E402
import wongchoi_paths  # noqa: E402

H_A = 'a' * 64
H_B = 'b' * 64
H_C = 'c' * 64


def _lineage_entry(**overrides):
    row = {
        'race_id': '2026-08-05|Randwick|1',
        'participant_id': 'H1',
        'field': 'days_since_last',
        'source_sha256': H_A,
        'source_version': 'v1',
        'available_at': '2026-08-05T01:00:00+00:00',
        'decision_at': '2026-08-05T02:00:00+00:00',
        'start_at': '2026-08-05T03:00:00+00:00',
        'transform_sha256': H_B,
        'value_digest': H_C,
    }
    row.update(overrides)
    return row


def test_verify_feature_lineage_unsupported_by_default():
    assert pit.SUPPORTED_PIT_DOMAINS == ()
    assert pit.DIAGNOSTIC_PIT_DOMAINS == frozenset({'au'})
    for domain in ('hkjc', 'nba', 'tennis'):
        res = pit.verify_feature_lineage([_lineage_entry()], domain=domain)
        assert res['status'] == 'unsupported' and res['verified'] is False
    # AU adapter is enabled diagnostically and fails closed when DB/snapshots are missing
    au_res = pit.verify_feature_lineage([_lineage_entry()], domain='au')
    assert au_res['status'] == 'blocked' and au_res['verified'] is False
    assert au_res['reason'] == 'au_formguide_db_missing'
    assert au_res['result_type'] == 'pit_result'


def test_verify_feature_lineage_time_bounds_and_forbidden_fields():
    # Valid (including available_at == decision_at)
    res = pit.verify_feature_lineage(
        [_lineage_entry(available_at='2026-08-05T02:00:00+00:00', decision_at='2026-08-05T02:00:00+00:00')],
        domain='au',
        allow_generic=True,
    )
    assert res['verified'] is True

    # decision_at == start_at MUST fail (strict <)
    res = pit.verify_feature_lineage(
        [_lineage_entry(decision_at='2026-08-05T03:00:00+00:00', start_at='2026-08-05T03:00:00+00:00')],
        domain='au',
        allow_generic=True,
    )
    assert not res['verified'] and res['reason'] == 'decision_not_before_start'

    # available_at > decision_at MUST fail
    res = pit.verify_feature_lineage(
        [_lineage_entry(available_at='2026-08-05T02:00:01+00:00')],
        domain='au',
        allow_generic=True,
    )
    assert not res['verified'] and res['reason'] == 'available_after_decision'

    # Unknown / naive timestamp MUST fail
    res = pit.verify_feature_lineage(
        [_lineage_entry(available_at='2026-08-05T01:00:00')],
        domain='au',
        allow_generic=True,
    )
    assert not res['verified'] and res['reason'] == 'invalid_or_unknown_timestamp'

    # Post-race / current odds proxy forbidden
    for bad_field in ('pos', 'sp', 'current_odds', 'bsp'):
        res = pit.verify_feature_lineage([_lineage_entry(field=bad_field)], domain='au', allow_generic=True)
        assert not res['verified'] and res['reason'] == 'forbidden_result_field'

    # mtime / post_hoc_seal / date_only insufficient
    for basis in ('mtime', 'post_hoc_seal', 'date_only'):
        res = pit.verify_feature_lineage([_lineage_entry(source_basis=basis)], domain='au', allow_generic=True)
        assert not res['verified'] and res['reason'] == 'insufficient_availability_proof'

    # Cross-timezone UTC comparison: 12:00+10:00 == 02:00Z < 13:01+11:00 (02:01Z)
    res = pit.verify_feature_lineage(
        [_lineage_entry(
            available_at='2026-08-05T11:30:00+10:00',
            decision_at='2026-08-05T12:00:00+10:00',
            start_at='2026-08-05T13:01:00+11:00',
        )],
        domain='au',
        allow_generic=True,
    )
    assert res['verified'] is True


def test_dst_ambiguous_and_nonexistent_local_times_rejected():
    # Sydney DST fallback: 2026-04-05 02:30 occurs twice
    with pytest.raises(ValueError, match='ambiguous DST'):
        pit.parse_local_timestamp_utc('2026-04-05T02:30:00', 'Australia/Sydney')
    # Sydney DST spring forward: 2026-10-04 02:30 never exists
    with pytest.raises(ValueError, match='nonexistent DST'):
        pit.parse_local_timestamp_utc('2026-10-04T02:30:00', 'Australia/Sydney')
    # Normal Sydney winter time -> UTC (+10:00)
    utc_dt, tz = pit.parse_local_timestamp_utc('2026-08-05T12:00:00', 'Australia/Sydney')
    assert utc_dt.isoformat() == '2026-08-05T02:00:00+00:00' and tz == 'Australia/Sydney'


def test_attack_aware_datetime_dst_gap_and_fold_rejected():
    """Attack 4: tz-aware datetime with nonexistent or ambiguous DST time must be rejected."""
    from datetime import datetime
    from zoneinfo import ZoneInfo

    syd = ZoneInfo('Australia/Sydney')
    gap_dt = datetime(2026, 10, 4, 2, 30, tzinfo=syd)
    with pytest.raises(ValueError, match='nonexistent DST'):
        pit.parse_timestamp_utc(gap_dt)
    ok, reason, _ = pit.check_pit_order(
        gap_dt,
        datetime(2026, 10, 4, 4, 0, tzinfo=syd),
        datetime(2026, 10, 4, 5, 0, tzinfo=syd),
    )
    assert not ok and reason == 'invalid_or_unknown_timestamp'
    res = pit.verify_feature_lineage(
        [_lineage_entry(
            available_at=gap_dt,
            decision_at=datetime(2026, 10, 4, 4, 0, tzinfo=syd),
            start_at=datetime(2026, 10, 4, 5, 0, tzinfo=syd),
        )],
        domain='au',
        allow_generic=True,
    )
    assert not res['verified'] and res['reason'] == 'invalid_or_unknown_timestamp'

    for fold in (0, 1):
        ambig_dt = datetime(2026, 4, 5, 2, 30, tzinfo=syd, fold=fold)
        with pytest.raises(ValueError, match='ambiguous DST'):
            pit.parse_timestamp_utc(ambig_dt)
        ok, reason, _ = pit.check_pit_order(
            ambig_dt,
            datetime(2026, 4, 5, 4, 0, tzinfo=syd),
            datetime(2026, 4, 5, 5, 0, tzinfo=syd),
        )
        assert not ok and reason == 'invalid_or_unknown_timestamp'

    valid_dt = datetime(2026, 8, 5, 12, 0, tzinfo=syd)
    utc_dt, tz = pit.parse_timestamp_utc(valid_dt)
    assert utc_dt.isoformat() == '2026-08-05T02:00:00+00:00' and tz == 'Australia/Sydney'


def test_verify_snapshot_bundle_and_archive_offline(tmp_path):
    meeting = tmp_path / '2026-08-05 Randwick'
    snap = meeting / '_prediction_snapshots'
    snap.mkdir(parents=True)
    payload = b'{"horse":1}'
    (snap / 'race1.json').write_bytes(payload)
    manifest = {
        'event_start': '2026-08-05T03:00:00+00:00',
        'decision_at': '2026-08-05T02:00:00+00:00',
        'files': [{'path': 'race1.json', 'sha256': hashlib.sha256(payload).hexdigest()}],
    }
    (snap / 'manifest.json').write_text(json.dumps(manifest))

    res = pit.verify_snapshot_bundle(
        meeting,
        domain='au',
        observer=lambda *a, **k: '2026-08-05T01:55:00+00:00',
    )
    assert res['verified'] is True

    # Exact decision_at boundary (<=) allowed
    res_eq = pit.verify_snapshot_bundle(
        meeting,
        domain='au',
        observer=lambda *a, **k: '2026-08-05T02:00:00+00:00',
    )
    assert res_eq['verified'] is True

    # Missing independent witness blocked
    res = pit.verify_snapshot_bundle(meeting, domain='au', observer=lambda *a, **k: None)
    assert not res['verified'] and res['reason'] == 'missing_independent_witness'

    # Witness after decision_at blocked (even if before start_at)
    res = pit.verify_snapshot_bundle(
        meeting, domain='au', observer=lambda *a, **k: '2026-08-05T02:10:00+00:00',
    )
    assert not res['verified'] and res['reason'] == 'witness_after_decision'

    # Witness after start blocked
    res = pit.verify_snapshot_bundle(
        meeting, domain='au', observer=lambda *a, **k: '2026-08-05T03:00:00+00:00',
    )
    assert not res['verified'] and res['reason'] in ('witness_after_decision', 'witness_not_before_start')

    # Tampered file SHA blocked
    (snap / 'race1.json').write_bytes(b'{"horse":2}')
    res = pit.verify_snapshot_bundle(
        meeting, domain='au', observer=lambda *a, **k: '2026-08-05T01:55:00+00:00',
    )
    assert not res['verified'] and res['reason'] == 'snapshot_file_sha_mismatch'

    # Offloaded archive offline mapped to blocked
    off_meeting = tmp_path / '2026-08-06 Randwick'
    off_meeting.mkdir()
    (off_meeting / f'_prediction_snapshots{wongchoi_paths.SNAPSHOT_OFFLOAD_SUFFIX}').write_text(
        json.dumps({'archive_relpath': '2026-08-06 Randwick/_prediction_snapshots'})
    )
    res = pit.verify_snapshot_bundle(off_meeting, domain='au', archive_root=tmp_path / 'missing_archive')
    assert not res['verified'] and res['reason'] == 'snapshot_archive_offline'


# ---------------------------------------------------------------- 7 synthetic future-append leak regressions

def _mk_synthetic_case(name: str):
    """Return (leaky_builder, safe_builder, base_inputs, future_inputs, control_inputs)."""
    cutoff = '2026-08-05'
    if name == 'au_whole_page_cumulative':
        base = [{'date': '2026-08-01', 'id': 'H1', 'wins': 1}, {'date': '2026-08-04', 'id': 'H1', 'wins': 1}]
        future = base + [{'date': '2026-08-06', 'id': 'H1', 'wins': 1}]
        control = [{'date': '2026-08-01', 'id': 'H1', 'wins': 2}, {'date': '2026-08-04', 'id': 'H1', 'wins': 1}]
        leaky = lambda rows: {'H1': {'cum_wins': sum(r['wins'] for r in rows)}}
        safe = lambda rows: {'H1': {'cum_wins': sum(r['wins'] for r in rows if r['date'] < cutoff)}}
    elif name == 'au_ly_latest_cache':
        base = {'as_of': '2026-08-04', 'ly_cache': {'H1': 80}}
        future = {'as_of': '2026-08-04', 'ly_cache': {'H1': 92}, 'snapshot_ly': {'H1': 80}}
        control = {'as_of': '2026-08-04', 'ly_cache': {'H1': 75}, 'snapshot_ly': {'H1': 75}}
        leaky = lambda d: {'H1': {'ly': d['ly_cache']['H1']}}
        safe = lambda d: {'H1': {'ly': d.get('snapshot_ly', d['ly_cache'])['H1']}}
    elif name == 'au_full_history_draw_matrix':
        base = [{'date': '2026-07-10', 'draw': 1, 'win': 1}]
        future = base + [{'date': '2026-08-10', 'draw': 1, 'win': 0}]
        control = [{'date': '2026-07-10', 'draw': 1, 'win': 0}]
        leaky = lambda rows: {'draw1': {'rate': sum(r['win'] for r in rows) / len(rows)}}
        safe = lambda rows: {'draw1': {'rate': sum(r['win'] for r in rows if r['date'] < cutoff)
                                       / len([r for r in rows if r['date'] < cutoff])}}
    elif name == 'au_undated_jockey_trainer_tier':
        base = [{'date': '2026-07-01', 'tier': 'B'}, {'date': None, 'tier': 'A'}]
        future = base + [{'date': '2026-08-09', 'tier': 'S'}]
        control = [{'date': '2026-07-01', 'tier': 'C'}, {'date': None, 'tier': 'A'}]
        leaky = lambda rows: {'J1': {'tier': rows[-1]['tier']}}
        safe = lambda rows: {'J1': {'tier': [r for r in rows if r['date'] and r['date'] < cutoff][-1]['tier']}}
    elif name == 'hkjc_formguide_untruncated_date':
        cutoff = '2023-01-01'
        base = [{'date': '2022-10-01', 'rating': 60}]
        future = base + [{'date': '2023-05-01', 'rating': 72}]
        control = [{'date': '2022-10-01', 'rating': 55}]
        leaky = lambda rows: {'H1': {'max_rating': max(r['rating'] for r in rows)}}
        safe = lambda rows: {'H1': {'max_rating': max(r['rating'] for r in rows if r['date'] < cutoff)}}
    elif name == 'hkjc_current_tier_small_sample_prior':
        cutoff = '2023-01-01'
        base = [{'date': '2022-09-01', 'prior': 0.12}]
        future = base + [{'date': '2025-01-01', 'prior': 0.25}]
        control = [{'date': '2022-09-01', 'prior': 0.08}]
        leaky = lambda rows: {'J1': {'prior': rows[-1]['prior']}}
        safe = lambda rows: {'J1': {'prior': [r for r in rows if r['date'] < cutoff][-1]['prior']}}
    elif name == 'hkjc_missing_date_allows_current_master':
        base = {'as_of': None, 'master_rating': 70, 'fallback': None}
        future = {'as_of': None, 'master_rating': 88, 'fallback': None}
        control = {'as_of': '2026-08-01', 'master_rating': 65, 'fallback': None}
        leaky = lambda d: {'H1': {'rating': d['master_rating']}}
        safe = lambda d: {'H1': {'rating': d['master_rating'] if d['as_of'] and d['as_of'] < cutoff else d['fallback']}}
    else:
        raise AssertionError(name)
    return leaky, safe, base, future, control


ALL_SEVEN_CHECKS = pit.KNOWN_LEAK_CHECKS['au'] + pit.KNOWN_LEAK_CHECKS['hkjc']


@pytest.mark.parametrize('check_name', ALL_SEVEN_CHECKS)
def test_seven_future_append_regressions(check_name):
    assert len(ALL_SEVEN_CHECKS) == 7
    leaky, safe, base, future, control = _mk_synthetic_case(check_name)
    # Leaky builder MUST be caught
    bad = pit.check_future_invariance(leaky, base, future, control_inputs=control, label=check_name)
    assert not bad['verified'] and bad['reason'] == 'future_leak_detected'
    # Safe builder MUST pass with positive control
    good = pit.check_future_invariance(safe, base, future, control_inputs=control, label=check_name)
    assert good['verified'] is True and good['positive_control_ok'] is True


def test_positive_control_failure_and_roster_change_and_none_vs_missing():
    # Constant builder fails positive control
    res = pit.check_future_invariance(
        lambda x: {'H1': {'v': 1}},
        base_inputs=1,
        future_inputs=2,
        control_inputs=3,
    )
    assert not res['verified'] and res['reason'] == 'positive_control_failed'

    # Positive control that only adds an unrelated extra key MUST fail
    res_extra = pit.check_future_invariance(
        lambda x: {'H1': {'v': 1}} if x == 'base' else {'H1': {'v': 1}, 'UNRELATED': {'v': 99}},
        base_inputs='base',
        future_inputs='base',
        control_inputs='control',
    )
    assert not res_extra['verified'] and res_extra['reason'] == 'positive_control_failed'

    # Missing key vs explicit None MUST be detected
    res = pit.check_future_invariance(
        lambda x: {'H1': {'v': None}} if x else {'H1': {}},
        base_inputs=True,
        future_inputs=False,
    )
    assert not res['verified'] and res['reason'] == 'future_leak_detected'

    # Post-hoc roster deletion detected
    res = pit.check_future_invariance(
        lambda x: {'H1': {'v': 1}, 'H2': {'v': 2}} if x else {'H1': {'v': 1}},
        base_inputs=True,
        future_inputs=False,
    )
    assert not res['verified'] and res['reason'] == 'future_leak_detected'


def _create_au_formguide_db(db_path: Path, *, observed_at_utc: str, sha256: str, history_sha256: str) -> None:
    import sqlite3

    with sqlite3.connect(db_path) as db:
        db.execute("""CREATE TABLE formguide_versions (
            id INTEGER PRIMARY KEY, meeting_date TEXT NOT NULL, venue TEXT NOT NULL,
            race_number TEXT NOT NULL, source_file TEXT NOT NULL,
            sha256 TEXT NOT NULL, history_sha256 TEXT NOT NULL,
            observed_at_utc TEXT NOT NULL, content BLOB NOT NULL,
            provenance TEXT NOT NULL DEFAULT 'captured')""")
        db.execute(
            "INSERT INTO formguide_versions "
            "(meeting_date, venue, race_number, source_file, sha256, history_sha256, observed_at_utc, content) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            ('2026-08-05', 'Randwick', '1', '/tmp/fg.md', sha256, history_sha256, observed_at_utc, b'fg'),
        )
        db.commit()


def test_au_verify_feature_lineage_formguide_and_snapshot(tmp_path):
    """PR2b AU PIT adapter verifies Formguide source/history SHA and prediction snapshot bundle."""
    db_path = tmp_path / 'AU_Formguide_First_Seen.sqlite'
    src_sha = '1' * 64
    hist_sha = '2' * 64
    _create_au_formguide_db(
        db_path,
        observed_at_utc='2026-08-05T01:30:00+00:00',
        sha256=src_sha,
        history_sha256=hist_sha,
    )

    meeting = tmp_path / '2026-08-05 Randwick'
    snap = meeting / '_prediction_snapshots'
    snap.mkdir(parents=True)
    payload = b'{"horse":"H1"}'
    (snap / 'race1.json').write_bytes(payload)
    (snap / 'manifest.json').write_text(json.dumps({
        'event_start': '2026-08-05T03:00:00+00:00',
        'decision_at': '2026-08-05T02:00:00+00:00',
        'files': [{'path': 'race1.json', 'sha256': hashlib.sha256(payload).hexdigest()}],
    }))

    entry = _lineage_entry(
        source_sha256=src_sha,
        history_sha256=hist_sha,
        available_at='2026-08-05T01:30:00+00:00',
        decision_at='2026-08-05T02:00:00+00:00',
        start_at='2026-08-05T03:00:00+00:00',
    )
    ok_obs = lambda *a, **k: '2026-08-05T01:55:00+00:00'

    # Valid AU lineage with matching Formguide source/history SHA + witnessed snapshot (<= decision_at)
    res = pit.verify_feature_lineage(
        [entry],
        domain='au',
        formguide_db_path=db_path,
        snapshot_meeting_dirs={'2026-08-05|Randwick': meeting},
        observer=ok_obs,
    )
    assert res['status'] == 'verified' and res['verified'] is True
    assert res['result_type'] == 'pit_result'
    assert res['au_diagnostics']['formguide_first_seen']['matched'] == 1
    assert res['au_diagnostics']['snapshots']['verified'] == 1

    # Witness observed AFTER decision_at MUST be blocked even though before start_at
    res_post_dec = pit.verify_feature_lineage(
        [entry],
        domain='au',
        formguide_db_path=db_path,
        snapshot_meeting_dirs={'2026-08-05|Randwick': meeting},
        observer=lambda *a, **k: '2026-08-05T02:10:00+00:00',
    )
    assert not res_post_dec['verified'] and 'witness_after_decision' in {e['reason'] for e in res_post_dec['errors']}

    # Source SHA mismatch blocked
    bad_src = dict(entry, source_sha256='9' * 64)
    res_src = pit.verify_feature_lineage(
        [bad_src], domain='au', formguide_db_path=db_path,
        snapshot_meeting_dirs={'2026-08-05|Randwick': meeting}, observer=ok_obs,
    )
    assert not res_src['verified'] and 'au_formguide_source_sha_mismatch' in {e['reason'] for e in res_src['errors']}

    # History SHA mismatch blocked
    bad_hist = dict(entry, history_sha256='8' * 64)
    res_hist = pit.verify_feature_lineage(
        [bad_hist], domain='au', formguide_db_path=db_path,
        snapshot_meeting_dirs={'2026-08-05|Randwick': meeting}, observer=ok_obs,
    )
    assert not res_hist['verified'] and 'au_formguide_history_sha_mismatch' in {e['reason'] for e in res_hist['errors']}

    # Missing history SHA blocked
    no_hist = dict(entry)
    del no_hist['history_sha256']
    res_no_hist = pit.verify_feature_lineage(
        [no_hist], domain='au', formguide_db_path=db_path,
        snapshot_meeting_dirs={'2026-08-05|Randwick': meeting}, observer=ok_obs,
    )
    assert not res_no_hist['verified'] and 'au_formguide_history_sha_missing' in {e['reason'] for e in res_no_hist['errors']}

    # Formguide version observed after decision_at is NOT visible at cutoff
    late_db = tmp_path / 'late.sqlite'
    _create_au_formguide_db(
        late_db,
        observed_at_utc='2026-08-05T02:30:00+00:00',
        sha256=src_sha,
        history_sha256=hist_sha,
    )
    res_late = pit.verify_feature_lineage(
        [entry], domain='au', formguide_db_path=late_db,
        snapshot_meeting_dirs={'2026-08-05|Randwick': meeting}, observer=ok_obs,
    )
    assert not res_late['verified'] and 'au_formguide_version_not_visible_at_cutoff' in {e['reason'] for e in res_late['errors']}

    # Missing independent snapshot witness blocked
    res_nowit = pit.verify_feature_lineage(
        [entry], domain='au', formguide_db_path=db_path,
        snapshot_meeting_dirs={'2026-08-05|Randwick': meeting}, observer=lambda *a, **k: None,
    )
    assert not res_nowit['verified'] and 'missing_independent_witness' in {e['reason'] for e in res_nowit['errors']}

    # Offloaded snapshot archive offline mapped to blocked via prediction_snapshot_dir()
    off_meeting = tmp_path / '2026-08-05 Randwick Off'
    off_meeting.mkdir()
    (off_meeting / f'_prediction_snapshots{wongchoi_paths.SNAPSHOT_OFFLOAD_SUFFIX}').write_text(
        json.dumps({'archive_relpath': '2026-08-05 Randwick/_prediction_snapshots'})
    )
    res_off = pit.verify_feature_lineage(
        [entry], domain='au', formguide_db_path=db_path,
        snapshot_meeting_dirs={'2026-08-05|Randwick': off_meeting},
        archive_root=tmp_path / 'missing_archive', observer=ok_obs,
    )
    assert not res_off['verified'] and 'snapshot_archive_offline' in {e['reason'] for e in res_off['errors']}


def test_check_au_future_invariance_all_four_and_positive_controls():
    """PR2b runner covers all 4 AU known future-append leaks with mandatory leak-detecting positive controls."""
    safe_cases = {}
    for name in pit.KNOWN_LEAK_CHECKS['au']:
        leaky, safe, base, future, control = _mk_synthetic_case(name)
        safe_cases[name] = {
            'builder': safe,
            'leak_probe_builder': leaky,
            'base_inputs': base,
            'future_inputs': future,
            'control_inputs': control,
        }
    ok_res = pit.check_au_future_invariance(safe_cases, allow_synthetic=True)
    assert ok_res['status'] == 'verified' and ok_res['verified'] is True
    assert ok_res['synthetic'] is True
    assert set(ok_res['checks'].keys()) == set(pit.KNOWN_LEAK_CHECKS['au'])
    assert all(c['positive_control_ok'] is True for c in ok_res['checks'].values())
    assert all(c['leak_probe']['caught'] is True for c in ok_res['checks'].values())

    # PR2c: default allow_synthetic=False MUST reject synthetic builders
    res_syn_rej = pit.check_au_future_invariance(safe_cases)
    assert not res_syn_rej['verified'] and res_syn_rej['reason'] == 'synthetic_builder_rejected'

    # Missing one required check blocks
    missing_one = dict(safe_cases)
    del missing_one['au_ly_latest_cache']
    res_miss = pit.check_au_future_invariance(missing_one, allow_synthetic=True)
    assert not res_miss['verified'] and res_miss['reason'] == 'missing_au_leak_check'
    assert res_miss['missing_checks'] == ['au_ly_latest_cache']

    # Missing positive control blocks
    no_ctrl = dict(safe_cases)
    no_ctrl['au_whole_page_cumulative'] = dict(safe_cases['au_whole_page_cumulative'], control_inputs=None)
    res_no_ctrl = pit.check_au_future_invariance(no_ctrl, allow_synthetic=True)
    assert not res_no_ctrl['verified'] and res_no_ctrl['reason'] == 'positive_control_missing'

    # Missing leak probe builder blocks
    no_probe = dict(safe_cases)
    no_probe['au_whole_page_cumulative'] = dict(safe_cases['au_whole_page_cumulative'], leak_probe_builder=None)
    res_no_probe = pit.check_au_future_invariance(no_probe, allow_synthetic=True)
    assert not res_no_probe['verified'] and res_no_probe['reason'] == 'leak_probe_missing'

    # Leak probe that only adds an unrelated extra key does NOT prove leak detection
    fake_probe_cases = dict(safe_cases)
    base0 = safe_cases['au_whole_page_cumulative']['base_inputs']
    fake_probe_cases['au_whole_page_cumulative'] = dict(
        safe_cases['au_whole_page_cumulative'],
        leak_probe_builder=lambda rows: (
            {'H1': {'cum_wins': 2}} if rows == base0 else {'H1': {'cum_wins': 2}, 'UNRELATED': {'x': 1}}
        ),
    )
    res_fake_probe = pit.check_au_future_invariance(fake_probe_cases, allow_synthetic=True)
    assert not res_fake_probe['verified'] and res_fake_probe['reason'] == 'positive_control_leak_not_detected'

    # future_inputs == base_inputs (no post-decision row actually injected) MUST fail leak probe
    no_future_cases = dict(safe_cases)
    no_future_cases['au_whole_page_cumulative'] = dict(
        safe_cases['au_whole_page_cumulative'],
        future_inputs=base0,
    )
    res_no_future = pit.check_au_future_invariance(no_future_cases, allow_synthetic=True)
    assert not res_no_future['verified'] and res_no_future['reason'] == 'positive_control_leak_not_detected'

    # Each leaky builder is caught individually
    for name in pit.KNOWN_LEAK_CHECKS['au']:
        leaky, _safe, base, future, control = _mk_synthetic_case(name)
        bad_cases = dict(safe_cases)
        bad_cases[name] = {
            'builder': leaky,
            'leak_probe_builder': leaky,
            'base_inputs': base,
            'future_inputs': future,
            'control_inputs': control,
        }
        res_bad = pit.check_au_future_invariance(bad_cases, allow_synthetic=True)
        assert not res_bad['verified'] and res_bad['reason'] == 'future_leak_detected'
        assert name in res_bad['failed_checks']

    # Constant builder fails positive control
    const_cases = dict(safe_cases)
    const_cases['au_full_history_draw_matrix'] = dict(
        safe_cases['au_full_history_draw_matrix'],
        builder=lambda _rows: {'draw1': {'rate': 0.5}},
    )
    res_const = pit.check_au_future_invariance(const_cases, allow_synthetic=True)
    assert not res_const['verified'] and res_const['reason'] == 'positive_control_failed'


def test_pr2c_au_production_future_invariance_and_symlink_parent(tmp_path):
    """PR2c: real AU production builders pass invariance (default allow_synthetic=False); symlink parent rejected."""
    prod_cases = pit.build_au_production_invariance_cases(tmp_path / 'prod_inv')
    res = pit.check_au_future_invariance(prod_cases)
    assert res['status'] == 'verified' and res['verified'] is True
    assert res['synthetic'] is False
    for name, c in res['checks'].items():
        assert c['verified'] is True, name
        assert c['positive_control_ok'] is True, name
        assert c['leak_probe']['caught'] is True, name
        assert c.get('production_builder'), name

    # PR2d3: synthetic/flag-toggling leak_probe_builder MUST be rejected when allow_synthetic=False
    bad_probe_cases = dict(prod_cases)
    bad_probe_cases['au_whole_page_cumulative'] = dict(
        prod_cases['au_whole_page_cumulative'],
        leak_probe_builder=lambda inputs: {'H1': {'flag': len(inputs['runs'])}},
    )
    res_bad_probe = pit.check_au_future_invariance(bad_probe_cases)
    assert not res_bad_probe['verified'] and res_bad_probe['reason'] == 'synthetic_leak_probe_rejected'
    assert 'au_whole_page_cumulative' in res_bad_probe['failed_checks']

    # PR2d3: _au_probe_ly_latest catches a future snapshot JSONL row even when cache dict is unchanged
    ly_case = prod_cases['au_ly_latest_cache']
    ly_snap_only_future = dict(ly_case['future_inputs'], cache=ly_case['base_inputs']['cache'])
    assert pit._au_probe_ly_latest(ly_snap_only_future) != pit._au_probe_ly_latest(ly_case['base_inputs'])

    # Symlink parent directory rejected by verify_snapshot_bundle & _sha256_file
    real_snap_parent = tmp_path / 'real_meeting'
    snap = real_snap_parent / '_prediction_snapshots'
    snap.mkdir(parents=True)
    payload = b'{"horse":"H1"}'
    (snap / 'race1.json').write_bytes(payload)
    (snap / 'manifest.json').write_text(json.dumps({
        'event_start': '2026-08-05T03:00:00+00:00',
        'decision_at': '2026-08-05T02:00:00+00:00',
        'files': [{'path': 'race1.json', 'sha256': hashlib.sha256(payload).hexdigest()}],
    }))
    link_meeting = tmp_path / 'link_meeting'
    link_meeting.symlink_to(real_snap_parent)
    sym_res = pit.verify_snapshot_bundle(
        link_meeting, domain='au', observer=lambda *a, **k: '2026-08-05T01:55:00+00:00',
    )
    assert not sym_res['verified'] and sym_res['reason'] == 'snapshot_dir_invalid'

    # Symlink subdirectory inside snapshot dir rejected (no TOCTOU follow)
    real_sub = tmp_path / 'real_sub'
    real_sub.mkdir()
    (real_sub / 'sub.json').write_bytes(payload)
    (snap / 'sub').symlink_to(real_sub)
    (snap / 'manifest.json').write_text(json.dumps({
        'event_start': '2026-08-05T03:00:00+00:00',
        'decision_at': '2026-08-05T02:00:00+00:00',
        'files': [{'path': 'sub/sub.json', 'sha256': hashlib.sha256(payload).hexdigest()}],
    }))
    sub_sym_res = pit.verify_snapshot_bundle(
        real_snap_parent, domain='au', observer=lambda *a, **k: '2026-08-05T01:55:00+00:00',
    )
    assert not sub_sym_res['verified'] and sub_sym_res['reason'] == 'snapshot_file_invalid'

    with pytest.raises(OSError):
        pit._sha256_file(link_meeting / '_prediction_snapshots' / 'race1.json')


def test_pr2d_pit_formguide_db_swap_after_open_prevented(tmp_path, monkeypatch):
    """PR2d #3: Formguide DB is read strictly from the verified fd/bytes; post-open path swap cannot inject evil DB."""
    import os
    import sqlite3
    import dev_pack_verifier

    good_sha = '1' * 64
    good_hist = '2' * 64
    evil_sha = 'e' * 64
    evil_hist = 'f' * 64

    evil_db = tmp_path / 'evil.sqlite'
    _create_au_formguide_db(
        evil_db,
        observed_at_utc='2026-08-05T01:30:00+00:00',
        sha256=evil_sha,
        history_sha256=evil_hist,
    )

    meeting = tmp_path / '2026-08-05 Randwick'
    snap = meeting / '_prediction_snapshots'
    snap.mkdir(parents=True)
    payload = b'{"horse":"H1"}'
    (snap / 'race1.json').write_bytes(payload)
    (snap / 'manifest.json').write_text(json.dumps({
        'event_start': '2026-08-05T03:00:00+00:00',
        'decision_at': '2026-08-05T02:00:00+00:00',
        'files': [{'path': 'race1.json', 'sha256': hashlib.sha256(payload).hexdigest()}],
    }))
    ok_obs = lambda *a, **k: '2026-08-05T01:55:00+00:00'

    real_open = dev_pack_verifier._open_regular_nofollow
    real_connect = sqlite3.connect

    def _run_with_post_open_action(target_db: Path, action, entry: dict):
        connect_args: list[str] = []

        def _spy_open(path, *, root=None):
            fd = real_open(path, root=root)
            if Path(path) == target_db:
                action(target_db)
            return fd

        def _spy_connect(database, *args, **kwargs):
            connect_args.append(str(database))
            return real_connect(database, *args, **kwargs)

        monkeypatch.setattr(dev_pack_verifier, '_open_regular_nofollow', _spy_open)
        monkeypatch.setattr(sqlite3, 'connect', _spy_connect)
        res = pit.verify_feature_lineage(
            [entry],
            domain='au',
            formguide_db_path=target_db,
            snapshot_meeting_dirs={'2026-08-05|Randwick': meeting},
            observer=ok_obs,
        )
        return res, connect_args

    # 1. Attacker swaps db_path to evil.sqlite right after fd open and claims evil SHAs -> MUST fail closed.
    db_path = tmp_path / 'swap_attack.sqlite'
    _create_au_formguide_db(
        db_path,
        observed_at_utc='2026-08-05T01:30:00+00:00',
        sha256=good_sha,
        history_sha256=good_hist,
    )
    good_bytes = db_path.read_bytes()
    good_db_sha = hashlib.sha256(good_bytes).hexdigest()
    evil_copy = tmp_path / 'evil_copy_1.sqlite'
    evil_copy.write_bytes(evil_db.read_bytes())

    evil_entry = _lineage_entry(
        source_sha256=evil_sha,
        history_sha256=evil_hist,
        available_at='2026-08-05T01:30:00+00:00',
        decision_at='2026-08-05T02:00:00+00:00',
        start_at='2026-08-05T03:00:00+00:00',
    )
    res_evil, conn_args_evil = _run_with_post_open_action(
        db_path, lambda p: os.replace(evil_copy, p), evil_entry,
    )
    assert not res_evil['verified']
    assert 'au_formguide_source_sha_mismatch' in {e['reason'] for e in res_evil['errors']}
    assert res_evil['au_diagnostics']['formguide_first_seen']['db_sha256'] == good_db_sha
    assert all(db_path.name not in arg for arg in conn_args_evil)

    # 2. Unlinking db_path right after open still reads the already-opened good fd bytes (never reopens by path).
    unlink_db = tmp_path / 'unlinked_after_open.sqlite'
    unlink_db.write_bytes(good_bytes)
    good_entry = _lineage_entry(
        source_sha256=good_sha,
        history_sha256=good_hist,
        available_at='2026-08-05T01:30:00+00:00',
        decision_at='2026-08-05T02:00:00+00:00',
        start_at='2026-08-05T03:00:00+00:00',
    )
    res_unlink, conn_args_unlink = _run_with_post_open_action(
        unlink_db, lambda p: p.unlink(), good_entry,
    )
    assert res_unlink['verified'] is True
    assert res_unlink['au_diagnostics']['formguide_first_seen']['db_sha256'] == good_db_sha
    assert all(unlink_db.name not in arg for arg in conn_args_unlink)

    # 3. Corrupt non-SQLite file fails closed with au_formguide_db_invalid.
    bad_db = tmp_path / 'corrupt.sqlite'
    bad_db.write_bytes(b'NOT_A_VALID_SQLITE_DB')
    res_bad = pit.verify_feature_lineage(
        [good_entry],
        domain='au',
        formguide_db_path=bad_db,
        snapshot_meeting_dirs={'2026-08-05|Randwick': meeting},
        observer=ok_obs,
    )
    assert not res_bad['verified']
    assert 'au_formguide_db_invalid' in {e['reason'] for e in res_bad['errors']}
    assert pit.SUPPORTED_PIT_DOMAINS == ()


def test_pr2d_pit_formguide_wal_and_sidecars_fail_closed(tmp_path, monkeypatch):
    """PR2d fix #3: WAL-mode DBs (header bytes 18/19 == 2) and non-empty -wal/-journal sidecars fail closed."""
    import sqlite3

    src_sha = '1' * 64
    hist_sha = '2' * 64
    meeting = tmp_path / '2026-08-05 Randwick'
    snap = meeting / '_prediction_snapshots'
    snap.mkdir(parents=True)
    payload = b'{"horse":"H1"}'
    (snap / 'race1.json').write_bytes(payload)
    (snap / 'manifest.json').write_text(json.dumps({
        'event_start': '2026-08-05T03:00:00+00:00',
        'decision_at': '2026-08-05T02:00:00+00:00',
        'files': [{'path': 'race1.json', 'sha256': hashlib.sha256(payload).hexdigest()}],
    }))
    ok_obs = lambda *a, **k: '2026-08-05T01:55:00+00:00'
    entry = _lineage_entry(
        source_sha256=src_sha,
        history_sha256=hist_sha,
        available_at='2026-08-05T01:30:00+00:00',
        decision_at='2026-08-05T02:00:00+00:00',
        start_at='2026-08-05T03:00:00+00:00',
    )

    # 1. Real WAL-mode DB with an uncheckpointed write held open by a reader connection.
    wal_db = tmp_path / 'wal_uncheckpointed.sqlite'
    _create_au_formguide_db(
        wal_db,
        observed_at_utc='2026-08-05T01:30:00+00:00',
        sha256=src_sha,
        history_sha256=hist_sha,
    )
    writer = sqlite3.connect(wal_db)
    reader = sqlite3.connect(wal_db)
    try:
        writer.execute('PRAGMA journal_mode=WAL')
        writer.execute('PRAGMA wal_autocheckpoint=0')
        reader.execute('BEGIN')
        reader.execute('SELECT COUNT(*) FROM formguide_versions').fetchone()
        writer.execute(
            "INSERT INTO formguide_versions "
            "(meeting_date, venue, race_number, source_file, sha256, history_sha256, observed_at_utc, content) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            ('2026-08-05', 'Randwick', '1', '/tmp/fg2.md', 'a' * 64, 'b' * 64, '2026-08-05T01:45:00+00:00', b'fg2'),
        )
        writer.commit()
        wal_sidecar = Path(str(wal_db) + '-wal')
        assert wal_sidecar.exists() and wal_sidecar.stat().st_size > 0

        # Default (deserialize) mode rejects WAL DB with wal_present.
        res_des = pit.verify_feature_lineage(
            [entry],
            domain='au',
            formguide_db_path=wal_db,
            snapshot_meeting_dirs={'2026-08-05|Randwick': meeting},
            observer=ok_obs,
        )
        assert not res_des['verified']
        assert 'wal_present' in {e['reason'] for e in res_des['errors']}

        # Header-only WAL DB (main file copied without -wal sidecar) still fails closed on header bytes 18/19 == 2.
        wal_no_sidecar = tmp_path / 'wal_header_only.sqlite'
        wal_no_sidecar.write_bytes(wal_db.read_bytes())
        header = wal_no_sidecar.read_bytes()[:20]
        assert header[18] == 2 and header[19] == 2
        res_hdr = pit.verify_feature_lineage(
            [entry],
            domain='au',
            formguide_db_path=wal_no_sidecar,
            snapshot_meeting_dirs={'2026-08-05|Randwick': meeting},
            observer=ok_obs,
        )
        assert not res_hdr['verified']
        assert 'wal_present' in {e['reason'] for e in res_hdr['errors']}

        # Forced /dev/fd immutable fallback also rejects WAL DB with wal_present.
        monkeypatch.setattr(pit, '_MAX_INMEMORY_SQLITE_BYTES', 0)
        res_fd = pit.verify_feature_lineage(
            [entry],
            domain='au',
            formguide_db_path=wal_db,
            snapshot_meeting_dirs={'2026-08-05|Randwick': meeting},
            observer=ok_obs,
        )
        assert not res_fd['verified']
        assert 'wal_present' in {e['reason'] for e in res_fd['errors']}
    finally:
        reader.close()
        writer.close()

    # 2. Rollback-mode DB with non-empty -journal or -wal sidecar fails closed with wal_present.
    monkeypatch.setattr(pit, '_MAX_INMEMORY_SQLITE_BYTES', 256 * 1024 * 1024)
    for suffix in ('-wal', '-journal'):
        sidecar_db = tmp_path / f'sidecar_{suffix.strip("-")}.sqlite'
        _create_au_formguide_db(
            sidecar_db,
            observed_at_utc='2026-08-05T01:30:00+00:00',
            sha256=src_sha,
            history_sha256=hist_sha,
        )
        Path(str(sidecar_db) + suffix).write_bytes(b'dirty-sidecar')
        res_sc = pit.verify_feature_lineage(
            [entry],
            domain='au',
            formguide_db_path=sidecar_db,
            snapshot_meeting_dirs={'2026-08-05|Randwick': meeting},
            observer=ok_obs,
        )
        assert not res_sc['verified'], suffix
        assert 'wal_present' in {e['reason'] for e in res_sc['errors']}, suffix


def test_au_ly_probe_filters_unrelated_cache_and_snapshot(tmp_path):
    cases = pit.build_au_production_invariance_cases(tmp_path / 'cases')
    case = cases['au_ly_latest_cache']
    base = case['base_inputs']
    future_dir = tmp_path / 'unrelated'
    future_dir.mkdir()
    original = Path(base['cache_path']).parent / 'AU_Sportsbet_People_Snapshots.jsonl'
    unrelated = {'key': 'jockey|j2', 'captured_at': '2026-08-06T00:00:00+00:00',
                 'stats': {'12 Months': {'starts': 5, '1st': 3, '2nd': 0, '3rd': 0}}}
    (future_dir / original.name).write_text(original.read_text() + json.dumps(unrelated) + '\n')
    future = dict(base, cache_path=str(future_dir / 'cache.json'),
                  cache={**base['cache'], 'jockey|j2': {'stats': unrelated['stats'],
                         'fetched_at': unrelated['captured_at']}})
    assert pit._au_probe_ly_latest(base) == pit._au_probe_ly_latest(future)
    cases['au_ly_latest_cache'] = dict(case, future_inputs=future)
    result = pit.check_au_future_invariance(cases)
    assert not result['verified']
    assert result['reason'] == 'positive_control_leak_not_detected'


def test_au_ly_probe_missing_twelve_months(tmp_path):
    inputs = {'keys': ['j1'], 'cache': {'j1': {'stats': {'Career': {'starts': 10}},
              'fetched_at': '2026-08-04T00:00:00+00:00'}},
              'race_date': '2026-08-05', 'cache_path': str(tmp_path / 'cache.json')}
    assert pit._au_probe_ly_latest(inputs)['j1']['ly'] == '-'
    assert pit._au_prod_ly_latest_cache(inputs)['j1']['ly'] == '-'


def test_au_ly_rejects_symlink_snapshot_parent(tmp_path):
    real = tmp_path / 'real'
    real.mkdir()
    (real / 'AU_Sportsbet_People_Snapshots.jsonl').write_text('')
    link = tmp_path / 'link'
    link.symlink_to(real, target_is_directory=True)
    inputs = {'keys': [], 'cache': {}, 'race_date': '2026-08-05',
              'cache_path': str(link / 'cache.json')}
    for builder in (pit._au_probe_ly_latest, pit._au_prod_ly_latest_cache):
        with pytest.raises(OSError):
            builder(inputs)


def test_au_ly_probe_skips_empty_stats_like_production(tmp_path):
    """Astra PR2d3 r2：production load_as_of 略過空 stats；探針都要略過，唔可以靠改空 stats 行嘅時間製造「捉到」。"""
    cases = pit.build_au_production_invariance_cases(tmp_path / 'cases')
    base = cases['au_ly_latest_cache']['base_inputs']
    keys = list(base.get('keys') or []) + ['jockey|j2']
    with_empty = dict(base, keys=keys, cache={**base['cache'],
                      'jockey|j2': {'stats': {}, 'fetched_at': '2026-08-01T00:00:00+00:00'}})
    moved = dict(with_empty, cache={**with_empty['cache'],
                 'jockey|j2': {'stats': {}, 'fetched_at': '2026-08-09T00:00:00+00:00'}})
    out = pit._au_probe_ly_latest(with_empty)
    assert 'jockey|j2' not in out
    assert out == pit._au_probe_ly_latest(moved)
