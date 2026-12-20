"""Read-only operational Tennis health facts for Sydney 17–19 Dec 2026.

Aggregate counts only. SQLite is a current snapshot, not a reconstruction of
its state at alert time. No account, raw payload, bets, prices or performance.
"""
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
import json
import re
import sqlite3
import sys
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / '.agents/skills'))
from shared_wong_choi.learning_split import _tennis_db

START, END = '2026-12-17', '2026-12-19'
UTC_START, UTC_END = '2026-12-16T13:00:00Z', '2026-12-19T13:00:00Z'
ALERT_TIME = '2026-12-19T15:38:00Z'
LOG = Path('/Users/imac/Antigravity-repo/tennis-wong-choi/data/logs/tennis_daily_schedule.log')
MAX_LOG = 6_000_000
ZONE = ZoneInfo('Australia/Sydney')


def log_summary(path):
    if not path.is_file() or path.is_symlink():
        return {'availability': 'missing_or_unsafe'}
    if path.stat().st_size > MAX_LOG:
        raise ValueError('log byte budget exceeded')
    days = {}
    for line in path.read_text(encoding='utf-8', errors='replace').splitlines():
        match = re.match(r'^\[([^]]+)\] (.*)$', line)
        if not match:
            continue
        try:
            timestamp = datetime.fromisoformat(match[1])
            if timestamp.tzinfo is None or timestamp.utcoffset() is None:
                continue
            day = timestamp.astimezone(ZONE).date().isoformat()
        except ValueError:
            continue
        if not START <= day <= END:
            continue
        text = match[2]
        entry = days.setdefault(day, {'review_summaries': [], 'lower_tier_matches': [], 'error_categories': {}})
        counts = re.fullmatch(r'Lower-tier corpus: (\d+) matches, \d+ new players', text)
        review = re.fullmatch(r'Review: graded=(\d+) voided=(\d+) pending_for_date=(\d+)', text)
        if counts:
            entry['lower_tier_matches'].append(int(counts[1]))
        if review:
            entry['review_summaries'].append({'graded': int(review[1]), 'voided': int(review[2]), 'pending': int(review[3])})
        marker = 'WARNING: review source_errors: '
        if text.startswith(marker):
            try:
                errors = json.loads(text[len(marker):])
                if not isinstance(errors, list):
                    continue
                for error in errors:
                    if not isinstance(error, dict):
                        continue
                    detail = str(error.get('error') or '')
                    category = ('tennisexplorer_redirect_layout_change' if error.get('source') in ('tennisexplorer','tennisexplorer_history')
                                and 'SourceLayoutChanged' in detail and 'redirected' in detail else 'other_source_error')
                    entry['error_categories'][category] = entry['error_categories'].get(category, 0) + 1
            except (TypeError, ValueError):
                entry['error_categories']['malformed_error_payload'] = entry['error_categories'].get('malformed_error_payload', 0) + 1
    return {'availability': 'read', 'days': days}


def inspect(db=None, log_path=LOG):
    conn = sqlite3.connect(Path(db if db is not None else _tennis_db()).resolve().as_uri() + '?mode=ro', uri=True, timeout=1)
    conn.execute('PRAGMA query_only=ON')
    conn.execute('PRAGMA trusted_schema=OFF')
    try:
        fixtures = conn.execute('''SELECT match_date,coalesce(fixture_status,'NULL'),count(*) FROM matches
            WHERE match_date BETWEEN ? AND ? GROUP BY 1,2 ORDER BY 1,2''', (START,END)).fetchall()
        props = conn.execute('''SELECT match_date,coalesce(result_status,'NULL'),count(*) FROM prop_tracker
            WHERE match_date BETWEEN ? AND ? GROUP BY 1,2 ORDER BY 1,2''', (START,END)).fetchall()
        results = conn.execute('''SELECT m.match_date,r.source_provider,count(*),sum(r.winner_player_id IS NOT NULL)
            FROM match_results r JOIN matches m ON m.id=r.match_id WHERE m.match_date BETWEEN ? AND ?
            GROUP BY 1,2 ORDER BY 1,2''', (START,END)).fetchall()
        history = conn.execute('''SELECT match_date,source_provider,history_status,count(*) FROM player_match_history
            WHERE match_date BETWEEN ? AND ? GROUP BY 1,2,3 ORDER BY 1,2,3''', (START,END)).fetchall()
        pending = conn.execute('''SELECT p.match_date,
              CASE WHEN EXISTS(SELECT 1 FROM match_results r WHERE r.match_id=p.match_id AND r.winner_player_id IS NOT NULL)
              THEN 'result_present' ELSE 'no_winner_result' END, COUNT(*), COUNT(DISTINCT p.match_id)
            FROM prop_tracker p WHERE p.match_date BETWEEN ? AND ? AND p.result_status='PENDING'
            GROUP BY 1,2 ORDER BY 1,2''', (START,END)).fetchall()
        maturity = conn.execute('''SELECT p.match_date,COALESCE(m.fixture_status,'MISSING'),
            CASE WHEN julianday(m.start_time_utc)<julianday(?) THEN 'start_before_alert'
                 WHEN julianday(m.start_time_utc)>=julianday(?) THEN 'start_after_alert'
                 ELSE 'start_unknown' END,COUNT(*),COUNT(DISTINCT p.match_id)
            FROM prop_tracker p LEFT JOIN matches m ON m.id=p.match_id
            WHERE p.match_date BETWEEN ? AND ? AND p.result_status='PENDING'
            GROUP BY 1,2,3 ORDER BY 1,2,3''', (ALERT_TIME,ALERT_TIME,START,END)).fetchall()
        raw = conn.execute('''SELECT date(fetched_at,'+11 hours'),status_code,count(*),max(fetched_at)
            FROM raw_api_responses WHERE provider_name='tennisexplorer' AND julianday(fetched_at)>=julianday(?)
            AND julianday(fetched_at)<julianday(?) GROUP BY 1,2 ORDER BY 1,2''', (UTC_START,UTC_END)).fetchall()
    finally:
        conn.close()
    return {'scope': '2026-12-17 through 2026-12-19 Sydney; current DB snapshot',
            'fixtures_by_date_status': fixtures, 'props_by_date_status': props,
            'results_by_date_source': results, 'history_by_date_source_status': history,
            'pending_by_date_winner_result_presence': pending,
            'pending_by_current_fixture_status_and_current_start_vs_alert': maturity, 'tennisexplorer_fetch_metadata': raw,
            'scheduler_log': log_summary(Path(log_path)),
            'limitations': ['current_db_not_historical_alert_state', 'zero_results_not_proof_of_offseason',
                            'http_success_does_not_prove_valid_results', 'winner_presence_not_settlement_proof']}


if __name__ == '__main__':
    print(json.dumps(inspect(), sort_keys=True, indent=2))
