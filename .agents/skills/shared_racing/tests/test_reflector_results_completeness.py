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

@pytest.mark.parametrize('damage', [
    lambda p: p['1'].update(provisional=True),
    lambda p: p['1'].update(racedate='2026-12-19'),
    lambda p: p.clear(),
])
def test_invalid_or_empty_results_never_score(meeting, damage):
    payload = full()
    damage(payload)
    write(meeting, payload)
    with pytest.raises(SystemExit):
        core.ensure_results_file('hkjc', meeting, None)


def test_refetch_missing_horse_uses_real_installer(meeting, monkeypatch):
    sys.path.insert(0, str(ROOT / '.agents/skills/hkjc_racing/hkjc_reflector/scripts'))
    from hkjc_results_db import install_results
    payload = full()
    payload['1']['results'].pop()
    path = write(meeting, payload)
    monkeypatch.setattr(core, 'run_logged_command', lambda *a, **k: install_results(path, full(), day=DAY, venue='ShaTin'))
    assert core.ensure_results_file('hkjc', meeting, 'url') == path.resolve()
    assert len(json.loads(path.read_text())['1']['results']) == 4


def test_invalid_refetch_not_synced(meeting, monkeypatch):
    payload = full()
    payload['1']['results'].pop()
    write(meeting, payload)
    synced = []
    monkeypatch.setattr(core, 'run_logged_command', lambda *a, **k: None)
    monkeypatch.setattr(core, '_import_hkjc_sync', lambda: lambda _: synced.append(True))
    with pytest.raises(SystemExit):
        core.ensure_results_file('hkjc', meeting, 'url')
    assert not synced


def test_installer_rejects_conflict_and_preserves_file(meeting):
    sys.path.insert(0, str(ROOT / '.agents/skills/hkjc_racing/hkjc_reflector/scripts'))
    from hkjc_results_db import install_results
    old = full()
    old['1']['results'].pop()
    path = write(meeting, old)
    original = path.read_bytes()
    changed = full()
    changed['1']['results'][0]['pos'] = '2'
    changed['1']['results'][1]['pos'] = '1'
    with pytest.raises(ValueError, match='衝突'):
        install_results(path, changed, day=DAY, venue='ShaTin')
    assert path.read_bytes() == original

@pytest.mark.parametrize('damage', [lambda p: p.pop('2'), lambda p: p['1']['results'].pop()])
@pytest.mark.parametrize('failure', [SystemExit(1), OSError('offline')])
def test_refetch_failure_uses_confirmed_existing_results(meeting, monkeypatch, damage, failure, capsys):
    payload = full()
    damage(payload)
    path = write(meeting, payload)
    def fail(*args, **kwargs):
        raise failure
    monkeypatch.setattr(core, 'run_logged_command', fail)
    assert core.ensure_results_file('hkjc', meeting, 'url') == path.resolve()
    assert '警告' in capsys.readouterr().out


def test_refetch_failure_without_existing_results_still_fails(meeting, monkeypatch):
    def fail(*args, **kwargs):
        raise SystemExit(1)
    monkeypatch.setattr(core, 'run_logged_command', fail)
    with pytest.raises(SystemExit):
        core.ensure_results_file('hkjc', meeting, 'url')


def test_refetch_conflict_does_not_fallback(meeting, monkeypatch):
    payload = full()
    payload.pop('2')
    write(meeting, payload)
    def conflict(*args, **kwargs):
        error = SystemExit(1)
        error.output = '賽果名次衝突'
        raise error
    monkeypatch.setattr(core, 'run_logged_command', conflict)
    with pytest.raises(SystemExit):
        core.ensure_results_file('hkjc', meeting, 'url')


@pytest.mark.parametrize("index", [1, 3])
def test_refetch_failure_with_missing_middle_finisher(meeting, monkeypatch, index):
    payload = full()
    payload['1']['results'] = race(1, ['甲馬', '乙馬', '丙馬', '丁馬', '額外馬'])['results']
    card = {'horses': {str(i): {'horse_name': n} for i, n in enumerate(['甲馬', '乙馬', '丙馬', '丁馬', '額外馬'], 1)}}
    (meeting / 'Race_1_Logic.json').write_text(json.dumps(card, ensure_ascii=False))
    payload['1']['results'].pop(index)
    path = write(meeting, payload)
    monkeypatch.setattr(core, 'run_logged_command', lambda *a, **k: (_ for _ in ()).throw(OSError('offline')))
    assert core.ensure_results_file('hkjc', meeting, 'url') == path.resolve()


@pytest.mark.parametrize('damage', [
    lambda race: race.update(provisional=True),
    lambda race: race['results'][0].update(horse_name='錯馬'),
    lambda race: race.update(racedate='2026-12-19'),
    lambda race: race['results'][0].update(pos='2'),
])
def test_missing_middle_does_not_hide_conflict(meeting, monkeypatch, damage):
    names = ['甲馬', '乙馬', '丙馬', '丁馬', '額外馬']
    payload = full()
    payload['1'] = race(1, names)
    (meeting / 'Race_1_Logic.json').write_text(json.dumps(
        {'horses': {str(i): {'horse_name': n} for i, n in enumerate(names, 1)}}, ensure_ascii=False))
    payload['1']['results'].pop(3)
    damage(payload['1'])
    write(meeting, payload)
    monkeypatch.setattr(core, 'run_logged_command', lambda *a, **k: (_ for _ in ()).throw(OSError('offline')))
    with pytest.raises(OSError):
        core.ensure_results_file('hkjc', meeting, 'url')
