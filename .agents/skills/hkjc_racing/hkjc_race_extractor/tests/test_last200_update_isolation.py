import sys
import json
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import hkjc_pit_sections_build as build


def test_incident_history_preserves_formal_start_definition(tmp_path, monkeypatch):
    import build_comprehensive_stats as bcs
    monkeypatch.syspath_prepend(str(build.REPO / '.agents/skills/hkjc_racing/hkjc_reflector/scripts'))
    import hkjc_history_replay_build as rb
    monkeypatch.setattr(bcs, 'HK_RACING', tmp_path)
    monkeypatch.setattr(bcs, 'DB_ROOT', tmp_path / 'empty')
    folder = tmp_path / '_research_old_season_results'
    folder.mkdir()
    rows = [dict(horse_no='1', horse_name='馬(A001)', pos='WXNR'),
            dict(horse_no='2', horse_name='馬(A002)', pos='UR'),
            dict(horse_no='3', horse_name='馬(A003)', pos='WX'),
            dict(horse_no='', horse_name='馬(A004)', pos='1')]
    (folder / 'sample.json').write_text(json.dumps({'1': dict(racedate='2024-07-31', race_no=1, results=rows)}))
    assert not rb._started(rows[0])
    for _ in range(2):
        result = build.incident_history_table()
        assert set(result['horses']) == {'A001', 'A002'}


def test_shadow_write_failure_does_not_block_formal_tables(tmp_path, monkeypatch):
    calls, warnings = [], []
    monkeypatch.setattr(build, 'out_path', lambda: tmp_path / 'sections.json')
    monkeypatch.setattr(build.os.path, 'ismount', lambda _: True)
    monkeypatch.setattr(build.subprocess, 'run', lambda *a, **k: SimpleNamespace(returncode=0))
    monkeypatch.setattr(build, 'notify', warnings.append)
    monkeypatch.setattr(build, 'load_rows', lambda: [])
    monkeypatch.setattr(build, 'build', lambda _: {'last_date': '2026-12-16'})
    monkeypatch.setattr(build, 'write', lambda _: tmp_path / 'sections.json')
    def fail():
        raise OSError('disk failure')
    monkeypatch.setattr(build, 'write_last200', fail)
    monkeypatch.setattr(build, 'rating_history_table', lambda: {'version': 1, 'horses': {}, 'trainer_pairs': []})
    monkeypatch.setattr(build, 'win_ratings_table', lambda pairs: {'version': 1, 'horses': {'A1': [['2026-11-11', 60]]}})
    for name in ('debut_events', 'run_style_table', 'battlefield_table', 'incident_history_table', 'incident_text_table'):
        monkeypatch.setattr(build, name, lambda: {})
    monkeypatch.setattr(build, 'market_history_table', lambda: {'last_date': 'today', 'horses': {}})
    for name in ('write_debut', 'write_market_history', 'write_rating_history', 'write_win_ratings', 'write_run_style', 'write_battlefield', 'write_incident_history', 'write_incident_text'):
        monkeypatch.setattr(build, name, lambda _, name=name: calls.append(name))
    from hkjc_racing_engine import incident_history
    monkeypatch.setattr(incident_history, 'wording_check', lambda _: [])
    assert build.update() == 0
    assert 'write_rating_history' in calls and 'write_incident_text' in calls and 'write_market_history' in calls
    assert any('disk failure' in item for item in warnings)
    assert any('贏馬評分表內容只到 2026-11-11' in item for item in warnings)


def test_manual_build_shadow_failure_does_not_block_formal_tables(monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(sys, 'argv', ['build', 'build'])
    monkeypatch.setattr(build, 'load_rows', lambda: [])
    monkeypatch.setattr(build, 'build', lambda _: {'seasons': [], 'variant': {}, 'last_date': 'today'})
    def fail():
        raise OSError('disk failure')
    monkeypatch.setattr(build, 'write_last200', fail)
    monkeypatch.setattr(build, 'rating_history_table', lambda: {'version': 1, 'horses': {}})
    monkeypatch.setattr(build, 'market_history_table', lambda: {'last_date': 'today', 'horses': {}})
    monkeypatch.setattr(build, 'run_style_table', lambda: {'last_date': 'today', 'horses': {}})
    monkeypatch.setattr(build, 'battlefield_table', lambda: {'last_date': 'today', 'since': 'before', 'cells': {}})
    for name in ('incident_history_table', 'incident_text_table'):
        monkeypatch.setattr(build, name, lambda: {'last_date': 'today', 'horses': {}})
    monkeypatch.setattr(build, 'debut_events', lambda: [])
    for name in ('write', 'write_rating_history', 'write_market_history', 'write_run_style', 'write_battlefield', 'write_incident_history', 'write_incident_text', 'write_debut'):
        monkeypatch.setattr(build, name, lambda _, name=name: calls.append(name))
    assert build.main() == 0
    assert calls == ['write', 'write_rating_history', 'write_market_history', 'write_run_style', 'write_battlefield', 'write_incident_history', 'write_incident_text', 'write_debut']
    assert 'disk failure' in capsys.readouterr().err


def test_win_ratings_adds_new_winners_from_rating_pairs(tmp_path, monkeypatch):
    import gzip, json
    monkeypatch.setattr(build, 'PARSED', tmp_path / 'sectionals.jsonl.gz')
    with gzip.open(tmp_path / 'horses.jsonl.gz', 'wt', encoding='utf-8') as f:
        f.write(json.dumps({'horse_id': 'HK_2025_A001', 'runs': [{'pos': '01', 'rating': '52', 'date': '01/11/2026'}]}))
    row = lambda hid, day, pos, rating: [{'horse_id': hid, 'date': day, 'pos': pos, 'rating': rating}, {}]
    table = build.win_ratings_table([row('HK_2025_A001', '2026-12-06', '1', 60.0), row('HK_2025_A001', '2026-11-01', '1', 52.0),
                                     row('HK_2025_A002', '2026-12-06', '2', 55.0)])
    assert table['horses'] == {'A001': [['2026-11-01', 52], ['2026-12-06', 60]]}
