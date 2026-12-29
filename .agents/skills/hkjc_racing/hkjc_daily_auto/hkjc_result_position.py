"""Official HKJC finishing positions, including Chinese dead heats."""
import re
import sys
from pathlib import Path

_reflector = Path(__file__).resolve().parents[1] / "hkjc_reflector" / "scripts"
if str(_reflector) not in sys.path:
    sys.path.insert(0, str(_reflector))
from pit_sources import strict_venue_key


def result_position(pos):
    match = re.fullmatch(r"(\d+)(?:\s+平頭馬|\s*DH)?", str(pos or "").strip(), re.IGNORECASE)
    return int(match.group(1)) if match and int(match.group(1)) >= 1 else None


def is_dead_heat(pos):
    return result_position(pos) is not None and bool(re.search(r'(?:平頭馬|DH)$', str(pos).strip(), re.I))


def normalize_horse_name(name):
    if not isinstance(name, str):
        raise ValueError('invalid horse name')
    return re.sub(r'\s+', '', re.sub(r'\([A-Za-z]\d{3}\)', '', name)).casefold()


def _blank_withdrawal(row):
    """Official non-runner row: identity present and all performance fields explicitly blank."""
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
    return empty(row['pos']) and all(blank(row[key]) for key in evidence)


def is_unsealed_withdrawal(row, sealed_names):
    return (_blank_withdrawal(row) and (row['horse_no'] is None or
            isinstance(row['horse_no'], str) and not row['horse_no'].strip())
            and normalize_horse_name(row['horse_name']) not in {normalize_horse_name(n) for n in sealed_names})


def is_numbered_withdrawal(row):
    """Keep this runner in the field so the caller still verifies its number and name."""
    return _blank_withdrawal(row) and bool(re.fullmatch(r'[1-9][0-9]*', str(row['horse_no']).strip()))


def is_confirmed_race(race, day, venue, number):
    """Only a final, self-consistent official record may exclude a sealed race.

    剔出一場會令錯誤靜咗，所以身份、確認狀態同名次次序都要齊；平頭標記要同名次人數夾。
    """
    try:
        if (not isinstance(race, dict) or race.get('provisional', False) is not False
                or race['racedate'] != day or strict_venue_key(venue) not in {'沙田', '跑馬地'}
                or strict_venue_key(race['venue']) != strict_venue_key(venue)
                or type(race['race_no']) is not int or str(race['race_no']) != str(number) or not isinstance(race['results'], list)):
            return False
        ranks = {}
        for row in race['results']:
            rank = result_position(row.get('pos'))
            if rank is not None:
                ranks.setdefault(rank, []).append(is_dead_heat(row['pos']))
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
            if is_unsealed_withdrawal(row, ()):
                if name in withdrawn:
                    return None
                withdrawn.add(name)
                continue
            number = str(row.get('horse_no', '')).strip()
            if not name.strip('-') or number in actual:
                return None
            if result_position(row.get('pos')) is None and not (
                    is_numbered_withdrawal(row) and names.get(number) == name):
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
