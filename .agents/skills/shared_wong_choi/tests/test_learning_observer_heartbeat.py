from datetime import datetime, timedelta, timezone
import pytest
import learning_snapshot_observer as observer


def test_heartbeat_stale_and_fresh(tmp_path, monkeypatch):
    monkeypatch.setattr(observer, 'WITNESS_ROOT', tmp_path)
    monkeypatch.setattr(observer, 'manifests', lambda root, **kwargs: iter(()))
    observer.observe(root=tmp_path, data_root=tmp_path, now=datetime.now(timezone.utc) - timedelta(hours=27))
    with pytest.raises(observer.WitnessOffline):
        observer.verified_observations(root=tmp_path)
    observer.observe(root=tmp_path, data_root=tmp_path, now=datetime.now(timezone.utc))
    assert observer.verified_observations(root=tmp_path) == []


def test_fixed_rows_do_not_change_and_offline_raises(tmp_path, monkeypatch):
    monkeypatch.setattr(observer, 'WITNESS_ROOT', tmp_path)
    monkeypatch.setattr(observer, 'manifests', lambda root, **kwargs: iter(()))
    observer.observe(root=tmp_path, data_root=tmp_path)
    with observer.fixed_observations():
        assert observer.first_observation('au', 'x', datetime.now(timezone.utc) + timedelta(days=1), root=tmp_path) is None
        (tmp_path / 'learning' / 'snapshot_observer_status.json').unlink()
        with pytest.raises(observer.WitnessOffline):
            observer.first_observation('au', 'x', datetime.now(timezone.utc) + timedelta(days=1), root=tmp_path)


def test_fixed_batch_verifies_chain_once_for_100_lookups(tmp_path, monkeypatch):
    from learning_chain import Chain
    monkeypatch.setattr(observer, 'WITNESS_ROOT', tmp_path)
    monkeypatch.setattr(observer, 'manifests', lambda root, **kwargs: iter(()))
    observer.observe(root=tmp_path, data_root=tmp_path)
    original = Chain.verify
    calls = []
    def verify(self, *args, **kwargs):
        calls.append(1)
        return original(self, *args, **kwargs)
    monkeypatch.setattr(Chain, 'verify', verify)
    with observer.fixed_observations(root=tmp_path):
        for _ in range(100):
            observer.first_observation('nba', 'x', datetime.now(timezone.utc) + timedelta(days=1), root=tmp_path)
    assert len(calls) == 1


def test_polling_deadline_and_changed_chain(tmp_path, monkeypatch):
    from learning_chain import Chain
    now = datetime(2026, 12, 8, 2, tzinfo=timezone.utc)
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None): return now
    monkeypatch.setattr(observer, 'datetime', Clock)
    monkeypatch.setattr(observer, 'WITNESS_ROOT', tmp_path)
    monkeypatch.setattr(observer, 'manifests', lambda root, **kwargs: iter(()))
    observer.observe(data_root=tmp_path, now=now - timedelta(minutes=30))
    assert observer.verified_observations() == []
    observer.observe(data_root=tmp_path, now=now - timedelta(minutes=30, seconds=1))
    with pytest.raises(observer.WitnessOffline): observer.verified_observations()
    observer.observe(data_root=tmp_path, now=now)
    with observer.fixed_observations():
        chain = Chain(tmp_path, 'snapshot_observations')
        with chain.locked():
            rows = chain.verify()
            chain.append(rows, {'event': 'conflict', 'at': now.isoformat()})
        with pytest.raises(observer.WitnessChanged):
            with observer.unchanged_observations():
                pytest.fail('must not seal')


def test_heartbeat_fifo_is_offline(tmp_path, monkeypatch):
    import os
    monkeypatch.setattr(observer, 'WITNESS_ROOT', tmp_path)
    monkeypatch.setattr(observer, 'manifests', lambda root, **kwargs: iter(()))
    observer.observe(root=tmp_path, data_root=tmp_path)
    heartbeat = tmp_path / 'learning' / 'snapshot_observer_status.json'
    heartbeat.unlink()
    os.mkfifo(heartbeat)
    with pytest.raises(observer.WitnessOffline):
        observer.verified_observations(root=tmp_path)
