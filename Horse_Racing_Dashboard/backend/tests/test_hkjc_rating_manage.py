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
