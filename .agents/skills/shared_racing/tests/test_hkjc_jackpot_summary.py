"""All text below is synthetic; parser never contacts an external source."""
from pathlib import Path
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from hkjc_jackpot_summary import parse_summary

BODY = '''12月13日 - 沙田
賽事日期: 13/12/2026(星期日)
11 場 首場開跑時間: 12:30
場地資訊
...
彩池
...
孖T (D-T)\t第一口孖T：第 2,3 場
第二口孖T：第 4,5 場
三T (T-T)\t場次：5,6,7
六環彩 (6UP)\t第一口六環彩：第 1,2,3,4,5,6 場
第二口六環彩：第 6,7,8,9,10,11 場
獨贏過關\t場次：所有場次
...
彩池\t多寶\t預計派彩
三T\t$3,000,000\t$8,000,000
第一口 六寶獎\t$400,000\t$1,000,000
第二口 六寶獎\t無\t$2,000,000
第一口 孖T\t無\t$1,000,000
第二口 孖T\t$700,000\t$6,000,000
停賽復出騎師
...'''


def parse(text=BODY, **kw):
    return parse_summary(text, **({'day': '2026-12-13', 'venue': '沙田', 'races': 11} | kw))


def test_complete_summary_and_six_up_is_only_the_all_winner_award():
    data = parse()
    assert data['first_race_at'] == '2026-12-13T12:30:00+08:00'
    assert data['estimated_not_guaranteed'] is True
    assert data['pools']['三T'][0]['legs'] == [5, 6, 7]
    assert data['pools']['孖T'][0]['jackpot_hkd'] == 0
    assert data['pools']['六環彩'][1] == {'ordinal': 2, 'legs': [6, 7, 8, 9, 10, 11],
        'jackpot_hkd': 0, 'estimated_dividend_hkd': 2000000, 'dividend_kind': 'six_up_all_winners'}


@pytest.mark.parametrize('old,new', [
    ('12月13日 - 沙田', '12月14日 - 沙田'),
    ('13/12/2026(星期日)', '13/12/2026(星期一)'),
    ('11 場 首場開跑時間: 12:30', '11 場 首場開跑時間: 25:30'),
    ('彩池\t多寶\t預計派彩', '彩池\t多寶\t派彩'),
    ('彩池\t多寶\t預計派彩', '彩池\t多寶\t預計派彩\n彩池\t多寶\t預計派彩'),
    ('場次：5,6,7', '場次：5,7,8'),
    ('第二口孖T：第 4,5 場', '第三口孖T：第 4,5 場'),
    ('第二口 六寶獎\t無\t$2,000,000', '第二口 六寶獎\t\t$2,000,000'),
    ('$3,000,000', '$30,00,000'),
    ('第一口 六寶獎', '第一口 六環彩'),
    ('第二口 孖T\t$700,000\t$6,000,000', '第一口 孖T\t$700,000\t$6,000,000'),
    ('孖T (D-T)', '孖T (wrong)'),
])
def test_malformed_and_ambiguous_inputs_fail_closed(old, new):
    with pytest.raises(ValueError):
        parse(BODY.replace(old, new))


@pytest.mark.parametrize('kwargs', [dict(day='2026-12-14'), dict(venue='跑馬地'), dict(races=10)])
def test_expected_identity_mismatch(kwargs):
    with pytest.raises(ValueError):
        parse(**kwargs)


def test_only_literal_none_can_represent_zero():
    for token in ('$0', '$00', '$0.00', '0', '-', '沒有'):
        with pytest.raises(ValueError):
            parse(BODY.replace('第二口 六寶獎\t無', '第二口 六寶獎\t' + token))
    assert parse()['pools']['六環彩'][1]['jackpot_hkd'] == 0
