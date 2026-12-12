"""Frozen pre-change outputs for three locally stored, read-only game packages."""
import hashlib
import json
from dataclasses import asdict
from pathlib import Path

import pytest

from nba_engine import report
from nba_engine.run import analyse
import nba_steady_policy

ROOT = Path.home() / 'WongChoiData/Wong Choi NBA Analysis/2026-12-11 NBA Analysis'
BASELINE = {
    'CHI_ORL': '1879eeff3656de35e010209fdec1c5f316d6908d59752bcb889705c11868c925',
    'TOR_MIL': 'd4e77f676d99e49c481eaa6b00ec011abc3c2fe2bd3aa609f2c0138becb0defd',
    'UTA_LAL': '96046a9935c7b03f33b849168f69f781f702a326c9a6cb23585ac8ce0db04c00',
}

@pytest.mark.parametrize('tag', BASELINE)
def test_stored_game_matches_prechange(tag, monkeypatch):
    paths = [ROOT / f'Sportsbet_Odds_{tag}.json', ROOT / f'nba_game_data_{tag}.json']
    if not all(p.is_file() for p in paths):
        pytest.skip('local stored package unavailable')
    odds, package = (json.loads(p.read_text()) for p in paths)
    monkeypatch.setattr(nba_steady_policy, 'paused_reason', lambda **kw: None)
    legs, combo, quote, diagnostics = analyse(odds, package, quote=lambda *a: None, paused=None)
    assert legs
    result = {'legs': [asdict(x) for x in legs], 'featured': diagnostics['featured'],
              'report': report.render(odds, package, legs, combo, quote, diagnostics, paused=None)}
    digest = hashlib.sha256(json.dumps(result, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    assert digest == BASELINE[tag]
