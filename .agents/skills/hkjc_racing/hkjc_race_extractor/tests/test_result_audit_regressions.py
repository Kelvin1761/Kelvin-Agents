"""獨立審計重現：斷線漏抓、錯日期、部分賽果重用、殘缺賽果表、賽中前段。全部經統一入口。"""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(ROOT / '.agents/skills/hkjc_racing/hkjc_race_extractor/scripts'))
sys.path.insert(0, str(ROOT / '.agents/skills/shared_racing/race_reflector/scripts'))
sys.path.insert(0, str(ROOT / '.agents/skills/hkjc_racing/hkjc_daily_auto/tests'))
import fast_extract_results as fer  # noqa: E402
import unified_reflector_core as core  # noqa: E402
from verified_fixture import official_meeting, write_card  # noqa: E402

CARD = {str(n): f'馬{n}' for n in range(1, 5)}


def race(day='2026-12-26', venue='ShaTin', number=1, rows=None, **extra):
    rows = rows if rows is not None else [{'pos': str(n), 'horse_no': str(n), 'horse_name': f'馬{n}'} for n in range(1, 5)]
    return {'racedate': day, 'venue': venue, 'race_no': number, 'results': rows, **extra}


def test_failure_does_not_hide_later_races():
    calls = []

    def fetch(date, number, venue):
        calls.append(number)
        return None if number == 2 else race(number=number)
    with pytest.raises(RuntimeError, match=r'\[2\]'):
        fer.extract_meeting('2026-12-26', 'ShaTin', fetch=fetch, max_races=4, pause=0, cards={n: CARD for n in range(1, 5)})
    assert calls == [1, 2, 3, 4]


@pytest.mark.parametrize('rows', [
    [{'pos': str(n), 'horse_no': str(n), 'horse_name': f'馬{n}'} for n in (1, 3, 4)],          # 冇第二名
    [{'pos': str(n), 'horse_no': '?' if n == 1 else str(n), 'horse_name': f'馬{n}'} for n in range(1, 5)],
    [{'pos': str(n), 'horse_no': '1' if n == 2 else str(n), 'horse_name': f'馬{n}'} for n in range(1, 5)],
    [{'pos': '退出', 'horse_no': str(n), 'horse_name': f'馬{n}'} for n in range(1, 5)],       # 淨係退出
    [],
])
def test_full_identity_but_bad_placings_rejected(rows):
    # 身份齊全，所以失敗只可能係名次／馬號本身唔妥（覆核第 14 點）
    with pytest.raises(RuntimeError):
        fer.extract_meeting('2026-12-26', 'ShaTin', fetch=lambda *a: race(rows=rows), max_races=1, pause=0, cards={1: CARD})


def test_closed_table_missing_runners_rejected():
    """表格有結束、頭三名齊，但排位表上第四匹唔見咗（或者變咗截斷嘅「4 平頭馬」短列被略過）。"""
    rows = [{'pos': str(n), 'horse_no': str(n), 'horse_name': f'馬{n}'} for n in range(1, 4)]
    with pytest.raises(RuntimeError):
        fer.extract_meeting('2026-12-26', 'ShaTin', fetch=lambda *a: race(rows=rows), max_races=1, pause=0, cards={1: CARD})


def test_truncated_dead_heat_short_row_page_is_incomplete(monkeypatch):
    from types import SimpleNamespace
    cells = lambda n: ''.join(f'<td>{v}</td>' for v in [str(n), str(n), f'馬{n}'] + ['x'] * 9)
    html = ('<div class="raceMeeting_select">賽事日期: 26/12/2026 沙田</div>'
            '<div class="race_tab">第 1 場 (277)</div><table class="f_tac"><tr><th>名次</th></tr>'
            + ''.join(f'<tr>{cells(n)}</tr>' for n in range(1, 4))
            + '<tr><td>4 平頭馬</td><td>4</td></tr></table>')
    monkeypatch.setattr(fer.cffi_requests, 'get', lambda *a, **k: SimpleNamespace(status_code=200, text=html))
    with pytest.raises(RuntimeError):
        fer.extract_meeting('2026-12-26', 'ShaTin', max_races=1, pause=0, cards={1: CARD})


def test_meeting_rejects_conflicting_fetch_identity():
    for bad in (race(day='2026-12-20'), race(venue='HappyValley'), race(number=9), race(provisional=True)):
        with pytest.raises(RuntimeError):
            fer.extract_meeting('2026-12-26', 'ShaTin', fetch=lambda *a, bad=bad: bad, max_races=1, pause=0, cards={1: CARD})


def test_meeting_accepts_matching_final_fetch_identity():
    good = race(provisional=False)
    assert fer.extract_meeting('2026-12-26', 'ShaTin', fetch=lambda *a: good, max_races=1, pause=0, cards={1: CARD}) == {'1': good}


def test_truncated_result_table_rejected(monkeypatch):
    from types import SimpleNamespace
    rows = ''.join('<tr>' + ''.join(f'<td>{v}</td>' for v in [str(n), str(n), '馬'] + ['x'] * 9) + '</tr>' for n in range(1, 4))
    html = ('<div class="raceMeeting_select">賽事日期: 26/12/2026 沙田</div>'
            '<div class="race_tab">第 1 場 (277)</div><table class="f_tac"><tr><th>名次</th></tr>' + rows)
    monkeypatch.setattr(fer.cffi_requests, 'get', lambda *a, **k: SimpleNamespace(status_code=200, text=html))
    assert fer.extract_race_data('2026-12-26', 1, 'ShaTin') is None


# ---- 官方場數 ----

def _readiness(meeting, count):
    (meeting / 'Extraction_Readiness.json').write_text(json.dumps(
        {'meeting_date': meeting.name[:10], 'expected_races': count, 'races': [{'race': n} for n in range(1, count + 1)]}))


def test_race_count_from_racecards(tmp_path):
    meeting = tmp_path / '2026-12-26_ShaTin'
    meeting.mkdir()
    _readiness(meeting, 4)
    for n in range(1, 5):
        write_card(meeting, n, CARD)
    for n in range(1, 4):
        (meeting / f'Race_{n}_Logic.json').write_text('{}')
    assert fer.meeting_race_count(meeting, '2026/12/26') == 4


@pytest.mark.parametrize('change', ['no_readiness', 'extra_logic', 'extra_card', 'no_cards'])
def test_race_count_cannot_be_hidden(tmp_path, change):
    meeting = tmp_path / '2026-12-26_ShaTin'
    meeting.mkdir()
    if change != 'no_readiness':
        _readiness(meeting, 3)
    if change != 'no_cards':
        for n in range(1, 4 if change != 'extra_card' else 5):
            write_card(meeting, n, CARD)
    if change == 'extra_logic':
        (meeting / 'Race_4_Logic.json').write_text('{}')
    with pytest.raises(ValueError):
        fer.meeting_race_count(meeting, '2026-12-26')


# ---- 賽中前段（--partial） ----

def _starts(*hours):
    return {n: datetime(2026, 12, 26, h, tzinfo=timezone.utc) for n, h in enumerate(hours, 1)}


def test_partial_returns_verified_prefix_only():
    cards = {n: CARD for n in range(1, 5)}
    fetch = lambda d, n, v: race(number=n) if n <= 2 else None
    prefix = fer.extract_partial('2026-12-26', '沙田', fetch=fetch, max_races=4, cards=cards,
                                 starts=_starts(4, 5, 6, 7), now=datetime(2026, 12, 26, 8, tzinfo=timezone.utc))
    assert list(prefix) == ['1', '2']


def test_partial_before_first_race_is_empty_not_failure():
    calls = []
    prefix = fer.extract_partial('2026-12-26', 'ShaTin', fetch=lambda *a: calls.append(a), max_races=4,
                                 cards={1: CARD}, starts=_starts(4, 5), now=datetime(2026, 12, 26, 3, tzinfo=timezone.utc))
    assert prefix == {} and calls == []


def test_partial_connection_failure_after_first_start_is_not_success():
    with pytest.raises(RuntimeError, match='R1'):
        fer.extract_partial('2026-12-26', 'ShaTin', fetch=lambda *a: None, max_races=4, cards={1: CARD},
                            starts=_starts(4), now=datetime(2026, 12, 26, 5, tzinfo=timezone.utc))


def test_partial_conflict_stops():
    with pytest.raises(RuntimeError, match='衝突'):
        fer.extract_partial('2026-12-26', 'ShaTin', fetch=lambda *a: race(day='2026-12-20'), max_races=1,
                            cards={1: CARD}, starts=_starts(4), now=datetime(2026, 12, 26, 5, tzinfo=timezone.utc))


# ---- 覆盤入口 ----

def _meeting(tmp_path, name='2026-12-26_ShaTin', races=2):
    meeting = tmp_path / name
    official_meeting(meeting, {n: race(name[:10], number=n)['results'] for n in range(1, races + 1)},
                     name=f'{name}_全日賽果.json')
    return meeting


def test_reject_url_folder_date_mismatch(tmp_path):
    with pytest.raises(SystemExit, match='日期'):
        core.infer_hkjc_date_and_venue(tmp_path / '2026-12-26_ShaTin', 'https://example.org/?RaceDate=2026/12/20')


def test_lowercase_url_date_rejected(tmp_path):
    with pytest.raises(SystemExit, match='日期'):
        core.infer_hkjc_date_and_venue(tmp_path / '2026-12-26_ShaTin', 'https://example.org/?racedate=2026/12/20')


def test_reject_multiple_local_results(tmp_path):
    meeting = _meeting(tmp_path)
    (meeting / '2026-12-20_ShaTin_全日賽果.json').write_text('{}')
    with pytest.raises(RuntimeError, match='衝突'):
        core.find_existing_results_file('hkjc', meeting)


def test_reject_mismatched_result_content(tmp_path):
    meeting = _meeting(tmp_path)
    path = meeting / '2026-12-26_ShaTin_全日賽果.json'
    payload = json.loads(path.read_text())
    payload['1']['racedate'] = '2026-12-20'
    path.write_text(json.dumps(payload, ensure_ascii=False))
    with pytest.raises(RuntimeError, match='日期'):
        core.find_existing_results_file('hkjc', meeting)


def test_database_copy_with_other_date_is_conflict(tmp_path):
    meeting = _meeting(tmp_path)
    db = tmp_path / 'HKJC_Race_Results_Database/hkjc results 2026 27/2026-12-26'
    db.mkdir(parents=True)
    payload = json.loads((meeting / '2026-12-26_ShaTin_全日賽果.json').read_text())
    payload['2']['racedate'] = '2026-12-20'
    (db / 'full_day_results.json').write_text(json.dumps(payload, ensure_ascii=False))
    with pytest.raises(RuntimeError, match='日期'):
        core.find_existing_results_file('hkjc', meeting)


def test_database_only_results_are_used(tmp_path):
    meeting = _meeting(tmp_path)
    local = meeting / '2026-12-26_ShaTin_全日賽果.json'
    db = tmp_path / 'HKJC_Race_Results_Database/hkjc results 2026 27/2026-12-26'
    db.mkdir(parents=True)
    (db / 'full_day_results.json').write_bytes(local.read_bytes())
    local.unlink()
    assert core.find_existing_results_file('hkjc', meeting) == db / 'full_day_results.json'


def test_explicit_file_without_identity_rejected(tmp_path):
    """指定另一日資料夾嘅檔、內容冇 racedate：以前放行（覆核第 11 點）。"""
    meeting = _meeting(tmp_path)
    other = tmp_path / 'elsewhere' / 'full_day_results.json'
    other.parent.mkdir()
    payload = json.loads((meeting / '2026-12-26_ShaTin_全日賽果.json').read_text())
    for value in payload.values():
        value.pop('racedate')
    other.write_text(json.dumps(payload, ensure_ascii=False))
    verified = core.verified_hkjc_results(meeting, files=[other])
    assert verified.status == 'incomplete'


def test_old_partial_results_are_retried_into_a_new_version(tmp_path, monkeypatch):
    """舊版只有 R1（R1 仲缺第二名）：唔准直接重用；原件保留，補抓另存版本，再入庫。"""
    meeting = _meeting(tmp_path)
    original = meeting / '2026-12-26_ShaTin_全日賽果.json'
    complete = original.read_bytes()
    partial = json.loads(complete)
    del partial['2']
    partial['1']['results'] = [r for r in partial['1']['results'] if r['pos'] != '2']
    original.write_text(json.dumps(partial, ensure_ascii=False))
    before = original.read_bytes()
    commands, synced = [], []

    def extractor(cmd, label, ok_codes=(0,)):
        commands.append(cmd)
        Path(cmd[3]).write_bytes(complete)
    monkeypatch.setattr(core, 'run_logged_command', extractor)
    monkeypatch.setattr(core, '_import_hkjc_sync', lambda: lambda folder: synced.append(folder) or [])
    path = core.ensure_results_file('hkjc', meeting, 'https://example.org/?RaceDate=2026/12/26')
    assert path.name == '2026-12-26_ShaTin_全日賽果.補抓1.json'
    assert commands[0][2:] == ['2026-12-26', str(meeting / path.name), 'ShaTin']
    assert original.read_bytes() == before and synced == [meeting]


def test_provisional_or_wrong_venue_partial_cannot_be_reused(tmp_path, monkeypatch):
    meeting = _meeting(tmp_path)
    original = meeting / '2026-12-26_ShaTin_全日賽果.json'
    payload = json.loads(original.read_text())
    payload['1']['provisional'] = True
    original.write_text(json.dumps(payload, ensure_ascii=False))
    assert core.find_existing_results_file('hkjc', meeting) is None
    payload['1'].pop('provisional')
    payload['1']['venue'] = 'HappyValley'
    original.write_text(json.dumps(payload, ensure_ascii=False))
    with pytest.raises(RuntimeError, match='場地'):
        core.find_existing_results_file('hkjc', meeting)


def test_rail_uses_explicit_results(tmp_path):
    sys.path.insert(0, str(ROOT / '.agents/skills/hkjc_racing/hkjc_reflector/scripts'))
    import hkjc_rail_bias_ledger as rail
    meeting = tmp_path / '2026-12-26_ShaTin'
    meeting.mkdir()

    def payload(going):
        return {'1': {'race_no': 1, 'going': going, 'results': [
            {'pos': str(n), 'horse_no': str(n), 'draw': str(n)} for n in range(1, 7)]}}
    (meeting / '2026-12-20_全日賽果.json').write_text(json.dumps(payload('wrong')))
    right = meeting / '2026-12-26_全日賽果.json'
    right.write_text(json.dumps(payload('right')))
    assert rail.race_rows(meeting, results_file=right)[0]['going'] == 'right'
