import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
from services.benter_forward_board import phase_and_label, skip_summary


def test_shared_progress_wording():
    assert phase_and_label(0, today_s='2026-12-18', switch_day='2026-12-20')[1] == '新版12月20日起計'
    assert phase_and_label(19, today_s='2026-12-20')[1] == '累積緊 19／20 個賽日，夠數先校準'
    assert phase_and_label(20, today_s='2026-12-20')[1] == '測試中 20／60 個賽日'
    assert phase_and_label(60, today_s='2026-12-20')[1] == '等緊評估'
    assert phase_and_label(60, today_s='2026-12-20', judged=True)[1] == '已評估'
    assert phase_and_label(None, today_s='2026-12-20')[1] == '進度未更新'


def test_skip_reasons_are_translated_and_before_switch_hidden():
    assert skip_summary({'before_switch': 44}) is None
    assert skip_summary({'no_probability': 4, 'before_switch': 44}) == '機率計唔到 4 場'
    assert skip_summary({'runner_mismatch': 2, 'odds_meeting_mismatch': 1}) == '場次或馬匹對唔上 3 場'
    assert skip_summary({'scratched_field_mismatch': 9}) == '報價時已有馬退出，名單對唔上 9 場'
    assert skip_summary({'score_after_quote': 9}) == '首份評分遲過報價 9 場'
    assert skip_summary({'no_eligible_early_quote': 7}) == '截點前冇當日合資格報價 7 場'
    assert skip_summary({'unexpected_reason': 1}) == '其他原因 1 場'
