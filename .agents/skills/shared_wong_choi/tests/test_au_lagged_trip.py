import importlib.util
import json
import sys
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
spec = importlib.util.spec_from_file_location('au_lagged_trip', HERE / 'au_lagged_trip.py')
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

ROW = 'Orange R1 2026-12-02 1300m cond:Good $27000 Ken Dunbar (5) 59.0kg Flucs:$- $31.00 3rd@800m 2nd@400m. margin:1.93L starters:6 finish:2/6 PF[Source: sportsbet_race_context L600 Delta: -0.01]'


def fixture(tmp_path):
    root = tmp_path / 'au'
    folder = root / 'Archive' / '2026-12-10 Orange Race 1-7'
    folder.mkdir(parents=True)
    fg = folder / '12-10 Race 1 Formguide.md'
    fg.write_text('[1] Master Psychic (13)\n' + ROW + '\n')
    return root, fg


def test_parse_and_conflicts(tmp_path):
    root, fg = fixture(tmp_path)
    row, = m.scan(root, '2026-12-02')[(1, 'master psychic')]
    assert (row['position_800m'], row['position_400m'], row['places_gained_400m']) == (3, 2, 0)
    assert row['race_context_l600_delta'] == -.01
    fg.with_name('12-10 Race 2 Formguide.md').write_text('[2] Master Psychic (2)\n' + ROW.replace('3rd@800m', '4th@800m'))
    assert not m.scan(root, '2026-12-02')[(1, 'master psychic')]


def test_identity_determinism_and_skipped(tmp_path):
    root, fg = fixture(tmp_path)
    reviews = tmp_path / 'reviews'; reviews.mkdir()
    output = tmp_path / 'out'
    assert m.daily('2026-12-01', root, reviews, output)['status'] == 'skipped'
    case = {'meeting': '2026-12-02 Orange Race 1-7', 'race': 2, 'top_pick': {'no': 1, 'name': 'Master Psychic'}, 'winner': {'no': 2, 'name': 'Other'}}
    (reviews / '2026-12-02.json').write_text(json.dumps({'pair_autopsy': {'cases': [case]}}))
    result = m.daily('2026-12-02', root, reviews, output)
    assert result['coverage']['matched'] == 0
    first = (output / '2026-12-02.json').read_bytes()
    m.daily('2026-12-02', root, reviews, output)
    assert (output / '2026-12-02.json').read_bytes() == first
    assert m.week(output, date(2026, 12, 2))['groups']['all_horses']['horses'] == 1


def test_weekly_text_ends_at_the_last_recoverable_day_and_is_empty_without_data(tmp_path):
    from datetime import date
    import json
    assert m.weekly_text(tmp_path, date(2026, 12, 28)) == ''
    trip = {'venue': 'x', 'race': 1, 'horse': 'a', 'fraction_800m': .2, 'places_gained_400m': 2}
    for day in ('2026-12-06', '2026-12-07', '2026-12-08'):       # 12-08 未夠 21 日，唔應該計
        (tmp_path / f'{day}.json').write_text(json.dumps({'date': day, 'cases': [], 'all_horses': [trip]}))
    text = m.weekly_text(tmp_path, date(2026, 12, 28))
    assert '2 匹' in text and '至 2026-12-07' in text and '唔可以用嚟調參' in text


def _review(folder, day, venue, pos):
    folder.mkdir(parents=True, exist_ok=True)
    case = {'meeting': f'{day} {venue} Race 1-7', 'race': 1, 'top_pick': {'no': 1, 'name': 'Master Psychic', 'pos': pos},
            'winner': {'no': 2, 'name': 'Other', 'pos': 1}}
    (folder / f'{day}.json').write_text(json.dumps({'pair_autopsy': {'cases': [case, dict(case, winner={'no': 3, 'name': 'Third', 'pos': 1})]}}))


def test_archived_review_and_venue_alias_match_only_with_the_same_finish(tmp_path):
    root, _ = fixture(tmp_path)
    reviews, output = tmp_path / 'reviews' / 'au', tmp_path / 'out'
    archive = tmp_path / 'reviews' / '_archive' / 'au' / '2026-12'
    _review(archive, '2026-12-02', 'Orange Gardens', 2)             # 已歸檔、場地寫法唔同、名次對得上
    assert m.daily('2026-12-02', root, reviews, output)['coverage']['matched'] == 2
    assert m.week(output, date(2026, 12, 2))['groups']['model_higher']['horses'] == 1        # 同一匹只計一次
    _review(archive, '2026-12-02', 'Orange Gardens', 5)
    assert m.daily('2026-12-02', root, reviews, output)['coverage']['matched'] == 0


def test_sources_after_the_lag_window_and_text_only_differences(tmp_path):
    root, fg = fixture(tmp_path)
    late = root / '2026-12-24 Orange Race 1-7'; late.mkdir()
    (late / 'Formguide.md').write_text('[1] Master Psychic (13)\n' + ROW.replace('3rd@800m', '4th@800m'))
    assert m.scan(root, '2026-12-02')[(1, 'master psychic')][0]['position_800m'] == 3
    fg.with_name('12-10 Race 2 Formguide.md').write_text('[1] Master Psychic (13)\n' + ROW.replace('Ken Dunbar', 'K Dunbar'))
    assert m.scan(root, '2026-12-02')[(1, 'master psychic')]


def test_no_interval_from_too_few_days(tmp_path):
    trip = {'venue': 'x', 'race': 1, 'horse': 'a', 'fraction_800m': .2, 'places_gained_400m': 2}
    for day in range(1, 5):
        (tmp_path / f'2026-12-0{day}.json').write_text(json.dumps({'date': f'2026-12-0{day}', 'cases': [], 'all_horses': [trip]}))
    assert m.week(tmp_path, date(2026, 12, 7))['groups']['all_horses']['ci95_by_day']['mean_gain'] is None
    assert m.default_output_dir().parent.name == 'reviews_lagged'


def test_same_name_same_finish_at_another_track_is_not_borrowed(tmp_path):
    root, fg = fixture(tmp_path)
    reviews, output = tmp_path / 'reviews' / 'au', tmp_path / 'out'
    _review(reviews, '2026-12-02', 'Randwick', 2)
    assert m.daily('2026-12-02', root, reviews, output)['coverage']['matched'] == 0
    fg.with_name('12-10 Race 2 Formguide.md').write_text('[1] Master Psychic (13)\n' + ROW.replace('Orange', 'Randwick').replace('3rd@800m', '5th@800m'))
    result = m.daily('2026-12-02', root, reviews, output)
    assert result['cases'][0]['model_higher']['trip']['position_800m'] == 5        # 兩個場地各自一筆，唔會互相剔除
    assert m.same_venue('Cranbourne', 'Southside Cranbourne') and not m.same_venue('Moonee Valley', 'Yarra Valley')


def test_conflicts_use_the_final_values(tmp_path):
    root, fg = fixture(tmp_path)
    other = fg.with_name('12-10 Race 2 Formguide.md')
    other.write_text('[1] Master Psychic (13)\n' + ROW.replace('-0.01', '+2.30'))
    assert not m.scan(root, '2026-12-02')[(1, 'master psychic')]
    fg.write_text('[1] Master Psychic (13)\n' + ROW.replace('starters:6 ', ''))
    other.write_text('[1] Master Psychic (13)\n' + ROW.replace('starters:6 ', '').replace('2/6', '2/9'))
    assert not m.scan(root, '2026-12-02')[(1, 'master psychic')]


def test_weekly_text_keeps_gain_when_800m_is_missing(tmp_path):
    trip = {'venue': 'x', 'race': 1, 'horse': 'a', 'fraction_800m': None, 'places_gained_400m': 2}
    for day in range(1, 8):
        rows = [trip] if day <= 5 else []
        (tmp_path / f'2026-12-0{day}.json').write_text(json.dumps({'date': f'2026-12-0{day}', 'cases': [], 'all_horses': rows}))
    text = m.weekly_text(tmp_path, date(2026, 12, 28))
    assert '有資料 5 日' in text and '平均追 +2.0 位' in text
