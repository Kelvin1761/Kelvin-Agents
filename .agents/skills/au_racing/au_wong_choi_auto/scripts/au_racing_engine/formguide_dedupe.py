"""Conservative identity check for verified AU Formguide venue aliases."""
import re


def duplicate_alias_row(seen, venue, race_no, date, distance, is_trial):
    """Track aliases per run; leave repeated rows with identical names alone."""
    name = re.sub(r'\s+', ' ', str(venue).replace('**(TRIAL)**', '').strip()).casefold()
    if name not in {'cranbourne', 'southside cranbourne'}:
        return False
    key = ('cranbourne', str(race_no), str(date), str(distance).lower().removesuffix('m'), bool(is_trial))
    previous = seen.setdefault(key, set())
    duplicate = any(prior != name for prior in previous)
    previous.add(name)
    return duplicate
