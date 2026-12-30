import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from investigator_design import LABEL, relabel


def test_design_rules_and_conservative_exclusions():
    f = {'type': 'data_gap', 'field': 'trial_score', 'claim': 'disabled_neutral 60', 'evidence': [{'quote': 'original'}]}
    out = relabel('au', f)
    assert 'label' not in out and out['evidence'] == f['evidence']
    for extra in (' observed', ' 5場正式', ' 漏', ' 60.1'):
        assert 'label' not in relabel('au', dict(f, claim=f['claim'] + extra)) if extra != ' 60.1' else 'label' not in relabel('au', dict(f, claim='disabled_neutral 60.1'))
    assert 'label' not in relabel('au', dict(f, count=2))
    assert 'label' not in relabel('au', dict(f, type='extraction_error'))
    assert relabel('hkjc', {'type': 'pre_race_hint', 'field': 'track_going_score', 'claim': 'policy_neutral'})['label'] == LABEL
    assert 'label' not in relabel('hkjc', {'type': 'model_misuse', 'field': 'track_going', 'claim': 'policy_neutral going錯'})


def test_hkjc_formline_78_design_rule():
    for f in (
        {'type': 'model_misuse', 'field': 'formline_strength_score', 'claim': '賽績線標示中弱卻攞 78 分'},
        {'type': 'pre_race_hint', 'field': 'formline_strength', 'claim': '賽績線弱組攞 78.0'},
        {'type': 'model_misuse', 'field': 'form_line', 'claim': '賽績線強組分數低過弱組'},
        {'type': 'model_misuse', 'field': 'formline_strength_score', 'claim': '中弱分數高過強'},
    ):
        out = relabel('hkjc', f)
        assert out['label'] == LABEL and out['rule_id'] == 'hk_formline_78'
    for dom, f in (
        ('hkjc', {'type': 'extraction_error', 'field': 'formline_strength_score', 'claim': '中弱卻攞 78'}),
        ('au', {'type': 'model_misuse', 'field': 'formline_strength_score', 'claim': '中弱卻攞 78'}),
        ('hkjc', {'type': 'model_misuse', 'field': 'formline_strength_score', 'claim': '中弱卻攞 78.5'}),
        ('hkjc', {'type': 'model_misuse', 'field': 'formline_strength_score', 'claim': '中弱卻攞 78 但重複計對手'}),
        ('hkjc', {'type': 'model_misuse', 'field': 'formline_strength_score', 'claim': '中弱卻攞 78 且漏計頭馬'}),
        ('hkjc', {'type': 'model_misuse', 'field': 'formline_strength_score', 'claim': '中弱卻攞 78', 'count': 2}),
        ('hkjc', {'type': 'model_misuse', 'field': 'formline_strength_score', 'claim': '中弱攞 54 分'}),
    ):
        assert 'label' not in relabel(dom, f)


def test_verified_design_rules_require_their_own_complete_consistent_inputs():
    detail = dict(base=64.6, adjustments=[dict(delta=5.71, factor='PI 走勢穩定獎勵')], final=70.31)
    trend = dict(pi_values=[2, 0, 2], pi_trend='穩定', l400_values=[0, 0, 2], l400_trend='衰退中')
    trial = dict(starts=5, applies=True, places=[6, 5, 5], source='trial_table', replay=56,
                 detail=dict(base=56, adjustments=[], final=56), score=56)
    disabled = dict(starts=6, applies=False, source='disabled_neutral', replay=60, score=60,
                    detail=dict(excluded_by_career_starts=True, final=60), density=[3, 2],
                    preparation=dict(base=60, adjustments=[dict(factor='試閘交代密度足夠', delta=3.38)], final=63.38),
                    prep_score=63.38)
    speed = dict(applies=True, trial_count=2, source='missing_neutral', state='missing', score=60,
                 final=60, valid_count=3, field_count=3, stdev=1, raw=None, source_raw=None,
                 source_delta_text=False, field_flat=False)
    people = dict(base=60, state='derived', base_state='missing', source='jockey_missing_neutral',
                  base_source='jockey_missing_neutral', prize_score=16.4, mix=.5, score=38.2)
    timing = dict(snapshot_id='a', extracted_at='2026-12-27T10:00Z', captured_at='2026-12-27T10:15Z',
                  sealed_at='2026-12-27T10:20Z', published_at='2026-12-27T10:20Z', tip='2026-12-28T01:00Z')
    cases = [
        ('trial_speed', '試閘有 WinningTime，trial_speed_score 60', speed, 'source_delta_text', True),
        ('trial_speed', '試閘速度退返中性', dict(speed, raw=1, source_raw=1, field_count=2, valid_count=2), 'field_count', 3),
        ('trial_speed', '試閘速度退返中性', dict(speed, raw=1, source_raw=1, field_flat=True, stdev=0), 'field_flat', False),
        ('consistency', '整體 PI 穩定但 L400 衰退', dict(detail=detail, replayed=detail, recorded=trend, pi=trend['pi_values'],
            l400=trend['l400_values'], pi_trend='穩定', l400_trend='衰退中', score=70.31), 'score', 70.32 + .01),
        ('trial', '五場正式賽仍計試閘', trial, 'starts', 6),
        ('trial', '六場正式賽 disabled_neutral 60，試閘密度另計', disabled, 'starts', 5),
        ('jockey', '中性基礎跟獎金混合', people, 'state', 'missing'),
        ('trainer', '中性基礎跟獎金混合', dict(people, source='trainer_name+trainer_track_stats', base_source='trainer_name+trainer_track_stats'), 'base', 59),
        ('pace_figure', 'L600 中性混合全程速度', dict(original=60, source='missing_neutral', detail_matches=True,
            state='derived', raw=.5, z=1, score=64.21, replay=64.21), 'detail_matches', False),
        ('class', '歷史降班旗標與今場級數分', dict(reason_codes=['class_drop_strong_formline'], today_move='=',
            today_prize=19500, last_prize=19500, expected_today_move='=', moves=[('↓↓大幅降班', '↓↓大幅降班')],
            detail=dict(base=60, adjustments=[], final=60), score=60, replay=60), 'moves', [('↑升班', '↓↓大幅降班')]),
        ('predicted_pace', '零領放未明但信心 Clear', dict(leaders=[], predicted='未明', expected_pace='未明',
            confidence='Clear', expected='Clear'), 'leaders', [1]),
        ('days', 'Days 抓頁日同賽日差一日', dict(last='2026-12-13', page_date='2026-12-27', race_date='2026-12-28',
            seal_date='2026-12-27', page_days=14, model_days=15), 'page_date', '2026-12-28'),
        ('availability', '傷停更新遲過數據抽取', timing, 'captured_at', timing['published_at']),
    ]
    for key, claim, data, conflicted, bad_value in cases:
        domain = 'nba' if key == 'availability' else 'au'
        f = dict(type='data_gap', field=key, claim=claim, design_inputs={key: data})
        assert relabel(domain, f).get('label') == LABEL, key
        assert relabel(domain, relabel(domain, f)) == relabel(domain, f)
        for bad in ({}, {**data, conflicted: bad_value}, {k: v for k, v in data.items() if k != conflicted}):
            assert 'label' not in relabel(domain, dict(f, design_inputs={key: bad})), (key, bad)
        assert 'label' not in relabel(domain, dict(f, count=2))
