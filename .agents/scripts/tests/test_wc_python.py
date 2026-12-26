import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
PICK = ROOT / '.agents/scripts/wc_python.sh'
OLD = '/usr/bin/python3'


def pick(tmp_path, lane, lanes='nba\n', body='exit 0'):
    new = tmp_path / 'python'
    if body is not None:
        new.write_text(f'#!/bin/sh\n{body}\n')
        new.chmod(0o755)
    listing = tmp_path / 'lanes'
    if lanes is not None:
        listing.write_text(lanes)
    done = subprocess.run([str(PICK), *lane], capture_output=True, text=True, check=True,
                          env={'PATH': '/usr/bin:/bin', 'HOME': str(tmp_path), 'WC_PYTHON312': str(new),
                               'WC_PYTHON_LANES': str(listing)})
    return done.stdout.strip(), str(new)


def test_only_listed_lane_uses_312(tmp_path):
    got, new = pick(tmp_path, ['nba'])
    assert got == new
    for lane in (['hkjc'], ['nb'], ['.*'], []):
        assert pick(tmp_path, lane)[0] == OLD


def test_missing_list_or_broken_environment_falls_back(tmp_path):
    assert pick(tmp_path, ['nba'], lanes='')[0] == OLD
    assert pick(tmp_path, ['nba'], body='exit 1')[0] == OLD
    (tmp_path / 'python').unlink()
    assert pick(tmp_path, ['nba'], body=None)[0] == OLD
    (tmp_path / 'lanes').unlink()
    assert pick(tmp_path, ['nba'], lanes=None)[0] == OLD


def test_every_converted_wrapper_sets_a_safe_default_before_use():
    scripts = [p for p in ROOT.glob('.agents/skills/**/run_*.sh') if 'wc_python.sh' in p.read_text()]
    assert len(scripts) == 16
    lanes = set()
    for path in scripts:
        text = path.read_text()
        lanes.add(re.search(r'wc_python\.sh" ([a-z-]+) ', text).group(1))
        assert '[ -x "$PY" ] || PY=/usr/bin/python3' in text
        assert text.index('wc_python.sh') < text.index('"$PY" "' if '"$PY" "' in text else '"$PY" .agents')
        live = [line for line in text.splitlines() if not line.lstrip().startswith('#') and 'PY=' not in line]
        assert not any('/usr/bin/python3' in line for line in live), path
    assert len(lanes) == 15


def test_wrapper_lane_assignments():
    expected = {
        'run_au_daily_schedule.sh': 'au', 'run_au_auxiliary.sh': 'au-aux',
        'run_nba_daily_schedule.sh': 'nba', 'run_nba_bet_return.sh': 'nba',
        'run_hkjc_daily_schedule.sh': 'hkjc', 'run_model_probe.sh': 'model-probe',
        'run_central_daily_maintenance.sh': 'durability', 'run_colab_queue.sh': 'colab-queue',
        'run_astra_audit.sh': 'astra-audit', 'run_health_sweep.sh': 'health-sweep',
        'run_data_health.sh': 'data-health', 'run_roi_summary.sh': 'roi-summary',
        'run_review_weekly.sh': 'review-weekly', 'run_self_repair.sh': 'self-repair',
        'run_offsite_backup.sh': 'offsite-backup', 'run_quarterly.sh': 'quarterly',
    }
    found = {p.name: re.search(r'wc_python\.sh" ([a-z-]+) ', p.read_text()).group(1)
             for p in ROOT.glob('.agents/skills/**/run_*.sh') if 'wc_python.sh' in p.read_text()}
    assert found == expected


def test_quarterly_plist_and_wrapper_arguments(tmp_path):
    import plistlib
    installer = (ROOT / '.agents/skills/central_wong_choi/install_quarterly_screen.sh').read_text()
    generator = installer.split("<<'PY'\n", 1)[1].split('\nPY\n', 1)[0]
    skill = tmp_path / '.agents/skills/central_wong_choi'
    wrapper = skill / 'scripts/run_quarterly.sh'
    wrapper.parent.mkdir(parents=True)
    wrapper.write_text((ROOT / '.agents/skills/central_wong_choi/scripts/run_quarterly.sh').read_text())
    picker = tmp_path / '.agents/scripts/wc_python.sh'
    picker.parent.mkdir(parents=True)
    fake = tmp_path / 'fake-python'
    fake.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
    fake.chmod(0o755)
    picker.write_text(f'#!/bin/sh\n[ "$1" = quarterly ] || exit 1\nprintf "%s\\n" "{fake}"\n')
    picker.chmod(0o755)
    for kind, command in [('seal', 'seal'), ('screen', 'run')]:
        plist = tmp_path / f'{kind}.plist'
        subprocess.run(['/usr/bin/python3', '-', str(plist), str(tmp_path), str(skill), kind, kind],
                       input=generator, text=True, check=True)
        args = plistlib.loads(plist.read_bytes())['ProgramArguments']
        assert args == ['/bin/zsh', str(wrapper), command, '--due']
        output = subprocess.run(args, capture_output=True, text=True, check=True).stdout.splitlines()
        assert output[-3:] == [str(tmp_path / '.agents/skills/shared_wong_choi/quarterly_screen.py'), command, '--due']
