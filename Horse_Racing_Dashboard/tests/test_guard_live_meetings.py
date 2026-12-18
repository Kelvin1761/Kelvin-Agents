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
    assert not missing_meetings({'meetings': [SHA]}, {'meetings': [newer]}, now=NOW, allow_hkjc_replacement=True)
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
