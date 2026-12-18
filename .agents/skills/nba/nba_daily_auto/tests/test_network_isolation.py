import pytest
import wongchoi_test_isolation as isolation


@pytest.mark.parametrize('host', ['api.telegram.org', 'site.api.espn.com',
                                   'site.web.api.espn.com', 'sports.core.api.espn.com'])
@pytest.mark.parametrize('event', ['socket.getaddrinfo', 'http.client.connect', 'http.client.send'])
def test_blocked_hosts_including_proxy_connect(host, event):
    args = {'socket.getaddrinfo': (host,),
            'http.client.connect': (None, host, 443),
            'http.client.send': (None, f'CONNECT {host}:443 HTTP/1.0\r\n\r\n'.encode())}[event]
    start = len(isolation._violations)
    try:
        with pytest.raises(PermissionError):
            isolation._audit_access(event, args)
        assert len(isolation._violations) == start + 1
    finally:
        del isolation._violations[start:]
