from dataclasses import asdict, dataclass

from intake.reveals import pending_reveal_source
from intake.view import read_intake_view
from review.blind import submit_blind_review
from review.ordinary import submit_ordinary_review
from review.receipts import read_first_receipt, read_request_state, review_outcome
from room import Problem, canonical, fields, identifier, identifiers, text


@dataclass(frozen=True)
class ReviewRequest:
    request_id: str
    received_id: str
    reviewer: str
    aliases: tuple[str, ...]
    mode: str
    comment: str

    @classmethod
    def parse(cls, value):
        data = fields(value, ('request_id', 'received_id', 'reviewer', 'aliases', 'mode', 'comment'))
        mode = data['mode']
        if mode not in ('blind', 'ordinary'):
            raise Problem(400, 'invalid_mode', 'Review mode must be blind or ordinary')
        return cls(identifier(data['request_id'], 'request_id'), identifier(data['received_id'], 'received_id'),
                   text(data['reviewer'], 'reviewer'), identifiers(data['aliases'], 'aliases'),
                   mode, text(data['comment'], 'comment'))

    def binding(self):
        return canonical(asdict(self))


def _terminal_reply(db, request, state):
    if state == 'accepted':
        return review_outcome(request.request_id, state, read_first_receipt(db, request.request_id))
    return review_outcome(request.request_id, state)


def prepare_review(db, value, *, issue_url=None):
    """Resolve everything that may need a peer call, without opening a write lock.

    Returns a callable that performs the local decision inside the caller's
    write transaction, or a ready-made terminal reply for replay requests.
    A Deferred raised here means an in-flight reveal could change the verdict.
    """
    request = ReviewRequest.parse(value)
    stored = read_request_state(db, request.request_id)
    if stored is not None:
        binding, state = stored
        if binding != request.binding():
            raise Problem(409, 'request_conflict', 'The review number already has different parameters')
        if state in ('accepted', 'rejected'):
            return lambda: _terminal_reply(db, request, state)
    view = read_intake_view(db, request.received_id)
    if request.mode == 'ordinary':
        return lambda: submit_ordinary_review(db, request, view)
    # This is the only step that may call the issuing service; it runs before
    # any write transaction so a disconnected peer never holds a database lock.
    pending_sources = pending_reveal_source(db, view, request.reviewer, issue_url)
    return lambda: submit_blind_review(db, request, view, pending_sources=pending_sources)


def submit_review(db, value, *, issue_url=None):
    decide = prepare_review(db, value, issue_url=issue_url)
    return decide()


def read_review(db, request_id):
    request_id = identifier(request_id, 'request_id')
    stored = read_request_state(db, request_id)
    if stored is None or stored[1] == 'rejected':
        raise Problem(404, 'review_not_found', f'No readable review for {request_id}')
    if stored[1] == 'pending':
        return review_outcome(request_id, 'pending')
    return review_outcome(request_id, 'accepted', read_first_receipt(db, request_id))
