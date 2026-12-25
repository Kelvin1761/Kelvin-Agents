"""D12（Kelvin 2026-12-26）：分析同發佈嘅班唔用 Background（實測慢 6–8 倍），但保留 Nice 10 讓路；其餘照舊 Background。"""
import plistlib
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
FOREGROUND = {
    'au-wong-choi': {'morning', 'midday', 'evening', 'evening-analyse', 'boot-recovery'},
    'hkjc-wong-choi': {'lineup', 'prerace', 'postrace', 'recovery', 'startup'},
    'nba-wong-choi': {'warmup', 'warmup-retry', 'production', 'final-refresh', 'postgame', 'startup'},
    'tennis-wong-choi': {'card', 'daily', 'night', 'recovery'},
}
DIRS = ('.agents/skills/au_racing/au_daily_auto/launchd', '.agents/skills/hkjc_racing/hkjc_daily_auto/launchd',
        '.agents/skills/nba/nba_daily_auto/launchd', 'tennis-wong-choi/launchd')
RETIRED = {'afternoon', 'late'}     # 已退役嘅澳洲班：範本仲喺度，照舊唔郁


def templates():
    for folder in DIRS:
        for path in sorted((ROOT / folder).glob('*.plist.template')):
            sport, job = re.fullmatch(r'com\.antigravity\.([a-z-]+-wong-choi)\.(.+)\.plist\.template', path.name).groups()
            yield sport, job, plistlib.loads(path.read_bytes())


def test_analysis_and_publish_jobs_are_not_background():
    seen = {}
    for sport, job, plist in templates():
        if job in FOREGROUND[sport]:
            seen.setdefault(sport, set()).add(job)
            assert 'ProcessType' not in plist and 'LowPriorityIO' not in plist and 'LowPriorityBackgroundIO' not in plist, (sport, job)
            assert plist['Nice'] == 10, (sport, job)
    assert seen == FOREGROUND


def test_other_jobs_stay_background():
    for sport, job, plist in templates():
        if job not in FOREGROUND[sport] and job not in RETIRED:
            assert plist.get('ProcessType') == 'Background', (sport, job)
