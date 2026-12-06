import argparse
import sqlite3
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlsplit

from room import Deferred, Problem, canonical, connect, decode_json, transaction


class RoomHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.dispatch('GET')

    def do_POST(self):
        self.dispatch('POST')

    def manages_own_transaction(self, method, path, payload):
        return False

    def log_message(self, format, *args):
        return

    def read_payload(self):
        try:
            length = int(self.headers.get('Content-Length', ''))
        except ValueError as error:
            raise Problem(400, 'invalid_length', 'A JSON body length is required') from error
        if length <= 0:
            raise Problem(400, 'invalid_length', 'A JSON body is required')
        body = self.rfile.read(length)
        if len(body) != length:
            raise Problem(400, 'invalid_length', 'The JSON body is incomplete')
        return decode_json(body)

    def write_response(self, status, value):
        body = canonical(value).encode('ascii')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def dispatch(self, method):
        try:
            path = tuple(unquote(part) for part in urlsplit(self.path).path.strip('/').split('/'))
        except ValueError:
            self.write_response(400, {'error': 'invalid_path', 'detail': 'Invalid request path'})
            return
        try:
            payload = self.read_payload() if method == 'POST' else None
            own_transaction = self.manages_own_transaction(method, path, payload)
            if own_transaction:
                with closing(connect(self.server.database)) as db:
                    result = self.route(db, method, path, payload)
            else:
                with closing(connect(self.server.database)) as db, transaction(db, write=method == 'POST'):
                    result = self.route(db, method, path, payload)
        except Problem as error:
            self.write_response(error.status, {'error': error.code, 'detail': error.detail})
        except Deferred as deferred:
            self.write_response(deferred.status, deferred.body)
        except sqlite3.Error:
            self.write_response(500, {'error': 'storage_error', 'detail': 'The storage operation failed'})
        else:
            self.write_response(200, result)


class RoomServer(ThreadingHTTPServer):
    def __init__(self, database, handler, host, port):
        self.database = database
        self.site_url = None
        self.issue_url = None
        super().__init__((host, port), handler)


def run_service(serve, description):
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument('--db', required=True, help='SQLite database path')
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, required=True)
    parser.add_argument('--site-url', default=None,
                        help='Base URL of the intake service used for reveal handover')
    parser.add_argument('--issue-url', default=None,
                        help='Base URL of the issuing service used for in-flight reveal checks')
    args = parser.parse_args()
    with serve(args.db, host=args.host, port=args.port,
               site_url=args.site_url, issue_url=args.issue_url) as server:
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
