from datetime import datetime, timedelta, timezone
import pytest
import learning_snapshot_observer as observer


def test_heartbeat_stale_and_fresh(tmp_path, monkeypatch):
    monkeypatch.setattr(observer, 'WITNESS_ROOT', tmp_path)
    monkeypatch.setattr(observer, 'manifests', lambda root: iter(()))
    observer.observe(root=tmp_path, data_root=tmp_path, now=datetime.now(timezone.utc) - timedelta(hours=27))
    with pytest.raises(observer.WitnessOffline):
        observer.verified_observations(root=tmp_path)
    observer.observe(root=tmp_path, data_root=tmp_path, now=datetime.now(timezone.utc))
    assert observer.verified_observations(root=tmp_path) == []


def test_fixed_rows_do_not_change_and_offline_raises(tmp_path, monkeypatch):
    monkeypatch.setattr(observer, 'WITNESS_ROOT', tmp_path)
    monkeypatch.setattr(observer, 'manifests', lambda root: iter(()))
    observer.observe(root=tmp_path, data_root=tmp_path)
    with observer.fixed_observations():
        assert observer.first_observation('au', 'x', datetime.now(timezone.utc) + timedelta(days=1), root=tmp_path) is None
        (tmp_path / 'learning' / 'snapshot_observer_status.json').unlink()
        with pytest.raises(observer.WitnessOffline):
            observer.first_observation('au', 'x', datetime.now(timezone.utc) + timedelta(days=1), root=tmp_path)
