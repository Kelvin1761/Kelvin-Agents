"""Frozen forward rule: 200 settled bets per specified arm; day-clustered ROI CI."""
import json
import random
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[4]
NBA = REPO / '.agents/skills/nba'
sys.path.insert(0, str(NBA))
from nba_daily_auto import nba_bonus_sgm as bonus  # noqa: E402

TESTS = {'BR4': (4, 'Ladbrokes'), 'BR3': (3, 'Sportsbet')}
EXPERIMENT = 'bet_return_sgm_v1'


def _rows(ledger=None):
    return bonus.settled_records(ledger_root=Path(ledger).parent if ledger is not None else None)


def _used(rows, test):
    n, platform = TESTS[test]
    days = defaultdict(list)
    for r in rows:
        if (r.get('rule') == EXPERIMENT and r['leg_count'] == n and r['platform'] == platform
                and r['state'] in ('won', 'one_miss', 'lost')):
            days[r['target_date']].append(r)
    used = []
    for day in sorted(days):
        used.append(days[day])
        if sum(map(len, used)) >= 200:
            break
    return used


def status(ledger=None, analysis=None, *, rows=None):
    rows = _rows(ledger) if rows is None else rows
    out = {}
    for test in TESTS:
        used = _used(rows, test)
        count = sum(map(len, used))
        out[test] = {'bets': count, 'days': len(used), 'checkpoint': {'bets': 200}, 'ready': count >= 200}
    return out


def _profit(row):
    return row['odds'] - 1 if row['state'] == 'won' else -.3 if row['state'] == 'one_miss' else -1.


def evaluate(ledger=None, analysis=None, out_dir=None, *, force=False, only=None, rows=None):
    rows = _rows(ledger) if rows is None else rows
    progress = status(rows=rows)
    output = {}
    for test in TESTS:
        if only and test != only:
            continue
        path = Path(out_dir or (REPO / 'reports')) / f'{EXPERIMENT}-{test}-result.json'
        if path.exists() and not force:
            output[test] = json.loads(path.read_text()); continue
        if not progress[test]['ready']:
            output[test] = {'status': 'not_ready', 'progress': progress[test]}; continue
        days = _used(rows, test)
        values = [_profit(r) for day in days for r in day]
        rng = random.Random(20261207)
        samples = []
        for _ in range(2000):
            sample = [rng.choice(days) for _ in days]
            profits = [_profit(r) for d in sample for r in d]
            samples.append(sum(profits) / len(profits))
        samples.sort(); ci = [samples[50], samples[1949]]
        result = {'test': test, 'experiment': EXPERIMENT, 'evaluated_at': datetime.now(timezone.utc).isoformat(),
                  'n_bets': len(values), 'days': len(days), 'roi': sum(values) / len(values), 'ci95': ci,
                  'pass': ci[0] > 0, 'progress': progress[test]}
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix('.tmp'); tmp.write_text(json.dumps(result, ensure_ascii=False, indent=2)); tmp.replace(path)
        output[test] = result
    return output
