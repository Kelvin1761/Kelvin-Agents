import json
from services.hkjc_rating_manage import load_rating_manage
from models.race import HorseAnalysis


def test_logic_history_is_aligned_and_serialized(tmp_path):
    path = tmp_path / 'Race_1_Auto_Analysis.md'
    logic = {'race_analysis': {'race_date': '2026-12-20'}, 'horses': {'1': {'_data': {
        'current_rating': 40, 'rating_trend': '42→44→46→46→48→50 → 下降',
        'recent_6_detail': ' | '.join(f'第{i}仗({day}/11/2026 第四班): 8名 5-1/2' for i, day in enumerate(['25','20','15','10','05','01'], 1))}}}}
    path.with_name('Race_1_Logic.json').write_text(json.dumps(logic), encoding='utf-8')
    result = load_rating_manage(path)[1]
    assert result['two_large_defeats_drop'] is True
    assert result['first_drop'] is None
    assert HorseAnalysis(horse_number=1, horse_name='測試', rating_manage=result).model_dump()['rating_manage'] == result
    logic['horses']['1']['_data']['rating_trend'] = '42→未知→46→46→48→50'
    path.with_name('Race_1_Logic.json').write_text(json.dumps(logic), encoding='utf-8')
    assert load_rating_manage(path)[1]['rest_low_rating'] is None


def test_extended_history_requires_exact_six_and_excludes_today(tmp_path, monkeypatch):
    import wongchoi_paths
    root = tmp_path / 'root'
    monkeypatch.setattr(wongchoi_paths, 'HK_RACING', root)
    table_dir = root / 'HKJC_Sections'
    table_dir.mkdir(parents=True)
    days = [f'2026-11-{d:02}' for d in (25, 20, 15, 10, 5, 1)]
    history = [{'date': day, 'rating': rating, 'pos': '2'} for day, rating in zip(days + ['2026-10-20', '2026-10-10'], [60, 62, 64, 65, 66, 67, 70, 71])]
    history.insert(0, {'date': '2026-12-20', 'rating': 999, 'pos': '1'})
    (table_dir / 'rating_history.json').write_text(json.dumps({'version': 1, 'horses': {'HK_2020_A123': history}}))
    profile = [{'race_date_full': day, 'rating': row['rating'], 'placing': '2'} for day, row in zip(days, history[1:])]
    path = tmp_path / 'Race_1_Auto_Analysis.md'
    horse = {'hkjc_horse_id': 'HK_2020_A123', '_data': {'current_rating': 50, 'profile_runs': profile}}
    logic = {'race_analysis': {'race_date': '2026-12-20'}, 'horses': {'1': horse}}
    def load():
        path.with_name('Race_1_Logic.json').write_text(json.dumps(logic))
        return load_rating_manage(path)[1]
    assert load()['first_drop'] is not None
    assert load()['second_drop'] is not None
    profile[0]['rating'] = 999
    assert load()['first_drop'] is None
    profile[0]['rating'] = 60
    horse['trackwork'] = {'horseid': 'HK_2021_B123'}
    assert load()['first_drop'] is None
    horse['trackwork'] = {}
    profile.pop()
    assert load()['first_drop'] is None


def test_trainer_rate_uses_all_profiles_and_minimum_20(tmp_path, monkeypatch):
    import wongchoi_paths
    root = tmp_path / 'root'
    monkeypatch.setattr(wongchoi_paths, 'HK_RACING', root)
    table_dir = root / 'HKJC_Sections'
    table_dir.mkdir(parents=True)
    profiles = {f'HK_2020_A{i:03}': [{'date': '2026-11-01', 'rating': 40, 'trainer': 'T', 'pos': '1' if i == 0 else '2'}, {'date': '2026-10-01', 'rating': 42, 'trainer': 'T', 'pos': '2'}] for i in range(20)}
    path = tmp_path / 'Race_1_Auto_Analysis.md'
    path.with_name('Race_1_Logic.json').write_text(json.dumps({'race_analysis': {'race_date': '2026-12-20'}, 'horses': {'1': {'trainer': 'T', '_data': {}}}}))
    table = table_dir / 'rating_history.json'
    table.write_text(json.dumps({'version': 1, 'horses': profiles}))
    result = load_rating_manage(path)[1]
    assert result['trainer_drop_rate'] == 0.05 and result['trainer_drop_n'] == 20
    profiles.pop(next(iter(profiles)))
    table.write_text(json.dumps({'version': 1, 'horses': profiles}))
    assert 'trainer_drop_rate' not in load_rating_manage(path)[1]


def test_grouped_cache_and_asof_ambiguity(tmp_path, monkeypatch):
    import wongchoi_paths
    from services.hkjc_rating_manage import _history_for_day
    root = tmp_path / 'root'
    monkeypatch.setattr(wongchoi_paths, 'HK_RACING', root)
    folder = root / 'HKJC_Sections'
    folder.mkdir(parents=True)
    table = folder / 'rating_history.json'
    profiles = {f'HK_2020_A{i:03}': [
        {'date': '2026-11-01', 'rating': 40, 'trainer': 'T', 'pos': '1'},
        {'date': '2026-10-01', 'rating': 42, 'trainer': 'T', 'pos': '2'}] for i in range(20)}
    path = tmp_path / 'Race_1_Auto_Analysis.md'
    logic = path.with_name('Race_1_Logic.json')
    logic.write_text(json.dumps({'race_analysis': {'race_date': '2026-12-20'}, 'horses': {'1': {'trainer': 'T'}}}))
    def write():
        table.write_text(json.dumps({'version': 1, 'horses': profiles}))
    _history_for_day.cache_clear()
    write()
    before = load_rating_manage(path)[1]
    load_rating_manage(path)
    assert _history_for_day.cache_info().hits >= 1
    profiles['HK_2020_A000'] += [{'date': '2027-01-01', 'rating': 35, 'pos': '2'}, {'date': '2027-01-01', 'rating': 36, 'pos': '1'}]
    write()
    assert load_rating_manage(path)[1] == before
    profiles['HK_2020_A000'] += [{'date': '2026-12-20', 'rating': 35, 'pos': '2'}, {'date': '2026-12-20', 'rating': 36, 'pos': '1'}]
    write()
    assert load_rating_manage(path)[1] == before
    assert before['trainer_drop_last_date'] == '2026-11-01'
    table.write_text('{bad')
    assert 'trainer_drop_rate' not in load_rating_manage(path)[1]
    table.unlink()
    assert 'trainer_drop_rate' not in load_rating_manage(path)[1]


def test_embedded_snapshot_preferred_and_aligned(tmp_path, monkeypatch):
    import wongchoi_paths
    monkeypatch.setattr(wongchoi_paths, 'HK_RACING', tmp_path / 'missing')
    days = [f'2026-11-{d:02}' for d in (25, 20, 15, 10, 5, 1)] + ['2026-10-20', '2026-10-10']
    rows = [{'date': day, 'rating': rating} for day, rating in zip(days, [60, 62, 64, 65, 66, 67, 70, 71])]
    profile = [{'race_date_full': row['date'], 'rating': row['rating'], 'placing': '2'} for row in rows[:6]]
    hid = 'HK_2020_A123'
    horse = {'hkjc_horse_id': hid, 'trackwork': {'horseid': hid}, '_data': {'current_rating': 50, 'profile_runs': profile, 'rating_history': {'horse_id': hid, 'entries': rows}}}
    path = tmp_path / 'Race_1_Auto_Analysis.md'
    def load():
        path.with_name('Race_1_Logic.json').write_text(json.dumps({'race_analysis': {'race_date': '2026-12-20'}, 'horses': {'1': horse}}))
        return load_rating_manage(path)[1]
    assert load()['first_drop'] is not None
    rows.extend([{'date': '2026-12-20', 'rating': 99}] * 2)
    assert load()['first_drop'] is not None
    profile[0]['rating'] = 99
    assert load()['first_drop'] is None


def test_trainer_extra_records_apply_only_after_race_day(tmp_path):
    from services.hkjc_rating_manage import _history_for_day
    import sys
    from pathlib import Path
    root = Path(__file__).resolve().parents[3]
    sys.path.insert(0, str(root / '.agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts'))
    path = tmp_path / 'rating_history.json'
    pair = [{'date': '2026-11-08', 'rating': 38, 'pos': '2', 'trainer': '陳'},
            {'date': '2026-11-01', 'rating': 40}]
    horses = {f'HK_2020_A{i:03}': pair for i in range(19)}
    extra = [{'date': '2026-11-15', 'rating': 37, 'pos': '1', 'trainer': '陳'}, pair[0]]
    path.write_text(json.dumps({'version': 1, 'horses': horses, 'trainer_pairs': [extra]}))
    for day, count, rate in [('2026-11-15', 19, None), ('2026-11-16', 20, .05)]:
        profiles, rates = _history_for_day(path, 1, 1, 1, day)
        assert profiles == horses
        assert rates['陳'][:2] == (rate, count)
