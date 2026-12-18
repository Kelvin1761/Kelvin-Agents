import json
import runpy
from pathlib import Path

import pytest


def test_cli_disabled_before_loading_credentials(monkeypatch, capsys):
    monkeypatch.setenv('WC_TELEGRAM_DISABLE', '1')
    path = Path(__file__).resolve().parents[4] / 'scripts' / 'send_telegram_msg.py'
    with pytest.raises(SystemExit) as exc:
        runpy.run_path(str(path), run_name='__main__')
    assert exc.value.code == 0
    assert json.loads(capsys.readouterr().out) == {'ok': True, 'status': 'disabled', 'sent_parts': 0}
