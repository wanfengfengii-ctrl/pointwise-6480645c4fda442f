"""JSON handover calls between the issuing and intake services."""
from contextlib import closing
from http.client import HTTPConnection, HTTPException
from urllib.parse import urlsplit

from room import canonical, decode_json


class HandoverUnavailable(Exception):
    """The peer service cannot complete the handover right now."""


def _split_base(base_url):
    parsed = urlsplit(base_url)
    if parsed.scheme != 'http' or not parsed.hostname or parsed.port is None:
        raise HandoverUnavailable('The peer URL must be an http host with an explicit port')
    return parsed.hostname, parsed.port, parsed.path.rstrip('/')


def call_peer(base_url, method, route, payload=None, *, timeout=5):
    """Call a peer HTTP endpoint and return (status, decoded_json).

    Raises HandoverUnavailable when the connection fails, times out or the
    response cannot be read. A reachable peer that answers with a non-200
    status returns that status so the caller can apply its own retry rules.
    """
    if not base_url:
        raise HandoverUnavailable('No peer service is configured')
    host, port, prefix = _split_base(base_url)
    body = None if payload is None else canonical(payload).encode('ascii')
    headers = {'Content-Type': 'application/json; charset=utf-8'} if body is not None else {}
    try:
        with closing(HTTPConnection(host, port, timeout=timeout)) as client:
            client.request(method, prefix + route, body, headers)
            response = client.getresponse()
            raw = response.read()
            status = response.status
    except (HTTPException, OSError) as error:
        raise HandoverUnavailable(str(error)) from error
    try:
        return status, decode_json(raw)
    except Exception as error:
        raise HandoverUnavailable('The peer returned an undecodable response') from error
