"""舊、新回放混合時，必須在合併前拒絕舊檔。"""
import subprocess
import sys
from pathlib import Path


def test_mixed_old_and_new_replay_is_rejected(tmp_path):
    new = tmp_path / 'new.csv'
    old = tmp_path / 'old.csv'
    new.write_text('date,settled\n2026-01-01,1\n')
    old.write_text('date\n2026-01-02\n')
    script = Path(__file__).resolve().parents[3] / 'docs/experiments/patches/featured_picks_20261224/qp_hits.py'
    result = subprocess.run([sys.executable, str(script), str(new), str(old)], capture_output=True, text=True)
    assert result.returncode != 0
    assert '舊版或無效' in result.stderr
