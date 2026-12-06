import json

from tests.support import RoomCase, packet_request, review_request, rule


def base_url(service):
    return f'http://127.0.0.1:{service.server.server_port}'


class RevealTests(RoomCase):
    def setUp(self):
        super().setUp()
        self.issuer.server.site_url = base_url(self.site)
        self.site.server.issue_url = base_url(self.issuer)

    def reviewer_packet(self, packet_id, *, reviewer='Lin', **kwargs):
        request = packet_request(packet_id, **kwargs)
        request['reviewer'] = reviewer
        issued = self.issuer.ok('POST', '/packets', request)
        self.assertEqual(json.loads(issued['packet'])['body'].get('reviewer'), reviewer)
        return issued

    def reveal(self, reveal_id, packet_id, source):
        return self.issuer.request('POST', '/reveals',
                                   {'reveal_id': reveal_id, 'packet_id': packet_id, 'source': source})

    def blind(self, request_id, received, aliases, *, reviewer='Lin'):
        request = review_request(request_id, received, aliases)
        request['reviewer'] = reviewer
        return self.site.request('POST', '/reviews', request)

    def test_reviewer_is_carried_in_packet_and_hidden_on_receive(self):
        issued = self.reviewer_packet('roll', disclosures=('known-p', 'known-q'))
        # Reissue returns the identical frozen issuance including the reviewer.
        self.assertEqual(self.issuer.ok('GET', '/packets/roll'), issued)
        received = self.site.ok('POST', '/receive', {'packet': issued['packet']})
        self.assertNotIn('reviewer', received)
        view = self.site.ok('GET', '/received/received-roll')
        serialized = json.dumps(view, ensure_ascii=False)
        for secret in ('same-print-content', 'p-one', 'q-one'):
            self.assertNotIn(secret, serialized)
        # A packet without the reviewer keeps the original body shape.
        plain = self.issue('plain')
        self.assertNotIn('reviewer', json.loads(plain['packet'])['body'])

    def test_establish_grant_and_decide_deterministic_roll(self):
        issued = self.reviewer_packet('roll-known', disclosures=('known-p', 'known-q'))
        received = self.site.ok('POST', '/receive', {'packet': issued['packet']})
        status, body = self.reveal('show-1', 'roll-known', 'P')
        self.assertEqual(status, 200)
        self.assertEqual(body, {'reveal_id': 'show-1', 'original_id': 'P',
                                'label': '槐树下的印样', 'content': 'same-print-content'})
        # Same reveal id and parameters replay to the same success payload.
        self.assertEqual(self.reveal('show-1', 'roll-known', 'P'), (200, body))
        status, blind_x = self.blind('blind-x', received, ['X'])
        self.assertEqual((status, blind_x['status'], blind_x['receipt']), (200, 'rejected', None))
        status, blind_y = self.blind('blind-y', received, ['Y'])
        self.assertEqual(status, 200)
        self.assertEqual(blind_y['status'], 'accepted')
        self.assertIsNotNone(blind_y['receipt'])
        # The grant is scoped to Lin: Chen recognized nothing, so the blind review is accepted.
        status, other = self.blind('other', received, ['X'], reviewer='Chen')
        self.assertEqual((status, other['status']), (200, 'accepted'))

    def test_reveal_before_receive_waits_then_continues(self):
        issued = self.reviewer_packet('roll-pair', disclosures=('pair',))
        status, body = self.reveal('show-1', 'roll-pair', 'P')
        self.assertEqual(status, 202)
        self.assertEqual(body, {'reveal_id': 'show-1', 'packet_id': 'roll-pair', 'source': 'P'})
        self.assertNotIn('content', body)
        # Repeating the same pending request keeps waiting rather than conflicting.
        self.assertEqual(self.reveal('show-1', 'roll-pair', 'P')[0], 202)
        received = self.site.ok('POST', '/receive', {'packet': issued['packet']})
        status, body = self.reveal('show-1', 'roll-pair', 'P')
        self.assertEqual(status, 200)
        self.assertEqual(body['original_id'], 'P')
        # The earlier 202 blind attempt left no state; after establishment it decides fresh.
        status, reply = self.blind('blind-x', received, ['X'])
        self.assertEqual((status, reply['status']), (200, 'pending'))

    def test_in_flight_review_returns_202_only_when_verdict_can_change(self):
        issued = self.reviewer_packet('roll-pair', disclosures=('pair',))
        # Reveal while the packet is not yet received, so the handover stays pending (202).
        self.assertEqual(self.reveal('show-1', 'roll-pair', 'P')[0], 202)
        received = self.site.ok('POST', '/receive', {'packet': issued['packet']})
        # Lin blind X: accepted now, would change once P is recognized -> 202, no terminal state.
        status, body = self.blind('blind-x', received, ['X'])
        self.assertEqual(status, 202)
        self.assertEqual(body['error'], 'reveal_in_flight')
        self.assertNotIn('receipt', body)
        self.assert_error(self.site, 'GET', '/reviews/blind-x', 404, 'review_not_found')
        # Ordinary reviews and other reviewers are still decided while disconnected.
        ordinary = review_request('ord', received, ['X'], mode='ordinary')
        ordinary['reviewer'] = 'Lin'
        self.assertEqual(self.site.ok('POST', '/reviews', ordinary)['status'], 'accepted')
        status, other = self.blind('other', received, ['X'], reviewer='Chen')
        self.assertEqual((status, other['status']), (200, 'accepted'))
        # Once the reveal establishes, the same request is decided without a 202.
        self.assertEqual(self.reveal('show-1', 'roll-pair', 'P')[0], 200)
        status, reply = self.blind('blind-x', received, ['X'])
        self.assertEqual((status, reply['status']), (200, 'pending'))

    def test_first_receipt_preceding_reveal_is_replayed_unchanged(self):
        issued = self.reviewer_packet('roll-two', disclosures=('known-p', 'known-q'))
        received = self.site.ok('POST', '/receive', {'packet': issued['packet']})
        status, early = self.blind('early', received, ['X'])
        self.assertEqual(early['status'], 'accepted')
        self.assertEqual(self.reveal('show-2', 'roll-two', 'P')[0], 200)
        # Same-number re-claim returns the identical first receipt after the later reveal.
        self.assertEqual(self.blind('early', received, ['X']), (200, early))
        # On the deterministic roll a new number on X is now rejected (X=P is recognized).
        status, late = self.blind('late', received, ['X'])
        self.assertEqual((status, late['status'], late['receipt']), (200, 'rejected', None))

    def test_supplement_then_reveal_decision(self):
        issued = self.reviewer_packet('roll-three', disclosures=('pair',))
        received = self.site.ok('POST', '/receive', {'packet': issued['packet']})
        self.assertEqual(self.reveal('show-3', 'roll-three', 'P')[0], 200)
        self.site.ok('POST', '/supplements',
                     {'packet_id': 'roll-three', 'rule': rule(['X'], 'Q')})
        status, reply = self.blind('blind-x', received, ['X'])
        self.assertEqual(reply['status'], 'accepted')
        self.assertIsNotNone(reply['receipt'])

    def test_reveal_conflicts_and_missing_objects(self):
        issued = self.reviewer_packet('roll-known', disclosures=('known-p', 'known-q'))
        self.site.ok('POST', '/receive', {'packet': issued['packet']})
        self.assertEqual(self.reveal('show-1', 'roll-known', 'P')[0], 200)
        # A second reveal number contending for the same packet conflicts.
        self.assert_error(self.issuer, 'POST', '/reveals', 409, 'reveal_conflict',
                          {'reveal_id': 'show-2', 'packet_id': 'roll-known', 'source': 'Q'})
        # The bound number cannot be replayed with different parameters.
        self.assert_error(self.issuer, 'POST', '/reveals', 409, 'reveal_conflict',
                          {'reveal_id': 'show-1', 'packet_id': 'roll-known', 'source': 'Q'})
        # Unknown packet and unknown original.
        self.assert_error(self.issuer, 'POST', '/reveals', 404, 'issue_not_found',
                          {'reveal_id': 'show-4', 'packet_id': 'missing', 'source': 'P'})
        self.assert_error(self.issuer, 'POST', '/reveals', 404, 'unknown_original',
                          {'reveal_id': 'show-5', 'packet_id': 'roll-known', 'source': 'Z'})
        # Invalid and malformed fields.
        self.assert_error(self.issuer, 'POST', '/reveals', 400, 'invalid_fields',
                          {'reveal_id': 'show-6', 'packet_id': 'roll-known'})
        self.assert_error(self.issuer, 'POST', '/reveals', 400, 'invalid_id',
                          {'reveal_id': 'bad id', 'packet_id': 'roll-known', 'source': 'P'})
        self.assert_error(self.issuer, 'POST', '/reveals', 400, 'invalid_fields',
                          {'reveal_id': 'show-7', 'packet_id': 'roll-known', 'source': 'P', 'extra': 1})

    def test_packet_without_reviewer_and_source_outside_explanation(self):
        plain = self.issue('plain')
        self.site.ok('POST', '/receive', {'packet': plain['packet']})
        self.assert_error(self.issuer, 'POST', '/reveals', 409, 'packet_reveal_not_enabled',
                          {'reveal_id': 'show-8', 'packet_id': 'plain', 'source': 'P'})
        # A source that never occupies an explanation position is a conflict.
        issued = self.reviewer_packet('only-q', selections=(('S', 'q-one'),), disclosures=('known-q',))
        self.site.ok('POST', '/receive', {'packet': issued['packet']})
        self.assert_error(self.issuer, 'POST', '/reveals', 409, 'source_outside_explanation',
                          {'reveal_id': 'show-9', 'packet_id': 'only-q', 'source': 'P'})

    def test_status_endpoint_tracks_lifecycle(self):
        issued = self.reviewer_packet('roll-status', disclosures=('pair',))
        route = '/reveals/status?packet_id=roll-status'
        self.assertEqual(self.issuer.ok('GET', route)['state'], 'none')
        # Reveal before intake receipt so the handover remains pending.
        self.assertEqual(self.reveal('show-s', 'roll-status', 'P')[0], 202)
        pending = self.issuer.ok('GET', route)
        self.assertEqual((pending['state'], pending['source']), ('pending', 'P'))
        self.site.ok('POST', '/receive', {'packet': issued['packet']})
        self.assertEqual(self.reveal('show-s', 'roll-status', 'P')[0], 200)
        self.assertEqual(self.issuer.ok('GET', route)['state'], 'established')
        self.assert_error(self.issuer, 'GET', '/reveals/status?packet_id=missing',
                          404, 'issue_not_found')

    def test_disconnected_issuer_uses_conservative_202(self):
        issued = self.reviewer_packet('roll-offline', disclosures=('known-p', 'known-q'))
        received = self.site.ok('POST', '/receive', {'packet': issued['packet']})
        # The intake cannot reach the issuer; a verdict that a reveal could change still 202s.
        self.site.server.issue_url = None
        status, body = self.blind('blind-x', received, ['X'])
        self.assertEqual(status, 202)
        self.assertEqual(body['error'], 'reveal_in_flight')
        # Determinable work continues offline.
        ordinary = review_request('ord', received, ['Y'], mode='ordinary')
        ordinary['reviewer'] = 'Lin'
        self.assertEqual(self.site.ok('POST', '/reviews', ordinary)['status'], 'accepted')
        # Chen has no recognized originals and no reserved reveal, so blind X is accepted offline.
        status, other = self.blind('other', received, ['X'], reviewer='Chen')
        self.assertEqual(other['status'], 'accepted')

    def test_state_survives_restart_and_lost_handover_reply(self):
        import sqlite3
        from concurrent.futures import ThreadPoolExecutor
        from reveal_fixture import HttpRelay
        issued = self.reviewer_packet('roll-restart', disclosures=('pair',))
        received = self.site.ok('POST', '/receive', {'packet': issued['packet']})
        relay = self.enterContext(HttpRelay(self.site.server.server_port))
        self.issuer.server.site_url = f'http://127.0.0.1:{relay.server.server_port}'
        with ThreadPoolExecutor(max_workers=1) as worker:
            cut = relay.arm('after', method='POST', path='/reveal-grants')
            future = worker.submit(self.issuer.request, 'POST', '/reveals',
                                   {'reveal_id': 'show-r', 'packet_id': 'roll-restart', 'source': 'P'})
            self.assertTrue(cut.reached.wait(5))
            cut.release.set()
            status, _ = future.result(timeout=5)
            self.assertEqual(status, 202)
        # The grant is durable at the intake even though the issuer never received the reply.
        with sqlite3.connect(self.site.database) as db:
            grant_rows = db.execute(
                'SELECT reviewer, source FROM reveal_grants').fetchall()
        self.assertEqual(grant_rows, [('Lin', 'P')])
        # Replaying the identical reveal completes and returns the original.
        self.issuer.server.site_url = base_url(self.site)
        status, body = self.reveal('show-r', 'roll-restart', 'P')
        self.assertEqual(status, 200)
        self.assertEqual(body['original_id'], 'P')
        self.issuer.restart(); self.site.restart()
        self.issuer.server.site_url = base_url(self.site)
        self.site.server.issue_url = base_url(self.issuer)
        self.assertEqual(self.reveal('show-r', 'roll-restart', 'P'), (200, body))
        status, reply = self.blind('blind-x', received, ['X'])
        self.assertEqual(reply['status'], 'pending')
