"""HKJC start counts use the frozen historical replay definition.

This is independent of the strict withdrawal whitelist used for display:
unrecognised nonempty codes, including TNP and SCR, count as starts here.
"""


def is_valid_start(raw):
    """Match the original replay _ran predicate exactly, including coercion."""
    pos = str(raw or '').strip().upper()
    return bool(pos) and not pos.startswith('W') and pos != 'VOID'
