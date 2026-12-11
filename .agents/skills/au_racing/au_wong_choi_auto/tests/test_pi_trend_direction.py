import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(ROOT / '.agents/scripts'))
from inject_fact_anchors import compute_pi_trends  # noqa: E402


def test_launceston_recent_decline_is_not_masked_by_older_runs():
    values = [0, 5, 6, 6, -4, 4]
    entries = [{'is_trial': False, 'pi': value, 'l400_pi': value} for value in values]
    trends = compute_pi_trends(entries)
    assert trends['pi_trend'] == '衰退中 ⚠️'
    assert trends['l400_pi_trend'] == '衰退中 ⚠️'


def test_three_available_values_and_insufficient_data():
    entries = [{'is_trial': False, 'pi': value, 'l400_pi': value} for value in [2, None, 1, 2]]
    assert compute_pi_trends(entries)['pi_trend'] == '穩定'
    assert compute_pi_trends(entries[:3])['pi_trend'] == '數據不足'


def test_trend_threshold_boundaries():
    for delta, label in [(0.49, '穩定'), (0.5, '微升'), (1.5, '微升'),
                         (1.51, '上升軌 ✅'), (-0.5, '微跌'),
                         (-1.5, '微跌'), (-1.51, '衰退中 ⚠️')]:
        entries = [{'is_trial': False, 'pi': v, 'l400_pi': v} for v in (delta, 0, 0)]
        assert compute_pi_trends(entries)['pi_trend'] == label
