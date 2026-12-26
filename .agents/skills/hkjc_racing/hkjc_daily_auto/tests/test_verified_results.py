"""統一賽果入口：三態、身份、排位表核對、平頭馬、provisional、版本揀選。"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import hkjc_verified_results as v  # noqa: E402
from verified_fixture import official_meeting, write_card  # noqa: E402


def rows(*positions, names=None):
    return [{'pos': pos, 'horse_no': str(n), 'horse_name': (names or {}).get(n, f'馬{n}')}
            for n, pos in enumerate(positions, 1)]


def load(meeting, **kw):
    return v.load_verified_results(meeting.name[:10], meeting.name[11:], meeting_dir=meeting, db_roots=[], **kw)


def edit(path, change):
    payload = json.loads(path.read_text())
    change(payload)
    path.write_text(json.dumps(payload, ensure_ascii=False))


def test_complete_returns_exact_verified_bytes(tmp_path):
    meeting = tmp_path / '2026-12-26_ShaTin'
    path = official_meeting(meeting, {2: rows('1', '2', '3', '4')})
    got = load(meeting)
    assert got.complete and got.path == path and got.raw == path.read_bytes()
    assert set(got.races) == {'1', '2'}


def test_no_file_is_incomplete_not_conflict(tmp_path):
    meeting = tmp_path / '2026-12-26_ShaTin'
    meeting.mkdir()
    got = load(meeting)
    assert (got.status, got.reason) == (v.INCOMPLETE, v.NO_RESULTS)


def test_folder_date_is_only_for_locating(tmp_path):
    """20 日資料夾入面放咗 26 日賽果（檔名冇日期）：唔准當 20 日樣本。"""
    meeting = tmp_path / '2026-12-20_ShaTin'
    official_meeting(meeting, {1: rows('1', '2', '3')}, day='2026-12-26')
    got = load(meeting)
    assert got.status == v.CONFLICT and '2026-12-26' in got.reason


def test_filename_date_must_match(tmp_path):
    meeting = tmp_path / '2026-12-26_ShaTin'
    official_meeting(meeting, {1: rows('1', '2', '3')}, name='2026-12-20_ShaTin_全日賽果.json')
    assert load(meeting).status == v.CONFLICT


def test_provisional_and_missing_identity_are_incomplete(tmp_path):
    meeting = tmp_path / '2026-12-26_ShaTin'
    path = official_meeting(meeting, {1: rows('1', '2', '3')})
    edit(path, lambda p: p['1'].update(provisional=True))
    assert load(meeting).status == v.INCOMPLETE
    edit(path, lambda p: (p['1'].pop('provisional'), p['1'].pop('racedate')))
    got = load(meeting)
    assert got.status == v.INCOMPLETE and got.missing == (1,)


def test_racecard_name_mismatch_is_conflict(tmp_path):
    meeting = tmp_path / '2026-12-26_ShaTin'
    path = official_meeting(meeting, {1: rows('1', '2', '3')})
    edit(path, lambda p: p['1']['results'][2].update(horse_name='別隻馬'))
    assert load(meeting).status == v.CONFLICT


def test_runner_missing_from_results_is_incomplete(tmp_path):
    meeting = tmp_path / '2026-12-26_ShaTin'
    official_meeting(meeting, {1: rows('1', '2', '3')}, cards={1: {str(n): f'馬{n}' for n in range(1, 5)}})
    got = load(meeting)
    assert got.status == v.INCOMPLETE and '4' in got.reason


def test_withdrawals_are_excluded(tmp_path):
    meeting = tmp_path / '2026-12-26_ShaTin'
    field = {'1': '馬1', '2': '馬2', '3': '馬3', '4': '馬4', '5': '馬5 (退出)'}
    results = rows('1', '2', '3', 'WV')  # 4 號賽日退出；5 號排位表已標退出，賽果冇列
    official_meeting(meeting, {1: results}, cards={1: field})
    assert load(meeting).complete


BLANK = dict(draw='', lbw='', running_positions='', finish_time='', win_odds='')  # 抽取器退出列嘅真實寫法


def test_unnumbered_withdrawal_and_brand_codes(tmp_path):
    meeting = tmp_path / '2026-12-26_ShaTin'
    results = rows('1', '2', '3', names={1: '馬1(A123)'}) + [{'pos': '', 'horse_no': '', 'horse_name': '馬4', **BLANK}]
    path = official_meeting(meeting, {1: results}, cards={1: {str(n): f'馬{n}' for n in range(1, 5)}})
    assert load(meeting).complete
    # 無馬號空白列都要五欄證據：帶咗完賽時間就唔係退出
    edit(path, lambda p: p['1']['results'][3].update(finish_time='1:09.50'))
    assert load(meeting).status == v.INCOMPLETE
    edit(path, lambda p: p['1']['results'][3].pop('finish_time'))
    assert load(meeting).status == v.INCOMPLETE


def test_all_official_status_codes_share_one_classifier(tmp_path):
    """UR／FE／DISQ 有出閘唔入名次；WXNR／退出／--- 係退出；全部唔再令全日變未齊。"""
    meeting = tmp_path / '2026-12-26_ShaTin'
    data = rows('1', '2', '3', 'UR', 'FE', 'DISQ', 'WXNR', '退出', '---')
    official_meeting(meeting, {1: data})
    assert load(meeting).complete


def test_withdrawal_with_unknown_number_is_conflict(tmp_path):
    meeting = tmp_path / '2026-12-26_ShaTin'
    path = official_meeting(meeting, {1: rows('1', '2', '3', 'WV')})
    edit(path, lambda p: p['1']['results'][3].update(horse_no='99'))
    assert load(meeting).status == v.CONFLICT


def test_dead_heat_must_be_marked_on_both(tmp_path):
    meeting = tmp_path / '2026-12-26_ShaTin'
    path = official_meeting(meeting, {1: rows('1', '2 平頭馬', '2 平頭馬', '4')})
    assert load(meeting).complete
    edit(path, lambda p: p['1']['results'][2].update(pos='2'))
    assert load(meeting).status == v.INCOMPLETE


def test_extra_race_beyond_racecard_is_conflict(tmp_path):
    meeting = tmp_path / '2026-12-26_ShaTin'
    path = official_meeting(meeting, {1: rows('1', '2', '3')})
    edit(path, lambda p: p.update({'2': dict(p['1'], race_no=2)}))
    assert load(meeting).status == v.CONFLICT


def test_supplement_version_completes_and_keeps_original(tmp_path):
    meeting = tmp_path / '2026-12-26_ShaTin'
    original = official_meeting(meeting, {2: rows('1', '2', '3')}, name='2026-12-26_ShaTin_全日賽果.json')
    complete = original.read_bytes()
    edit(original, lambda p: p.pop('2'))
    assert load(meeting).status == v.INCOMPLETE
    version = v.next_results_path(meeting, '2026-12-26', 'ShaTin')
    assert version.name == '2026-12-26_ShaTin_全日賽果.補抓1.json'
    version.write_bytes(complete)
    got = load(meeting)
    assert got.complete and got.path == version
    assert v.next_results_path(meeting, '2026-12-26', 'ShaTin').name.endswith('補抓2.json')


def test_newest_complete_local_version_wins_over_original_and_database(tmp_path):
    """原件完整、補抓1 同名次但 metadata 新：全部讀者都要揀補抓1；資料庫只做核對。"""
    meeting = tmp_path / '2026-12-26_ShaTin'
    original = official_meeting(meeting, {1: rows('1', '2', '3')}, name='2026-12-26_ShaTin_全日賽果.json')
    version = meeting / '2026-12-26_ShaTin_全日賽果.補抓1.json'
    version.write_bytes(original.read_bytes())
    edit(version, lambda p: p['1'].update(going='好地（修訂）'))
    season = tmp_path / 'db' / 'hkjc results 2026 27'
    (season / '2026-12-26').mkdir(parents=True)
    (season / '2026-12-26' / 'full_day_results.json').write_bytes(original.read_bytes())
    got = v.load_verified_results('2026-12-26', 'ShaTin', meeting_dir=meeting, db_roots=[season])
    assert got.complete and got.path == version and got.races['1']['going'] == '好地（修訂）'


def test_two_verified_copies_with_different_placings_conflict(tmp_path):
    meeting = tmp_path / '2026-12-26_ShaTin'
    original = official_meeting(meeting, {1: rows('1', '2', '3')}, name='2026-12-26_ShaTin_全日賽果.json')
    version = meeting / '2026-12-26_ShaTin_全日賽果.補抓1.json'
    version.write_bytes(original.read_bytes())
    edit(version, lambda p: (p['1']['results'][0].update(pos='2'), p['1']['results'][1].update(pos='1')))
    assert load(meeting).status == v.CONFLICT


def test_database_copy_is_checked_too(tmp_path):
    meeting = tmp_path / '2026-12-26_ShaTin'
    local = official_meeting(meeting, {1: rows('1', '2', '3')})
    season = tmp_path / 'db' / 'hkjc results 2026 27'
    (season / '2026-12-26').mkdir(parents=True)
    db = season / '2026-12-26' / 'full_day_results.json'
    db.write_bytes(local.read_bytes())
    edit(db, lambda p: p['1'].update(venue='HappyValley'))
    assert v.load_verified_results('2026-12-26', 'ShaTin', meeting_dir=meeting, db_roots=[season]).status == v.CONFLICT


def test_readiness_must_agree_with_racecards(tmp_path):
    meeting = tmp_path / '2026-12-26_ShaTin'
    official_meeting(meeting, {1: rows('1', '2', '3')})
    (meeting / 'Extraction_Readiness.json').write_text(json.dumps(
        {'meeting_date': '2026-12-26', 'expected_races': 2, 'races': [{'race': 1}, {'race': 2}]}))
    assert load(meeting).status == v.INCOMPLETE
    write_card(meeting, 2, {'1': 'x'})
    assert load(meeting).status == v.INCOMPLETE  # 第二場排位表有，賽果冇


def test_request_venue_aliases_and_folder_request():
    assert v.folder_request(Path('2026-12-26_ShaTin')) == ('2026-12-26', 'ShaTin')
    assert v.folder_request(Path('2026-12-26_HappyValley')) == ('2026-12-26', 'HappyValley')
    assert v.canonical_venue('沙田') == v.canonical_venue('ST') == 'ShaTin'
    assert v.canonical_date('2026/12/26') == '2026-12-26'
    assert v.load_verified_results('bad', 'ShaTin', meeting_dir=Path('.')).status == v.CONFLICT


def test_unreadable_copy_is_retryable(tmp_path, monkeypatch):
    meeting = tmp_path / '2026-12-26_ShaTin'
    path = official_meeting(meeting, {1: rows('1', '2', '3')})
    original = Path.read_bytes
    def read(p):
        if p == path:
            raise OSError('暫時讀唔到')
        return original(p)
    monkeypatch.setattr(Path, 'read_bytes', read)
    assert load(meeting).status == v.INCOMPLETE


def test_invalid_placed_status_is_not_withdrawal(tmp_path):
    meeting = tmp_path / '2026-12-26_ShaTin'
    path = official_meeting(meeting, {1: rows('1', '2', '3', '4')})
    for bad in ('???', '0', '', 'WTF'):
        edit(path, lambda p: p['1']['results'][3].update(pos=bad))
        assert load(meeting).status == v.INCOMPLETE


def test_supplement_keeps_nonstandard_original_name(tmp_path):
    meeting = tmp_path / '2026-12-26_ShaTin'
    path = official_meeting(meeting, {1: rows('1', '2', '3')}, name='2026-12-26_沙田_全日賽果.json')
    assert v.next_results_path(meeting, '2026-12-26', 'ShaTin') != meeting / '2026-12-26_ShaTin_全日賽果.json'
    assert path.exists()


def test_official_nonfinishers_and_evidenced_numbered_withdrawal(tmp_path):
    meeting = tmp_path / '2026-12-26_ShaTin'
    data = rows('1', '2', '3', 'DNF', 'PU', '')
    data[-1].update(draw='---', lbw='---', running_positions='---', finish_time='---', win_odds='---')
    path = official_meeting(meeting, {1: data})
    assert load(meeting).complete
    edit(path, lambda p: p['1']['results'][-1].pop('win_odds'))
    assert load(meeting).status == v.INCOMPLETE


def test_reserve_takes_number_of_coded_withdrawal(tmp_path):
    """2026-07-12 沙田 R9：8 號禾道豐退出（WV、冇馬號），後備包裝天王補上同一個號碼。"""
    meeting = tmp_path / '2026-07-12_ShaTin'
    field = rows('1', '2', '3', '4', names={2: '包裝天王(K570)'})
    field.append({'pos': 'WV', 'horse_no': '', 'horse_name': '禾道豐(L264)', 'draw': '---', 'win_odds': '---'})
    official_meeting(meeting, {1: field}, cards={1: {'1': '馬1', '2': '禾道豐', '3': '馬3', '4': '馬4'}})
    assert load(meeting).complete


def test_absent_race_counts_as_abandoned_only_after_days(tmp_path, monkeypatch):
    """2026-11-14 沙田 R6 取消：當日要繼續等，過三日其他場次照用；寫咗一半就唔算取消。"""
    from datetime import date
    meeting = tmp_path / '2026-11-14_ShaTin'
    path = official_meeting(meeting, {3: rows('1', '2', '3', '4')})
    edit(path, lambda p: p.pop('2'))
    monkeypatch.setattr(v, '_hk_today', lambda: date(2026, 11, 15))
    assert load(meeting).status == v.INCOMPLETE
    monkeypatch.setattr(v, '_hk_today', lambda: date(2026, 11, 17))
    got = load(meeting)
    assert got.complete and got.missing == (2,) and set(got.races) == {'1', '3'}
    edit(path, lambda p: p['3'].update(results=p['3']['results'][:1]))
    assert load(meeting).status == v.INCOMPLETE
