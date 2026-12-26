"""Official HKJC finishing positions, including Chinese dead heats."""
import re


def result_position(pos):
    match = re.fullmatch(r"(\d+)(?:\s+平頭馬|\s*DH)?", str(pos or "").strip(), re.IGNORECASE)
    return int(match.group(1)) if match and int(match.group(1)) >= 1 else None


# 香港賽果每匹馬狀態嘅唯一口徑（統一入口同 Benter 獨贏／入位共用）。
# 碼表跟 crawl_hkjc_jockey_trainer.py（2026/27 季逐人核對）：退出冇出閘；PU／UR／FE／DNF／DISQ 有出閘、唔入名次。
SCRATCH_CODES = frozenset({'WV', 'WV-A', 'WX', 'WX-A', 'WXNR', 'SCR', '退出', '---'})
NONFINISH_CODES = frozenset({'PU', 'UR', 'FE', 'DNF', 'DISQ'})
EVIDENCE = ('draw', 'lbw', 'running_positions', 'finish_time', 'win_odds')


def runner_status(row):
    """回 'finished'／'scratched'／'nonfinisher'；其他（未知碼、空白名次但欠退出證據）回 None。

    空白名次只有五欄（檔位、頭馬距離、走位、時間、獨贏）齊而且明確空白先當退出。"""
    if not isinstance(row, dict):
        return None
    pos = str(row.get('pos') or '').strip()
    if result_position(pos) is not None:
        return 'finished'
    code = pos.upper()
    if code in SCRATCH_CODES:
        return 'scratched'
    if code in NONFINISH_CODES:
        return 'nonfinisher'
    blank = lambda v: v is None or (isinstance(v, str) and v.strip() in ('', '---'))
    if not code and all(k in row and blank(row[k]) for k in EVIDENCE):
        return 'scratched'
    return None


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
    # 欄位要齊而且明確空白；缺欄係損壞資料，唔可以當退出馬。
    if 'horse_no' not in row or 'pos' not in row:
        return False
    return (empty(row['horse_no']) and empty(row['pos']) and runner_status(row) == 'scratched'
            and normalize_horse_name(name) not in {normalize_horse_name(n) for n in sealed_names})


def is_confirmed_race(race, day, venue, number):
    """Only a final, self-consistent official record may exclude a sealed race.

    剔出一場會令錯誤靜咗，所以身份、確認狀態同名次次序都要齊；平頭標記要同名次人數夾。
    """
    try:
        if (not isinstance(race, dict) or race.get('provisional', False) is not False
                or race['racedate'] != day or race['venue'] != venue
                or type(race['race_no']) is not int or str(race['race_no']) != str(number) or not isinstance(race['results'], list)):
            return False
        ranks = {}
        for row in race['results']:
            rank = result_position(row.get('pos'))
            if rank is not None:
                ranks.setdefault(rank, []).append(str(row['pos']).strip().endswith('平頭馬'))
        expected = 1
        for rank, flags in sorted(ranks.items()):
            if rank != expected or any(flag != (len(flags) > 1) for flag in flags):
                return False
            expected += len(flags)
        return expected > 1
    except (AttributeError, KeyError, TypeError, ValueError):
        return False


def reserve_substitution_field(rows, sealed):
    """Return the official {number: name} field when a reserve took a withdrawn
    sealed runner's number, else None.

    Every changed number must belong to a sealed horse listed officially, once, as an
    unnumbered withdrawal, and the replacement must be new. Anything else stays an error.
    """
    try:
        names = {str(n): normalize_horse_name(v) for n, v in sealed.items()}
        if not names or any(not v.strip('-') for v in names.values()) or len(set(names.values())) != len(names):
            return None
        withdrawn, actual, shown = set(), {}, {}
        for row in rows:
            name = normalize_horse_name(row.get('horse_name'))
            # 無號退出列有兩種寫法：名次空白，或者 WV／WX 等退出碼（2026-05 至 07 實檔）
            if not str(row.get('horse_no') or '').strip() and runner_status(row) == 'scratched':
                if name in withdrawn:
                    return None
                withdrawn.add(name)
                continue
            number = str(row.get('horse_no', '')).strip()
            if not name.strip('-') or number in actual or result_position(row.get('pos')) is None:
                return None
            actual[number], shown[number] = name, row['horse_name']
        changed = {n for n in names if actual.get(n) != names[n]}
        if (changed and set(actual) == set(names) and len(set(actual.values())) == len(actual)
                and not withdrawn & set(actual.values())
                and {names[n] for n in changed} == withdrawn & set(names.values())
                and not {actual[n] for n in changed} & set(names.values())):
            return shown
    except (AttributeError, TypeError, ValueError):
        pass
    return None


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


def validate_horse_identities(rows, horses):
    def number(value):
        text = str(value or '').strip()
        return str(int(text)) if text.isdigit() else text
    sealed = {number(n): h.get('horse_name') for n, h in horses.items()}
    if reserve_substitution_field(rows, sealed):
        raise ValueError('reserve substitution')
    for row in rows:
        n = number(row.get('horse_no', ''))
        if n in sealed and (not sealed[n] or not row.get('horse_name') or
                            normalize_horse_name(sealed[n]) != normalize_horse_name(row['horse_name'])):
            raise ValueError('horse identity mismatch')
