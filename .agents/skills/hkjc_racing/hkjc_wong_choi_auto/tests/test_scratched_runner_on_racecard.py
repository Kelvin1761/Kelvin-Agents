"""A runner scratched after the first build must not fail the race (2026-10-11 R4)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import hkjc_auto_orchestrator as orch  # noqa: E402


def test_withdrawn_names_are_recognised():
    for name in ("三軍勇將 (退出)", "三軍勇將（退出）", "MIGHTY COMMANDER (Scratched)", "某馬 退賽"):
        assert orch._is_withdrawn_runner({"horse_name": name})
    for name in ("三軍勇將", "退出馬王", ""):
        assert not orch._is_withdrawn_runner({"horse_name": name})


def test_racecard_runner_set_ignores_scratched_runner():
    card = """班次: 第四班

馬號: 1
馬名: 甲馬
評分: 60

馬號: 3
馬名: 三軍勇將 (退出)
評分: 55
"""
    _, info = orch._parse_racecard_meta(card)
    official = {k for k, e in info.items() if str(k).isdigit() and not orch._is_withdrawn_runner(e)}
    assert official == {"1"}



def test_empty_class_line_does_not_swallow_next_line():
    """EXP-20261112-14：空白「班次:」唔可以食咗下一行做班次。"""
    text = "#### 第一部分：賽事資料 (Race Info)\n場次: 第1場\n班次: \n\n#### 第二部分：馬匹資料 (Horse Info)\n馬號: 1\n馬名: 甲\n"
    race_class, _info = orch._parse_racecard_meta(text)
    assert race_class == ""


def test_class_line_value():
    race_class, _info = orch._parse_racecard_meta("班次: 第三班\n馬號: 1\n馬名: 甲\n")
    assert race_class == "第三班"


def test_optional_foreign_assessment_fields_and_missing_values():
    _, info = orch._parse_racecard_meta(
        '馬號: 1\n馬名: 甲\n評分: -\n國際評分: 121\n評分（港分）: 110\n'
        '訪港類別: VIS\n進口類別: VIS\n馬號: 2\n馬名: 乙\n評分: 90\n國際評分: -\n')
    assert (info['1']['international_rating'], info['1']['hk_rating'],
            info['1']['visiting_category'], info['1']['import_category']) == (121, 110, 'VIS', 'VIS')
    assert info['2']['international_rating'] is None
    assert info['2']['hk_rating'] == 90
    assert info['2']['visiting_category'] is None


def test_reserve_id_does_not_leak_to_previous_runner():
    _, info = orch._parse_racecard_meta(
        '馬號: 1\n馬名: 正選\n馬號: S1\n馬名: 後備\nHKJC馬匹ID: HK_2024_K205\n')
    assert info['1']['hkjc_horse_id'] is None
    assert info['後備']['hkjc_horse_id'] == 'HK_2024_K205'


def test_profile_prefers_trackwork_id_and_warns_on_conflict(monkeypatch, caplog):
    seen = []
    monkeypatch.setattr(orch, '_get_profile_scraper', lambda: lambda hid: seen.append(hid) or {})
    orch._enrich_profile_history({
        '1': {'hkjc_horse_id': 'HK_2024_K205', 'trackwork': {'horseid': 'HK_2023_J123'}},
        '2': {'hkjc_horse_id': 'HK_2024_K206', 'trackwork': {}},
        '3': {'trackwork': {'horseid': 'HK_2023_J124'}},
    })
    assert seen == ['HK_2023_J123', 'HK_2024_K206', 'HK_2023_J124']
    assert '不一致' in caplog.text
