"""Read tracker-published progress; never calculate or resurrect a verdict."""
import json
import os
import time
from datetime import datetime, timezone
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
