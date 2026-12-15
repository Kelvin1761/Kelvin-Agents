"""Dashboard access to the single NBA slip payout definition (nba_engine/slips/payout.py)."""
from pathlib import Path
import sys

_NBA = Path(__file__).resolve().parents[3] / '.agents' / 'skills' / 'nba'
if str(_NBA) not in sys.path:
    sys.path.insert(0, str(_NBA))

from nba_engine.slips.payout import expected_value, profit  # noqa: E402

__all__ = ['expected_value', 'profit']
