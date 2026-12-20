"""Offline, synthetic-only probes of existing TennisExplorer failure boundaries.

Run from any directory: python3 redirect_probe.py. No network or database access.
This reports current behaviour, not source recovery or settlement decisions.
"""
from __future__ import annotations
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / 'tennis-wong-choi' / 'src'))
from tennis_wc.sources.providers.tennisexplorer_provider import (  # noqa: E402
    SourceLayoutChanged, validated_results_page,
)
from tennis_wc.run import results_extracted  # noqa: E402


def inspect_page(html: str) -> dict:
    """Report parser behaviour without emitting source content or identities."""
    try:
        rows, skipped = validated_results_page(html)
    except SourceLayoutChanged:
        return {'accepted': False, 'reason': 'layout_changed'}
    return {'accepted': True, 'rows': len(rows), 'skipped': skipped,
            'empty_is_proof_of_no_events': False}


def inspect_archive_gate() -> dict:
    review = {'results': {'lookup_winners_seen': 1,
                          'tennisexplorer': {'errors': ['synthetic failure']}},
              'pending_for_date': 1}
    return {'target_pending': 1, 'source_error': True,
            'archive_gate_allows': results_extracted(review),
            'neighbour_result_proves_target_complete': False}


def main() -> None:
    print(json.dumps({'wrong_content': inspect_page('<html>unavailable</html>'),
                      'empty_marker': inspect_page('<table class="result"></table>'),
                      'archive_gate': inspect_archive_gate()}, sort_keys=True))


if __name__ == '__main__':
    main()
