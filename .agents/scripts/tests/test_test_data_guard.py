"""Regression coverage for the pytest data-write guard."""
import os
from pathlib import Path

import pytest


def test_real_data_write_is_blocked_and_recorded(request, monkeypatch):
    guard = request.config.pluginmanager.getplugin('wongchoi_test_isolation')
    assert guard is not None
    attempts = []
    monkeypatch.setattr(guard, '_violations', attempts)
    target = guard._REAL_HOME / 'WongChoiData' / 'guard-test'
    with pytest.raises(PermissionError, match='pytest blocked'):
        target.write_text('must never reach disk')
    assert attempts == [('open', str(target))]
    assert not guard._protected(Path(os.environ['WONGCHOI_DATA_ROOT']) / 'test')
