"""Official HKJC finishing positions, including Chinese dead heats."""
import re


def result_position(pos):
    match = re.fullmatch(r"(\d+)(?:\s+平頭馬)?", str(pos or "").strip())
    return int(match.group(1)) if match and int(match.group(1)) >= 1 else None


def normalize_horse_name(name):
    if not isinstance(name, str):
        raise ValueError('invalid horse name')
    return re.sub(r'\s+', '', re.sub(r'\([A-Za-z]\d{3}\)', '', name)).casefold()


def is_unsealed_withdrawal(row, sealed_names):
    """Ignore only an unnumbered, unplaced non-runner outside the seal."""
    if not isinstance(row, dict):
        return False
    name = row.get('horse_name')
    if not isinstance(name, str) or not normalize_horse_name(name):
        return False
    empty = lambda value: value is None or (isinstance(value, str) and not value.strip())
    blank = lambda value: empty(value) or (isinstance(value, str) and value.strip() == '---')
    evidence = ('draw', 'lbw', 'running_positions', 'finish_time', 'win_odds')
    # 欄位要齊而且明確空白；缺欄係損壞資料，唔可以當退出馬。
    if any(key not in row for key in ('horse_no', 'pos', *evidence)):
        return False
    return (empty(row['horse_no']) and empty(row['pos'])
            and all(blank(row[key]) for key in evidence)
            and normalize_horse_name(name) not in {normalize_horse_name(n) for n in sealed_names})


def settlement_conflict(events, prefix=''):
    """A later result supersedes earlier errors; a void always conflicts."""
    last_error = -1
    last_result = -1
    for i, event in enumerate(events):
        kind = event.get('kind')
        if kind == prefix + 'void':
            return True
        if kind == prefix + 'settle_error':
            last_error = i
        elif kind == prefix + 'result':
            last_result = i
    return last_error >= 0 and last_result <= last_error
