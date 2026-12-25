"""D12（Kelvin 2026-12-26）：分析同發佈嘅班唔用 Background（實測慢 6–8 倍），但保留 Nice 10 讓路；其餘照舊 Background。

每個排程範本都要喺下面兩張表其中一張：新加一班就要表態，唔會靜靜抄咗舊設定。"""
import plistlib
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
FOREGROUND = {
    'au': {'morning', 'midday', 'evening', 'evening-analyse', 'boot-recovery'},
    'hkjc': {'lineup', 'prerace', 'postrace', 'recovery', 'startup'},
    'nba': {'warmup', 'warmup-retry', 'production', 'final-refresh', 'bet-return', 'postgame', 'startup'},
    'tennis': {'card', 'daily', 'night', 'recovery'},
}
BACKGROUND = {
    'au': {'afternoon', 'late',     # 已退役，範本仲喺度
           'betfair-settle', 'betfair-snapshot', 'bot', 'healthcheck', 'mobile-sectionals'},
    'hkjc': {'intraday', 'live', 'watch', 'weekly'},
    'nba': {'health'},
    'tennis': {'betfair', 'preclose', 'settle'},
    'central': {'astra-audit', 'colab-queue', 'data-health', 'durability', 'health-sweep', 'model-probe',
                'offsite-backup', 'problem-board', 'research-review', 'review-weekly', 'roi-summary', 'self-repair'},
}
LOW_PRIORITY = {'ProcessType', 'LowPriorityIO', 'LowPriorityBackgroundIO'}


def templates():
    paths = [*(ROOT / '.agents/skills').rglob('*.plist.template'), *(ROOT / 'tennis-wong-choi/launchd').glob('*.plist.template')]
    for path in sorted(paths):
        sport, job = re.fullmatch(r'com\.antigravity\.([a-z]+)-wong-choi\.(.+)\.plist\.template', path.name).groups()
        yield sport, job, plistlib.loads(path.read_bytes())


def test_every_template_is_classified():
    found = {(sport, job) for sport, job, _ in templates()}
    foreground, background = ({(sport, job) for sport, jobs in table.items() for job in jobs} for table in (FOREGROUND, BACKGROUND))
    assert not foreground & background
    assert found == foreground | background


def test_analysis_and_publish_jobs_are_not_background():
    for sport, job, plist in templates():
        if job in FOREGROUND.get(sport, ()):
            assert not LOW_PRIORITY & set(plist), (sport, job)
            assert plist['Nice'] == 10, (sport, job)


def test_other_jobs_stay_background():
    for sport, job, plist in templates():
        if job in BACKGROUND.get(sport, ()):
            assert plist.get('ProcessType') == 'Background', (sport, job)
