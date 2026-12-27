from datetime import datetime, timezone
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from guard_live_meetings import missing_meetings

NOW = datetime(2026, 12, 18, tzinfo=timezone.utc)
SHA = {'region': 'HKJC', 'date': '2026-12-20', 'venue': 'Sha Tin'}
AU = {'region': 'AU', 'date': '2026-12-18', 'venue': 'Devonport'}


def test_stale_au_snapshot_cannot_remove_live_sha_tin():
    assert missing_meetings({'meetings': [SHA]}, {'meetings': [AU]}, now=NOW) == ['HKJC 2026-12-20|Sha Tin']
    assert not missing_meetings({'meetings': [SHA]}, {'meetings': [SHA, AU]}, now=NOW)
    assert missing_meetings({'meetings': [dict(SHA, region='HK')]}, {'meetings': [AU]}, now=NOW)


def test_newer_same_platform_replaces_old_meeting():
    newer = {'region': 'HKJC', 'date': '2026-12-23', 'venue': 'Happy Valley'}
    key = f"{newer['date']}|{newer['venue']}"
    candidate = {'meetings': [newer], 'races': {key: {'races_by_analyst': {'Kelvin': [{'race_number': 1, 'horses': [{'horse_number': 1, 'horse_name': '浪漫勇士'}]}]}}}}
    assert not missing_meetings({'meetings': [SHA]}, candidate, now=NOW, allow_hkjc_replacement=True)
    assert missing_meetings({'meetings': [SHA]}, {'meetings': [newer]}, now=NOW)
    assert missing_meetings({'meetings': [AU]}, {'meetings': [newer]}, now=NOW)


def test_old_and_verified_archived_meetings_can_be_removed():
    yesterday = dict(AU, date='2026-12-17')
    assert not missing_meetings({'meetings': [yesterday]}, {'meetings': []}, now=NOW)
    assert not missing_meetings({'meetings': [AU]}, {'meetings': []}, now=NOW,
                                archived={('AU', AU['date'], AU['venue'])})
    assert missing_meetings({'meetings': [AU]}, {'meetings': []}, now=NOW)


def test_invalid_live_date_is_rejected():
    with pytest.raises(ValueError):
        missing_meetings({'meetings': [dict(SHA, date='broken')]}, {'meetings': []}, now=NOW)


def test_bash_empty_and_nonempty_guard_arguments():
    import subprocess
    deploy = (Path(__file__).resolve().parents[1] / 'deploy.sh').read_text()
    line = next(line for line in deploy.splitlines() if 'scripts/guard_live_meetings.py "$GUARD_LIVE"' in line)
    for enabled in ('0', '1'):
        script = 'set -u\nPYTHON_BIN=show_args\nshow_args() { echo "$@"; }\nGUARD_LIVE=live\nJSON_OUT=out\nGUARD_ARGS=()\n'
        if enabled == '1':
            script += 'GUARD_ARGS+=(--allow-hkjc-replacement)\n'
        result = subprocess.run(['/bin/bash', '-c', script + line], capture_output=True, text=True)
        assert result.returncode == 0, result.stderr
        assert ('--allow-hkjc-replacement' in result.stdout) == (enabled == '1')


def test_au_existing_later_meeting_does_not_hide_deletion():
    later = dict(AU, date='2026-12-19', venue='Other')
    assert missing_meetings({'meetings': [AU, later]}, {'meetings': [later]}, now=NOW)


def test_au_same_day_authorized_replacement():
    replacement = dict(AU, venue='Replacement')
    archive = {('AU', AU['date'], AU['venue'])}
    assert not missing_meetings({'meetings': [AU]}, {'meetings': [replacement]}, now=NOW, archived=archive)
    assert missing_meetings({'meetings': [AU]}, {'meetings': [replacement]}, now=NOW)


def test_existing_live_meeting_cannot_lose_a_race():
    key = f"{AU['date']}|{AU['venue']}"
    def snapshot(numbers):
        return {'meetings': [AU], 'races': {key: {'races_by_analyst': {
            'Kelvin': [{'race_number': n, 'horses': [{'horse_number': 1}]} for n in numbers]}}}}
    assert missing_meetings(snapshot([1, 2]), snapshot([1]), now=NOW)
    assert not missing_meetings(snapshot([1, 2]), snapshot([1, 2]), now=NOW)


def test_empty_hkjc_replacement_cannot_remove_live_card():
    newer = dict(SHA, date='2026-12-23')
    key = f"{newer['date']}|{newer['venue']}"
    candidate = {'meetings': [newer], 'races': {key: {'races_by_analyst': {
        'Kelvin': [{'race_number': 1, 'horses': []}]}}}}
    assert missing_meetings({'meetings': [SHA], 'races': {}}, candidate,
                            now=NOW, allow_hkjc_replacement=True)


def test_guard_rejects_empty_race_and_older_odds():
    key = f"{SHA['date']}|{SHA['venue']}"
    def snapshot(horses):
        return {'meetings': [SHA], 'races': {key: {'races_by_analyst': {
            'Kelvin': [{'race_number': 1, 'horses': horses}]}}}}
    horse = {'horse_number': 1, 'market_odds_captured_at': '2026-12-20T10:00:00+08:00'}
    assert missing_meetings(snapshot([horse]), snapshot([]), now=NOW)
    assert missing_meetings(snapshot([horse]), snapshot([dict(horse, market_odds_captured_at='2026-12-20T09:00:00+08:00')]), now=NOW)
    assert not missing_meetings(snapshot([horse]), snapshot([horse]), now=NOW)


def test_settled_hkjc_cannot_be_replaced_by_empty_card():
    old = dict(SHA, date='2026-12-25')
    new = dict(SHA, date='2026-12-27')
    def snapshot(meeting, horses):
        key = f"{meeting['date']}|{meeting['venue']}"
        return {'meetings': [meeting], 'races': {key: {'races_by_analyst': {'Kelvin': [{'race_number': 1, 'horses': horses}]}}}}
    now = datetime(2026, 12, 25, 16, tzinfo=timezone.utc)
    assert missing_meetings(snapshot(old, [{'horse_number': 1}]), snapshot(new, []), now=now, allow_hkjc_replacement=True)
    assert not missing_meetings(snapshot(old, [{'horse_number': 1, 'horse_name': '浪漫勇士'}]),
                                snapshot(new, [{'horse_number': 1, 'horse_name': '金鑽貴人'}]),
                                now=now, allow_hkjc_replacement=True)


def test_guard_accepts_number_reused_on_live_card():
    key = f"{SHA['date']}|{SHA['venue']}"
    def snapshot(name):
        return {'meetings': [SHA], 'races': {key: {'races_by_analyst': {'Kelvin': [
            {'race_number': 1, 'horses': [{'horse_number': 1, 'horse_name': name}]}]}}}}
    assert not missing_meetings(snapshot('浪漫勇士'), snapshot('金鑽貴人'), now=NOW)
    assert not missing_meetings(snapshot('浪漫勇士'), snapshot(' 浪漫勇士 '), now=NOW)


def test_incomplete_hkjc_replacement_cannot_remove_live_card():
    newer = dict(SHA, date='2026-12-23', venue='Happy Valley')
    key = f"{newer['date']}|{newer['venue']}"
    def candidate(numbers, horse):
        return {'meetings': [newer], 'races': {key: {'races_by_analyst': {'Kelvin': [
            {'race_number': n, 'horses': [horse]} for n in numbers]}}}}
    horse = {'horse_number': 1, 'horse_name': '浪漫勇士'}
    live = {'meetings': [SHA], 'races': {}}
    assert missing_meetings(live, candidate([1, 3], horse), now=NOW, allow_hkjc_replacement=True)
    assert missing_meetings(live, candidate([1, 2], {'horse_number': 1}), now=NOW, allow_hkjc_replacement=True)
    assert not missing_meetings(live, candidate([1, 2], horse), now=NOW, allow_hkjc_replacement=True)


def test_odds_timestamps_compare_actual_instants():
    key = f"{SHA['date']}|{SHA['venue']}"
    def snapshot(timestamp):
        return {'meetings': [SHA], 'races': {key: {'races_by_analyst': {'Kelvin': [
            {'race_number': 1, 'horses': [{'horse_number': 1, 'market_odds_captured_at': timestamp}]}]}}}}
    old = snapshot('2026-12-20T10:00:00+08:00')
    assert missing_meetings(old, snapshot('2026-12-20T11:00:00+11:00'), now=NOW)
    assert not missing_meetings(old, snapshot('2026-12-20T03:00:00+00:00'), now=NOW)


def test_settled_card_still_present_cannot_be_emptied():
    old = dict(SHA, date='2026-12-25')
    key = f"{old['date']}|{old['venue']}"
    def snapshot(horses):
        return {'meetings': [old], 'races': {key: {'races_by_analyst': {'Kelvin': [
            {'race_number': 1, 'horses': horses}]}}}}
    now = datetime(2026, 12, 25, 16, tzinfo=timezone.utc)
    assert missing_meetings(snapshot([{'horse_number': 1}]), snapshot([]), now=now)
    assert not missing_meetings(snapshot([{'horse_number': 1}]), snapshot([{'horse_number': 1}]), now=now)


def test_withdrawn_runner_can_lose_prices():
    key = f"{AU['date']}|{AU['venue']}"
    def snap(horses):
        return {'meetings': [AU], 'races': {key: {'races_by_analyst': {'Kelvin': [{'race_number': 1, 'horses': horses}]}}}}
    old = {'horse_number': 13, 'horse_name': 'Altruist', 'market_odds_captured_at': '2026-12-18T08:00:00+11:00'}
    assert not missing_meetings(snap([old]), snap([dict(old, market_odds_captured_at=None)]), now=NOW)


def test_hkjc_reserve_can_replace_number():
    key = f"{SHA['date']}|{SHA['venue']}"
    def snap(name):
        return {'meetings': [SHA], 'races': {key: {'races_by_analyst': {'Kelvin': [{'race_number': 9, 'horses': [{'horse_number': 8, 'horse_name': name}]}]}}}}
    assert not missing_meetings(snap('禾道豐'), snap('包裝天王'), now=NOW)


def test_zero_race_group_cannot_replace_card():
    newer = dict(SHA, date='2026-12-23', venue='Happy Valley')
    key = f"{newer['date']}|{newer['venue']}"
    candidate = {'meetings': [newer], 'races': {key: {'races_by_analyst': {'Kelvin': []}}}}
    assert missing_meetings({'meetings': [SHA]}, candidate, now=NOW, allow_hkjc_replacement=True)
