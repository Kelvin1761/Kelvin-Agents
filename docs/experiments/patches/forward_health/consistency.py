"""Bounded, read-only aggregate forward board/registry consistency diagnostic."""
import argparse
import ast
from collections import Counter
from datetime import datetime, timezone
import importlib.util
import json
from pathlib import Path
import stat

REPO = Path(__file__).resolve().parents[4]
SKILLS = REPO / '.agents/skills'
REGISTRY = {
    'au': SKILLS / 'au_racing/au_daily_auto/au_forward_tracker.py',
    'hkjc': SKILLS / 'hkjc_racing/hkjc_daily_auto/hkjc_forward_tracker.py',
    'nba': SKILLS / 'nba/nba_daily_auto/nba_forward_tracker.py',
}
TENNIS_ARMS = REPO / 'tennis-wong-choi/src/tennis_wc/select/featured_shadow.py'
BOARD = SKILLS / 'shared_wong_choi/forward_board.py'
MAX_BYTES = 2 * 1024 * 1024  # read budget only; never an operational threshold
MAX_ROWS = 5000
spec = importlib.util.spec_from_file_location('forward_health_board', BOARD)
fb = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fb)


def bounded(path):
    path = Path(path)
    if path.is_symlink():
        raise ValueError('symlink')
    with path.open('rb') as f:
        info = __import__('os').fstat(f.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_BYTES:
            raise ValueError('not regular or over read budget')
        raw = f.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError('over read budget')
    return raw


def registry(path):
    tree = ast.parse(bounded(path))
    node = next((n.value for n in tree.body if isinstance(n,ast.AnnAssign) and isinstance(n.target,ast.Name) and n.target.id == 'FORWARD_TESTS'),None)
    if not isinstance(node,(ast.Tuple,ast.List)):
        raise ValueError('unsupported registry syntax')
    out, stopped, external = [], [], []
    for item in node.elts:
        if not (isinstance(item,ast.Call) and isinstance(item.func,ast.Name) and item.func.id == 'ForwardTest' and item.args and isinstance(item.args[0],ast.Constant) and isinstance(item.args[0].value,str)):
            raise ValueError('nonliteral test key')
        key = item.args[0].value
        out.append(key)
        if any(k.arg == 'stopped' and isinstance(k.value,ast.Constant) and k.value.value is True for k in item.keywords):
            stopped.append(key)
        if any(k.arg == 'ready_from_status' and isinstance(k.value,ast.Constant) and k.value.value is True for k in item.keywords):
            external.append(key)
    return out, stopped, external


def tennis_keys(path):
    tree = ast.parse(bounded(path))
    node = next((n.value for n in tree.body if isinstance(n,ast.AnnAssign) and isinstance(n.target,ast.Name) and n.target.id == 'ARMS'), None)
    if not isinstance(node,ast.Dict) or any(not isinstance(k,ast.Constant) or not isinstance(k.value,str) for k in node.keys):
        raise ValueError('unsupported tennis arms')
    arms = [k.value for k in node.keys]
    # publisher intentionally merges no_data_gate into featured_gated.
    return ['featured','featured_gated','sharp','earliest_price'] + ['shadow_'+x for x in arms if x != 'no_data_gate']


def read_payload(path):
    def unique(items):
        result = dict(items)
        if len(result) != len(items):
            raise ValueError('duplicate JSON field')
        return result
    data = json.loads(bounded(path), object_pairs_hook=unique)
    if not isinstance(data,dict) or not isinstance(data.get('tests'),list) or len(data['tests']) > MAX_ROWS:
        raise ValueError('invalid board shape or row budget')
    return data


def inspect(domain, payload, expected, stopped, now, external=()):
    rows = payload['tests']
    out = {'rows':len(rows), 'registry_static':len(expected), 'duplicate_registry_keys':len(expected)-len(set(expected))}
    if payload.get('domain') != domain:
        out['domain_mismatch'] = 1
    try:
        updated = datetime.fromisoformat(payload['updated_at'].replace('Z','+00:00'))
        if updated.utcoffset() is None:
            raise ValueError('timezone')
        age = (now-updated).total_seconds()/3600
        out['board_age_hours'] = round(age,1)
        out['board_stale_by_existing_policy'] = age > fb.STALE_HOURS[domain]
        out['future_timestamp'] = age < 0
    except (KeyError,ValueError,TypeError,OverflowError):
        out['invalid_updated_at'] = 1
    keys = [r.get('key') for r in rows if isinstance(r,dict) and isinstance(r.get('key'),str) and r['key']]
    counts = Counter(keys)
    out['invalid_or_missing_keys'] = len(rows)-len(keys)
    out['duplicate_key_values'] = sum(n-1 for n in counts.values() if n>1)
    actual = set(keys)
    out['static_registry_keys_absent'] = len(set(expected)-actual)
    out['board_keys_outside_static_registry'] = len(actual-set(expected))
    out['dynamic_learning_prefix_rows'] = sum(k.startswith('learn_') for k in keys)
    out['auxiliary_error_rows'] = sum(k in ('worker_start_error','learning_registry') for k in keys)
    out['explicitly_stopped_registry_not_stopped_on_board'] = sum(1 for key in stopped if key in actual and any(isinstance(r,dict) and r.get('key') == key and r.get('status') != 'stop' for r in rows))
    statuses = Counter(r.get('status') if isinstance(r,dict) and isinstance(r.get('status'),str) else 'invalid' for r in rows)
    out['statuses'] = {k:statuses[k] for k in fb.STATUSES}
    out['unknown_status_rows'] = sum(v for k,v in statuses.items() if k not in fb.STATUSES)
    out['missing_numeric_count_or_minimum'] = sum(1 for r in rows if not isinstance(r,dict) or type(r.get('count')) is not int or type(r.get('minimum')) is not int)
    out['negative_numeric_fields'] = sum(1 for r in rows if isinstance(r,dict) for k in ('count','minimum') if type(r.get(k)) is int and r[k] < 0)
    reached = [r for r in rows if isinstance(r,dict) and r.get('status') == 'collecting' and type(r.get('count')) is int and type(r.get('minimum')) is int and r['count'] >= r['minimum']]
    out['collecting_at_or_above_displayed_minimum'] = len(reached)
    out['of_those_using_external_ready_flag'] = sum(r.get('key') in external for r in reached)
    experiments = Counter(r['experiment'] for r in rows if isinstance(r,dict) and isinstance(r.get('experiment'),str) and r['experiment'])
    out['repeated_experiment_identifiers'] = sum(v-1 for v in experiments.values() if v>1)
    # Partial NBA learning rows have an independent source timestamp. Only apply
    # the existing NBA stale age if such rows exist; do not infer no-race days.
    if domain == 'nba' and out['dynamic_learning_prefix_rows']:
        try:
            at = datetime.fromisoformat(payload['rows_updated_at'].replace('Z','+00:00'))
            if at.utcoffset() is None: raise ValueError('timezone')
            age = (now-at).total_seconds()/3600
            out['dynamic_rows_age_hours'] = round(age,1)
            out['dynamic_rows_stale_by_existing_policy'] = age > fb.STALE_HOURS['nba']
            out['dynamic_rows_future_timestamp'] = age < 0
        except (KeyError, ValueError, TypeError, OverflowError):
            out['dynamic_rows_timestamp_unverified'] = 1
    return out


def audit(root, now):
    if now.utcoffset() is None: raise ValueError('timezone required')
    out = {}
    for domain in fb.DOMAINS:
        try:
            expected, stopped, external = (tennis_keys(TENNIS_ARMS), [], []) if domain == 'tennis' else registry(REGISTRY[domain])
            payload = read_payload(Path(root) / (domain + '.json'))
            out[domain] = inspect(domain, payload, expected, stopped, now, external)
        except FileNotFoundError:
            out[domain] = {'unavailable':'missing board or registry'}
        except (OSError,ValueError,TypeError,SyntaxError,UnicodeError):
            out[domain] = {'unavailable':'unreadable or invalid board/registry'}
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--board-root',required=True)
    p.add_argument('--at',help='timezone-aware time; defaults UTC now')
    a = p.parse_args()
    now = datetime.fromisoformat(a.at.replace('Z','+00:00')) if a.at else datetime.now(timezone.utc)
    print(json.dumps(audit(a.board_root,now),indent=2,sort_keys=True))

if __name__ == '__main__':
    main()
