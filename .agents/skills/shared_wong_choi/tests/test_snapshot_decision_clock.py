import json
from datetime import datetime, timezone
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import shared_wong_choi.immutable_snapshot as snapshots


def test_decision_and_completion_clocks_are_distinct(tmp_path, monkeypatch):
    decision = datetime(2026, 1, 1, tzinfo=timezone.utc)
    completion = datetime(2026, 1, 1, 1, tzinfo=timezone.utc)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return completion.astimezone(tz)

    (tmp_path / 'report.md').write_text('prediction')
    monkeypatch.setattr(snapshots, 'datetime', Clock)
    checked = []
    snapshot = snapshots.create_immutable_snapshot(
        tmp_path, domain='au', event_id='test', patterns=['report.md'],
        at=decision, seal_at_completion=True, preserve_decision_time=True,
        validate_seal=checked.append,
    )
    manifest = json.loads((snapshot / 'manifest.json').read_text())
    assert datetime.fromisoformat(manifest['created_at']) == decision
    assert datetime.fromisoformat(manifest['sealed_completed_at']) == completion
    assert snapshot.name.startswith(decision.strftime('%Y%m%dT%H%M%S'))
    assert checked and all(at == completion for at in checked)
