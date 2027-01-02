import pytest


@pytest.mark.parametrize(('ok', 'detail', 'status', 'attempted'), [
    (True, 'deployed', 'deployed', True),
    (False, 'queued', 'queued', True),
    (False, 'disabled', 'disabled', False),
    (False, 'auth error', 'failed', True),
])
@pytest.mark.parametrize('settled', [False, True])
def test_deploy_result_states(monkeypatch, tmp_path, ok, detail, status, attempted, settled):
    from tennis_wc.publish import dashboard, report
    import cloudflare_deploy_hook as hook
    monkeypatch.setattr(report, 'drive_dir', lambda date: tmp_path)
    monkeypatch.setattr(hook, 'run_post_success_cloudflare_deploy_result', lambda **kw: hook.DeployResult(ok, detail))
    result = dashboard.deploy_settled('2026-12-18') if settled else dashboard.deploy('2026-12-18', {})
    assert result == {'status': status, 'attempted': attempted, **({'error': detail} if status == 'failed' else {})}
