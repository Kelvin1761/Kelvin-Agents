import gzip
import importlib.util
import json
from pathlib import Path


def test_build_filters_withdrawals_and_ambiguous_profiles(tmp_path):
    script = Path(__file__).resolve().parents[3] / '.agents/skills/hkjc_racing/hkjc_race_extractor/scripts/hkjc_pit_sections_build.py'
    spec = importlib.util.spec_from_file_location('rating_history_build', script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    source = tmp_path / 'horses.jsonl.gz'
    rows = [
        {'horse_id': 'HK_2020_A123', 'runs': [{'date': '01/11/2026', 'pos': '2', 'rating': '40'}, {'date': '02/11/2026', 'pos': 'WV', 'rating': '39'}, {'date': 'invalid', 'pos': '1'}]},
        {'horse_id': 'HK_2020_B123', 'runs': [{'date': '01/11/2026', 'pos': '2'}, {'date': '01/11/2026', 'pos': '3'}]},
        {'horse_id': 'A123', 'runs': []},
        {'horse_id': 'HK_2020_C123', 'runs': []},
        {'horse_id': 'HK_2020_C123', 'runs': []},
    ]
    with gzip.open(source, 'wt', encoding='utf-8') as stream:
        for row in rows:
            stream.write(json.dumps(row) + '\n')
    table = module.rating_history_table(source)
    assert set(table['horses']) == {'HK_2020_A123', 'HK_2020_B123'}
    assert len(table['horses']['HK_2020_B123']) == 2
    assert [r['date'] for r in table['horses']['HK_2020_A123']] == ['2026-11-01']


def test_extend_trainer_counts_only_after_matched_previous_start(tmp_path):
    script = Path(__file__).resolve().parents[3] / '.agents/skills/hkjc_racing/hkjc_race_extractor/scripts/hkjc_pit_sections_build.py'
    spec = importlib.util.spec_from_file_location('rating_history_build', script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    source = tmp_path / 'horses.jsonl.gz'
    hid = 'HK_2020_A123'
    with gzip.open(source, 'wt', encoding='utf-8') as stream:
        stream.write(json.dumps({'horse_id': hid, 'runs': [
            {'date': '01/11/2026', 'pos': '2', 'rating': '40'}]}) + '\n')
    baseline = module.rating_history_table(source)
    folder = tmp_path / '2026-11-08_ShaTin'
    folder.mkdir()
    official = folder / (folder.name + '_全日賽果.json')
    result = dict(pos='1', horse_no='2', horse_name='測試(A123)', trainer='陳')
    race = dict(racedate='2026-11-08', race_no=1, venue='ShaTin', results=[result])
    official.write_text(json.dumps({'1': race}))
    previous = dict(race_date_full='2026/11/01', placing_raw='2', rating=40)
    data = dict(profile_runs=[previous], current_rating=38)
    horse = dict(horse_name='測試', trainer='陳', hkjc_horse_id=hid, trackwork={'horseid': hid}, _data=data)
    meta = dict(race_number=1, race_date='2026-11-08', venue='沙田AWT')
    card = folder / 'Race_1_Logic.json'

    def pairs():
        card.write_text(json.dumps({'race_analysis': meta, 'horses': {'2': horse}}))
        table = module.rating_history_table(source, results_root=tmp_path)
        assert table['horses'] == baseline['horses']
        return table['trainer_pairs']

    matched = pairs()
    assert len(matched) == 1
    from hkjc_racing_engine.rating_manage import trainer_drop_rates
    assert trainer_drop_rates(matched, '2026-11-08') == {}
    assert trainer_drop_rates(matched, '2026-11-09')['陳'] == (None, 1, '2026-11-08')
    for obj, key, value in ((meta, 'venue', '跑馬地'), (meta, 'race_date', '2026-11-09'),
                            (horse, 'trainer', '李'), (horse, 'horse_name', '另一匹'),
                            (horse['trackwork'], 'horseid', 'HK_2020_A125'),
                            (previous, 'rating', 39), (previous, 'placing_raw', 'WV'),
                            (previous, 'race_date_full', '2026/11/08'), (data, 'current_rating', None)):
        original = obj[key]
        obj[key] = value
        assert not pairs()
        obj[key] = original
    for entries in (None, [], {'2': []}, {'2': None}, {'2': {'hkjc_horse_id': ['bad']}}):
        card.write_text(json.dumps({'race_analysis': meta, 'horses': entries}))
        assert module.rating_history_table(source, results_root=tmp_path)['trainer_pairs'] == []
    for obj, key, value in ((horse, 'trackwork', 'bad'), (horse, '_data', 'bad'),
                            (data, 'profile_runs', ['bad']), (data, 'profile_runs', {})):
        original = obj[key]
        obj[key] = value
        assert not pairs()
        obj[key] = original
    del data['profile_runs']
    data.update(rating_trend='40→39', recent_6_detail='第1仗(01/11/2026 第四班): 2名 2')
    assert pairs() == matched
    race['venue'] = '沙田'
    official.write_text(json.dumps({'1': race}))
    assert pairs() == matched
    broken = tmp_path / '2026-11-09_HappyValley'
    broken.mkdir()
    (broken / (broken.name + '_全日賽果.json')).write_text('{bad')
    assert pairs() == matched
    race['results'].append(result)
    official.write_text(json.dumps({'1': race}))
    assert not pairs()
