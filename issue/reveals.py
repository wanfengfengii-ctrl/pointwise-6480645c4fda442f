"""Issuing-side reveal requests and their handover to the intake service."""
import sqlite3

from catalog.originals import read_original
from handover import HandoverUnavailable, call_peer
from intake.envelope import decode_envelope
from issue.receipts import read_issued_packet
from room import Deferred, Problem, fields, identifier, transaction


def initialize_reveals(db):
    db.execute('''CREATE TABLE IF NOT EXISTS reveals (
        reveal_id TEXT PRIMARY KEY,
        packet_id TEXT NOT NULL UNIQUE,
        source TEXT NOT NULL,
        established INTEGER NOT NULL CHECK (established IN (0, 1))
    )''')


def _load_packet_envelope(db, packet_id):
    raw = read_issued_packet(db, packet_id)
    return decode_envelope(raw)


def _source_in_explanations(envelope, source):
    return any(source in world for world in envelope.worlds)


def _success_payload(reveal_id, original):
    return {'reveal_id': reveal_id, 'original_id': original.original_id,
            'label': original.label, 'content': original.content}


def _read_reveal(db, reveal_id):
    return db.execute('''SELECT reveal_id, packet_id, source, established
                         FROM reveals WHERE reveal_id = ?''', (reveal_id,)).fetchone()


def _find_packet_reveal(db, packet_id):
    return db.execute('''SELECT reveal_id, packet_id, source, established
                         FROM reveals WHERE packet_id = ?''', (packet_id,)).fetchone()


def submit_reveal(db, value, site_url):
    data = fields(value, ('reveal_id', 'packet_id', 'source'))
    reveal_id = identifier(data['reveal_id'], 'reveal_id')
    packet_id = identifier(data['packet_id'], 'packet_id')
    source = identifier(data['source'], 'source')

    # Durable reservation first, never holding a write transaction across the HTTP handover.
    with transaction(db, write=True):
        envelope = _load_packet_envelope(db, packet_id)
        original = read_original(db, source)
        if envelope.reviewer is None:
            raise Problem(409, 'packet_reveal_not_enabled',
                          f'Packet {packet_id} was issued without a reveal reviewer')
        if not _source_in_explanations(envelope, source):
            raise Problem(409, 'source_outside_explanation',
                          f'Original {source} does not occur in a legal explanation of packet {packet_id}')
        existing = _read_reveal(db, reveal_id)
        if existing is not None:
            _, bound_packet, bound_source, established = existing
            if bound_packet != packet_id or bound_source != source:
                raise Problem(409, 'reveal_conflict', 'The reveal number is bound to different parameters')
            if established:
                return _success_payload(reveal_id, original)
        else:
            contest = _find_packet_reveal(db, packet_id)
            if contest is not None:
                raise Problem(409, 'reveal_conflict', 'Another reveal number already handles this packet')
            try:
                db.execute('INSERT INTO reveals VALUES (?, ?, ?, 0)', (reveal_id, packet_id, source))
            except sqlite3.Error as error:
                raise Problem(409, 'reveal_conflict', 'Another reveal number already handles this packet') from error

    status, result = _handover_grant(site_url, packet_id, envelope.reviewer, source)
    if status != 200:
        # The reservation is durable; the grant is still in flight or the roll is not received.
        raise Deferred('reveal_pending',
                       f'Reveal {reveal_id} is reserved and will continue once the packet is received',
                       {'reveal_id': reveal_id, 'packet_id': packet_id, 'source': source})

    with transaction(db, write=True):
        db.execute('UPDATE reveals SET established = 1 WHERE reveal_id = ?', (reveal_id,))
        original = read_original(db, source)
    return _success_payload(reveal_id, original)


def _handover_grant(site_url, packet_id, reviewer, source):
    payload = {'packet_id': packet_id, 'reviewer': reviewer, 'source': source}
    try:
        return call_peer(site_url, 'POST', '/reveal-grants', payload)
    except HandoverUnavailable:
        return 202, None


def reveal_status(db, packet_id):
    packet_id = identifier(packet_id, 'packet_id')
    # A 404 here keeps the unknown-packet contract on both services.
    read_issued_packet(db, packet_id)
    record = _find_packet_reveal(db, packet_id)
    if record is None:
        return {'packet_id': packet_id, 'state': 'none'}
    reveal_id, _, source, established = record
    state = 'established' if established else 'pending'
    return {'packet_id': packet_id, 'state': state, 'reveal_id': reveal_id, 'source': source}
