"""The shared audit guard must reject writes to the real data root."""
import pytest
import wongchoi_test_isolation as isolation


def test_production_data_write_is_rejected(monkeypatch):
    # Keep this deliberate probe out of the autouse violation ledger.
    with monkeypatch.context() as probe:
        probe.setattr(isolation, "_violations", [])
        with pytest.raises(PermissionError, match="pytest blocked access"):
            isolation._audit_access("open", (str(isolation._REAL_HOME / "WongChoiData" / "probe"), "w", 0))
