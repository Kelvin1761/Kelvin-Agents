"""Synthetic tests for dev_pack_pit.py (PR2a), including 7 future-append regressions."""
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
    for domain in ('au', 'hkjc', 'nba', 'tennis'):
        res = pit.verify_feature_lineage([_lineage_entry()], domain=domain)
        assert res['status'] == 'unsupported' and res['verified'] is False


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
        observer=lambda *a, **k: '2026-08-05T02:10:00+00:00',
    )
    assert res['verified'] is True

    # Missing independent witness blocked
    res = pit.verify_snapshot_bundle(meeting, domain='au', observer=lambda *a, **k: None)
    assert not res['verified'] and res['reason'] == 'missing_independent_witness'

    # Witness after start blocked
    res = pit.verify_snapshot_bundle(
        meeting, domain='au', observer=lambda *a, **k: '2026-08-05T03:00:00+00:00',
    )
    assert not res['verified'] and res['reason'] == 'witness_not_before_start'

    # Tampered file SHA blocked
    (snap / 'race1.json').write_bytes(b'{"horse":2}')
    res = pit.verify_snapshot_bundle(
        meeting, domain='au', observer=lambda *a, **k: '2026-08-05T02:10:00+00:00',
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
