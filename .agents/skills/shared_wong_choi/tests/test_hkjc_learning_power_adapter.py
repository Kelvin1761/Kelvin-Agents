"""Exercise the real platform dispatch without reading a production corpus."""
from pathlib import Path
import sys
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import learning_power


def test_hkjc_power_dispatch_uses_dev_window(monkeypatch):
    calls = []
    module = SimpleNamespace(
        run_hkjc=lambda *args: calls.append(args) or {'runs': []},
        run_au=lambda *args: (_ for _ in ()).throw(AssertionError('AU called')),
    )
    loader = SimpleNamespace(exec_module=lambda _: None)
    monkeypatch.setattr(learning_power.importlib.util, 'spec_from_file_location',
                        lambda *args: SimpleNamespace(loader=loader))
    monkeypatch.setattr(learning_power.importlib.util, 'module_from_spec', lambda _: module)
    learning_power._runner('hkjc', 'dev.jsonl', 4, .2)
    assert calls == [('dev.jsonl', .04, .2, 100, 50, 'dev')]
