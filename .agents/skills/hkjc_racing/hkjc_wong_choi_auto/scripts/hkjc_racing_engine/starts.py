"""HKJC start counts follow replay except for the Chinese withdrawal marker.

This is independent of the strict withdrawal whitelist used for display:
unrecognised nonempty codes, including TNP and SCR, count as starts here.
"""


def is_valid_start(raw):
    """Exclude Chinese withdrawals in addition to replay's exclusions."""
    pos = str(raw or '').strip().upper()
    return bool(pos) and not pos.startswith('W') and pos not in {'VOID', '退出'}
