from contextlib import closing
from dataclasses import asdict
from urllib.parse import parse_qs, urlsplit

from catalog.disclosures import initialize_disclosures, register_disclosure
from catalog.originals import initialize_originals, read_original, register_original
from catalog.recognitions import initialize_recognitions, recognition_snapshot, record_recognition
from catalog.samples import initialize_samples, read_sample, register_sample
from issue.receipts import initialize_issued_packets
from issue.reveals import initialize_reveals, reveal_status, submit_reveal
from issue.seal import issue_packet, reissue_packet
from room import Problem, connect, transaction
from transport import RoomHandler, RoomServer, run_service


def initialize_issue_store(database):
    with closing(connect(database)) as db, transaction(db, write=True):
        initialize_originals(db)
        initialize_samples(db)
        initialize_disclosures(db)
        initialize_recognitions(db)
        initialize_issued_packets(db)
        initialize_reveals(db)


class IssueHandler(RoomHandler):
    def manages_own_transaction(self, method, path, payload):
        return method == 'POST' and path == ('reveals',)

    def route(self, db, method, path, payload):
        match method, path:
            case 'POST', ('originals',):
                return asdict(register_original(db, payload))
            case 'GET', ('originals', original_id):
                return asdict(read_original(db, original_id))
            case 'POST', ('samples',):
                return asdict(register_sample(db, payload))
            case 'GET', ('samples', sample_id):
                return asdict(read_sample(db, sample_id))
            case 'POST', ('disclosures',):
                return register_disclosure(db, payload).public()
            case 'POST', ('recognitions',):
                return asdict(record_recognition(db, payload))
            case 'GET', ('recognitions', round_id):
                return recognition_snapshot(db, round_id)
            case 'POST', ('packets',):
                return issue_packet(db, payload).public()
            case 'GET', ('packets', packet_id):
                return reissue_packet(db, packet_id).public()
            case 'POST', ('reveals',):
                return submit_reveal(db, payload, self.server.site_url)
            case 'GET', ('reveals', 'status'):
                query = parse_qs(urlsplit(self.path).query)
                packet_ids = query.get('packet_id', [])
                if len(packet_ids) != 1:
                    raise Problem(400, 'invalid_query', 'Exactly one packet_id query parameter is required')
                return reveal_status(db, packet_ids[0])
        raise Problem(404, 'unknown_route', 'Unknown issuing route')


def serve_issue(database, host='127.0.0.1', port=0, *, site_url=None, issue_url=None):
    initialize_issue_store(database)
    server = RoomServer(database, IssueHandler, host, port)
    server.site_url = site_url
    server.issue_url = issue_url
    return server


if __name__ == '__main__':
    run_service(serve_issue, 'Photography workshop issuing service')
