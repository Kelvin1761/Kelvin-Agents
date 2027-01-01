import json
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))

import nba_featured_roi_rebuild as rebuild  # noqa: E402
import wongchoi_roi as board  # noqa: E402


def _rec(day, state, profit):
    return {"id": f"nba:{day}:X:featured", "day": day, "state": state, "profit": profit}


def _tracking(records, covered=("2026-11-11", "2026-11-12")):
    return {"status": "valid", "records": [], "featured_records": records, "covered_dates": list(covered), "warnings": []}


def test_dry_run_by_default_then_apply_is_idempotent(tmp_path, capsys):
    path = tmp_path / "roi_board.json"
    # 舊口徑：11-12 嗰注收咗盤 void，板上得 11-11 一注
    board.record_days("nba_featured", {"2026-11-11": {"bets": 1, "hits": 0, "stake": 1.0, "pnl": -1.0}},
                      day="2026-11-12", since="2026-11-11", path=path)
    before = path.read_bytes()
    fresh = _tracking([_rec("2026-11-11", "lost", -1), _rec("2026-11-12", "won", 0.9)])
    assert rebuild.main([], exporter=lambda: fresh, path=path) == 0
    assert path.read_bytes() == before                                   # 預演唔寫
    assert "2026-11-12：None →" in capsys.readouterr().out
    assert rebuild.main(["--apply"], exporter=lambda: fresh, path=path) == 0
    entry = board.load_board(path)["domains"]["nba_featured"]
    assert entry["cumulative"]["bets"] == 2 and entry["cumulative"]["pnl"] == pytest.approx(-0.1)
    assert entry["day"] == "2026-11-12" and entry["since"] == "2026-11-11"
    after = path.read_bytes()
    assert rebuild.main(["--apply"], exporter=lambda: fresh, path=path) == 0
    assert path.read_bytes() == after and "已經一致" in capsys.readouterr().out


def test_refuses_when_coverage_or_availability_incomplete(tmp_path):
    path = tmp_path / "roi_board.json"
    board.record_days("nba_featured", {"2026-11-11": {"bets": 1, "hits": 1, "stake": 1.0, "pnl": 0.9}},
                      day="2026-11-12", since="2026-11-11", path=path)
    before = path.read_bytes()
    with pytest.raises(ValueError):
        rebuild.main(["--apply"], exporter=lambda: _tracking([], covered=("2026-11-11",)), path=path)
    bad = {**_tracking([]), "warnings": ["publication_read_warning:2026-11-11:availability"]}
    with pytest.raises(OSError):
        rebuild.main(["--apply"], exporter=lambda: bad, path=path)
    with pytest.raises(ValueError, match="lose days"):                  # 本地冇咗嗰日：唔准抹走
        rebuild.main(["--apply"], exporter=lambda: _tracking([]), path=path)
    assert path.read_bytes() == before


@pytest.mark.parametrize('warning', ['publication_read_warning:2026-11-11:BOS_CHI',
                                     'featured_backfill_unavailable:2026-11-11:BOS_CHI'])
def test_incomplete_publication_preserves_board_even_if_total_is_unchanged(tmp_path, warning):
    path = tmp_path / 'board.json'
    board.record_days('nba_featured', {'2026-11-11': board.make_row(1, 0, pnl=-1)},
                      day='2026-11-12', since='2026-11-11', path=path)
    before = path.read_bytes()
    fresh = _tracking([_rec('2026-11-12', 'won', 0.9)])
    fresh['warnings'] = [warning]
    for _ in range(2):
        with pytest.raises(ValueError, match='preserve ROI board'):
            rebuild.main(['--apply'], exporter=lambda: fresh, path=path)
        assert path.read_bytes() == before


def test_missing_settlement_on_old_zero_bet_day_refuses_write(tmp_path):
    path = tmp_path / 'board.json'
    board.record_days('nba_featured', {'2026-11-11': board.make_row(1, 0, pnl=-1)},
                      day='2026-11-12', since='2026-11-11', path=path)
    before = path.read_bytes()
    fresh = _tracking([_rec('2026-11-11', 'lost', -1), _rec('2026-11-11', 'won', 0.9),
                       _rec('2026-11-12', 'pending', None)])
    fresh['warnings'] = ['settlement_file_missing:2026-11-12']
    with pytest.raises(OSError):
        rebuild.main(['--apply'], exporter=lambda: fresh, path=path)
    assert path.read_bytes() == before
    fresh['warnings'] = ['settlement_file_missing:2026-11-13']
    fresh['featured_records'][-1]['state'] = 'void'
    assert rebuild.main([], exporter=lambda: fresh, path=path) == 0
    assert path.read_bytes() == before


def test_direct_script_imports_without_pythonpath(tmp_path):
    import os
    import subprocess
    env = {**os.environ, 'PYTHONPATH': ''}
    script = HERE / 'nba_featured_roi_rebuild.py'
    # Run as a script, but replace main to avoid reading production data.
    code = "import runpy,sys; sys.path[0]=sys.argv[1]; d=runpy.run_path(sys.argv[2],run_name='test'); from services.nba_tracking import export_tracking"
    result = subprocess.run([sys.executable, '-c', code, str(HERE), str(script)], cwd=tmp_path, env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_cutoff_and_incomplete_history(tmp_path):
    path = tmp_path / 'board.json'
    board.record_days('nba_featured', {'2026-11-11': board.make_row(2, 1, pnl=-0.1)}, day='2026-11-11', since='2026-11-11', path=path)
    records = [_rec('2026-11-11', 'won', 0.9), _rec('2026-11-11', 'lost', -1), _rec('2026-11-12', 'lost', -1)]
    fresh = _tracking(records)
    fresh['warnings'] = ['publication_read_warning:2026-11-11:BOS_CHI']
    with pytest.raises((ValueError, OSError)):
        rebuild.main(['--apply'], exporter=lambda: fresh, path=path)
    fresh['warnings'] = []
    fresh['featured_records'] = records[0:1]
    with pytest.raises(ValueError):
        rebuild.main(['--apply'], exporter=lambda: fresh, path=path)
    fresh['featured_records'] = records
    assert rebuild.main(['--apply'], exporter=lambda: fresh, path=path) == 0
    assert '2026-11-12' not in board.load_board(path)['domains']['nba_featured']['days']


@pytest.mark.parametrize('kind', ['publication_read_warning', 'featured_backfill_unavailable'])
def test_future_publication_warning_does_not_block_cutoff_rebuild(tmp_path, kind):
    path = tmp_path / 'board.json'
    board.record_days('nba_featured', {'2026-11-11': board.make_row(1, 0, pnl=-1)},
                      day='2026-11-11', since='2026-11-11', path=path)
    fresh = _tracking([_rec('2026-11-11', 'lost', -1)])
    before = path.read_bytes()
    for day in ('2026-11-11', '2026-11-10'):
        fresh['warnings'] = [f'{kind}:{day}:BOS_CHI']
        with pytest.raises(ValueError, match='preserve ROI board'):
            rebuild.main(['--apply'], exporter=lambda: fresh, path=path)
        assert path.read_bytes() == before
    fresh['warnings'] = [f'{kind}:2026-11-12:BOS_CHI']
    for _ in range(2):
        assert rebuild.main(['--apply'], exporter=lambda: fresh, path=path) == 0
        assert path.read_bytes() == before


def test_new_withdrawn_bet_cannot_hide_an_unsettled_old_bet(tmp_path, capsys):
    path = tmp_path / 'board.json'
    board.record_days('nba_featured', {'2026-11-11': board.make_row(1, 1, pnl=0.84)},
                      day='2026-11-11', since='2026-11-11', path=path)
    before = path.read_bytes()
    fresh = _tracking([_rec('2026-11-11', 'won', 0.78), _rec('2026-11-11', 'pending', None)])
    with pytest.raises(ValueError, match='unsettled'):
        rebuild.main(['--apply'], exporter=lambda: fresh, path=path)
    assert path.read_bytes() == before
