"""覆盤賽果完整性：以前 ensure_results_file 見檔即用，缺場、缺馬、暫定、壞檔都照評（盤點第 2 項）。"""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / '.agents/skills/shared_racing/race_reflector/scripts'))

import unified_reflector_core as core  # noqa: E402

DAY = '2026-12-20'
CARD = {1: ['甲馬', '乙馬', '丙馬', '丁馬'], 2: ['戊馬', '己馬', '庚馬', '辛馬']}


def race(no, names, **extra):
    rows = [{'pos': str(i), 'horse_no': str(i), 'horse_name': name} for i, name in enumerate(names, 1)]
    return {'racedate': DAY, 'race_no': no, 'venue': 'ShaTin', 'results': rows, **extra}


def full():
    return {str(no): race(no, names) for no, names in CARD.items()}


@pytest.fixture
def meeting(tmp_path, monkeypatch):
    folder = tmp_path / f'{DAY}_ShaTin'
    folder.mkdir()
    for no, names in CARD.items():
        (folder / f'Race_{no}_Logic.json').write_text(json.dumps(
            {'horses': {str(i): {'horse_name': n} for i, n in enumerate(names, 1)}}, ensure_ascii=False))
    monkeypatch.setattr(core, '_import_hkjc_sync', lambda: (lambda _d: []))
    return folder


def write(folder, payload, name=f'{DAY}_ShaTin_全日賽果.json'):
    path = folder / name
    path.write_bytes(payload if isinstance(payload, bytes) else json.dumps(payload, ensure_ascii=False).encode())
    return path


def no_fetch(*_a, **_k):
    pytest.fail('唔應該重抓')


def test_complete_file_is_used_without_fetch(meeting, monkeypatch):
    path = write(meeting, full())
    monkeypatch.setattr(core, 'run_logged_command', no_fetch)
    assert core.ensure_results_file('hkjc', meeting, 'url') == path.resolve()


def test_withdrawn_horse_listed_by_name_only_counts(meeting):
    payload = full()
    payload['1']['results'][3] = {'pos': 'WV', 'horse_no': '', 'horse_name': '丁馬'}
    write(meeting, payload)
    assert core.hkjc_results_problems(meeting, meeting / f'{DAY}_ShaTin_全日賽果.json') == []


@pytest.mark.parametrize('damage', [
    lambda p: p.pop('2'),                          # 缺場
    lambda p: p['2'].update(results=[]),           # 空場（例如臨場取消）
    lambda p: p['1'].update(provisional=True),     # 暫定
])
def test_race_gap_without_url_warns_and_scores_other_races(meeting, monkeypatch, capsys, damage):
    payload = full()
    damage(payload)
    path = write(meeting, payload)
    monkeypatch.setattr(core, 'run_logged_command', no_fetch)
    assert core.ensure_results_file('hkjc', meeting, None) == path.resolve()
    assert core.RACE_GAP in capsys.readouterr().out


def test_missing_horse_stops_without_url(meeting, monkeypatch):
    payload = full()
    payload['1']['results'].pop()
    write(meeting, payload)
    monkeypatch.setattr(core, 'run_logged_command', no_fetch)
    with pytest.raises(SystemExit, match='缺馬'):
        core.ensure_results_file('hkjc', meeting, None)


def test_incomplete_file_refetches_and_uses_completed_file(meeting, monkeypatch):
    payload = full()
    payload.pop('2')
    path = write(meeting, payload)
    fetched = []
    monkeypatch.setattr(core, 'run_logged_command', lambda *a, **k: fetched.append(1) or write(meeting, full()))
    assert core.ensure_results_file('hkjc', meeting, 'url') == path.resolve()
    assert fetched == [1]


def test_race_gap_after_refetch_warns_and_scores_other_races(meeting, monkeypatch, capsys):
    """2026-11-14 沙田 R6 冇賽果：一場冇結果唔可以拖冧成日覆盤。"""
    payload = full()
    payload.pop('2')
    path = write(meeting, payload)
    fetched = []
    monkeypatch.setattr(core, 'run_logged_command', lambda *a, **k: fetched.append(1))
    assert core.ensure_results_file('hkjc', meeting, 'url') == path.resolve()
    assert fetched == [1] and '重抓後仍有場次冇賽果' in capsys.readouterr().out


def test_missing_horse_after_refetch_stops(meeting, monkeypatch):
    payload = full()
    payload['1']['results'].pop()
    payload.pop('2')
    write(meeting, payload)
    monkeypatch.setattr(core, 'run_logged_command', lambda *a, **k: None)
    with pytest.raises(SystemExit, match='重抓後仍未齊'):
        core.ensure_results_file('hkjc', meeting, 'url')


@pytest.mark.parametrize('raw', [b'{"1": ', b'\xff\xfe\x00'])
def test_corrupt_file_is_refetched(meeting, monkeypatch, raw):
    write(meeting, raw)
    fetched = []
    monkeypatch.setattr(core, 'run_logged_command', lambda *a, **k: fetched.append(1) or write(meeting, full()))
    core.ensure_results_file('hkjc', meeting, 'url')
    assert fetched == [1]


def test_multiple_results_files_stop_before_anything(meeting, monkeypatch):
    write(meeting, full())
    write(meeting, full(), name=f'{DAY}_沙田_全日賽果.json')
    monkeypatch.setattr(core, 'run_logged_command', no_fetch)
    with pytest.raises(SystemExit) as exc:
        core.ensure_results_file('hkjc', meeting, 'url')
    assert '多份' in str(exc.value)
