"""Authenticated clients for the local HTTP integration tests."""
import http.client
import urllib.request

from fleet_hub.cockpit import CockpitServer as Server

_auth_by_port = {}


class CockpitServer(Server):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _auth_by_port[self.port] = self._authorization.decode("ascii")

    def shutdown(self):
        _auth_by_port.pop(self.port, None)
        super().shutdown()


class HTTPConnection(http.client.HTTPConnection):
    def request(self, method, url, body=None, headers=None, **kwargs):
        headers = dict(headers or {})
        headers["Authorization"] = _auth_by_port[self.port]
        return super().request(method, url, body, headers, **kwargs)


def urlopen(url, **kwargs):
    req = urllib.request.Request(url) if isinstance(url, str) else url
    port = int(req.host.rsplit(":", 1)[1])
    req.add_unredirected_header("Authorization", _auth_by_port[port])
    return urllib.request.urlopen(req, **kwargs)
