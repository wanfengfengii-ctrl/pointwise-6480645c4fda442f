"""Loopback HTTP relay for observing delivery and response-loss boundaries."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.client import HTTPConnection, HTTPException, RemoteDisconnected
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Lock

from demo import LocalService
from issue.http import serve_issue


class Cut:
    def __init__(self, stage, method, path):
        self.stage = stage
        self.method = method
        self.path = path
        self.reached = Event()
        self.release = Event()
        self.upstream_status = None

    def pause(self):
        self.reached.set()
        return self.release.wait(10)


def forwarded(headers):
    excluded = {"connection", "content-length", "host", "keep-alive", "transfer-encoding"}
    return {key: value for key, value in headers.items() if key.lower() not in excluded}


class RelayHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        return

    def relay_request(self):
        self.close_connection = True
        relay = self.server.relay
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length) if length else None
        if relay.offline.is_set():
            return
        cut = relay.claim(self.command, self.path)
        if cut is not None and cut.stage == "before" and not cut.pause():
            return
        if relay.offline.is_set():
            return
        try:
            with closing(HTTPConnection("127.0.0.1", relay.target_port, timeout=5)) as client:
                client.request(self.command, self.path, body, forwarded(self.headers))
                response = client.getresponse()
                status, headers, body = response.status, response.headers, response.read()
        except (HTTPException, OSError):
            return
        if cut is not None and cut.stage == "after":
            cut.upstream_status = status
            cut.pause()
            return
        if relay.offline.is_set():
            return
        self.send_response_only(status)
        for name, value in forwarded(headers).items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = relay_request


class HttpRelay(LocalService):
    def __init__(self, target_port):
        super().__init__(self.serve_relay, None)
        self.target_port = target_port
        self.offline = Event()
        self.lock = Lock()
        self.cut = None

    def serve_relay(self, database):
        server = ThreadingHTTPServer(("127.0.0.1", 0), RelayHandler)
        server.relay = self
        return server

    def arm(self, stage, *, method=None, path=None):
        if stage not in {"before", "after"}:
            raise ValueError("Use before or after")
        with self.lock:
            if self.cut is not None:
                raise RuntimeError("A cut is already armed")
            self.cut = Cut(stage, method, path)
            return self.cut

    def claim(self, method, path):
        with self.lock:
            cut = self.cut
            if cut is None or cut.method not in {None, method} or cut.path not in {None, path}:
                return None
            self.cut = None
            return cut


def require_disconnected(future):
    try:
        future.result(timeout=5)
    except RemoteDisconnected:
        return
    raise AssertionError("Expected the relay to close without delivering the HTTP response")


def check_relay(root):
    held = {"original_id": "held", "label": "Held", "content": "first print"}
    dropped = {"original_id": "dropped", "label": "Dropped", "content": "second print"}
    with LocalService(serve_issue, root / "issue.sqlite") as issuer:
        with HttpRelay(issuer.server.server_port) as relay, ThreadPoolExecutor(max_workers=1) as worker:
            before = relay.arm("before", method="POST", path="/originals")
            future = worker.submit(relay.ok, "POST", "/originals", held)
            try:
                assert before.reached.wait(3), "Request did not reach the delivery gate"
                assert issuer.request("GET", "/originals/held")[0] == 404
            finally:
                before.release.set()
            assert future.result(timeout=5) == held

            after = relay.arm("after", method="POST", path="/originals")
            future = worker.submit(relay.request, "POST", "/originals", dropped)
            try:
                assert after.reached.wait(3), "The relay did not receive the upstream response"
                assert after.upstream_status == 200
                assert issuer.ok("GET", "/originals/dropped") == dropped
            finally:
                after.release.set()
            require_disconnected(future)
            relay.offline.set()
            require_disconnected(worker.submit(relay.request, "GET", "/originals/dropped"))
        issuer.restart()
        assert issuer.ok("GET", "/originals/dropped") == dropped
    print("relay self-check passed")


if __name__ == "__main__":
    with TemporaryDirectory(prefix="photo-http-relay-") as directory:
        check_relay(Path(directory))
