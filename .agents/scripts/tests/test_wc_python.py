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
