"""Intake-side durable reveal grants and in-flight reveal coordination."""
from handover import HandoverUnavailable, call_peer
from intake.received import find_received_packet
from room import Problem, fields, identifier, text


def initialize_reveal_grants(db):
    db.execute('''CREATE TABLE IF NOT EXISTS reveal_grants (
        received_id TEXT NOT NULL REFERENCES received_packets(received_id),
        reviewer TEXT NOT NULL,
        source TEXT NOT NULL,
        PRIMARY KEY (received_id, reviewer, source)
    )''')


def read_revealed_sources(db, received_id, reviewer):
    rows = db.execute('''SELECT source FROM reveal_grants
                         WHERE received_id = ? AND reviewer = ? ORDER BY source''',
                      (received_id, reviewer))
    return frozenset(row[0] for row in rows)


def apply_reveal_grant(db, value):
    data = fields(value, ('packet_id', 'reviewer', 'source'))
    packet_id = identifier(data['packet_id'], 'packet_id')
    reviewer = text(data['reviewer'], 'reviewer')
    source = identifier(data['source'], 'source')
    packet = find_received_packet(db, packet_id)
    envelope = packet.envelope
    if envelope.reviewer is None or envelope.reviewer != reviewer:
        raise Problem(409, 'reveal_reviewer_mismatch',
                      'This packet did not reserve a reveal for that reviewer')
    if source not in envelope.sources or not any(source in world for world in envelope.worlds):
        raise Problem(409, 'source_outside_explanation',
                      f'Original {source} does not occur in a legal explanation of packet {packet_id}')
    db.execute('''INSERT INTO reveal_grants VALUES (?, ?, ?) ON CONFLICT DO NOTHING''',
               (packet.received_id, reviewer, source))
    return {'packet_id': packet_id, 'received_id': packet.received_id,
            'reviewer': reviewer, 'source': source, 'established': True}


def _candidate_pending_sources(view):
    envelope = view.packet.envelope
    return frozenset(source for world in envelope.worlds for source in world)


def pending_reveal_source(db, view, reviewer, issue_url):
    """Return the source whose reveal is still in flight, or None.

    Returns None immediately for packets without a reserved reveal, other
    reviewers, already granted reveals, and issuers with no pending reveal.
    When the issuer is unreachable the caller gets the full candidate set so
    the blind review conservatively waits rather than guessing.
    """
    envelope = view.packet.envelope
    if envelope.reviewer is None or envelope.reviewer != reviewer:
        return None
    if read_revealed_sources(db, view.packet.received_id, reviewer):
        return None
    candidates = _candidate_pending_sources(view)
    try:
        status, reply = call_peer(issue_url, 'GET',
                                  f"/reveals/status?packet_id={envelope.packet_id}")
    except HandoverUnavailable:
        return candidates
    if status != 200 or reply.get('state') != 'pending':
        return None
    source = reply.get('source')
    return frozenset({source}) if isinstance(source, str) and source in candidates else candidates
