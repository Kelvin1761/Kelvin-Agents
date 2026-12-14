"""Partial Bet Return settlement replay; selection and other policies are not covered."""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve()
REPO = HERE.parents[5]
sys.path.insert(0, str(REPO / '.agents/skills/nba'))
from nba_daily_auto import nba_bonus_sgm as bonus  # noqa: E402


def check():
    fixtures = json.loads(HERE.with_name('bet_return.json').read_text())
    for case in fixtures:
        day = case['record']
        rows = [{**pick, 'state': bonus.settle_pick(pick, case['settlements'])}
                for pick in day['picks']]
        assert [r['state'] for r in rows] == case['expected_states'], day['target_date']
        assert bonus.roi(rows) == case['expected_roi'], day['target_date']
    return len(fixtures)


if __name__ == '__main__':
    print(f'Bet Return settlement/ROI: {check()} days matched; selection and other policies not checked')
