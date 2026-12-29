"""Read tracker-published progress; never calculate or resurrect a verdict."""
import json
import os
import time
from datetime import date, datetime, timezone
from pathlib import Path


def read_forward_board(domain):
    base = os.environ.get('WC_FORWARD_BOARD_ROOT')
    if not base:
        if os.environ.get('PYTEST_CURRENT_TEST'):
            return None
        base = Path(os.environ.get('WONGCHOI_CONTROL_STATE_ROOT') or Path.home() / 'WongChoiData' / 'WongChoiControl') / 'forward_tests'
    try:
        path = Path(base) / f'{domain}.json'
        if time.time() - path.stat().st_mtime > 48 * 3600:
            return {}
        payload = json.loads(path.read_text(encoding='utf-8'))
        for stamp in (payload.get('generated_at'), payload.get('updated_at')):
            if stamp is not None:
                dt = datetime.fromisoformat(stamp.replace('Z', '+00:00'))
                if dt.tzinfo is None or (datetime.now(timezone.utc) - dt).total_seconds() > 48 * 3600:
                    return {}
        if payload.get('domain') != domain or not isinstance(payload.get('tests'), list):
            return {}
        rows = payload['tests']
        return {r['key']: r for r in rows if isinstance(r, dict) and isinstance(r.get('key'), str) and sum(isinstance(x, dict) and x.get('key') == r['key'] for x in rows) == 1}
    except FileNotFoundError:
        return None
    except (OSError, ValueError, TypeError, AttributeError):
        return {}


def progress(row, fallback):
    if not isinstance(row, dict) or row.get('status') not in ('collecting', 'ready', 'decided', 'stop') or type(row.get('count')) is not int or row['count'] < 0 or row.get('minimum') != 60 or row.get('unit') != '賽日':
        return (fallback if row is None else None), False
    return row['count'], row['status'] in ('decided', 'stop')


# Shared presentation vocabulary for both domains and dashboard snapshots.
ARM_NAMES = {
    'hkjc_win_t10': ('馬會賽前10分鐘', '獨贏'),
    'hkjc_pla_t10': ('馬會賽前10分鐘', '位置'),
    'bf_t10': ('Betfair 賽前10分鐘', '獨贏'),
    'bf_place_t10': ('Betfair 賽前10分鐘', '位置'),
    'sb_early': ('Sportsbet 早盤', '獨贏'),
    'sb_place_early': ('Sportsbet 早盤', '位置'),
}
SKIP_REASONS = {
    'before_switch': None, 'already_sealed': None,
    'no_probability': '機率計唔到', 'no_quote': '欠報價或評分快照',
    'no_eligible_quote_or_snapshot': '欠報價或評分快照',
    'missing_odds_file': '欠報價檔',
    'invalid_odds_file': '報價檔無法核實',
    'no_eligible_early_quote': '截點前冇當日合資格報價',
    'no_unique_early_quote': '無法確認唯一早段報價',
    'scratched_field_mismatch': '報價時已有馬退出，名單對唔上',
    'score_after_quote': '首份評分遲過報價',
    'no_unique_eligible_score': '無法確認唯一合資格評分快照',
    'no_eligible_scoring_snapshot': '欠報價或評分快照',
    'invalid_scoring_rows': '欠報價或評分快照',
    'invalid_prices': '賠率無效',
    'missing_or_invalid_win_price': '賠率無效',
    'missing_or_invalid_pla_price': '賠率無效',
    'odds_meeting_mismatch': '場次或馬匹對唔上',
    'runner_mismatch': '場次或馬匹對唔上',
    'duplicate_scoring_runners': '場次或馬匹對唔上',
    'duplicate_or_invalid_scoring_runners': '場次或馬匹對唔上',
    'scratched_after_seal': '退賽', 'dead_heat_winner': '平頭冠軍，唔計',
    'settle_error': '賽果未能核實', 'missing_race': '賽果未能核實',
    'offline': '資料離線', 'snapshot_offline': '資料離線',
}

def skip_summary(counts):
    translated = {}
    for reason, count in counts.items():
        if not isinstance(reason, str) or type(count) is not int or count <= 0:
            continue
        label = SKIP_REASONS.get(reason, '其他原因')
        if label:
            translated[label] = translated.get(label, 0) + count
    return '、'.join(f'{label} {count} 場' for label, count in sorted(translated.items())) or None

def phase_and_label(n, *, today_s, switch_day=None, judged=False):
    if switch_day and today_s < switch_day:
        day = date.fromisoformat(switch_day)
        return 'pre_switch', f'新版{day.month}月{day.day}日起計'
    if n is None:
        return 'error', '進度未更新'
    if judged:
        return 'judged', '已評估'
    if n >= 60:
        return 'judging', '等緊評估'
    if n >= 20:
        return 'judging', f'測試中 {n}／60 個賽日'
    return 'warmup', f'累積緊 {n}／20 個賽日，夠數先校準'

def describe_arm(status):
    group, market = ARM_NAMES[status['arm']]
    return {**status, 'display_group': group, 'display_market': market}
