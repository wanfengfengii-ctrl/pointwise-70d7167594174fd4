import json
import os
from contextlib import closing
from http.client import HTTPConnection
from urllib.parse import urlparse

from workshop_protocol import Problem, json_text


class StationUnavailable(Problem):
    def __init__(self):
        super().__init__('station_unreachable', 503)


def _station_base():
    raw = os.environ.get('WORKSHOP_STATION_URL')
    if not raw:
        raise StationUnavailable()
    parsed = urlparse(raw)
    if parsed.scheme != 'http' or not parsed.hostname:
        raise StationUnavailable()
    port = parsed.port or 80
    return parsed.hostname, port, parsed.path.rstrip('/')


def call_station(route, body):
    try:
        hostname, port, prefix = _station_base()
        data = json_text(body).encode('utf-8')
        with closing(HTTPConnection(hostname, port, timeout=5)) as connection:
            connection.request('POST', prefix + route, body=data,
                               headers={'Content-Type': 'application/json; charset=utf-8'})
            with connection.getresponse() as response:
                payload = json.loads(response.read().decode('utf-8'))
    except (OSError, ValueError, json.JSONDecodeError) as error:
        raise StationUnavailable() from error
    if response.status != 200:
        code = payload.get('error') if isinstance(payload, dict) else None
        raise Problem(code or 'station_rejected', 409)
    return payload
