"""Shared HKJC start status and career classification."""
WITHDRAWN_CODES = frozenset({'WV', 'WV-A', 'WX', 'WX-A', 'SCR', 'WXNR', 'TNP', 'VOID'})
STARTED_NO_FINISH_CODES = frozenset({'PU', 'UR', 'FE', 'DNF', 'DISQ', 'DQ', 'BD', 'SU', 'LR'})


def classify_finish_status(finish, status_raw=''):
    """Display status only; start counts use starts.is_valid_start instead."""
    code = str(status_raw or '').strip().upper()
    if code in WITHDRAWN_CODES:
        return 'withdrawn'
    if code in STARTED_NO_FINISH_CODES:
        return 'started_no_finish'
    try:
        if int(finish or 0) > 0:
            return 'finished'
    except (ValueError, TypeError):
        pass
    return 'unknown'


def classify_career(hk_starts, *, debut=False, imported=False, unverified=False):
    if unverified:
        return 'HISTORY_UNVERIFIED'
    if debut and hk_starts == 0:
        return 'IMPORTED_DEBUT' if imported else 'DEBUT'
    return 'EARLY_CAREER' if hk_starts <= 5 else 'ESTABLISHED'
